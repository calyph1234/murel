import base64
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from murel.review import engine as bot
from murel.review import ai as ai
from murel.review.context import read_guidelines

SHA = "a" * 40


def fake_get(docs):
    def get(path, token):
        suffix = "?ref=" + SHA
        assert path.endswith(suffix)
        name = path.split("/contents/", 1)[1][:-len(suffix)]
        if name not in docs:
            raise HTTPError(path, 404, "Not Found", {}, None)
        data = base64.b64encode(docs[name].encode()).decode()
        return {"type": "file", "encoding": "base64", "content": data}
    return get


class TestContext(unittest.TestCase):
    def read(self, docs):
        return read_guidelines("owner/repo", SHA, [{"filename": "src/lib/x.js"}],
                               fake_get(docs), "fake")

    def test_default_and_nested(self):
        result = self.read({"AGENTS.md": "root", "src/AGENTS.md": "src only",
                            "docs/architecture.md": "design"})
        self.assertEqual({x["path"]: x["scope"] for x in result},
                         {"AGENTS.md": ".", "src/AGENTS.md": "src", "docs/architecture.md": "."})

    def test_missing_optional(self):
        self.assertEqual(self.read({}), [])

    def test_custom_docs(self):
        result = self.read({".murel-review.json": '{"documents":["docs/style.txt"]}',
                            "docs/style.txt": "rules"})
        self.assertEqual(result[0]["content"], "rules")

    def test_missing_configured_doc(self):
        with self.assertRaises(HTTPError):
            self.read({".murel-review.json": '{"documents":["docs/style.txt"]}'})

    def test_unsafe_path(self):
        with self.assertRaises(ValueError):
            self.read({".murel-review.json": '{"documents":["../secret.txt"]}'})

    def test_oversized(self):
        with self.assertRaises(ValueError):
            self.read({"AGENTS.md": "x" * 24001})

    def test_api_payload(self):
        docs = self.read({"AGENTS.md": "日本語規約"})
        body = ai.build_request([{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}], docs)
        self.assertEqual(json.loads(body["input"])["guidelines"], docs)

    @patch.object(bot.time, "sleep")
    def test_wait_for_head(self, sleep):
        old = {"head": {"sha": "b" * 40}}
        new = {"head": {"sha": SHA}}
        with patch.object(bot, "github_get", side_effect=[old, new]):
            self.assertEqual(bot.wait_for_head("/pr", "fake", SHA), new)
        sleep.assert_called_once_with(2)

    @patch.object(bot.time, "sleep")
    def test_stale_head_timeout(self, sleep):
        with patch.object(bot, "github_get", return_value={"head": {"sha": "b" * 40}}) as get:
            with self.assertRaises(ValueError):
                bot.wait_for_head("/pr", "fake", SHA, attempts=2)
        self.assertEqual(get.call_count, 2)

    def test_no_expected_head(self):
        pr = {"head": {"sha": SHA}}
        with patch.object(bot, "github_get", return_value=pr) as get:
            self.assertEqual(bot.wait_for_head("/pr", "fake", None), pr)
        get.assert_called_once()

    @patch.object(bot.time, "sleep")
    def test_cli_stale_head_does_not_call_ai(self, sleep):
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--publish",
                                 "--expected-head", SHA]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", return_value={"private": True, "head": {"sha": "b" * 40}}),
              patch.object(bot, "read_guidelines") as read,
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review") as generate,
              patch.object(bot, "publish_review") as publish):
            with self.assertRaisesRegex(ValueError, "反映されていません"):
                bot.main()
            read.assert_not_called()
            generate.assert_not_called()
            publish.assert_not_called()

    def test_context_total_limit(self):
        with self.assertRaises(ValueError):
            self.read({"AGENTS.md": "x" * 12001, "README.md": "x" * 12000})

    def test_non_404_api_error(self):
        with self.assertRaises(HTTPError):
            read_guidelines("owner/repo", SHA, [],
                            lambda *args: (_ for _ in ()).throw(
                                HTTPError("", 403, "Forbidden", {}, None)), "fake")
