"""引数を覚えなくてよい対話式の入口。中身は既存の短縮CLIを呼ぶだけ。"""
import datetime
import re
import shlex
from pathlib import Path

from murel.employees.registry import REVIEW_PERMISSION, read_roster
from murel.paths import unused_path
from murel.profiles import ProfileStore
from murel.planning.meeting import GUEST_LIMIT, read_rules
from murel.planning.modes import LABEL_BY_MODE
from murel.employees.casting import read_casting
from murel.review.ai import is_last_reviewer
from murel.review.inspection import SCOPE_NOTE
from murel.review.lineup import review_order

MAX_LIST = 15


class Cancel(Exception):
    """利用者が中止した。"""


class Dialog:
    def __init__(self, ask=input, say=print):
        self.ask, self.say = ask, say

    def text(self, prompt, *, required=True, default=None, hint=None):
        while True:
            if hint is None:
                hint = f"（空欄なら {default}）" if default else ("" if required else "（空欄可）")
            try:
                value = self.ask(f"{prompt}{hint}: ").strip()
            except EOFError:
                raise Cancel() from None
            if value in {"q", "ｑ"}:
                raise Cancel()
            if value:
                return value
            if default:
                return default
            if not required:
                return ""
            self.say("入力してください（やめるときは q）")

    def choose(self, prompt, items):
        """items: (値, 表示) の列。選ばれた値を返す。"""
        self.say(prompt)
        for number, (_, label) in enumerate(items, 1):
            self.say(f"  {number}) {label}")
        while True:
            value = self.text("番号")
            value = value.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
            if value.isdigit() and 1 <= int(value) <= len(items):
                return items[int(value) - 1][0]
            self.say(f"1〜{len(items)} の番号で答えてください（やめるときは q）")

    def many(self, prompt, limit):
        values = []
        while len(values) < limit:
            # 長い全角の質問は端末で折り返して表示が崩れるため、短くする。
            value = self.text(f"{prompt}{len(values) + 1}（空欄で次へ）", required=False, hint="")
            if not value:
                break
            values.append(value)
        return values

    def yes(self, prompt):
        return self.text(prompt + " [y/N]", required=False, hint="").lower() in {"y", "yes", "はい"}


def name_by_id(roster):
    """名簿から、社員ID → 名前の辞書を作る。"""
    return {person["id"]: person["name"] for person in roster["employees"]}


def guest_items():
    """会議に呼べる社員の選択肢。(社員ID, 名前（専門）) の列を返す。決裁役は必ず出るので除く。"""
    leader = read_rules()["leader"]
    return [(person["id"], f"{person['name']}（{person['specialty']}）") for person in read_roster()["employees"]
            if person["active"] and "discuss" in person["permissions"] and person["id"] != leader]


def reviewer_items(roster):
    """レビュー担当の選択肢。在籍していてレビュー権限のある社員を、普段のレビューの順番で (社員ID, 名前（専門）) にする。"""
    person_by_id = {person["id"]: person for person in roster["employees"]
                    if person["active"] and REVIEW_PERMISSION in person["permissions"]}
    return [(employee_id, f"{person_by_id[employee_id]['name']}（{person_by_id[employee_id]['specialty']}）")
            for employee_id in review_order(list(person_by_id))]


def file_slug(text, limit=24):
    """議題から、空白を「-」にしたファイル名用の短い名前を作る。"""
    slug = re.sub(r"[\s　]+", "-", text.strip())
    slug = re.sub(r"[^\w\-ぁ-んァ-ヶー一-龠々]", "", slug)
    return slug[:limit].strip("-") or "議題"


