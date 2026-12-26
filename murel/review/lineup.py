"""普段のレビューの顔ぶれ（review_lineup.json）。変更の内容で、条件つきの担当を呼ぶかを決める。"""
import argparse
import fnmatch
import json
import subprocess
import sys

from murel.employees.registry import display, is_employee_id, select_employee
from murel.integrations.github_api import SHORT_SHA_LENGTH, valid_repository
from murel.lint import safe_text
from murel.paths import CONFIG_DIR
from murel.pricing import check_model, model_for
from murel.review.ai import is_last_reviewer
from murel.review.skip import skip_lines

LINEUP = CONFIG_DIR / "review_lineup.json"
# 各担当のレビューを起動するモジュール（cli を通さない。murel/review/team.py と同じやり方）。
REVIEW_MODULE = "murel.review.engine"


def valid_rule(rule):
    return (isinstance(rule, dict) and set(rule) == {"reason", "patterns", "keywords"}
            and isinstance(rule["reason"], str) and rule["reason"].strip() != ""
            and all(isinstance(rule[key], list) and all(isinstance(x, str) and x for x in rule[key])
                    for key in ("patterns", "keywords")))


def review_order(employee_id_list):
    """社員IDを、普段のレビューの順番に並べる。顔ぶれにない担当（order にいない）は、最後の担当の前に入れる。"""
    order = read_lineup()["order"]
    ordered_list = ([employee_id for employee_id in order if employee_id in employee_id_list]
                    + [employee_id for employee_id in employee_id_list if employee_id not in order])
    last_reviewer_list = [employee_id for employee_id in ordered_list if is_last_reviewer(employee_id)]
    return [employee_id for employee_id in ordered_list if employee_id not in last_reviewer_list] + last_reviewer_list


def read_lineup(path=LINEUP):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(data, dict) and set(data) == {"order", "conditional"}
            and isinstance(data["order"], list) and data["order"]
            # 重複の判定（set）は、要素が社員IDの文字列だと確かめてから行う。
            and all(map(is_employee_id, data["order"])) and len(set(data["order"])) == len(data["order"])
            and isinstance(data["conditional"], dict) and set(data["conditional"]) <= set(data["order"])
            and all(map(valid_rule, data["conditional"].values()))):
        raise ValueError("review_lineup.json の形式を確認してください（order は社員IDの一覧、conditional は社員IDごとに reason・patterns・keywords）")
    return data


def added_text(patch):
    return "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))


def matched_reason(files, rule):
    """条件に当たったファイルと理由。当たらなければ None。"""
    for file in files:
        name = file["filename"].lower()
        if any(fnmatch.fnmatch(name, pattern.lower()) for pattern in rule["patterns"]):
            return f"{file['filename']}（ファイル名）"
        if not file.get("patch"):
            # 大きなファイルなどで差分を読めないときは、見逃さないよう呼ぶ側に倒す。
            return f"{file['filename']}（差分を読めないため）"
        text = added_text(file["patch"]).lower()
        hit = next((word for word in rule["keywords"] if word.lower() in text), None)
        if hit:
            return f"{file['filename']}（「{hit}」を追加）"
    return None


def select_lineup(files, lineup):
    """呼ぶ担当を順番どおりに返す。[(社員ID, 呼ぶ理由または None)]。条件に当たらない担当は外す。"""
    result = []
    for employee_id in lineup["order"]:
        rule = lineup["conditional"].get(employee_id)
        if rule is None:
            result.append((employee_id, None))
            continue
        reason = matched_reason(files, rule)
        if reason:
            result.append((employee_id, f"{rule['reason']}：{reason}"))
    return result


def fetch_target(repository, pr_number, token):
    """PR と変更ファイルを取る。取っている間に PR が更新されたら止める（担当の選び方と、レビューする版をそろえるため）。"""
    from murel.review.engine import (check_unchanged, collect_pages, github_get, require_all_files,
                                     require_private_repository)
    require_private_repository(repository, token)
    base = f"/repos/{repository}/pulls/{pr_number}"
    pr = github_get(base, token)
    file_list = collect_pages(f"{base}/files", token)
    require_all_files(pr, file_list)
    return check_unchanged(base, token, pr), file_list


def worst_previous():
    """最後の担当（すみれ）に渡す既出の指摘は、実行するまで分からないので、いちばん多い場合で見積もる。"""
    from murel.review.ai import MAX_PREVIOUS, MAX_PREVIOUS_BODY
    return [{"employee": "0000", "path": "", "line": None, "body": "あ" * MAX_PREVIOUS_BODY}] * MAX_PREVIOUS


def size_warnings(repository, pr, token, file_list, chosen):
    """AI を呼ぶ前に、省くものや止まるものを調べる。"""
    from murel.review.context import read_guidelines
    from murel.review.engine import github_get
    guideline_list = read_guidelines(repository, pr["base"]["sha"], file_list, github_get, token)
    request = {"title": pr.get("title") or "", "body": pr.get("body") or ""}
    return input_warnings(file_list, guideline_list, request, chosen)


