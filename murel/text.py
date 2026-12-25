"""表示用の文字列の処理（各機能で共通）。"""
import html
import re


def safe_text(text):
    # Markdown・HTML・メンションとして解釈されないよう表示専用にする。
    text = " ".join(str(text).split()).replace("@", "＠")
    text = html.escape(text, quote=False)
    return re.sub(r"([\\`*_\[\]()~#|!])", r"\\\1", text)
