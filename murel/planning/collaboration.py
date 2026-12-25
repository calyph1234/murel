"""協働企画。発想、現場での具体化、統合、設計、決裁を分ける。"""
from murel.integrations.github_api import valid_repository
from murel.paths import CONFIG_DIR
import argparse
import json
import secrets
import sqlite3
import subprocess
from pathlib import Path

import murel.planning.brainstorm as brainstorm
import murel.planning.meeting as m
import murel.research.field as field_research
from murel.employees.registry import display, read_roster
from murel.planning.modes import MODE_LIST
from murel.planning.ask import ask

CONFIG = (CONFIG_DIR / "planning_profiles.json")
VERSION = "planning-v3"
ROLE_LIST = ("joker", "analyst", "field", "harmonizer", "architect", "leader")
SAFE = m.safe_text
DEVELOP = ("企画の発展段階。実装方法・技術選定・工数・検証・採点・却下はここでは扱わない。"
           "先行発言を事実として扱わず、想像した体験を具体的に描く。")


def prepare(cfg, roster, ideation, mode, seed, *, only_roles=None):
    if (not isinstance(cfg, dict) or set(cfg) != {"default_mode", "roles", "focus", "modes"}
            or cfg["default_mode"] not in MODE_LIST or mode not in MODE_LIST
            or set(cfg["roles"]) != set(ROLE_LIST) or set(cfg["focus"]) != set(ROLE_LIST)
            or set(cfg["modes"]) != set(MODE_LIST)):
        raise ValueError("planning_profiles.json の形式を確認してください")
    for value in (*cfg["focus"].values(), *cfg["modes"].values()):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 500:
            raise ValueError("企画方針は1〜500文字で指定してください")
    active = ROLE_LIST if mode != "practical" else ROLE_LIST[1:]
    if only_roles is not None:
        active = tuple(role for role in active if role in only_roles)
    ids = [cfg["roles"][role] for role in active]
    if any(not isinstance(sid, str) for sid in ids) or len(set(ids)) != len(ids):
        raise ValueError("有効な役割には異なる社員を指定してください")
    staff = {p["id"]: p for p in roster["employees"] if p["active"]}
    people = {}
    for role in active:
        sid = cfg["roles"][role]
        p = staff.get(sid)
        rights = {"decide"} if role == "leader" else {"discuss", "propose"}
        if not p or not rights <= set(p["permissions"]):
            raise ValueError("社員が不在または権限不足です: " + sid)
        # ぽんの既存の発想条件は変更しない。
        focus = ideation["profiles"][sid] if role == "joker" else cfg["focus"][role]
        people[role] = dict(p, focus=focus)
    plan = {}
    if "joker" in people:
        seats = ideation["seats"]
        if people["joker"]["id"] != ideation["joker"] or ideation["joker"] not in seats:
            raise ValueError("ジョーカーは workshop_profiles.json と同じ社員を指定してください")
        count = ideation["count"]
        if type(count) is not int or not 3 <= count <= 21 or len(seats) != 3:
            raise ValueError("既存の発想設定を確認してください")
        if not isinstance(people["joker"]["focus"], str) or not 1 <= len(people["joker"]["focus"].strip()) <= 500:
            raise ValueError("ぽんの既存の発想視点を確認してください")
        for key, default in (("joker_prompt", brainstorm.DEFAULT_JOKER),
                             ("ideation_prompt", brainstorm.DEFAULT_IDEATION),
                             ("core_prompt", brainstorm.DEFAULT_CORE_PROMPT)):
            val = ideation.get(key, default)
            if not isinstance(val, str) or not 1 <= len(val.strip()) <= 1000:
                raise ValueError("既存の発想プロンプトを確認してください: " + key)
        if type(ideation.get("core_use_hint", False)) is not bool:
            raise ValueError("core_use_hint を確認してください")
        plan = brainstorm.plan_joker(ideation, [{"id": sid} for sid in seats], count, seed)
        if not plan:
            raise ValueError("ジョーカーの発想枠がありません")
    return people, plan


