import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from murel.employees.registry import select_employee
from murel.planning import meeting_github
from murel.review import ai, argue, lineup, skip

PATCH = "@@ -0,0 +1 @@\n+x"
CODE = {"filename": "Editor/Window.cs", "patch": PATCH}
DLL = {"filename": "Plugins/Core.dll", "changes": 0}


def name_list(file_list):
    return [file["filename"] for file in file_list]


class SplitFileListTests(unittest.TestCase):
    def test_binary_and_generated_files_are_skipped_with_the_reason(self):
        read_list, note_list = skip.split_file_list([
            CODE, DLL, {"filename": "Plugins/Core.xml", "patch": PATCH},
            {"filename": "Assets/Main.unity", "patch": PATCH}, {"filename": "Editor/Window.cs.meta", "patch": PATCH}])
        self.assertEqual(name_list(read_list), ["Editor/Window.cs"])
        self.assertEqual(note_list, [
            f"{skip.UNREADABLE} 1 件: Plugins/Core.dll",
            f"{skip.GENERATED} 3 件: Plugins/Core.xml, Assets/Main.unity, Editor/Window.cs.meta"])

    def test_xml_without_a_dll_of_the_same_name_is_read(self):
        manifest = {"filename": "Assets/Plugins/Android/AndroidManifest.xml", "patch": PATCH}
        self.assertEqual(skip.split_file_list([manifest, DLL])[0], [manifest])

    def test_too_large_diff_is_told_apart_from_binary(self):
        _, note_list = skip.split_file_list([CODE, {"filename": "big.cs", "changes": 9000}])
        self.assertEqual(note_list, [f"{skip.TOO_LARGE} 1 件: big.cs"])

    def test_long_list_is_shortened(self):
        meta_list = [{"filename": f"{index}.meta", "patch": PATCH} for index in range(skip.MAX_LISTED_FILES + 2)]
        note, = skip.split_file_list(meta_list)[1]
        self.assertIn("12 件", note)
        self.assertTrue(note.endswith("9.meta ほか 2 件"))

    def test_control_characters_in_a_file_name_become_visible(self):
        note, = skip.split_file_list([{"filename": "a\x1b[31m\n偽の表示.png"}])[1]
        self.assertTrue(note.endswith(r"a\x1b[31m\n偽の表示.png"), note)

    def test_invalid_config_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "skip.json"
            for data in ([], {}, {"generated_pattern_list": "*.meta"}, {"generated_pattern_list": [""]}):
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.subTest(data=data), self.assertRaisesRegex(ValueError, "review_skip.json"):
                    skip.read_generated_pattern_list(path)


class SkippedFileUseTests(unittest.TestCase):
    def test_review_continues_and_ai_is_told_what_was_skipped(self):
        payload = ai.build_request([CODE, DLL])
        context = json.loads(payload["input"])
        self.assertEqual([diff["path"] for diff in context["diffs"]], ["Editor/Window.cs"])
        self.assertIn("Plugins/Core.dll", context["skipped_file_list"][0])
        self.assertIn(ai.OMITTED_GUIDANCE, payload["instructions"])

    def test_review_without_skipped_files_is_unchanged(self):
        payload = ai.build_request([CODE])
        self.assertNotIn("skipped_file_list", json.loads(payload["input"]))
        self.assertNotIn(ai.OMITTED_GUIDANCE, payload["instructions"])

    def test_review_stops_when_nothing_can_be_read(self):
        warning_list = lineup.input_warnings([DLL], [], None, [("0003", None)])
        self.assertEqual(warning_list, ["WARNING: すず（0003）は、止まります（レビューできる差分がありません）"])

    def test_argue_does_not_send_skipped_files(self):
        payload = argue.build_request(select_employee("0003"), [], [CODE, DLL], False)
        self.assertEqual([diff["path"] for diff in json.loads(payload["input"])["diffs"]], ["Editor/Window.cs"])

    def load_context(self, file_list):
        pr = {"state": "open", "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}, "changed_files": len(file_list)}
        with (patch.object(meeting_github, "github_get", side_effect=[pr, file_list]),
              patch.object(meeting_github, "read_guidelines", return_value=[]),
              patch.object(meeting_github, "check_pr"), contextlib.redirect_stderr(io.StringIO()) as error):
            return meeting_github.load_context("o/r", 1, "fake", "a" * 40, "b" * 40), error.getvalue()

    def test_meeting_continues_and_shows_what_was_skipped(self):
        context, shown = self.load_context([CODE, DLL])
        self.assertEqual([diff["path"] for diff in context["diffs"]], ["Editor/Window.cs"])
        self.assertIn("Plugins/Core.dll", context["skipped_file_list"][0])
        self.assertIn("読ませないファイル：", shown)

    def test_meeting_stops_when_nothing_can_be_read(self):
        with self.assertRaisesRegex(ValueError, "会議で読める差分がありません"):
            self.load_context([DLL])


if __name__ == "__main__":
    unittest.main()
