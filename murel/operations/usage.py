"""API利用のローカル台帳と稼働制限（Ubuntu向け）。"""
from murel.paths import CONFIG_DIR, PRIVATE_DIR
from murel.pricing import estimate_usd
import fcntl
import json
import os
import sqlite3
import stat
from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
ROOT = PRIVATE_DIR / "usage"
CONFIG = (CONFIG_DIR / "work_limits.json")
CEILINGS = {"max_concurrent": 3, "max_daily_requests": 300, "max_monthly_requests": 2000}
# 月の予算（手元の見積もりで管理）。OpenAI 側の金額上限（キーごと $5）に合わせている。
MONTHLY_BUDGET_USD = 5.0
# ターミナルのプロンプトに残額を出すためのファイル（scripts/budget-prompt.sh が読む）。
# 中身は「年月 残額セント 予算セント」だけ。台帳と鍵の中身は書かない。
STATUS_DIR = Path("/var/tmp/murel-budget")


def read_limits(path=None):
    data = json.loads((path or CONFIG).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != set(CEILINGS)
            or any(type(data[k]) is not int or not 1 <= data[k] <= v
                   for k, v in CEILINGS.items())):
        raise ValueError("稼働上限の設定が不正です")
    return data


def now():
    return datetime.now(JST)


