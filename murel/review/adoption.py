"""Bot の指摘が、そのあと実際のコードに反映されたかを、担当ごとに数える（AI は使わない）。

指摘のあとのコミットで、指摘した行（前後1行）か、指摘が引用したコードの行が書き換えられていれば「反映」とみなす。
言い合いの「採用されたかもしれない」と同じ判定（argue.line_changed）。
"""
import argparse
import collections
import re
import subprocess
import sys
import urllib.error

from murel.employees.registry import read_roster
from murel.integrations.github_api import valid_repository
from murel.review.argue import collect_threads, line_changed
from murel.review.engine import generate_token, github_get, require_private_repository

SEVERITY = re.compile(r"\*\*\[(critical|warning|info)\]\*\*")
CHANGED = "反映"
UNCHANGED = "そのまま"
LAST_COMMIT = "最後のコミットへの指摘"
UNKNOWN_SEVERITY = "不明"
# 一度に数える PR の数の上限（GitHub API の呼び出しが増えすぎないように）。
MAX_PR_RANGE = 200


def severity_of(body):
    match = SEVERITY.search(body)
    return match.group(1) if match else UNKNOWN_SEVERITY


def pr_head(repository, pr_number, token):
    """PR の最新コミット。番号が Issue（PR ではない）ときだけ None。それ以外の失敗は止める。"""
    try:
        return github_get(f"/repos/{repository}/pulls/{pr_number}", token)["head"]["sha"]
    except urllib.error.HTTPError as error:
        if error.code == 404 and github_get(f"/repos/{repository}/issues/{pr_number}", token).get("number") == pr_number:
            return None
        raise


def count_pr(repository, pr_number, token, counter, head_sha):
    """1つの PR の指摘を数えて counter に足す。counter[社員ID][(重さ, 結果)] = 件数。"""
    base = f"/repos/{repository}/pulls/{pr_number}"
    compare_cache = {}
    for thread in collect_threads(base, token):
        if thread["commit"] == head_sha:
            result = LAST_COMMIT
        elif line_changed(repository, token, thread, head_sha, compare_cache):
            result = CHANGED
        else:
            result = UNCHANGED
        counter[thread["employee"]][(severity_of(thread["body"]), result)] += 1


def report_lines(counter, names):
    line_list = []
    for employee_id in sorted(counter):
        counts = counter[employee_id]
        changed = sum(n for (_, result), n in counts.items() if result == CHANGED)
        judged = changed + sum(n for (_, result), n in counts.items() if result == UNCHANGED)
        last = sum(n for (_, result), n in counts.items() if result == LAST_COMMIT)
        detail = "、".join(f"{severity} {n}件中{counts[(severity, CHANGED)]}件"
                          for severity in ("critical", "warning", "info", UNKNOWN_SEVERITY)
                          if (n := counts[(severity, CHANGED)] + counts[(severity, UNCHANGED)]))
        line_list.append(f"{names.get(employee_id, employee_id)}（No.{employee_id}）：{judged}件中{changed}件が{CHANGED}"
                     + (f"（{detail}）" if detail else "") + f"／{LAST_COMMIT} {last}件")
    return line_list


def main(argv=None):
    parser = argparse.ArgumentParser(prog="murel adoption",
                                     description="Bot の指摘が、そのあとのコミットで反映されたかを数える（AIなし・無料）")
    parser.add_argument("first", type=int, help="最初の PR 番号")
    parser.add_argument("last", type=int, help="最後の PR 番号")
    parser.add_argument("--repo", help="owner/repo（省略時は有効なプロファイル）")
    parser.add_argument("--skip", dest="skip_list", type=int, action="append", default=[], help="数えない PR 番号（試験用の PR など）")
    args = parser.parse_args(argv)
    repository = args.repo
    if repository is None:
        from murel.profiles import ProfileStore
        repository = ProfileStore().repository()
    if not valid_repository(repository):
        parser.error("--repo owner/repo または有効なプロファイルが必要です")
    if not 1 <= args.first <= args.last:
        parser.error("PR 番号は 1 以上で、最初 ≦ 最後 にしてください")
    if args.last - args.first + 1 > MAX_PR_RANGE:
        parser.error(f"一度に数えられるのは {MAX_PR_RANGE} 件までです")
    token = generate_token()
    require_private_repository(repository, token)
    counter = collections.defaultdict(collections.Counter)
    issue_list = []
    for pr_number in range(args.first, args.last + 1):
        if pr_number in args.skip_list:
            continue
        head_sha = pr_head(repository, pr_number, token)
        if head_sha is None:
            issue_list.append(pr_number)
            continue
        count_pr(repository, pr_number, token, counter, head_sha)
    names = {person["id"]: person["name"] for person in read_roster()["employees"]}
    print(f"PR #{args.first}〜#{args.last}" + (f"（除外: {', '.join(map(str, args.skip_list))}）" if args.skip_list else "")
          + (f"（PR ではなく Issue のため数えず: {', '.join(map(str, issue_list))}）" if issue_list else ""))
    for line in report_lines(counter, names) or ["Bot の指摘はありませんでした。"]:
        print(line)
    print(f"「{CHANGED}」は、指摘の行か引用したコードが、そのあと書き換えられたもの（偶然の書き換えも含む）。"
          "テストを別ファイルに足して応えた指摘などは数えられないため、実際より少なめに出る。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError:
        sys.exit("Token generation failed")
    except urllib.error.HTTPError as error:
        sys.exit(f"GitHub API error: {error.code}")
    except (ValueError, OSError) as error:
        sys.exit(f"処理を中止しました: {error}")
