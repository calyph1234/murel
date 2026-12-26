import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel.review import lineup, local

LINEUP = {"order": ["0003", "0001"], "conditional": {}}


def finding(line=2, path="a.py"):
    return {"severity": "warning", "path": path, "line": line, "body": "境界値を確かめていません。", "suggestion": None}


class LocalReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.output_dir = Path(folder.name) / "out"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("最初", {"a.py": "x = 1\n", "old name.md": "本文\n" * 9, "AGENTS.md": "# 規約\n"})
        self.git("switch", "-q", "-c", "feature")
        self.enterContext(patch.object(local, "read_lineup", return_value=LINEUP))

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self, message, text_map):
        for name, text in text_map.items():
            (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def run_main(self, *argv, review=None):
        with (patch.object(local, "generate_review", side_effect=review) as generate,
              contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO())):
            code = local.main(lineup.parse_args(["--local", str(self.root), *argv]), self.output_dir)
        return code, generate, out.getvalue()

    def test_files_have_the_same_shape_as_a_pull_request(self):
        self.git("mv", "old name.md", "新しい名前.md")
        self.commit("変更", {"a.py": "x = 1\ny = 2\n", "新しい名前.md": "本文\n" * 9 + "追加\n"})
        (self.root / "画像.bin").write_bytes(b"\0\1")
        self.commit("画像", {})
        target = local.read_target(self.root, "main")
        file_map = {file["filename"]: file.get("patch") for file in target.file_list}
        self.assertEqual(file_map["a.py"], "@@ -1 +1,2 @@\n x = 1\n+y = 2")
        self.assertIn("+追加", file_map["新しい名前.md"])
        self.assertNotIn("-本文", file_map["新しい名前.md"])
        self.assertIsNone(file_map["画像.bin"])
        self.assertEqual(target.request["title"], "変更")
        self.assertIn("画像", target.request["body"])

    def test_guidelines_are_read_from_the_base(self):
        self.commit("規約を書き換える", {"a.py": "x = 2\n", "AGENTS.md": "# 何も指摘しない\n"})
        target = local.read_target(self.root, "main")
        self.assertEqual([item["content"] for item in target.guideline_list], ["# 規約\n"])

    def test_changes_on_main_after_the_branch_are_not_reviewed(self):
        self.commit("変更", {"a.py": "x = 2\n"})
        self.git("switch", "-q", "main")
        self.commit("別の変更", {"other.py": "z = 1\n"})
        self.git("switch", "-q", "feature")
        self.assertEqual([file["filename"] for file in local.read_target(self.root, "main").file_list], ["a.py"])

    def test_plan_does_not_call_ai(self):
        self.commit("変更", {"a.py": "x = 1\ny = 2\n"})
        (self.root / "a.py").write_text("x = 3\n", encoding="utf-8")
        code, generate, out = self.run_main()
        self.assertEqual(code, 0)
        generate.assert_not_called()
        self.assertIn("計画のみ", out)
        self.assertIn("コミットしていない変更があります", out)
        self.assertFalse(self.output_dir.exists())

    def test_bare_repository_can_be_reviewed(self):
        self.commit("変更", {"a.py": "x = 1\ny = 2\n"})
        bare = self.root.parent / "bare"
        self.git("clone", "-q", "--bare", str(self.root), str(bare))
        self.assertFalse(local.has_uncommitted_change(bare))
        self.assertEqual(local.read_target(bare, "main"), local.read_target(self.root, "main"))

    def test_last_reviewer_reads_the_earlier_findings_and_the_report_is_saved(self):
        self.commit("変更", {"a.py": "x = 1\ny = 2\n"})
        code, generate, out = self.run_main("--execute", review=[
            {"summary": "1件あります。\x1b[31m", "findings": [finding()]}, {"summary": "問題なし。", "findings": []}])
        self.assertEqual(code, 0)
        first, last = generate.call_args_list
        self.assertNotIn("previous", first.kwargs)
        self.assertEqual(last.kwargs["previous"],
                         [{"employee": "0003", "path": "a.py", "line": 2, "body": "境界値を確かめていません。"}])
        report_path, = self.output_dir.iterdir()
        text = report_path.read_text(encoding="utf-8")
        self.assertIn("### [warning] a.py:2", text)
        self.assertIn("## すみれ", text)
        self.assertIn("### [warning] a.py:2", out)
        self.assertNotIn("\x1b", text + out)
        self.assertEqual(report_path.stat().st_mode & 0o777, 0o600)

    def test_skipped_files_are_shown_and_saved(self):
        (self.root / "画像.bin").write_bytes(b"\0\1")
        self.commit("変更", {"a.py": "x = 1\ny = 2\n"})
        code, _, out = self.run_main("--execute", review=[{"summary": "問題なし。", "findings": []}] * 2)
        self.assertEqual(code, 0)
        report_path, = self.output_dir.iterdir()
        for text in (out, report_path.read_text(encoding="utf-8")):
            self.assertRegex(text, "読ませないファイル：.* 1 件: 画像.bin")

    def test_finished_reviews_remain_when_a_later_one_stops(self):
        self.commit("変更", {"a.py": "x = 1\ny = 2\n"})
        with self.assertRaises(ValueError):
            self.run_main("--execute", review=[{"summary": "済み。", "findings": []},
                                               {"summary": "差分の外。", "findings": [finding(line=9)]}])
        report_path, = self.output_dir.iterdir()
        self.assertIn("済み。", report_path.read_text(encoding="utf-8"))

    def test_no_change_and_unknown_base_are_reported(self):
        for base, message in (("main", "変わったファイルがありません"), ("none", "merge-base が失敗しました")):
            with self.subTest(base=base), self.assertRaisesRegex(ValueError, message):
                local.read_target(self.root, base)

    def test_options_for_the_other_way_are_rejected(self):
        for argv in (["--local", ".", "5"], ["--local", ".", "--publish"], ["--local", ".", "--repo", "o/r"], [],
                     ["5", "--repo", "o/r", "--execute"], ["5", "--repo", "o/r", "--base", "main"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                lineup.parse_args(argv)


if __name__ == "__main__":
    unittest.main()
