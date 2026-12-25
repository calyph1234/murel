import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from murel.paths import CONFIG_DIR, PROJECT_ROOT
from murel import pricing
from murel.review import ai
from murel.employees.registry import select_employee

FILES = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]
REVIEWER = {"id": "0002", "specialty": "セキュリティ", "personality": "慎重", "focus": "正確性"}


class NamingStyleTests(unittest.TestCase):
    def write(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "styles.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_reads_style_for_employee(self):
        path = self.write({"0002": {"viewpoint": "保守性", "naming": "長くても具体的"}})
        self.assertEqual(ai.read_viewpoint("0002", path), {"viewpoint": "保守性", "naming": "長くても具体的"})
        self.assertIsNone(ai.read_viewpoint("0009", path))

    def test_missing_file_means_no_style(self):
        self.assertIsNone(ai.read_viewpoint("0002", Path(tempfile.gettempdir()) / "no-such-viewpoints.json"))

    def test_invalid_style_is_rejected(self):
        for data in (["0002"], {"0002": "保守性"}, {"0002": {"naming": "a"}}, {"0002": {"viewpoint": "a", "extra": "a"}},
                     {"0002": {"viewpoint": "", "naming": "a"}}, {"0002": {"viewpoint": 1, "naming": "a"}},
                     {"0002": {"viewpoint": "a", "naming": "あ" * 301}}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ai.read_viewpoint("0002", self.write(data))

    def test_request_includes_style_and_naming_rule(self):
        request = ai.build_request(FILES, employee=dict(REVIEWER))
        reviewer = json.loads(request["input"])["reviewer"]
        self.assertIn("長くても具体的", reviewer["naming_style"])
        self.assertIn("安全か", reviewer["viewpoint"])
        self.assertIn("viewpoint", request["instructions"])
        self.assertIn("naming_style", request["instructions"])
        self.assertIn("info", request["instructions"])

    def test_pr_title_and_body_are_sent_as_limited_request(self):
        request = ai.build_request(FILES, employee=dict(REVIEWER),
                                   request={"title": "題" * 400, "body": "本文" * 3000})
        sent = json.loads(request["input"])["request"]
        self.assertEqual(len(sent["title"]), ai.MAX_REQUEST_TITLE)
        self.assertEqual(len(sent["body"]), ai.MAX_REQUEST_BODY)
        self.assertTrue(sent["body_truncated"])
        self.assertIn("request", request["instructions"])

    def test_no_request_means_no_request_field(self):
        self.assertNotIn("request", json.loads(ai.build_request(FILES)["input"]))

    def test_invalid_request_is_rejected(self):
        for value in ("題名", {"title": 1}, {"body": None}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ai.build_request(FILES, request=value)

    def test_naming_is_optional(self):
        path = self.write({"0006": {"viewpoint": "変えられるか"}})
        self.assertEqual(ai.read_viewpoint("0006", path), {"viewpoint": "変えられるか"})
        request = ai.build_request(FILES, employee=dict(REVIEWER, id="0006"))
        reviewer = json.loads(request["input"])["reviewer"]
        self.assertIn("変えやすさ", reviewer["viewpoint"])
        self.assertNotIn("naming_style", reviewer)

    def test_only_komugi_checks_naming_rules(self):
        for employee_id in ("0001", "0002", "0003", "0004", "0006"):
            with self.subTest(employee_id=employee_id):
                instructions = ai.build_request(FILES, employee=dict(REVIEWER, id=employee_id))["instructions"]
                self.assertIn(ai.VIEWPOINT_GUIDANCE, instructions)
                self.assertEqual(ai.LAST_REVIEWER_GUIDANCE in instructions, employee_id == "0001")
                self.assertEqual(ai.NAMING_RULE_GUIDANCE in instructions, employee_id == "0004")

    def test_default_review_checks_naming_rules_without_viewpoint(self):
        instructions = ai.build_request(FILES)["instructions"]
        self.assertIn(ai.GENERAL_NAMING_GUIDANCE, instructions)
        self.assertNotIn(ai.VIEWPOINT_GUIDANCE, instructions)

    def test_magic_values_are_owned_by_komugi_and_tsumugi(self):
        # 意味の読めない値はこむぎ、重複した値はつむぎ（どちらの観点にも書いておかないと素通りする）。
        self.assertIn("マジックナンバー", ai.read_viewpoint("0004")["viewpoint"])
        self.assertIn("何か所にも", ai.read_viewpoint("0006")["viewpoint"])

    def test_mame_believes_in_data_driven_design(self):
        self.assertIn("データ駆動", ai.read_viewpoint("0015")["philosophy"])

    def test_suzu_must_point_out_missing_tests(self):
        self.assertIn("必ず指摘する", ai.read_viewpoint("0003")["viewpoint"])

    def test_naming_rules_must_be_boolean(self):
        with self.assertRaises(ValueError):
            ai.read_viewpoint("0004", self.write({"0004": {"viewpoint": "a", "naming_rules": "yes"}}))

    def test_azuki_and_kinako_have_review_viewpoints(self):
        self.assertIn("削れるもの", ai.read_viewpoint("0013")["viewpoint"])
        self.assertIn("依存の向き", ai.read_viewpoint("0014")["viewpoint"])

    def test_only_sumire_is_last_reviewer(self):
        data = json.loads((CONFIG_DIR / "review_viewpoints.json").read_text(encoding="utf-8"))
        self.assertEqual([key for key, entry in data.items() if entry.get("last_reviewer")], ["0001"])
        # 見落とし拾いはやめ、ほかの担当と同じく観点の外は指摘しない。
        self.assertNotIn("見落とし", data["0001"]["viewpoint"])
        instructions = ai.build_request(FILES, employee=dict(REVIEWER, id="0001"))["instructions"]
        self.assertIn(ai.VIEWPOINT_GUIDANCE, instructions)

    def test_previous_findings_are_limited_and_sent(self):
        previous = [{"employee": "0003", "path": "x.py", "line": 1, "body": "あ" * 1000}] * 50
        request = ai.build_request(FILES, employee=dict(REVIEWER, id="0001"), previous=previous)
        sent = json.loads(request["input"])["previous_findings"]
        self.assertEqual(len(sent), ai.MAX_PREVIOUS)
        self.assertEqual(len(sent[0]["body"]), ai.MAX_PREVIOUS_BODY)
        self.assertIn("previous_findings", request["instructions"])

    def test_invalid_previous_findings_are_rejected(self):
        for value in ("指摘", [1], [{"body": 1}]):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ai.build_request(FILES, previous=value)

    def test_tsumugi_can_review(self):
        roster = json.loads((CONFIG_DIR / "employees.json").read_text(encoding="utf-8"))
        tsumugi = next(person for person in roster["employees"] if person["id"] == "0006")
        self.assertIn("review", tsumugi["permissions"])

    def test_request_without_employee_has_no_style(self):
        self.assertNotIn("reviewer", json.loads(ai.build_request(FILES)["input"]))

    def test_each_reviewer_has_a_different_viewpoint(self):
        data = json.loads((CONFIG_DIR / "review_viewpoints.json").read_text(encoding="utf-8"))
        self.assertEqual(len({entry["viewpoint"] for entry in data.values()}), len(data))

    def test_philosophy_and_model(self):
        # 思想は断定口調で伝え、重さは info のまま。推論なしのモデルの扱いは、見本の割り当てで試す。
        with tempfile.TemporaryDirectory() as tmp, patch.dict(pricing.EMPLOYEE_MODEL, {"0015": "gpt-4o-mini"}):
            path = Path(tmp) / "viewpoints.json"
            path.write_text(json.dumps({"0004": {"viewpoint": "可読性。", "philosophy": "可変は悪。"},
                                        "0015": {"viewpoint": "原則。"}}), encoding="utf-8")
            original = ai.read_viewpoint
            with patch.object(ai, "read_viewpoint", lambda employee_id: original(employee_id, path)):
                komugi = ai.build_request(FILES, employee=select_employee("0004"))
                mame = ai.build_request(FILES, employee=select_employee("0015"))
            self.assertEqual(json.loads(komugi["input"])["reviewer"]["philosophy"], "可変は悪。")
            self.assertIn("断定口調", komugi["instructions"])
            self.assertEqual((komugi["model"], komugi["reasoning"]), (ai.MODEL, {"effort": "low"}))
            self.assertEqual(mame["model"], "gpt-4o-mini")
            self.assertNotIn("reasoning", mame)
            # モデルは models.json に書く。観点のファイルに書いたら、書き方の誤りとして止める。
            path.write_text(json.dumps({"0004": {"viewpoint": "可読性。", "model": "gpt-6-luna"}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                ai.read_viewpoint("0004", path)

    def test_info_only_reviewer(self):
        # まめ（info_only）は、プログラム側で info にそろえる。
        reply = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(
            {"summary": "引数が多すぎます。", "findings": [
                {"severity": "warning", "path": "x.py", "line": 1, "body": "引数が多すぎます。"},
                {"severity": "critical", "path": "x.py", "line": 1, "body": "鍵を出力しています。"},
                {"severity": "info", "path": "x.py", "line": 9, "body": "差分にない行です。"}]})}]}]}
        with patch.object(ai, "request_response", return_value=reply), \
                patch.object(ai, "build_request", return_value={}):
            # validate_review は差し替えない（形式の検証を通ったあとで、差分外の行を外すことを確かめる）
            mame = ai.generate_review(FILES, employee=select_employee("0015"))
            komugi = ai.generate_review(FILES, employee=select_employee("0004"))
        self.assertEqual([f["severity"] for f in mame["findings"]], ["info", "critical"])
        # 差分にない行への指摘は、まめだけ外す（ほかの担当は従来どおり公開前の検証で止める）。
        self.assertEqual(len(komugi["findings"]), 3)
        self.assertEqual(komugi["findings"][0]["severity"], "warning")

    def empty_summary_review(self, employee_id, finding_list, summary=" "):
        reply = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(
            {"summary": summary, "findings": finding_list})}]}]}
        with patch.object(ai, "request_response", return_value=reply), \
                patch.object(ai, "build_request", return_value={}), patch("sys.stderr"):
            return ai.generate_review(FILES, employee=select_employee(employee_id))

    def test_mame_empty_summary(self):
        finding = {"severity": "info", "path": "x.py", "line": 1, "body": "引数が多すぎます。"}
        # 指摘があれば「（総評なし）」で投稿する。
        self.assertEqual(self.empty_summary_review("0015", [finding])["summary"], ai.EMPTY_SUMMARY)
        # 総評も指摘も空なら見送る（差分外の指摘だけだった場合も、外したあとで空になれば同じ）。
        self.assertIsNone(self.empty_summary_review("0015", []))
        self.assertIsNone(self.empty_summary_review("0015", [dict(finding, line=9)]))
        # モデルが自分で「（総評なし）」と書いただけなら、空ではないので見送らない。
        self.assertEqual(self.empty_summary_review("0015", [], summary=ai.EMPTY_SUMMARY)["summary"], ai.EMPTY_SUMMARY)
        # ほかの担当は、今までどおり止める。
        with self.assertRaises(ValueError):
            self.empty_summary_review("0004", [finding])

    def test_only_five_reviewers_give_opinions(self):
        data = json.loads((CONFIG_DIR / "review_viewpoints.json").read_text(encoding="utf-8"))
        self.assertEqual([key for key, entry in data.items() if entry.get("opinions")],
                         ["0001", "0002", "0003", "0004", "0006"])
        for employee_id in data:
            with self.subTest(employee_id=employee_id):
                instructions = ai.build_request(FILES, employee=dict(REVIEWER, id=employee_id))["instructions"]
                self.assertEqual(ai.OPINION_GUIDANCE in instructions, bool(data[employee_id].get("opinions")))
        # 「問題がなければ findings は空に」とぶつからないよう、意見だけでも出してよいと伝える。
        self.assertIn("問題がなくても意見だけを findings に出してよい", ai.OPINION_GUIDANCE)
        with self.assertRaises(ValueError):
            ai.read_viewpoint("0004", self.write({"0004": {"viewpoint": "a", "opinions": "yes"}}))

    def opinion_review(self, employee_id, finding_list):
        reply = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(
            {"summary": "確認しました。", "findings": finding_list})}]}]}
        with patch.object(ai, "request_response", return_value=reply), \
                patch.object(ai, "build_request", return_value={}), patch("sys.stderr"):
            return ai.generate_review(FILES, employee=select_employee(employee_id))

    def test_opinions_are_info_and_at_most_three(self):
        problem = {"severity": "warning", "path": "x.py", "line": 1, "body": "境界値のテストがありません。"}
        opinion_list = [{"severity": "warning", "path": "x.py", "line": 1, "body": f"{ai.OPINION_PREFIX}案{n}"}
                        for n in range(1, 6)]
        review = self.opinion_review("0003", [problem, *opinion_list])
        # 問題の指摘の重さは変えない。意見は info にそろえ、4件目からは外す。
        self.assertEqual(review["findings"][0], dict(problem, suggestion=None))
        self.assertEqual([f["body"] for f in review["findings"][1:]],
                         [f"{ai.OPINION_PREFIX}案{n}" for n in (1, 2, 3)])
        self.assertEqual({f["severity"] for f in review["findings"][1:]}, {"info"})
        # 意見がなくてもよい。
        self.assertEqual(len(self.opinion_review("0003", [problem])["findings"]), 1)
        # opinions のない担当（あずき）は、この扱いをしない。
        self.assertEqual(len(self.opinion_review("0013", opinion_list)["findings"]), 5)

    def test_configured_styles_are_valid_and_small(self):
        data = json.loads((CONFIG_DIR / "review_viewpoints.json").read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"0001", "0002", "0003", "0004", "0006", "0013", "0014", "0015"})
        for employee_id in data:
            self.assertTrue(ai.read_viewpoint(employee_id))
        self.assertLess(len((PROJECT_ROOT / "AGENTS.md").read_bytes()), 24000)


if __name__ == "__main__":
    unittest.main()
