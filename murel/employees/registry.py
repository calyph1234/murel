"""ローカルの社員名簿を読み込み、レビュー担当を決定する。"""
from murel.paths import CONFIG_DIR
import json
import re
from pathlib import Path

# 社員IDの形（4桁の数字）。ID を確かめる処理はすべてこれを使う。
EMPLOYEE_ID_PATTERN = re.compile(r"[0-9]{4}")
# Bot の投稿の先頭に付ける、社員の印。
MARKER_PREFIX = "<!-- murel-employee:"
MARKER_SUFFIX = " -->"
# 投稿の先頭の印から社員IDを取り出す（印の次は改行）。
MARKER_PATTERN = re.compile(re.escape(MARKER_PREFIX) + "(" + EMPLOYEE_ID_PATTERN.pattern + ")" + re.escape(MARKER_SUFFIX) + "\n")


def is_employee_id(value):
    return isinstance(value, str) and EMPLOYEE_ID_PATTERN.fullmatch(value) is not None

ROSTER = (CONFIG_DIR / "employees.json")
MAX_ACTIVE = 15
MAX_RECORDS = 100
REVIEW_PERMISSION = "review"
ALLOWED_PERMISSION_LIST = {"review", "discuss", "propose", "decide"}
# 社員の項目（traits は省略できる）。人格は、この1か所にまとめる。
FIELD_LIST = {"version", "id", "name", "specialty", "personality", "focus", "permissions", "active"}
TRAIT_LIST = {"aspirations", "interests", "values", "strengths", "thinking_style",
          "communication_style", "dislikes", "resistance", "biases", "weaknesses", "persuasion"}
PROFILE_GUIDANCE = ("人格は関心や判断の傾向として扱い、空欄を補わない。専門外の意見も歓迎する。"
                    "好みと専門的な根拠を区別し、賛否を固定せず、新しい根拠で再考してよい。"
                    "人格や専門性は能力や操作権限を保証しない。")
# 会議では、話し方まで発言に反映させる。
SPEECH_GUIDANCE = "社員の人格と話し方を、実際の発言に反映する。"


def validate_traits(traits):
    if not isinstance(traits, dict) or not traits.keys() <= TRAIT_LIST:
        raise ValueError("人格項目が不正です")
    for key, items in traits.items():
        if (not isinstance(items, list) or not 1 <= len(items) <= 3
                or any(not isinstance(v, str) or not v.strip() or len(v) > 120
                       or not v.isprintable() for v in items)):
            raise ValueError(f"人格項目の内容が不正です: {key}")


def prompt_profile(person):
    profile = {key: person[key] for key in ("specialty", "personality", "focus")}
    if person.get("traits"):
        profile["traits"] = person["traits"]
    return profile


def read_roster(path=ROSTER):
    raw = path.read_bytes()
    if len(raw) > 64_000:
        raise ValueError("社員名簿が大きすぎます")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"max_active", "employees"}:
        raise ValueError("社員名簿の形式が不正です")
    limit = data["max_active"]
    people = data["employees"]
    if type(limit) is not int or not 1 <= limit <= MAX_ACTIVE:
        raise ValueError("在籍上限は1〜15人に設定してください")
    if not isinstance(people, list) or len(people) > MAX_RECORDS:
        raise ValueError("社員名簿の登録件数が不正です")
    seen = set()
    for person in people:
        if not isinstance(person, dict):
            raise ValueError("社員情報の形式が不正です")
        if (set(person) - {"traits"} != FIELD_LIST or type(person["version"]) is not int
                or person["version"] != 2):
            raise ValueError("社員情報の版または項目が不正です")
        validate_traits(person.get("traits", {}))
        staff_id = person["id"]
        if not is_employee_id(staff_id):
            raise ValueError("社員IDは4桁の数字にしてください")
        if staff_id in seen:
            raise ValueError(f"社員IDが重複しています: {staff_id}")
        seen.add(staff_id)
        for key in ("name", "specialty"):
            value = person[key]
            if not isinstance(value, str) or not re.fullmatch(r"[\w ・-]{1,40}", value) or not value.strip():
                raise ValueError(f"社員の表示項目が不正です: {key}")
        for key in ("personality", "focus"):
            value = person[key]
            if not isinstance(value, str) or not value.strip() or len(value) > 500 or any(ord(c) < 32 for c in value):
                raise ValueError(f"社員の設定が不正です: {key}")
        permissions = person["permissions"]
        if (not isinstance(permissions, list)
                or any(not isinstance(p, str) or p not in ALLOWED_PERMISSION_LIST for p in permissions)
                or len(permissions) != len(set(permissions))):
            raise ValueError("社員の権限設定が不正です")
        if type(person["active"]) is not bool:
            raise ValueError("activeはtrueまたはfalseにしてください")
    if sum(p["active"] for p in people) > limit:
        raise ValueError("在籍人数が組織の上限を超えています")
    return data


def select_employee(staff_id, path=ROSTER):
    for person in read_roster(path)["employees"]:
        if person["id"] == staff_id:
            if not person["active"] or REVIEW_PERMISSION not in person["permissions"]:
                raise ValueError(f"レビュー権限のない社員です: {staff_id}")
            return person
    raise ValueError(f"該当する社員がいません: {staff_id}")


def marker(staff_id):
    return f"{MARKER_PREFIX}{staff_id}{MARKER_SUFFIX}"


# 投稿や会議録では名前だけを出す。社員の見分けは、投稿の先頭の印（社員ID）でする。
def display(person):
    return person["name"]


# staff employees の名簿の1行。「#0001」は GitHub でリンクになるため「No.0001」と書く。
def roster_line(person):
    return f'{person["name"]}｜{person["specialty"]}（No.{person["id"]}）'


def label_payload(payload, person, *, show_name=True):
    prefix = f"**{display(person)}**\n\n" if show_name else ""
    payload["body"] = marker(person["id"]) + "\n" + prefix + payload["body"]
    for comment in payload["comments"]:
        comment["body"] = prefix + comment["body"]
    return payload


def main():
    try:
        roster = read_roster()
        print(f'在籍: {sum(p["active"] for p in roster["employees"])}/{roster["max_active"]}')
        for person in roster["employees"]:
            state = "在籍" if person["active"] else "無効"
            print(f'{roster_line(person)} [{state}] {", ".join(person["permissions"])}')
    except (OSError, ValueError) as error:
        raise SystemExit(f"名簿を確認できません: {error}")


if __name__ == "__main__":
    main()
