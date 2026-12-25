import unittest

from murel.employees.registry import MARKER_PATTERN, is_employee_id, marker
from murel.integrations.github_api import is_commit_sha
from murel.review import argue


class SharedFormatTests(unittest.TestCase):
    def test_employee_id(self):
        self.assertTrue(is_employee_id("0015"))
        for value in ("15", "00015", "٠٠١٥", 15, None):
            with self.subTest(value=value):
                self.assertFalse(is_employee_id(value))

    def test_commit_sha(self):
        self.assertTrue(is_commit_sha("a" * 40))
        for value in ("A" * 40, "a" * 39, None):
            with self.subTest(value=value):
                self.assertFalse(is_commit_sha(value))

    def test_marker_round_trip(self):
        self.assertEqual(MARKER_PATTERN.match(marker("0015") + "\n本文").group(1), "0015")

    def test_argue_instructions_follow_limits(self):
        self.assertIn(f"最大{argue.MAX_REPLIES}件", argue.INSTRUCTIONS)
        self.assertIn(f"{argue.REPLY_TARGET_CHARS}字程度", argue.INSTRUCTIONS)


if __name__ == "__main__":
    unittest.main()
