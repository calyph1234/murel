import io
import base64
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from murel.planning import meeting as meeting
from murel.planning import meeting_github, meeting_store
from murel.planning.modes import MODE_LIST
from murel.employees import registry as staff
from murel.review import team as team


def opinion(text="第1巡の意見"):
    return {"opinion": text}


def idea(based_on="0002", text="第1巡の意見から発展させた新しい案"):
    return {"based_on": based_on, "idea": text}


def decision():
    return {field: ("内容" if field != "bold_ideas" else "") for field in meeting.DECISION_FIELD_LIST}


def raw(data):
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(data, ensure_ascii=False)}]}]}


class TestMeeting(unittest.TestCase):
    def setUp(self):
        self.roster = staff.read_roster()
        # 会議の流れの試験は、設定ファイルのゲスト変更に左右されないよう固定する。
        self.rules = dict(meeting.read_rules(), required_guest="0005", guests=[])
        self.team = team.select_team(["x.js"], self.roster, team.read_rules())
        self.people, self.leader = meeting.participants(self.team, self.roster, self.rules)

    def test_guest_and_leader(self):
        self.assertEqual([p["id"] for p in self.people], ["0005", "0002", "0004"])
        self.assertEqual(self.leader["id"], "0001")

    def test_configured_guests_are_pon_and_nazuna(self):
        rules = meeting.read_rules()
        self.assertEqual((rules["required_guest"], rules["guests"]), ("0005", ["0007"]))
        people, leader = meeting.participants(self.team, self.roster, rules)
        self.assertEqual([p["id"] for p in people], ["0005", "0002", "0004", "0007"])
        self.assertEqual(leader["id"], "0001")

    def test_unqualified_guest_excluded(self):
        self.rules["guests"] = ["0007"]
        next(p for p in self.roster["employees"] if p["id"] == "0007")["permissions"] = ["propose"]
        people, _ = meeting.participants(self.team, self.roster, self.rules)
        self.assertEqual([p["id"] for p in people], ["0005", "0002", "0004"])

    def test_meeting_stops_when_required_guest_cannot_join(self):
        for change in ({"active": False}, {"permissions": ["propose"]}):
            roster = staff.read_roster()
            next(p for p in roster["employees"] if p["id"] == "0005").update(change)
            # 本人を呼んでいても、席に入れないなら止める。
            for invited in ([], ["0005"]):
                with self.subTest(change=change, invited=invited), \
                        self.assertRaisesRegex(ValueError, "必ず席を取る社員（ぽん）.*required_guest"):
                    meeting.participants(self.team, roster, self.rules, invited)

    def test_inactive_leader(self):
        self.roster["employees"][0]["active"] = False
        _, leader = meeting.participants(self.team, self.roster, self.rules)
        self.assertIsNone(leader)

    def test_invited_guests_get_seats_first(self):
        people, _ = meeting.participants(self.team, self.roster, meeting.read_rules(),
                                         meeting.invited_guests(["0013", "0014"]))
        self.assertEqual([p["id"] for p in people][:2], ["0013", "0014"])
        self.assertEqual(len(people), meeting.read_rules()["max_participants"] - 1)

    def test_required_guest_keeps_a_seat(self):
        # 席を取り合うよう、PR に合わせた担当を上限の3人にする。
        roster_by_id = {person["id"]: person for person in self.roster["employees"]}
        team_list = [{"employee": roster_by_id[employee_id]} for employee_id in ("0002", "0003", "0004")]
        for invited, expected in (
                ([], ["0005", "0002", "0003", "0004"]),
                (["0013"], ["0013", "0005", "0002", "0003"]),
                (["0013", "0014"], ["0013", "0014", "0005", "0002"]),
                (["0005", "0013"], ["0005", "0013", "0002", "0003"])):
            with self.subTest(invited=invited):
                people, _ = meeting.participants(team_list, self.roster, self.rules, invited)
                self.assertEqual([person["id"] for person in people], expected)

    def test_required_guest_comes_from_the_rules(self):
        self.rules["required_guest"] = "0010"
        people, _ = meeting.participants(self.team, self.roster, self.rules, ["0013", "0014"])
        self.assertIn("0010", [person["id"] for person in people])
        self.assertNotIn("0005", [person["id"] for person in people])

    def test_invalid_required_guest(self):
        rules = meeting.read_rules()
        for value in ("ぽん", None, rules["leader"], rules["guests"][0]):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "rules.json"
                path.write_text(json.dumps({**rules, "required_guest": value}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    meeting.read_rules(path)
        self.rules["required_guest"] = "9999"
        with self.assertRaises(ValueError):
            meeting.participants(self.team, self.roster, self.rules)

    def test_invalid_invited_guests(self):
        for values in (["0013", "0014", "0006"], ["0013", "0013"], ["13"]):
            with self.assertRaises(ValueError):
                meeting.invited_guests(values)
        with self.assertRaises(ValueError):
            meeting.participants(self.team, self.roster, self.rules, ["9999"])

    def test_participant_cap(self):
        self.rules["max_participants"] = 3
        people, leader = meeting.participants(self.team, self.roster, self.rules)
        self.assertEqual(len(people) + int(leader is not None), 3)

    def _run(self, leader=True, response=None, rounds=3):
        def default_response(topic, context, person, history, leader=False, mode=None):
            if leader:
                return decision()
            if not history:
                return opinion()
            based_on = next(entry["employee"] for entry in history
                            if entry["employee"] != person["id"])
            return idea(based_on)

        responses = response or default_response
        with patch.object(meeting, "speak", side_effect=responses) as send, patch("sys.stdout"):
            history, result = meeting.run_meeting("議題", {}, self.people,
                                                   self.leader if leader else None, rounds)
        return history, result, send

    def test_two_rounds_are_fixed_and_call_count(self):
        history, result, send = self._run()
        self.assertEqual(len(history), 7)
        self.assertEqual(send.call_count, 7)
        self.assertEqual([entry["round"] for entry in history], [1, 1, 1, 2, 2, 2, "決裁"])
        self.assertEqual(result["method"], "leader")

    def test_no_leader_is_two_rounds_without_decision(self):
        history, result, send = self._run(leader=False)
        self.assertEqual(len(history), 6)
        self.assertEqual(send.call_count, 6)
        self.assertEqual(result, {"method": "no_leader", "decision": None})
        self.assertNotIn("決裁", [entry["round"] for entry in history])

    def test_second_round_receives_only_first_round_for_every_person(self):
        observed = []

        def record(topic, context, person, history, leader=False, mode=None):
            observed.append((person["id"], leader, json.loads(json.dumps(history))))
            if leader:
                return decision()
            if not history:
                return opinion(person["id"] + "の初見")
            based_on = next(entry["employee"] for entry in history
                            if entry["employee"] != person["id"])
            return idea(based_on, person["id"] + "の新しい意見")

        history, _, _ = self._run(response=record)
        second_inputs = [value for _, is_leader, value in observed if value and not is_leader]
        self.assertEqual([len(value) for value in second_inputs], [3, 3, 3])
        for value in second_inputs:
            self.assertTrue(all(entry["round"] == 1 for entry in value))
            self.assertFalse(any("idea" in entry for entry in value))
        self.assertEqual(len([value for _, is_leader, value in observed if is_leader][0]), 6)

    def test_first_and_second_history_entries_have_no_vote_fields(self):
        history, _, _ = self._run(leader=False)
        self.assertTrue(all("position" not in entry and "new_point" not in entry for entry in history))
        self.assertEqual(set(history[0]), {"round", "employee", "name", "opinion"})
        self.assertEqual(set(history[3]), {"round", "employee", "name", "based_on", "idea"})

    def test_response_schemas_have_no_vote_fields(self):
        shizuku = next(person for person in self.people if person["id"] == "0002")
        first = meeting.build_request("題", {}, shizuku, [])
        second = meeting.build_request("題", {}, shizuku, [
            {"round": 1, "employee": "0002", "opinion": "意見"},
            {"round": 1, "employee": "0004", "opinion": "別の意見"},
        ])
        self.assertNotIn("position", json.dumps(first["text"]))
        self.assertNotIn("new_point", json.dumps(first["text"]))
        self.assertEqual(set(second["text"]["format"]["schema"]["properties"]), {"based_on", "idea"})
        self.assertEqual(second["text"]["format"]["schema"]["properties"]["based_on"]["enum"], ["0004"])
        with self.assertRaises(ValueError):
            meeting.parse_opinion(raw({"position": "support", "reason": "x", "new_point": True}))

    def test_invalid_based_on_is_rejected(self):
        history = [{"round": 1, "employee": "0002", "name": "A", "opinion": "意見"}]
        with self.assertRaises(ValueError):
            meeting.parse_opinion(raw(idea("9999")), history=history)
        with self.assertRaises(ValueError):
            meeting.parse_opinion(raw(idea("0002")), history=history, employee_id="0002")

    def test_run_meeting_rejects_self_based_on(self):
        def self_idea(topic, context, person, history, leader=False, mode=None):
            if leader:
                return decision()
            return idea(person["id"]) if history else opinion()

        with self.assertRaisesRegex(ValueError, "自分自身"):
            self._run(response=self_idea)

    def test_one_person_meeting_has_no_second_round_target(self):
        with self.assertRaisesRegex(ValueError, "便乗先"):
            meeting.run_meeting("議題", {}, self.people[:1], None, 2)

    def test_decision_instruction_and_validation(self):
        request = meeting.build_request("題", {}, self.leader, [{"round": 1, "employee": "0002"}], leader=True, mode="creative")
        instructions = request["instructions"]
        for phrase in ("足切り", "強み・面白さだけで選ぶ", "弱点は比較に使わない",
                       "人数や同意の多さを根拠にしない", "大胆な案を無難さだけで退けない",
                       "accepted_weaknessesは記録であり"):
            self.assertIn(phrase, instructions)
        self.assertEqual(meeting.DECISION_FIELD_LIST,
                         ("summary", "rejected", "adopted", "reason", "accepted_weaknesses",
                          "considerations", "bold_ideas"))
        self.assertEqual(set(request["text"]["format"]["schema"]["properties"]), set(meeting.DECISION_FIELD_LIST))
        self.assertEqual(meeting.parse_opinion(raw(decision()), leader=True), decision())
        empty_rejection = decision()
        empty_rejection["rejected"] = ""
        self.assertEqual(meeting.parse_opinion(raw(empty_rejection), leader=True), empty_rejection)
        for field in meeting.DECISION_FIELD_LIST:
            invalid = decision()
            del invalid[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                meeting.parse_opinion(raw(invalid), leader=True)

    def test_mode_changes_only_the_decision(self):
        history = [{"round": 1, "employee": "0004"}]

        def instructions(mode, history, leader=False):
            return meeting.build_request("題", {}, self.leader, history, leader, mode)["instructions"]

        self.assertEqual({instructions(mode, []) for mode in MODE_LIST}, {meeting.INSTRUCTIONS})
        self.assertEqual(len({instructions(mode, history) for mode in MODE_LIST}), 1)
        decision_by_mode = {mode: instructions(mode, history, leader=True) for mode in MODE_LIST}
        self.assertEqual(len(set(decision_by_mode.values())), len(MODE_LIST))
        for mode, text in decision_by_mode.items():
            with self.subTest(mode=mode):
                # どの選び方でも変えない決まり。
                for phrase in ("致命的な弱点", "人数や同意の多さを根拠にしない", "大胆な案を無難さだけで退けない",
                               "挑戦的な意見"):
                    self.assertIn(phrase, text)
                self.assertNotIn("{", text)

    def test_only_creative_ignores_weaknesses(self):
        for mode, phrase in (("balanced", "目的と判断条件にいちばん近い案"), ("practical", "元に戻しやすさ")):
            with self.subTest(mode=mode):
                text = meeting.build_request("題", {}, self.leader, [{"round": 1, "employee": "0002"}],
                                             leader=True, mode=mode)["instructions"]
                self.assertIn(phrase, text)
                for creative_phrase in ("弱点は比較に使わない", "比較の根拠にしてはいけません", "弱点潰し"):
                    self.assertNotIn(creative_phrase, text)

    def test_mode_reaches_the_leader_and_the_transcript(self):
        with (patch.object(meeting, "request_response", side_effect=[
                *[raw(opinion())] * 3, *[raw(idea(based_on)) for based_on in ("0002", "0004", "0002")],
                raw(decision())]) as ai, patch("sys.stdout")):
            history, result = meeting.run_meeting("議題", {}, self.people, self.leader, 2, mode="practical")
        self.assertIn("元に戻しやすさ", ai.call_args.args[0]["instructions"])
        self.assertIn("**選び方：堅実（", meeting.transcript("議題", history, result, "marker"))

    def test_employee_instructions_do_not_ask_for_risk_avoidance(self):
        first = meeting.build_request("題", {}, self.people[0], [])
        second = meeting.build_request("題", {}, self.people[0], [
            {"round": 1, "employee": "0002", "opinion": "意見"},
            {"round": 1, "employee": "0004", "opinion": "別の意見"},
        ])
        for request in (first, second):
            self.assertNotRegex(request["instructions"], r"リスク回避|弱点の少なさ|弱点を減らす|安全策を優先")

    def test_first_round_instruction(self):
        self.assertEqual(meeting.build_request("提案", {}, self.people[0], [])["instructions"], meeting.INSTRUCTIONS)
        self.assertNotIn("position", meeting.SCHEMA["properties"])

    def test_output_limit_of_each_stage(self):
        first_round = [{"round": 1, "employee": "0002", "opinion": "意見"},
                       {"round": 1, "employee": "0004", "opinion": "別の意見"}]
        for stage, history, leader, limit in (("第1巡", [], False, meeting.OPINION_TOKEN_LIMIT),
                                              ("第2巡", first_round, False, meeting.OPINION_TOKEN_LIMIT),
                                              ("決裁", first_round, True, meeting.DECISION_TOKEN_LIMIT)):
            with self.subTest(stage=stage):
                payload = meeting.build_request("題", {}, self.people[0], history, leader=leader)
                self.assertEqual(payload["max_output_tokens"], limit)
        # 考える分も入るので、500文字の発言と決裁の7項目に、余裕がある大きさにしておく（512 では途中で切れた）。
        self.assertGreaterEqual(meeting.OPINION_TOKEN_LIMIT, 2000)
        self.assertGreater(meeting.DECISION_TOKEN_LIMIT, meeting.OPINION_TOKEN_LIMIT)

    def test_request_no_tools_and_size_limit(self):
        payload = meeting.build_request("題", {}, self.people[0], [])
        self.assertNotIn("tools", payload)
        self.assertFalse(payload["store"])
        with self.assertRaises(ValueError):
            meeting.build_request("題", {"diff": "x" * 49000}, self.people[0], [])

    def test_transcript_has_round_and_decision_headings_and_escapes(self):
        history = [
            {"round": 1, "employee": "0002", "name": "しずく", "opinion": "@user <script>"},
            {"round": 2, "employee": "0002", "name": "しずく", "based_on": "0002", "idea": "新しい案"},
            {"round": "決裁", "employee": "0001", "name": "すみれ", **decision()},
        ]
        marker = meeting.meeting_marker("題", "a" * 40, "b" * 40, version=meeting.MEETING_VERSION)
        body = meeting.transcript("題", history, {"method": "leader", "decision": decision(), "mode": "balanced"}, marker)
        self.assertIn("### 第1巡", body)
        self.assertIn("### 第2巡", body)
        self.assertIn("### 決裁", body)
        self.assertIn("**論点の整理**", body)
        self.assertIn("**足切り（除外した案と理由）**", body)
        self.assertNotIn("@user", body)
        self.assertNotIn("<script>", body)
        self.assertNotIn('"position"', body)

    def test_transcript_shows_none_for_empty_optional_decision_fields(self):
        empty = decision()
        empty["rejected"] = ""
        empty["bold_ideas"] = ""
        history = [{"round": "決裁", "employee": "0001", "name": "すみれ", **empty}]
        body = meeting.transcript("題", history, {"method": "leader", "decision": empty, "mode": "balanced"}, "marker")
        self.assertIn("**足切り（除外した案と理由）**\nなし", body)
        self.assertIn("**残す挑戦的な意見**\nなし", body)

    def test_no_leader_transcript(self):
        body = meeting.transcript("題", [], {"method": "no_leader", "decision": None}, "marker")
        self.assertIn("決裁担当が不在", body)
        self.assertNotIn("**採択**", body)

    def test_marker_version_is_separate_and_other_meetings_keep_old_default(self):
        old = meeting.meeting_marker("題", "a" * 40, "b" * 40)
        new = meeting.meeting_marker("題", "a" * 40, "b" * 40, version=meeting.MEETING_VERSION)
        self.assertIn(meeting.MEETING_VERSION, new)
        self.assertNotEqual(old, new)
        self.assertNotIn(meeting.MEETING_VERSION, old)

    def test_save_is_new_file_only_and_mode_600(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "transcript.md"
            meeting.save_transcript(path, "本文")
            self.assertEqual(path.read_text(encoding="utf-8"), "本文")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with self.assertRaises(FileExistsError):
                meeting.save_transcript(path, "上書き禁止")

    def test_save_path_is_checked_before_capacity_and_ai(self):
        with tempfile.TemporaryDirectory() as folder:
            existing = Path(folder) / "existing.md"
            existing.write_text("既存", encoding="utf-8")
            missing_parent = Path(folder) / "missing" / "new.md"
            for path in (existing, missing_parent):
                with self.subTest(path=path), patch("sys.argv", [
                        "meeting", "owner/repo", "1", "--topic", "題", "--dry-run",
                        "--save", str(path)]), \
                        patch.object(meeting, "generate_token", return_value="fake"), \
                        patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)), \
                        patch.object(meeting, "check_capacity") as capacity, \
                        patch.object(meeting, "request_response") as ai, \
                        patch("sys.stdout", new_callable=io.StringIO):
                    with self.assertRaises(SystemExit):
                        meeting.main()
                capacity.assert_not_called()
                ai.assert_not_called()

    def test_invalid_options_are_rejected(self):
        invalid = (["案A"], ["案A"] * 6, ["案A", "案A"], ["x" * 201, "案B"])
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                meeting.build_topic("題", options)

    def test_conditions_only_topic_is_allowed_with_six_conditions(self):
        conditions = [f"条件{index}" for index in range(6)]
        topic = meeting.build_topic("相談したい問い", conditions=conditions)
        self.assertEqual(topic, {"question": "相談したい問い", "options": {},
                                 "conditions": conditions})
        self.assertEqual(meeting.agenda_lines(topic), ["相談したい問い"] +
                         [f"判断条件: 条件{index}" for index in range(6)])

    def test_conditions_only_rejects_seventh_or_long_condition(self):
        with self.assertRaises(ValueError):
            meeting.build_topic("題", conditions=["条件"] * 7)
        with self.assertRaises(ValueError):
            meeting.build_topic("題", conditions=["x" * 301])

    def test_one_option_is_rejected_even_with_conditions(self):
        with self.assertRaisesRegex(ValueError, "2〜5個"):
            meeting.build_topic("題", ["案A"], ["守る条件"])

    def test_topic_file_reads_utf8_from_stdin_and_allows_newline_tab(self):
        with patch("sys.stdin", io.StringIO("長い議題\n\t補足")):
            self.assertEqual(meeting.read_topic_file("-"), "長い議題\n\t補足")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "topic.md"
            path.write_text("ファイルの議題", encoding="utf-8")
            self.assertEqual(meeting.read_topic_file(str(path)), "ファイルの議題")

    def test_topic_file_limit_and_control_character(self):
        with patch("sys.stdin", io.StringIO("x" * 8001)), self.assertRaisesRegex(ValueError, "8000"):
            meeting.read_topic_file("-")
        with patch("sys.stdin", io.StringIO("議題\x00")), self.assertRaises(ValueError):
            meeting.read_topic_file("-")

    def test_topic_and_topic_file_are_exclusive_and_one_is_required(self):
        for argv in (
                ["meeting", "owner/repo", "1"],
                ["meeting", "owner/repo", "1", "--topic", "題", "--topic-file", "-"],):
            with self.subTest(argv=argv), patch("sys.argv", argv):
                with self.assertRaises(SystemExit):
                    meeting.main()

    def test_documents_are_loaded_from_head_and_validated(self):
        encoded = base64.b64encode("企画書本文".encode()).decode()
        seen = []
        def get(path, token):
            seen.append(path)
            return {"type": "file", "encoding": "base64", "content": encoded,
                    "size": len("企画書本文".encode())}
        documents = meeting.load_documents("owner/repo", "a" * 40, ["docs/企画書.md"], get, "fake")
        self.assertEqual(documents[0]["content"], "企画書本文")
        self.assertIn("/contents/docs/%E4%BC%81%E7%94%BB%E6%9B%B8.md?ref=", seen[0])

    def test_document_path_and_content_errors_stop_before_ai(self):
        for paths in (["/secret.md"], ["../secret.md"], ["docs/a.md", "docs/a.md"],
                      [f"docs/{index}.md" for index in range(6)]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                meeting.validate_document_paths(paths)
        binary = base64.b64encode(b"\xff\x00").decode()
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            meeting.load_documents("owner/repo", "a" * 40, ["docs/a.md"],
                                   lambda *args: {"type": "file", "encoding": "base64", "content": binary}, "fake")
        huge = base64.b64encode(b"x" * (meeting.MAX_DOCUMENT_BYTES + 1)).decode()
        with self.assertRaisesRegex(ValueError, "大きすぎます"):
            meeting.load_documents("owner/repo", "a" * 40, ["docs/a.md"],
                                   lambda *args: {"type": "file", "encoding": "base64", "content": huge,
                                                  "size": meeting.MAX_DOCUMENT_BYTES + 1}, "fake")
        with self.assertRaisesRegex(ValueError, "存在しません"):
            meeting.load_documents("owner/repo", "a" * 40, ["docs/missing.md"],
                                   lambda *args: (_ for _ in ()).throw(
                                       HTTPError("", 404, "Not Found", {}, None)), "fake")
        with self.assertRaisesRegex(ValueError, "ファイルではありません"):
            meeting.load_documents("owner/repo", "a" * 40, ["docs/dir"],
                                   lambda *args: [{"type": "file"}], "fake")

    def test_document_context_omits_pr_diffs(self):
        initial = {"state": "open", "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40},
                   "changed_files": 1}
        calls = iter([initial, [{"filename": "x.js", "patch": "@@"}]])
        with patch.object(meeting_github, "github_get", side_effect=lambda path, token: next(calls)), \
                patch.object(meeting_github, "read_guidelines", return_value=[]), \
                patch.object(meeting_github, "check_pr"):
            context = meeting.load_context("owner/repo", 1, "fake", "a" * 40, "b" * 40,
                                           document_paths=["docs/a.md"],
                                           documents=[{"path": "docs/a.md", "content": "資料", "bytes": 6}])
        self.assertNotIn("diffs", context)
        self.assertEqual(context["documents"], [{"path": "docs/a.md", "content": "資料"}])

    def test_document_marker_changes_with_path_but_no_document_keeps_compatibility(self):
        old = meeting.meeting_marker("題", "a" * 40, "b" * 40, version=meeting.MEETING_VERSION)
        self.assertEqual(old, meeting.meeting_marker("題", "a" * 40, "b" * 40,
                                                     version=meeting.MEETING_VERSION,
                                                     document_paths=[]))
        self.assertNotEqual(old, meeting.meeting_marker("題", "a" * 40, "b" * 40,
                                                        version=meeting.MEETING_VERSION,
                                                        document_paths=["docs/a.md"]))

    def test_input_limit_is_checked_before_speak_and_reports_document_size(self):
        context = {"guidelines": [], "documents": [{"path": "docs/a.md", "content": "x" * 47000}]}
        with patch.object(meeting, "request_response") as ai:
            with self.assertRaisesRegex(ValueError, r"資料: docs/a.md"):
                meeting.validate_input_budget("議題", context, self.people, self.leader)
        ai.assert_not_called()

    def test_plan_displays_document_name_and_approximate_size_without_ai(self):
        documents = [{"path": "docs/企画書.md", "content": "資料", "bytes": 2048}]
        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--doc", "docs/企画書.md"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "load_documents", return_value=documents),
              patch.object(meeting, "request_response") as ai,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            meeting.main()
        self.assertIn("資料: docs/企画書.md（約2.0KB）", out.getvalue())
        ai.assert_not_called()

    def test_plan_displays_conditions_without_ai(self):
        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題",
                                  "--condition", "既存利用者を守る", "--condition", "互換性を保つ"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "request_response") as ai,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            meeting.main()
        self.assertIn("判断条件: 既存利用者を守る", out.getvalue())
        self.assertIn("判断条件: 互換性を保つ", out.getvalue())
        ai.assert_not_called()

    def test_main_stops_on_document_error_before_ai(self):
        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--doc", "docs/a.md",
                                  "--dry-run"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "load_documents", side_effect=ValueError("資料が存在しません: docs/a.md")),
              patch.object(meeting, "request_response") as ai,
              patch("sys.stdout", new_callable=io.StringIO)):
            with self.assertRaises(SystemExit):
                meeting.main()
        ai.assert_not_called()

    def test_split_modules_are_still_reachable_from_meeting(self):
        # 議題・GitHub 連携・保存を分けたあとも、ほかの機能が使う meeting.X の名前は残す。
        for name in ("build_topic", "read_topic_file", "agenda_lines", "position_labels", "check_pr",
                     "load_documents", "load_context", "meeting_marker", "already_posted",
                     "validate_document_paths", "save_transcript", "check_capacity", "validate_save_path",
                     "safe_text", "read_rules", "generate_token", "publish_review", "github_get", "SHA",
                     "MAX_TOPIC_FILE_CHARS", "MAX_DOCUMENT_BYTES", "MAX_INPUT_BYTES", "MODEL", "request_response"):
            self.assertTrue(hasattr(meeting, name), name)

    def test_quota_denied(self):
        state = {"daily": 19, "monthly": 1,
                 "limits": {"max_daily_requests": 20, "max_monthly_requests": 200}}
        with patch.object(meeting_store, "report", return_value=state):
            with self.assertRaisesRegex(ValueError, "利用枠"):
                meeting.check_capacity(7)

    def test_plan_is_free_and_displays_two_rounds(self):
        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "run_meeting") as run,
              patch.object(meeting, "request_response") as ai,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            meeting.main()
        # 実際の設定（担当2名＋ゲスト2名）では 4×2＋1＝9回。
        self.assertIn("2巡・API最大9回", out.getvalue())
        self.assertIn("選び方: 標準（", out.getvalue())
        run.assert_not_called()
        ai.assert_not_called()

    def test_dry_run_prints_markdown_body_not_only_json(self):
        def fake_speak(topic, context, person, history, leader=False, mode=None):
            if leader:
                return decision()
            if not history:
                return opinion()
            based_on = next(entry["employee"] for entry in history
                            if entry["employee"] != person["id"])
            return idea(based_on)

        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--dry-run"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "check_capacity"), patch.object(meeting, "load_context", return_value={}),
              patch.object(meeting, "check_pr"), patch.object(meeting, "speak", side_effect=fake_speak),
              patch.object(meeting, "publish_review") as publish,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            meeting.main()
        self.assertIn("### 第1巡", out.getvalue())
        self.assertIn("### 決裁", out.getvalue())
        self.assertNotIn('"event": "COMMENT"', out.getvalue())
        publish.assert_not_called()

    def test_only_joker_draws_and_practical_has_no_lottery(self):
        cfg = {"joker": "0005"}
        for mode in ("balanced", "creative"):
            self.assertEqual(meeting.lottery_employee(self.people, cfg, mode)["id"], "0005")
        self.assertIsNone(meeting.lottery_employee(self.people, cfg, "practical"))
        self.assertIsNone(meeting.lottery_employee(self.people[1:], cfg, "balanced"))

    def test_transfer_source_is_sent_only_in_first_round_of_drawer(self):
        people = meeting.give_transfer_source(self.people, self.people[0], "庭づくり")
        history = [{"round": 1, "employee": p["id"], "name": p["name"], "opinion": "意見"} for p in people]
        for person, past, expected in ((people[0], [], True), (people[1], [], False), (people[0], history, False)):
            with self.subTest(person=person["id"], round=1 + bool(past)):
                request = meeting.build_request("議題", {}, person, past)
                self.assertEqual("庭づくり" in request["input"], expected)
                self.assertEqual(meeting.TRANSFER_INSTRUCTIONS in request["instructions"], expected)
        self.assertNotIn("transfer_source", self.people[0])

    def test_dry_run_shows_the_drawn_source_without_extra_calls(self):
        for mode, expected in (("balanced", True), ("practical", False)):
            seen_list = []

            def fake_speak(topic, context, person, history, leader=False, mode=None):
                seen_list.append(person.get("transfer_source"))
                if leader:
                    return decision()
                if not history:
                    return opinion()
                return idea(next(e["employee"] for e in history if e["employee"] != person["id"]))

            with (self.subTest(mode=mode),
                  patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--dry-run", "--mode", mode]),
                  patch.object(meeting, "generate_token", return_value="fake"),
                  patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
                  patch.object(meeting, "check_capacity"), patch.object(meeting, "load_context", return_value={}),
                  patch.object(meeting, "check_pr"), patch.object(meeting, "speak", side_effect=fake_speak),
                  patch.object(meeting.brainstorm, "draw_transfer_source", return_value="庭づくり"),
                  patch("sys.stdout", new_callable=io.StringIO) as out):
                meeting.main()
                self.assertEqual("（くじ：庭づくり）**" in out.getvalue(), expected)
                self.assertEqual("庭づくり" in seen_list, expected)
                self.assertEqual(len(seen_list), 9)

    def test_published_same_marker_is_skipped(self):
        with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--publish"]),
              patch.object(meeting, "generate_token", return_value="fake"),
              patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
              patch.object(meeting, "already_posted", return_value=True) as duplicate,
              patch.object(meeting, "check_capacity") as capacity,
              patch.object(meeting, "run_meeting") as run,
              patch.object(meeting, "publish_review") as publish,
              patch("sys.stdout", new_callable=io.StringIO)):
            meeting.main()
        duplicate.assert_called_once()
        capacity.assert_not_called()
        run.assert_not_called()
        publish.assert_not_called()

    def test_marker_changes_with_mode(self):
        marker_set = set()
        for mode in MODE_LIST:
            with (patch("sys.argv", ["meeting", "owner/repo", "1", "--topic", "題", "--publish", "--mode", mode]),
                  patch.object(meeting, "generate_token", return_value="fake"),
                  patch.object(meeting, "fetch_plan", return_value=("a" * 40, "b" * 40, self.team)),
                  patch.object(meeting, "already_posted", return_value=True) as duplicate,
                  patch("sys.stdout", new_callable=io.StringIO)):
                meeting.main()
            marker_set.add(duplicate.call_args.args[2])
        self.assertEqual(len(marker_set), len(MODE_LIST))

    def test_marker_changes_with_topic_options_conditions_and_revisions(self):
        base_topic = meeting.build_topic("議題", ["案A", "案B"], ["条件"])
        marker = meeting.meeting_marker(base_topic, "head-a", "base-a", version=meeting.MEETING_VERSION)
        variants = [
            meeting.build_topic("別の議題", ["案A", "案B"], ["条件"]),
            meeting.build_topic("議題", ["案A", "案C"], ["条件"]),
            meeting.build_topic("議題", ["案A", "案B"], ["別条件"]),
        ]
        for topic in variants:
            with self.subTest(topic=topic):
                self.assertNotEqual(marker, meeting.meeting_marker(topic, "head-a", "base-a",
                                                                   version=meeting.MEETING_VERSION))
        self.assertNotEqual(marker, meeting.meeting_marker(base_topic, "head-b", "base-a",
                                                           version=meeting.MEETING_VERSION))
        self.assertNotEqual(marker, meeting.meeting_marker(base_topic, "head-a", "base-b",
                                                           version=meeting.MEETING_VERSION))

    def test_condition_marker_changes_and_existing_topic_shapes_remain_compatible(self):
        plain = meeting.build_topic("議題")
        options = meeting.build_topic("議題", ["案A", "案B"])
        self.assertEqual(plain, "議題")
        self.assertEqual(options, {"question": "議題", "options": {"A": "案A", "B": "案B"},
                                   "conditions": []})
        plain_marker = meeting.meeting_marker(plain, "head-a", "base-a", version=meeting.MEETING_VERSION)
        options_marker = meeting.meeting_marker(options, "head-a", "base-a", version=meeting.MEETING_VERSION)
        condition_marker = meeting.meeting_marker(
            meeting.build_topic("議題", conditions=["条件A"]), "head-a", "base-a",
            version=meeting.MEETING_VERSION)
        self.assertEqual(plain_marker, meeting.meeting_marker("議題", "head-a", "base-a",
                                                               version=meeting.MEETING_VERSION))
        self.assertEqual(options_marker, meeting.meeting_marker(
            meeting.build_topic("議題", ["案A", "案B"]), "head-a", "base-a",
            version=meeting.MEETING_VERSION))
        self.assertNotEqual(condition_marker, plain_marker)
        self.assertNotEqual(condition_marker, meeting.meeting_marker(
            meeting.build_topic("議題", conditions=["条件B"]), "head-a", "base-a",
            version=meeting.MEETING_VERSION))

    def test_multi_options_are_material_only(self):
        topic = meeting.build_topic("APIはどの案がよいか", ["固定引数", "配列"], ["既存利用者もいる"])
        request = meeting.build_request(topic, {}, self.people[0], [])
        self.assertEqual(json.loads(request["input"])["topic"], topic)
        self.assertNotIn("position", request["text"]["format"]["schema"]["properties"])

    def test_conditions_are_premises_and_constraints_in_request(self):
        topic = meeting.build_topic("何を決めるか", conditions=["既存仕様を壊さない"])
        request = meeting.build_request(topic, {}, self.people[0], [])
        self.assertIn("相談者が示した前提・制約", request["instructions"])
        self.assertIn("守ってください", request["instructions"])
        self.assertEqual(json.loads(request["input"])["topic"], topic)

    def test_condition_only_transcript_shows_conditions(self):
        topic = meeting.build_topic("条件つきの問い", conditions=["個人情報を外部に出さない"])
        body = meeting.transcript(topic, [], {"method": "no_leader", "decision": None}, "marker")
        self.assertIn("**議題：** 条件つきの問い", body)
        self.assertIn("- 判断条件: 個人情報を外部に出さない", body)


if __name__ == "__main__":
    unittest.main()
