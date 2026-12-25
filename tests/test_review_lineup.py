import io
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from murel.review import ai, lineup

RULE = {"reason": "安全", "patterns": ["*token*"], "keywords": ["subprocess"]}
LINEUP = {"order": ["0003", "0002", "0001"], "conditional": {"0002": RULE}}


def file(name, patch="@@ -0,0 +1 @@\n+x = 1"):
    return {"filename": name, "patch": patch}


class SelectLineupTests(unittest.TestCase):
    def test_conditional_reviewer_is_skipped_for_plain_change(self):
        self.assertEqual(lineup.select_lineup([file("docs/a.md")], LINEUP), [("0003", None), ("0001", None)])

    def test_file_name_calls_conditional_reviewer_in_order(self):
        chosen = lineup.select_lineup([file("scripts/generate-token.sh")], LINEUP)
        self.assertEqual([employee_id for employee_id, _ in chosen], ["0003", "0002", "0001"])
        self.assertIn("generate-token.sh（ファイル名）", chosen[1][1])

    def test_added_keyword_calls_conditional_reviewer(self):
        added = file("murel/x.py", "@@ -1 +1,2 @@\n x\n+import Subprocess")
        removed_only = file("murel/y.py", "@@ -1,2 +1 @@\n x\n-import subprocess")
        self.assertIn("「subprocess」を追加", lineup.select_lineup([added], LINEUP)[1][1])
        self.assertEqual(len(lineup.select_lineup([removed_only], LINEUP)), 2)


    def test_unreadable_patch_calls_conditional_reviewer(self):
        chosen = lineup.select_lineup([{"filename": "big.py"}], LINEUP)
        self.assertIn("差分を読めないため", chosen[1][1])


class ReadLineupTests(unittest.TestCase):
    def write(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "lineup.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def test_repository_lineup(self):
        data = lineup.read_lineup()
        self.assertEqual(data["order"][-1], "0001")
        self.assertEqual(list(data["conditional"]), ["0002"])

    def test_invalid_lineup_is_rejected(self):
        for data in ([], {"order": []}, {"order": [["0003"]], "conditional": {}},
                     {"order": ["٠٠٠٣"], "conditional": {}}, {"order": ["1"], "conditional": {}},
                     {"order": ["0003"], "conditional": {"0002": RULE}},
                     {"order": ["0002"], "conditional": {"0002": dict(RULE, keywords="x")}}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                lineup.read_lineup(self.write(data))



PR = {"number": 1, "head": {"sha": "b" * 40}, "base": {"sha": "a" * 40, "repo": {"private": True}}, "changed_files": 1,
      "title": "題名", "body": "説明"}


class SizeWarningTests(unittest.TestCase):
    def warnings(self, files, chosen):
        with unittest.mock.patch("murel.review.context.read_guidelines", return_value=[]):
            return lineup.size_warnings("o/r", PR, "token", files, chosen)

    def test_small_change_has_no_warning(self):
        self.assertEqual(self.warnings([file("a.py")], [("0003", None), ("0001", None)]), [])

    def test_large_change_warns_who_omits_what(self):
        big = "@@ -0,0 +1 @@\n+" + "x" * ai.MAX_REVIEW_INPUT_BYTES
        warning_list = self.warnings([file("a.py"), file("tests/test_a.py", big)], [("0003", None)])
        self.assertEqual(len(warning_list), 1)
        self.assertIn("WARNING: すず（0003）は、入力が大きいため、テスト・資料の差分 1 件を省きます", warning_list[0])

    def test_last_reviewer_is_estimated_with_most_previous_findings(self):
        near = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES - 10000)
        warning_list = self.warnings([file("a.py", near)], [("0003", None), ("0001", None)])
        self.assertEqual(len(warning_list), 1)
        self.assertIn("すみれ（0001）は、入力が大きいため（既出の指摘がいちばん多い場合）、既出の指摘を", warning_list[0])

    def test_change_that_cannot_fit_warns_it_will_stop(self):
        huge = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES + 10)
        warning_list = self.warnings([file("a.py", huge)], [("0003", None)])
        self.assertIn("止まります", warning_list[0])


class TargetTests(unittest.TestCase):
    def fetch(self, *response_list):
        with unittest.mock.patch("murel.review.engine.github_get", side_effect=response_list):
            return lineup.fetch_target("o/r", 1, "token")

    def test_returns_pr_and_files(self):
        file_list = [file("a.py")]
        self.assertEqual(self.fetch({"private": True}, PR, file_list, PR), (PR, file_list))

    def test_public_repository_stops(self):
        with self.assertRaisesRegex(ValueError, "非公開"):
            self.fetch({"private": False})

    def test_update_while_fetching_stops(self):
        for side in ("head", "base"):
            with self.subTest(side=side), self.assertRaisesRegex(ValueError, "更新"):
                self.fetch({"private": True}, PR, [file("a.py")], dict(PR, **{side: dict(PR[side], sha="c" * 40)}))

    def test_every_reviewer_is_pinned_to_the_same_commits(self):
        with unittest.mock.patch("subprocess.run") as run:
            run.return_value.returncode = 0
            lineup.run_reviews("o/r", PR, [("0003", None), ("0001", None)])
        self.assertEqual(run.call_count, 2)
        for call in run.call_args_list:
            command = call.args[0]
            self.assertEqual(command[command.index("--expected-head") + 1], PR["head"]["sha"])
            self.assertEqual(command[command.index("--expected-base") + 1], PR["base"]["sha"])


class ConfirmTests(unittest.TestCase):
    def test_yes_does_not_ask(self):
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertTrue(lineup.confirm(True, ask=self.fail))

    def test_no_terminal_without_yes_stops(self):
        with unittest.mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertFalse(lineup.confirm(False, ask=self.fail, interactive=False))
        self.assertIn("--yes", err.getvalue())

    def test_terminal_asks_and_only_yes_continues(self):
        for answer, expected in (("y", True), ("YES", True), ("", False), ("n", False)):
            with self.subTest(answer=answer):
                self.assertEqual(lineup.confirm(False, ask=lambda _: answer, interactive=True), expected)

    def test_publish_stops_before_ai_when_not_confirmed(self):
        with unittest.mock.patch("murel.review.engine.generate_token", return_value="token"), \
                unittest.mock.patch.object(lineup, "fetch_target", return_value=(PR, [file("a.py")])), \
                unittest.mock.patch.object(lineup, "size_warnings", return_value=["WARNING: 大きい"]), \
                unittest.mock.patch.object(lineup, "confirm", return_value=False), \
                unittest.mock.patch.object(lineup, "run_reviews") as run, \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(lineup.main(["1", "--repo", "o/r", "--publish"]), 1)
        run.assert_not_called()
        self.assertIn("WARNING: 大きい", out.getvalue())


if __name__ == "__main__":
    unittest.main()
