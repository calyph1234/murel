import json
import tempfile
import unittest
from pathlib import Path

from murel.lint import MemorySource
from murel.review import ai
from murel.review.fact import long_function


def function(name, line_count):
    return f"def {name}():\n" + "    pass\n" * (line_count - 1)


def collect(text, added_lines, path="a.py"):
    return long_function.collect(MemorySource({path: text}), {path: added_lines})


class LongFunctionTests(unittest.TestCase):
    def test_only_functions_of_the_limit_or_longer_are_listed(self):
        limit = long_function.MIN_LINE_COUNT
        self.assertEqual(collect(function("short", limit - 1), {1}), [])
        self.assertEqual(collect(function("long", limit), {3, 2}),
                         [{"path": "a.py", "name": "long", "line_count": limit, "first_added_line": 2,
                           "source": function("long", limit).rstrip("\n")}])

    def test_functions_without_added_lines_are_not_listed(self):
        text = function("first", 60) + function("second", 70)
        self.assertEqual([item["name"] for item in collect(text, {61})], ["second"])

    def test_longest_functions_are_kept_within_the_limit(self):
        count = long_function.MAX_FUNCTION_COUNT + 1
        text = "".join(function(f"run_{number}", 50 + number) for number in range(count))
        result = collect(text, set(range(1, 5000)))
        self.assertEqual(len(result), long_function.MAX_FUNCTION_COUNT)
        self.assertEqual((result[0]["name"], result[-1]["name"]), (f"run_{count - 1}", "run_1"))

    def test_methods_and_async_functions_are_counted(self):
        text = "class Box:\n    async def run(self):\n" + "        pass\n" * 59
        self.assertEqual([(item["name"], item["line_count"]) for item in collect(text, {5})], [("run", 60)])

    def test_unreadable_and_other_files_are_skipped(self):
        self.assertEqual(collect("def broken(:\n", {1}), [])
        self.assertEqual(collect("{}", {1}, path="lint_rules.json"), [])


class FactListTests(unittest.TestCase):
    def test_unknown_fact_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "viewpoints.json"
            for value in (["long_functoin"], "long_function", [1], [["long_function"]]):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "fact_list"):
                    path.write_text(json.dumps({"0015": {"viewpoint": "原則。", "fact_list": value}}), encoding="utf-8")
                    ai.read_viewpoint("0015", path)


if __name__ == "__main__":
    unittest.main()
