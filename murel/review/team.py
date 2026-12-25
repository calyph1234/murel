"""AIを呼ばずにレビュー担当を選ぶ。選択後のレビューは既存Botへ委譲する。"""
from murel.integrations.github_api import COMMIT_SHA_PATTERN, valid_repository
from murel.paths import CONFIG_DIR
import argparse
import fnmatch
import json
import subprocess
import sys
import urllib.error
from pathlib import Path

from murel.review.engine import generate_token, github_get, require_private_repository, wait_for_head
from murel.employees.registry import is_employee_id, read_roster, display

RULES = (CONFIG_DIR / "team_rules.json")
BOT_MODULE = "murel.review.engine"
MAX_TEAM = 5
SHA = COMMIT_SHA_PATTERN


def read_rules(path=None):
    path = RULES if path is None else path
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or set(data) != {"max_team", "default_reviewers", "rules"}
            or type(data["max_team"]) is not int or not 1 <= data["max_team"] <= MAX_TEAM):
        raise ValueError("チームの設定が不正です")
    defaults, rules = data["default_reviewers"], data["rules"]
    if (not isinstance(defaults, list) or not defaults or len(defaults) > 15
            or not all(map(is_employee_id, defaults))
            or len(set(defaults)) != len(defaults)
            or not isinstance(rules, list) or len(rules) > 40):
        raise ValueError("人員配置ルールが不正です")
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) != {"patterns", "employee", "reason"}
                or not is_employee_id(rule["employee"])
                or not isinstance(rule["patterns"], list) or not 1 <= len(rule["patterns"]) <= 40
                or any(not isinstance(p, str) or not 1 <= len(p) <= 120 for p in rule["patterns"])
                or not isinstance(rule["reason"], str) or not 1 <= len(rule["reason"]) <= 200):
            raise ValueError("人員配置ルールが不正です")
    return data


def select_team(files, roster, rules):
    if not files:
        raise ValueError("レビュー対象の変更ファイルがありません")
    people = {person["id"]: person for person in roster["employees"]}
    referenced = set(rules["default_reviewers"]) | {r["employee"] for r in rules["rules"]}
    if not referenced <= people.keys():
        raise ValueError("人員配置ルールに名簿未登録の社員IDがあります")
    eligible = {sid for sid, person in people.items()
                if person["active"] and "review" in person["permissions"]}
    result = {}

    def add(sid, reason):
        if sid not in eligible:
            return
        if sid in result:
            if reason not in result[sid]["reasons"]:
                result[sid]["reasons"].append(reason)
        elif len(result) < rules["max_team"]:
            result[sid] = {"employee": people[sid], "reasons": [reason]}

    for sid in rules["default_reviewers"]:
        if sid in eligible:
            add(sid, "通常レビュー担当")
            break
    for rule in rules["rules"]:
        if any(fnmatch.fnmatchcase(path.lower(), pattern.lower())
               for path in files for pattern in rule["patterns"]):
            add(rule["employee"], rule["reason"])
    if not result:
        raise ValueError("稼働可能なレビュー担当がいません")
    return list(result.values())


def fetch_plan(repository, pr_number, expected, token):
    require_private_repository(repository, token)
    base = f"/repos/{repository}/pulls/{pr_number}"
    pr = wait_for_head(base, token, expected)
    if pr["state"] != "open":
        raise ValueError("PRが開いていません")
    head, base_sha = pr["head"]["sha"], pr["base"]["sha"]
    if not SHA.fullmatch(head) or not SHA.fullmatch(base_sha):
        raise ValueError("PRのコミット情報が不正です")
    filenames = []
    for page in range(1, 32):
        batch = github_get(f"{base}/files?per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise ValueError("変更ファイル一覧を取得できません")
        filenames.extend(file["filename"] for file in batch)
        if len(batch) < 100:
            break
    if len(filenames) != pr["changed_files"] or len(set(filenames)) != len(filenames):
        raise ValueError("変更ファイル一覧が不完全です")
    latest = github_get(base, token)
    if latest["state"] != "open" or latest["head"]["sha"] != head or latest["base"]["sha"] != base_sha:
        raise ValueError("人員配置中にPRが更新されました")
    return head, base_sha, select_team(filenames, read_roster(), read_rules())


def execute_team(repository, pr_number, head, base_sha, team, mode):
    # 各担当を順次実行し、途中の失敗で停止。既存の重複防止・台帳・権限検査を通す。
    for person in team:
        sid = person["employee"]["id"]
        subprocess.run(
            [sys.executable, "-m", BOT_MODULE, repository, str(pr_number), "--ai",
             "--employee", sid, "--expected-head", head, "--expected-base", base_sha, mode],
            check=True,
        )


def main():
    parser = argparse.ArgumentParser(description="レビューの自動人員配置")
    parser.add_argument("repository")
    parser.add_argument("pr_number", type=int)
    parser.add_argument("--expected-head")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="AIレビューを生成する（課金あり、投稿なし）")
    mode.add_argument("--publish", action="store_true", help="チームでレビューを投稿する（課金あり）")
    args = parser.parse_args()
    if not valid_repository(args.repository) or args.pr_number < 1:
        parser.error("owner/repo と正のPR番号を指定してください")
    if args.expected_head is not None and not SHA.fullmatch(args.expected_head):
        parser.error("--expected-head には40桁のSHAを指定してください")
    try:
        head, base_sha, team = fetch_plan(args.repository, args.pr_number, args.expected_head, generate_token())
        print(f"対象コミット: {head}", flush=True)
        print(f"自動人員配置: {len(team)}人", flush=True)
        for item in team:
            print(f"- {display(item['employee'])}: {' / '.join(item['reasons'])}", flush=True)
        if args.dry_run or args.publish:
            execute_team(args.repository, args.pr_number, head, base_sha, team,
                         "--publish" if args.publish else "--dry-run")
        else:
            print("配置計画のみ。AIは呼び出していません。")
    except (ValueError, OSError, subprocess.CalledProcessError, urllib.error.HTTPError) as error:
        raise SystemExit(f"チーム処理を中止しました: {error}")


if __name__ == "__main__":
    main()
