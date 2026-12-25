"""発散の保存と、保存した着想の再収束。従来のreview_planning.pyはそのまま利用可。"""
import argparse
import hashlib
import json
import os
import re
import secrets
import shlex
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import murel.planning.collaboration as p
import murel.research.field as field
from murel.integrations.github_api import valid_repository

SCHEMA = "murel-ideas-v1"
RESEARCH = "murel-ideas-field-v1"


def planning_topic(value):
    # 以前ローカルで許可した複数行の議題も読み込めるようにする。
    return validate_text(value.strip(), 2000)

DIVERGE_ROLE_LIST = ("analyst", "joker", "field")
# 発散のあとの、なずなの調査の API の回数（検索の言葉を考える1回・検索1回・見立て1回）。
RESEARCH_CALLS = 3
# 調査だけをする staff research の API の回数（検索1回・見立て1回）。
RESEARCH_ONLY_CALLS = 2
# 失敗したときに止めずに案を残すエラー。
FAILURE = (ValueError, OSError, KeyError, TypeError, sqlite3.Error)
CONVERGE_ROLE_LIST = ("harmonizer", "architect", "leader")
MAX_FILE = 64_000


def validate_text(value, limit=300):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= limit
            or any(ord(c) < 32 and c not in "\n\r\t" or 127 <= ord(c) <= 159 for c in value)):
        raise ValueError("発散資料の文字列が不正です")
    return value


def validate_archive(data):
    if not isinstance(data, dict) or set(data) != {"schema", "topic", "mode", "seed", "snapshot"}:
        raise ValueError("発散資料の形式が不正です")
    if data["schema"] not in (SCHEMA, RESEARCH) or data["mode"] not in p.MODE_LIST or type(data["seed"]) is not int:
        raise ValueError("発散資料の版・モード・seedが不正です")
    if not isinstance(data["topic"], str) or planning_topic(data["topic"]) != data["topic"]:
        raise ValueError("発散資料の議題が不正です")
    snap = data["snapshot"]
    if not isinstance(snap, dict) or set(snap) != ({"research"} if data["schema"] == RESEARCH else set()) | {
        "core", "originals", "field_view", "origins", "kernels", "speakers"
    }:
        raise ValueError("発散資料の内容が不正です")
    if data["schema"] == RESEARCH:
        field.validate(snap["research"])
    for key in ("core", "originals", "origins", "kernels", "speakers"):
        if not isinstance(snap[key], dict):
            raise ValueError("発散資料の内容が不正です")
        for value in snap[key].values():
            validate_text(value)
    validate_text(snap["field_view"])
    keys = set(snap["originals"])
    if (set(snap["core"]) != {"core", "alternatives", "client"}
            or len(keys) > 7 or any(not re.fullmatch(r"I(?:0[1-9]|1[0-9]|2[01])", k) for k in keys)
            or set(snap["origins"]) != keys or not set(snap["kernels"]) <= keys
            or (data["mode"] == "practical") != (not keys)
            or set(snap["speakers"]) != ({"analyst", "field", "joker"} if keys else {"analyst", "field"})):
        raise ValueError("発散資料の案ID・担当の対応が不正です")
    return data


def load_archive(path):
    if path.stat().st_size > MAX_FILE:
        raise ValueError("発散資料が64KBを超えています")
    return validate_archive(json.loads(path.read_text(encoding="utf-8")))


def ensure_new(path):
    if not path.parent.is_dir():
        raise ValueError("保存先フォルダが存在しません")
    if path.exists() or path.is_symlink():
        raise ValueError("既存ファイルには上書きしません: " + str(path))


