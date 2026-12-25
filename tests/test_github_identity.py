import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel.integrations import github_identity as g
from murel.review import engine
from murel.planning import meeting, meeting_github
from murel import cli

REPO = "owner/sandbox"


class IdentityTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.enterContext(patch.object(g, "ROOT", self.root))
        self.binding = {"app_id": 42, "slug": "shizuku-test", "repository": REPO}
        self.config = self.root / "0002.json"
        self.config.write_text(json.dumps(self.binding))
        self.key = self.root / "0002.pem"
        self.key.write_text("fake key")
        for path in (self.config, self.key):
            path.chmod(0o600)
        self.sign = self.enterContext(patch.object(g, "sign_jwt", return_value="jwt"))
        self.api = self.enterContext(patch.object(g, "api"))
        self.responses = [
            {"id": 42, "slug": "shizuku-test", "permissions": dict(g.PERMISSIONS)},
            {"id": 21, "app_id": 42, "permissions": dict(g.PERMISSIONS)},
            {"token": "secret", "permissions": dict(g.PERMISSIONS),
             "repositories": [{"full_name": REPO}]},
            {"private": True, "full_name": REPO},
        ]
        self.api.side_effect = self.responses

    def test_authenticated_scope(self):
        identity = g.authenticate("0002", REPO)
        self.assertEqual(identity.login, "shizuku-test[bot]")
        self.assertNotIn("secret", repr(identity))
        self.assertEqual(self.api.call_args_list[2].args,
                         ("/app/installations/21/access_tokens", "jwt",
                          {"repositories": ["sandbox"], "permissions": g.PERMISSIONS}))
        self.assertEqual(self.api.call_args_list[3].args, ("/repos/" + REPO, "secret"))

    def test_wrong_app_stops_before_installation(self):
        self.responses[0]["id"] = 43
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.assertEqual(self.api.call_count, 1)

    def test_overprivileged_app_denied(self):
        self.responses[0]["permissions"]["contents"] = "write"
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.assertEqual(self.api.call_count, 1)

    def test_installation_mismatch(self):
        self.responses[1]["app_id"] = 99
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.assertEqual(self.api.call_count, 2)

    def test_token_scope_mismatch(self):
        self.responses[2]["repositories"].append({"full_name": "owner/other"})
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.assertEqual(self.api.call_count, 3)

    def test_public_denied(self):
        self.responses[3]["private"] = False
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)

    def test_wrong_repository_or_permission(self):
        for args in [("0002", "owner/other"), ("0002", REPO, "decide"), ("0010", REPO)]:
            with self.assertRaises(ValueError):
                g.authenticate(*args)
        self.sign.assert_not_called()
        self.api.assert_not_called()

    def test_unsafe_key(self):
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.sign.assert_not_called()

    def test_shared_app_denied(self):
        other = self.root / "0001.json"
        other.write_text(json.dumps(self.binding))
        other.chmod(0o600)
        with self.assertRaises(ValueError):
            g.authenticate("0002", REPO)
        self.sign.assert_not_called()

    def test_invalid_app_id_safe_message(self):
        self.binding["app_id"] = 0
        self.config.write_text(json.dumps(self.binding))
        with self.assertRaisesRegex(SystemExit, "App IDは正の整数"):
            g.main(["0002", REPO])
        self.api.assert_not_called()

    def test_untrusted_error_not_displayed(self):
        with patch.object(g, "authenticate", side_effect=ValueError("secret-value")):
            with self.assertRaises(SystemExit) as caught:
                g.main(["0002", REPO])
        self.assertNotIn("secret-value", str(caught.exception))

    def test_missing_config(self):
        self.config.unlink()
        with self.assertRaises(OSError):
            g.authenticate("0002", REPO)
        self.api.assert_not_called()

    def test_verify_author(self):
        with self.assertRaises(ValueError):
            g.verify_author({"user": {"login": "other[bot]"}}, g.Identity("shizuku[bot]", "secret"))


