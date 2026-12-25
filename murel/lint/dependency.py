"""依存の向きのチェック。言語によらない部分（ルールの読み込みと判定）。

ルールは、調べるリポジトリの lint_rules.json（コミット済みのもの）に段（層）で書く。
下の段の部品は、上の段の部品を使ってはいけない。同じ段どうしは自由。
あわせて、どの段にも入っていない部品と、部品どうしの循環（A → B → A）を見つける。
各言語の調べ役は、parts（部品 → その部品の最初のファイル）と dependencies（Dependency の一覧）を返す。
"""
import json
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter

from murel.lint import Finding

RULE_FILE = "lint_rules.json"
KIND_UPWARD = "上の段を使っている"
KIND_UNASSIGNED = "段に入っていない部品"
KIND_CYCLE = "循環している"


class RuleError(Exception):
    """lint_rules.json の書き方が正しくない。"""


@dataclass(frozen=True)
class Dependency:
    """部品 source が部品 target を使っている（path の line 行目）。"""
    source: str
    target: str
    path: str
    line: int


@dataclass(frozen=True)
class Rule:
    package: str
    layer_list: tuple  # (段の名前, 部品の一覧) を、下の段から順に

    def level(self):
        """部品 → 段の番号（1 から）。"""
        return {part: number for number, (_, part_list) in enumerate(self.layer_list, 1) for part in part_list}

    def label(self, part):
        number = self.level()[part]
        return f"{part}（{number}段目 {self.layer_list[number - 1][0]}）"


def read_rule(source):
    """lint_rules.json を読む。ファイルがなければ None（依存の向きは調べない）。"""
    if RULE_FILE not in source.paths(RULE_FILE):
        return None
    try:
        data = json.loads(source.read(RULE_FILE))
        if not isinstance(data["layers"], list) or not all(
                isinstance(layer, dict) and isinstance(layer["parts"], list) for layer in data["layers"]):
            raise RuleError(f"{RULE_FILE}：layers と、各段の parts は、一覧（[ ]）で書いてください")
        layer_list = tuple((layer["name"], tuple(layer["parts"])) for layer in data["layers"])
        rule = Rule(data["package"], layer_list)
    except (ValueError, KeyError, TypeError) as error:
        raise RuleError(f"{RULE_FILE} が読めません（package と layers の name・parts が要ります）: {error}") from error
    if not isinstance(rule.package, str) or not rule.package:
        raise RuleError(f"{RULE_FILE}：package は、空でない文字列で書いてください")
    if not all(isinstance(text, str) and text for name, part_list in layer_list for text in (name, *part_list)):
        raise RuleError(f"{RULE_FILE}：段の name と parts は、空でない文字列で書いてください")
    seen = set()
    for _, part_list in layer_list:
        for part in part_list:
            if part in seen:
                raise RuleError(f"{RULE_FILE}：{part} が2つの段に入っています")
            seen.add(part)
    return rule


def check(rule, part_path, dependency_list):
    """段のルール・段に入っていない部品・循環を調べる。part_path は 部品 → その部品の最初のファイル。"""
    unknown_list = sorted(set(rule.level()) - set(part_path))
    if unknown_list:
        raise RuleError(f"{RULE_FILE} に、ない部品が書いてあります：{', '.join(unknown_list)}")
    level = rule.level()
    finding_list = [Finding(path, 1, KIND_UNASSIGNED, f"{part} を {RULE_FILE} のどれかの段に入れてください")
                    for part, path in sorted(part_path.items()) if part not in level]
    for dependency in dependency_list:
        if dependency.source in level and dependency.target in level and level[dependency.source] < level[dependency.target]:
            finding_list.append(Finding(dependency.path, dependency.line, KIND_UPWARD,
                                        f"{rule.label(dependency.source)}が {rule.label(dependency.target)}を使っている"))
    return finding_list + cycles(dependency_list)


def cycles(dependency_list):
    """部品どうしの循環を、見つからなくなるまで1つずつ出す（見つけた循環の1本をはずして、また探す）。"""
    edge = {}
    for dependency in sorted(dependency_list, key=lambda item: (item.path, item.line)):
        edge.setdefault((dependency.source, dependency.target), dependency)
    finding_list = []
    while True:
        graph = {}
        for source, target in edge:
            graph.setdefault(source, set()).add(target)
        try:
            tuple(TopologicalSorter(graph).static_order())
            return finding_list
        except CycleError as error:
            _, cycle_path = error.args  # CycleError は (説明の文, 循環の道すじ [A, ..., A]) を持つ
            # graphlib は使われる側から並べるので、使う側からに直す
            part_list = list(reversed(cycle_path))
            first = edge[(part_list[0], part_list[1])]
            finding_list.append(Finding(first.path, first.line, KIND_CYCLE, " → ".join(part_list)))
            del edge[(part_list[0], part_list[1])]
