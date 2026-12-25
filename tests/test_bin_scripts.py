import os
import pathlib
import shlex
import subprocess
import tempfile
import unittest

from murel.paths import PROJECT_ROOT

# 専用のユーザーに切り替わる代わりに、ホームだけを替えて、残りのコマンドをそのまま動かす。
FAKE_SUDO = """#!/bin/sh
# FAIL_FROM 回目からは、認証に失敗したことにする（後片付けの sudo -n は、FAIL_CLEANUP のときだけ失敗）。
count=$(($(cat "$STAFF_HOME/../count" 2>/dev/null || echo 0) + 1))
echo "$count" > "$STAFF_HOME/../count"
if [ "$count" -ge "${FAIL_FROM:-99}" ] && { [ "$1" != -n ] || [ -n "${FAIL_CLEANUP:-}" ]; }; then exit 1; fi
while [ $# -gt 0 ]; do
    case "$1" in
        -u) shift 2 ;;
        -*) shift ;;
        *) break ;;
    esac
done
HOME="$STAFF_HOME" exec "$@"
"""
FAKE_MUREL = """#!/bin/sh
echo "$@"
git -C "$3" log --format=%s
exit "${FAKE_CODE:-0}"
"""


class StaffScriptTests(unittest.TestCase):
    """専用のユーザーのフォルダに、前からあるものを消さないことを、一時フォルダの中で確かめる。"""

    def setUp(self):
        root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.staff_home, self.repo = root / "staff home", root / "repo"
        self.write(root / "bin/sudo", FAKE_SUDO)
        self.write(self.staff_home / "work/murel/bin/murel", FAKE_MUREL)
        # 前の版が使っていた名前のフォルダに、別の用途のファイルがある状態にする。
        self.kept_list = [self.staff_home / name / "大事なファイル" for name in ("local-review", "template-trial")]
        for path in self.kept_list:
            self.write(path, "消さない")
        self.env = {**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "STAFF_HOME": str(self.staff_home),
                    "GIT_CONFIG_GLOBAL": "/dev/null"}
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "最初")
        self.git("checkout", "-q", "-b", "work")
        self.git("commit", "-q", "--allow-empty", "-m", "変更")

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                       cwd=self.repo, env=self.env, check=True)

    def run_script(self, name, *args, **env):
        return subprocess.run([PROJECT_ROOT / "bin" / name, *args], cwd=self.repo, env={**self.env, **env},
                              capture_output=True, text=True, check=False)

    def created(self):
        return sorted(path.name for path in self.staff_home.iterdir()
                      if path.name not in ("work", "local-review", "template-trial"))

    def assert_kept(self):
        for path in self.kept_list:
            self.assertEqual(path.read_text(encoding="utf-8"), "消さない")

    def test_local_review_removes_only_its_own_folder(self):
        for code in (0, 3):
            with self.subTest(code=code):
                result = self.run_script("local-review", "--execute", FAKE_CODE=str(code))
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn("lineup --local", result.stdout)
                self.assertIn("--execute", result.stdout)
                self.assertIn("変更", result.stdout)
                self.assertEqual(self.created(), [])
                self.assert_kept()

    def test_local_review_cleans_up_when_the_copy_fails(self):
        self.write(self.staff_home.parent / "bin/git",
                   '#!/bin/sh\n[ "$1" = clone ] && exit 9\nexec /usr/bin/env PATH="${PATH#*:}" git "$@"\n')
        result = self.run_script("local-review")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("lineup", result.stdout)
        self.assertEqual(self.created(), [])
        self.assert_kept()

    def test_local_review_when_the_second_sudo_fails(self):
        result = self.run_script("local-review", FAIL_FROM="2")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("lineup", result.stdout)
        self.assertEqual(self.created(), [])
        self.assertNotIn("WARNING", result.stderr)
        self.assert_kept()

    def test_local_review_tells_how_to_clean_up_when_it_cannot(self):
        result = self.run_script("local-review", FAIL_FROM="2", FAIL_CLEANUP="1")
        self.assertEqual(result.returncode, 1)
        (name,) = self.created()
        self.assertIn(f"rm -rf -- '{self.staff_home / name}'", result.stderr)

    def test_send_templates_uses_a_new_folder_each_time(self):
        for _ in range(2):
            result = self.run_script("send-templates")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.created()), 2)
        for name in self.created():
            self.assertTrue((self.staff_home / name / "inspect/common.md").is_file())
        # 表示した削除のコマンドは、パスに空白があっても、その回のフォルダだけを消す。
        command = shlex.split(result.stdout.splitlines()[-1])
        self.assertEqual(command[:-1], ["sudo", "-u", "murel-staff", "rm", "-rf", "--"])
        self.assertIn(pathlib.Path(command[-1]).name, self.created())
        self.assertEqual(pathlib.Path(command[-1]).parent, self.staff_home)
        self.assert_kept()


if __name__ == "__main__":
    unittest.main()