def save_new(path, text):
    # 完成してから新規ファイルとして公開。既存ファイルを上書きしない。
    ensure_new(path)
    fd, temp = tempfile.mkstemp(prefix=".planning-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, path)
    finally:
        os.unlink(temp)


def settings():
    return (json.loads(p.CONFIG.read_text(encoding="utf-8")),
            json.loads(p.brainstorm.CONFIG.read_text(encoding="utf-8")), p.read_roster())


def do_diverge(args, ask=p.ask, answer=input, interactive=sys.stdin.isatty):
    cfg, ideation, roster = settings()
    mode = args.mode or cfg["default_mode"]
    topic = planning_topic(args.topic)
    seed = args.seed if args.seed is not None else secrets.randbits(32)
    people, plan = p.prepare(cfg, roster, ideation, mode, seed, only_roles=DIVERGE_ROLE_LIST)
    calls = p.calls_required(plan) - 3 + RESEARCH_CALLS
    print(f"発散：{topic} / {mode} / seed {seed} / API最大{calls}回"
          f"（なずなの調査 {RESEARCH_CALLS}回を含む）・検索ツール最大{field.SEARCH_LIMIT}回（別料金）")
    print("発散のあと、なずなが検索の言葉を考えて表示します。答えるまで検索には送りません。")
    for role, person in people.items():
        print(role + "：" + p.display(person))
    if not args.execute:
        print("計画のみ。API・GitHub通信なし。")
        return
    if args.out is None:
        raise ValueError("--execute には --out が必要です")
    ensure_new(args.out)
    p.m.check_capacity(calls)
    snapshot = p.diverge(topic, people, plan, ideation, ask, lambda: None)
    data = validate_archive({"schema": SCHEMA, "topic": topic, "mode": mode, "seed": seed, "snapshot": snapshot})
    save_new(args.out, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    print("発散資料を保存しました:", args.out)
    offer_research(data, people["field"], args.out, ask, answer, interactive)


def research_path(source):
    return source.with_name(source.stem + "-調査" + source.suffix)


# 検索の言葉がないときに、やり直すコマンドへ入れる仮の言葉（利用者が書き替える）。
QUERY_PLACEHOLDER = "検索の言葉"


def research_command(source, query):
    return (f"staff research --from {shlex.quote(str(source))} --query {shlex.quote(query)}"
            f" --execute --out {shlex.quote(str(research_path(source)))}")


def suggest_query(data, person, ask):
    snap = data["snapshot"]
    reply = ask(person, {}, field.QUERY_TASK,
                {"topic": data["topic"], "core_analysis": snap["core"], "originals": snap["originals"]},
                ["query"], creative=True)
    return field.clean(" ".join(reply["query"].split()), 300)


def choose_query(query, answer):
    """検索の言葉を見せて、検索する・書き直す・調べないを聞く。調べないなら None。"""
    while True:
        print("なずなの検索の言葉:", query)
        choice = answer("1) 検索する　2) 書き直す　3) 調べない　番号: ").strip()
        if choice == "1":
            return query
        if choice == "3":
            return None
        if choice != "2":
            print("1〜3の番号で答えてください。")
            continue
        try:
            query = field.clean(" ".join(answer("新しい検索の言葉: ").split()), 300)
        except ValueError as error:
            print("その言葉は使えません:", error)


def offer_research(data, person, source, ask, answer, interactive):
    """発散のあとの、なずなの調査。失敗しても、保存した案（source）はそのまま残す。"""
    try:
        query = suggest_query(data, person, ask)
    except FAILURE as error:
        print(f"検索の言葉を作れませんでした（案は保存済み: {source}）: {error}")
        print(f"調べるときは、「{QUERY_PLACEHOLDER}」を書き替えて:", research_command(source, QUERY_PLACEHOLDER))
        return
    if not interactive():
        print("なずなの検索の言葉:", query)
        print("画面で答えられないため、検索せずに終えました。調べるときは:", research_command(source, query))
        return
    try:
        chosen = choose_query(query, answer)
    except EOFError:
        chosen = None
    if chosen is None:
        print("調べずに終えました。あとで調べるときは:", research_command(source, query))
        return
    query = chosen
    try:
        target = research_path(source)
        ensure_new(target)
        data, view = add_research(data, person, query, p.m.MODEL, ask)
        save_research(target, data)
    except FAILURE as error:
        print(f"調査に失敗しました（案は保存済み: {source}）: {error}")
        print("やり直すときは:", research_command(source, query))
        return
    print("なずなの見立て：", view)
    print("調査資料を保存しました:", target)


# なずなの見立ての指示。断り書きは求めない（会議の SPEECH_RULE と同じ考え方）。
VIEW_TASK = ("public_voices は公開体験談の要約。S番号を明示して、具体的な行動と原案の関係、"
             "思い込みが覆る点や見落とした負担を述べる。体験と解釈を区別し、"
             "一般化や創作を避ける。断り書きは書かない。企画案は作らず見立てのみ。200字以内。")


def add_research(data, person, query, model, ask):
    """Web 検索と、なずなの見立てを data に足す。(data, 見立て) を返す。"""
    report = field.search(query, person["id"], model)
    print(field.render(report))
    snap = data["snapshot"]
    evidence = field.summaries(report)
    view = ask(person, {}, VIEW_TASK,
               {"topic": data["topic"], "core_analysis": snap["core"],
                "originals": snap["originals"], "public_voices": evidence},
               ["field_view"], creative=True)["field_view"]
    snap.update(field_view=view, research=report)
    snap["speakers"]["field"] = p.speaker_label(person)
    data["schema"] = RESEARCH
    return data, view


def save_research(path, data):
    text = json.dumps(validate_archive(data), ensure_ascii=False, indent=2) + "\n"
    if len(text.encode()) > MAX_FILE:
        raise ValueError("調査後の資料が64KBを超えています")
    save_new(path, text)


def do_research(args, ask=p.ask):
    data = load_archive(args.source)
    cfg, ideation, roster = settings()
    people, _ = p.prepare(cfg, roster, ideation, data["mode"], data["seed"], only_roles=("field",))
    person = people["field"]
    query = field.clean(args.query, 300)
    model = field.clean(args.search_model, 100)
    print(f"現場調査：{p.display(person)} / {model} / API最大{RESEARCH_ONLY_CALLS}回・検索ツール最大{field.SEARCH_LIMIT}回（別料金）")
    print("Web検索用の質問：", query)
    if not args.execute:
        print("計画のみ。API・GitHub通信なし。")
        return
    if not args.out:
        raise ValueError("--execute には --out が必要です")
    ensure_new(args.out)
    p.m.check_capacity(RESEARCH_ONLY_CALLS)
    data, view = add_research(data, person, query, model, ask)
    save_research(args.out, data)
    print("なずなの見立て：", view)
    print("調査資料を保存しました:", args.out)


def do_converge(args, ask=p.ask):
    data = load_archive(args.source)
    cfg, ideation, roster = settings()
    mode = args.mode or data["mode"]
    people, _ = p.prepare(cfg, roster, ideation, mode, data["seed"], only_roles=CONVERGE_ROLE_LIST)
    note = args.note or ""
    if note:
        validate_text(note, 1200)
    snapshot = data["snapshot"]
    print(f"収束：{data['topic']} / {mode} / 保存済み原案 {len(snapshot['originals'])}案 / API最大3回")
    for role, person in people.items():
        print(role + "：" + p.display(person))
    if not (args.execute or args.publish):
        print("計画のみ。API・GitHub通信なし。")
        return
    if args.out:
        ensure_new(args.out)
    if args.publish:
        repo, number = args.publish
        if (not valid_repository(repo) or not number.isascii()
                or not number.isdigit() or int(number) < 1):
            raise ValueError("--publish には owner/repo と正のPR番号を指定してください")
        number = int(number)
        token = p.m.generate_token()
        base = f"/repos/{repo}/pulls/{number}"
        pr = p.m.github_get(base, token)
        head, base_sha = pr["head"]["sha"], pr["base"]["sha"]
        if not p.m.SHA.fullmatch(head) or not p.m.SHA.fullmatch(base_sha):
            raise ValueError("コミット情報が不正です")

        def check():
            p.m.check_pr(base, token, head, base_sha)

        check()
        # 資料の内容・方針・人間の補足・任意の比較IDを区別する。
        digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        marker = p.m.meeting_marker(["planning-split-v1", digest, mode, note, args.run_id], head, base_sha)
        if p.m.already_posted(base, token, marker):
            print("投稿済みのためスキップしました")
            return
    else:
        def check():
            pass

    p.m.check_capacity(3)
    body = p.converge(data["topic"], people, snapshot, cfg, mode, ask, check,
                      data["seed"], note=note, split=True)
    check()
    if args.out:
        save_new(args.out, body + "\n")
    print(body)
    if args.publish and not p.m.already_posted(base, token, marker):
        check()
        print(p.m.publish_review(repo, number, token,
                                 {"body": marker + "\n" + body, "event": "COMMENT",
                                  "comments": [], "commit_id": head})["html_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    d = sub.add_parser("diverge", help="発散資料の生成・保存")
    d.add_argument("--topic", required=True)
    d.add_argument("--mode", choices=p.MODE_LIST)
    d.add_argument("--seed", type=int)
    d.add_argument("--out", type=Path, help="新規JSONファイル")
    d.add_argument("--execute", action="store_true", help="API使用・ローカル保存（GitHub通信なし）")
    r = sub.add_parser("research", help="保存済みの発散資料になずなのWeb調査を追加")
    r.add_argument("--from", dest="source", type=Path, required=True)
    r.add_argument("--query", required=True, help="公開検索用の質問のみ。機密情報禁止")
    r.add_argument("--search-model", default=p.m.MODEL)
    r.add_argument("--out", type=Path)
    r.add_argument("--execute", action="store_true", help="有料のWeb検索と見立てを実行")
    c = sub.add_parser("converge", help="発散資料を使って企画を組み立てる")
    c.add_argument("--from", dest="source", type=Path, required=True)
    c.add_argument("--mode", choices=p.MODE_LIST)
    c.add_argument("--note", help="依頼主の追加条件・着想")
    c.add_argument("--out", type=Path, help="新規Markdownファイル")
    c.add_argument("--run-id", help="同条件を再投稿する比較用ID")
    mode = c.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true", help="API使用・投稿なし")
    mode.add_argument("--publish", nargs=2, metavar=("REPO", "PR"), help="API使用・PRに投稿")
    args = parser.parse_args()
    try:
        if args.stage == "diverge":
            do_diverge(args)
        elif args.stage == "research":
            do_research(args)
        else:
            do_converge(args)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, subprocess.CalledProcessError) as error:
        raise SystemExit(f"企画を中止しました: {error}")


if __name__ == "__main__":
    main()
