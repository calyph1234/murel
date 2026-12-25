"""staff lint：AI を使わずに（無料で）、コミット済みのコードの食い違いを調べる。"""
import argparse
import subprocess
import sys

from murel.lint import Source, dependency, safe_text, to_json
from murel.lint.run import CHECKER, findings
from murel.paths import PROJECT_ROOT

FOUND_EXIT = 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="murel lint", description="AI を使わずに、コードの食い違いを調べる（無料）")
    parser.add_argument("--path", default=str(PROJECT_ROOT), help="調べるリポジトリ（既定はこのBot自身）")
    parser.add_argument("--signatures", action="store_true", help="関数の目次（.pyi の形）を表示する")
    parser.add_argument("--json", action="store_true", help="結果を JSON で出す（ほかの道具に渡すとき）")
    args = parser.parse_args(argv)
    source = Source(args.path)
    if args.signatures:
        print(safe_text("\n".join(checker.signatures(source) for checker in CHECKER.values())), end="")
        return 0
    finding_list = findings(source)
    if args.json:
        print(to_json(finding_list))
    else:
        for finding in finding_list:
            print(safe_text(finding.text()))
        print(f"{len(finding_list)} 件見つかりました（コミット済みのファイルだけを調べました）" if finding_list
              else "問題は見つかりませんでした（コミット済みのファイルだけを調べました）")
    return FOUND_EXIT if finding_list else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except dependency.RuleError as error:
        print(f"調べられませんでした: {error}", file=sys.stderr)
        sys.exit(2)
    except subprocess.CalledProcessError as error:
        print(f"調べられませんでした（Git のリポジトリで、コミットがあるか確かめてください）: {error.stderr.strip()}",
              file=sys.stderr)
        sys.exit(2)
