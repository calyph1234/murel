# 保守・変更ガイド

このツールを直す人（人間・AI）向けの資料です。使い方は [使い方](docs/使い方.md)、組み立ては [技術設計](ARCHITECTURE.md) を見てください。

## まず覚えること

- 名前・性格・担当・企画の方針は、原則として JSON（`config/`）だけで変えられる。会議の順序、発言の欄、AI の呼び出し回数、表示は Python 側。
- 何も付けなければ計画だけ（無料）。`--execute` は AI を使って画面に出す、`--publish` は GitHub に投稿する（どちらも有料）。モジュールを直接動かすときの `--dry-run` は、AI を呼ぶので有料。
- 会議の決裁は提案にすぎない。承認、マージ、実装は、自動では行わない。
- 企画の「現場の声」は AI の仮説で、実際の利用者への調査ではない。
- GitHub の PR を扱うコマンドは、非公開リポジトリだけで動く。公開リポジトリでは、だれでも PR を出せるため、わざと止めている。ローカルのブランチのレビュー（`staff lineup --local`）は GitHub を見ないので、この確認がなく、公開リポジトリでも使える。

## 直すときの流れ

1. ブランチを作って直す。main には直接 push しない。
2. 無料の確認をする。

```bash
python3 -m unittest discover -s tests
staff lint --path .    # 機械のチェック（コミット済みのファイルを見る）
```

3. `staff lineup --local . --execute` で、社員に見てもらう（有料）。
4. 指摘を読んで、正しいものだけ直す。AI が何人賛成しても、前提がまちがっていることがある。
5. PR を作り、人間がマージする。

テストはモックと一時的な台帳を使い、AI や GitHub は呼ばない。AI の発想の品質は、テストでは確かめられない。企画や会議の指示を変えたときは、同じ議題・seed・モードで、一度に1項目だけ変えて比べる。

## 変更したいことからファイルを探す

| 変更したいこと | 編集ファイル・位置 |
|---|---|
| 名前、専門、性格・話し方（traits）、在籍・権限 | config/employees.json |
| 協働企画の担当者、役割ごとの視点、モード | config/planning_profiles.json |
| ぽんの発想方式、発想の起点、自由発想のプロンプト | config/workshop_profiles.json |
| 通常会議の人数・巡数・必ず席を取る社員・ゲスト | config/meeting_rules.json |
| 設計点検の担当・反論の既定の相手・判定役（配役） | config/casting.json の inspect（読むのは murel/employees/casting.py） |
| 自動コードレビューの人員配置 | config/team_rules.json |
| 普段のレビューの顔ぶれ・順番・条件つきで呼ぶ担当（しずく） | config/review_lineup.json（呼ぶ条件は patterns：ファイル名、keywords：追加した行の言葉） |
| 機械のチェック（staff lint）の調べ役 | murel/lint/。言語ごとの調べ役は check・signatures・parts・dependencies・stub_map・file_edges を持つモジュールで、murel/lint/run.py の CHECKER に並べる（今は Python だけ。murel/lint/python.py）。依存の向きの判定は言語によらず murel/lint/dependency.py、段のルールは lint_rules.json |
| 設計点検（あずき・きなこ）の指示文と結果の文面 | templates/inspect/ の Markdown（{{変数名}} で差し込む。使える変数は `staff templates 名前` で見る。一覧の正本は murel/review/inspection.py の TEMPLATE_VARIABLES。試し方は docs/使い方.md の「文面を試す」） |
| 設計点検の構造の要約・対決の指示 | murel/review/inspection.py の build_digest / DEBATE_INSTRUCTIONS、依存の循環と影響の広さは murel/review/dependency_fact.py（モデルは config/models.json） |
| モデル・単価・担当ごとのモデル | config/models.json（読むのは murel/pricing.py） |
| レビューの AI に渡す、機械のチェックの結果とまわりの目次 | murel/review/material.py（件数の上限 MAX_LINT_FINDINGS）、PR の時点のコードの取得は murel/integrations/github_archive.py |
| 担当に渡す、機械で調べた事実（長い関数の中身など） | murel/review/fact/（調べることごとに1ファイル。足し方は __init__.py の説明）。だれに渡すかは config/review_viewpoints.json の fact_list |
| レビュー後の言い合いの指示・投稿するアカウント（参加者は今のコミットをレビューした担当、順番は config/review_lineup.json） | murel/review/argue.py の INSTRUCTIONS / posting_token |
| レビューで守らせる規約（命名の決まりなど） | AGENTS.md（Bot が規約として読む。24KBまで） |
| レビュー担当ごとの観点と命名の好み | config/review_viewpoints.json（社員IDごとに viewpoint は必須、naming と naming_rules は任意。命名の決まりの担当は naming_rules: true、最後に実行する担当は last_reviewer: true。「意見：」を info で3件まで言える担当は opinions: true。分担は AGENTS.md） |
| AI全体の働き方の基本理念 | PRINCIPLES.md |
| 1日・月・同時稼働の制限 | config/work_limits.json |
| 上記の設定可能最大値 | murel/operations/usage.py の CEILINGS、tests/test_review_usage.py |
| 共通モデル・レビュー専用プロンプト | config/models.json（モデル）、murel/review/ai.py の INSTRUCTIONS（プロンプト） |
| 協働企画のフェーズ、各人の担当指示・情報共有・出力 | murel/planning/collaboration.py の conduct() |
| 企画の共通APIリクエストと出力検証 | murel/planning/ask.py の ask() |
| 発散の決まり（発散中のルール・ジョーカーの型・移植の元ネタ・プロンプトの初期値） | murel/planning/brainstorm.py |
| 通常会議のロジック（進行・AIへの依頼・会議録） | murel/planning/meeting.py |
| 会議の議題の組み立てと検証 | murel/planning/topic.py |
| 会議と GitHub のやり取り（PR確認・資料・投稿済み判定） | murel/planning/meeting_github.py |
| 会議録の保存・AI利用枠の確認 | murel/planning/meeting_store.py |
| API利用量の集計 | murel/operations/usage.py |
| 台帳のバックアップ・復元 | murel/operations/backup.py |
| 対話式（`staff` を引数なしで起動）の質問・メニュー | murel/interactive.py（説明は docs/対話式の説明書.md） |
| GitHub認証・レビュー処理・投稿 | murel/review/engine.py、murel/review/publish.py |
| PR差分、規約取得、レビューの検証 | murel/review/diff.py、murel/review/context.py、murel/review/validation.py |

