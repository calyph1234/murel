import datetime
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel import cli
from murel.interactive import Dialog, Wizard, file_slug, guest_items, reviewer_items, unused_path


class FakeProfiles:
    def __init__(self, repo="owner/repo"):
        self.repo = repo

    def repository(self):
        return self.repo


def wizard(answers, folder, repo="owner/repo"):
    answers, said = list(answers), []

    def ask(prompt):
        said.append(prompt)
        if not answers:
            raise EOFError
        return answers.pop(0)

    dialog = Dialog(ask=ask, say=said.append)
    wiz = Wizard(dialog, ideas_dir=folder, today=datetime.date(2026, 12, 21), profiles=FakeProfiles(repo))
    return wiz, said


# レビュー担当の番号の答えを試す順番。本物の review_lineup.json を替えても、番号がずれないように固定する。
WIZARD_LINEUP = {"order": ["0003", "0002", "0004", "0006", "0015", "0001"], "conditional": {}}


# 会議のゲストの選択肢を試す名簿。決裁役・休職中・議論の権限がない社員は、選択肢に出ない。
GUEST_ROSTER = {"employees": [
    {"id": "0001", "name": "リーダー", "specialty": "決裁", "active": True, "permissions": ["discuss", "decide"]},
    {"id": "0013", "name": "あずき", "specialty": "リファクタリング", "active": True, "permissions": ["discuss"]},
    {"id": "0020", "name": "休職中", "specialty": "なし", "active": False, "permissions": ["discuss"]},
    {"id": "0021", "name": "見るだけ", "specialty": "なし", "active": True, "permissions": ["review"]},
    {"id": "0014", "name": "きなこ", "specialty": "アーキテクチャ", "active": True, "permissions": ["discuss"]},
]}


class GuestItemsTests(unittest.TestCase):
    def test_only_active_discussers_except_leader(self):
        with patch("murel.interactive.read_roster", return_value=GUEST_ROSTER), \
                patch("murel.interactive.read_rules", return_value={"leader": "0001"}):
            self.assertEqual(guest_items(), [("0013", "あずき（リファクタリング）"), ("0014", "きなこ（アーキテクチャ）")])


class ReviewerItemsTests(unittest.TestCase):
    def test_label_comes_from_roster_and_inactive_is_hidden(self):
        roster = {"employees": [
            {"id": "0002", "name": "しずく", "specialty": "セキュリティ", "active": False, "permissions": ["review"]},
            {"id": "0003", "name": "新しい名前", "specialty": "新しい専門", "active": True, "permissions": ["review"]},
            {"id": "0005", "name": "ぽん", "specialty": "発想", "active": True, "permissions": ["discuss"]},
        ]}
        self.assertEqual(reviewer_items(roster), [("0003", "新しい名前（新しい専門）")])

    def test_order_follows_lineup_and_last_reviewer_comes_last(self):
        # 順番は review_lineup.json の order。order にいない担当は、最後の担当（last_reviewer）の前に入る。
        roster = {"employees": [
            {"id": employee_id, "name": "名前" + employee_id, "specialty": "専門", "active": True, "permissions": ["review"]}
            for employee_id in ("0001", "0013", "0003", "0002")]}
        with patch("murel.review.lineup.read_lineup", return_value={"order": ["0002", "0003", "0001"], "conditional": {}}), \
                patch("murel.review.ai.read_viewpoint", side_effect=lambda employee_id: {"last_reviewer": employee_id == "0001"}):
            self.assertEqual([item[0] for item in reviewer_items(roster)], ["0002", "0003", "0013", "0001"])

    def test_last_reviewer_outside_lineup_still_comes_last(self):
        # 最後の担当が order にいなくても、order にいないほかの担当より後ろに回る。
        roster = {"employees": [
            {"id": employee_id, "name": "名前" + employee_id, "specialty": "専門", "active": True, "permissions": ["review"]}
            for employee_id in ("0009", "0003", "0013")]}
        with patch("murel.review.lineup.read_lineup", return_value={"order": ["0003"], "conditional": {}}), \
                patch("murel.review.ai.read_viewpoint", side_effect=lambda employee_id: {"last_reviewer": employee_id == "0009"}):
            self.assertEqual([item[0] for item in reviewer_items(roster)], ["0003", "0013", "0009"])

    def test_last_reviewer_note_names_them_from_roster(self):
        roster = {"employees": [
            {"id": "0003", "name": "すず", "specialty": "検証", "active": True, "permissions": ["review"]},
            {"id": "0009", "name": "新しい最後", "specialty": "まとめ", "active": True, "permissions": ["review"]}]}
        with tempfile.TemporaryDirectory() as folder, \
                patch("murel.interactive.read_roster", return_value=roster), \
                patch("murel.review.lineup.read_lineup", return_value={"order": ["0003"], "conditional": {}}), \
                patch("murel.review.ai.read_viewpoint", side_effect=lambda employee_id: {"last_reviewer": employee_id == "0009"}):
            wiz, said = wizard(["4", "", "7", "2", "2", "y"], Path(folder))
            self.assertEqual(wiz.build(), ["review", "7", "--repo", "owner/repo", "--employee", "0009", "--execute"])
        self.assertTrue(any("新しい最後は最後の担当です" in line for line in said))


class InteractiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_diverge_execute_names_file_from_date_and_topic(self):
        wiz, said = wizard(["1", "自信 のない自分", "2", "2", "y"], self.folder)
        argv = wiz.build()
        out = str(self.folder / "2026-12-21-自信-のない自分-発散.json")
        self.assertEqual(argv, ["diverge", "--topic", "自信 のない自分", "--mode", "creative",
                                "--out", out, "--execute"])
        self.assertTrue(any("staff diverge" in line for line in said))

    def test_diverge_plan_is_free_and_needs_no_confirmation(self):
        wiz, _ = wizard(["1", "議題", "1", "1"], self.folder)
        self.assertEqual(wiz.build(), ["diverge", "--topic", "議題", "--mode", "balanced"])

    def test_converge_publish_picks_newest_file_and_avoids_overwrite(self):
        old = self.folder / "old-発散.json"
        new = self.folder / "2026-12-21-着飾る-発散.json"
        old.write_text("{}")
        new.write_text("{}")
        os.utime(old, (1, 1))
        (self.folder / "2026-12-21-着飾る-収束.md").write_text("")
        wiz, _ = wizard(["2", "1", "1", "I01を深掘り", "3", "", "#2", "y"], self.folder)
        argv = wiz.build()
        self.assertEqual(argv, ["converge", "--from", str(new), "--mode", "balanced", "--note", "I01を深掘り",
                                "--out", str(self.folder / "2026-12-21-着飾る-収束-2.md"),
                                "--publish", "owner/repo", "2"])

    def test_converge_without_files_cancels(self):
        wiz, said = wizard(["2"], self.folder)
        self.assertIsNone(wiz.build())
        self.assertTrue(any("中止しました" in line for line in said))

    def test_paid_run_declined_runs_nothing(self):
        wiz, said = wizard(["1", "議題", "1", "2", "n"], self.folder)
        self.assertIsNone(wiz.build())
        self.assertTrue(any("中止しました" in line for line in said))

    def test_meeting_collects_conditions_options_and_docs(self):
        # 呼ぶ社員は、名簿の並び順に頼らないよう、差し替えた名簿から選ぶ（1番は「もういない」）。
        answers = ["3", "other/repo", "4", "議題", "3", "条件A", "", "y", "案1", "案2", "", "docs/a.md", "",
                   "2", "2", "2", "y"]
        wiz, _ = wizard(answers, self.folder)
        with patch("murel.interactive.read_roster", return_value=GUEST_ROSTER), \
                patch("murel.interactive.read_rules", return_value={"leader": "0001"}):
            command_args = wiz.build()
        self.assertEqual(command_args, ["meeting", "4", "--repo", "other/repo", "--topic", "議題", "--mode", "practical",
                                     "--condition", "条件A", "--option", "案1", "--option", "案2",
                                     "--doc", "docs/a.md", "--guest", "0013", "--guest", "0014", "--execute"])
        self.assertIn("--guest", cli.translate("meeting", command_args[1:]))

    def test_meeting_single_option_is_dropped(self):
        answers = ["3", "", "4", "議題", "1", "", "y", "案1", "", "", "1", "1"]
        wiz, said = wizard(answers, self.folder)
        self.assertEqual(wiz.build(), ["meeting", "4", "--repo", "owner/repo", "--topic", "議題", "--mode", "balanced"])
        self.assertTrue(any("2個以上" in line for line in said))

    def test_review_plan_and_publish(self):
        wiz, said = wizard(["4", "", "3", "1"], self.folder)
        self.assertEqual(wiz.build(), ["review", "3", "--repo", "owner/repo"])
        self.assertFalse(any("誰にレビュー" in line for line in said))
        wiz, _ = wizard(["4", "", "3", "3", "1", "y"], self.folder)
        with patch("murel.review.lineup.read_lineup", return_value=WIZARD_LINEUP):
            self.assertEqual(wiz.build(), ["review", "3", "--repo", "owner/repo", "--employee", "0003", "--publish"])

    def test_invalid_answers_are_asked_again(self):
        wiz, said = wizard(["9", "あ", "６"], self.folder)
        self.assertEqual(wiz.build(), ["usage"])
        self.assertEqual(sum("番号で答えて" in line for line in said), 2)

    def test_review_plan_command_is_accepted_by_cli(self):
        wiz, _ = wizard(["4", "", "3", "1"], self.folder)
        cli.translate("review", wiz.build()[1:])
        wiz, _ = wizard(["4", "", "3", "2", "2", "y"], self.folder)
        self.assertIn("--employee", cli.translate("review", wiz.build()[1:]))

    def test_sumire_is_last_and_shows_order_note(self):
        wiz, said = wizard(["4", "", "3", "2", "8", "y"], self.folder)
        self.assertIn("0001", wiz.build())
        self.assertTrue(any("ほかの担当のレビューのあとに実行" in line for line in said))

    def test_q_and_eof_cancel(self):
        for answers in (["q"], ["1", "q"], []):
            wiz, _ = wizard(answers, self.folder)
            self.assertIsNone(wiz.build())

    def test_bad_repo_and_pr_are_asked_again(self):
        wiz, _ = wizard(["4", "bad", "o/r", "x", "5", "1"], self.folder, repo=None)
        self.assertEqual(wiz.build(), ["review", "5", "--repo", "o/r"])

    def test_file_slug_and_unused_path(self):
        self.assertEqual(file_slug("  a b/c?  "), "a-bc")
        self.assertEqual(file_slug("///"), "議題")
        (self.folder / "x.json").write_text("")
        self.assertEqual(unused_path(self.folder, "x", ".json").name, "x-2.json")


class CliEntryTests(unittest.TestCase):
    def test_no_arguments_on_terminal_starts_wizard(self):
        with patch.object(cli.sys.stdin, "isatty", return_value=True), \
                patch.object(cli.sys.stdout, "isatty", return_value=True), \
                patch.object(cli, "interactive_main", return_value=0) as start:
            self.assertEqual(cli.main([]), 0)
            start.assert_called_once()

    def test_wizard_result_is_run_through_normal_cli(self):
        class FixedWizard:
            def __init__(self, argv):
                self.argv = argv

            def build(self):
                return self.argv

        with tempfile.TemporaryDirectory() as tmp, patch.object(cli.subprocess, "run") as run:
            run.return_value.returncode = 0
            out = Path(tmp) / "new" / "a.json"
            self.assertEqual(cli.interactive_main(FixedWizard(["diverge", "--topic", "t", "--out", str(out), "--execute"])), 0)
            self.assertTrue(out.parent.is_dir())
            self.assertEqual(run.call_args.args[0][-6:], ["diverge", "--topic", "t", "--out", str(out), "--execute"])
            run.reset_mock()
            self.assertEqual(cli.interactive_main(FixedWizard(None)), 0)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