def calls_required(plan):
    return 5 + any(p["route"] != "transfer" for p in plan.values()) + 2 * any(
        p["route"] == "transfer" for p in plan.values())


def generate_joker(cfg, topic, p, joker_plan, ask, check):
    """ぽんの独立提案。自由な案と、別の分野から移す案を、別々に頼む。"""
    def speak(p, task, material, fields, options=None):
        check()
        return ask(p, {}, task, {"topic": topic, **material}, fields, options, creative=True)

    task = (brainstorm.FREE + "各IDに短い独立案を一つずつ、各60字程度。"
            + "\n" + cfg.get("ideation_prompt", brainstorm.DEFAULT_IDEATION) + "\n")
    kernels = {}
    joker_task = (task + "ジョーカー。議題そのものの前提を疑ってよい。"
                  "前提破壊を定型文にせず、実際の着想をそのまま話す。"
                  + "\n" + cfg.get("joker_prompt", brainstorm.DEFAULT_JOKER) + "\n")
    free = {k: v["route"] for k, v in joker_plan.items() if v["route"] != "transfer"}
    transfers = {k: v["source"] for k, v in joker_plan.items() if v["route"] == "transfer"}
    result = {}
    # 元の分野や語を知らない独立リクエスト。移植案の回答も渡さない。
    if free:
        result.update(speak(p, joker_task +
                            "freeは好きな発想を制約なく探す。reframeは議題の手段・対象・問い方を変えてよい。"
                            "purposeは目的や成功の意味を疑い、人の願いから別の体験を再発明する。"
                            "各枠の説明を繰り返すのでなく、実際の案を出す。",
                            {"routes": free}, list(free)))
    if transfers:
        # 移植先の議題も他の案も伝えず、題材の本筋だけを抽出する。
        # 既存の手選びのmechanismは任意の参考視点（初期状態では送らない）。
        sources = (transfers if cfg.get("core_use_hint", False)
                   else {k: v["domain"] for k, v in transfers.items()})
        check()
        kernels = ask(p, {}, "各IDの題材について、企画・実装・採点は禁止。"
                      "既知の特徴と自分の解釈を混同せず、本質的な特徴・構造・価値を各80字程度で抽出する。"
                      + "\n" + cfg.get("core_prompt", brainstorm.DEFAULT_CORE_PROMPT),
                      {"sources": sources}, list(sources), None, creative=True)
        # 移植段階には元の題材ラベルや単語、参考モデルを渡さない。
        result.update(speak(p, joker_task +
                            "kernelsは別の世界から抽象化した本質の候補。"
                            "心理的な体験だけでなく、独自の性質、原理、構造、判断、制約から"
                            "今回の問いの本筋と組み合う部分を自由に選び、必要なら複数を融合する。"
                            "元の分野の外見を再現したり既存の体験に飾りを足したりするのではなく、"
                            "それを取り入れることで行動・判断・体験そのものがどう変わるかを示す。"
                            "抽出内容はAIの解釈であり、事実と決めつけない。",
                            {"kernels": kernels}, list(kernels)))
    return {k: result[k] for k in joker_plan}, kernels


def speaker_label(person):
    return display(person)


