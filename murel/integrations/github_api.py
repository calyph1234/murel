"""GitHub REST API の共通の値（接続先・Accept・APIバージョン）と、owner/repo の形式判定。通信処理は各モジュールに残す。"""
import re

API_BASE = "https://api.github.com"
ACCEPT = "application/vnd.github+json"
API_VERSION = "2022-11-28"
# コミットSHA（40桁の16進数）と、画面に出すときの短い桁数。
COMMIT_SHA_PATTERN = re.compile(r"[0-9a-f]{40}")
SHORT_SHA_LENGTH = 7


def is_commit_sha(value):
    return isinstance(value, str) and COMMIT_SHA_PATTERN.fullmatch(value) is not None


def valid_repository(repository):
    """owner/repo の形式か（repo が「.」「..」のものは不可）。"""
    return (isinstance(repository, str)
            and re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repository) is not None
            and repository.split("/")[-1] not in (".", ".."))