@contextmanager
def open_ledger(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "usage.sqlite3"
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path, timeout=10)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS calls (
            id INTEGER PRIMARY KEY,
            started TEXT NOT NULL, day TEXT NOT NULL, month TEXT NOT NULL,
            employee TEXT NOT NULL, model TEXT NOT NULL,
            input_tokens INTEGER, output_tokens INTEGER,
            state TEXT NOT NULL
        )""")
        db.commit()
        yield db


@contextmanager
def worker_slot(root, limit):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    for index in range(limit):
        fd = os.open(root / f"worker-{index}.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            yield
            return
        finally:
            os.close(fd)
    raise ValueError("同時稼働の上限に達しました。時間をおいて再実行してください")


def reserve(db, limits, employee, model, started):
    day, month = started.strftime("%Y-%m-%d"), started.strftime("%Y-%m")
    # 確認と記録を同じ書き込みトランザクションで実行する。
    db.execute("BEGIN IMMEDIATE")
    try:
        daily = db.execute("SELECT count(*) FROM calls WHERE day=?", (day,)).fetchone()[0]
        monthly = db.execute("SELECT count(*) FROM calls WHERE month=?", (month,)).fetchone()[0]
        if daily >= limits["max_daily_requests"]:
            raise ValueError("本日のAPI呼び出し上限に達しました")
        if monthly >= limits["max_monthly_requests"]:
            raise ValueError("今月のAPI呼び出し上限に達しました")
        cursor = db.execute(
            "INSERT INTO calls (started, day, month, employee, model, state) VALUES (?, ?, ?, ?, ?, 'pending')",
            (started.isoformat(), day, month, employee, model),
        )
        db.commit()
        return cursor.lastrowid
    except BaseException:
        db.rollback()
        raise


class UsageRecord:
    def __init__(self, db, row_id):
        self.db = db
        self.row_id = row_id

    def record(self, usage):
        if not isinstance(usage, dict):
            return
        values = (usage.get("input_tokens"), usage.get("output_tokens"))
        if any(type(v) is not int or v < 0 or v > 10**9 for v in values):
            return
        self.db.execute(
            "UPDATE calls SET input_tokens=?, output_tokens=?, state='recorded' WHERE id=?",
            (*values, self.row_id),
        )
        self.db.commit()

    def finish(self):
        # エラー・タイムアウト等でも呼び出し枠は消費したままにする。
        self.db.execute("UPDATE calls SET state='unknown' WHERE id=? AND state='pending'", (self.row_id,))
        self.db.commit()


@contextmanager
def usage_session(employee, model, *, root=None, limits=None):
    root = ROOT if root is None else root
    limits = read_limits() if limits is None else limits
    # ロックはプロセス終了時にもOSが解放する。ファイル自体は削除しない。
    with worker_slot(root, limits["max_concurrent"]), open_ledger(root) as db:
        record = UsageRecord(db, reserve(db, limits, employee, model, now()))
        try:
            yield record
        finally:
            record.finish()
            if root == ROOT:  # 本物の台帳のときだけ（テストの一時台帳では書かない）
                write_status(root)


def report(root=None, limits=None):
    root = ROOT if root is None else root
    limits = read_limits() if limits is None else limits
    timestamp = now()
    day, month = timestamp.strftime("%Y-%m-%d"), timestamp.strftime("%Y-%m")
    with open_ledger(root) as db:
        daily = db.execute("SELECT count(*) FROM calls WHERE day=?", (day,)).fetchone()[0]
        rows = db.execute("""SELECT employee, model, count(*),
                coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),
                sum(CASE WHEN state != 'recorded' THEN 1 ELSE 0 END)
            FROM calls WHERE month=? GROUP BY employee, model ORDER BY employee, model""", (month,)).fetchall()
        daily_rows = db.execute("""SELECT model, coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0)
            FROM calls WHERE day=? GROUP BY model""", (day,)).fetchall()
    monthly = sum(r[2] for r in rows)
    employees = [dict(zip(("employee", "model", "requests", "input", "output", "unknown"), r)) for r in rows]
    for person in employees:
        person["usd"] = estimate_usd(person["model"], person["input"], person["output"])
    month_usd = sum(person["usd"] or 0 for person in employees)
    day_usd = sum(estimate_usd(model, i, o) or 0 for model, i, o in daily_rows)
    return {"day": day, "month": month, "daily": daily, "monthly": monthly,
            "limits": limits, "employees": employees,
            "day_usd": day_usd, "month_usd": month_usd, "budget_usd": MONTHLY_BUDGET_USD,
            "remaining_usd": MONTHLY_BUDGET_USD - month_usd,
            "unpriced": sorted({p["model"] for p in employees if p["usd"] is None})}


def write_status(root=None, status_dir=None):
    """プロンプト表示用に、今月の残額だけを書く。失敗しても AI の呼び出しは止めない。"""
    status_dir = STATUS_DIR if status_dir is None else status_dir
    try:
        data = report(root)
        status_dir.mkdir(mode=0o755, exist_ok=True)
        # 誰でも書ける /var/tmp の中なので、自分が作った本物のフォルダかを確かめてから書く。
        info = os.lstat(status_dir)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            return False
        text = f'{data["month"]} {round(data["remaining_usd"] * 100)} {round(data["budget_usd"] * 100)}\n'
        temporary = status_dir / f".status.{os.getpid()}"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w", encoding="ascii") as handle:
            handle.write(text)
        os.chmod(temporary, 0o644)
        os.replace(temporary, status_dir / "status")
        return True
    except (OSError, ValueError, sqlite3.Error):
        return False


def main():
    try:
        data = report()
        print(f'稼働台帳（日本時間 {data["month"]}）')
        print(f'本日のAPI呼び出し試行: {data["daily"]}/{data["limits"]["max_daily_requests"]}')
        print(f'今月のAPI呼び出し試行: {data["monthly"]}/{data["limits"]["max_monthly_requests"]}')
        print(f'同時稼働の上限: {data["limits"]["max_concurrent"]}')
        print(f'見積額: 本日 ${data["day_usd"]:.3f} / 今月 ${data["month_usd"]:.3f}'
              f'（月の予算 ${data["budget_usd"]:.2f}、残り ${data["remaining_usd"]:.2f}）')
        for person in data["employees"]:
            usd = "単価未登録" if person["usd"] is None else f'${person["usd"]:.3f}'
            print(f'{person["employee"]} {person["model"]}: {person["requests"]}回 '
                  f'入力{person["input"]} / 出力{person["output"]} tokens {usd} '
                  f'（利用量未確認: {person["unknown"]}回）')
        if data["unpriced"]:
            print(f'単価が未登録のモデルは見積額に入っていません: {", ".join(data["unpriced"])}')
        print("見積額は、記録できたトークン数と設定した単価からの計算です。Web 検索の料金と、利用量未確認の分は入っていません。実際の金額はOpenAIの利用状況で確認してください。")
        print("この台帳の導入前の利用は含みません。")
        write_status()
    except (OSError, ValueError, sqlite3.Error) as error:
        raise SystemExit(f"稼働台帳を確認できません: {error}")


if __name__ == "__main__":
    main()
