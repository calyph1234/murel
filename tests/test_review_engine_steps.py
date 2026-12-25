import io
import unittest
from unittest.mock import patch

from murel.review import engine

PR = {"head": {"sha": "a" * 40}, "base": {"sha": "b" * 40, "repo": {"private": True}}, "state": "open", "changed_files": 1,
      "title": "題名", "html_url": "https://example.invalid/pr/1"}
FILE_LIST = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]


class EngineStepTests(unittest.TestCase):
    def test_check_unchanged_detects_new_commit(self):
        moved = dict(PR, head={"sha": "c" * 40})
        with patch.object(engine, "github_get", return_value=moved), self.assertRaisesRegex(ValueError, "更新"):
            engine.check_unchanged("/pr", "t", PR)
        with patch.object(engine, "github_get", return_value=PR):
            self.assertEqual(engine.check_unchanged("/pr", "t", PR), PR)

    def test_check_unchanged_detects_public_repository(self):
        for repo in ({"private": False}, {}, None):
            public = dict(PR, base=dict(PR["base"], repo=repo))
            with self.subTest(repo=repo), patch.object(engine, "github_get", return_value=public), \
                    self.assertRaisesRegex(ValueError, "非公開ではなく"):
                engine.check_unchanged("/pr", "t", PR)

    def test_change_while_collecting_material_stops_before_ai(self):
        # 材料を集めている間に PR が変わった場合。最後の担当は、既出の指摘を集めたあとに確かめる。
        for employee_id in ("0003", "0001"):
            response = {"latest": PR}

            def collect(*_):
                response["latest"] = dict(PR, head={"sha": "c" * 40})

            args, _, _ = engine.parse_args(["owner/repo", "1", "--ai", "--publish", "--employee", employee_id])
            target = engine.ReviewTarget(args, "/pr", "t", PR, FILE_LIST)
            with self.subTest(employee_id=employee_id), \
                    patch.object(engine, "already_reviewed", return_value=False), \
                    patch.object(engine, "read_guidelines", return_value=[]), \
                    patch.object(engine, "previous_findings", return_value=([], [])), \
                    patch.object(engine.review_material, "fetch", side_effect=collect), \
                    patch.object(engine, "github_get", side_effect=lambda *_: response["latest"]), \
                    patch.object(engine, "generate_review") as generate, \
                    patch("sys.stderr", new_callable=io.StringIO), self.assertRaisesRegex(ValueError, "更新"):
                engine.ai_review(target, engine.select_employee(employee_id), {})
            generate.assert_not_called()

    def test_require_all_files(self):
        engine.require_all_files(PR, FILE_LIST)
        with self.assertRaisesRegex(ValueError, "不完全"):
            engine.require_all_files(PR, [])

    def test_require_open(self):
        engine.require_open(PR)
        with self.assertRaisesRegex(ValueError, "開いていません"):
            engine.require_open(dict(PR, state="closed"))

    def test_review_target_cannot_be_changed(self):
        import dataclasses
        target = engine.ReviewTarget(None, "/pr", "t", PR, FILE_LIST)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            target.token = "other"

    def test_without_review_prints_pr_and_diff(self):
        with patch.object(engine, "generate_token", return_value="t"), \
                patch.object(engine, "github_get", side_effect=[{"private": True}, PR, FILE_LIST]), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            engine.main(["owner/repo", "1"])
        self.assertIn("PR: 題名", out.getvalue())
        self.assertIn("--- x.py ---", out.getvalue())

    def test_invalid_pr_number_is_rejected(self):
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            engine.parse_args(["owner/repo", "0"])


class PrivateOnlyTests(unittest.TestCase):
    """非公開と確かめられないリポジトリでは、どの頼み方でも、AI の呼び出しも投稿もしない。"""

    def test_stops_with_or_without_employee(self):
        for repo in ({"private": False}, {}, {"private": None}):
            for option_list in ([], ["--ai", "--dry-run"], ["--ai", "--publish"],
                                ["--ai", "--publish", "--employee", "0003"]):
                with self.subTest(repo=repo, option_list=option_list), \
                        patch.object(engine, "generate_token", return_value="t"), \
                        patch.object(engine, "github_get", return_value=repo) as get, \
                        patch.object(engine, "generate_review") as generate, \
                        patch.object(engine, "publish_review") as publish:
                    with self.assertRaisesRegex(ValueError, "非公開"):
                        engine.main(["owner/repo", "1", *option_list])
                    get.assert_called_once_with("/repos/owner/repo", "t")
                    generate.assert_not_called()
                    publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
