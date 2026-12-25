import io
import json
import pathlib
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from unittest.mock import patch

from murel import cli, pricing
from murel.employees.registry import select_employee
from murel.review import ai, engine, lineup

FILES = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]
GOOD = {"default_model": "a", "price": {"a": {"input": 1, "cached_input": 0.1, "output": 2},
                                        "b": {"input": 1, "cached_input": 0.1, "output": 2, "reasoning": False}},
        "employee_model": {"0015": "b"}}


class ModelsFileTests(unittest.TestCase):
    def read(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "models.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return pricing.read_models(path)

    def test_good_file_is_read(self):
        self.assertEqual(self.read(GOOD)["employee_model"], {"0015": "b"})

    def test_broken_files_are_refused(self):
        for data in (dict(GOOD, default_model="z"), dict(GOOD, employee_model={"0015": "z"}),
                     dict(GOOD, default_model=["a"]), dict(GOOD, employee_model={"0015": {"name": "b"}}),
                     dict(GOOD, price={"a": {"input": 1, "output": 2}}),
                     dict(GOOD, price={"a": {"input": -1, "cached_input": 0, "output": 2}}),
                     dict(GOOD, price={"a": {"input": "1", "cached_input": 0, "output": 2}}),
                     dict(GOOD, price={"a": {"input": 1, "cached_input": 0, "output": 2, "reasoning": "no"}})):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.read(data)

    def test_this_repository_settings(self):
        self.assertEqual(pricing.DEFAULT_MODEL, "gpt-6-luna")
        # まめも 12/24 から既定のモデル。担当ごとのモデルは今はない。
        self.assertEqual(pricing.EMPLOYEE_MODEL, {})
        self.assertEqual(pricing.model_for("0015"), "gpt-6-luna")
        self.assertEqual(pricing.NON_REASONING_MODEL_LIST, {"gpt-4o-mini"})
        self.assertEqual(ai.MODEL, pricing.DEFAULT_MODEL)


PR = {"number": 5, "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}


class ModelOptionTests(unittest.TestCase):
    # 担当ごとのモデルの仕組みは残すので、見本の割り当てで試す。
    @patch.dict(pricing.EMPLOYEE_MODEL, {"0015": "gpt-4o-mini"})
    def test_override_applies_only_to_reviewers_without_their_own_model(self):
        suzu = ai.build_request(FILES, employee=select_employee("0003"), model="gpt-6.1-terra")
        mame = ai.build_request(FILES, employee=select_employee("0015"), model="gpt-6.1-terra")
        self.assertEqual(suzu["model"], "gpt-6.1-terra")
        self.assertEqual(suzu["reasoning"], {"effort": "low"})
        self.assertEqual(mame["model"], "gpt-4o-mini")
        self.assertEqual(ai.build_request(FILES, employee=select_employee("0003"))["model"], "gpt-6-luna")

    def test_unknown_model_is_refused_before_any_call(self):
        with self.assertRaisesRegex(ValueError, "price にないモデル"):
            pricing.model_for("0003", "gpt-unknown")
        for module, argv in ((engine, ["owner/repo", "1", "--ai", "--model", "gpt-unknown"]),
                             (lineup, ["1", "--repo", "owner/repo", "--model", "gpt-unknown"])):
            with self.subTest(module=module.__name__), patch("sys.stderr", new_callable=io.StringIO) as err:
                with self.assertRaises(SystemExit):
                    module.parse_args(argv)
                self.assertIn("price にないモデル", err.getvalue())

    def test_review_model_needs_ai(self):
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            engine.parse_args(["owner/repo", "1", "--model", "gpt-6.1-terra"])

    def test_lineup_passes_the_model_to_each_review(self):
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertEqual(lineup.run_reviews("owner/repo", PR, [("0003", None), ("0015", None)], "gpt-6.1-terra"), 0)
        self.assertEqual([call.args[0][-2:] for call in run.call_args_list], [["--model", "gpt-6.1-terra"]] * 2)
        with patch("subprocess.run") as run:
            run.return_value.returncode = 0
            lineup.run_reviews("owner/repo", PR, [("0003", None)])
        self.assertNotIn("--model", run.call_args.args[0])

    def test_lineup_stops_at_the_first_failed_review(self):
        # 途中の担当が失敗したら、その終了コードを返し、あとの担当は起動しない。
        with patch("subprocess.run") as run, patch("sys.stderr", new_callable=io.StringIO) as err:
            run.side_effect = [unittest.mock.Mock(returncode=0), unittest.mock.Mock(returncode=3)]
            code = lineup.run_reviews("owner/repo", PR, [("0003", None), ("0004", None), ("0001", None)])
        self.assertEqual(code, 3)
        self.assertEqual([call.args[0][call.args[0].index("--employee") + 1] for call in run.call_args_list],
                         ["0003", "0004"])
        self.assertIn("0004 のレビューで止まりました", err.getvalue())

    def test_built_commands_are_accepted_by_the_review(self):
        # 組み立てたコマンドを、実際にレビューの本体の引数の読み方に通す（#81 では cli が --model を知らず止まった）。
        command = lineup.review_command("owner/repo", PR, "0003", "gpt-6.1-terra")
        self.assertEqual(command[1:3], ["-m", "murel.review.engine"])
        args, _, _ = engine.parse_args(command[3:])
        self.assertEqual((args.employee, args.model, args.ai, args.publish), ("0003", "gpt-6.1-terra", True, True))
        self.assertEqual((args.pr_number, args.expected_head, args.expected_base), (5, "a" * 40, "b" * 40))
        for argv in (["5", "--repo", "owner/repo", "--execute", "--employee", "0003", "--model", "gpt-6.1-terra"],
                     ["5", "--repo", "owner/repo", "--model", "gpt-6.1-terra", "--publish"]):
            with self.subTest(argv=argv):
                translated = cli.translate("review", argv)
                args, _, _ = engine.parse_args(translated[3:])
                self.assertEqual(args.model, "gpt-6.1-terra")
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            cli.translate("review", ["5", "--repo", "owner/repo", "--model", "gpt-6.1-terra"])

    def test_lineup_does_not_go_through_cli(self):
        self.assertNotIn("murel.cli", pathlib.Path(lineup.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
