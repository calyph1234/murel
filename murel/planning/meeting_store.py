"""会議録の保存と、AI 利用枠の確認。"""
import os
from pathlib import Path

from murel.operations.usage import report


def save_transcript(path, body):
    target = Path(path)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = None
            stream.write(body)
    finally:
        if fd is not None:
            os.close(fd)


def check_capacity(required):
    state = report()
    limits = state["limits"]
    if (limits["max_daily_requests"] - state["daily"] < required
            or limits["max_monthly_requests"] - state["monthly"] < required):
        raise ValueError(f"会議の最大{required}回分の利用枠を確保できません")


def validate_save_path(path):
    """会議録の新規保存先を、AI実行前に検証する。"""
    target = Path(path)
    if target.exists():
        raise FileExistsError(f"会議録の保存先が既に存在します: {target}")
    if not target.parent.exists():
        raise FileNotFoundError(f"会議録の親ディレクトリがありません: {target.parent}")
    if not target.parent.is_dir():
        raise NotADirectoryError(f"会議録の親パスがディレクトリではありません: {target.parent}")
