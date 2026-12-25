
import unittest

from murel.review.publish import build_review_payload


class TestReviewPublish(unittest.TestCase):

    def setUp(self):
        self.commit_id = "a" * 40

        self.files = [
            {
                "filename": "calculator.js",
                "patch": "@@ -0,0 +1 @@\n+divide(10, 0);",
            }
        ]

        self.review = {
            "summary": "レビュー結果",
            "findings": [
                {
                    "severity": "warning",
                    "path": "calculator.js",
                    "line": 1,
                    "body": "例外処理が必要です",
                    "suggestion": None,
                }
            ],
        }

    def build(self):
        return build_review_payload(
            self.review,
            self.files,
            self.commit_id,
        )

    def test_event_is_comment(self):
        self.assertEqual(
            self.build()["event"],
            "COMMENT",
        )

    def test_commit_id(self):
        self.assertEqual(
            self.build()["commit_id"],
            self.commit_id,
        )

    def test_inline_comment(self):
        comment = self.build()["comments"][0]

        self.assertEqual(comment["path"], "calculator.js")
        self.assertEqual(comment["line"], 1)
        self.assertEqual(comment["side"], "RIGHT")

    def test_suggestion(self):
        self.review["findings"][0]["suggestion"] = (
            "divide(10, 2);"
        )

        comment = self.build()["comments"][0]

        self.assertIn(
            "```suggestion\ndivide(10, 2);\n```",
            comment["body"],
        )

    def test_invalid_target(self):
        self.review["findings"][0]["line"] = 999

        with self.assertRaises(ValueError):
            self.build()

    def test_invalid_review(self):
        self.review["summary"] = ""

        with self.assertRaises(ValueError):
            self.build()

    def test_empty_findings(self):
        self.review["findings"] = []

        self.assertEqual(
            self.build()["comments"],
            [],
        )


if __name__ == "__main__":
    unittest.main()
