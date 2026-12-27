import io
import json
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from murel import cli, templates
from murel.employees.casting import read_casting
from murel.employees.registry import select_employee
from murel.review import inspection
from tests.test_cli_interactive import WIZARD_LINEUP, wizard


# 対話式の点検のメニューを試す配役。本物の casting.json を替えても、番号の答えがずれないように固定する。
WIZARD_CASTING = {"inspect": {"refactoring": "0013", "architecture": "0014", "default_opponent": "0014", "judge": "0001"}}


def role(name):
    """配役（config/casting.json）で、その役の社員。担当を替えてもテストが通るよう、ID を直接書かない。"""
    return select_employee(read_casting()["inspect"][name])


def response(data):
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(data, ensure_ascii=False)}]}]}


def result(read_files=(), findings=(), withdrawn=()):
    return {"summary": "まとめ", "findings": list(findings), "read_files": list(read_files), "no_change_reason": "",
            "withdrawn": list(withdrawn)}


FINDING = {"title": "互換入口を削る", "kind": "delete", "files": ["review_meeting.py"], "problem": "転送だけ",
           "proposal": "削除", "benefit": "入口が減る", "loss": "旧コマンド", "effort": "small",
           "confidence": "low", "status": "checked", "evidence": "review_meeting.py を読んだ", "unverified": "",
           "purpose": "旧コマンドの入口", "usage_found": "murel/cli.py"}


