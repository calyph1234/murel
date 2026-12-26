import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from murel.review import ai as ai
from murel.review import skip
from murel.integrations import openai_api
from murel.operations import usage as usage


class TestUsage(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp) / "ledger"
        self.limits = {"max_concurrent": 2, "max_daily_requests": 3, "max_monthly_requests": 4}
        self.date = datetime(2026, 12, 18, 10, tzinfo=usage.JST)
        self.enterContext(patch.object(usage, "now", return_value=self.date))

    def session(self, employee="0002"):
        return usage.usage_session(employee, "test-model", root=self.root, limits=self.limits)

    def report(self):
        return usage.report(self.root, self.limits)

    def test_usage_record(self):
        with self.session() as call:
            call.record({"input_tokens": 35, "output_tokens": 6})
        with self.session("0003") as call:
            call.record({"input_tokens": 10, "output_tokens": 2})
        result = self.report()
        self.assertEqual(result["monthly"], 2)
        self.assertEqual(result["employees"][0]["input"], 35)
        self.assertEqual(result["employees"][1]["output"], 2)
        self.assertEqual(result["employees"][0]["unknown"], 0)

    def test_failed_attempt_counted(self):
        with self.assertRaises(TimeoutError):
            with self.session():
                raise TimeoutError()
        result = self.report()
        self.assertEqual(result["daily"], 1)
        self.assertEqual(result["employees"][0]["unknown"], 1)

    def test_invalid_usage_counted_unknown(self):
        with self.session() as call:
            call.record({"input_tokens": True, "output_tokens": -1})
        self.assertEqual(self.report()["employees"][0]["unknown"], 1)

    def test_daily_limit(self):
        self.limits["max_daily_requests"] = 1
        with self.session():
            pass
        with self.assertRaisesRegex(ValueError, "本日"):
            with self.session():
                self.fail("上限超過で実行されました")
        self.assertEqual(self.report()["daily"], 1)

    def test_monthly_limit_and_reset(self):
        self.limits["max_monthly_requests"] = 1
        with self.session():
            pass
        with patch.object(usage, "now", return_value=self.date.replace(day=19)):
            with self.assertRaisesRegex(ValueError, "今月"):
                with self.session():
                    self.fail("上限超過で実行されました")
        with patch.object(usage, "now", return_value=self.date.replace(year=2027, month=1)):
            with self.session():
                pass
            self.assertEqual(self.report()["monthly"], 1)

    def test_concurrency_limit_and_release(self):
        with self.session(), self.session("0003"):
            with self.assertRaisesRegex(ValueError, "同時稼働"):
                with self.session():
                    self.fail("上限超過で実行されました")
        with self.session():
            pass
        self.assertEqual(self.report()["daily"], 3)

    def test_invalid_limits(self):
        config = Path(self.tmp) / "limits.json"
        config.write_text(json.dumps(dict(self.limits, max_concurrent=4)))
        with self.assertRaises(ValueError):
            usage.read_limits(config)

    def test_denied_call_never_reaches_api(self):
        self.limits["max_daily_requests"] = 1
        with self.session():
            pass
        def guard(employee, model):
            return usage.usage_session(employee, model, root=self.root, limits=self.limits)
        files = [{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}]
        with (patch.object(Path, "exists", return_value=True),
              patch.object(Path, "read_text", return_value="fake-key"),
              patch.object(skip, "read_generated_pattern_list", return_value=[]),
              patch.object(openai_api, "usage_session", side_effect=guard),
              patch.object(openai_api.urllib.request, "urlopen") as request):
            with self.assertRaisesRegex(ValueError, "本日"):
                ai.generate_review(files)
            request.assert_not_called()

    def test_real_integration_records_usage_even_bad_response(self):
        def guard(employee, model):
            return usage.usage_session(employee, model, root=self.root, limits=self.limits)
        files = [{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}]
        with (patch.object(Path, "exists", return_value=True),
              patch.object(Path, "read_text", return_value="fake-key"),
              patch.object(skip, "read_generated_pattern_list", return_value=[]),
              patch.object(openai_api, "usage_session", side_effect=guard),
              patch.object(openai_api.urllib.request, "urlopen"),
              patch.object(ai.json, "load", return_value={
                  "status": "incomplete", "usage": {"input_tokens": 42, "output_tokens": 15}})):
            with self.assertRaises(ValueError):
                ai.generate_review(files)
        data = self.report()
        self.assertEqual(data["monthly"], 1)
        self.assertEqual(data["employees"][0]["employee"], "default")
        self.assertEqual(data["employees"][0]["input"], 42)



