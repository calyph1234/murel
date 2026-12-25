import io
import unittest
from unittest.mock import patch

from murel.review import engine

SHA = "a" * 40
BOT = {"login": "murel[bot]", "type": "Bot"}


def review(review_id, employee_id, *, sha=SHA, user=BOT):
    return {"id": review_id, "commit_id": sha, "user": user,
            "body": f"<!-- murel-employee:{employee_id} -->\n**名前**"}


def comment(review_id, body, *, sha=SHA):
    return {"pull_request_review_id": review_id, "commit_id": sha, "path": "x.py", "line": 3, "body": body}


class PreviousFindingsTests(unittest.TestCase):
    def collect(self, reviews, comments, employee_id="0001"):
        def fake_get(path, token):
            return reviews if "/reviews?" in path else comments
        with patch.object(engine, "github_get", side_effect=fake_get):
            return engine.previous_findings("/pr", "token", SHA, employee_id)

    def test_collects_other_bot_reviewers_on_same_commit(self):
        reviews = [review(1, "0003"), review(2, "0002"), review(3, "0001"),
                   review(4, "0004", sha="b" * 40),
                   review(5, "0006", user={"login": "someone", "type": "User"})]
        comments = [comment(1, "境界値"), comment(2, "鍵"), comment(3, "自分"),
                    comment(4, "古い"), comment(5, "人間"), comment(1, "古い行", sha="b" * 40)]
        findings, reviewers = self.collect(reviews, comments)
        self.assertEqual([f["body"] for f in findings], ["境界値", "鍵"])
        self.assertEqual(reviewers, ["0002", "0003"])
        self.assertEqual(findings[0]["employee"], "0003")

    def test_no_previous_reviews(self):
        self.assertEqual(self.collect([], []), ([], []))

    def test_unexpected_response_is_rejected(self):
        with self.assertRaises(ValueError):
            self.collect({"message": "error"}, [])


class LastReviewerTests(unittest.TestCase):
    def run_review(self, employee_id):
        pr = {"head": {"sha": SHA}, "base": {"sha": "b" * 40, "repo": {"private": True}}, "state": "open", "changed_files": 1,
              "title": "題名", "body": "説明"}
        files = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]
        found = ([{"employee": "0003", "path": "x.py", "line": 1, "body": "境界値"}], ["0003"])
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--dry-run", "--employee", employee_id]),
              patch.object(engine, "generate_token", return_value="fake"),
              patch.object(engine, "github_get", side_effect=[{"private": True}, pr, files, pr, pr]),
              patch.object(engine, "read_guidelines", return_value=[]),
              patch.object(engine, "previous_findings", return_value=found) as collect,
              patch.object(engine.review_material, "fetch", return_value=None),
              patch.object(engine, "generate_review", return_value={"summary": "確認済み", "findings": []}) as generate,
              patch.object(engine, "publish_review"),
              patch("sys.stdout", new_callable=io.StringIO),
              patch("sys.stderr", new_callable=io.StringIO) as err):
            engine.main()
        return collect, generate, err.getvalue()

    def test_sumire_reads_previous_findings(self):
        collect, generate, err = self.run_review("0001")
        collect.assert_called_once()
        self.assertEqual(generate.call_args.kwargs["previous"][0]["body"], "境界値")
        self.assertIn("既出の指摘: 1件（0003）", err)

    def test_other_reviewers_do_not_read_previous_findings(self):
        collect, generate, _ = self.run_review("0003")
        collect.assert_not_called()
        self.assertNotIn("previous", generate.call_args.kwargs)



class SkippedReviewTests(unittest.TestCase):
    def test_nothing_is_posted_when_review_is_skipped(self):
        # まめの総評も指摘も空のとき、generate_review は None を返す。投稿せず、正常に終える。
        pr = {"head": {"sha": SHA}, "base": {"sha": "b" * 40, "repo": {"private": True}}, "state": "open", "changed_files": 1,
              "title": "題名", "body": "説明"}
        files = [{"filename": "x.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--publish", "--employee", "0015"]),
              patch.object(engine, "generate_token", return_value="fake"),
              patch.object(engine, "github_get", side_effect=[{"private": True}, pr, files, pr]),
              patch.object(engine, "already_reviewed", return_value=False),
              patch.object(engine, "read_guidelines", return_value=[]),
              patch.object(engine.review_material, "fetch", return_value=None),
              patch.object(engine, "generate_review", return_value=None),
              patch.object(engine, "publish_review") as publish,
              patch("sys.stdout", new_callable=io.StringIO) as out,
              patch("sys.stderr", new_callable=io.StringIO)):
            engine.main()
        publish.assert_not_called()
        self.assertNotIn("PR:", out.getvalue())

if __name__ == "__main__":
    unittest.main()
