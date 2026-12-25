"""社員のGitHub Appによる限定投稿。秘密鍵はローカル設定からのみ読む。"""
import argparse
import base64
import json
import os
import re
import stat
import subprocess
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from murel.employees.registry import read_roster
from murel.integrations.github_api import ACCEPT, API_BASE, API_VERSION
from murel.paths import PRIVATE_DIR

ROOT = PRIVATE_DIR / "github-apps"
PILOT = {"0001", "0002"}
PERMISSIONS = {"pull_requests": "write", "contents": "read", "metadata": "read"}


class IdentityError(ValueError):
    """固定文言のみを利用者に表示できる認証エラー。"""


def private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise IdentityError("App設定・鍵は所有者のみ読み書きできる通常ファイルにしてください")
    return path


def read_binding(employee, repo):
    if employee not in PILOT:
        raise IdentityError("社員Appの先行対象は0001・0002です")
    if not re.fullmatch(r"[\w-]+/[\w.-]+", repo, re.ASCII) or repo.split("/")[-1] in (".", ".."):
        raise IdentityError("owner/repo を指定してください")
    config = private_file(ROOT / f"{employee}.json")
    with config.open("rb") as source:
        raw = source.read(4097)
    if len(raw) > 4096:
        raise IdentityError("App設定が大きすぎます")
    data = json.loads(raw)
    if (not isinstance(data, dict) or set(data) != {"app_id", "slug", "repository"}
            ):
        raise IdentityError("App設定の項目が不正です")
    if type(data["app_id"]) is not int or data["app_id"] <= 0:
        raise IdentityError("App IDは正の整数を指定してください")
    if not isinstance(data["slug"], str) or not re.fullmatch(r"[a-z0-9-]+", data["slug"]):
        raise IdentityError("Appのslugが不正です")
    if data["repository"] != repo:
        raise IdentityError("対象リポジトリが一致しません")
    other = ROOT / ("0002.json" if employee == "0001" else "0001.json")
    if other.exists():
        with private_file(other).open("rb") as source:
            other_raw = source.read(4097)
        if len(other_raw) > 4096:
            raise IdentityError("もう一人のApp設定が大きすぎます")
        other_binding = json.loads(other_raw)
        if not isinstance(other_binding, dict):
            raise IdentityError("もう一人のApp設定が不正です")
        if (other_binding.get("app_id") == data["app_id"]
                or other_binding.get("slug") == data["slug"]):
            raise IdentityError("先行試行では社員ごとに異なるAppを設定してください")
    return data, private_file(ROOT / f"{employee}.pem")


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def sign_jwt(app_id, key):
    now = int(time.time())
    header = b64(b'{"alg":"RS256","typ":"JWT"}')
    claims = b64(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(app_id)}).encode())
    message = header + b"." + claims
    signature = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)],
        input=message, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=15,
    ).stdout
    return (message + b"." + b64(signature)).decode("ascii")


def api(path, token, payload=None):
    request = urllib.request.Request(
        API_BASE + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}", "Accept": ACCEPT,
                 "Content-Type": "application/json", "X-GitHub-Api-Version": API_VERSION},
    )
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def check_permissions(value):
    if not isinstance(value, dict) or value != PERMISSIONS:
        raise IdentityError("Appの権限が先行試行の設定と一致しません")


@dataclass(frozen=True)
class Identity:
    login: str
    token: str = field(repr=False)


def authenticate(employee, repo, permission="review"):
    # 操作権限と投稿主体を別々に確認する。
    staff = next((p for p in read_roster()["employees"] if p["id"] == employee), None)
    if not staff or not staff["active"] or permission not in staff["permissions"]:
        raise IdentityError("社員の内部権限が不足しています")
    binding, key = read_binding(employee, repo)
    jwt = sign_jwt(binding["app_id"], key)
    app = api("/app", jwt)
    if app.get("id") != binding["app_id"] or app.get("slug") != binding["slug"]:
        raise IdentityError("GitHub Appの識別情報が一致しません")
    check_permissions(app.get("permissions"))
    installation = api(f"/repos/{repo}/installation", jwt)
    if (installation.get("app_id") != binding["app_id"]
            or type(installation.get("id")) is not int or installation["id"] <= 0
            or installation.get("suspended_at") is not None):
        raise IdentityError("Appのインストールを確認できません")
    check_permissions(installation.get("permissions"))
    result = api(f"/app/installations/{installation['id']}/access_tokens", jwt,
                 {"repositories": [repo.split("/")[1]], "permissions": PERMISSIONS})
    check_permissions(result.get("permissions"))
    repositories = result.get("repositories")
    if (not isinstance(repositories, list) or len(repositories) != 1
            or repositories[0].get("full_name") != repo):
        raise IdentityError("トークンの対象リポジトリが一致しません")
    token = result.get("token")
    if not isinstance(token, str) or not token or any(c.isspace() for c in token):
        raise IdentityError("Appのトークンを取得できません")
    target = api(f"/repos/{repo}", token)
    if target.get("private") is not True or target.get("full_name") != repo:
        raise IdentityError("社員Appの先行試行は指定した非公開リポジトリのみです")
    return Identity(binding["slug"] + "[bot]", token)


def verify_author(result, identity):
    if (result.get("user") or {}).get("login") != identity.login:
        raise IdentityError("投稿者が期待と異なります。再投稿する前にGitHub上の投稿を確認してください")


def main(argv=None):
    parser = argparse.ArgumentParser(description="社員Appの認証と権限を確認（投稿なし）")
    parser.add_argument("employee", choices=sorted(PILOT))
    parser.add_argument("repository")
    args = parser.parse_args(argv)
    try:
        identity = authenticate(args.employee, args.repository)
        print(f"{args.employee}: {identity.login} / 認証・権限・対象確認OK（投稿なし）")
    except IdentityError as error:
        raise SystemExit("社員Appの認証確認に失敗しました: " + str(error)) from None
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        # 認証情報、HTTPレスポンス本文、コマンド出力を表示しない。
        raise SystemExit("社員Appの認証確認に失敗しました（" + type(error).__name__ + "）") from None


if __name__ == "__main__":
    main()
