"""UI-independent local profile storage. Profiles never grant execution permissions."""
import json
import os
import re
import tempfile
from pathlib import Path
from murel.integrations.github_api import valid_repository
from murel.paths import PRIVATE_DIR


class ProfileStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else PRIVATE_DIR / "profiles.json"

    def read(self):
        if not self.path.exists():
            return {"active": None, "profiles": {}}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) != {"active", "profiles"} or not isinstance(data["profiles"], dict):
            raise ValueError("プロファイル設定が不正です")
        for name, repo in data["profiles"].items():
            self.validate(name, repo)
        if data["active"] is not None and (not isinstance(data["active"], str) or data["active"] not in data["profiles"]):
            raise ValueError("有効なプロファイルが存在しません")
        return data

    @staticmethod
    def validate(name, repo):
        if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError("プロファイル名が不正です")
        if not valid_repository(repo):
            raise ValueError("owner/repo を指定してください")

    def write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(data, out, ensure_ascii=False, indent=2)
                out.write("\n")
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def add(self, name, repo):
        self.validate(name, repo)
        data = self.read()
        if name in data["profiles"]:
            raise ValueError("同名のプロファイルが存在します")
        data["profiles"][name] = repo
        self.write(data)

    def use(self, name):
        data = self.read()
        if name not in data["profiles"]:
            raise ValueError("プロファイルが存在しません")
        data["active"] = name
        self.write(data)

    def repository(self):
        data = self.read()
        return data["profiles"].get(data["active"])
