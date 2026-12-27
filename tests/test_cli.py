import unittest
from unittest.mock import patch
from murel import cli


class CliTests(unittest.TestCase):
    def test_commands_start_modules_not_old_scripts(self):
        # 旧入口（ルート直下の review_*.py）は消したので、どのコマンドも murel のモジュールとして起動する。
        import importlib.util
        for command, (module, _) in cli.COMMANDS.items():
            with self.subTest(command=command):
                self.assertIsNotNone(importlib.util.find_spec(module))
        self.assertEqual(cli.translate("review", ["3", "--repo", "a/b"])[1:3], ["-m", "murel.review.engine"])

    def test_review_default_is_not_paid(self):
        self.assertEqual(cli.translate("review", ["3", "--repo", "a/b"])[3:], ["a/b", "3"])

    def test_review_execute(self):
        self.assertEqual(cli.translate("review", ["3", "--repo", "a/b", "--execute", "--employee", "0002"])[3:], ["a/b", "3", "--ai", "--dry-run", "--employee", "0002"])

    def test_publish_explicit(self):
        self.assertEqual(cli.translate("plan", ["3", "--repo", "a/b", "--topic", "議題", "--publish"])[3:], ["a/b", "3", "--publish", "--topic", "議題"])

    def test_meeting_forwards_repeated_options_conditions_and_save_in_order(self):
        translated = cli.translate("meeting", [
            "3", "--repo", "a/b", "--topic", "議題", "--option", "案A", "--option", "案B",
            "--condition", "条件A", "--condition", "条件B", "--save", "out.md"])
        self.assertEqual(translated[3:], [
            "a/b", "3", "--topic", "議題", "--option", "案A", "--option", "案B",
            "--condition", "条件A", "--condition", "条件B", "--save", "out.md"])

    def test_meeting_forwards_guests(self):
        self.assertEqual(cli.translate("meeting", ["3", "--repo", "a/b", "--topic", "議題",
                                                   "--guest", "0011", "--guest", "0008"])[3:],
                         ["a/b", "3", "--topic", "議題", "--guest", "0011", "--guest", "0008"])

    def test_meeting_forwards_source(self):
        self.assertEqual(cli.translate("meeting", ["3", "--repo", "a/b", "--topic", "議題", "--source", "VS Code"])[3:],
                         ["a/b", "3", "--topic", "議題", "--source", "VS Code"])

    def test_meeting_omits_unspecified_extra_arguments(self):
        self.assertEqual(cli.translate("meeting", ["3", "--repo", "a/b", "--topic", "議題"])[3:],
                         ["a/b", "3", "--topic", "議題"])

    def test_meeting_forwards_conditions_without_options(self):
        self.assertEqual(cli.translate("meeting", [
            "3", "--repo", "a/b", "--topic", "問い", "--condition", "前提A",
            "--condition", "制約B"])[3:], [
            "a/b", "3", "--topic", "問い", "--condition", "前提A", "--condition", "制約B"])

    def test_meeting_forwards_topic_file_and_documents(self):
        translated = cli.translate("meeting", [
            "1", "--repo", "owner/repo", "--topic-file", "-", "--doc", "docs/企画書.md",
            "--doc", "docs/補足.txt"])
        self.assertEqual(translated[3:], [
            "owner/repo", "1", "--topic-file", "-", "--doc", "docs/企画書.md",
            "--doc", "docs/補足.txt"])

    def test_meeting_subprocess_inherits_standard_input(self):
        with patch.object(cli.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(cli.main(["meeting", "1", "--repo", "owner/repo",
                                       "--topic-file", "-"]), 0)
        self.assertNotIn("stdin", run.call_args.kwargs)

    def test_extra_meeting_arguments_are_rejected_by_other_commands(self):
        commands = {
            "review": ["3", "--repo", "a/b"],
            "team": ["3", "--repo", "a/b"],
            "plan": ["3", "--repo", "a/b", "--topic", "議題"],
        }
        for command, argv in commands.items():
            with self.subTest(command=command), self.assertRaises(SystemExit):
                cli.translate(command, argv + ["--option", "案A"])

    def test_conflicting_modes(self):
        with self.assertRaises(SystemExit):
            cli.translate("review", ["3", "--repo", "a/b", "--execute", "--publish"])

    def test_session(self):
        self.assertEqual(cli.translate("research", ["--from", "x.json"])[3:], ["research", "--from", "x.json"])

    def test_exit_status(self):
        with patch.object(cli.subprocess, "run") as run:
            run.return_value.returncode = 7
            self.assertEqual(cli.main(["employees"]), 7)

    def test_help_no_execution(self):
        with patch.object(cli.subprocess, "run") as run, patch.object(cli.sys.stdin, "isatty", return_value=False):
            self.assertEqual(cli.main([]), 0)
            run.assert_not_called()
