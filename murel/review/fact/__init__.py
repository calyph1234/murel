"""担当に渡す、機械で調べた事実（AI を使わない）。調べることごとに、1ファイルに分ける。

だれが何を受け取るかは、config/review_viewpoints.json の fact_list に、下の FACT の名前で書く。
足すときは、次の2つを持つファイルを作り、FACT に1行足す。
- GUIDANCE：受け取る担当への、読み方の指示
- collect(source, added_line_map) -> list[dict]：調べた結果。added_line_map は、パス → この PR で足した行の集まり
"""
from murel.review.fact import long_function

FACT = {"long_function": long_function}


def collect_all(source, added_line_map):
    """名前 → 調べた結果の一覧。"""
    return {name: fact.collect(source, added_line_map) for name, fact in FACT.items()}
