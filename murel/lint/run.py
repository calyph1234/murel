"""言語ごとの調べ役をまとめて動かす（staff lint と、AI に渡す材料づくりで使う）。"""
from murel.lint import dependency, python

# 言語ごとの調べ役。足すときは、check・signatures・parts・dependencies・stub_map・file_edges を持つモジュールを並べる。
CHECKER = {"python": python}


def findings(source):
    """すべての調べ役の結果と、lint_rules.json があれば依存の向きの結果を、ファイルと行の順で返す。"""
    finding_list = [finding for checker in CHECKER.values() for finding in checker.check(source)]
    rule = dependency.read_rule(source)
    if rule is not None:
        for checker in CHECKER.values():
            finding_list += dependency.check(rule, checker.parts(source, rule.package),
                                             checker.dependencies(source, rule.package))
    return sorted(finding_list, key=lambda finding: (finding.path, finding.line))


def stub_map(source):
    """パス → そのファイルの目次（.pyi の形）。"""
    return {path: stub for checker in CHECKER.values() for path, stub in checker.stub_map(source).items()}


def file_edges(source):
    """(使う側のパス, 使われる側のパス) の集まり。"""
    return {edge for checker in CHECKER.values() for edge in checker.file_edges(source)}
