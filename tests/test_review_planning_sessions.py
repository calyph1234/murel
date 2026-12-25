import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from murel.planning import sessions as s


def respond(person, context, task, material, keys, options=None, creative=False):
    result = {key: "回答 " + key for key in keys}
    if options:
        result["choice"] = options[0]
    return result


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "ideas.json"
        self.d = argparse.Namespace(topic="議題", mode="creative", seed=42, out=self.path, execute=True)
        self.c = argparse.Namespace(source=self.path, mode=None, note=None, out=None,
                                    execute=True, publish=None, run_id=None)
        self.ask = Mock(side_effect=respond)
        self.quota = self.enterContext(patch.object(s.p.m, "check_capacity"))
        self.token = self.enterContext(patch.object(s.p.m, "generate_token", return_value="mock"))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def diverge(self):
        # 画面で答えられない実行として試す（検索の言葉を出すだけで、検索はしない）。
        s.do_diverge(self.d, self.ask, interactive=lambda: False)
        self.assertTrue(self.path.is_file())

    def test_plan_does_not_charge_or_save(self):
        self.d.execute = False
        s.do_diverge(self.d, self.ask, interactive=lambda: False)
        self.assertFalse(self.path.exists())
        self.quota.assert_not_called()
        self.token.assert_not_called()
        self.ask.assert_not_called()

    def test_diverge_save_and_no_overwrite(self):
        self.diverge()
        # 発散の5回に、なずなの調査の3回（言葉・検索・見立て）を足して確かめる。
        self.quota.assert_called_once_with(5 + s.RESEARCH_CALLS)
        # 最後の1回は、なずなが検索の言葉を考える分。
        self.assertEqual([c.args[0]["id"] for c in self.ask.call_args_list],
                         ["0008", "0005", "0005", "0005", "0007", "0007"])
        data = s.load_archive(self.path)
        self.assertEqual(data["schema"], s.SCHEMA)
        self.assertEqual(len(data["snapshot"]["originals"]), 7)
        self.assertEqual(data["snapshot"]["field_view"], "回答 field_view")
        self.assertEqual(set(data["snapshot"]["speakers"]), {"analyst", "field", "joker"})
        self.token.assert_not_called()
        with self.assertRaises(ValueError):
            self.diverge()
        self.assertEqual(self.ask.call_count, 6)
        self.quota.assert_called_once_with(5 + s.RESEARCH_CALLS)

    def test_converge_repeat_and_note(self):
        self.diverge()
        before = self.path.read_bytes()
        self.ask.reset_mock()
        self.quota.reset_mock()
        self.c.execute = False
        s.do_converge(self.c, self.ask)
        self.ask.assert_not_called()
        self.quota.assert_not_called()
        self.c.execute = True
        self.c.note = "本筋を優先"
        self.c.out = self.path.with_suffix(".md")
        s.do_converge(self.c, self.ask)
        self.assertIn("planning-split-v1", self.c.out.read_text())
        self.assertIn("本筋を優先", self.c.out.read_text())
        self.c.out = None
        self.c.mode = "practical"
        self.c.note = "使いやすさ優先"
        s.do_converge(self.c, self.ask)
        self.assertEqual([c.args[0]["id"] for c in self.ask.call_args_list],
                         ["0010", "0011", "0001"] * 2)
        for c in self.ask.call_args_list:
            self.assertIn("車輪の再発明", c.args[2])
        self.assertEqual(self.ask.call_args_list[0].args[3]["client_note"], "本筋を優先")
        self.assertEqual(self.ask.call_args_list[-1].args[3]["client_note"], "使いやすさ優先")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([c.args for c in self.quota.call_args_list], [(3,), (3,)])
        self.token.assert_not_called()

    def test_practical_diverge(self):
        self.d.mode = "practical"
        self.diverge()
        self.quota.assert_called_once_with(2 + s.RESEARCH_CALLS)
        self.assertEqual(len(s.load_archive(self.path)["snapshot"]["originals"]), 0)

    def test_bad_archive_before_api(self):
        self.path.write_text(json.dumps({"schema": "invalid"}))
        with self.assertRaises(ValueError):
            s.do_converge(self.c, self.ask)
        self.ask.assert_not_called()
        self.quota.assert_not_called()
        self.token.assert_not_called()

    def test_duplicate_publish_before_api(self):
        self.diverge()
        self.ask.reset_mock()
        self.quota.reset_mock()
        self.c.execute = False
        self.c.publish = ["owner/repo", "3"]
        pr = {"head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}
        with patch.object(s.p.m, "github_get", return_value=pr), \
                patch.object(s.p.m, "check_pr"), \
                patch.object(s.p.m, "already_posted", return_value=True), \
                patch.object(s.p.m, "publish_review") as publish:
            s.do_converge(self.c, self.ask)
            self.ask.assert_not_called()
            self.quota.assert_not_called()
            publish.assert_not_called()
            with patch.object(s.p.m, "already_posted", return_value=False):
                publish.return_value = {"html_url": "https://example.com"}
                s.do_converge(self.c, self.ask)
                self.assertEqual(self.ask.call_count, 3)
                self.quota.assert_called_once_with(3)
                self.assertEqual(publish.call_args.args[-1]["event"], "COMMENT")
                self.assertEqual(publish.call_args.args[-1]["commit_id"], "a" * 40)
