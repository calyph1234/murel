import io
import json
import tarfile
import unittest
import urllib.error
from unittest.mock import MagicMock, patch

from murel.employees.registry import select_employee
from murel.integrations import github_archive
from murel.lint import MemorySource
from murel.review import ai, material
from murel.review.fact import long_function

SHA = "a" * 40


def make_archive(entry_list):
    """entry_list：(名前, 中身 bytes) か (名前, None, リンク先)。先頭のフォルダは GitHub と同じく付ける。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for entry in entry_list:
            info = tarfile.TarInfo(entry[0] if entry[0].startswith(("/", "..")) else f"owner-repo-{SHA[:7]}/{entry[0]}")
            if entry[1] is None:
                info.type, info.linkname = tarfile.SYMTYPE, entry[2]
                archive.addfile(info)
            else:
                info.size = len(entry[1])
                archive.addfile(info, io.BytesIO(entry[1]))
    return buffer.getvalue()


class ArchiveTests(unittest.TestCase):
    def test_only_regular_code_files_inside_the_repository_are_read(self):
        data = make_archive([("a.py", b"x = 1\n"), ("pkg/b.py", "# 日本語\n".encode()), ("README.md", b"# r"),
                             ("lint_rules.json", b"{}"), ("link.py", None, "/home/secret.py"),
                             ("pkg/../../evil.py", b"bad"), ("/abs.py", b"bad"), ("bin.py", b"\xff\xfe"),
                             ("big.py", b"#" * (github_archive.MAX_FILE_BYTES + 1))])
        self.assertEqual(github_archive.read_text_files(data, material.is_readable),
                         {"a.py": "x = 1\n", "pkg/b.py": "# 日本語\n", "lint_rules.json": "{}"})

    def test_archive_that_expands_too_much_is_refused(self):
        data = make_archive([("skipped.bin", b"0" * 3000), ("a.py", b"x = 1\n")])
        with patch.object(github_archive, "MAX_EXPANDED_BYTES", 2000):
            with self.assertRaisesRegex(ValueError, "ほどくと大きすぎます"):
                github_archive.read_text_files(data, material.is_readable)

    def test_token_is_not_sent_to_the_redirected_place(self):
        redirect = urllib.error.HTTPError("u", 302, "Found", {"Location": "https://codeload.github.com/x.tar.gz"}, None)
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"data"
        opener = MagicMock()
        opener.open.side_effect = [redirect, response]
        with patch.object(github_archive.urllib.request, "build_opener", return_value=opener):
            self.assertEqual(github_archive.download("owner/repo", SHA, "secret-token"), b"data")
        first, redirected = [call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(first.get_header("Authorization"), "Bearer secret-token")
        self.assertEqual(redirected.full_url, "https://codeload.github.com/x.tar.gz")
        self.assertIsNone(redirected.get_header("Authorization"))

    def test_second_redirect_is_not_followed(self):
        first = urllib.error.HTTPError("u", 302, "Found", {"Location": "https://codeload.github.com/x.tar.gz"}, None)
        second = urllib.error.HTTPError("u", 302, "Found", {"Location": "https://example.com/y"}, None)
        opener = MagicMock()
        opener.open.side_effect = [first, second]
        with patch.object(github_archive.urllib.request, "build_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "さらに転送"):
                github_archive.download("owner/repo", SHA, "secret-token")
        self.assertEqual(opener.open.call_count, 2)
        self.assertIsNone(opener.open.call_args.args[0].get_header("Authorization"))

    def test_unexpected_redirect_is_refused(self):
        redirect = urllib.error.HTTPError("u", 302, "Found", {"Location": "https://example.com/x.tar.gz"}, None)
        opener = MagicMock()
        opener.open.side_effect = redirect
        with patch.object(github_archive.urllib.request, "build_opener", return_value=opener):
            with self.assertRaisesRegex(ValueError, "転送先が想定外"):
                github_archive.download("owner/repo", SHA, "secret-token")
        self.assertEqual(opener.open.call_count, 1)

    def test_bad_repository_or_commit_is_refused(self):
        with self.assertRaises(ValueError):
            github_archive.download("owner/repo/../x", SHA, "t")
        with self.assertRaises(ValueError):
            github_archive.download("owner/repo", "HEAD", "t")


SOURCE = {
    "pkg/__init__.py": "",
    "pkg/helper.py": "def assist(value):\n    return value\n",
    "pkg/core.py": "from pkg.helper import assist\n\n\ndef run(item):\n    \"\"\"動かす。\"\"\"\n    return assist(item)\n",
    "pkg/user.py": "from pkg import core\n\ncore.run()\n",
    "pkg/other.py": "from pkg.helper import assist\n\nassist()\n",
    "tests/test_core.py": "from pkg.core import run\n",
}


class MaterialTests(unittest.TestCase):
    def test_signatures_cover_changed_used_and_users_but_not_tests(self):
        result = material.build(MemorySource(SOURCE), dict.fromkeys(["pkg/core.py", "README.md", "tests/test_core.py"], set()))
        self.assertEqual([(item["path"], item["relation"]) for item in result["signatures"]],
                         [("pkg/core.py", "changed"), ("pkg/helper.py", "uses"), ("pkg/user.py", "used_by")])
        self.assertIn("def run(item): ...  # 動かす。", result["signatures"][0]["stub"])
        # まわりのファイル（user.py）の食い違いだけを渡し、関係のない other.py の分は渡さない。
        self.assertEqual([(item["path"], item["kind"]) for item in result["lint_findings"]],
                         [("pkg/user.py", "引数が合わない")])
        self.assertEqual(material.describe(result), "指摘 1 件、目次 3 ファイル（変更 1・使っている先 1・使っている側 1）")

    def test_lint_result_of_a_changed_unreadable_file_is_passed(self):
        result = material.build(MemorySource({**SOURCE, "pkg/broken.py": "def broken(:\n"}), {"pkg/broken.py": {1}})
        self.assertEqual(result["signatures"], [])
        self.assertEqual([(item["path"], item["kind"]) for item in result["lint_findings"]],
                         [("pkg/broken.py", "読めないファイル")])

    def test_changed_files_findings_are_kept_within_the_limit(self):
        # 名前の順では、使っている側（aa.py）の結果が、変更したファイル（zz.py）より前に来る。
        source = dict(SOURCE, **{"pkg/aa.py": "from pkg import zz\n\n" + "zz.go()\n" * 3,
                                 "pkg/zz.py": "from pkg.helper import assist\n\n\ndef go(item):\n    return assist()\n"})
        with patch.object(material, "MAX_LINT_FINDINGS", 1):
            result = material.build(MemorySource(source), {"pkg/zz.py": set()})
        self.assertEqual([item["path"] for item in result["lint_findings"]], ["pkg/zz.py"])

    def test_broken_compressed_data_keeps_the_review_going(self):
        with (patch.object(material.github_archive, "download", return_value=b"x"),
              patch.object(material.github_archive, "read_text_files", side_effect=__import__("zlib").error("bad")),
              patch("sys.stderr", new_callable=io.StringIO) as err):
            self.assertIsNone(material.fetch("owner/repo", SHA, [{"filename": "pkg/core.py"}], "t"))
        self.assertIn("渡せませんでした（bad）", err.getvalue())

    def test_no_material_without_code_changes(self):
        self.assertIsNone(material.build(MemorySource(SOURCE), dict.fromkeys(["README.md", "tests/test_core.py"], set())))

    def test_fetch_counts_long_functions_with_the_lines_of_the_patch(self):
        text = "def run():\n" + "    pass\n" * 59
        with (patch.object(material.github_archive, "download", return_value=make_archive([("a.py", text.encode())])),
              patch("sys.stderr", new_callable=io.StringIO)):
            result = material.fetch("owner/repo", SHA, [{"filename": "a.py", "patch": "@@ -4 +5 @@\n+    pass"}], "t")
        self.assertEqual(result["facts"]["long_function"],
                         [{"path": "a.py", "name": "run", "line_count": 60, "first_added_line": 5,
                           "source": text.rstrip("\n")}])

    def test_fetch_failure_keeps_the_review_going(self):
        with (patch.object(material.github_archive, "download", side_effect=OSError("つながらない")),
              patch("sys.stderr", new_callable=io.StringIO) as err):
            self.assertIsNone(material.fetch("owner/repo", SHA, [{"filename": "pkg/core.py"}], "t"))
        self.assertIn("渡せませんでした（つながらない）。差分だけでレビューします", err.getvalue())

    def test_fetch_reads_the_archive_once(self):
        data = make_archive([(path, text.encode()) for path, text in SOURCE.items()])
        with (patch.object(material.github_archive, "download", return_value=data) as download,
              patch("sys.stderr", new_callable=io.StringIO) as err):
            result = material.fetch("owner/repo", SHA, [{"filename": "pkg/core.py"}], "t")
        download.assert_called_once_with("owner/repo", SHA, "t")
        self.assertEqual(len(result["signatures"]), 3)
        self.assertIn("機械のチェック: 指摘 1 件", err.getvalue())


LONG_FUNCTION = {"path": "pkg/core.py", "name": "run", "line_count": 60, "first_added_line": 5,
                 "source": "def run(): ..."}


class RequestTests(unittest.TestCase):
    file_list = [{"filename": "pkg/core.py", "patch": "@@ -0,0 +1 @@\n+x = 1"}]

    def material(self, used_by_size=10):
        return {"lint_findings": [{"path": "pkg/user.py", "line": 3, "kind": "引数が合わない", "message": "m"}],
                "signatures": [{"path": "pkg/core.py", "relation": "changed", "stub": "def run(item): ..."},
                               {"path": "pkg/helper.py", "relation": "uses", "stub": "def assist(value): ..."},
                               {"path": "pkg/user.py", "relation": "used_by", "stub": "#" * used_by_size}],
                "facts": {"long_function": [LONG_FUNCTION]}}

    def test_material_and_guidance_are_passed(self):
        payload, note_list = ai.compose_request(self.file_list, material=self.material())
        context = json.loads(payload["input"])
        self.assertEqual(context["lint_findings"][0]["path"], "pkg/user.py")
        self.assertEqual(len(context["signatures"]), 3)
        self.assertIn(ai.MATERIAL_GUIDANCE, payload["instructions"])
        self.assertEqual(note_list, [])

    def test_facts_are_passed_only_to_the_reviewers_who_have_them(self):
        for employee_id, has_fact in (("0015", True), ("0004", False)):
            with self.subTest(employee_id=employee_id):
                payload, _ = ai.compose_request(self.file_list, employee=select_employee(employee_id),
                                                material=self.material())
                self.assertEqual(json.loads(payload["input"]).get("facts"),
                                 {"long_function": [LONG_FUNCTION]} if has_fact else None)
                self.assertEqual(long_function.GUIDANCE in payload["instructions"], has_fact)
        # コードを取れなかったときは、指示も付けない。
        payload, _ = ai.compose_request(self.file_list, employee=select_employee("0015"))
        self.assertNotIn(long_function.GUIDANCE, payload["instructions"])

    def test_facts_are_dropped_with_their_guidance_when_too_large(self):
        material = self.material()
        material["facts"]["long_function"] = [dict(LONG_FUNCTION, source="#" * ai.MAX_REVIEW_INPUT_BYTES)]
        payload, note_list = ai.compose_request(self.file_list, employee=select_employee("0015"), material=material)
        self.assertNotIn("facts", json.loads(payload["input"]))
        self.assertNotIn(long_function.GUIDANCE, payload["instructions"])
        self.assertEqual(note_list[-1], "担当に渡す事実（長い関数の中身など）を省きます")
        self.assertEqual(len(json.loads(payload["input"])["diffs"]), 1)

    def test_without_material_nothing_is_added(self):
        payload, _ = ai.compose_request(self.file_list)
        self.assertNotIn("signatures", json.loads(payload["input"]))
        self.assertNotIn(ai.MATERIAL_GUIDANCE, payload["instructions"])

    def test_users_signatures_are_dropped_first_when_too_large(self):
        payload, note_list = ai.compose_request(self.file_list,
                                                material=self.material(ai.MAX_REVIEW_INPUT_BYTES))
        context = json.loads(payload["input"])
        self.assertEqual([item["relation"] for item in context["signatures"]], ["changed", "uses"])
        self.assertEqual(note_list, ["関数の目次（使っている側）1 件を省きます"])
        self.assertEqual(len(context["diffs"]), 1)


if __name__ == "__main__":
    unittest.main()
