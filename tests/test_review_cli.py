import io
import unittest
from unittest.mock import patch
from murel.review import engine as bot


class TestCLI(unittest.TestCase):
    def invoke(self, *flags, changed=False, line=1, pages=None):
        pr = {"head": {"sha": "a"*40}, "base": {"sha": "b"*40, "repo": {"private": True}},
              "state": "open", "changed_files": 1}
        files = [{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}]
        latest = dict(pr, head={"sha": "c"*40}) if changed else pr
        review = {"summary": "確認", "findings": [
            {"severity": "info", "path": "x.js", "line": line,
             "body": "確認事項", "suggestion": None}]}
        argv = ["bot", "owner/repo", "1", "--review", "x.json", *flags]
        self.post = self.enterContext(patch.object(bot, "publish_review"))
        self.post.return_value = {"html_url": "mock"}
        responses = [{"private": True}, pr, files]
        if "--publish" in flags:
            responses.extend(pages or [[]])
        responses.append(latest)
        with (patch("sys.argv", argv), patch("sys.stdout", new_callable=io.StringIO) as out,
              patch.object(bot.Path, "read_text", return_value=bot.json.dumps(review)),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", side_effect=responses)):
            bot.main()
            return out.getvalue()

    def test_default_preview(self):
        self.assertEqual(bot.json.loads(self.invoke())["event"], "COMMENT")
        self.post.assert_not_called()

    def test_dry_run(self):
        self.invoke("--dry-run")
        self.post.assert_not_called()

    def test_explicit_publish(self):
        self.invoke("--publish")
        self.post.assert_called_once()
        self.assertEqual(self.post.call_args.args[-1]["commit_id"], "a"*40)

    def test_changed_head(self):
        with self.assertRaises(ValueError):
            self.invoke("--publish", changed=True)
        self.post.assert_not_called()

    def test_invalid_line(self):
        with self.assertRaises(ValueError):
            self.invoke("--publish", line=2)
        self.post.assert_not_called()

    def history(self, login="murel[bot]", sha="a"*40, state="COMMENTED"):
        return {"user": {"login": login}, "commit_id": sha, "state": state}

    @patch.dict(bot.os.environ, {"REVIEW_BOT_LOGIN": "murel[bot]"})
    def test_duplicate(self):
        output = self.invoke("--publish", pages=[[self.history()]])
        self.assertIn("スキップ", output)
        self.post.assert_not_called()

    def test_previous_commit(self):
        self.invoke("--publish", pages=[[self.history(sha="c"*40)]])
        self.post.assert_called_once()

    def test_other_author(self):
        self.invoke("--publish", pages=[[self.history(login="someone")]])
        self.post.assert_called_once()

    def test_pending(self):
        self.invoke("--publish", pages=[[self.history(state="PENDING")]])
        self.post.assert_called_once()

    @patch.dict(bot.os.environ, {"REVIEW_BOT_LOGIN": "other[bot]"})
    def test_second_page(self):
        self.invoke("--publish", pages=[
            [self.history(login="someone")] * 100,
            [self.history(login="other[bot]")],
        ])
        self.post.assert_not_called()

    def test_history_error(self):
        with self.assertRaises(OSError):
            self.invoke("--publish", pages=[OSError("offline")])
        self.post.assert_not_called()
