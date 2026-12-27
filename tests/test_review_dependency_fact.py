import unittest

from murel.review.dependency_fact import MAX_CYCLE_COUNT, MAX_IMPACT_COUNT, collect, find_cycles, impact


class DependencyFactTests(unittest.TestCase):
    def test_no_dependency(self):
        self.assertEqual(collect(set()), {"edge_count": 0, "cycle_count": 0, "cycles": [], "impact": []})

    def test_cycle_is_shown_from_user_to_used(self):
        self.assertEqual(find_cycles({("a", "b"), ("b", "c"), ("c", "a"), ("d", "a")}), ["a → b → c → a"])

    def test_impact_counts_indirect_users_once(self):
        # base を a と b が使い、top が a と b の両方を使う。
        edge_set = {("a", "base"), ("b", "base"), ("top", "a"), ("top", "b")}
        self.assertEqual(impact(edge_set), [{"path": "base", "direct": 2, "total": 3},
                                            {"path": "a", "direct": 1, "total": 1},
                                            {"path": "b", "direct": 1, "total": 1}])

    def test_impact_does_not_count_the_file_itself_in_a_cycle(self):
        self.assertEqual([item["total"] for item in impact({("a", "b"), ("b", "a")})], [1, 1])

    def test_lists_are_limited_but_the_cycle_count_is_not(self):
        pair_count = MAX_CYCLE_COUNT + MAX_IMPACT_COUNT
        edge_set = {edge for i in range(pair_count) for edge in ((f"a{i}", f"b{i}"), (f"b{i}", f"a{i}"))}
        fact = collect(edge_set)
        self.assertEqual(fact["cycle_count"], pair_count)
        self.assertEqual((len(fact["cycles"]), len(fact["impact"])), (MAX_CYCLE_COUNT, MAX_IMPACT_COUNT))