def input_warnings(file_list, guideline_list, request, chosen):
    """担当ごとの入力を組み立て、省くものや止まるものを WARNING の文にして返す（通信しない）。"""
    from murel.review.ai import input_plan
    warning_list = []
    for employee_id, _ in chosen:
        employee = select_employee(employee_id)
        last = is_last_reviewer(employee_id)
        try:
            note_list = input_plan(file_list, guideline_list, employee, request, worst_previous() if last else None)
        except ValueError as error:
            warning_list.append(f"WARNING: {employee['name']}（{employee_id}）は、止まります（{error}）")
            continue
        condition = "（既出の指摘がいちばん多い場合）" if last else ""
        warning_list += [f"WARNING: {employee['name']}（{employee_id}）は、入力が大きいため{condition}、{note}"
                         for note in note_list]
    return warning_list


def confirm(yes, ask=input, interactive=None):
    """続けてよいかを聞く。--yes なら聞かない。答える人がいない（端末がない）のに --yes もなければ止める。"""
    if yes:
        print("--yes のため、確認せずに続けます。")
        return True
    if not (sys.stdin.isatty() if interactive is None else interactive):
        print("答える人がいない（端末がない）ため止めました。続けるには --yes を付けてください。", file=sys.stderr)
        return False
    return ask("続けますか？ [y/N] ").strip().lower() in ("y", "yes")


def show_lineup(chosen):
    for employee_id, reason in chosen:
        print(display(select_employee(employee_id)) + (f"　← {safe_text(reason)}" if reason else ""))


def review_command(repository, pr, employee_id, model=None):
    """1人分のレビューを AI で行い、投稿するコマンド。PR が pr の版から更新されていたら、AI を呼ぶ前に止まる。"""
    command = [sys.executable, "-m", REVIEW_MODULE, repository, str(pr["number"]),
               "--ai", "--employee", employee_id, "--publish",
               "--expected-head", pr["head"]["sha"], "--expected-base", pr["base"]["sha"]]
    return command + (["--model", model] if model is not None else [])


def run_reviews(repository, pr, chosen, model=None):
    """選んだ担当に順にレビューさせる。1人でも失敗したら、そこで止める。model は1回だけのモデルの切り替え。"""
    for index, (employee_id, _) in enumerate(chosen):
        code = subprocess.run(review_command(repository, pr, employee_id, model), check=False).returncode
        if code:
            print(f"{employee_id} のレビューで止まりました（終了コード {code}）。"
                  f"{index}人分は終わっています（投稿したレビューは残ります）。"
                  "PR が更新されたときは、下見からやり直してください", file=sys.stderr)
            return code
    return 0


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="murel lineup", description="普段のレビューを、決まった顔ぶれと順番で行う")
    parser.add_argument("pr", type=int, nargs="?", help="PR番号（--local のときは書かない）")
    parser.add_argument("--local", metavar="フォルダ",
                        help="PRの代わりに、このフォルダの今のブランチを見る（GitHubと通信せず、投稿もしない）")
    parser.add_argument("--base", help="--local で比べる相手のブランチ（既定は main）")
    parser.add_argument("--execute", action="store_true", help="--local のとき、AIでレビューする（有料）")
    parser.add_argument("--repo", help="owner/repo（省略時は有効なプロファイル）")
    parser.add_argument("--publish", action="store_true", help="AIでレビューし、PRに投稿する（有料）")
    parser.add_argument("--yes", action="store_true",
                        help="入力が大きいときの確認を聞かずに続ける（GitHub Actions など、答える人がいないとき）")
    parser.add_argument("--model", help="この1回だけ使うモデル（models.json の price にあるもの。"
                                        "担当ごとのモデルがある担当には効かない）")
    args = parser.parse_args(argv)
    if args.model is not None:
        try:
            check_model(args.model)
        except ValueError as error:
            parser.error(str(error))
    if args.local is not None:
        if args.pr is not None or args.publish or args.repo is not None:
            parser.error("--local は、PR番号・--repo・--publish と一緒に使えません")
        args.base = args.base or "main"
        return args
    if args.pr is None:
        parser.error("PR番号か --local が必要です")
    if args.execute or args.base is not None:
        parser.error("--execute と --base は --local と一緒に使います（PRに投稿するときは --publish）")
    if args.repo is None:
        from murel.profiles import ProfileStore
        args.repo = ProfileStore().repository()
    if not valid_repository(args.repo):
        parser.error("--repo owner/repo または有効なプロファイルが必要です")
    if args.pr < 1:
        parser.error("PR番号は正の整数で指定してください")
    return args


def main(argv=None):
    from murel.review.engine import generate_token
    args = parse_args(argv)
    if args.local is not None:
        from murel.review import local
        return local.main(args)
    token = generate_token()
    pr, files = fetch_target(args.repo, args.pr, token)
    chosen = select_lineup(files, read_lineup())
    print(f"対象コミット: {pr['head']['sha'][:SHORT_SHA_LENGTH]}")
    show_lineup(chosen)
    for line in skip_lines(files):
        print(line)
    if args.model is not None:
        print("この1回のモデル: " + ", ".join(f"{employee_id} {model_for(employee_id, args.model)}"
                                             for employee_id, _ in chosen))
    warning_list = size_warnings(args.repo, pr, token, files, chosen)
    for warning in warning_list:
        print(warning)
    if not args.publish:
        print(f"計画のみ。AIは呼び出していません（実行すると{len(chosen)}回）。")
        return 0
    if warning_list and not confirm(args.yes):
        print("レビューを始めずに止めました。AIは呼び出していません。")
        return 1
    return run_reviews(args.repo, pr, chosen, args.model)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        sys.exit(f"処理を中止しました: {error}")