## 普段のレビューの仕組み

- 顔ぶれと順番は `config/review_lineup.json`。すみれは最後に実行し、既出の指摘を重ねない。しずくは、ファイル名か追加した行の言葉が安全に関わるときだけ入る。同じ担当・同じコミットには、二重に投稿しない。
- 読めないファイルと自動で作られたファイルは、AI に渡す前に `murel/review/skip.py` が外す（一覧は `config/review_skip.json`）。読めるファイルが1つもなければ、AI を呼ばずに止める。
- 入力は 96KB まで（`murel/review/ai.py` の `MAX_REVIEW_INPUT_BYTES`。会議などは 48KB）。超えるときに省く順番は [操作リファレンス](docs/操作リファレンス.md)。1ファイルだけでも超えるか、テストと資料しか残らないときは止める。
- まめの総評が空でも止めない（指摘があれば「（総評なし）」で投稿、どちらも空なら見送り）。
- 言い合い（`staff argue`）は、全員が共通の Bot として投稿する。切り替え先は `murel/review/argue.py` の `posting_token`。

## 社員をカスタマイズする

以下は、`config/employees.json` 足す社員1件の例。既存の employees 配列に加える（ファイル全体を置き換えない）。

```json
{
  "version": 2,
  "id": "0016",
  "name": "あんず",
  "specialty": "デザイン",
  "personality": "身近な感覚や見た目の意味を考える。率直だが人を責めない。",
  "focus": "使う人の感情、操作の手触り、体験の一貫性",
  "traits": {"communication_style": ["やわらかい丁寧語。"]},
  "permissions": ["discuss", "propose"],
  "active": true
}
```

全員がこの形（`"version": 2`）。`traits`（価値観・考え方の癖・話し方など）は省略できる。人格は、この1か所にまとめている（会議用の別ファイルはない）。

| 権限 | 意味 |
|---|---|
| review | コードレビュー |
| discuss | 会議に参加 |
| propose | 提案（協働企画の決裁担当以外は discuss と propose が必要） |
| decide | 会議の最終提案を決定（GitHubの承認・マージ権限ではない） |

IDは4桁の文字列、重複・再使用禁止。名前は重複可。退職は active を false にする。在籍上限は名簿の max_active（最大15人）、記録総数最大100人。personality と focus は1〜500文字、名前・専門は1〜40文字。traits の各項目は1〜3件、各120字以内。投稿や会議録には名前だけが出る（社員の見分けは投稿の先頭の印）。ID と専門は `staff employees` の名簿で見る。

**採用しただけでは自動参加しない。** config/planning_profiles.json の roles、config/team_rules.json、config/meeting_rules.json で配置を選ぶ。無効化する前に担当ルールのIDを変更する。

```bash
python3 -m json.tool config/employees.json >/dev/null
python3 -m murel.employees.registry
```

## 企画を調整する

### config/planning_profiles.json

- roles：joker、analyst、field、harmonizer、architect、leader の6役に社員IDを割り当てる。
- focus：役割ごとの企画専用の視点（1〜500文字）。共通人格は config/employees.json、ぽんの視点だけは config/workshop_profiles.json の profiles が使われる。
- modes：各モードの評価方針（1〜500文字）。
- default_mode：起動時の既定値。

例えば全体の独創性を弱めるなら、default_mode を practical に変える。なずなの現場視点を変えるなら focus.field を編集する。企画フローそのものを変える場合はJSONではなく murel/planning/collaboration.py。

planning-v3 の順序：

