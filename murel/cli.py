"""Short entry points for existing Murel commands（引数なし・端末では対話式）."""
import argparse
import subprocess
import sys

from murel.planning.modes import MODE_LIST
from murel.profiles import ProfileStore

# コマンド → (起動するモジュール, 説明)。
COMMANDS = {
    "employees": ("murel.employees.registry", "社員名簿"),
    "usage": ("murel.operations.usage", "利用台帳"),
    "backup": ("murel.operations.backup", "台帳の保全"),
    "review": ("murel.review.engine", "PRレビュー"),
    "team": ("murel.review.team", "レビュー担当の配置"),
    "meeting": ("murel.planning.meeting", "会議"),
    "plan": ("murel.planning.collaboration", "協働企画"),
    "diverge": ("murel.planning.sessions", "発散資料の生成"),
    "converge": ("murel.planning.sessions", "企画の収束"),
    "research": ("murel.planning.sessions", "現場調査"),
    "inspect": ("murel.review.inspection", "設計点検"),
    "lineup": ("murel.review.lineup", "普段のレビュー（決まった顔ぶれと順番）"),
    "adoption": ("murel.review.adoption", "Bot の指摘の反映率（AIなし）"),
    "argue": ("murel.review.argue", "レビュー後の言い合い（指摘のスレッドへの返信）"),
    "templates": ("murel.templates", "テンプレートと、使える変数の一覧"),
    "lint": ("murel.lint", "AI を使わずに、コードの食い違いを調べる（無料）"),
}
# 引数を読み替えず、そのまま渡すコマンド（あとから足した、引数がそのまま使えるもの）。
DIRECT_COMMAND_LIST = {"inspect", "lineup", "adoption", "argue", "templates", "lint"}
PR_COMMAND_LIST = {"review", "team", "meeting", "plan"}
SESSION_COMMAND_LIST = {"diverge", "converge", "research"}


def build_parser(command):
    parser = argparse.ArgumentParser(prog=f"murel {command}")
    if command in PR_COMMAND_LIST:
        parser.add_argument("pr", type=int)
        parser.add_argument("--repo", help="owner/repo（省略時は有効なプロファイル）")
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument("--execute", action="store_true")
        modes.add_argument("--publish", action="store_true")
        if command in {"review", "meeting"}:
            parser.add_argument("--employee-app", action="store_true")
        if command == "review":
            parser.add_argument("--employee")
            parser.add_argument("--model", help="この1回だけ使うモデル（--execute または --publish と使う）")
            parser.add_argument("--expected-head")
            parser.add_argument("--expected-base")
        elif command in {"plan", "meeting"}:
            if command == "meeting":
                topic = parser.add_mutually_exclusive_group(required=True)
                topic.add_argument("--topic")
                topic.add_argument("--topic-file")
            else:
                parser.add_argument("--topic", required=True)
            if command == "meeting":
                parser.add_argument("--option", action="append", help="比較する案（使う場合は2〜5個）")
                parser.add_argument("--condition", action="append", help="相談者が示す前提・制約（各300文字、最大6件）")
                parser.add_argument("--doc", action="append", help="PRのheadから取得する資料（最大5件）")
                parser.add_argument("--guest", action="append", help="特に呼びたい社員のID（続けて書くと複数）")
                parser.add_argument("--source", help="くじの言葉（例：料理の発酵。省略すると、おまかせ）")
                parser.add_argument("--save", help="会議録Markdownの保存先")
            if command == "plan":
                parser.add_argument("--mode", choices=MODE_LIST)
                parser.add_argument("--seed", type=int)
    return parser


def translate(command, argv):
    result = [sys.executable, "-m", COMMANDS[command][0]]
    if command in DIRECT_COMMAND_LIST:
        return result + argv
    if command in SESSION_COMMAND_LIST:
        return result + [command] + argv
    parser = build_parser(command)
    args = parser.parse_args(argv) if command in PR_COMMAND_LIST or command in {"employees", "usage"} else None
    if command == "backup":
        return result + argv
    if command not in PR_COMMAND_LIST:
        return result
    if args.pr < 1:
        parser.error("PR番号は正の整数で指定してください")
    repo = args.repo or ProfileStore().repository()
    if not repo:
        parser.error("--repo または有効なプロファイルが必要です")
    result += [repo, str(args.pr)]
    if command == "review":
        if args.employee and not (args.execute or args.publish):
            parser.error("--employee には --execute または --publish が必要です")
        if args.execute or args.publish:
            result.append("--ai")
    if getattr(args, "employee_app", False):
        if not args.publish or (command == "review" and not args.employee):
            parser.error("--employee-app には --publish（レビュー時は --employee も）が必要です")
        result.append("--employee-app")
    if args.execute:
        result.append("--dry-run")
    if args.publish:
        result.append("--publish")
    if getattr(args, "model", None) is not None and not (args.execute or args.publish):
        parser.error("--model には --execute または --publish が必要です")
    for key in ("employee", "model", "expected_head", "expected_base", "topic", "topic_file", "mode", "seed", "source"):
        value = getattr(args, key, None)
        if value is not None:
            result += ["--" + key.replace("_", "-"), str(value)]
    if command == "meeting":
        for value in args.option or []:
            result += ["--option", value]
        for value in args.condition or []:
            result += ["--condition", value]
        for value in args.doc or []:
            result += ["--doc", value]
        for value in args.guest or []:
            result += ["--guest", value]
        if args.save is not None:
            result += ["--save", args.save]
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv and sys.stdin.isatty() and sys.stdout.isatty():
        return interactive_main()
    if not argv or argv[0] in {"-h", "--help"}:
        print("使用方法: murel COMMAND [OPTIONS]")
        for name, (_, description) in COMMANDS.items():
            print(f"  {name:12} {description}")
        print("  profile      プロファイル設定")
        print("引数なしで端末から起動すると、質問に答えるだけの対話式になります。")
        print("詳細: murel COMMAND --help")
        return 0
    command = argv.pop(0)
    if command == "profile":
        return profile_main(argv)
    if command not in COMMANDS:
        print(f"不明なコマンド: {command}", file=sys.stderr)
        return 2
    try:
        return subprocess.run(translate(command, argv), check=False).returncode
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2

def interactive_main(wizard=None):
    from murel.interactive import Wizard
    try:
        import readline  # noqa: F401 矢印キーで入力を直せるようにする
    except ImportError:
        pass
    command_args = (wizard or Wizard()).build()
    if command_args is None:
        return 0
    if "--out" in command_args:
        from pathlib import Path
        out_path = Path(command_args[command_args.index("--out") + 1])
        out_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    return main(command_args)


def profile_main(argv):
    parser = argparse.ArgumentParser(prog="murel profile")
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add")
    add.add_argument("name")
    add.add_argument("--repo", required=True)
    use = sub.add_parser("use")
    use.add_argument("name")
    sub.add_parser("list")
    args = parser.parse_args(argv)
    store = ProfileStore()
    try:
        if args.action == "add":
            store.add(args.name, args.repo)
        elif args.action == "use":
            store.use(args.name)
        else:
            data = store.read()
            for name, repo in sorted(data["profiles"].items()):
                marker = "*" if name == data["active"] else " "
                print(f"{marker} {name}: {repo}")
    except (ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    return 0
