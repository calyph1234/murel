"""機械のチェック（AI を使わない）。調べ役は言語ごとに差し替えられる部品にする。

各言語の調べ役は、次のものを持つモジュールにする（今は Python だけ）。
- check(source) -> list[Finding]：問題の一覧
- signatures(source) -> str：関数の目次（Python なら .pyi の形）
- parts(source, package) -> dict：部品 → その部品の最初のファイル（依存の向きを調べるとき）
- dependencies(source, package) -> list[Dependency]：部品どうしの依存（murel/lint/dependency.py）
source は「パス → コミット済みの中身」を返す読み手（Source）。未コミットの変更は見ない。
"""
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

# 読むコミット。未コミットの変更は見ない。
REVISION = "HEAD"


@dataclass(frozen=True)
class Finding:
    """チェックの結果1件。どの言語の調べ役も、この形で返す。"""
    path: str
    line: int
    kind: str
    message: str

    def text(self):
        return f"{self.path}:{self.line}　{self.kind}：{self.message}"


class Source:
    """コミット済み（REVISION）のファイルだけを読む。"""

    def __init__(self, root):
        self.root = Path(root)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.root), "-c", "core.quotePath=false", *args],
                              check=True, capture_output=True, text=True).stdout

    def paths(self, pattern):
        return [path for path in self.git("ls-tree", "-r", "--name-only", REVISION).splitlines()
                if Path(path).match(pattern)]

    def read(self, path):
        return self.git("show", f"{REVISION}:{path}")


# 端末を操作する文字（ESC など。改行とタブは除く）。ほかの人のリポジトリの説明に仕込まれても、表示で画面をごまかされないようにする。
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def safe_text(text):
    """端末を操作する文字を、\\x1b のような見える形にする。"""
    return CONTROL.sub(lambda match: f"\\x{ord(match.group()):02x}", text)


class MemorySource:
    """{パス: 中身} を、Source と同じ形で読む（GitHub から取った PR の時点のコードなど）。"""

    def __init__(self, text):
        self.text = text

    def paths(self, pattern):
        return sorted(path for path in self.text if Path(path).match(pattern))

    def read(self, path):
        return self.text[path]


def to_json(finding_list):
    text = json.dumps([asdict(finding) for finding in finding_list], ensure_ascii=False, indent=2)
    # json は 0x20 未満しか書き換えないので、残り（DEL と 0x80〜0x9f）も JSON の書き方で書き換える。
    return CONTROL.sub(lambda match: f"\\u{ord(match.group()):04x}", text)
