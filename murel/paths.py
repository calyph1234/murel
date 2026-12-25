"""このリポジトリの中の場所と、鍵・台帳を置くフォルダ。"""
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# 設定ファイル（.json と単語帳）の置き場所。lint_rules.json だけは、調べるリポジトリの直下に置く決まりのため移さない。
CONFIG_DIR = PROJECT_ROOT / "config"
# 鍵・台帳・プロファイルを置く、リポジトリの外のフォルダ。環境変数 MUREL_PRIVATE_DIR で変えられる。
PRIVATE_DIR = Path(os.environ.get("MUREL_PRIVATE_DIR") or Path.home() / ".config/murel")


def private_file(name, label):
    """PRIVATE_DIR にある、始める前に利用者が置くファイル。ないときは、置き方の資料を案内して止める。"""
    path = PRIVATE_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"{label}がありません: {path}（置き方は docs/準備.md）")
    return path


def unused_path(folder, stem, suffix):
    """既存のファイルを上書きしない保存先を返す（stem.suffix、stem-2.suffix、…）。"""
    path = folder / f"{stem}{suffix}"
    number = 2
    while path.exists():
        path = folder / f"{stem}-{number}{suffix}"
        number += 1
    return path
