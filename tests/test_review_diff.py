
import unittest

from murel.review.diff import (
    get_added_lines,
    validate_review_targets,
)


class TestReviewDiff(unittest.TestCase):

    def setUp(self):
        self.files = [
            {
                "filename": "calculator.js",
                "patch": (
                    "@@ -1,3 +1,4 @@\n"
                    " function divide(a, b) {\n"
                    "-    return a / b;\n"
                    "+    if (b === 0) throw new Error();\n"
                    "+    return a / b;\n"
                    " }\n"
                ),
            }
        ]

        self.review = {
            "summary": "レビュー結果",
            "findings": [
                {
                    "severity": "warning",
                    "path": "calculator.js",
                    "line": 2,
                    "body": "例外処理を確認してください",
                    "suggestion": None,
                }
            ],
        }

    def test_added_lines(self):
        lines = get_added_lines(self.files[0]["patch"])
        self.assertEqual(lines, {2, 3})

    def test_valid_target(self):
        validate_review_targets(self.review, self.files)

    def test_unknown_file(self):
        self.review["findings"][0]["path"] = "unknown.js"

        with self.assertRaises(ValueError):
            validate_review_targets(self.review, self.files)

    def test_unchanged_line(self):
        self.review["findings"][0]["line"] = 1

        with self.assertRaises(ValueError):
            validate_review_targets(self.review, self.files)

    def test_nonexistent_line(self):
        self.review["findings"][0]["line"] = 99999

        with self.assertRaises(ValueError):
            validate_review_targets(self.review, self.files)

    def test_missing_patch(self):
        del self.files[0]["patch"]

        with self.assertRaises(ValueError):
            validate_review_targets(self.review, self.files)

    def test_multiple_hunks(self):
        patch = (
            "@@ -1,1 +1,2 @@\n"
            " unchanged\n"
            "+added\n"
            "@@ -10,1 +11,2 @@\n"
            " unchanged\n"
            "+added\n"
        )

        self.assertEqual(
            get_added_lines(patch),
            {2, 12},
        )


if __name__ == "__main__":
    unittest.main()