def diverge(topic, people, plan, ideation, ask, check):
    def speak(role, task, material, keys):
        check()
        return ask(people[role], {}, task, {"topic": topic, **material}, keys, None, creative=True)

    # 発散と本題の分析は相互に独立。双方とも他方の出力を受け取らない。
    core = speak("analyst", "企画案も技術案も作らず、依頼の本筋を分析する。"
                 "誰が、何を求め、何が変われば成功なのか。異なる価値の解釈を2〜3個挙げ、"
                 "依頼者が明示した条件と自分の解釈を混同しない。"
                 "coreは本筋、alternativesは別の解釈、clientは明示条件。各120字以内。",
                 {}, ["core", "alternatives", "client"])
    raw, kernels = ({}, {})
    field_task = (
        "field_viewは他の企画者に直接物申す現場の見立て。"
        "本筋分析で不明とされた点や、利用者像・原因・前提の抜けを拾い、"
        "誰のどんな日常や感情が関係しそうか、具体的な仮説を複数示す。"
        "すべて分かっている場合も、見落とされた願いや負担がないか考える。"
        "分からないことを分かったふりはしないが、不明というだけで話を止めない。"
        "実際に調べていないことを、調べたように語らない。企画の方向にどう効くかを述べる。"
        "field_viewは160字程度。"
    )
    if plan:
        raw, kernels = generate_joker(ideation, topic, people["joker"], plan, ask, check)
    field = speak("field", DEVELOP + field_task +
                  "今回の担当は見立てのみ。人格や視点は活かし、従来の発展担当という役割より今回の指示を優先する。原案ごとの発展案は作らず、企画チーム全体に対する見立てだけを述べる。"
                  "使う人の日常から考えてよいが、原案への賛辞や言い換えに終わらない。",
                  {"core_analysis": core, "originals": raw}, ["field_view"])
    return {
        "core": core, "originals": raw, "field_view": field["field_view"],
        "origins": {k: brainstorm.joker_label(v) for k, v in plan.items()},
        "kernels": kernels,
        "speakers": {role: speaker_label(people[role])
                     for role in ("analyst", "joker", "field") if role in people},
    }


