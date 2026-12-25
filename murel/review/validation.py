
import json

ALLOWED_SEVERITY_LIST = {"critical", "warning", "info"}
MAX_FINDINGS = 20


def validate_review(data):
    if not isinstance(data, dict):
        raise ValueError("レビュー結果はオブジェクトである必要があります")

    if set(data) != {"summary", "findings"}:
        raise ValueError("レビュー結果の項目が不正です")

    summary = data["summary"]
    findings = data["findings"]

    if not isinstance(summary, str) or not summary.strip():
        raise ValueError("総評が不正です")

    if not isinstance(findings, list):
        raise ValueError("指摘一覧が不正です")

    if len(findings) > MAX_FINDINGS:
        raise ValueError("指摘件数が上限を超えています")

    for finding in findings:
        validate_finding(finding)

    return data


def validate_finding(finding):
    required = {
        "severity",
        "path",
        "line",
        "body",
        "suggestion",
    }

    if not isinstance(finding, dict):
        raise ValueError("指摘の形式が不正です")

    if set(finding) != required:
        raise ValueError("指摘の項目が不正です")

    severity = finding["severity"]

    if (
        not isinstance(severity, str)
        or severity not in ALLOWED_SEVERITY_LIST
    ):
        raise ValueError("重要度が不正です")

    for key in ("path", "body"):
        value = finding[key]

        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} が不正です")

    line = finding["line"]

    if type(line) is not int or line < 1:
        raise ValueError("行番号が不正です")

    suggestion = finding["suggestion"]

    if suggestion is not None:
        if not isinstance(suggestion, str):
            raise ValueError("修正案が不正です")

        if not suggestion.strip():
            raise ValueError("修正案が空です")


def parse_review(raw):
    return validate_review(json.loads(raw))
