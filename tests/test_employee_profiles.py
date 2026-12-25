import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from murel.review import ai
from murel.planning.ask import ask

from murel.employees import registry as staff
from murel.planning import meeting


class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "employees.json"
        self.person = dict(version=2, id="0099", name="テスト", specialty="企画",
                           personality="好奇心旺盛", focus="体験", permissions=["discuss"],
                           active=True, traits={"aspirations": ["自分が夢中になるものを作る"]})
        # 本物の名簿に左右されないよう、もう1人の見本もここに書く。
        self.other = dict(version=2, id="0098", name="見本", specialty="検証",
                          personality="慎重", focus="境界値", permissions=["review"], active=True)

    def load(self, **changes):
        data = {"max_active": 2, "employees": [self.other, dict(self.person, **changes)]}
        self.path.write_text(json.dumps(data), encoding="utf-8")
        return staff.read_roster(self.path)["employees"]

    def test_roster_and_display(self):
        other, new = self.load()
        self.assertEqual(other, self.other)
        self.assertEqual(new, self.person)
        # 投稿や会議録は名前だけ。staff employees の名簿には ID と専門も出す。
        self.assertEqual(staff.display(new), "テスト")
        self.assertEqual(staff.roster_line(new), "テスト｜企画（No.0099）")
        body = staff.label_payload({"body": "", "comments": []}, new)["body"]
        self.assertEqual(body, staff.marker("0099") + "\n**テスト**\n\n")

    def test_optional_traits(self):
        del self.person["traits"]
        self.assertNotIn("traits", self.load()[1])
        self.assertNotIn("traits", staff.prompt_profile(self.person))

    def test_invalid_profile(self):
        for change in [dict(version=2.0), dict(version=3), dict(version=None),
                       dict(role="責任者"), dict(department="部"), dict(specialty="@bad"),
                       dict(id=self.other["id"]), dict(permissions=["merge"]), dict(active=1)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.load(**change)

    def test_trait_validation(self):
        for traits in [None, [], {"permissions": ["review"]}, {"values": "夢"},
                       {"biases": []}, {"dislikes": [" "]}, {"weaknesses": [None]},
                       {"strengths": ["a\nb"]}, {"values": ["a" * 121]},
                       {"values": ["a"] * 4}]:
            with self.subTest(traits=traits), self.assertRaises(ValueError):
                self.load(traits=traits)

    def test_traits_cannot_enable_review(self):
        self.load(traits={"strengths": ["コードレビュー"]})
        with self.assertRaises(ValueError):
            staff.select_employee("0099", self.path)
        self.load(permissions=["review"], active=False)
        with self.assertRaises(ValueError):
            staff.select_employee("0099", self.path)
        self.load(permissions=["review"])
        self.assertEqual(staff.select_employee("0099", self.path)["id"], "0099")

    def test_meeting_reflects_speech_without_disclaimers(self):
        person = self.load()[1]
        history = [{"round": 1, "employee": "0098", "name": "見本", "opinion": "案"}]
        for request in (meeting.build_request("提案", {}, person, []),
                        meeting.build_request("提案", {}, person, history)):
            data = json.loads(request["input"])
            self.assertNotIn("meeting_profile", data)
            self.assertEqual(data["employee"], {k: self.person[k] for k in
                             ("specialty", "personality", "focus", "traits")})
            self.assertIn(staff.SPEECH_GUIDANCE, request["instructions"])
            self.assertIn(staff.PROFILE_GUIDANCE, request["instructions"])
        self.assertIn(meeting.SPEECH_RULE, meeting.INSTRUCTIONS)
        self.assertNotIn("事実と仮説・冗談・思いつきは区別", meeting.INSTRUCTIONS)

    def test_review_input_contains_only_profile(self):
        files = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x"}]
        request = ai.build_request(files, employee=self.load(permissions=["review"])[1])
        profile = json.loads(request["input"])["reviewer"]
        self.assertEqual(profile, staff.prompt_profile(self.person))
        self.assertIn(staff.PROFILE_GUIDANCE, request["instructions"])

    def test_planning_keeps_specialty_when_focus_changes(self):
        person = dict(self.load()[1], focus="今回の担当")
        reply = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": '{"idea": "案"}'}]}]}
        with patch.object(meeting, "request_response", return_value=reply) as send:
            ask(person, {}, "発想", {}, ["idea"], creative=True)
        payload, employee_id = send.call_args.args
        data = json.loads(payload["input"])
        self.assertEqual(employee_id, "0099")
        self.assertEqual(data["specialty"], "企画")
        self.assertEqual(data["focus"], "今回の担当")
        self.assertEqual(data["traits"], self.person["traits"])
        self.assertNotIn("permissions", data)
        self.assertIn(staff.PROFILE_GUIDANCE, payload["instructions"])
        self.assertIn(meeting.SPEECH_RULE, payload["instructions"])
        self.assertNotIn("仮説と既知の事実を区別", payload["instructions"])
        # 共通の理念（PRINCIPLES.md）も、断り書きではなく言い切りを避ける形。
        self.assertIn("実際に調べていないことを、調べたように語らない。", payload["instructions"])
        self.assertNotIn("想像と明示", payload["instructions"])
