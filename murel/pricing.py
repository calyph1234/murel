"""モデルの設定（models.json）と、トークン数からの見積額（手元の計算。正確な金額は OpenAI の利用状況が正）。

models.json に、既定のモデル・単価の表・推論しないモデル（"reasoning": false）・担当ごとのモデル（社員ID → モデル）を書く。
コードはここから読むだけにする（モデルや単価を変えるときは models.json だけを直す）。
"""
import json

from murel.paths import CONFIG_DIR

MODELS_FILE = CONFIG_DIR / "models.json"
PRICE_KEY_LIST = ("input", "cached_input", "output")


def read_models(path=MODELS_FILE):
    """models.json を読んで確かめる。書き方が正しくなければ ValueError。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    price = data.get("price") if isinstance(data, dict) else None
    if (not isinstance(price, dict) or not price
            or any(not isinstance(name, str) or not isinstance(entry, dict)
                   or not set(PRICE_KEY_LIST) <= set(entry) <= set(PRICE_KEY_LIST) | {"reasoning"}
                   or any(type(entry[key]) not in (int, float) or entry[key] < 0 for key in PRICE_KEY_LIST)
                   or not isinstance(entry.get("reasoning", True), bool)
                   for name, entry in price.items())):
        raise ValueError(f"{path.name} の price を確認してください（モデル名ごとに input・cached_input・output の数、"
                         "reasoning（true/false）は任意）")
    employee_model = data.get("employee_model", {})

    def known(model):
        # 一覧などを書いたときも、書き方の誤りとして止める（文字でなければ price を引かない）。
        return isinstance(model, str) and model in price

    if (not known(data.get("default_model")) or not isinstance(employee_model, dict)
            or not all(known(model) for model in employee_model.values())):
        raise ValueError(f"{path.name} の default_model・employee_model には、price にあるモデルを書いてください")
    return data


MODELS = read_models()
DEFAULT_MODEL = MODELS["default_model"]
# 単位は USD / 100万トークン（入力, キャッシュ入力, 出力）。
PRICE_PER_MTOK = {name: tuple(entry[key] for key in PRICE_KEY_LIST) for name, entry in MODELS["price"].items()}
# 推論の設定（reasoning）を受け付けない、推論しないモデル。
NON_REASONING_MODEL_LIST = {name for name, entry in MODELS["price"].items() if entry.get("reasoning") is False}
EMPLOYEE_MODEL = dict(MODELS.get("employee_model", {}))


def check_model(model):
    """単価の表にあるモデルか確かめる（ないモデルは、使用量の見積もりと月の予算から漏れるため使わない）。"""
    if model not in PRICE_PER_MTOK:
        raise ValueError(f"{model} は {MODELS_FILE.name} の price にないモデルです（単価を足してから使ってください）")
    return model


def model_for(employee_id=None, override=None):
    """使うモデル。担当ごとのモデルが決まっている担当は、それを使う（override より優先）。

    override（--model の1回だけの切り替え）は、担当ごとのモデルがない担当だけに効く。
    """
    if employee_id in EMPLOYEE_MODEL:
        return EMPLOYEE_MODEL[employee_id]
    return check_model(override) if override is not None else DEFAULT_MODEL


def estimate_usd(model, input_tokens, output_tokens):
    """トークン数と単価からの見積額（キャッシュ割引は考えない。検索ツールなどの料金は入らない）。単価が未登録なら None。"""
    if model not in PRICE_PER_MTOK:
        return None
    price_in, _, price_out = PRICE_PER_MTOK[model]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
