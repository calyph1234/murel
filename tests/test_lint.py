import io
import json
import re
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from murel import cli
from murel.lint import Finding, Source, to_json
from murel.lint import __main__ as lint_main
from murel.lint import dependency, python

LIBRARY = '''"""道具の集まり。"""
LIMIT = 3
SIZE: int = 2


def add(first, second=0, *, scale=1):
    """足す。"""
    return (first + second) * scale


def only(value, /, other=0):
    return value + other


def pack(*items, **options):
    return items, options


class Box:
    """箱。"""

    def __init__(self, size, color="白"):
        self.size = size

    def open(self):
        return self.size
'''


class LintTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "pkg").mkdir()
        (self.root / "pkg/__init__.py").write_text("")
        (self.root / "pkg/library.py").write_text(LIBRARY)

    def tearDown(self):
        self.tmp.cleanup()

    def commit(self, file_text=None):
        for name, text in (file_text or {}).items():
            (self.root / name).write_text(text)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "x"], check=True)

    def findings(self, caller):
        self.commit({"pkg/caller.py": caller})
        return python.check(Source(self.root))

    def test_correct_calls_have_no_findings(self):
        self.assertEqual(self.findings('''from pkg.library import add, pack, Box
from pkg import library
import pkg.library as lib
add(1)
add(1, 2, scale=3)
add(first=1, second=2)
pack(1, 2, 3, x=1)
Box(1, color="赤")
library.add(1, 2)
lib.Box(size=2)
values = [1, 2]
add(*values)
'''), [])

    def test_wrong_number_of_arguments(self):
        finding_list = self.findings("from pkg.library import add, Box\nadd()\nadd(1, 2, 3)\nBox()\n")
        message_list = [finding.message for finding in finding_list]
        self.assertEqual(message_list, ["pkg.library.add：必要な引数 first を渡していない",
                                        "pkg.library.add：順番で渡せるのは 2 個までだが、3 個渡している",
                                        "pkg.library.Box：必要な引数 size を渡していない"])
        self.assertEqual([finding.line for finding in finding_list], [2, 3, 4])
        self.assertEqual({finding.kind for finding in finding_list}, {python.KIND_ARGUMENTS})

    def test_unknown_or_duplicated_keyword(self):
        finding_list = self.findings("from pkg import library\nlibrary.add(1, colour=2)\nlibrary.add(1, first=1)\n")
        self.assertEqual([finding.message for finding in finding_list],
                         ["pkg.library.add：colour という引数はない", "pkg.library.add：first を、順番と名前の両方で渡している"])

    def test_positional_only_argument_passed_by_name(self):
        finding_list = self.findings("from pkg.library import only\nonly(1, other=2)\nonly(value=1)\n")
        self.assertEqual([(finding.line, finding.message) for finding in finding_list],
                         [(3, "pkg.library.only：value は順番でしか渡せないが、名前で渡している")])

    def test_missing_function_is_found(self):
        finding_list = self.findings("from pkg.library import remove\nfrom pkg import library\nlibrary.subtract(1)\n")
        self.assertEqual([(finding.line, finding.kind, finding.message) for finding in finding_list],
                         [(1, python.KIND_MISSING, "pkg.library に remove がない"),
                          (3, python.KIND_MISSING, "pkg.library に subtract がない")])

    def test_only_committed_files_are_read(self):
        self.commit({"pkg/caller.py": "from pkg.library import add\nadd(1)\n"})
        (self.root / "pkg/caller.py").write_text("from pkg.library import add\nadd()\n")
        self.assertEqual(python.check(Source(self.root)), [])

    def test_dynamic_modules_and_decorated_functions_are_skipped(self):
        self.commit({"pkg/old.py": "import sys\nfrom importlib import import_module\n"
                                   "sys.modules[__name__] = import_module('pkg.library')\n",
                     "pkg/deco.py": "import functools\n@functools.cache\ndef once(value):\n    return value\n"})
        self.assertEqual(self.findings("from pkg import old, deco\nold.anything()\ndeco.once()\n"), [])

    def test_unreadable_file_is_reported(self):
        finding_list = self.findings("def broken(:\n")
        self.assertEqual([(finding.path, finding.kind) for finding in finding_list], [("pkg/caller.py", python.KIND_SYNTAX)])

    def test_signatures_show_names_arguments_and_first_doc_line_only(self):
        self.commit()
        text = python.signatures(Source(self.root))
        self.assertIn("# pkg/library.py\n# 道具の集まり。\nLIMIT: ...\nSIZE: int\n", text)
        self.assertIn("def add(first, second=0, *, scale=1): ...  # 足す。", text)
        self.assertIn("class Box:  # 箱。\n    def __init__(self, size, color='白'): ...\n    def open(self): ...", text)
        self.assertNotIn("return", text)

    def test_command_output_and_exit_code(self):
        self.commit({"pkg/caller.py": "from pkg.library import add\nadd()\n"})
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(lint_main.main(["--path", str(self.root)]), lint_main.FOUND_EXIT)
        self.assertIn("pkg/caller.py:2　引数が合わない：", out.getvalue())
        self.assertIn("1 件見つかりました", out.getvalue())
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            lint_main.main(["--path", str(self.root), "--json"])
        self.assertEqual(json.loads(out.getvalue())[0]["kind"], python.KIND_ARGUMENTS)
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(lint_main.main(["--path", str(self.root), "--signatures"]), 0)
        self.assertIn("def add(", out.getvalue())

    def test_terminal_control_characters_are_shown_escaped(self):
        self.commit({"pkg/evil.py": 'def trick():\n    """\x1b[2J\x9b消す\x07"""\n'})
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            lint_main.main(["--path", str(self.root), "--signatures"])
        self.assertIn("def trick(): ...  # \\x1b[2J\\x9b消す\\x07", out.getvalue())
        self.assertIsNone(re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", out.getvalue()))
        finding = Finding("a\x1b.py", 1, "種類", "内容\x9b")
        self.assertEqual(json.loads(to_json([finding]))[0]["path"], "a\x1b.py")
        self.assertIsNone(re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", to_json([finding])))

    def test_this_repository_has_no_findings(self):
        self.assertEqual(python.check(Source(Path(__file__).resolve().parents[1])), [])

    def test_finding_text_and_cli(self):
        self.assertEqual(Finding("a.py", 3, "種類", "内容").text(), "a.py:3　種類：内容")
        self.assertEqual(cli.translate("lint", ["--json"])[1:], ["-m", "murel.lint", "--json"])


RULE = """{"package": "app", "layers": [
  {"name": "土台", "parts": ["base"]},
  {"name": "仕事", "parts": ["work", "other"]},
  {"name": "入口", "parts": ["cli"]}]}"""


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "app/work").mkdir(parents=True)
        self.file_text = {"app/__init__.py": "", "app/base.py": "", "app/cli.py": "from app.work import run\n\n\ndef main():\n    pass\n",
                          "app/work/__init__.py": "", "app/work/run.py": "", "app/other.py": "",
                          "lint_rules.json": RULE}

    def tearDown(self):
        self.tmp.cleanup()

    def run_lint(self, file_text=None):
        for name, text in {**self.file_text, **(file_text or {})}.items():
            (self.root / name).write_text(text)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "x"], check=True)
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch("sys.stdout", out), unittest.mock.patch("sys.stderr", err):
            code = lint_main.main(["--path", str(self.root), "--json"])
        return code, json.loads(out.getvalue()) if out.getvalue() else []

    def test_following_the_layers_has_no_findings(self):
        self.assertEqual(self.run_lint({"app/work/run.py": "from app import base\nfrom .. import other\n"}), (0, []))

    def test_upward_dependency_is_found_even_inside_a_function(self):
        code, finding_list = self.run_lint({"app/work/run.py": "def go():\n    from ..cli import main\n",
                                            "app/base.py": "import app.work.run\n"})
        self.assertEqual(code, lint_main.FOUND_EXIT)
        self.assertEqual([(item["path"], item["line"], item["kind"], item["message"]) for item in finding_list], [
            ("app/base.py", 1, dependency.KIND_UPWARD, "base（1段目 土台）が work（2段目 仕事）を使っている"),
            ("app/work/run.py", 2, dependency.KIND_UPWARD, "work（2段目 仕事）が cli（3段目 入口）を使っている"),
            ("app/work/run.py", 2, dependency.KIND_CYCLE, "work → cli → work")])

    def test_unassigned_part_is_found(self):
        code, finding_list = self.run_lint({"app/cache.py": ""})
        self.assertEqual([(item["path"], item["kind"]) for item in finding_list],
                         [("app/cache.py", dependency.KIND_UNASSIGNED)])

    def test_cycle_in_the_same_layer_is_found(self):
        code, finding_list = self.run_lint({"app/other.py": "from app.work import run\n",
                                            "app/work/run.py": "from app import other\n"})
        self.assertEqual([(item["path"], item["line"], item["message"]) for item in finding_list],
                         [("app/work/run.py", 1, "work → other → work")])

    def test_broken_rules_stop_with_a_message(self):
        for text, message in (("{", "読めません"), (RULE.replace('"other"]', '"other", "base"]'), "2つの段"),
                              (RULE.replace('"other"]', '"other", "ghost"]'), "ない部品"),
                              (RULE.replace('"app"', '1'), "package は"), (RULE.replace('"base"]', '2]'), "name と parts"),
                              (RULE.replace('["base"]', '""'), "一覧（[ ]）")):
            with self.subTest(message=message):
                (self.root / "lint_rules.json").write_text(text)
                with self.assertRaises(dependency.RuleError) as raised:
                    self.run_lint({"lint_rules.json": text})
                self.assertIn(message, str(raised.exception))

    def test_dotted_package_name(self):
        self.assertEqual(python.part_of("foo.bar.cli", "foo.bar"), "cli")
        self.assertEqual(python.part_of("foo.bar.review.ai", "foo.bar"), "review")
        self.assertIsNone(python.part_of("foo.barn.cli", "foo.bar"))
        self.assertIsNone(python.part_of("foo.bar", "foo.bar"))

    def test_without_rule_file_layers_are_not_checked(self):
        self.file_text.pop("lint_rules.json")
        self.assertEqual(self.run_lint({"app/base.py": "from app import cli\n"}), (0, []))

    def test_this_repository_puts_every_part_in_a_layer_without_cycles(self):
        source = Source(Path(__file__).resolve().parents[1])
        rule = dependency.read_rule(source)
        finding_list = dependency.check(rule, python.parts(source, rule.package),
                                        python.dependencies(source, rule.package))
        self.assertEqual([finding for finding in finding_list if finding.kind != dependency.KIND_UPWARD], [])


if __name__ == "__main__":
    unittest.main()
