import collections
import unittest
import urllib.error
from unittest.mock import patch

from murel.review import adoption

HEAD = "a" * 40
OLD = "b" * 40


def thread(employee_id, sha, body="**[warning]**\n\n指摘"):
    return {"id": 1, "employee": employee_id, "path": "x.py", "line": 3, "commit": sha, "body": body, "reply_list": []}


class CountTests(unittest.TestCase):
    def count(self, thread_list, changed):
        counter = collections.defaultdict(collections.Counter)
        with patch.object(adoption, "collect_threads", return_value=thread_list), \
                patch.object(adoption, "line_changed", side_effect=changed):
            adoption.count_pr("o/r", 5, "t", counter, HEAD)
        return counter

    def test_changed_unchanged_and_last_commit(self):
        thread_list = [thread("0003", OLD), thread("0003", OLD, "**[info]**\n\n好み"), thread("0003", HEAD)]
        counter = self.count(thread_list, [True, False])
        self.assertEqual(counter["0003"], collections.Counter({("warning", adoption.CHANGED): 1,
                                                               ("info", adoption.UNCHANGED): 1,
                                                               ("warning", adoption.LAST_COMMIT): 1}))
        line = adoption.report_lines(counter, {"0003": "すず"})[0]
        self.assertIn("すず（No.0003）：2件中1件が反映", line)
        self.assertIn("warning 1件中1件、info 1件中0件", line)
        self.assertIn("最後のコミットへの指摘 1件", line)

    def test_only_issue_numbers_are_skipped(self):
        not_found = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
        with patch.object(adoption, "github_get", side_effect=[not_found, {"number": 7}]):
            self.assertIsNone(adoption.pr_head("o/r", 7, "t"))
        # 権限がないなど、Issue としても取れない 404 は止める。
        with patch.object(adoption, "github_get", side_effect=[not_found, not_found]), \
                self.assertRaises(urllib.error.HTTPError):
            adoption.pr_head("o/r", 7, "t")

    def test_range_is_limited(self):
        with patch("sys.stderr"), self.assertRaises(SystemExit):
            adoption.main(["1", str(adoption.MAX_PR_RANGE + 1), "--repo", "o/r"])

    def test_public_repository_stops(self):
        with patch.object(adoption, "generate_token", return_value="t"), \
                patch("murel.review.engine.github_get", return_value={"private": False}), \
                self.assertRaisesRegex(ValueError, "非公開"):
            adoption.main(["1", "1", "--repo", "o/r"])

    def test_severity_unknown(self):
        self.assertEqual(adoption.severity_of("本文だけ"), adoption.UNKNOWN_SEVERITY)


if __name__ == "__main__":
    unittest.main()
