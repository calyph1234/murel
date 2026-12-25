import io
import unittest
from unittest.mock import patch

from murel.review import engine as bot
from murel.employees import registry as staff
from murel.review import team as team


class TestTeam(unittest.TestCase):
    def setUp(self):
        self.roster = staff.read_roster()
        self.rules = team.read_rules()

    def ids(self, files):
        return [p["employee"]["id"] for p in team.select_team(files, self.roster, self.rules)]

    def test_regular_source(self):
        self.assertEqual(self.ids(["src/app.js"]), ["0002", "0004"])

    def test_test_and_source(self):
        self.assertEqual(self.ids(["tests/test_app.py"]), ["0002", "0003", "0004"])

    def test_document_only(self):
        self.assertEqual(self.ids(["README.md"]), ["0002"])

    def test_cap(self):
        self.rules["max_team"] = 2
        self.assertEqual(self.ids(["tests/test_app.py"]), ["0002", "0003"])

    def test_inactive_default(self):
        self.roster["employees"][1]["active"] = False
        self.assertEqual(self.ids(["README.md"]), ["0003"])

    def test_duplicate_and_no_review_permission(self):
        self.rules["rules"].append({"patterns": ["*"], "employee": "0005", "reason": "企画"})
        self.rules["rules"].append({"patterns": ["*"], "employee": "0002", "reason": "確認"})
        self.assertEqual(self.ids(["x.js"]), ["0002", "0004"])

    def test_no_eligible(self):
        for person in self.roster["employees"]:
            person["active"] = False
        with self.assertRaises(ValueError):
            self.ids(["x.js"])

    def test_unknown_id(self):
        self.rules["default_reviewers"].append("9999")
        with self.assertRaises(ValueError):
            self.ids(["x.js"])

    def test_private_plan(self):
        pr = {"state": "open", "head": {"sha": "a"*40},
              "base": {"sha": "b"*40}, "changed_files": 1}
        files = [{"filename": "app.js"}]
        with (patch.object(bot, "github_get", return_value={"private": True}),
              patch.object(team, "github_get", side_effect=[files, pr]),
              patch.object(team, "wait_for_head", return_value=pr)):
            head, base, selected = team.fetch_plan("owner/repo", 1, None, "fake")
        self.assertEqual((head, base), ("a"*40, "b"*40))
        self.assertEqual([p["employee"]["id"] for p in selected], ["0002", "0004"])

    def test_public_denied(self):
        with patch.object(bot, "github_get", return_value={"private": False}):
            with self.assertRaisesRegex(ValueError, "非公開"):
                team.fetch_plan("owner/repo", 1, None, "fake")

    def test_changed_base_denied(self):
        pr = {"state": "open", "head": {"sha": "a"*40},
              "base": {"sha": "b"*40}, "changed_files": 1}
        changed = dict(pr, base={"sha": "c"*40})
        with (patch.object(bot, "github_get", return_value={"private": True}),
              patch.object(team, "github_get", side_effect=[[{"filename": "x.js"}], changed]),
              patch.object(team, "wait_for_head", return_value=pr)):
            with self.assertRaisesRegex(ValueError, "更新"):
                team.fetch_plan("owner/repo", 1, None, "fake")

    def test_plan_does_not_execute(self):
        selected = team.select_team(["x.js"], self.roster, self.rules)
        with (patch("sys.argv", ["team", "owner/repo", "1"]),
              patch.object(team, "generate_token", return_value="fake"),
              patch.object(team, "fetch_plan", return_value=("a"*40, "b"*40, selected)),
              patch.object(team, "execute_team") as execute,
              patch("sys.stdout", new_callable=io.StringIO) as output):
            team.main()
            self.assertIn("AIは呼び出していません", output.getvalue())
            execute.assert_not_called()

    def test_sequential_pinned_review(self):
        selected = team.select_team(["x.js"], self.roster, self.rules)
        with patch.object(team.subprocess, "run") as run:
            team.execute_team("owner/repo", 1, "a"*40, "b"*40, selected, "--dry-run")
        self.assertEqual(run.call_count, 2)
        for call, employee in zip(run.call_args_list, ("0002", "0004")):
            args = call.args[0]
            self.assertEqual(args[args.index("--employee")+1], employee)
            self.assertIn("a"*40, args)
            self.assertIn("b"*40, args)
            self.assertIn("--dry-run", args)
            self.assertTrue(call.kwargs["check"])

    def test_expected_base_stops_bot_before_ai(self):
        pr = {"head":{"sha":"a"*40},"base":{"sha":"b"*40},"state":"open"}
        with (patch("sys.argv", ["bot", "owner/repo", "1", "--ai", "--expected-base", "c"*40]),
              patch.object(bot, "generate_token", return_value="fake"),
              patch.object(bot, "github_get", return_value={"private": True}),
              patch.object(bot, "wait_for_head", return_value=pr),
              patch.object(bot.review_material, "fetch", return_value=None),
              patch.object(bot, "generate_review") as generate):
            with self.assertRaisesRegex(ValueError, "比較先"):
                bot.main()
            generate.assert_not_called()