def ideas_files(folder):
    if not folder.is_dir():
        return []
    files = sorted(folder.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    return files[:MAX_LIST]


class Wizard:
    def __init__(self, dialog=None, *, ideas_dir=None, today=None, profiles=None):
        self.dialog = dialog or Dialog()
        self.ideas_dir = Path(ideas_dir or Path.home() / "review-ideas")
        self.today = today or datetime.date.today()
        self.profiles = profiles or ProfileStore()

    # --- 共通 ---
    def repo(self):
        try:
            default = self.profiles.repository()
        except (ValueError, OSError):
            default = None
        while True:
            value = self.dialog.text("リポジトリ（owner/repo）", default=default)
            if re.fullmatch(r"[\w.-]+/[\w.-]+", value):
                return value
            self.dialog.say("owner/repo の形で入力してください")

    def pr(self):
        while True:
            value = self.dialog.text("PR番号（開いているPR）").lstrip("#")
            if value.isdigit() and int(value) > 0:
                return value
            self.dialog.say("数字で入力してください")

    def ask_run_mode(self, *, publish=True):
        items = [("plan", "計画だけ見る（無料）"), ("execute", "試す（有料・投稿しない）")]
        if publish:
            items.append(("publish", "PRに投稿する（有料）"))
        return self.dialog.choose("どう実行しますか？", items)

    def ask_mode(self, prompt):
        return self.dialog.choose(prompt, [(mode, f"{label}（{mode}）") for mode, label in LABEL_BY_MODE.items()])

    # --- 各メニュー ---
    def diverge(self):
        topic = self.dialog.text("議題（何について案を広げるか）")
        mode = self.ask_mode("発想の幅は？")
        run_mode = self.ask_run_mode(publish=False)
        command_args = ["diverge", "--topic", topic, "--mode", mode]
        if run_mode == "execute":
            stem = f"{self.today.isoformat()}-{file_slug(topic)}-発散"
            out_path = unused_path(self.ideas_dir, stem, ".json")
            self.dialog.say(f"保存先: {out_path}")
            command_args += ["--out", str(out_path), "--execute"]
        return command_args, run_mode

    def converge(self):
        files = ideas_files(self.ideas_dir)
        if not files:
            self.dialog.say(f"発散資料がありません（{self.ideas_dir}）。先に「発散」をしてください。")
            raise Cancel()
        source = self.dialog.choose("どの発散資料を深掘りしますか？（新しい順）", [(path, path.name) for path in files])
        mode = self.ask_mode("収束の方針は？")
        note = self.dialog.text("メモ（掘り下げたい案のIDや関心）", required=False)
        run_mode = self.ask_run_mode()
        command_args = ["converge", "--from", str(source), "--mode", mode]
        if note:
            command_args += ["--note", note]
        if run_mode == "plan":
            return command_args, run_mode
        stem = re.sub(r"-発散(-\d+)?$", "", source.stem)
        out_path = unused_path(self.ideas_dir, f"{stem}-収束", ".md")
        self.dialog.say(f"結果の保存先: {out_path}")
        command_args += ["--out", str(out_path)]
        if run_mode == "publish":
            command_args += ["--publish", self.repo(), self.pr()]
        else:
            command_args.append("--execute")
        return command_args, run_mode

    def ask_guest_list(self):
        """会議に特に呼びたい社員を、GUEST_LIMIT 人まで聞く。"""
        guest_id_list = []
        while len(guest_id_list) < GUEST_LIMIT:
            items = [item for item in guest_items() if item[0] not in guest_id_list]
            employee_id = self.dialog.choose(
                f"特に呼びたい社員はいますか？（{len(guest_id_list) + 1}人目・{GUEST_LIMIT}人まで）", [("", "もういない（おまかせ）"), *items])
            if not employee_id:
                break
            guest_id_list.append(employee_id)
        return guest_id_list

    def meeting(self):
        repo, pr = self.repo(), self.pr()
        topic = self.dialog.text("議題")
        command_args = ["meeting", pr, "--repo", repo, "--topic", topic]
        source = self.dialog.text("くじの言葉（例：料理の発酵。空欄なら、おまかせ）", required=False, hint="")
        if source:
            command_args += ["--source", source]
        for value in self.dialog.many("守ってほしい条件", 6):
            command_args += ["--condition", value]
        if self.dialog.yes("比べたい案を指定しますか？"):
            options = self.dialog.many("案", 5)
            if len(options) < 2:
                self.dialog.say("案は2個以上必要です。案なしで続けます。")
            else:
                for value in options:
                    command_args += ["--option", value]
        for value in self.dialog.many("読ませる資料のパス", 5):
            command_args += ["--doc", value]
        for employee_id in self.ask_guest_list():
            command_args += ["--guest", employee_id]
        run_mode = self.ask_run_mode()
        return command_args + (["--" + run_mode] if run_mode != "plan" else []), run_mode

    def review(self):
        repo, pr = self.repo(), self.pr()
        run_mode = self.ask_run_mode()
        command_args = ["review", pr, "--repo", repo]
        if run_mode == "plan":
            # --employee は実行時だけ指定できるため、計画では担当を聞かない。
            self.dialog.say("計画では担当者は選びません（PR の題名と差分を表示します。AI は呼びません）。")
            return command_args, run_mode
        roster = read_roster()
        employee = self.dialog.choose("誰にレビューしてもらいますか？", reviewer_items(roster))
        if is_last_reviewer(employee):
            self.dialog.say(f"{name_by_id(roster)[employee]}は最後の担当です。ほかの担当がすでに投稿した指摘も渡し、"
                            "重複を避けるよう指示します。ほかの担当のレビューのあとに実行してください。")
        return command_args + ["--employee", employee, "--" + run_mode], run_mode

    def inspect(self):
        cast = read_casting()["inspect"]
        refactoring, architecture, default_opponent = cast["refactoring"], cast["architecture"], cast["default_opponent"]
        roster = read_roster()
        name_by_employee_id, item_list = name_by_id(roster), reviewer_items(roster)
        employee = self.dialog.choose("誰に点検してもらいますか？", [
            ("all", "全員"), *[item for item in item_list if item[0] in {refactoring, architecture}]])
        command_args = ["inspect", "--employee", employee]
        if employee in {"all", refactoring}:
            # 反論の相手は、レビュー権限のある社員だけ（--debate が確かめる）。
            other_items = [item for item in item_list if item[0] not in {refactoring, default_opponent, cast["judge"]}]
            opponent = self.dialog.choose(
                f"{name_by_employee_id[refactoring]}の提案に反論させますか？"
                f"（{name_by_employee_id[cast['judge']]}の判定つき・AI 3回追加）",
                [(default_opponent, f"{name_by_employee_id[default_opponent]}（おすすめ）"), ("none", "反論なし"), *other_items])
            if opponent != "none":
                command_args += ["--debate", opponent]
        run_mode = self.ask_run_mode(publish=False)
        if run_mode == "execute":
            self.dialog.say(SCOPE_NOTE)
            command_args.append("--execute")
        return command_args, run_mode

    MENU = (("diverge", "企画の案を広げる（発散）"), ("converge", "保存した案を深掘りする（収束）"),
            ("meeting", "会議で議論する"), ("review", "PRをレビューしてもらう"),
            ("inspect", "設計を点検する"),
            ("usage", "AIの使用量を見る（無料）"), ("employees", "社員の一覧（無料）"))

    def build(self):
        """実行する murel の引数を返す。中止なら None。"""
        try:
            choice = self.dialog.choose("何をしますか？（やめるときは q）", list(self.MENU))
            if choice in {"usage", "employees"}:
                return [choice]
            command_args, run_mode = getattr(self, choice)()
            self.dialog.say("")
            self.dialog.say("同じことをするコマンド（次回はコピペでも使えます）:")
            self.dialog.say("  staff " + shlex.join(command_args))
            if run_mode in {"execute", "publish"}:
                post_label = "PRに投稿します" if run_mode == "publish" else "投稿はしません"
                if not self.dialog.yes(f"AIを使います（有料・{post_label}）。実行しますか？"):
                    raise Cancel()
            return command_args
        except Cancel:
            self.dialog.say("中止しました。何も実行していません。")
            return None
