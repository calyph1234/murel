"""会議と GitHub のやり取り（PR の確認、資料・差分の取得、投稿済みの判定）。"""
import base64
import binascii
import hashlib
import json
import os
import re
import sys
from urllib.error import HTTPError
from urllib.parse import quote

from murel.review.ai import MAX_INPUT_BYTES
from murel.review.context import read_guidelines
from murel.review.engine import github_get
from murel.review.skip import split_file_list

MAX_DOCUMENT_BYTES = MAX_INPUT_BYTES


def check_pr(base, token, head, base_sha):
    repo = github_get(base.rsplit("/pulls/", 1)[0], token)
    if repo.get("private") is not True:
        raise ValueError("リポジトリが非公開ではありません")
    pr = github_get(base, token)
    if pr["state"] != "open" or pr["head"]["sha"] != head or pr["base"]["sha"] != base_sha:
        raise ValueError("会議中にPRが更新されました。再計画してください")


def validate_document_paths(paths):
    """GitHub Contents APIに渡す資料パスを検証する。"""
    paths = list(paths or [])
    if len(paths) > 5:
        raise ValueError("資料は最大5件まで指定できます")
    if len(set(paths)) != len(paths):
        raise ValueError("資料パスは重複なく指定してください")
    for path in paths:
        if (not isinstance(path, str) or not path or len(path) > 240
                or path.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", path)
                or "\\" in path or any(part == ".." for part in path.split("/"))
                or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in path)):
            raise ValueError("資料のパスはリポジトリ内の相対パスで指定してください")
    return paths


def load_documents(repository, head, paths, get=github_get, token=None):
    """PRのheadコミットから、指定された資料をContents APIで取得する。"""
    paths = validate_document_paths(paths)
    documents = []
    for path in paths:
        url = f"/repos/{repository}/contents/{quote(path, safe='/')}?ref={head}"
        try:
            data = get(url, token)
        except HTTPError as error:
            if error.code == 404:
                raise ValueError(f"資料が存在しません: {path}") from error
            raise ValueError(f"資料を取得できません: {path}") from error
        if not isinstance(data, dict) or data.get("type") != "file":
            raise ValueError(f"資料がファイルではありません: {path}")
        declared_size = data.get("size")
        if isinstance(declared_size, int) and declared_size > MAX_DOCUMENT_BYTES:
            raise ValueError(f"資料が大きすぎます: {path} ({declared_size}バイト)")
        if data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
            raise ValueError(f"資料の形式が未対応です: {path}")
        try:
            raw = base64.b64decode("".join(data["content"].split()), validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError(f"資料を読み込めません: {path}") from error
        if len(raw) > MAX_DOCUMENT_BYTES:
            raise ValueError(f"資料が大きすぎます: {path} ({len(raw)}バイト)")
        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise ValueError(f"資料がUTF-8ではありません: {path}") from error
        if "\x00" in content:
            raise ValueError(f"資料がUTF-8ではありません（バイナリ）: {path}")
        documents.append({"path": path, "content": content, "bytes": len(raw)})
    return documents


def load_context(repository, pr_number, token, head, base_sha, *, document_paths=None,
                 documents=None):
    base = f"/repos/{repository}/pulls/{pr_number}"
    initial = github_get(base, token)
    if initial["state"] != "open" or initial["head"]["sha"] != head or initial["base"]["sha"] != base_sha:
        raise ValueError("PRの状態が変わりました")
    files = []
    for page in range(1, 32):
        batch = github_get(f"{base}/files?per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise ValueError("変更ファイル一覧を取得できません")
        files.extend(batch)
        if len(batch) < 100:
            break
    if (len(files) != initial["changed_files"] or not files
            or len({f["filename"] for f in files}) != len(files)):
        raise ValueError("変更差分が不完全です")
    document_paths = validate_document_paths(document_paths)
    read_list, skipped_note_list = split_file_list(files)
    if not document_paths and not read_list:
        raise ValueError("会議で読める差分がありません")
    docs = read_guidelines(repository, base_sha, files, github_get, token)
    check_pr(base, token, head, base_sha)
    if document_paths:
        if documents is None:
            documents = load_documents(repository, head, document_paths, github_get, token)
        return {"guidelines": docs,
                "documents": [{"path": item["path"], "content": item["content"]}
                              for item in documents]}
    for note in skipped_note_list:
        print(f"読ませないファイル：{note}", file=sys.stderr)
    return {"guidelines": docs, "diffs": [{"path": f["filename"], "patch": f["patch"]} for f in read_list],
            **({"skipped_file_list": skipped_note_list} if skipped_note_list else {})}


def meeting_marker(topic, head, base_sha, version=None, document_paths=None, mode=None):
    """既定は他会議との互換用。通常会議はversion=meeting-v3と、決裁の選び方のmodeを指定する。"""
    values = [topic, head, base_sha]
    prefix = "murel-meeting"
    if version is not None:
        values.insert(0, version)
        prefix = "murel-" + version
    if document_paths:
        values.append(tuple(validate_document_paths(document_paths)))
    if mode is not None:
        values.append({"mode": mode})
    digest = hashlib.sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()
    return f"<!-- {prefix}:{digest} -->"


def already_posted(base, token, marker, *, app_login=None):
    login = os.getenv("REVIEW_BOT_LOGIN", "murel[bot]")
    page = 1
    while True:
        reviews = github_get(f"{base}/reviews?per_page=100&page={page}", token)
        if not isinstance(reviews, list):
            raise ValueError("会議の投稿履歴を確認できません")
        for item in reviews:
            if ((item.get("user") or {}).get("login") in {login, app_login or login} and item.get("state") == "COMMENTED"
                    and (item.get("body") or "").startswith(marker + "\n")):
                return True
        if len(reviews) < 100:
            return False
        page += 1
