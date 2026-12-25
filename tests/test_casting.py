import json
import tempfile
import unittest
from pathlib import Path

from murel.employees import casting

VALID = {"inspect": {"refactoring": "0013", "architecture": "0014", "default_opponent": "0014", "judge": "0001"}}


class CastingTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "casting.json"

    def tearDown(self):
        self.folder.cleanup()

    def read(self, data):
        self.path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return casting.read_casting(self.path)

    def changed(self, section, key, value):
        data = json.loads(json.dumps(VALID))
        data[section][key] = value
        return data

    def test_real_file_can_be_read(self):
        # 本物の casting.json が読めることだけを確かめる。担当は替えてよいので、ID は固定しない。
        casting.read_casting()

    def test_missing_file_and_broken_json(self):
        with self.assertRaisesRegex(ValueError, "配役のファイルがありません"):
            casting.read_casting(self.path)
        with self.assertRaisesRegex(ValueError, "JSON として読めません"):
            self.read("{")

    def test_wrong_shape_is_named(self):
        with self.assertRaisesRegex(ValueError, "inspect だけを書いて"):
            self.read({**VALID, "meeting": {"design_guest_list": ["0013", "0014"]}})
        extra = json.loads(json.dumps(VALID))
        extra["inspect"]["leader"] = "0001"
        with self.assertRaisesRegex(ValueError, "casting.json の inspect には"):
            self.read(extra)

    def test_wrong_id_is_named(self):
        for value in (13, "13", "0013 "):
            with self.assertRaisesRegex(ValueError, "inspect.judge は、4桁の社員IDを文字列で"):
                self.read(self.changed("inspect", "judge", value))
        with self.assertRaisesRegex(ValueError, "inspect.default_opponent の 9999 は、社員名簿にいません"):
            self.read(self.changed("inspect", "default_opponent", "9999"))

    def test_roles_must_not_collide(self):
        with self.assertRaisesRegex(ValueError, "別の社員にしてください"):
            self.read(self.changed("inspect", "architecture", "0013"))
        with self.assertRaisesRegex(ValueError, "default_opponent は、refactoring"):
            self.read(self.changed("inspect", "default_opponent", "0013"))


if __name__ == "__main__":
    unittest.main()
