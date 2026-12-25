import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from murel.profiles import ProfileStore
from murel import cli


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.store = ProfileStore(Path(temp) / "profiles.json")

    def test_empty(self):
        self.assertIsNone(self.store.repository())
        self.assertFalse(self.store.path.exists())

    def test_add_use(self):
        self.store.add("sandbox", "a/b")
        self.assertIsNone(self.store.repository())
        self.store.use("sandbox")
        self.assertEqual(self.store.repository(), "a/b")

    def test_duplicate(self):
        self.store.add("sandbox", "a/b")
        with self.assertRaises(ValueError):
            self.store.add("sandbox", "c/d")

    def test_invalid(self):
        with self.assertRaises(ValueError):
            self.store.add("sandbox", "bad")

    def test_cli_default(self):
        self.store.add("sandbox", "a/b")
        self.store.use("sandbox")
        with patch.object(cli, "ProfileStore", return_value=self.store):
            self.assertEqual(cli.translate("review", ["3"])[3:], ["a/b", "3"])
            self.assertEqual(cli.translate("review", ["3", "--repo", "c/d"])[3:], ["c/d", "3"])

    def test_unknown(self):
        with self.assertRaises(ValueError):
            self.store.use("missing")