1. こはくが議題の本筋・別の解釈・不明点を分析。
2. ぽんが先行分析を見ずに独立発想（通常7案、最大3回）。
3. なずなが原案と本筋を読み、現場の見立てだけを発言。
4. ぺこ（harmonizer）が3候補と field_response（現場意見への応答）を作る。
5. もちゅ（architect）が3候補を構造化し、field_response（具体化した点）を返す。
6. すみれが候補と双方の応答を見て決裁。多数決ではない。

practicalでは2を省略、ぺこが本筋・現場見立てから3候補を作る。各発言はAI自身の説明で、実際に効果があったという証拠ではない。

### config/workshop_profiles.json（ぽんの発想）

決まりのコードは murel/planning/brainstorm.py、調整はまずこのファイルの設定で行う。

- profiles["0005"]：ぽんの発想の視点。
- joker_prompt：ぽん専用プロンプト。
- ideation_prompt：発散時の共通プロンプト。
- joker_routes：7枠、free（自由）、transfer（異分野の本質移植）、reframe（議題の再定義）、purpose（目的を疑う）。
- transfer_rules：分野名 domain と任意の参考 mechanism。分野名の重複不可。
- core_prompt：移植元の本質を抽出する指示。
- core_use_hint：既定false。trueの場合はmechanismも抽出時に渡す。
- seats、joker、count：ぽんの案の数を決める。count（3〜21）を seats の3人で分けた、ぽんの分だけを使う（初期7案）。

### 基本理念

`PRINCIPLES.md` は、企画の共通の指針（6,000バイト以内）。権限や予算は変えない。社員の人格（traits を含む）は、レビュー・会議・企画のどれにも渡る。

## 予算・回数の制限

実際の制限は `config/work_limits.json`。

`murel/operations/usage.py` の CEILINGS は設定可能な最大値（今は 同時3・日300・月2000 で、`config/work_limits.json` と同じ）。JSON だけでは CEILINGS を超えられない。最大値を変えるときは tests/test_review_usage.py の test_policy_ceiling と本節の説明も変更する。300回を超える設定が必要でも、無制限にはせず、実費と利用状況を確認して新しい上限を決める。設定変更はBotを停止して行う。

```bash
python3 -m murel.operations.usage
python3 -c 'from murel.operations.usage import read_limits; print(read_limits())'
```

- 通常企画の最大8回分（practicalは5回）の残り枠がないと、開始前に止まる。日次と月次の両方を確認する。
- 開始前の確認は一括予約ではない。並行作業で残り枠が減ると途中で停止する。
- エラー、タイムアウト、強制終了でも予約した回数は消費済み。
- 日本時間で日次・月次を集計する。
- API費用は回数だけで決まらず入出力等による。OpenAI管理画面で実額を確認する。
- OpenAI側のプロジェクト・キーにも、金額の上限を設定する。上限反映に遅延があり得る。

## よくあるエラー

| エラー・症状 | 確認・対応 |
|---|---|
| 稼働上限の設定が不正 | JSON構文、整数か、キー3個が正しいか、CEILINGS以下か |
| 最大8回分の利用枠を確保できません | `staff usage` で日次・月次の残り確認。日次上限だけ増やしても月間不足は解消しない |
| 同時稼働の上限 | 実行中のBotが終わるまで待つ。ロックファイルを消さない |
| 投稿済みのためスキップ | 正常な重複防止。別議題・別seed、または --dry-run |
| 配置計画だけ表示 | --publish または --dry-run を追加。いずれもAPI課金あり |
| 社員が不在または権限不足 | active、ID、permissions、各配置設定を確認 |
| PRが開いていません／更新されました | OPENな非公開PRと最新コミットで再実行 |
| 期待するコミットが反映されていません | push先ブランチとPR head/base SHAを確認 |
| OpenAI API error: 401/403 | キーの期限・権限・所属プロジェクト・モデル利用可否を確認 |
| OpenAI API error: 429 | OpenAI側のクレジット、予算、レート制限を確認。無限再試行しない |
| 発言が完了しませんでした／形式不正 | 出力上限、応答形式、プロンプトの長さを確認。回数台帳には記録される場合がある |
| GitHub 401/403/404 | Appインストール対象、トークン、PRの権限・存在を確認 |
| Pythonのテスト失敗 | 失敗したテスト名・ログ確認。テストを削除して通さない |

## 今の制約

- 社員の名簿やモードは JSON で変えられるが、新しいフェーズや任意の人数の編成は、Python の改修が要る。
- 重複の判定と投稿は、ひとまとまりの処理ではない。同じ PR・議題を同時に実行しない。
- 協働企画は、PR の差分や過去の会議をモデルに渡さない。必要な条件は議題に書く。
- GitHub の折りたたみ表示は、見た目の整理で、隠す仕組みではない。秘密や個人情報を議題に入れない。
- 社員ごとの GitHub App（`--employee-app`）は試作で、すみれとしずくだけが対象。
- コミットメッセージは変更の内容を書き、社員名や App 名に頼らない。担当の記録が要るときは、変わらない社員 ID を使う。
- 台帳のバックアップと PC の移行は、[操作リファレンス](docs/操作リファレンス.md) の「PCの移行・利用台帳のバックアップ」。
