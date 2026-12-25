---
名前: inspect/first-pass
使う場所: murel/review/inspection.py の build_request（1回目の指示）
使える変数は staff templates inspect/first-pass で見る
---
これは1回目です。digest から候補を最低{{min_candidates}}件挙げ（{{min_candidates}}件に満たない場合は、その理由を no_change_reason に書く）、確かめるために読みたいファイルを read_files に最大{{max_read_files}}件書いてください。
read_files は、コード（.py など）を資料（.md など）より優先してください。削除・統合の候補は、用途と使用箇所を確かめられるファイルを優先してください。
