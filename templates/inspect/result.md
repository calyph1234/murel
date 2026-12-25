---
名前: inspect/result
使う場所: murel/review/inspection.py の to_markdown（設計点検の結果の全体）
使える変数は staff templates inspect/result で見る
---
# 設計点検：{{employee_name}}（{{employee_specialty}}・{{employee_id}}）

- 対象: {{target}}
- コミット: {{commit}}
- 日付: {{date}}
- モデル: {{model}}

## 調べた範囲

- 見たファイル: {{scope}}
- テスト: {{test_count}}
- 読んだファイル: {{read_file_list}}
- 読まなかったファイル: {{omitted_file_list}}

## まとめ

{{summary}}

{{no_change_section}}

## 提案（確かめた事実にもとづくもの）

{{checked_finding_list}}

## 要確認の候補（確かめていない前提があるもの）

{{needs_check_finding_list}}

{{withdrawn_section}}

AIによる提案です。実施は人間の承認後に、機能追加とは別の PR で行ってください。
