import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from murel import paths
from murel.paths import PROJECT_ROOT


class PrivateDirTests(unittest.TestCase):
    def read(self, value):
        environment = {**os.environ, "PYTHONPATH": str(PROJECT_ROOT), "HOME": "/home/you", "MUREL_PRIVATE_DIR": value}
        code = "from murel.paths import PRIVATE_DIR; from murel.operations.usage import ROOT; print(PRIVATE_DIR, ROOT)"
        return subprocess.run([sys.executable, "-c", code], env=environment, check=True, capture_output=True,
                              text=True).stdout.split()

    def test_private_folder_can_be_changed_by_environment(self):
        self.assertEqual(self.read("/srv/secret"), ["/srv/secret", "/srv/secret/usage"])

    def test_default_is_outside_the_repository(self):
        private_dir, _ = self.read("")
        self.assertEqual(private_dir, "/home/you/.config/murel")
        self.assertFalse(Path(private_dir).is_relative_to(PROJECT_ROOT))

    def test_missing_file_points_to_the_setup_document(self):
        with patch.object(paths, "PRIVATE_DIR", Path("/nonexistent")):
            with self.assertRaisesRegex(FileNotFoundError, "OpenAI の API キーがありません.*docs/準備.md"):
                paths.private_file("openai-api.key", "OpenAI の API キー")


if __name__ == "__main__":
    unittest.main()
