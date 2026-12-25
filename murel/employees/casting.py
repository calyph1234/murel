"""配役（役 → 社員ID）。config/casting.json を読む。人格と名前は社員名簿（employees.json）にある。"""
import json

from murel.employees.registry import ROSTER, is_employee_id, read_roster
from murel.paths import CONFIG_DIR

CASTING = CONFIG_DIR / "casting.json"
# 書いてよい役。いまは設計点検（staff inspect）だけ。
INSPECT_ROLE_LIST = ("refactoring", "architecture", "default_opponent", "judge")


def read_casting(path=CASTING, roster_path=ROSTER):
    """配役を読んで確かめる。形や ID がまちがっていたら、どこが違うかを書いた ValueError。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"配役のファイルがありません: {path}") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"配役のファイル（{path.name}）を JSON として読めません: {error}") from None
    if not isinstance(data, dict) or set(data) != {"inspect"}:
        raise ValueError(f"{path.name} には inspect だけを書いてください")
    check_roles(data["inspect"], INSPECT_ROLE_LIST, f"{path.name} の inspect")
    inspect = data["inspect"]
    known = {person["id"] for person in read_roster(roster_path)["employees"]}
    for place, employee_id in [(f"inspect.{role}", inspect[role]) for role in INSPECT_ROLE_LIST]:
        if not is_employee_id(employee_id):
            raise ValueError(f'{path.name} の {place} は、4桁の社員IDを文字列で書いてください（例 "0013"）: {employee_id!r}')
        if employee_id not in known:
            raise ValueError(f"{path.name} の {place} の {employee_id} は、社員名簿にいません")
    if inspect["refactoring"] == inspect["architecture"]:
        raise ValueError(f"{path.name} の inspect.refactoring と inspect.architecture は、別の社員にしてください")
    if inspect["default_opponent"] == inspect["refactoring"]:
        raise ValueError(f"{path.name} の inspect.default_opponent は、refactoring（提案する側）と別の社員にしてください")
    return data


def check_roles(section, role_list, where):
    if not isinstance(section, dict) or set(section) != set(role_list):
        raise ValueError(f"{where} には {'・'.join(role_list)} を書いてください（ほかの項目は書けません）")
