"""企画の発散の決まり：発散中のルール、ジョーカーの発想の型、異分野移植の元ネタ、プロンプトの初期値。

企画（collaboration.py）が使う。会議（meeting.py）は、元ネタのくじだけを使う。
プロンプトや元ネタは workshop_profiles.json で上書きできる。ここにあるのは初期値。
"""
import random

from murel.paths import CONFIG_DIR

CONFIG = (CONFIG_DIR / "workshop_profiles.json")
FREE = ("発散・発展中は実装、技術、検証、実現可能性、優劣、採点、却下、賛辞は禁止。"
        "何が起こって人がどんな体験をするのか、着想そのものを具体的に描く。")
ROUTES = {"free": "完全自由", "transfer": "異分野移植", "reframe": "議題再定義", "purpose": "目的を疑う"}
DEFAULT_JOKER_ROUTE_LIST = ["free", "transfer", "reframe", "free", "transfer", "reframe", "purpose"]
# 分野名ではなく、移植可能な因果・ルールの単純化モデル。
DEFAULT_TRANSFER_RULE_LIST = [
    {"domain": "競り", "mechanism": "同じ対象に異なる価値を見積もり、他者の選択によって取得条件が変わる"},
    {"domain": "楽団", "mechanism": "役割ごとに異なる動きをする人たちが、互いの合図で一つの流れを作る"},
    {"domain": "免疫", "mechanism": "一度出会った特徴を記憶し、似た出会いに次は速く反応する"},
    {"domain": "裁判", "mechanism": "対立する解釈が証拠を出し合い、第三者がどちらが成り立つか判断する"},
    {"domain": "物流", "mechanism": "需要が偏ったとき、別々の場所にある余剰を動かして全体の不足を解消する"},
    {"domain": "即興劇", "mechanism": "相手が突然出した設定を受け入れ、自分の行動で新しい展開を加える"},
    {"domain": "図書館", "mechanism": "限られた物が人から人へ巡り、手元にない間に他人が別の使い道を見つける"},
    {"domain": "生態系", "mechanism": "ある種類の増減が別の種類を変化させ、間接的な反応が元の状態に戻ってくる"},
    {"domain": "暗号", "mechanism": "同じ情報も、持っている鍵や規則の違いによって別の意味を読み取れる"},
    {"domain": "共同購入", "mechanism": "一人では届かない条件を、各人が少しずつ参加して共同で満たす"},
    {"domain": "音楽の変奏", "mechanism": "核となる旋律を変えずに、速度・順番・強弱を変えると別の印象になる"},
    {"domain": "フリーマーケット", "mechanism": "持ち主には不要な物が別の人の目的に合い、交換で双方の選択肢が増える"},
    {"domain": "博物館", "mechanism": "同じ出来事でも何を並べて何を省くかで、異なる物語や見方が生まれる"},
    {"domain": "地図作り", "mechanism": "別の人がたどった部分的な経路を重ねて、誰も単独では知らない全体を描く"},
    {"domain": "料理の発酵", "mechanism": "直接手を加え続けるのではなく、条件だけ整えて時間の経過による変化を待つ"},
    {"domain": "生け花", "mechanism": "要素を足すだけでなく取り除き、余白や関係を変えて主役を際立たせる"},
    {"domain": "交換留学", "mechanism": "自分のいる環境と他者の環境を交換し、当たり前だった習慣の違いに気づく"},
    {"domain": "パズルの断片", "mechanism": "各人には部分的な情報しかなく、互いの断片を組み合わせると全体が現れる"},
    {"domain": "天気予報", "mechanism": "不完全な情報から先を予想し、新しい兆候を見つけるたびに予想を更新する"},
    {"domain": "庭づくり", "mechanism": "個々の成長条件が異なるので、置き場所と組み合わせを変えて全体を育てる"},
    {"domain": "編集", "mechanism": "同じ材料でも順序と視点を組み替えることで、受け手が見つける意味が変わる"},
    {"domain": "リレー", "mechanism": "前の人が途中まで進めた状態を引き継ぎ、自分の得意な区間で成果を伸ばす"},
    {"domain": "協同組合", "mechanism": "使う人が共同でルールを決め、負担や利益の分け方を変更できる"},
    {"domain": "鏡の部屋", "mechanism": "自分の動きが別の角度から返ってきて、普段は見えない特徴を発見する"},
]
DEFAULT_CORE_PROMPT = (
    "題材そのものを考える。何がその題材ならではなのか、どういう構造・性質・判断・相互作用が"
    "結果を生むのか、どこに魅力・緊張・発見・価値があるのか。"
    "人の体験に限らず、固有の特徴、成り立ち、制約、原理も候補にする。"
    "役立ちそうな表面の語ではなく、題材から見つけた本質的な要素を複数、抽象的な言葉で表す。"
    "一つの正解として断定せず、自分の知識に基づく解釈を述べる。"
    "この段階では応用先や企画案を想像しない。固有名詞・外見・小道具を出す必要はない。"
)
DEFAULT_IDEATION = ("単語・着眼点・役割は発想の入口であって、守るべき課題ではない。"
                     "無理に結び付けず、変形・捨てることも自由。"
                     "各案は別の遊び方や体験にし、同じ仕組みの舞台やアイテムだけを替えない。"
                     "定型の書き出し、自己紹介、断り書きは不要。"
                     "行動・出来事・得られる体験が想像できる一場面を描く。")
