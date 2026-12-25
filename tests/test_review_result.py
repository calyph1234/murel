
import unittest

from murel.review.validation import validate_review


class TestReviewResult(unittest.TestCase):

    def setUp(self):
        self.review = {
            "summary": "レビュー結果",
            "findings": [
                {
                    "severity": "warning",
                    "path": "calculator.js",
                    "line": 8,
                    "body": "例外処理が必要です",
                    "suggestion": None,
                }
            ],
        }

    def test_valid_review(self):
        self.assertEqual(
            validate_review(self.review),
            self.review,
        )

    def test_empty_findings(self):
        self.review["findings"] = []
        validate_review(self.review)

    def test_invalid_severity(self):
        self.review["findings"][0]["severity"] = "unknown"

        with self.assertRaises(ValueError):
            validate_review(self.review)

    def test_invalid_line(self):
        self.review["findings"][0]["line"] = -1

        with self.assertRaises(ValueError):
            validate_review(self.review)

    def test_unknown_field(self):
        self.review["command"] = "unexpected"

        with self.assertRaises(ValueError):
            validate_review(self.review)

    def test_too_many_findings(self):
        self.review["findings"] *= 21

        with self.assertRaises(ValueError):
            validate_review(self.review)


if __name__ == "__main__":
    unittest.main()
