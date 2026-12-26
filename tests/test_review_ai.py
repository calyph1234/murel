import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from murel.review import ai as ai
from murel.review import skip
from murel.integrations import openai_api
from murel.review import engine as bot


class TestReviewAI(unittest.TestCase):
    def setUp(self):
        self.files = [{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}]
        self.review = {"summary": "確認", "findings": [
            {"severity": "warning", "path": "x.js", "line": 1, "body": "改善案"}]}

    def response(self):
        return {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(self.review)}]}]}

    def test_request(self):
        p = ai.build_request(self.files)
        self.assertEqual(p["model"], "gpt-6-luna")
        self.assertFalse(p["store"])
        self.assertEqual(p["max_output_tokens"], 1500)
        self.assertNotIn("tools", p)
        self.assertTrue(p["text"]["format"]["strict"])
        self.assertEqual(json.loads(p["input"])["diffs"][0]["added_lines"], [1])

    def test_large_input(self):
        self.files[0]["patch"] += "x" * ai.MAX_REVIEW_INPUT_BYTES
        with self.assertRaisesRegex(ValueError, "1ファイルの差分だけで"):
            ai.build_request(self.files)

    def test_large_input_omits_tests_and_docs(self):
        big = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES // 2 + 1000)
        files = [dict(self.files[0]), {"filename": "tests/test_a.py", "patch": big},
                 {"filename": "docs/使い方.md", "patch": big}]
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            payload = ai.build_request(files)
        context = json.loads(payload["input"])
        self.assertEqual([d["path"] for d in context["diffs"]], [self.files[0]["filename"]])
        self.assertEqual(context["omitted_file_list"], ["tests/test_a.py", "docs/使い方.md"])
        self.assertIn(ai.OMITTED_GUIDANCE, payload["instructions"])
        self.assertIn("テスト・資料の差分 2 件を省きます", err.getvalue())

    def test_small_input_keeps_tests(self):
        files = [dict(self.files[0]), {"filename": "tests/test_a.py", "patch": "@@ -0,0 +1 @@\n+y"}]
        context = json.loads(ai.build_request(files)["input"])
        self.assertEqual(len(context["diffs"]), 2)
        self.assertNotIn("omitted_file_list", context)

    def test_large_input_of_only_tests_stops(self):
        big = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES + 1000)
        with self.assertRaisesRegex(ValueError, "省けません"):
            ai.build_request([{"filename": "tests/test_a.py", "patch": big}])

    def test_previous_findings_are_shortened_before_dropping_code(self):
        code = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES - 8000)
        files = [{"filename": "a.py", "patch": code}]
        previous = [{"employee": "0003", "path": "a.py", "line": 1, "body": "あ" * ai.MAX_PREVIOUS_BODY}] * 20
        payload, note_list = ai.compose_request(files, previous=previous)
        context = json.loads(payload["input"])
        self.assertEqual(len(context["previous_findings"]), ai.SHORT_PREVIOUS)
        self.assertEqual(len(context["previous_findings"][0]["body"]), ai.SHORT_PREVIOUS_BODY)
        self.assertEqual([d["path"] for d in context["diffs"]], ["a.py"])
        self.assertIn("既出の指摘を 20 件から 10 件", note_list[0])
        self.assertLessEqual(len(payload["input"].encode("utf-8")), ai.MAX_REVIEW_INPUT_BYTES)

    def test_largest_code_diff_is_dropped_last(self):
        large = "@@ -0,0 +1 @@\n+" + "x" * (ai.MAX_REVIEW_INPUT_BYTES + 10)
        files = [{"filename": "small.py", "patch": "@@ -0,0 +1 @@\n+y"},
                 {"filename": "large.py", "patch": large},
                 {"filename": "tests/test_a.py", "patch": "@@ -0,0 +1 @@\n+z"}]
        payload, note_list = ai.compose_request(files)
        context = json.loads(payload["input"])
        self.assertEqual([d["path"] for d in context["diffs"]], ["small.py"])
        self.assertEqual(context["omitted_file_list"], ["tests/test_a.py", "large.py"])
        self.assertEqual(note_list, ["テスト・資料の差分 1 件を省きます", "大きいコードの差分 large.py を省きます"])
        self.assertIn(ai.OMITTED_GUIDANCE, payload["instructions"])

    def test_plan_matches_request_without_printing(self):
        big = "@@ -0,0 +1 @@\n+" + "x" * ai.MAX_REVIEW_INPUT_BYTES
        files = [dict(self.files[0]), {"filename": "docs/a.md", "patch": big}]
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(ai.input_plan(files), ["テスト・資料の差分 1 件を省きます"])
        self.assertEqual(err.getvalue(), "")

    def test_missing_patch(self):
        self.files[0]["patch"] = None
        with self.assertRaises(ValueError):
            ai.build_request(self.files)

    def test_answer(self):
        self.assertIsNone(ai.parse_response(self.response())["findings"][0]["suggestion"])

    def test_incomplete(self):
        result = self.response()
        result["status"] = "incomplete"
        with self.assertRaises(ValueError):
            ai.parse_response(result)

    def test_refusal(self):
        result = self.response()
        result["output"][0]["content"] = [{"type": "refusal"}]
        with self.assertRaises(ValueError):
            ai.parse_response(result)

    def test_unexpected_suggestion(self):
        self.review["findings"][0]["suggestion"] = "bad"
        with self.assertRaises(ValueError):
            ai.parse_response(self.response())

    def test_code_fence(self):
        self.review["findings"][0]["body"] = "```suggestion\nx\n```"
        with self.assertRaises(ValueError):
            ai.parse_response(self.response())

    def test_http_request(self):
        with (patch.object(Path, "exists", return_value=True),
              patch.object(Path, "read_text", return_value="fake-key"),
              patch.object(skip, "read_generated_pattern_list", return_value=[]),
              patch.object(openai_api, "usage_session"),
              patch.object(openai_api.urllib.request, "urlopen") as call,
              patch.object(ai.json, "load", return_value=self.response())):
            self.assertIsNone(ai.generate_review(self.files)["findings"][0]["suggestion"])
            self.assertEqual(call.call_count, 1)
            self.assertEqual(call.call_args.args[0].full_url, "https://api.openai.com/v1/responses")

    def test_cli_preview(self):
        pr = {"head": {"sha": "a"*40}, "base": {"sha": "b"*40, "repo": {"private": True}},
              "state": "open", "changed_files": 1}
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--dry-run"]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", side_effect=[{"private": True}, pr, self.files, pr, pr]),
              patch.object(bot, "read_guidelines", return_value=[]),
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review", return_value=ai.parse_response(self.response())) as gen,
              patch.object(bot, "publish_review") as post,
              patch("sys.stdout")):
            bot.main()
            gen.assert_called_once_with(self.files, [], material=None)
            post.assert_not_called()

    def test_duplicate_before_ai(self):
        pr = {"head": {"sha": "a"*40}, "base": {"sha": "b"*40, "repo": {"private": True}},
              "state": "open", "changed_files": 1}
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--publish"]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", side_effect=[{"private": True}, pr, self.files]),
              patch.object(bot, "already_reviewed", return_value=True),
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review") as gen,
              patch.object(bot, "publish_review") as post,
              patch("sys.stdout")):
            bot.main()
            gen.assert_not_called()
            post.assert_not_called()
