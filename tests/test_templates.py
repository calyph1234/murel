import io
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from murel import cli, templates
from murel.employees.casting import read_casting
from murel.employees.registry import select_employee
from murel.templates import Variable

TABLE = {"title": Variable("題名", lambda context: context["title"]),
         "count": Variable("件数", lambda context: context["count"])}


class TemplateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        (self.directory / "sample").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text):
        (self.directory / "sample/text.md").write_text(text, encoding="utf-8")

    def render(self, context=None):
        return templates.render("sample/text", TABLE, context or {"title": "題", "count": 3}, self.directory)

    def test_memo_is_not_in_body(self):
        self.write("---\n名前: sample/text\n使う場所: テスト\n---\n# {{title}}\n{{ count }}件\n")
        self.assertEqual(self.render(), "# 題\n3件\n")

    def test_deleted_variable_is_simply_not_shown(self):
        # 印を消すのは自由。その値は出ないだけで、取り出しもしない。
        self.write("# 固定の題名\n")
        broken = {"title": Variable("題名", lambda context: 1 / 0)}
        self.assertEqual(templates.render("sample/text", broken, {}, self.directory), "# 固定の題名\n")

    def test_unknown_variable_names_the_wrong_one(self):
        self.write("# {{titel}} {{count}} {{日付}}\n")
        with self.assertRaises(ValueError) as caught:
            self.render()
        self.assertIn("{{titel}}", str(caught.exception))
        self.assertIn("{{日付}}", str(caught.exception))
        self.assertNotIn("{{count}}", str(caught.exception))
        self.assertIn("staff templates sample/text", str(caught.exception))

    def test_edited_template_changes_output(self):
        self.write("# {{title}}\n")
        self.assertEqual(self.render(), "# 題\n")
        self.write("件数は {{count}}、題名は「{{title}}」\n")
        self.assertEqual(self.render(), "件数は 3、題名は「題」\n")

    def test_single_braces_are_left_as_text(self):
        # 指示文には JSON の例など、ふつうの { } が出てくる。
        self.write('{"title": "{{title}}"}\n')
        self.assertEqual(self.render(), '{"title": "題"}\n')

    def test_empty_sections_do_not_leave_many_blank_lines(self):
        self.write("# A\n\n{{title}}\n\n\n\n# B\n")
        self.assertEqual(self.render({"title": "", "count": 0}), "# A\n\n# B\n")

    def test_unclosed_memo_and_bad_name_are_rejected(self):
        self.write("---\n名前: x\n本文\n")
        with self.assertRaises(ValueError):
            self.render()
        with self.assertRaises(ValueError):
            templates.template_path("../secret")

    def test_every_template_file_has_a_table_and_uses_only_listed_variables(self):
        tables = templates.collect_tables()
        files = {str(path.relative_to(templates.TEMPLATE_DIR).with_suffix(""))
                 for path in templates.TEMPLATE_DIR.rglob("*.md")}
        self.assertEqual(files, set(tables))
        for name, table in tables.items():
            memo, body = templates.split_memo(templates.template_path(name).read_text(encoding="utf-8"))
            self.assertIn(f"staff templates {name}", memo)
            self.assertLessEqual(set(templates.PLACEHOLDER.findall(body)), set(table), name)
            # 変数の一覧はコードだけが正本。メモに書き写さない。
            for variable_name in table:
                self.assertNotIn("{{" + variable_name + "}}", memo, name)

    def test_command_lists_templates_and_variables(self):
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(templates.main([]), 0)
        self.assertIn("inspect/result", out.getvalue())
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(templates.main(["inspect/result-finding"]), 0)
        self.assertIn("{{evidence}}　確かめた事実", out.getvalue())
        with unittest.mock.patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            templates.main(["inspect/nothing"])

    def use_copy(self):
        """リポジトリの templates/ を一時フォルダに写す（試すときのフォルダの代わり）。"""
        self.addCleanup(setattr, templates, "active_directory", None)
        for path in templates.TEMPLATE_DIR.rglob("*.md"):
            target = self.directory / path.relative_to(templates.TEMPLATE_DIR)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        return self.directory / "inspect"

    def test_check_all_lists_every_problem(self):
        folder = self.use_copy()
        (folder / "result.md").write_text("{{sumary}}\n", encoding="utf-8")
        (folder / "common.md").unlink()
        with self.assertRaises(ValueError) as caught:
            templates.check_all(templates.collect_tables(), self.directory)
        self.assertIn("{{sumary}}", str(caught.exception))
        self.assertIn("inspect/common がありません", str(caught.exception))
        templates.check_all(templates.collect_tables())  # リポジトリの templates/ は問題なし

    def test_linked_template_is_not_read(self):
        secret = self.directory / "secret.txt"
        secret.write_text("鍵の代わり\n", encoding="utf-8")
        (self.directory / "sample/text.md").symlink_to(secret)
        with self.assertRaises(ValueError) as caught:
            self.render()
        self.assertIn("リンク", str(caught.exception))
        self.assertNotIn("鍵の代わり", str(caught.exception))

    def test_template_through_linked_folder_is_not_read(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "text.md").write_text("鍵の代わり\n", encoding="utf-8")
        (self.directory / "sample").rmdir()
        (self.directory / "sample").symlink_to(outside.name, target_is_directory=True)
        with self.assertRaises(ValueError) as caught:
            self.render()
        self.assertIn("フォルダの外", str(caught.exception))
        self.assertNotIn("鍵の代わり", str(caught.exception))

    def test_swapped_folder_after_check_is_not_read(self):
        # 確かめたあと読むまでの間に、途中のフォルダをリンクに差し替えられても、読まない。
        self.write("{{title}}\n")
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (Path(outside.name) / "text.md").write_text("鍵の代わり\n", encoding="utf-8")
        real_open = os.open

        def swap_then_open(path, *args, **kwargs):
            (self.directory / "sample/text.md").unlink()
            (self.directory / "sample").rmdir()
            (self.directory / "sample").symlink_to(outside.name, target_is_directory=True)
            return real_open(path, *args, **kwargs)

        with unittest.mock.patch.object(templates.os, "open", swap_then_open), self.assertRaises(ValueError) as caught:
            self.render()
        self.assertIn("フォルダの外", str(caught.exception))

    def test_use_directory_reads_from_the_given_folder(self):
        folder = self.use_copy()
        (folder / "result-no-change.md").write_text("試し：{{no_change_reason}}\n", encoding="utf-8")
        templates.use_directory(self.directory)
        table = templates.collect_tables()["inspect/result-no-change"]
        self.assertEqual(templates.render("inspect/result-no-change", table, {"reason": "十分"}), "試し：十分\n")
        with self.assertRaises(ValueError):
            templates.use_directory(self.directory / "nothing")

    def test_preview_shows_sample_without_ai_for_every_template(self):
        samples = templates.collect("TEMPLATE_SAMPLES")
        self.assertEqual(set(samples), set(templates.collect_tables()))
        for name in samples:
            with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(templates.main([name, "--preview"]), 0)
            self.assertNotIn("{{", out.getvalue(), name)
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            templates.main(["inspect/result", "--preview"])
        self.assertIn("## 要確認の候補", out.getvalue())
        self.assertIn("（見本）", out.getvalue())

    def test_preview_uses_edited_folder(self):
        folder = self.use_copy()
        (folder / "result.md").write_text("担当 {{employee_name}}\n", encoding="utf-8")
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            templates.main(["inspect/result", "--preview", "--template-dir", str(self.directory)])
        # 見本の担当は、配役の refactoring（ID は直接書かない）。
        name = select_employee(read_casting()["inspect"]["refactoring"])["name"]
        self.assertEqual(out.getvalue(), f"担当 {name}\n")

    def test_cli_runs_module(self):
        self.assertEqual(cli.translate("templates", ["inspect/result"])[1:],
                         ["-m", "murel.templates", "inspect/result"])


if __name__ == "__main__":
    unittest.main()
