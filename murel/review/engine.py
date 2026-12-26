#!/usr/bin/env python3

import argparse
from dataclasses import dataclass
import json
import os
import time
from pathlib import Path

from murel.integrations.github_api import is_commit_sha, valid_repository
from murel.review.validation import parse_review
from murel.review.ai import generate_review, is_last_reviewer
from murel.pricing import check_model
from murel.review.context import read_guidelines
from murel.review import material as review_material
from murel.review.skip import skip_lines
from murel.employees.registry import MARKER_PATTERN, select_employee, marker, label_payload, display
from murel.integrations import github_identity
from murel.review.publish import build_review_payload, publish_review
import subprocess
import sys
import urllib.error
import urllib.request

from murel.integrations.github_api import ACCEPT, API_BASE, API_VERSION
from murel.paths import private_file


def generate_token():
    return subprocess.check_output(
        [private_file("generate-token.sh", "GitHub App のトークンを出すスクリプト")],
        text=True,
    ).strip()


def github_get(path, token):
    request = urllib.request.Request(
        API_BASE + path,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": ACCEPT,
            "X-GitHub-Api-Version": API_VERSION,
        },
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def already_reviewed(base, token, sha, employee=None, *, app_login=None):
    login = os.getenv("REVIEW_BOT_LOGIN", "murel[bot]")
    page = 1
    while True:
        reviews = github_get(f"{base}/reviews?per_page=100&page={page}", token)
        if not isinstance(reviews, list):
            raise ValueError("レビュー履歴を確認できません")
        for item in reviews:
            author = (item.get("user") or {}).get("login")
            if (author in {login, app_login or login} and item["commit_id"] == sha
                    and item["state"] == "COMMENTED"):
                if employee is None or (item.get("body") or "").startswith(marker(employee["id"]) + "\n"):
                    return True
        if len(reviews) < 100:
            return False
        page += 1




