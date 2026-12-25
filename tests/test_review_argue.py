import io
import json
import unittest
from unittest.mock import patch

from murel.employees.registry import select_employee
from murel import pricing
from murel.review import argue
from murel.review.diff import get_removed_lines

HEAD = "a" * 40
PR = {"head": {"sha": HEAD}, "base": {"sha": "b" * 40, "repo": {"private": True}}}
OLD = "b" * 40
BOT = {"login": "murel[bot]", "type": "Bot"}
HUMAN = {"login": "human-user", "type": "User"}


def review(review_id, employee_id, user=BOT):
    return {"id": review_id, "user": user, "body": f"<!-- murel-employee:{employee_id} -->\n**名前**\n\n総評"}


def root(comment_id, review_id, *, sha=HEAD, line=3, body="**すず｜検証（No.0003）**\n\n**[info]**\n\n境界値"):
    return {"id": comment_id, "pull_request_review_id": review_id, "in_reply_to_id": None,
            "path": "x.py", "original_line": line, "original_commit_id": sha, "body": body, "user": BOT}


def reply(comment_id, parent, employee_id=None, body="反対です"):
    text = (f"<!-- murel-employee:{employee_id} -->\n**名前**\n\n" if employee_id else "") + body
    return {"id": comment_id, "pull_request_review_id": 999, "in_reply_to_id": parent,
            "body": text, "user": BOT if employee_id else HUMAN}


