"""OpenAI Responses API の呼び出しと、稼働台帳への記録（レビュー・会議・調査で共通）。"""
import json
import sqlite3
import sys
import urllib.error
import urllib.request

from murel.operations.usage import usage_session
from murel.paths import private_file


def request_response(payload, employee_id):
    """共通のAPI通信と稼働台帳への記録。返信の形式検証は呼び出し元で行う。"""
    key = private_file("openai-api.key", "OpenAI の API キー").read_text().strip()
    if not key:
        raise ValueError("OpenAI APIキーが空です")
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with usage_session(employee_id, payload["model"]) as call:
            with urllib.request.urlopen(request, timeout=120) as response:
                result = json.load(response)
            usage = result.get("usage")
            call.record(usage)
            if usage:
                print("OpenAI usage: " + json.dumps(usage, ensure_ascii=False), file=sys.stderr)
            return result
    except urllib.error.HTTPError as error:
        raise ValueError(f"OpenAI API error: {error.code}") from error
    except sqlite3.Error as error:
        raise ValueError("稼働台帳の処理に失敗しました。APIを再試行する前に確認してください") from error
