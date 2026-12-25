# 技術設計

## 段と、依存の向き

`murel/` の部品を4つの段に分け、下の段から上の段を使わない。決まりは `lint_rules.json` に書き、`staff lint` が調べる。

| 段 | 部品 | 役割 |
|---|---|---|
| 入口 | `cli`、`interactive` | コマンドと対話式。入力を受け取り、仕事の部品を起動する |
| 仕事 | `review`、`planning`、`research`、`lint` | レビュー、会議・企画、現場調査、機械のチェック |
| 外とつなぐ・記録 | `integrations`、`operations`、`profiles` | GitHub・OpenAI との通信、台帳とその保全、操作の設定 |
| 土台 | `employees`、`pricing`、`templates`、`paths`、`text` | 社員名簿、モデルと単価、テンプレート、場所、文字の処理 |

## 分けて置いているもの

- **人と仕事**：性格は `config/employees.json`、見る所は `config/review_viewpoints.json`、だれがやるかは `config/review_lineup.json` と `config/casting.json`。担当を替えても、コードは直さない。
- **社員とモデル**：社員は ID で区別し、どのモデルで動くかは `config/models.json` に書く。モデルを替えても、性格や担当は変わらない。
- **機械と AI**：引数の食い違い、依存の向き、関数の長さなど、機械で分かることは AI に聞かない。調べた結果を、必要な担当にだけ渡す（`murel/review/material.py`、`murel/review/fact/`）。
- **計画と実行**：何も付けなければ計画だけ。AI を呼ぶ前に、入力の大きさ・権限・残りの回数を確かめる。

## 安全のための決まり

- AI の答えは、決まった形と、差分にある行への指摘かを確かめてから投稿する。
- 規約（AGENTS.md など）は、PR のコードではなく、比べる相手のコミットから読む。PR の側で書き替えても、レビューの決まりは変わらない。
- レビューするコードは読むだけで、実行しない。
- GitHub の PR を扱うのは、非公開リポジトリだけ。
- コードの変更、PR の承認、マージはしない。
- 呼び出しの前に、台帳で1回分の枠を取る。失敗しても枠は返さない（使った回数を少なく数えないため）。

## 外部の部品

Python の標準ライブラリだけで動く。AI のサービスとの通信は `murel/integrations/openai_api.py` にまとめている。
