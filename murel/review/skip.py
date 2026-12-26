"""社員に読ませないファイルの選び分け（review_skip.json）。

差分を読めないファイルと、自動で作られたファイルは、AI に渡さない（1つ混ざっただけでレビューを止めないため）。
何を飛ばしたかは、画面に出し、AI にも伝える。
"""
import fnmatch
import json
from pathlib import PurePosixPath

from murel.lint import safe_text
from murel.paths import CONFIG_DIR

SKIP_CONFIG = CONFIG_DIR / "review_skip.json"
GENERATED = "自動で作られたファイル"
TOO_LARGE = "差分が大きすぎて取れない"
UNREADABLE = "差分がない（画像・ビルドした物・空のファイル・名前の変更だけなど）"
MAX_LISTED_FILES = 10


def read_generated_pattern_list(path=SKIP_CONFIG):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(data, dict) and set(data) == {"generated_pattern_list"}
            and isinstance(data["generated_pattern_list"], list)
            and all(isinstance(pattern, str) and pattern for pattern in data["generated_pattern_list"])):
        raise ValueError("review_skip.json の形式を確認してください（generated_pattern_list はファイル名の型の一覧）")
    return data["generated_pattern_list"]


def is_generated(path, pattern_list, path_set):
    """自動で作られたファイルか。.dll と同じ名前の .xml も、ビルドが書き出す説明なので含める。"""
    return (any(fnmatch.fnmatch(path.lower(), pattern.lower()) for pattern in pattern_list)
            or path.endswith(".xml") and str(PurePosixPath(path).with_suffix(".dll")) in path_set)


def skip_reason(file, pattern_list, path_set):
    """飛ばす理由。読ませるファイルなら None。"""
    if is_generated(file["filename"], pattern_list, path_set):
        return GENERATED
    if file.get("patch"):
        return None
    # GitHub は、大きすぎる差分を省いても、変更した行数（changes）は返す。
    return TOO_LARGE if file.get("changes") else UNREADABLE


def split_file_list(file_list):
    """(読ませるファイルの一覧, 飛ばしたものの説明の一覧) を返す。"""
    pattern_list = read_generated_pattern_list()
    path_set = {file["filename"] for file in file_list}
    group_map = {}
    for file in file_list:
        group_map.setdefault(skip_reason(file, pattern_list, path_set), []).append(file)
    read_list = group_map.pop(None, [])
    return read_list, [describe(reason, [file["filename"] for file in skipped_list])
                       for reason, skipped_list in group_map.items()]


def describe(reason, path_list):
    """画面にも出す文なので、ファイル名の制御文字と改行は見える形にする（表示をごまかされないため）。"""
    path_text = safe_text(", ".join(path_list[:MAX_LISTED_FILES])).replace("\n", "\\n")
    rest_count = len(path_list) - MAX_LISTED_FILES
    rest = f" ほか {rest_count} 件" if rest_count > 0 else ""
    return f"{reason} {len(path_list)} 件: {path_text}{rest}"


def skip_lines(file_list):
    """飛ばすファイルを知らせる、画面用の文の一覧。"""
    return [f"読ませないファイル：{note}" for note in split_file_list(file_list)[1]]
