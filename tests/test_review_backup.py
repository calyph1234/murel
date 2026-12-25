import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel.operations import backup as backup
from murel.operations import usage as usage


class TestBackup(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(backup, "PROJECT", Path(temp) / "repo"))
        self.root = Path(temp) / "old"
        self.new = Path(temp) / "new"
        self.snapshot = Path(temp) / "backup.sqlite3"
        limits = {"max_concurrent": 3, "max_daily_requests": 20, "max_monthly_requests": 200}
        with usage.usage_session("0002", "test", root=self.root, limits=limits) as call:
            call.record({"input_tokens": 555, "output_tokens": 24})

    def test_roundtrip(self):
        self.assertEqual(backup.backup(self.snapshot, self.root), 1)
        self.assertEqual(backup.verify(self.snapshot), 1)
        self.assertEqual(backup.restore(self.snapshot, self.new), 1)
        result = usage.report(self.new)
        self.assertEqual(result["monthly"], 1)
        self.assertEqual(result["employees"][0]["input"], 555)
        self.assertEqual(result["employees"][0]["output"], 24)

    def test_permissions(self):
        backup.backup(self.snapshot, self.root)
        backup.restore(self.snapshot, self.new)
        self.assertEqual(self.snapshot.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.new / backup.DB_NAME).stat().st_mode & 0o777, 0o600)

    def test_existing_backup_not_overwritten(self):
        backup.backup(self.snapshot, self.root)
        before = self.snapshot.read_bytes()
        with self.assertRaises(FileExistsError):
            backup.backup(self.snapshot, self.root)
        self.assertEqual(self.snapshot.read_bytes(), before)

    def test_existing_ledger_not_overwritten(self):
        backup.backup(self.snapshot, self.root)
        with self.assertRaises(ValueError):
            backup.restore(self.snapshot, self.root)
        self.assertEqual(usage.report(self.root)["monthly"], 1)

    def test_invalid_snapshot(self):
        self.snapshot.write_text("not sqlite")
        with self.assertRaises(sqlite3.Error):
            backup.restore(self.snapshot, self.new)
        self.assertFalse((self.new / backup.DB_NAME).exists())

    def test_wrong_schema(self):
        with sqlite3.connect(self.snapshot) as conn:
            conn.execute("CREATE TABLE unrelated (x TEXT)")
        with self.assertRaises(ValueError):
            backup.restore(self.snapshot, self.new)
        self.assertFalse((self.new / backup.DB_NAME).exists())

    def test_missing_source(self):
        with self.assertRaises(ValueError):
            backup.backup(self.snapshot, self.new)
        self.assertFalse(self.snapshot.exists())

    def test_backup_not_in_state_directory(self):
        with self.assertRaises(ValueError):
            backup.backup(self.root / "backup.sqlite3", self.root)

    def test_backup_not_in_project(self):
        backup.PROJECT.mkdir()
        with self.assertRaises(ValueError):
            backup.backup(backup.PROJECT / "backup.sqlite3", self.root)
