import argparse
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import murel.planning.meeting as meeting

from murel.research import field as field
from murel.planning import sessions as sessions


def fixture():
    text = "引用のない話\n体験：日付不明、着替えてから袖を直した。[1]"
    annotation = dict(type="url_citation", url="https://example.org/post",
                      title="袖の日記", start_index=text.index("[1]"), end_index=len(text))
    part = dict(type="output_text", text=text, annotations=[annotation])
    return dict(status="completed", output=[
        dict(type="web_search_call", status="completed"),
        dict(type="message", content=[part])])


def answer(person, context, task, material, keys, options=None, creative=False):
    data = {key: "S1を受けた見立て" for key in keys}
    if options:
        data["choice"] = options[0]
    return data


class FieldTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.args = argparse.Namespace(source=root/"original.json", out=root/"new.json",
                                       query="公開質問", execute=True, search_model="test")
        self.quota = self.enterContext(patch.object(meeting, "check_capacity"))
        self.web = self.enterContext(patch.object(field, "request_response", return_value=fixture()))
        self.ask = Mock(side_effect=answer)
        sessions.do_diverge(argparse.Namespace(topic="秘密の議題\n二行目", mode="creative",
                                               seed=42, execute=True, out=self.args.source), answer,
                            interactive=lambda: False)
        self.quota.reset_mock()

    def test_with_sources_and_reuse(self):
        original = self.args.source.read_bytes()
        sessions.do_research(self.args, self.ask)
        self.assertEqual(original, self.args.source.read_bytes())
        self.quota.assert_called_once_with(2)
        payload, employee = self.web.call_args.args
        self.assertEqual(employee, "0007")
        self.assertEqual(payload["max_tool_calls"], field.SEARCH_LIMIT)
        self.assertEqual(field.SEARCH_LIMIT, 1)
        self.assertNotIn("秘密の議題", str(payload))
        self.assertEqual(payload["input"], self.args.query)
        data = sessions.load_archive(self.args.out)
        self.assertEqual(data["schema"], sessions.RESEARCH)
        views = field.summaries(data["snapshot"]["research"])
        self.assertNotIn("引用のない話", views["S1"])
        args = argparse.Namespace(source=self.args.out, mode=None, note="", execute=True,
                                  publish=None, out=self.args.out.with_suffix(".md"))
        sessions.do_converge(args, self.ask)
        self.assertEqual(self.ask.call_count, 4)
        for call in self.ask.call_args_list:
            self.assertEqual(call.args[3]["public_voices"], views)
        self.web.assert_called_once()
        body = args.out.read_text()
        self.assertIn("https://example.org/post", body)
        self.assertIn("なずなの解釈", body)
        self.assertNotIn("現場は想像", body)

    def test_plan(self):
        self.args.execute = False
        sessions.do_research(self.args, self.ask)
        self.quota.assert_not_called()
        self.web.assert_not_called()
        self.ask.assert_not_called()
        self.assertFalse(self.args.out.exists())

    def test_no_overwrite(self):
        self.args.out = self.args.source
        with self.assertRaises(ValueError):
            sessions.do_research(self.args, self.ask)
        self.web.assert_not_called()

    def test_uncited(self):
        self.web.return_value["output"][1]["content"][0]["annotations"] = []
        with self.assertRaises(ValueError):
            sessions.do_research(self.args, self.ask)
        self.ask.assert_not_called()
        self.assertFalse(self.args.out.exists())

    def test_reject_unsafe_archive(self):
        sessions.do_research(self.args, self.ask)
        data = json.loads(self.args.out.read_text())
        data["snapshot"]["research"]["voices"][0]["url"] = "javascript:alert(1)"
        with self.assertRaises(ValueError):
            sessions.validate_archive(data)

    def test_no_search_or_incomplete(self):
        for status in ["incomplete", "completed"]:
            resp = fixture()
            resp["status"] = status
            if status == "completed":
                resp["output"].pop(0)
            with self.assertRaises(ValueError):
                field.extract(resp)

    def test_bad_citation_offset(self):
        resp = fixture()
        resp["output"][1]["content"][0]["annotations"][0]["start_index"] = 0
        with self.assertRaises(ValueError):
            field.extract(resp)

    def test_deduplicate(self):
        resp = fixture()
        resp["output"].append(resp["output"][-1])
        self.assertEqual(len(field.extract(resp)["voices"]), 1)

    def test_mixed_search_status(self):
        response = fixture()
        response["output"].insert(0, dict(type="web_search_call", status="failed"))
        result = field.extract(response)
        self.assertEqual(result["calls"], 2)
        self.assertEqual(len(result["voices"]), 1)

    def test_no_successful_search(self):
        response = fixture()
        response["output"][0]["status"] = "failed"
        with self.assertRaisesRegex(ValueError, "成功したWeb検索"):
            field.extract(response)

    def test_reasoning_cutoff_no_retry(self):
        self.web.return_value.update(status="incomplete",
                                     incomplete_details={"reason": "max_output_tokens"})
        log = io.StringIO()
        with contextlib.redirect_stderr(log), self.assertRaisesRegex(ValueError, "出力上限"):
            sessions.do_research(self.args, self.ask)
        self.web.assert_called_once()
        self.ask.assert_not_called()
        self.assertFalse(self.args.out.exists())
        self.assertIn("reason=max_output_tokens", log.getvalue())
        self.assertNotIn("秘密の議題", log.getvalue())
        self.assertNotIn("example.org", log.getvalue())
        self.assertNotIn("袖", log.getvalue())
        payload = self.web.call_args.args[0]
        self.assertEqual(payload["reasoning"]["effort"], "low")
        self.assertEqual(payload["max_output_tokens"], 4096)

    def test_limit_enforced(self):
        response = fixture()
        response["output"] += [response["output"][0]] * 3
        with self.assertRaisesRegex(ValueError, "設定上限"):
            field.extract(response)


