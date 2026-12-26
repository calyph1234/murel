"""ローカルのブランチのレビュー（staff lineup --local）。差分などは AI の API に送る。GitHub とは通信せず、投稿もしない。

コミット済みの、分かれ目（--base との共通の親）から HEAD までの差分を、普段のレビューの顔ぶれに見せる。
指摘は画面と Markdown のファイルに出す。ブランチのコードは読むだけで、実行しない。
"""
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from murel.employees.registry import display, select_employee
from murel.lint import Source, safe_text
from murel.paths import unused_path
from murel.review import material as review_material
from murel.review.ai import generate_review, is_last_reviewer
from murel.review.context import collect_guidelines
from murel.review.lineup import confirm, input_warnings, read_lineup, select_lineup, show_lineup
from murel.review.publish import build_review_payload
from murel.review.skip import skip_lines

OUTPUT_DIR = Path.home() / "review-local"


@dataclass(frozen=True)
class LocalTarget:
    """レビューするブランチと、AI に渡す材料。"""
    head: str
    base: str
    file_list: list
    guideline_list: list
    request: dict
    material: dict


def git(root, *args):
    """git を実行し、出力を返す。失敗したら ValueError。"""
    result = subprocess.run(["git", "--literal-pathspecs", "-C", str(root), "-c", "core.quotePath=false", *args],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if result.returncode:
        raise ValueError(f"git {args[0]} が失敗しました: {result.stderr.strip()}")
    return result.stdout


def changed_files(root, base, head):
    """GitHub の PR のファイル一覧と同じ形（filename と patch）で返す。差分のないファイル（画像など）に patch は付けない。"""
    field_list = git(root, "diff", "--name-status", "-z", "-M", base, head).split("\0")[:-1]
    file_list = []
    while field_list:
        # 名前を変えたとき（R）とコピー（C）は、前の名前と今の名前の2つが続く。
        count = 2 if field_list.pop(0)[0] in "RC" else 1
        path_list, field_list = field_list[:count], field_list[count:]
        text = git(root, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "-M", base, head, "--", *path_list)
        _, separator, hunk = text.partition("\n@@ ")
        file_list.append({"filename": path_list[-1], **({"patch": "@@ " + hunk.rstrip("\n")} if separator else {})})
    return file_list


def has_uncommitted_change(root):
    """コミットしていない変更があるか。ファイルを広げていない受け渡し用（bin/local-review）なら、いつも False。"""
    if git(root, "rev-parse", "--is-bare-repository").strip() == "true":
        return False
    return bool(git(root, "status", "--porcelain", "--untracked-files=no"))


def read_target(root, base_name):
    head = git(root, "rev-parse", "HEAD").strip()
    base = git(root, "merge-base", base_name, "HEAD").strip()
    file_list = changed_files(root, base, head)
    if not file_list:
        raise ValueError(f"{base_name} から変わったファイルがありません（コミットしていない変更は見ません）")
    base_path_set = set(git(root, "ls-tree", "-r", "-z", "--name-only", base).split("\0"))

    def read_guideline(path, optional):
        if optional and path not in base_path_set:
            return None
        return git(root, "show", f"{base}:{path}")

    # レビュー担当に渡す「何を頼んだか」を、コミットの説明から作る（PR の題名と説明の代わり）。
    message = git(root, "log", "--reverse", "--format=%B", f"{base}..{head}").strip()
    return LocalTarget(head, base, file_list, collect_guidelines(file_list, read_guideline),
                       {"title": message.split("\n", 1)[0], "body": message},
                       review_material.prepare(lambda: read_code(root), file_list))


def read_code(root):
    source = Source(root)
    return {path: source.read(path) for path in source.paths("*") if review_material.is_readable(path)}


def review_one(target, employee, previous, model):
    """1人分のレビュー。総評も指摘も空なら None。"""
    option = {"previous": previous} if is_last_reviewer(employee["id"]) else {}
    review = generate_review(target.file_list, target.guideline_list, employee, request=target.request,
                             material=target.material, model=model, **option)
    if review is not None:
        # 投稿はしないが、差分にない行への指摘などは、PR のレビューと同じ検査で止める。
        build_review_payload(review, target.file_list, target.head)
    return review


def report(employee, review):
    """1人分の結果の Markdown。"""
    line_list = [f"## {display(employee)}", "", review["summary"] if review else "（総評も指摘もありません）", ""]
    for finding in review["findings"] if review else []:
        line_list += [f"### [{finding['severity']}] {finding['path']}:{finding['line']}", "", finding["body"], ""]
    return safe_text("\n".join(line_list))


def run_reviews(target, chosen, model, path):
    """順にレビューし、1人終わるごとに画面とファイルへ出す（途中で止まっても、終わった分は残る）。"""
    previous = []
    for employee_id, _ in chosen:
        employee = select_employee(employee_id)
        review = review_one(target, employee, previous, model)
        text = report(employee, review)
        print(text, flush=True)
        with path.open("a", encoding="utf-8") as output:
            output.write(text + "\n")
        previous += [{"employee": employee_id, "path": finding["path"], "line": finding["line"], "body": finding["body"]}
                     for finding in (review["findings"] if review else [])]


def new_report(target, output_dir):
    """結果を書くファイルを、見出しだけ書いて作る。"""
    title = target.request["title"]
    commit_range = f"{target.base[:7]} から {target.head[:7]} まで"
    output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = unused_path(output_dir, target.head[:7], ".md")
    path.touch(mode=0o600, exist_ok=False)
    note = "".join(f"{line}\n\n" for line in skip_lines(target.file_list))
    path.write_text(safe_text(f"# {title}\n\n{commit_range}\n\n{note}"), encoding="utf-8")
    return path


def main(args, output_dir=OUTPUT_DIR):
    if has_uncommitted_change(args.local):
        print("WARNING: コミットしていない変更があります。レビューには入りません。")
    target = read_target(args.local, args.base)
    chosen = select_lineup(target.file_list, read_lineup())
    print(safe_text(f"{target.base[:7]} から {target.head[:7]} まで、{len(target.file_list)} ファイル：{target.request['title']}"))
    show_lineup(chosen)
    for line in skip_lines(target.file_list):
        print(safe_text(line))
    warning_list = input_warnings(target.file_list, target.guideline_list, target.request, chosen)
    for warning in warning_list:
        print(warning)
    if not args.execute:
        print(f"計画のみ。AIは呼び出していません（--execute で実行すると{len(chosen)}回、有料）。")
        return 0
    if warning_list and not confirm(args.yes):
        print("レビューを始めずに止めました。AIは呼び出していません。")
        return 1
    path = new_report(target, output_dir)
    try:
        run_reviews(target, chosen, args.model, path)
    finally:
        print(f"保存先: {path}", file=sys.stderr)
    return 0