def inspection_templates():
    return sorted((templates.TEMPLATE_DIR / "inspect").glob("*.md"))


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "pkg").mkdir()
        (self.root / "pkg/__init__.py").write_text("")
        (self.root / "pkg/a.py").write_text("from pkg import b\n\ndef run():\n" + "    x = 1\n" * 70)
        (self.root / "pkg/b.py").write_text("SETTINGS = 'rules.json'\n")
        (self.root / "rules.json").write_text("{}")
        (self.root / "README.md").write_text("# 説明\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "init"], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_digest_collects_structure_without_ai(self):
        digest = inspection.build_digest(self.root)
        self.assertEqual(digest["python_dependencies"]["pkg/a.py"], ["pkg/b.py"])
        self.assertEqual(digest["config_readers"]["rules.json"], ["pkg/b.py"])
        self.assertTrue(any("pkg/a.py:run" in item for item in digest["long_functions"]))
        self.assertEqual(digest["commits"], 1)
        self.assertIn("README.md", digest["docs"])

    def test_digest_collects_cycles_and_impact(self):
        (self.root / "pkg/b.py").write_text("def later():\n    from . import a\n")  # コミットしていない変更も見る
        (self.root / "tests").mkdir()
        (self.root / "tests/test_a.py").write_text("from pkg import a\n")
        subprocess.run(["git", "-C", str(self.root), "add", "tests"], check=True)
        digest = inspection.build_digest(self.root)
        self.assertEqual(digest["dependency_fact"], {
            "edge_count": 2, "cycle_count": 1, "cycles": ["pkg/a.py → pkg/b.py → pkg/a.py"],
            "impact": [{"path": "pkg/a.py", "direct": 1, "total": 1}, {"path": "pkg/b.py", "direct": 1, "total": 1}]})
        text = inspection.dependency_text(digest)
        self.assertIn("循環 1件", text)
        self.assertIn("pkg/a.py → pkg/b.py → pkg/a.py", text)

    def test_digest_finds_configs_in_config_folder(self):
        # 設定ファイルは config/ にも置ける。読んでいるコードは、ファイル名で探す。
        (self.root / "config").mkdir()
        (self.root / "config/limits.json").write_text("{}")
        (self.root / "pkg/c.py").write_text("LIMITS = CONFIG_DIR / 'limits.json'\n")
        (self.root / "docs").mkdir()
        (self.root / "docs/sample.json").write_text("{}")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "config"], check=True)
        digest = inspection.build_digest(self.root)
        self.assertEqual(digest["config_readers"]["config/limits.json"], ["pkg/c.py"])
        self.assertNotIn("docs/sample.json", digest["config_readers"])

    def test_shrink_keeps_digest_under_limit(self):
        digest = {"files": {f"f{i}.py": i for i in range(5000)}, "docs": {}, "python_dependencies": {},
                  "long_functions": []}
        shrunk = inspection.shrink(digest)
        self.assertLessEqual(len(json.dumps(shrunk, ensure_ascii=False).encode()), inspection.MAX_DIGEST_BYTES)
        self.assertIn("files", shrunk["truncated"])

    def test_two_passes_and_only_tracked_files_are_read(self):
        calls = []

        def ask(payload, employee_id):
            calls.append(json.loads(payload["input"]))
            if len(calls) == 1:
                return response(result(read_files=["pkg/b.py", "../secret.txt", "untracked.py"]))
            return response(result(findings=[FINDING]))

        employee = role("refactoring")
        final, files_read = inspection.inspect(self.root, employee, inspection.build_digest(self.root), ask=ask)
        self.assertEqual(list(files_read), ["pkg/b.py"])
        self.assertEqual(list(calls[1]["files_read"]), ["pkg/b.py"])
        self.assertEqual(final["findings"][0]["title"], "互換入口を削る")

    def test_large_files_are_cut_to_fit_input_limit(self):
        for name in ("pkg/a.py", "pkg/b.py", "README.md", "rules.json", "pkg/__init__.py"):
            (self.root / name).write_text('"\n' * 20_000)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qam", "big"], check=True)
        payloads = []

        def ask(payload, employee_id):
            payloads.append(payload)
            if len(payloads) == 1:
                return response(result(read_files=["pkg/a.py", "pkg/b.py", "README.md", "rules.json", "pkg/__init__.py"]))
            return response(result())

        inspection.inspect(self.root, role("architecture"), inspection.build_digest(self.root), ask=ask)
        self.assertEqual(len(payloads), 2)
        self.assertLessEqual(len(payloads[1]["input"].encode("utf-8")), inspection.MAX_INPUT_BYTES)

    def test_single_pass_when_no_files_requested(self):
        calls = []

        def ask(payload, employee_id):
            calls.append(payload)
            return response(result())

        inspection.inspect(self.root, role("architecture"), inspection.build_digest(self.root), ask=ask)
        self.assertEqual(len(calls), 1)

    def test_role_instructions_differ_and_hunt_actively(self):
        digest = inspection.build_digest(self.root)
        azuki = inspection.build_request(role("refactoring"), digest)["instructions"]
        kinako = inspection.build_request(role("architecture"), digest)["instructions"]
        self.assertIn("積極的に探して", azuki)
        self.assertIn("削る", azuki)
        self.assertIn("依存関係", kinako)
        self.assertNotEqual(azuki, kinako)

    def test_first_pass_asks_for_three_candidates_and_code_first(self):
        digest = inspection.build_digest(self.root)
        first = inspection.build_request(role("refactoring"), digest)["instructions"]
        self.assertIn("最低3件", first)
        self.assertIn("コード（.py など）を資料（.md など）より優先", first)
        second = inspection.build_request(role("refactoring"), digest, {}, result())["instructions"]
        self.assertNotIn("最低3件", second)

    def test_duplicates_are_found_without_ai(self):
        body = "".join(f"    total += {i}\n" for i in range(6))
        (self.root / "pkg/c.py").write_text(
            "LABEL = '同じ長い文字列がここにあります'\n\ndef first(total):\n" + body + "    return total\n")
        (self.root / "pkg/d.py").write_text(
            "LABEL = '同じ長い文字列がここにあります'\n\ndef second(value):\n" + body.replace("total", "value")
            + "    return value\n\ndef first():\n    return 1\n")
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        duplicates = inspection.build_digest(self.root)["duplicates"]
        self.assertTrue(any("pkg/c.py:first" in line and "pkg/d.py:second" in line
                            for line in duplicates["similar_functions"]))
        self.assertEqual(duplicates["same_name_functions"]["first"], ["pkg/c.py", "pkg/d.py"])
        self.assertEqual(duplicates["repeated_strings"][0]["files"], ["pkg/c.py", "pkg/d.py"])

    def test_azuki_is_told_to_cut_hard_and_report_withdrawn(self):
        digest = inspection.build_digest(self.root)
        azuki = inspection.build_request(role("refactoring"), digest)["instructions"]
        self.assertIn("削りすぎ", azuki)
        self.assertNotIn("最低5件", azuki)
        second = inspection.build_request(role("refactoring"), digest, {}, result())["instructions"]
        self.assertIn("withdrawn", second)
        kinako = inspection.build_request(role("architecture"), digest)["instructions"]
        self.assertNotIn("削りすぎ", kinako)

    def test_withdrawn_candidates_are_shown(self):
        data = result(findings=[FINDING], withdrawn=[{"title": "単語帳を消す", "reason": "read_words が読む"}])
        text = inspection.to_markdown(role("refactoring"), data, self.root, inspection.build_digest(self.root))
        self.assertIn("検討して取り下げた候補", text)
        self.assertIn("単語帳を消す：read_words が読む", text)
        self.assertIn("確度 低", text)

    def test_debate_rebuttal_then_reply(self):
        payloads = []

        def ask(payload, employee_id):
            payloads.append((payload, employee_id))
            if len(payloads) == 1:
                return response({"rebuttals": [{"title": FINDING["title"], "verdict": "keep",
                                                "argument": "cli.py が使う"}]})
            if len(payloads) == 2:
                return response({"replies": [{"title": FINDING["title"], "stance": "revise",
                                              "argument": "cli.py から直接起動に変える"}]})
            return response({"judgments": [{"title": FINDING["title"], "decision": "revise",
                                            "reason": "再反論の案なら壊れない"}]})

        azuki, kinako, sumire = role("refactoring"), role("architecture"), role("judge")
        data = result(findings=[FINDING])
        battle = inspection.debate(self.root, azuki, kinako, inspection.build_digest(self.root), data,
                                   {"pkg/b.py": "x"}, judge=sumire, ask=ask)
        self.assertEqual([employee_id for _, employee_id in payloads], [kinako["id"], azuki["id"], sumire["id"]])
        self.assertIn("files_read", json.loads(payloads[0][0]["input"]))
        self.assertIn("rebuttals", json.loads(payloads[1][0]["input"]))
        self.assertIn("replies", json.loads(payloads[2][0]["input"]))
        text = inspection.debate_markdown(azuki, kinako, data, battle, sumire)
        self.assertIn(f"{kinako['name']}の反論（残すべき）: cli.py が使う", text)
        self.assertIn(f"{azuki['name']}の再反論（案を変える）", text)
        self.assertIn(f"{sumire['name']}の判定（変えた案・条件付きで採る）: 再反論の案なら壊れない", text)
        self.assertIn("最終判断（人間）", text)

    def test_debate_is_fierce(self):
        azuki = inspection.build_request(role("refactoring"), inspection.build_digest(self.root))["instructions"]
        self.assertIn("予防線や条件を付けず", azuki)
        kinako = inspection.build_debate_request("rebuttal", role("architecture"), {})["instructions"]
        self.assertIn("安易に同意しないでください", kinako)
        self.assertNotIn("半数", kinako)

    def test_debate_checks_premises_first(self):
        kinako = inspection.build_debate_request("rebuttal", role("architecture"), {})["instructions"]
        self.assertIn("前提", kinako)
        self.assertIn("作る側や使う側がほかにないか", kinako)
        sumire = inspection.build_debate_request("judge", role("judge"), {})["instructions"]
        self.assertIn("確かめられていない前提に基づく提案は、adopt にしない", sumire)

    def test_no_debate_without_proposals(self):
        self.assertIsNone(inspection.debate(self.root, role("refactoring"), select_employee("0003"),
                                            inspection.build_digest(self.root), result(), {},
                                            ask=lambda *_: self.fail("AIを呼んではいけない")))

    def test_debate_defaults_to_default_opponent(self):
        opponent = role("default_opponent")
        with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            inspection.main(["--path", str(self.root), "--employee", role("refactoring")["id"], "--debate"])
        self.assertIn(f"vs {opponent['name']}", out.getvalue())

    def test_roles_come_from_casting(self):
        # 役の担当を casting.json から引く。既定の反論役を替えると、--debate の相手も替わる。
        casting = {"inspect": {"refactoring": "0013", "architecture": "0014", "default_opponent": "0003", "judge": "0001"}}
        with unittest.mock.patch("murel.review.inspection.read_casting", return_value=casting), \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            inspection.main(["--path", str(self.root), "--employee", "0013", "--debate"])
        self.assertIn("対決: あずき（削る側） vs すず", out.getvalue())
        self.assertIn("すみれが判定し", out.getvalue())
        self.assertEqual(inspection.inspector_list(casting), ("0013", "0014"))
        self.assertEqual(inspection.role_template("0014", casting), "inspect/architecture")
        with self.assertRaises(ValueError):
            inspection.role_template("0003", casting)

    def test_help_names_come_from_casting(self):
        # --help の担当の名前と ID も配役から作る。担当を替えると説明も替わる。
        casting = {"inspect": {"refactoring": "0013", "architecture": "0014", "default_opponent": "0003", "judge": "0002"}}
        with unittest.mock.patch("murel.review.inspection.read_casting", return_value=casting), \
                unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out, self.assertRaises(SystemExit):
            inspection.main(["--help"])
        text = " ".join(out.getvalue().split())
        self.assertIn("設計点検（あずき・きなこ）", text)
        self.assertIn("しずくが判定する", text)
        self.assertIn("すず（0003）", text)
        self.assertNotIn("すみれ", text)

    def test_wizard_offers_kinako_first(self):
        with tempfile.TemporaryDirectory() as folder, \
                unittest.mock.patch("murel.interactive.read_casting", return_value=WIZARD_CASTING):
            wiz, _ = wizard(["5", "2", "1", "1"], Path(folder))
            self.assertEqual(wiz.build(), ["inspect", "--employee", "0013", "--debate", "0014"])

    def test_debate_requires_refactoring(self):
        refactoring, architecture = role("refactoring")["id"], role("architecture")["id"]
        for argv in (["--employee", architecture, "--debate", "0003"], ["--employee", refactoring, "--debate", refactoring]):
            with self.assertRaises(SystemExit), unittest.mock.patch("sys.stderr"):
                inspection.main(["--path", str(self.root), *argv])

    def test_usage_is_attached_before_debate(self):
        # 提案の前提（「旧表」など）を、AIなしで使用箇所から確かめられるようにする。
        (self.root / "pkg/gate.py").write_text(
            'def setup(db):\n    db.execute("CREATE TABLE IF NOT EXISTS local_reviews (id TEXT)")\n')
        (self.root / "pkg/store.py").write_text(
            'def move(db):\n    return db.execute("SELECT 1 FROM local_reviews").fetchone()\n')
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        finding = dict(FINDING, title="旧 `local_reviews` 表の分岐を削除", problem="旧表", proposal="削除",
                       files=["pkg/store.py"])
        data = inspection.attach_usage(self.root, result(findings=[finding]))
        usage = data["findings"][0]["usage"]
        self.assertEqual(usage["local_reviews"]["defined"], ["pkg/gate.py:2"])
        self.assertEqual(usage["local_reviews"]["used"], ["pkg/store.py"])
        self.assertIn("store.py", usage)
        text = inspection.to_markdown(role("refactoring"), data, self.root, inspection.build_digest(self.root))
        self.assertIn("local_reviews：定義・作成 pkg/gate.py:2／使用 pkg/store.py", text)
        self.assertEqual(inspection.usage_of(self.root, "nothing_like_this")["used"], [])

    def test_usage_wording_does_not_mislead(self):
        # 名前でない文字列は検索せず、その旨を書く。見つからないときも「なし」と断定しない。
        regex = inspection.usage_of(self.root, "[a-z]+/[a-z]+")
        self.assertFalse(regex["searched"])
        missing = inspection.usage_of(self.root, "nothing_like_this")
        text = "\n".join(inspection.usage_lines({"[a-z]+/[a-z]+": regex, "nothing_like_this": missing,
                                                  "Store.method_x": inspection.usage_of(self.root, "Store.method_x")}))
        self.assertIn("[a-z]+/[a-z]+：名前ではない文字列（記号や空白を含む）のため、検索していません", text)
        self.assertIn("nothing_like_this：定義・作成 見つからず／使用 見つからず", text)
        self.assertIn("「method_x」で検索", text)
        self.assertNotIn("なし", text)

    def test_debate_receives_usage(self):
        payloads = []

        def ask(payload, employee_id):
            payloads.append(json.loads(payload["input"]))
            if len(payloads) == 1:
                return response({"rebuttals": []})
            return response({"replies": []})

        finding = dict(FINDING, usage={"x": {"defined": [], "used": ["a.py"], "used_total": 1, "tests": 0}})
        inspection.debate(self.root, role("refactoring"), role("architecture"),
                          inspection.build_digest(self.root), result(findings=[finding]), {}, ask=ask)
        self.assertEqual(payloads[0]["proposals"][0]["usage"]["x"]["used"], ["a.py"])

    def commit_all(self):
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "more"], check=True)

    def test_delete_without_purpose_or_usage_becomes_unconfirmed(self):
        finding = inspection.classify(dict(FINDING, purpose="", usage_found=" "))
        self.assertEqual((finding["purpose"], finding["usage_found"]), ("未確認", "未確認"))
        self.assertEqual(finding["status"], "needs_check")
        # 確かめた事実がない、または未確認の点がある提案も、要確認になる。
        self.assertEqual(inspection.classify(dict(FINDING, evidence=""))["status"], "needs_check")
        self.assertEqual(inspection.classify(dict(FINDING, unverified="呼び出し元を見ていない"))["status"], "needs_check")
        self.assertEqual(inspection.classify(dict(FINDING))["status"], "checked")
        # 元の提案は書き換えない。
        original = dict(FINDING, purpose="")
        inspection.classify(original)
        self.assertEqual(original["purpose"], "")
        # 削除・統合以外は、用途と使用箇所が空でもよい。
        other = inspection.classify(dict(FINDING, kind="restructure", purpose="", usage_found=""))
        self.assertEqual((other["purpose"], other["status"]), ("", "checked"))

    def test_checked_and_unconfirmed_are_shown_apart(self):
        unconfirmed = dict(FINDING, title="単語帳を消す", status="needs_check", unverified="読む側を確かめていない")
        text = inspection.to_markdown(role("refactoring"), result(findings=[FINDING, unconfirmed]), self.root,
                                      inspection.build_digest(self.root))
        checked_part, unconfirmed_part = text.split("## 要確認の候補")
        self.assertIn("1. 互換入口を削る", checked_part)
        self.assertIn("2. 単語帳を消す", unconfirmed_part)
        self.assertIn("未確認の点: 読む側を確かめていない", unconfirmed_part)
        self.assertIn("確かめた事実: review_meeting.py を読んだ", checked_part)

    def test_tests_are_counted_with_method_and_other_languages_are_not_investigated(self):
        (self.root / "tests").mkdir()
        (self.root / "tests/test_a.py").write_text("def test_one():\n    pass\n\nasync def test_two():\n    pass\n")
        (self.root / "pkg/b_test.py").write_text("def test_three():\n    pass\n")
        (self.root / "web.ts").write_text("test('x', () => {})\n")
        self.commit_all()
        digest = inspection.build_digest(self.root)
        self.assertEqual(digest["tests"]["python_test_functions"], 3)
        self.assertEqual(digest["tests"]["not_counted"], [".ts（未調査）"])
        text = inspection.to_markdown(role("architecture"), result(), self.root, digest)
        self.assertIn("テスト: 3 件（Python：tests/ の下", text)
        self.assertIn("数えていない言語: .ts（未調査）", text)

    def test_tests_are_not_investigated_without_python(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "main.go").write_text("package main\n")
            (root / "README.md").write_text("# x\n")
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "commit", "-qm", "init"], check=True)
            digest = inspection.build_digest(root)
        self.assertEqual(digest["tests"]["python_test_functions"], "未調査（Python のファイルがない）")
        self.assertEqual(digest["tests"]["not_counted"], [".go（未調査）"])
        self.assertEqual(digest["dependency_fact"], inspection.NO_DEPENDENCY)
        self.assertIn("未調査", inspection.dependency_text(digest))
        self.assertNotIn("0 件", inspection.test_count_text(digest))

    def test_result_shows_read_and_omitted_files_and_scope(self):
        (self.root / "pkg/big.py").write_text("x = 1\n" * 5000)
        self.commit_all()
        calls = []

        def ask(payload, employee_id):
            calls.append(payload)
            if len(calls) == 1:
                return response(result(read_files=["pkg/big.py", "untracked.py", "pkg/a.py", "pkg/b.py",
                                                   "README.md", "rules.json", "pkg/__init__.py"]))
            return response(result(findings=[FINDING]))

        digest = inspection.build_digest(self.root)
        final, files_read = inspection.inspect(self.root, role("refactoring"), digest, ask=ask)
        reading = final["reading"]
        self.assertEqual(reading["skipped_reason"]["untracked.py"], "Git 管理のテキストファイルではないため")
        self.assertIn("読む上限（5件）を超えたため", reading["skipped_reason"]["pkg/__init__.py"])
        self.assertIn("pkg/big.py", reading["truncated_file_list"])
        text = inspection.to_markdown(role("refactoring"), final, self.root, digest)
        self.assertIn("読んだファイル: pkg/big.py（先頭", text)
        self.assertIn("読まなかったファイル: untracked.py（Git 管理のテキストファイルではないため）", text)
        self.assertIn("見たファイル: Git 管理のファイル（作業フォルダの中身）のうち", text)
        self.assertIn("コミット: " + digest["scope"]["commit"], text)

    def test_instructions_ask_to_separate_facts_and_fill_numbers(self):
        digest = inspection.build_digest(self.root)
        for employee_id in inspection.inspector_list():
            text = inspection.build_request(select_employee(employee_id), digest)["instructions"]
            self.assertIn("evidence には、実際に確かめた事実だけ", text)
            self.assertIn("「未確認」と書き", text)
            self.assertIn("最大10件", text)
            self.assertNotIn("{{", text)
            self.assertNotIn("---", text)

    def test_ai_text_with_braces_is_not_filled_again(self):
        # AI の書いた文に {{...}} があっても、変数として読み直さない（差し込みは1回だけ）。
        finding = dict(FINDING, problem="{{employee_name}} を表示する")
        data = dict(result(findings=[finding]), summary="{{date}} の点検")
        text = inspection.to_markdown(role("refactoring"), data, self.root, inspection.build_digest(self.root))
        self.assertIn("{{date}} の点検", text)
        self.assertIn("問題: {{employee_name}} を表示する", text)

    def test_edited_result_template_is_used(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for path in inspection_templates():
                target = directory / path.relative_to(templates.TEMPLATE_DIR)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            (directory / "inspect/result.md").write_text("担当 {{employee_name}} / {{summary}}\n", encoding="utf-8")
            with unittest.mock.patch.object(templates, "TEMPLATE_DIR", directory):
                text = inspection.to_markdown(role("refactoring"), result(), self.root,
                                              inspection.build_digest(self.root))
        self.assertEqual(text, f"担当 {role('refactoring')['name']} / まとめ\n")

    def test_template_mistake_stops_before_ai(self):
        self.addCleanup(setattr, templates, "active_directory", None)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for path in inspection_templates():
                target = directory / "inspect" / path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            (directory / "inspect/result.md").write_text("{{sumary}}\n", encoding="utf-8")
            with unittest.mock.patch.object(inspection, "inspect") as ask, \
                    unittest.mock.patch("sys.stdout", new_callable=io.StringIO), \
                    self.assertRaises(ValueError) as caught:
                inspection.main(["--path", str(self.root), "--execute", "--template-dir", folder,
                                 "--out-dir", folder])
        self.assertIn("{{sumary}}", str(caught.exception))
        ask.assert_not_called()

    def test_invalid_response_is_rejected(self):
        with self.assertRaises(ValueError):
            inspection.parse_response(response({"summary": "x"}))
        with self.assertRaises(ValueError):
            inspection.parse_response({"status": "incomplete"})

    def test_markdown_shows_no_change_reason(self):
        data = dict(result(), no_change_reason="今の規模なら十分簡潔")
        digest = inspection.build_digest(self.root)
        text = inspection.to_markdown(role("refactoring"), data, self.root, digest)
        self.assertIn("今の規模なら十分簡潔", text)
        text = inspection.to_markdown(role("refactoring"), result(findings=[FINDING]), self.root, digest)
        self.assertIn("失うもの: 旧コマンド", text)

    def test_saved_results_never_overwrite(self):
        # 保存先の規則は、対話式と共有の murel.paths.unused_path（名前.md → 名前-2.md）。
        first = inspection.unused_path(self.root, "結果", ".md")
        first.write_text("1")
        self.assertEqual(first.name, "結果.md")
        self.assertEqual(inspection.unused_path(self.root, "結果", ".md").name, "結果-2.md")

    def test_plan_is_free(self):
        with unittest.mock.patch.object(inspection, "inspect") as ask:
            self.assertEqual(inspection.main(["--path", str(self.root)]), 0)
            ask.assert_not_called()

    def test_plan_tells_that_uncommitted_changes_are_included(self):
        def plan():
            with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                inspection.main(["--path", str(self.root)])
            return out.getvalue()
        self.assertIn(inspection.SCOPE_NOTE, plan())
        self.assertNotIn("WARNING", plan())
        with (self.root / "README.md").open("a", encoding="utf-8") as output:
            output.write("書きかけ")
        self.assertIn("コミットしていない変更が 1 ファイル", plan())

    def test_new_employees_can_review(self):
        # 名簿の確認（配役とは別）。
        self.assertEqual(select_employee("0013")["name"], "あずき")
        self.assertEqual(select_employee("0014")["name"], "きなこ")


class InspectionEntryTests(unittest.TestCase):
    def test_cli_runs_module(self):
        command = cli.translate("inspect", ["--employee", "0013"])
        self.assertEqual(command[1:], ["-m", "murel.review.inspection", "--employee", "0013"])

    def test_wizard_builds_inspection(self):
        with tempfile.TemporaryDirectory() as folder, \
                unittest.mock.patch("murel.interactive.read_casting", return_value=WIZARD_CASTING), \
                unittest.mock.patch("murel.review.lineup.read_lineup", return_value=WIZARD_LINEUP):
            wiz, _ = wizard(["5", "2", "2", "2", "y"], Path(folder))
            self.assertEqual(wiz.build(), ["inspect", "--employee", "0013", "--execute"])
            # 送るものの説明は、実行の確認で断る前に出ている。
            wiz, said = wizard(["5", "2", "2", "2", "n"], Path(folder))
            self.assertIsNone(wiz.build())
            self.assertIn(inspection.SCOPE_NOTE, said)
            wiz, _ = wizard(["5", "1", "3", "1"], Path(folder))
            self.assertEqual(wiz.build(), ["inspect", "--employee", "all", "--debate", "0003"])
            wiz, _ = wizard(["5", "3", "1"], Path(folder))
            self.assertEqual(wiz.build(), ["inspect", "--employee", "0014"])


if __name__ == "__main__":
    unittest.main()