DEFAULT_JOKER = ("常識に従うことも、毎案で常識を壊す型に従うこともやめる。"
                 "議題の手段、暗黙の目的、利用者像、誰が主役か、何を成果とするかさえ疑う。"
                 "議題を文字どおりの製品にしなくてもよい。依頼の奥にある欲求から別の世界を作ってよい。"
                 "逆転、矛盾、脱線、比喩、意外な組み合わせ、自分流のルールを自由に使う。"
                 "案ごとに別の発想を探す。どの前提を壊したかの説明や決まった書式は不要。"
                 "事実としての知識を変造せず、架空の世界のルールは架空と分かるようにする。"
                 "ただ奇抜にするだけでなく、人が思わず触りたくなる・考えたくなる体験にする。")


def transfer_rule_list(cfg):
    """異分野移植の元ネタの一覧。形が正しくなければ、使う前に止める。"""
    pool = cfg.get("transfer_rules", DEFAULT_TRANSFER_RULE_LIST)
    if (not isinstance(pool, list) or not 1 <= len(pool) <= 1000
            or any(not isinstance(item, dict) or "domain" not in item or not set(item) <= {"domain", "mechanism"}
                   or any(not isinstance(item[key], str) or not 1 <= len(item[key].strip()) <= limit
                          for key, limit in (("domain", 80), ("mechanism", 200)) if key in item) for item in pool)
            or len({item["domain"] for item in pool}) != len(pool)):
        raise ValueError("transfer_rules は重複しない分野名と任意の参考モデルの一覧にしてください")
    return pool


def draw_transfer_source(cfg):
    """元ネタから、議題と無関係に分野名を1つ引く。"""
    return random.choice(transfer_rule_list(cfg))["domain"]


def plan_joker(cfg, people, n, seed):
    routes = cfg.get("joker_routes", DEFAULT_JOKER_ROUTE_LIST)
    if (not isinstance(routes, list) or len(routes) != 7
            or any(not isinstance(route, str) or route not in ROUTES for route in routes)):
        raise ValueError("joker_routes は free・transfer・reframe・purpose から7枠指定してください")
    pool = transfer_rule_list(cfg)
    index = next(i for i, p in enumerate(people[:3]) if p["id"] == cfg["joker"])
    keys = [f"I{j+1:02}" for j in range(index, n, 3)]
    assigned = routes[:len(keys)]
    count = assigned.count("transfer")
    if len(pool) < count:
        raise ValueError("異分野移植の枠数以上の transfer_rules が必要です")
    # 移植元は、議題と無関係の乱数系列で選ぶ。
    sources = iter(random.Random(f"transfer:{seed}").sample(pool, count))
    return {k: {"route": route, **({"source": next(sources)} if route == "transfer" else {})}
            for k, route in zip(keys, assigned)}


def joker_label(plan):
    route = plan["route"]
    return ROUTES[route] + ("：" + plan["source"]["domain"] if route == "transfer" else "")