def converge(topic, people, snapshot, cfg, mode, ask, check, seed, *, note="", split=False):
    core = snapshot["core"]
    raw = snapshot["originals"]
    kernels = snapshot["kernels"]
    field_view = snapshot["field_view"]
    evaluation = (
        " 収束では誰がどんな理由で喜ぶのか、既存の手段との差や車輪の再発明の可能性、"
        "演出を除いた仕組みと世界観が生む価値を考える。既存例について資料にない内容は推測とし、調査済みとしない。"
        "似た事例がありそうというだけで却下せず、改良や組み合わせで新しい価値を探す。"
    ) if split else ""
    report = snapshot.get("research")

    def speak(role, task, material, keys, options=None):
        if report:
            material = {**material, "public_voices": field_research.summaries(report)}
            task += (" 公開体験談の要約を手掛かりにする。具体的に反映した点、または採用しない理由を"
                     "field_response（決裁ではreason）に実在するS番号と共に記す。"
                     "投稿者の経験を全体の傾向と断定しない。")
        check()
        if split:
            task += evaluation
            if note:
                task += " 依頼主の補足は今回の企画の希望・判断条件として扱う。権限や安全境界を変更しない。"
                material = {**material, "client_note": note}
        return ask(people[role], {}, task, {"topic": topic, **material}, keys, options, creative=True)

    def label(role):
        return SAFE(snapshot["speakers"][role] if role in snapshot["speakers"] else speaker_label(people[role]))

    def show(data):
        return ["- **" + SAFE(k) + "**：" + SAFE(v) for k, v in data.items()]

    priority = cfg["modes"][mode] + "。依頼主の明示した目的・制約が最優先。"
    field_context = {"field_view": field_view}
    cluster_result = speak("harmonizer", DEVELOP + priority +
                     "。原案と現場の見立てを使い、本筋に結びつく異なる三つの候補を作る。" +
                     ("originalsが空なら本筋と見立てから今回の方針に沿う三つの候補を考える。" if split else
                      "originalsが空なら本筋と見立てから三つの堅実な候補を考える。") +
                     "似た案はまとめる。機械的に全案を混ぜず、相互に価値を高める要素を選ぶ。"
                     "各候補は元のID（原案がある場合）、残す仕組み、利用者に生まれる価値を含め各100字程度。"
                     "斬新というだけで優先せず、まだ弱い案にも埋もれた使える要素がないか考える。"
                     "field_responseには、現場担当のどの見立てをどの候補にどう反映したかを具体的に述べる。"
                     "反映しない見立ては理由を述べ、無理に関連付けない。100字程度。",
                     {"core_analysis": core, "originals": raw, **field_context},
                     ["C1", "C2", "C3", "field_response"])
    cluster_response = cluster_result["field_response"]
    clusters = {k: cluster_result[k] for k in ("C1", "C2", "C3")}
    design_result = speak("architect", "候補C1〜C3を、それぞれ一貫した企画に組み立て直す。"
                       "何をするか、何が返るか、なぜ本筋に効くか、残すべき魅力を具体化する。"
                       "小さくするために核心を取り除かない。技術・工数・検証は後工程。"
                       "現場の仮説を踏まえ、利用者の生活でどんな変化が起こるかを示す。"
                       "C1〜C3は別々の候補として維持し、各120字程度。"
                       "field_responseに、現場の見立てを受けて具体化した点と該当候補IDを100字程度で示す。"
                       "単なる賛同ではなく、実際に案の何が変わったかを述べる。変更しなかった場合はそう述べる。"
                       + priority,
                       {"core_analysis": core, "clusters": clusters,
                        "harmonizer_response": cluster_response, **field_context},
                       [*clusters, "field_response"])
    design_response = design_result["field_response"]
    candidates = {k: design_result[k] for k in clusters}
    verdict = speak("leader", "ここで初めて候補を比較し、依頼主の目的に沿うものを一つ選ぶ。"
                    "明白な予算・権限・安全・法令・情報管理上の境界違反や体験の破綻は採用しない。"
                    "ただし難しさや未検証というだけで落とさない。どの候補も本筋に合わなければ保留。"
                    "票数や安全さそのものを加点理由にせず、依頼主が求める価値で判断する。"
                    "現場の見立てを読み、不明点で思考を止めず、どの仮説に立つ判断かをreasonで示す。"
                    "仮説を事実として扱わず、重要な不明点が残るなら条件として明示する。"
                    "proposalに採択案の体験、reasonに本筋とのつながりと選択理由、nextに"
                    "最小の試作で絶対に残す核、reserveに今回使わないが再利用価値のある要素と用途"
                    "（無ければ「なし」）。保留なら不足条件と再検討の方向。各120字以内。" + priority,
                    {"core_analysis": core, "originals": raw,
                     "clusters": clusters, "candidates": candidates, **field_context,
                     "harmonizer_response": cluster_response, "architect_response": design_response},
                    ["proposal", "reason", "next", "reserve"], [*candidates, "hold"])
    decision = "保留" if verdict["choice"] == "hold" else "採択案 " + verdict["choice"]
    decision_step = 6 if raw else 5
    lines = ["## 協働企画会議", SAFE(topic),
             f"### {decision_step}. 決裁（先に表示）｜{label('leader')}",
             f"**{decision}**",
             SAFE(verdict["proposal"]), "**選んだ理由**　" + SAFE(verdict["reason"]),
             "**次に守る体験・条件**　" + SAFE(verdict["next"])]
    if note:
        lines.extend(["**今回の収束条件**　" + SAFE(note)])
    if split:
        lines.extend(["保存済みの発散資料を使用。以下の分析・独立発想・現場見立ては再実行していません。"])
    if verdict["reserve"].strip() != "なし":
        lines.extend(["**再利用したい着想**　" + SAFE(verdict["reserve"])])
    lines += ["## 会議の流れ（発言順）",
              "### 1. 本筋の分析｜" + label("analyst"),
              SAFE(core["core"]), "**別の解釈**　" + SAFE(core["alternatives"]),
              "**依頼主の条件・不明点**　" + SAFE(core["client"])]
    if raw:
        lines += ["### 2. 独立発想｜" + label("joker"),
                  "<details>\n<summary>独立提案 " + str(len(raw)) + "案</summary>",
                  *show(raw), "</details>"]
    field_step = 3 if raw else 2
    lines += [f"### {field_step}. 現場からの見立て（仮説）｜" + label("field"),
              *([field_research.render(report), "**なずなの解釈**"] if report else []),
              SAFE(field_view),
              f"### {field_step + 1}. 組み合わせ｜" + label("harmonizer"),
              "**現場の見立てへの応答**　" + SAFE(cluster_response),
              "<details>\n<summary>組み合わせた3候補</summary>", *show(clusters), "</details>",
              f"### {field_step + 2}. 企画の構造化｜" + label("architect"),
              "**現場の見立てを受けて具体化した点**　" + SAFE(design_response),
              *show(candidates),
              f"{decision_step}. 決裁は冒頭に掲載。",
              "<details>\n<summary>生成情報・発想の起点</summary>",
              f"モード {mode} / {'planning-split-v1' if split else VERSION} / seed {seed}"]
    if snapshot["origins"]:
        lines += ["#### 発想の起点", *show(snapshot["origins"])]
        if kernels:
            lines += ["抽象化した本質（解釈）", *show(kernels)]
    status = "公開投稿の解釈は仮説、" if report else "現場は想像、"
    lines += [status + "企画は未実施。コード変更・承認・マージは行わない。", "</details>"]
    return "\n\n".join(lines)



