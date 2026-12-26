# セキュリティの問題を見つけたら

公開の Issue や PR には書かず、GitHub の非公開の報告機能で知らせてください。

1. このリポジトリの [報告の画面](https://github.com/calyph1234/murel/security/advisories/new) を開く（GitHub のアカウントが必要）
2. 起こること、再現の手順、使ったコミットを書いて送る

報告は、公開の Issue とは別に扱われます。仕組みや見られる範囲は、[GitHub の説明](https://docs.github.com/ja/code-security/security-advisories/guidance-on-reporting-and-writing/privately-reporting-a-security-vulnerability) を見てください。

## 知らせてほしいこと

- API キーや GitHub App の秘密鍵が、画面・ファイル・投稿・AI への送信内容に出てしまう
- README の「外部に送る情報」にない情報が、外部に送られる
- 公開リポジトリの PR で、AI の呼び出しや投稿ができてしまう
- レビューするコードや PR の文章で、利用者の PC のコマンドを動かせたり、ファイルを書き換えられたりする

AI の指摘の間違いや見落とし、ふつうの不具合は、公開の Issue で大丈夫です。

## 書かないでほしいこと

ログやコードを添付する際は、API キー、秘密鍵、個人情報などが含まれていないか確認してください。再現にはダミーの情報を使ってください。

キーを誤って公開した場合は、まず発行元で無効化してください。投稿を削除しても、すでに第三者に取得されている可能性があります。

## 対応について

個人で作っているため、返事や修正の期限は約束できません。直すのは、原則として最新の `main` だけです。
