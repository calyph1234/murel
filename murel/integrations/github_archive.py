"""PR の時点のリポジトリを、GitHub から1つの圧縮ファイル（tar.gz）で取り、ディスクに書かずにメモリの中で読む。"""
import io
import tarfile
import urllib.error
import urllib.request
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from murel.integrations.github_api import ACCEPT, API_BASE, API_VERSION, is_commit_sha, valid_repository

MAX_ARCHIVE_BYTES = 30_000_000   # 圧縮ファイルの大きさの上限
MAX_FILE_BYTES = 1_000_000       # 読む1ファイルの上限（超えるファイルは読まない）
MAX_TOTAL_BYTES = 20_000_000     # 読むファイルの合計の上限
# ほどいた中身の合計の上限（読まないファイルも、読み飛ばすためにほどくので数える）。
# 小さい圧縮ファイルがほどくと巨大になる場合に、長く止められないようにする。
MAX_EXPANDED_BYTES = 200_000_000
TAR_HEADER_BYTES = 512
# 圧縮ファイルの置き場所（GitHub は、ここへ転送する）。鍵はここへは送らない。
ARCHIVE_HOST = "codeload.github.com"
TIMEOUT_SECONDS = 60
REDIRECT_CODE_LIST = (301, 302, 303, 307, 308)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """転送を自動でたどらない（鍵を付けたまま別の場所へ行かないように）。"""

    def redirect_request(self, *args, **kwargs):
        return None


def read_limited(response, limit):
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("リポジトリの圧縮ファイルが大きすぎます")
    return data


def download(repository, sha, token):
    """tar.gz の中身（bytes）を返す。鍵は api.github.com にだけ送り、転送先の codeload には送らない。"""
    if not valid_repository(repository) or not is_commit_sha(sha):
        raise ValueError("リポジトリ名かコミットが不正です")
    request = urllib.request.Request(f"{API_BASE}/repos/{repository}/tarball/{sha}", headers={
        "Authorization": f"Bearer {token}", "Accept": ACCEPT, "X-GitHub-Api-Version": API_VERSION})
    opener = urllib.request.build_opener(NoRedirect)
    data, location = fetch_once(opener, request)
    if data is not None:
        return data
    target = urlsplit(location)
    if target.scheme != "https" or target.hostname != ARCHIVE_HOST:
        raise ValueError("圧縮ファイルの転送先が想定外です")
    # 鍵は付けない。転送先がさらに転送しようとしたら、たどらずに止める（知らない場所へつながらないように）。
    data, _ = fetch_once(opener, urllib.request.Request(location))
    if data is None:
        raise ValueError("圧縮ファイルの転送先が、さらに転送しようとしました")
    return data


def fetch_once(opener, request):
    """転送をたどらずに1回だけ取る。(中身, None) か、転送されたときは (None, 転送先の URL)。"""
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return read_limited(response, MAX_ARCHIVE_BYTES), None
    except urllib.error.HTTPError as error:
        if error.code not in REDIRECT_CODE_LIST:
            raise
        return None, error.headers.get("Location", "")


def read_text_files(data, wanted):
    """tar.gz から、wanted(path) が真の普通のファイルだけを {path: 中身} で返す。先頭のフォルダ名は外す。

    リンク・フォルダの外を指す名前・大きすぎるファイル・UTF-8 で読めないファイルは読まない。
    """
    text = {}
    total = 0
    expanded = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive:
            expanded += TAR_HEADER_BYTES + max(member.size, 0)
            if expanded > MAX_EXPANDED_BYTES:
                raise ValueError("リポジトリの圧縮ファイルが、ほどくと大きすぎます")
            if not member.isreg():
                continue
            part_tuple = PurePosixPath(member.name).parts[1:]
            if not part_tuple or member.name.startswith("/") or ".." in part_tuple:
                continue
            path = "/".join(part_tuple)
            if not wanted(path) or member.size > MAX_FILE_BYTES:
                continue
            total += member.size
            if total > MAX_TOTAL_BYTES:
                raise ValueError("リポジトリの中のファイルの合計が大きすぎます")
            try:
                text[path] = archive.extractfile(member).read().decode("utf-8")
            except UnicodeDecodeError:
                continue
    return text
