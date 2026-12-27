"""ファイルどうしの依存から分かる事実（設計点検の材料。AI を使わない）。

言語によらない。依存は (使う側のパス, 使われる側のパス) の集まりで受け取る（murel/lint/run.py の file_edges）。
"""
from murel.lint.dependency import Dependency, cycles

MAX_CYCLE_COUNT = 10
MAX_IMPACT_COUNT = 10


def collect(edge_set):
    """循環と、直したときの影響の広さ。一覧は上限までにし、循環は全部の数も返す。"""
    cycle_list = find_cycles(edge_set)
    return {"edge_count": len(edge_set), "cycle_count": len(cycle_list), "cycles": cycle_list[:MAX_CYCLE_COUNT],
            "impact": impact(edge_set)[:MAX_IMPACT_COUNT]}


def find_cycles(edge_set):
    """循環の道すじ（A → B → A）の一覧。"""
    # 行は使わないので、どの依存も 1 にする。
    return [finding.message for finding in cycles([Dependency(source, target, source, 1)
                                                   for source, target in sorted(edge_set)])]


def impact(edge_set):
    """使われているファイルごとの、直接使うファイルの数（direct）と、間接も含めた数（total）。total の多い順。"""
    user_map = {}
    for source, target in edge_set:
        user_map.setdefault(target, set()).add(source)
    impact_list = [{"path": path, "direct": len(user_set), "total": len(reachable(user_map, path))}
                   for path, user_set in user_map.items()]
    return sorted(impact_list, key=lambda item: (-item["total"], -item["direct"], item["path"]))


def reachable(user_map, path):
    """path を直接・間接に使っているファイル（循環していても、path 自身は含めない）。"""
    seen, waiting = {path}, [path]
    while waiting:
        for user in user_map.get(waiting.pop(), ()):
            if user not in seen:
                seen.add(user)
                waiting.append(user)
    return seen - {path}
