"""会議の議題の組み立てと検証（AI・GitHub に依存しない）。"""
import sys
from pathlib import Path

MAX_TOPIC_FILE_CHARS = 8000
# position/new_point は旧会議の形式。通常会議では案を選ばせず、SCHEMAも使わない。
POSITIONS = {"support": "賛成", "oppose": "反対", "hold": "保留"}


def build_topic(question, options=None, conditions=None, *, max_question_chars=2000):
    question = question.strip()
    if not 1 <= len(question) <= max_question_chars:
        raise ValueError(f"議題は1〜{max_question_chars}文字で指定してください")
    if any((ord(c) < 32 and c not in "\n\t") or 127 <= ord(c) <= 159 for c in question):
        raise ValueError("議題に使用できない制御文字が含まれています")
    options = [value.strip() for value in (options or [])]
    conditions = [value.strip() for value in (conditions or [])]
    if not options and not conditions:
        return question
    if options and (not 2 <= len(options) <= 5 or len(set(options)) != len(options)):
        raise ValueError("設計案は重複なく2〜5個指定してください")
    if options and any(not 1 <= len(value) <= 200 or any(ord(c) < 32 for c in value)
                      for value in options):
        raise ValueError("設計案は各200文字以内で指定してください")
    if len(conditions) > 6 or any(not 1 <= len(value) <= 300 or any(ord(c) < 32 for c in value) for value in conditions):
        raise ValueError("判断条件は各300文字以内、最大6件です")
    return {"question": question, "options": dict(zip("ABCDE", options)), "conditions": conditions}


def read_topic_file(path):
    """議題ファイルまたは標準入力を、議題の検証付きで読み込む。"""
    try:
        text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("議題ファイルはUTF-8でなければなりません") from error
    except OSError as error:
        raise ValueError(f"議題ファイルを読み込めません: {path}") from error
    if len(text) > MAX_TOPIC_FILE_CHARS:
        raise ValueError(f"議題ファイルは{MAX_TOPIC_FILE_CHARS}文字以内で指定してください")
    return build_topic(text, max_question_chars=MAX_TOPIC_FILE_CHARS)


def position_labels(topic):
    """旧形式を読む利用者のために残す表示関数。通常会議では選択肢表示に使わない。"""
    if isinstance(topic, str):
        return POSITIONS
    return {**{key: f"案{key}" for key in topic["options"]}, "other": "別案", "hold": "保留"}


def agenda_lines(topic):
    if isinstance(topic, str):
        return [topic]
    return [topic["question"]] + [f"案{key}: {value}" for key, value in topic["options"].items()] + [
        f"判断条件: {value}" for value in topic["conditions"]
    ]
