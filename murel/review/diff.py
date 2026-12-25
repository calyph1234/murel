
import re


HUNK_HEADER = re.compile(
    r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@"
)


def get_added_lines(patch):
    added_lines = set()
    line_number = None

    for line in patch.splitlines():
        match = HUNK_HEADER.match(line)

        if match:
            line_number = int(match.group(1))
            continue

        if line_number is None:
            continue

        if line.startswith("+"):
            added_lines.add(line_number)
            line_number += 1

        elif line.startswith(" "):
            line_number += 1

    return added_lines


OLD_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@")


def get_removed_lines(patch):
    """差分で消えた（書き換えられた）、変更前の行。行番号から行の中身を引ける。"""
    removed_lines = {}
    line_number = None

    for line in patch.splitlines():
        match = OLD_HUNK_HEADER.match(line)

        if match:
            line_number = int(match.group(1))
            continue

        if line_number is None:
            continue

        if line.startswith("-"):
            removed_lines[line_number] = line[1:]
            line_number += 1

        elif line.startswith(" "):
            line_number += 1

    return removed_lines


def validate_review_targets(review, files):
    allowed_lines = {
        file["filename"]: get_added_lines(
            file.get("patch") or ""
        )
        for file in files
    }

    for finding in review["findings"]:
        path = finding["path"]
        line = finding["line"]

        if path not in allowed_lines:
            raise ValueError(
                f"変更対象外のファイルです: {path}"
            )

        if line not in allowed_lines[path]:
            raise ValueError(
                f"指摘対象外の行です: {path}:{line}"
            )

    return review