def collect_pages(path, token):
    items, page = [], 1
    while True:
        batch = github_get(f"{path}?per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise ValueError("レビュー履歴を確認できません")
        items.extend(batch)
        if len(batch) < 100:
            return items
        page += 1


def previous_findings(base, token, sha, employee_id):
    """同じコミットに、ほかの担当（Bot）がすでに投稿した指摘を集める。"""
    review_owner = {}
    for review in collect_pages(f"{base}/reviews", token):
        match = MARKER_PATTERN.match(review.get("body") or "")
        is_bot = (review.get("user") or {}).get("type") == "Bot"
        if match and is_bot and review.get("commit_id") == sha and match.group(1) != employee_id:
            review_owner[review["id"]] = match.group(1)
    findings = []
    for comment in collect_pages(f"{base}/comments", token):
        owner = review_owner.get(comment.get("pull_request_review_id"))
        if owner is not None and comment.get("commit_id") == sha:
            findings.append({"employee": owner, "path": comment.get("path") or "",
                             "line": comment.get("line"), "body": comment.get("body") or ""})
    return findings, sorted(set(review_owner.values()))


def wait_for_head(base, token, expected, attempts=16, delay=2):
    for index in range(attempts):
        pr = github_get(base, token)
        if expected is None or pr["head"]["sha"] == expected:
            return pr
        if index + 1 < attempts:
            time.sleep(delay)
    raise ValueError("期待するコミットがGitHub PRに反映されていません。再実行してください")


def parse_args(argv=None):
    """引数を読み、組み合わせを確かめる。(args, 担当の社員, ファイルから読んだレビュー) を返す。"""
    parser = argparse.ArgumentParser(
        description="GitHub PR review bot"
    )
    parser.add_argument("repository", help="owner/repo")
    parser.add_argument("pr_number", type=int)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--review", type=Path)
    source.add_argument("--ai", action="store_true", help="OpenAI APIでレビューを生成（課金あり）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--publish", action="store_true")
    parser.add_argument("--expected-head", help="レビューすべき40桁のコミットSHA")
    parser.add_argument("--expected-base", help="比較先の40桁のコミットSHA")
    parser.add_argument("--employee", help="レビュー担当の社員ID（非公開リポジトリ専用）")
    parser.add_argument("--employee-app", action="store_true", help="指定社員のAppで投稿する")
    parser.add_argument("--model", help="この1回だけ使うモデル（models.json の price にあるもの。担当ごとのモデルがある担当には効かない）")
    args = parser.parse_args(argv)
    if args.model is not None:
        if not args.ai:
            parser.error("--model には --ai が必要です")
        try:
            check_model(args.model)
        except ValueError as error:
            parser.error(str(error))
    if args.employee_app and not (args.employee and args.ai and args.publish):
        parser.error("--employee-app には --employee --ai --publish が必要です")
    if args.employee is not None and not args.ai:
        parser.error("--employee には --ai が必要です")
    employee = select_employee(args.employee) if args.employee is not None else None
    if args.expected_head is not None and not is_commit_sha(args.expected_head):
        parser.error("--expected-head には40桁のSHAを指定してください")
    if args.expected_base is not None and not is_commit_sha(args.expected_base):
        parser.error("--expected-base には40桁のSHAを指定してください")
    if (args.publish or args.dry_run) and not (args.review or args.ai):
        parser.error("--review または --ai が必要です")
    if not valid_repository(args.repository):
        parser.error("owner/repo を指定してください")
    review = parse_review(args.review.read_text(encoding="utf-8")) if args.review else None
    if args.pr_number < 1:
        parser.error("pr_number must be positive")
    return args, employee, review


def require_private_repository(repository, token):
    """PR を扱うのは、非公開リポジトリだけにする。公開の状態を確かめられないときも止める（誰でも PR を出せるため）。"""
    if github_get(f"/repos/{repository}", token).get("private") is not True:
        raise ValueError("非公開リポジトリの PR だけで利用できます")


def fetch_pr(base, token, args):
    """期待するコミットになった PR と、変更ファイルの一覧を取る。"""
    pr = wait_for_head(base, token, args.expected_head)
    if args.expected_base is not None and pr["base"]["sha"] != args.expected_base:
        raise ValueError("期待する比較先コミットが変更されました")
    return pr, collect_pages(f"{base}/files", token)


@dataclass(frozen=True)
class ReviewTarget:
    """レビューする PR と、それを読むための情報。"""
    args: argparse.Namespace
    base: str
    token: str
    pr: dict
    file_list: list


def identity_options(identity):
    """社員の App で投稿するときは、投稿済みかをその App のアカウントで調べる。"""
    return {"app_login": identity.login} if identity else {}


def require_all_files(pr, file_list):
    """変更ファイルを全部読めたか確かめる（足りないままレビューしない）。"""
    if len(file_list) != pr["changed_files"]:
        raise ValueError("変更ファイル一覧が不完全です")


def require_open(pr):
    """閉じた PR やマージ済みの PR には、レビューしない。"""
    if pr["state"] != "open":
        raise ValueError("PRが開いていません")


def check_unchanged(base, token, pr):
    """読んだあとで、PR が更新されたり、リポジトリが公開されたりしていないか確かめ、最新の PR を返す。"""
    latest = github_get(base, token)
    if (latest["base"].get("repo") or {}).get("private") is not True:
        raise ValueError("リポジトリが非公開ではなくなりました")
    if any(latest[side]["sha"] != pr[side]["sha"] for side in ("head", "base")):
        raise ValueError("PRが更新されました。差分を再確認してください")
    return latest


def model_option(args):
    """--model があるときだけ、generate_review に model を渡す。"""
    return {"model": args.model} if args.model is not None else {}


def ai_review(target, employee, identity_options):
    """AI でレビューを作る。投稿済み、または投稿を見送るときは None。"""
    args, base, token, pr, file_list = target.args, target.base, target.token, target.pr, target.file_list
    require_all_files(pr, file_list)
    require_open(pr)
    sha = pr["head"]["sha"]
    if args.publish and already_reviewed(base, token, sha, employee, **identity_options):
        print(f"投稿済みのためスキップしました: {sha}")
        return None
    guideline_list = read_guidelines(args.repository, pr["base"]["sha"], file_list, github_get, token)
    print("参照規約: " + (", ".join(guideline["path"] for guideline in guideline_list) or "なし"), file=sys.stderr)
    for line in skip_lines(file_list):
        print(line, file=sys.stderr)
    material = review_material.fetch(args.repository, sha, file_list, token)
    # 最後の担当は、ほかの担当の既出の指摘を読み、同じ指摘を重ねない。
    option = {}
    if employee is not None and is_last_reviewer(employee["id"]):
        previous, reviewer_list = previous_findings(base, token, sha, employee["id"])
        print("既出の指摘: " + (f"{len(previous)}件（" + ", ".join(reviewer_list) + "）" if reviewer_list
                                else "なし（ほかの担当のレビューがまだありません）"), file=sys.stderr)
        option["previous"] = previous
    # 材料を集め終えた、AI に送る直前に確かめる（集めている間に変わっていたら、AI を呼ばない）。
    latest = check_unchanged(base, token, pr)
    require_open(latest)
    if employee is None:
        return generate_review(file_list, guideline_list, material=material, **model_option(args))
    # 「頼んだものになっているか」を見るため、PRの題名と説明を依頼内容として渡す。
    pr_request = {"title": latest.get("title") or "", "body": latest.get("body") or ""}
    # info_only の担当（まめ）の総評も指摘も空なら None。投稿済みにならないので、再実行すればやり直せる。
    return generate_review(file_list, guideline_list, employee, request=pr_request, material=material,
                           **option, **model_option(args))


def deliver_review(target, review, employee, identity):
    """レビューを投稿する（--publish でなければ、投稿する内容を表示するだけ）。"""
    args, base, token, pr, file_list = target.args, target.base, target.token, target.pr, target.file_list
    require_all_files(pr, file_list)
    sha = pr["head"]["sha"]
    payload = build_review_payload(review, file_list, sha)
    if employee is not None:
        label_payload(payload, employee, show_name=identity is None)
    if args.publish and already_reviewed(base, token, sha, employee, **identity_options(identity)):
        print(f"投稿済みのためスキップしました: {sha}")
        return
    latest = check_unchanged(base, token, pr)
    if not args.publish:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    require_open(latest)
    result = publish_review(args.repository, args.pr_number, token, payload)
    if identity:
        github_identity.verify_author(result, identity)
    print(result["html_url"])


def display_pr_details(pr, file_list):
    """レビューを作らないときは、PR と差分を表示する。"""
    print(f"PR: {pr['title']}")
    print(f"URL: {pr['html_url']}")
    print(f"Commit: {pr['head']['sha']}")
    print(f"Changed files: {len(file_list)}")
    for file in file_list:
        print(f"\n--- {file['filename']} ---")
        print(file.get("patch", "(patch unavailable)"))


def main(argv=None):
    args, employee, review = parse_args(argv)
    identity = github_identity.authenticate(employee["id"], args.repository) if args.employee_app else None
    token = identity.token if identity else generate_token()
    require_private_repository(args.repository, token)
    if employee is not None:
        print("レビュー担当: " + display(employee), file=sys.stderr)
    base = f"/repos/{args.repository}/pulls/{args.pr_number}"
    pr, file_list = fetch_pr(base, token, args)
    target = ReviewTarget(args, base, token, pr, file_list)
    if args.ai:
        review = ai_review(target, employee, identity_options(identity))
        if review is None:
            return
    if review is None:
        display_pr_details(pr, file_list)
        return
    deliver_review(target, review, employee, identity)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError:
        print("Token generation failed", file=sys.stderr)
        sys.exit(1)
    except urllib.error.HTTPError as error:
        print(
            f"GitHub API error: {error.code}",
            file=sys.stderr,
        )
        sys.exit(1)
    except (ValueError, OSError) as error:
        sys.exit(f"処理を中止しました: {error}")
