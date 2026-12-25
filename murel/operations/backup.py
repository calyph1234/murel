"""社員の利用台帳だけをバックアップ・復元する。秘密鍵は対象外。"""
from murel.paths import PROJECT_ROOT
import argparse
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from murel.operations.usage import ROOT

DB_NAME = "usage.sqlite3"
COLUMN_LIST = ["id", "started", "day", "month", "employee", "model",
           "input_tokens", "output_tokens", "state"]
PROJECT = PROJECT_ROOT


def read_only(path):
    if not path.is_file():
        raise ValueError(f"利用台帳が存在しません: {path}")
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    connection.execute("PRAGMA trusted_schema=OFF")
    return connection


def validate(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("利用台帳の整合性検査に失敗しました")
    objects = db.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
    ).fetchall()
    if objects != [("table", "calls")]:
        raise ValueError("利用台帳の形式が不正です")
    columns = [row[1] for row in db.execute("PRAGMA table_info(calls)")]
    if columns != COLUMN_LIST:
        raise ValueError("利用台帳の列構成が一致しません")
    bad = db.execute("""SELECT count(*) FROM calls
        WHERE state IS NULL OR state NOT IN ('recorded','unknown','pending')
        OR employee IS NULL OR model IS NULL OR day IS NULL OR month IS NULL
        OR (state='recorded' AND (typeof(input_tokens)!='integer'
            OR typeof(output_tokens)!='integer' OR input_tokens<0 OR output_tokens<0))
    """).fetchone()[0]
    if bad:
        raise ValueError("利用台帳に不正なレコードがあります")
    return db.execute("SELECT count(*) FROM calls").fetchone()[0]


def verify(path):
    with closing(read_only(path)) as db:
        return validate(db)


def copy_database(source, destination):
    """既存ファイルを上書きせず、SQLiteのバックアップAPIで複製する。"""
    with closing(read_only(source)) as src:
        validate(src)
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(destination, timeout=10)) as dst:
                src.backup(dst)
                count = validate(dst)
            with destination.open("rb") as f:
                os.fsync(f.fileno())
            return count
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def backup(destination, root=ROOT):
    destination = destination.expanduser().resolve()
    if destination.is_relative_to(PROJECT) or destination.is_relative_to(root.resolve()):
        raise ValueError("バックアップ先はBotリポジトリ・稼働台帳フォルダの外を指定してください")
    return copy_database(root / DB_NAME, destination)


def restore(source, root=ROOT):
    """新規PCにのみ復元し、既存台帳を上書きしない。"""
    target = root / DB_NAME
    if target.exists() or target.is_symlink():
        raise ValueError("既存の利用台帳があります。上書きはできません")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 同じファイルシステム上で完全なコピーを検証してから設置する。
    with tempfile.TemporaryDirectory(prefix=".restore-", dir=root) as tmp:
        staging = Path(tmp) / DB_NAME
        count = copy_database(source.expanduser(), staging)
        # os.link は既存ファイルが出現しても上書きしない。
        os.link(staging, target)
    return count


def main():
    parser = argparse.ArgumentParser(description="利用台帳のバックアップと復元")
    parser.add_argument("action", choices=("backup", "verify", "restore"))
    parser.add_argument("file", type=Path, help="バックアップファイルのパス")
    args = parser.parse_args()
    try:
        operation = {"backup": backup, "verify": verify, "restore": restore}[args.action]
        count = operation(args.file)
        print(f"成功: {args.action}（台帳 {count} 件）")
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit(f"処理を中止しました: {error}")


if __name__ == "__main__":
    main()
