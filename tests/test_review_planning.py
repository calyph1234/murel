import argparse
import json
import unittest
from unittest.mock import Mock, patch

from murel.planning import collaboration as p


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads(p.CONFIG.read_text())
        self.ideation = json.loads(p.brainstorm.CONFIG.read_text())
        self.roster = p.read_roster()

    def prepare(self, mode="creative"):
        return p.prepare(self.cfg, self.roster, self.ideation, mode, 42)

    @staticmethod
    def respond(person, context, task, material, keys, options=None, creative=False):
        result = {key: "回答 " + key for key in keys}
        if options:
            result["choice"] = options[0]
        return result

    def joker_calls(self):
        """ぽんへの依頼（自由な案・分野の本質・移す案）を順に返す。"""
        people, plan = self.prepare()
        ask = Mock(side_effect=self.respond)
        p.generate_joker(self.ideation, "議題", people["joker"], plan, ask, Mock())
        return plan, [call.args for call in ask.call_args_list]

    def test_joker_gets_free_ideas_and_transfers_separately(self):
        plan, (free, core, transfer) = self.joker_calls()
        self.assertEqual(free[3], {"topic": "議題", "routes": {
            "I01": "free", "I07": "reframe", "I10": "free", "I16": "reframe", "I19": "purpose"}})
        # 分野の本質を取り出すときは議題を渡さず、移すときは分野の名前を渡さない。
        self.assertEqual(core[3], {"sources": {key: plan[key]["source"]["domain"] for key in ("I04", "I13")}})
        self.assertEqual(transfer[3], {"topic": "議題", "kernels": {"I04": "回答 I04", "I13": "回答 I13"}})
        self.assertIn("固有の特徴", core[2])
        self.assertIn("議題そのものの前提を疑ってよい", free[2])

    def test_joker_prompts_can_be_edited(self):
        self.ideation.update(ideation_prompt="全員の設定", joker_prompt="ぽんの設定", core_prompt="本質の設定",
                             core_use_hint=True)
        plan, (free, core, transfer) = self.joker_calls()
        for call in (free, transfer):
            self.assertIn("全員の設定", call[2])
            self.assertIn("ぽんの設定", call[2])
        self.assertIn("本質の設定", core[2])
        self.assertEqual(core[3]["sources"], {key: plan[key]["source"] for key in ("I04", "I13")})

    def test_invalid_joker_settings_are_rejected(self):
        invalid_map = {"ideation_prompt": ("", None, "x" * 1001), "core_prompt": ("", None, "x" * 1001),
                       "core_use_hint": ("false", 0, None),
                       "joker_routes": ([], ["bogus"] * 7, None, ["free"] * 8),
                       "transfer_rules": ([], None, ["仕組み"], [{"mechanism": "分野名がない"}],
                                          [{"domain": "A", "mechanism": "B"}] * 2, [{"domain": "A"}])}
        original = self.ideation
        for key, value_list in invalid_map.items():
            for value in value_list:
                self.ideation = dict(original, **{key: value})
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.prepare()

    def test_draw_picks_a_domain_from_the_configured_rules(self):
        self.assertEqual(p.brainstorm.draw_transfer_source({"transfer_rules": [{"domain": "登山"}]}), "登山")
        with self.assertRaisesRegex(ValueError, "transfer_rules"):
            p.brainstorm.draw_transfer_source({"transfer_rules": []})

    def test_joker_plan_follows_the_idea_count_and_routes(self):
        for count in range(3, 22):
            self.ideation["count"] = count
            self.assertEqual(len(self.prepare()[1]), (count + 2) // 3)
        self.ideation["count"] = 20
        self.ideation["transfer_rules"] = [{"domain": "麻雀"}, {"domain": "登山"}]
        plan = self.prepare()[1]
        self.assertEqual({item["source"]["domain"] for item in plan.values() if item["route"] == "transfer"},
                         {"麻雀", "登山"})
        self.assertEqual(p.calls_required(plan), 8)
        self.ideation["joker_routes"] = ["free"] * 7
        self.assertEqual(p.calls_required(self.prepare()[1]), 6)

    def test_independence_and_stages(self):
        people, plan = self.prepare()
        ask = Mock(side_effect=self.respond)
        check = Mock()
        body = p.conduct("議題", people, plan, self.ideation, self.cfg, "creative", ask, check, 42)
        self.assertEqual(ask.call_count, 8)
        self.assertEqual(check.call_count, p.calls_required(plan))
        calls = [c.args for c in ask.call_args_list]
        self.assertEqual([c[0]["id"] for c in calls],
                         ["0008", "0005", "0005", "0005", "0007", "0010", "0011", "0001"])
        self.assertEqual(calls[0][3], {"topic": "議題"})
        for c in calls[1:4]:
            self.assertNotIn("core_analysis", c[3])
        self.assertNotIn("topic", calls[2][3])
        self.assertEqual(set(calls[4][3]["originals"]), set(plan))
        self.assertEqual(calls[4][4], ["field_view"])
        self.assertIn("不明というだけで話を止めない", calls[4][2])
        self.assertIn("実際に調べていないことを、調べたように語らない", calls[4][2])
        self.assertNotIn("仮説として語り", calls[4][2])
        for c in calls[5:8]:
            self.assertEqual(c[3]["field_view"], "回答 field_view")
        self.assertNotIn("field", calls[5][3])
        self.assertIn("field_response", calls[5][4])
        self.assertIn("field_response", calls[6][4])
        self.assertEqual(calls[6][3]["harmonizer_response"], "回答 field_response")
        self.assertEqual(calls[7][3]["architect_response"], "回答 field_response")
        self.assertEqual(set(calls[7][3]["candidates"]), {"C1", "C2", "C3"})
        self.assertIn("clusters", calls[6][3])
        self.assertIn("candidates", calls[7][3])
        for c in calls[4:7]:
            self.assertIn("技術", c[2])
            self.assertNotIn("採択", c[3])
        self.assertIn("採択案 C1", body)
        steps = ["1. 本筋の分析", "2. 独立発想", "3. 現場からの見立て（仮説）",
                 "4. 組み合わせ", "5. 企画の構造化"]
        self.assertEqual([body.index(step) for step in steps], sorted(body.index(step) for step in steps))
        self.assertIn("6. 決裁（先に表示）", body)
        self.assertNotIn("仮想現場での発展", body)
        self.assertIn(r"回答 field\_view", body)
        self.assertIn("現場の見立てへの応答", body)
        self.assertIn("現場の見立てを受けて具体化した点", body)
        visible, hidden = body.split("<summary>生成情報・発想の起点</summary>", 1)
        self.assertIn("planning-v3", hidden)
        self.assertNotIn("seed", visible)
        self.assertNotIn("発想の起点", visible)

    def test_practical_without_joker(self):
        people, plan = self.prepare("practical")
        self.assertFalse(plan)
        self.assertNotIn("joker", people)
        ask = Mock(side_effect=self.respond)
        body = p.conduct("議題", people, plan, self.ideation, self.cfg, "practical", ask, Mock(), 42)
        self.assertEqual(ask.call_count, p.calls_required(plan))
        self.assertEqual(ask.call_count, 5)
        self.assertNotIn("0005", [c.args[0]["id"] for c in ask.call_args_list])
        calls = [c.args for c in ask.call_args_list]
        self.assertEqual(calls[1][4], ["field_view"])
        self.assertEqual(calls[2][3]["originals"], {})
        self.assertIn("2. 現場からの見立て", body)
        self.assertIn("5. 決裁（先に表示）", body)
        self.assertNotIn("独立発想", body)
        for c in calls[2:]:
            self.assertEqual(c[3]["field_view"], "回答 field_view")

    def test_invalid_assignment(self):
        self.cfg["roles"]["field"] = "0008"
        with self.assertRaises(ValueError):
            self.prepare()

    def test_plan_no_api(self):
        args = argparse.Namespace(repository="owner/repo", pr_number=3, topic="議題",
                                  mode="balanced", seed=42, publish=False, dry_run=False)
        with patch.object(p.m, "generate_token") as token, patch.object(p.m, "check_capacity") as quota:
            ask = Mock()
            p.run(args, ask)
            token.assert_not_called()
            quota.assert_not_called()
            ask.assert_not_called()

    def test_duplicate_before_ai(self):
        args = argparse.Namespace(repository="owner/repo", pr_number=3, topic="議題",
                                  mode="balanced", seed=42, publish=True, dry_run=False)
        pr = {"head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}
        with patch.object(p.m, "generate_token", return_value="mock"), \
                patch.object(p.m, "github_get", return_value=pr), \
                patch.object(p.m, "check_pr"), patch.object(p.m, "already_posted", return_value=True), \
                patch.object(p.m, "check_capacity") as quota:
            ask = Mock()
            p.run(args, ask)
            quota.assert_not_called()
            ask.assert_not_called()

    def test_dry_run_never_posts(self):
        args = argparse.Namespace(repository="owner/repo", pr_number=3, topic="議題",
                                  mode="practical", seed=42, publish=False, dry_run=True)
        pr = {"head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}}
        with patch.object(p.m, "generate_token", return_value="mock"), \
                patch.object(p.m, "github_get", return_value=pr), \
                patch.object(p.m, "check_pr"), patch.object(p.m, "publish_review") as publish, \
                patch.object(p.m, "check_capacity") as quota:
            ask = Mock(side_effect=self.respond)
            p.run(args, ask)
            quota.assert_called_once_with(5)
            publish.assert_not_called()
            self.assertEqual(ask.call_count, 5)
