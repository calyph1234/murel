"""信頼済みのPRベースコミットからレビュー規約を取得する。"""
import base64
import binascii
import json

from murel.integrations.github_api import is_commit_sha
from pathlib import PurePosixPath
from urllib.error import HTTPError
from urllib.parse import quote

DEFAULT_DOC_LIST = ("README.md", "AGENTS.md", "docs/architecture.md", "docs/coding-rules.md")
CONFIG = ".murel-review.json"
MAX_CONTEXT_BYTES = 24000
MAX_PATHS = 40


def read_file(repository, sha, path, get, token, *, optional):
    url = f"/repos/{repository}/contents/{quote(path, safe='/')}?ref={sha}"
    try:
        data = get(url, token)
    except HTTPError as error:
        if optional and error.code == 404:
            return None
        raise
    if not isinstance(data, dict) or data.get("type") != "file" or data.get("encoding") != "base64":
        raise ValueError(f"規約ファイルの形式が未対応です: {path}")
    try:
        raw = base64.b64decode("".join(data["content"].split()), validate=True)
        if len(raw) > MAX_CONTEXT_BYTES:
            raise ValueError(f"規約ファイルが大きすぎます: {path}")
        return raw.decode("utf-8")
    except (KeyError, binascii.Error, UnicodeError) as error:
        raise ValueError(f"規約ファイルを読み込めません: {path}") from error


def check_doc_path(path):
    if not isinstance(path, str) or not path or len(path) > 240:
        raise ValueError("追加規約ファイルのパスが不正です")
    components = path.split("/")
    if any(not part or part in (".", "..") or part.startswith(".") for part in components):
        raise ValueError("追加規約ファイルのパスが不正です")
    if "\\" in path or any(ord(c) < 32 for c in path) or PurePosixPath(path).suffix.lower() not in (".md", ".txt", ".rst", ".adoc"):
        raise ValueError("追加規約ファイルはAIへの送信を許可したテキスト資料を指定してください")
    return path


def read_guidelines(repository, sha, file_list, get, token):
    """GitHub のコミットから規約を読む。"""
    if not is_commit_sha(sha):
        raise ValueError("ベースコミットSHAが不正です")
    return collect_guidelines(file_list, lambda path, optional: read_file(repository, sha, path, get, token,
                                                                          optional=optional))


def collect_guidelines(file_list, read):
    """変更したファイルに関わる規約を集める。read(path, optional) は中身を返す（なくてもよいファイルがなければ None）。"""
    paths = dict.fromkeys(DEFAULT_DOC_LIST, True)
    for file in file_list:
        for parent in PurePosixPath(file["filename"]).parents:
            if str(parent) != ".":
                paths[str(parent / "AGENTS.md")] = True
    if len(paths) > MAX_PATHS:
        raise ValueError("規約ファイルの確認対象が多すぎます")
    config = read(CONFIG, True)
    if config is not None:
        parsed = json.loads(config)
        if not isinstance(parsed, dict) or set(parsed) != {"documents"} or not isinstance(parsed["documents"], list):
            raise ValueError("規約設定ファイルが不正です")
        for path in parsed["documents"]:
            paths[check_doc_path(path)] = False
    if len(paths) > MAX_PATHS:
        raise ValueError("規約ファイルの確認対象が多すぎます")
    result = []
    total_bytes = 0
    for path, optional in paths.items():
        content = read(path, optional)
        if content is None:
            continue
        total_bytes += len(content.encode("utf-8"))
        if total_bytes > MAX_CONTEXT_BYTES:
            raise ValueError("規約ファイルの合計サイズが上限を超えています")
        scope = str(PurePosixPath(path).parent) if PurePosixPath(path).name == "AGENTS.md" else "."
        result.append({"path": path, "scope": scope, "content": content})
    return result