class TestLimitChange(unittest.TestCase):
    def test_policy_ceiling(self):
        self.assertEqual(usage.CEILINGS, {"max_concurrent": 3, "max_daily_requests": 300,
                                          "max_monthly_requests": 2000})
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "limits.json"
            config.write_text(json.dumps(usage.CEILINGS))
            self.assertEqual(usage.read_limits(config), usage.CEILINGS)
            for key, value in usage.CEILINGS.items():
                config.write_text(json.dumps({**usage.CEILINGS, key: value + 1}))
                with self.assertRaises(ValueError):
                    usage.read_limits(config)

    def test_existing_usage_retained(self):
        from murel.planning import meeting as meeting
        with tempfile.TemporaryDirectory() as tmp, patch.object(usage, "ROOT", Path(tmp)), \
                patch.object(usage, "STATUS_DIR", Path(tmp) / "status-dir"):
            old = {"max_daily_requests": 20, "max_monthly_requests": 200, "max_concurrent": 3}
            for _ in range(15):
                with usage.usage_session("0002", "test", limits=old) as call:
                    call.record({"input_tokens": 5, "output_tokens": 1})
            with patch.object(usage, "read_limits", return_value=old):
                with self.assertRaises(ValueError):
                    meeting.check_capacity(7)
            with patch.object(usage, "read_limits", return_value=usage.CEILINGS):
                meeting.check_capacity(10)
                state = usage.report()
                self.assertEqual((state["daily"], state["monthly"]), (15, 15))
                self.assertEqual(state["employees"][0]["input"], 75)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.limits = dict(usage.CEILINGS)

    def call(self, input_tokens, output_tokens, model="gpt-6-luna"):
        with usage.usage_session("0013", model, root=self.root, limits=self.limits) as call:
            call.record({"input_tokens": input_tokens, "output_tokens": output_tokens})

    def test_estimated_usd_and_remaining(self):
        # 100万入力（$0.10）＋100万出力（$0.50）で $0.60。予算 $5 の残りは $4.40。
        self.call(1_000_000, 1_000_000)
        self.call(10, 10, model="unknown-model")
        data = usage.report(self.root, self.limits)
        self.assertAlmostEqual(data["month_usd"], 0.60)
        self.assertAlmostEqual(data["day_usd"], 0.60)
        self.assertAlmostEqual(data["remaining_usd"], usage.MONTHLY_BUDGET_USD - 0.60)
        self.assertEqual(data["unpriced"], ["unknown-model"])

    def test_status_file_for_prompt(self):
        self.call(1_000_000, 1_000_000)
        status_dir = self.root / "budget"
        with patch.object(usage, "read_limits", return_value=self.limits):
            self.assertTrue(usage.write_status(self.root, status_dir))
        month, remaining, budget = (status_dir / "status").read_text().split()
        self.assertEqual(month, usage.now().strftime("%Y-%m"))
        self.assertEqual((int(remaining), int(budget)), (440, 500))
        self.assertEqual((status_dir / "status").stat().st_mode & 0o777, 0o644)

    def test_status_refuses_link(self):
        # /var/tmp は誰でも書けるため、他人が置いたリンクの先には書かない。
        target = self.root / "elsewhere"
        target.mkdir()
        link = self.root / "budget"
        link.symlink_to(target)
        with patch.object(usage, "read_limits", return_value=self.limits):
            self.assertFalse(usage.write_status(self.root, link))
        self.assertFalse((target / "status").exists())

    def test_temporary_ledger_never_writes_real_status(self):
        with patch.object(usage, "write_status") as write:
            self.call(1, 1)
        write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
