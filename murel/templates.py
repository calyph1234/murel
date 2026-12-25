"""文面のテンプレート（templates/ 以下の Markdown）を読み、{{変数名}} に値を差し込む。

- 先頭の --- で囲んだ部分は人間用のメモで、本文には入れない。
- 使える変数は、テンプレートを使うモジュールの TEMPLATE_VARIABLES だけが正本（staff templates 名前 で表示）。
- 値は、その表の取り出し方（value）が返すものだけ。鍵やトークンを表に入れないこと。
- 印を消すのは自由（その値が出ないだけ）。表にない名前を書くと、どの名前が違うかを示して止める。
- 試すときは、use_directory で別のフォルダのテンプレートを使える（その実行の間だけ）。
"""
import argparse
import errno
import importlib
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from murel.paths import PROJECT_ROOT

TEMPLATE_DIR = PROJECT_ROOT / "templates"
SUFFIX = ".md"
MEMO_FENCE = "---"
PLACEHOLDER = re.compile(r"\{\{\s*(.*?)\s*\}\}")
TEMPLATE_NAME = re.compile(r"[a-z0-9-]+(?:/[a-z0-9-]+)*")
# 差し込みが空のときに残る、3行以上の空行（Markdown では空行1つと同じ）。
EXTRA_BLANK_LINES = re.compile(r"\n{3,}")
# テンプレートを持つモジュール。staff templates は、ここに並べたモジュールの表を表示する。
MODULE_LIST = ("murel.review.inspection",)
# use_directory で指定した、この実行で使うフォルダ（None なら TEMPLATE_DIR）。
active_directory = None


@dataclass(frozen=True)
class Variable:
    """テンプレートで使える変数。description は staff templates で表示する説明。"""
    description: str
    value: Callable[[dict], object]


def current_directory():
    return active_directory or TEMPLATE_DIR


def use_directory(directory):
    """この実行の間、テンプレートを directory から読む。中身は check_all で確かめること。"""
    global active_directory
    path = Path(directory).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"テンプレートのフォルダがありません: {path}")
    active_directory = path


def template_path(name, directory=None):
    if not TEMPLATE_NAME.fullmatch(name):
        raise ValueError(f"テンプレートの名前が不正です: {name}")
    return (directory or current_directory()) / f"{name}{SUFFIX}"


def read_body(name, directory=None):
    """テンプレートの本文を読む。リンクは読まない（試し用フォルダのリンクから、鍵などが AI への入力に入らないように）。

    確かめてから読むまでの間に差し替えられないよう、リンクをたどらずに開き、開いたファイルそのものの場所を確かめる。
    """
    path = template_path(name, directory)
    base = (directory or current_directory()).resolve()
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise ValueError(f"テンプレート {name} がありません: {path}") from None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError(f"テンプレート {name} がリンクになっています。普通のファイルにしてください: {path}") from None
        raise
    with os.fdopen(descriptor, encoding="utf-8") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError(f"テンプレート {name} がありません: {path}")
        opened = Path(os.readlink(f"/proc/self/fd/{file.fileno()}"))
        if not opened.is_relative_to(base):
            raise ValueError(f"テンプレート {name} が、テンプレートのフォルダの外にあります（途中のフォルダがリンク）: {path}")
        return split_memo(file.read())[1]


def unknown_variables(name, body, variables):
    unknown_list = sorted({found for found in PLACEHOLDER.findall(body) if found not in variables})
    if not unknown_list:
        return ""
    return (f"テンプレート {name} に、使えない変数があります: "
            + "、".join("{{" + found + "}}" for found in unknown_list)
            + f"（使える変数は staff templates {name} で見られます）")


def check_all(tables, directory=None):
    """表にあるテンプレートが全部そろい、表にある変数だけを使っているかを、AI を呼ぶ前に確かめる。"""
    problem_list = []
    for name, variables in tables.items():
        try:
            problem = unknown_variables(name, read_body(name, directory), variables)
        except (ValueError, OSError) as error:
            problem = str(error)
        if problem:
            problem_list.append(problem)
    if problem_list:
        raise ValueError("テンプレートに問題があります。\n" + "\n".join(problem_list))


def split_memo(text):
    """(メモ, 本文) に分ける。メモは先頭の --- から次の --- まで。"""
    lines = text.split("\n")
    if lines[0].strip() != MEMO_FENCE:
        return "", text
    for index, line in enumerate(lines[1:], 1):
        if line.strip() == MEMO_FENCE:
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1:]).lstrip("\n")
    raise ValueError("テンプレートのメモ（---）が閉じていません")


def render(name, variables, context, directory=None):
    """テンプレート name の本文に、variables（表）の値を差し込む。使っている変数の値だけを取り出す。"""
    body = read_body(name, directory)
    problem = unknown_variables(name, body, variables)
    if problem:
        raise ValueError(problem)
    text = PLACEHOLDER.sub(lambda match: str(variables[match.group(1)].value(context)), body)
    return EXTRA_BLANK_LINES.sub("\n\n", text).strip("\n") + "\n"


def collect(attribute):
    """MODULE_LIST の各モジュールの attribute（テンプレート名 → 値の辞書）を集める。"""
    collected = {}
    for module_name in MODULE_LIST:
        collected.update(getattr(importlib.import_module(module_name), attribute))
    return collected


def collect_tables():
    """テンプレート名 → 変数の表（TEMPLATE_VARIABLES）。"""
    return collect("TEMPLATE_VARIABLES")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="murel templates", description="テンプレートと、使える変数の一覧")
    parser.add_argument("name", nargs="?", help="テンプレートの名前（例：inspect/result）。省くと一覧")
    parser.add_argument("--preview", action="store_true",
                        help="AI を呼ばずに、見本のデータを差し込んだ文面を表示する（無料）")
    parser.add_argument("--template-dir", help="このフォルダのテンプレートを使う（試すとき）")
    args = parser.parse_args(argv)
    tables = collect_tables()
    if args.template_dir:
        use_directory(args.template_dir)
    if args.preview:
        if args.name not in tables:
            parser.error("--preview には、テンプレートの名前を指定してください（staff templates で一覧）")
        print(render(args.name, tables[args.name], collect("TEMPLATE_SAMPLES")[args.name]()), end="")
        return 0
    if args.name is None:
        for name in sorted(tables):
            memo, _ = split_memo(template_path(name).read_text(encoding="utf-8"))
            place = next((line.split(":", 1)[1].strip() for line in memo.splitlines()
                          if line.startswith("使う場所:")), "")
            print(f"{name}　{place}")
        return 0
    if args.name not in tables:
        parser.error(f"テンプレート {args.name} はありません。staff templates で一覧を見られます")
    print(f"{args.name}（{template_path(args.name)}）で使える変数")
    for variable_name, variable in tables[args.name].items():
        print(f"  {{{{{variable_name}}}}}　{variable.description}")
    if not tables[args.name]:
        print("  （なし）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        print(f"テンプレートを表示できません: {error}", file=sys.stderr)
        sys.exit(2)