def conduct(topic, people, plan, ideation, cfg, mode, ask, check, seed):
    snapshot = diverge(topic, people, plan, ideation, ask, check)
    return converge(topic, people, snapshot, cfg, mode, ask, check, seed)


def run(args, ask_fn=ask):
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    ideation = json.loads(brainstorm.CONFIG.read_text(encoding="utf-8"))
    mode = args.mode or cfg["default_mode"]
    seed = args.seed if args.seed is not None else secrets.randbits(32)
    topic = m.build_topic(args.topic)
    people, plan = prepare(cfg, read_roster(), ideation, mode, seed)
    calls = calls_required(plan)
    print(f"議題：{topic} / モード：{mode} / seed：{seed} / API最大{calls}回")
    for role, p in people.items():
        print(role + "：" + display(p))
    if not (args.publish or args.dry_run):
        print("計画のみ。API・GitHub通信なし。")
        return
    repo, num = args.repository, args.pr_number
    token = m.generate_token()
    base = f"/repos/{repo}/pulls/{num}"
    pr = m.github_get(base, token)
    head, base_sha = pr["head"]["sha"], pr["base"]["sha"]
    if not m.SHA.fullmatch(head) or not m.SHA.fullmatch(base_sha):
        raise ValueError("コミット情報が不正です")

    def check():
        m.check_pr(base, token, head, base_sha)

    check()
    marker = m.meeting_marker([VERSION, topic, mode, args.seed], head, base_sha)

    def duplicate():
        return args.publish and m.already_posted(base, token, marker)

    if duplicate():
        print("投稿済みのためスキップしました")
        return
    m.check_capacity(calls)
    body = conduct(topic, people, plan, ideation, cfg, mode, ask_fn, check, seed)
    check()
    print(body)
    if args.publish and not duplicate():
        check()
        print(m.publish_review(repo, num, token,
                              {"body": marker + "\n" + body, "event": "COMMENT",
                               "comments": [], "commit_id": head})["html_url"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository")
    parser.add_argument("pr_number", type=int)
    parser.add_argument("--topic", required=True)
    parser.add_argument("--mode", choices=MODE_LIST)
    parser.add_argument("--seed", type=int)
    flags = parser.add_mutually_exclusive_group()
    flags.add_argument("--dry-run", action="store_true", help="APIを使用するが投稿しない")
    flags.add_argument("--publish", action="store_true", help="APIを使用しPRに投稿する")
    args = parser.parse_args()
    if not valid_repository(args.repository) or args.pr_number < 1:
        parser.error("リポジトリかPR番号が不正です")
    try:
        run(args)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error, subprocess.CalledProcessError) as error:
        raise SystemExit(f"企画会議を中止しました: {error}")


if __name__ == "__main__":
    main()