class PostTests(unittest.TestCase):
    def test_review_routes_without_fallback(self):
        pr = {"head": {"sha": "a"*40}, "base": {"sha": "b"*40, "repo": {"private": True}}, "state": "open", "changed_files": 0}
        identity = g.Identity("shizuku[bot]", "app-token")
        with (patch("sys.argv", ["bot", REPO, "1", "--ai", "--employee", "0002", "--publish", "--employee-app"]),
              patch.object(g, "authenticate", return_value=identity) as auth,
              patch.object(engine, "generate_token") as legacy,
              patch.object(engine, "github_get", side_effect=[{"private": True}, pr, [], pr, pr]),
              patch.object(engine, "already_reviewed", return_value=False) as duplicate,
              patch.object(engine, "read_guidelines", return_value=[]),
              patch.object(engine.review_material, "fetch", return_value=None),
              patch.object(engine, "generate_review", return_value={"summary": "確認済み", "findings": []}),
              patch.object(engine, "publish_review", return_value={"html_url": "url", "user": {"login": identity.login}}) as post,
              patch("sys.stdout")):
            engine.main()
        auth.assert_called_once_with("0002", REPO)
        legacy.assert_not_called()
        self.assertEqual(post.call_args.args[2], identity.token)
        self.assertEqual(duplicate.call_args.kwargs["app_login"], identity.login)
        self.assertEqual(post.call_args.args[3]["event"], "COMMENT")
        self.assertEqual(post.call_args.args[3]["body"], "<!-- murel-employee:0002 -->\n確認済み")

    def test_review_auth_failure_before_ai(self):
        with (patch("sys.argv", ["bot", REPO, "1", "--ai", "--employee", "0002", "--publish", "--employee-app"]),
              patch.object(g, "authenticate", side_effect=ValueError("bad")),
              patch.object(engine, "generate_token") as legacy,
              patch.object(engine.review_material, "fetch", return_value=None),
              patch.object(engine, "generate_review") as generate,
              patch.object(engine, "publish_review") as post):
            with self.assertRaises(ValueError):
                engine.main()
            legacy.assert_not_called()
            generate.assert_not_called()
            post.assert_not_called()

    def test_meeting_routes(self):
        identity = g.Identity("sumire[bot]", "app-token")
        roster = g.read_roster()["employees"]
        people = [p for p in roster if p["id"] in ("0002", "0005")]
        leader = next(p for p in roster if p["id"] == "0001")
        with (patch("sys.argv", ["meeting", REPO, "1", "--topic", "題", "--publish", "--employee-app"]),
              patch.object(g, "authenticate", return_value=identity) as auth,
              patch.object(meeting, "generate_token") as legacy,
              patch.object(meeting, "fetch_plan", return_value=("a"*40, "b"*40, [])),
              patch.object(meeting, "participants", return_value=(people, leader)),
              patch.object(meeting, "check_capacity"),
              patch.object(meeting, "load_context", return_value={}),
              patch.object(meeting, "check_pr"),
              patch.object(meeting, "already_posted", return_value=False) as duplicate,
              patch.object(meeting, "run_meeting", return_value=([], {"position": "hold", "method": "unresolved"})),
              patch.object(meeting, "publish_review", return_value={"html_url": "url", "user": {"login": identity.login}}) as post,
              patch("sys.stdout")):
            meeting.main()
        auth.assert_called_once_with("0001", REPO, "decide")
        legacy.assert_not_called()
        self.assertEqual(duplicate.call_args.kwargs["app_login"], identity.login)
        self.assertEqual(post.call_args.args[2], identity.token)
        self.assertEqual(post.call_args.args[3]["event"], "COMMENT")

    def test_new_and_legacy_duplicate(self):
        marker = "<!-- murel-employee:0002 -->"
        for login in ("murel[bot]", "shizuku[bot]"):
            history = {"user": {"login": login}, "state": "COMMENTED",
                       "commit_id": "a"*40, "body": marker + "\n本文"}
            with (patch.dict(engine.os.environ, {"REVIEW_BOT_LOGIN": "murel[bot]"}),
                  patch.object(engine, "github_get", return_value=[history]),
                  patch.object(meeting_github, "github_get", return_value=[history])):
                self.assertTrue(engine.already_reviewed("/pr", "fake", "a"*40, {"id": "0002"}, app_login="shizuku[bot]"))
                self.assertTrue(meeting.already_posted("/pr", "fake", marker, app_login="shizuku[bot]"))

    def test_cli_explicit(self):
        for command, options in [("review", ["--employee", "0002"]), ("meeting", ["--topic", "題"])]:
            self.assertIn("--employee-app", cli.translate(command, ["1", "--repo", REPO, "--publish", "--employee-app", *options]))
            with self.assertRaises(SystemExit):
                cli.translate(command, ["1", "--repo", REPO, "--execute", "--employee-app", *options])


class LabelTests(unittest.TestCase):
    def test_individual_and_legacy_labels(self):
        from murel.employees.registry import label_payload
        person = next(p for p in g.read_roster()["employees"] if p["id"] == "0002")
        for show in (True, False):
            payload = {"body": "概要", "comments": [{"body": "指摘"}]}
            label_payload(payload, person, show_name=show)
            self.assertTrue(payload["body"].startswith("<!-- murel-employee:0002 -->\n"))
            self.assertEqual("しずく" in payload["body"], show)
            self.assertEqual("しずく" in payload["comments"][0]["body"], show)
            if not show:
                self.assertEqual(payload["comments"][0]["body"], "指摘")


class GitHubApiConstantTests(unittest.TestCase):
    def test_all_github_calls_share_the_same_values(self):
        from murel.integrations import github_api
        from murel.review import engine, publish
        self.assertIs(engine.API_BASE, github_api.API_BASE)
        self.assertIs(publish.API_BASE, github_api.API_BASE)
        self.assertEqual(github_api.API_BASE, "https://api.github.com")
        self.assertEqual(github_api.API_VERSION, "2022-11-28")
        for path in ("murel/review/engine.py", "murel/review/publish.py", "murel/integrations/github_identity.py"):
            text = (Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8")
            self.assertNotIn('"https://api.github.com"', text, path)
            self.assertNotIn('"2022-11-28"', text, path)


class RepositoryFormatTests(unittest.TestCase):
    def test_valid_repository(self):
        # 7か所で別々に書いていた owner/repo の判定を、1つにまとめたもの。
        from murel.integrations.github_api import valid_repository
        for name in ("owner/repo", "my-org/repo.name", "o/r_1", "a/.github"):
            self.assertTrue(valid_repository(name), name)
        for name in ("owner", "owner/", "/repo", "o/r/x", "o_x/r", "o/.", "o/..", "o/r ", "", None, 1):
            self.assertFalse(valid_repository(name), name)

