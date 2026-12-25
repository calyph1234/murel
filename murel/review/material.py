"""AI のレビューに渡す材料：機械のチェックの結果、変更したファイルのまわりの関数の目次（.pyi の形）、担当ごとの事実（murel/review/fact/）。

まわりの範囲は、変更したファイル・それが使っている先・それを使っている側。テストと資料は、どれにも入れない
（テストの差分は diffs にあり、目次にしても役に立たないため）。
"""
import sys
import tarfile
import zlib

from murel.integrations import github_archive
from murel.lint import MemorySource
from murel.lint.dependency import RULE_FILE, RuleError
from murel.lint.run import file_edges, findings, stub_map
from murel.review import fact
from murel.review.ai import RELATION_CHANGED, RELATION_USED_BY, RELATION_USES, is_supporting_file
from murel.review.diff import get_added_lines

MAX_LINT_FINDINGS = 50


def is_readable(path):
    """AI の材料にするファイル（コードと、依存の向きのルール）。"""
    return path.endswith(".py") or path == RULE_FILE


def build(source, added_line_map):
    """材料を作る。変更にコードのファイルがなければ None。added_line_map は、パス → この PR で足した行の集まり。

    機械のチェックの結果は、変更したファイルの分を必ず渡す（文法の誤りで目次を作れないファイルも）。
    """
    stub = stub_map(source)
    changed_code_set = {path for path in added_line_map
                        if path in source.paths("*") and is_readable(path) and not is_supporting_file(path)}
    changed_set = changed_code_set & set(stub)
    if not changed_code_set:
        return None
    edge_set = file_edges(source)
    uses_set = {target for path, target in edge_set
                if path in changed_set and not is_supporting_file(target)} - changed_set
    used_by_set = {path for path, target in edge_set if target in changed_set and not is_supporting_file(path)}
    used_by_set -= changed_set | uses_set
    signature_list = [{"path": path, "relation": relation, "stub": stub[path]}
                      for relation, path_set in ((RELATION_CHANGED, changed_set), (RELATION_USES, uses_set),
                                                 (RELATION_USED_BY, used_by_set))
                      for path in sorted(path_set)]
    nearby_set = changed_code_set | uses_set | used_by_set
    # 上限で切るときに、変更したファイルの分が残るよう、先に並べる。
    nearby_list = sorted((finding for finding in findings(source) if finding.path in nearby_set),
                         key=lambda finding: (finding.path not in changed_code_set, finding.path, finding.line))
    finding_list = [{"path": finding.path, "line": finding.line, "kind": finding.kind, "message": finding.message}
                    for finding in nearby_list]
    return {"lint_findings": finding_list[:MAX_LINT_FINDINGS], "signatures": signature_list,
            "facts": fact.collect_all(source, {path: added_line_map[path] for path in sorted(changed_code_set)})}


def describe(material):
    if material is None:
        return "なし（目次を作れるファイルが変更にありません）"
    count = {relation: sum(1 for item in material["signatures"] if item["relation"] == relation)
             for relation in (RELATION_CHANGED, RELATION_USES, RELATION_USED_BY)}
    return (f"指摘 {len(material['lint_findings'])} 件、目次 {len(material['signatures'])} ファイル"
            f"（変更 {count[RELATION_CHANGED]}・使っている先 {count[RELATION_USES]}・使っている側 {count[RELATION_USED_BY]}）")


def fetch(repository, sha, file_list, token):
    """PR の時点のコードを GitHub から1回で取り、材料を作る。"""
    return prepare(lambda: github_archive.read_text_files(github_archive.download(repository, sha, token), is_readable),
                   file_list)


def prepare(read_code, file_list):
    """read_code() が返すコード（パス → 中身）から材料を作る。読めなければ理由を表示して None（レビューは続ける）。"""
    try:
        text = read_code()
        material = build(MemorySource(text), {file["filename"]: get_added_lines(file.get("patch") or "")
                                             for file in file_list})
    # 通信・圧縮ファイル（壊れた gzip は zlib.error になることがある）・ルールの誤り
    except (OSError, ValueError, EOFError, zlib.error, tarfile.TarError, RuleError) as error:
        print(f"機械のチェック: 渡せませんでした（{error}）。差分だけでレビューします", file=sys.stderr)
        return None
    print(f"機械のチェック: {describe(material)}", file=sys.stderr)
    return material
