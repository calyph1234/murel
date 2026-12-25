import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel.review import ai as ai
from murel.review import engine as bot
from murel.employees import registry as staff


class TestStaff(unittest.TestCase):
    def setUp(self):
        self.roster = staff.read_roster()
        self.person = self.roster["employees"][1]
        self.files = [{"filename": "x.js", "patch": "@@ -0,0 +1 @@\n+x"}]

    def read(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "employees.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            return staff.read_roster(path)

    def test_same_name_valid(self):
        self.roster["employees"][0]["name"] = self.person["name"]
        self.assertEqual(len(self.read(self.roster)["employees"]), len(self.roster["employees"]))

    def test_duplicate_id(self):
        self.roster["employees"][0]["id"] = self.person["id"]
        with self.assertRaises(ValueError):
            self.read(self.roster)

    def test_active_limit(self):
        limit = sum(p["active"] for p in self.roster["employees"]) - 1
        self.roster["max_active"] = limit
        with self.assertRaises(ValueError):
            self.read(self.roster)
        self.roster["employees"][0]["active"] = False
        self.assertEqual(self.read(self.roster)["max_active"], limit)

    def test_limit_cannot_exceed_fifteen(self):
        self.roster["max_active"] = 16
        with self.assertRaises(ValueError):
            self.read(self.roster)

    def test_invalid_permission(self):
        self.person["permissions"].append("merge")
        with self.assertRaises(ValueError):
            self.read(self.roster)

    def test_display_injection(self):
        self.person["name"] = "@someone"
        with self.assertRaises(ValueError):
            self.read(self.roster)

    def test_disabled_employee(self):
        self.person["active"] = False
        with patch.object(staff, "read_roster", return_value=self.roster):
            with self.assertRaises(ValueError):
                staff.select_employee("0002")

    def test_unqualified_employee(self):
        with self.assertRaises(ValueError):
            staff.select_employee("0005")

    def test_unknown_employee(self):
        with self.assertRaises(ValueError):
            staff.select_employee("9999")

    def test_prompt(self):
        request = ai.build_request(self.files, [], self.person)
        context = json.loads(request["input"])["reviewer"]
        self.assertEqual(context["specialty"], self.person["specialty"])
        self.assertNotIn("permissions", context)
        self.assertEqual(request["model"], ai.MODEL)
        self.assertEqual(request["max_output_tokens"], 1500)

    def test_label(self):
        payload = staff.label_payload({"body": "確認", "comments": [{"body": "説明"}]}, self.person)
        self.assertTrue(payload["body"].startswith(staff.marker("0002") + "\n"))
        self.assertIn("しずく", payload["comments"][0]["body"])

    def test_duplicate_per_employee(self):
        history = {"user": {"login": "murel[bot]"},
                   "commit_id": "a"*40, "state": "COMMENTED",
                   "body": staff.marker("0003") + "\nレビュー"}
        with (patch.dict(bot.os.environ, {"REVIEW_BOT_LOGIN": "murel[bot]"}),
              patch.object(bot, "github_get", return_value=[history])):
            self.assertFalse(bot.already_reviewed("/pr", "fake", "a"*40, self.person))
            self.assertTrue(bot.already_reviewed("/pr", "fake", "a"*40, staff.select_employee("0003")))
            self.assertTrue(bot.already_reviewed("/pr", "fake", "a"*40))

    def test_public_repo_denied_before_ai(self):
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--employee", "0002"]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", return_value={"private": False}),
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review") as generate):
            with self.assertRaisesRegex(ValueError, "非公開"):
                bot.main()
            generate.assert_not_called()

    def test_private_dry_run(self):
        pr = {"head":{"sha":"a"*40},"base":{"sha":"b"*40, "repo": {"private": True}},"state":"open","changed_files":1}
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--dry-run", "--employee", "0002"]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", side_effect=[{"private":True}, pr, self.files, pr, pr]),
              patch.object(bot, "read_guidelines", return_value=[]),
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review", return_value={"summary":"確認済み","findings":[]}) as generate,
              patch.object(bot, "publish_review") as post,
              patch("sys.stdout", new_callable=io.StringIO) as out):
            bot.main()
            self.assertEqual(generate.call_args.args[2]["id"], "0002")
            self.assertEqual(generate.call_args.kwargs["request"], {"title": "", "body": ""})
            self.assertIn(staff.marker("0002"), json.loads(out.getvalue())["body"])
            post.assert_not_called()