class AfterDivergeTests(unittest.TestCase):
    """staff diverge --execute のあとの、なずなの調査。"""

    def setUp(self):
        self.out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "ideas.json"
        self.quota = self.enterContext(patch.object(meeting, "check_capacity"))
        self.web = self.enterContext(patch.object(field, "request_response", return_value=fixture()))
        self.ask = Mock(side_effect=lambda person, context, task, material, keys, options=None, creative=False:
                        {key: "袖を 直す\n工夫" if key == "query" else "S1を受けた見立て" for key in keys})

    def diverge(self, answer_list=(), interactive=True):
        replies = iter(answer_list)

        def answer(prompt):
            # 答えが尽きたら、入力が閉じた（EOF）として扱う。
            for reply in replies:
                return reply
            raise EOFError

        sessions.do_diverge(argparse.Namespace(topic="秘密の議題", mode="practical", seed=42,
                                               execute=True, out=self.path), self.ask,
                            answer=answer, interactive=lambda: interactive)
        # 案は、調査の結果にかかわらず必ず残る。
        self.assertEqual(sessions.load_archive(self.path)["schema"], sessions.SCHEMA)
        return sessions.research_path(self.path)

    def test_view_has_no_disclaimer_rule(self):
        self.assertIn("体験と解釈を区別し", sessions.VIEW_TASK)
        self.assertIn("一般化や創作を避ける", sessions.VIEW_TASK)
        self.assertIn("断り書きは書かない", sessions.VIEW_TASK)
        self.assertNotIn("限界も示す", sessions.VIEW_TASK)
        self.diverge(["1"])
        self.assertEqual(self.ask.call_args_list[-1].args[2], sessions.VIEW_TASK)

    def test_query_rule(self):
        for word in ("個人名", "秘密", "未公開の案件名"):
            self.assertIn(word, field.QUERY_TASK)
        self.diverge(["3"])
        query_call = self.ask.call_args_list[-1]
        self.assertEqual(query_call.args[2], field.QUERY_TASK)
        self.assertEqual(query_call.args[0]["id"], "0007")

    def test_not_interactive_saves_and_shows_command(self):
        target = self.diverge(interactive=False)
        self.web.assert_not_called()
        self.assertFalse(target.exists())
        self.assertIn("staff research --from", self.out.getvalue())
        # 改行などは1つの空白にまとめて表示する。
        self.assertIn("袖を 直す 工夫", self.out.getvalue())

    def test_search_after_yes(self):
        target = self.diverge(["1"])
        payload, employee = self.web.call_args.args
        self.assertEqual((payload["input"], employee, payload["max_tool_calls"]), ("袖を 直す 工夫", "0007", 1))
        self.assertEqual(sessions.load_archive(target)["schema"], sessions.RESEARCH)

    def test_rewrite_then_search(self):
        self.diverge(["4", "2", "公開の着替えの工夫", "1"])
        self.assertEqual(self.web.call_args.args[0]["input"], "公開の着替えの工夫")
        self.assertIn("1〜3の番号", self.out.getvalue())

    def test_skip_and_closed_input(self):
        target = self.diverge(["3"])
        self.web.assert_not_called()
        self.assertFalse(target.exists())
        # 入力が閉じていたら、調べないのと同じ（止まらない）。
        self.path.unlink()
        self.diverge([])
        self.web.assert_not_called()

    def test_failure_keeps_ideas(self):
        self.web.side_effect = ValueError("検索に失敗")
        target = self.diverge(["1"])
        self.assertFalse(target.exists())
        self.assertIn("調査に失敗しました", self.out.getvalue())
        self.assertIn("やり直すときは", self.out.getvalue())
        # 検索の言葉を作れなかったときも、案は残る。
        self.path.unlink()
        self.ask.side_effect = [*[{"core": "a", "alternatives": "b", "client": "c"}],
                                {"field_view": "見立て"}, ValueError("言葉を作れない")]
        self.diverge(["1"])
        self.web.assert_called_once()  # 1回目の検索だけ。言葉がないので2回目は検索しない
        self.assertIn("検索の言葉を作れませんでした", self.out.getvalue())
        # 言葉がなくても、発散資料を指す、やり直すコマンドを出す。
        command = sessions.research_command(self.path, sessions.QUERY_PLACEHOLDER)
        self.assertIn(command, self.out.getvalue())
        self.assertIn("--from " + str(self.path), command)