def ai_result(data):
    return {"status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(data)}]}]}


class RemovedLinesTests(unittest.TestCase):
    def test_counts_old_side_lines(self):
        patch_text = "@@ -10,4 +10,3 @@\n a\n-b\n-c\n+C\n d"
        self.assertEqual(get_removed_lines(patch_text), {11: "b", 12: "c"})


class CollectThreadsTests(unittest.TestCase):
    def collect(self, reviews, comments):
        def fake_get(path, token):
            return reviews if "/reviews?" in path else comments
        with patch.object(argue, "github_get", side_effect=fake_get), \
                patch("murel.review.engine.github_get", side_effect=fake_get):
            return argue.collect_threads("/pr", "token")

    def test_roots_and_replies(self):
        reviews = [review(1, "0003"), review(2, "0006", user=HUMAN)]
        comments = [root(10, 1), root(20, 2), reply(11, 10, "0015", "べた褒め"), reply(12, 10, None, "人間の意見")]
        thread_list = self.collect(reviews, comments)
        self.assertEqual(len(thread_list), 1)
        thread = thread_list[0]
        self.assertEqual((thread["id"], thread["employee"], thread["body"]), (10, "0003", "**[info]**\n\n境界値"))
        self.assertEqual(thread["reply_list"], [{"employee": "0015", "body": "べた褒め"},
                                                {"employee": "human", "body": "人間の意見"}])


def thread(thread_id, employee_id, *, sha=HEAD, reply_list=()):
    return {"id": thread_id, "employee": employee_id, "path": "x.py", "line": 3, "commit": sha,
            "body": "指摘", "reply_list": list(reply_list)}


class CandidateThreadsTests(unittest.TestCase):
    def test_kinds_and_no_second_reply(self):
        thread_list = [
            thread(1, "0003"),                                   # ほかの担当・今のコミット
            thread(2, "0003", sha=OLD),                          # ほかの担当・前のコミット（対象外）
            thread(3, "0015", sha=OLD),                          # 自分の前の指摘・行が変わった
            thread(7, "0015", sha=OLD),                          # 自分の前の指摘・変わっていない（対象外）
            thread(4, "0015"),                                   # 自分の今の指摘・返信なし（対象外）
            thread(5, "0015", reply_list=[{"employee": "0003", "body": "反対"}]),
            thread(6, "0002", reply_list=[{"employee": "0015", "body": "返信済み"}]),
        ]
        result = argue.candidate_threads(thread_list, "0015", HEAD, lambda item: item["id"] == 3)
        self.assertEqual([(kind, item["id"]) for kind, item in result],
                         [(argue.MINE_ADOPTED, 3), (argue.MINE_ANSWERED, 5), (argue.OTHERS, 1)])


class LineChangedTests(unittest.TestCase):
    def test_changed_unchanged_and_cached(self):
        compare = {"files": [{"filename": "x.py", "status": "modified", "patch": "@@ -3,1 +3,1 @@\n-a\n+b"}]}
        cache = {}
        with patch.object(argue, "github_get", return_value=compare) as get:
            self.assertTrue(argue.line_changed("o/r", "t", thread(1, "0015", sha=OLD), HEAD, cache))
            near = dict(thread(4, "0015", sha=OLD), line=4)
            self.assertTrue(argue.line_changed("o/r", "t", near, HEAD, cache))
            other = dict(thread(2, "0015", sha=OLD), line=9)
            self.assertFalse(argue.line_changed("o/r", "t", other, HEAD, cache))
            missing = dict(thread(3, "0015", sha=OLD), path="y.py")
            self.assertFalse(argue.line_changed("o/r", "t", missing, HEAD, cache))
        self.assertEqual(get.call_count, 1)

    def test_quoted_code_counts_even_if_line_is_off(self):
        compare = {"files": [{"filename": "x.py", "status": "modified",
                              "patch": "@@ -15,1 +15,1 @@\n-    if running == True:\n+    if running:"}]}
        quoted = dict(thread(1, "0015", sha=OLD), line=12, body="'if running == True:' は冗長です")
        with patch.object(argue, "github_get", return_value=compare):
            self.assertTrue(argue.line_changed("o/r", "t", quoted, HEAD, {}))

    def test_bare_name_quote_does_not_count(self):
        compare = {"files": [{"filename": "x.py", "status": "modified",
                              "patch": "@@ -15,1 +15,1 @@\n-    if running == True:\n+    if running:"}]}
        quoted = dict(thread(1, "0015", sha=OLD), line=6, body="`running` の分岐が深い")
        with patch.object(argue, "github_get", return_value=compare):
            self.assertFalse(argue.line_changed("o/r", "t", quoted, HEAD, {}))

    def test_without_line_is_not_changed(self):
        self.assertFalse(argue.line_changed("o/r", "t", dict(thread(1, "0015", sha=OLD), line=None), HEAD, {}))


class ParseArgueTests(unittest.TestCase):
    def test_drops_invalid_replies(self):
        data = {"replies": [
            {"thread_id": 1, "body": "賛成できません"},
            {"thread_id": 1, "body": "二重"},
            {"thread_id": 99, "body": "知らないスレッド"},
            {"thread_id": 2, "body": "@someone へ"},
            {"thread_id": 3, "body": "```code```"},
            {"thread_id": 4, "body": "2件目"},
            {"thread_id": 5, "body": "3件目"},
            {"thread_id": 6, "body": "4件目（上限超え）"},
        ]}
        with patch("sys.stderr", new_callable=io.StringIO) as err:
            reply_list, summary = argue.parse_argue(ai_result(data), {1, 2, 3, 4, 5, 6}, False)
        self.assertEqual([r["thread_id"] for r in reply_list], [1, 4, 5])
        self.assertIsNone(summary)
        self.assertIn("5 件外しました", err.getvalue())

    def test_summary_is_checked(self):
        with self.assertRaises(ValueError):
            argue.parse_argue(ai_result({"replies": [], "summary": "<!-- 印 -->"}), set(), True)
        self.assertEqual(argue.parse_argue(ai_result({"replies": [], "summary": "まとめ"}), set(), True),
                         ([], "まとめ"))


class BuildRequestTests(unittest.TestCase):
    # 推論なしのモデルの扱いを、見本の割り当てで試す（今の models.json は全員 luna）。
    @patch.dict(pricing.EMPLOYEE_MODEL, {"0015": "gpt-4o-mini"})
    def test_summary_only_for_last_and_old_model(self):
        mame = select_employee("0015")
        payload = argue.build_request(mame, [], [{"filename": "x.py", "patch": "+a"}], False)
        self.assertEqual(payload["model"], "gpt-4o-mini")
        self.assertNotIn("reasoning", payload)
        self.assertNotIn("summary", payload["text"]["format"]["schema"]["properties"])
        context = json.loads(payload["input"])
        self.assertEqual(context["reviewer"]["name"], "まめ")
        self.assertIn("philosophy", context["reviewer"])
        sumire = argue.build_request(select_employee("0001"), [], [], True)
        self.assertIn("summary", sumire["text"]["format"]["schema"]["required"])
        self.assertIn(argue.SUMMARY_GUIDANCE, sumire["instructions"])

    def test_large_diff_is_left_out(self):
        files = [{"filename": "x.py", "patch": "+" + "a" * 60_000}]
        payload = argue.build_request(select_employee("0003"), [], files, False)
        self.assertEqual(json.loads(payload["input"])["diffs"], [])


class HeadReviewersTests(unittest.TestCase):
    def test_only_reviewers_of_head_in_lineup_order(self):
        reviews = [dict(review(1, "0001"), commit_id=HEAD), dict(review(2, "0003"), commit_id=HEAD),
                   dict(review(3, "0013"), commit_id=HEAD), dict(review(4, "0002"), commit_id=OLD),
                   dict(review(5, "0004", user=HUMAN), commit_id=HEAD)]
        with patch("murel.review.engine.github_get", return_value=reviews):
            self.assertEqual(argue.head_reviewers("/pr", "t", HEAD), ["0003", "0013", "0001"])


class ArgueOneTests(unittest.TestCase):
    def setUp(self):
        self.latest = self.enterContext(patch("murel.review.engine.github_get", return_value=PR))

    def test_stops_before_ai_or_posting_when_repository_or_pr_changed(self):
        public = dict(PR, base=dict(PR["base"], repo={"private": False}))
        moved = dict(PR, head={"sha": "c" * 40})
        answer = ai_result({"replies": [{"thread_id": 10, "body": "原則に反します"}]})
        for changed in (public, moved):
            # 1回目の確認（AI に送る前）と、2回目の確認（投稿の前）のどちらで変わっても止まる。
            for response_list, ai_count in (([changed], 0), ([PR, changed], 1)):
                self.latest.side_effect = response_list
                with self.subTest(changed=changed, ai_count=ai_count), \
                        patch.object(argue, "collect_threads", return_value=[thread(10, "0003")]), \
                        patch.object(argue, "request_response", return_value=answer) as call, \
                        patch.object(argue, "github_post") as post, \
                        patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(ValueError):
                    argue.argue_one(select_employee("0015"), self.discussion(), True)
                self.assertEqual(call.call_count, ai_count)
                post.assert_not_called()

    def test_plan_always_tells_that_human_replies_may_be_sent(self):
        opened = dict(PR, state="open")
        with patch.object(argue, "generate_token", return_value="t"), \
                patch.object(argue, "require_private_repository"), \
                patch.object(argue, "github_get", return_value=opened), \
                patch.object(argue, "collect_pages", return_value=[]), \
                patch.object(argue, "collect_threads", return_value=[]), \
                patch("sys.stdout", new_callable=io.StringIO) as out:
            argue.main(["5", "--repo", "o/r", "--employee", "0003"])
        self.assertIn("人間の返信: 今は 0件", out.getvalue())

    def discussion(self):
        return argue.Discussion("o/r", 5, "t", PR, [{"filename": "x.py", "patch": "+a"}],
                                {"0003": "すず", "0015": "まめ"})

    def test_no_threads_means_no_ai_call(self):
        with patch.object(argue, "collect_threads", return_value=[]), \
                patch.object(argue, "request_response") as call, \
                patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(argue.argue_one(select_employee("0015"), self.discussion(), True), 0)
        call.assert_not_called()

    def test_publishes_reply_with_marker(self):
        thread_list = [thread(10, "0003")]
        answer = ai_result({"replies": [{"thread_id": 10, "body": "原則に反します"}]})
        with patch.object(argue, "collect_threads", return_value=thread_list), \
                patch.object(argue, "request_response", return_value=answer), \
                patch.object(argue, "github_post", return_value={"html_url": "u"}) as post, \
                patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(argue.argue_one(select_employee("0015"), self.discussion(), True), 1)
        path, token, body = post.call_args.args
        self.assertEqual(path, "/repos/o/r/pulls/5/comments/10/replies")
        self.assertTrue(body["body"].startswith("<!-- murel-employee:0015 -->\n**まめ"))
        self.assertTrue(body["body"].endswith("原則に反します"))

    def test_last_reviewer_posts_summary_once(self):
        answer = ai_result({"replies": [], "summary": "すずの意見を採るのがよさそうです"})
        with patch.object(argue, "collect_threads", return_value=[]), \
                patch.object(argue, "collect_pages", return_value=[]), \
                patch.object(argue, "request_response", return_value=answer), \
                patch.object(argue, "github_post", return_value={"html_url": "u"}) as post, \
                patch("sys.stdout", new_callable=io.StringIO), patch("sys.stderr", new_callable=io.StringIO):
            argue.argue_one(select_employee("0001"), self.discussion(), True)
        path, token, body = post.call_args.args
        self.assertEqual(path, "/repos/o/r/issues/5/comments")
        self.assertTrue(body["body"].startswith(argue.SUMMARY_MARKER.format(sha=HEAD)))
        posted = [{"body": body["body"]}]
        with patch.object(argue, "collect_threads", return_value=[]), \
                patch.object(argue, "collect_pages", return_value=posted), \
                patch.object(argue, "request_response") as call, \
                patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(argue.argue_one(select_employee("0001"), self.discussion(), True), 0)
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
