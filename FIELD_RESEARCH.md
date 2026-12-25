# なずなの現場調査

分離型企画会議で発散済みのJSONに公開記事の要約と見立てを追加する。`staff diverge --execute` のあとに、なずなが検索の言葉を1つ考えて表示し、「検索する・書き直す・調べない」を聞く（答えるまで検索に送らない。画面で答えられない実行では検索せず、続きの `staff research` のコマンドを表示する。失敗しても発散資料は残る）。下の `staff research` は、あとから調べるとき・調べ直すときに使う。一括会議（staff plan）は自動検索しない。

    python3 -m murel.planning.sessions research \
      --from ~/review-ideas/library-app.json \
      --query '図書館をよく使う人の体験談 予約 返却 困ったこと note ブログ' \
      --out ~/review-ideas/library-app-field.json --execute

    python3 -m murel.planning.sessions converge \
      --from ~/review-ideas/library-app-field.json \
      --mode balanced --execute

実行フラグを外せば計画だけ。researchはGitHubに投稿しない。convergeの --execute を --publish owner/repo 3 に替えれば非公開PRへ投稿。投稿前に要約、出典、議題と原案の公開範囲を確認する。--execute 後の --publish は再生成を伴う。

## 情報の扱い

- 検索リクエストの入力は --query（1行300字以内）。外部検索可能な語だけを書き、氏名、秘密、未公開の案件名を含めない。
- 見立ての生成では議題・本筋・原案と体験談の要約を通常のOpenAI APIへ渡す。ぽんの再実行はない。
- 調査結果と発散原案を新規JSONに保存し、旧見立ては原本に残す。再調査時は新規ファイルに最新の調査だけを含める。収束の3名には各要約とS番号を渡す。番号はその調査資料内だけで有効。
- 公開投稿は統計でも実地インタビューでもない。要約の正確性、日付、当事者性、S番号の対応は引用リンク先で人間が確認する。外部からのJSONを信頼しない。
- 出典URLはAPIの引用注釈から取得。引用のない行を除外。検索未完了、引用なし、形式外だけの場合は中止する。原本は使える。検索語を広げるか変えて再試行する。

## 費用と保守

- staff research は API最大2回（Web検索付き応答1回＋見立て1回）。発散のあとの調査は、検索の言葉を考える1回を足して最大3回（発散の実行前の表示と上限の確認に入る）。検索ツールは1応答で最大1呼び出し。内部の検索語数ではない。別途ツール料金が生じ得る。台帳はAPI応答単位で記録し、金額はOpenAIで確認。失敗時にも料金が発生し得る。
- 既定の検索モデルは config/models.json の default_model。Web検索非対応・モデル制限・HTTP 400等では権限とモデル仕様を確認し、--search-model で利用可能なResponses APIのweb_search対応モデルを明示。自動再試行なし。
- murel/research/field.py の RULE は検索・要約指示、SEARCH_LIMIT はこれから検索するときのツール上限（1）、LIMIT は保存済みの記録で認める回数（3）、QUERY_TASK は検索の言葉を考える指示（個人名・秘密・未公開の案件名を入れない）、extract は引用位置との対応付け。murel/planning/sessions.py の add_research が検索と見立てを生成（do_research と、発散のあとの offer_research が使う）。murel/planning/collaboration.py の converge が資料を再利用。murel/planning/ask.py は資料がある時だけ想像扱いを解除。
- murel-ideas-v1 は従来形式。murel-ideas-field-v1 は snapshot.research に調査時刻（UTC）、ツール呼び出し数、最大3件の要約・題名・リンクを格納。旧版のCLIでは調査版は開けない。分離型の議題のみ複数行・2000文字に対応。murel/planning/meeting.py は変更しない。
- 確認は python3 -m unittest discover -s tests 。検索部分はモック。実際のモデルの出力や記事内容は確認しない。

## 調査が止まったとき

「現場調査診断」の status は応答全体、reason は未完了理由、error はAPIエラーコード、search は完了数/呼び出し数、states はツール状態、text_chars は出力本文の文字数、citations は引用注釈数。本文やURLは診断に含めない。
検索のみ推論low・最大出力4096（推論含む）。未完了の回答を採用しない。応答全体が完了し検索が1件以上成功している時は、他の検索が失敗していても警告を出し、引用に対応する行のみ使用する。自動再試行なし。再実行は別料金になるので理由を確認する。
