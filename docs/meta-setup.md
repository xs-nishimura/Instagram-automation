# Metaアプリの作成とトークン取得（最初に1回だけ）

ブラウザだけで作業できます。所要時間は30分ほどです。
Meta側の画面は時々変わるため、ボタン名が少し違うことがあります。

## 準備するもの
- InstagramのビジネスアカウントとFacebookページが連携済みであること（済んでいます）
- そのFacebookページの管理者になっている、個人のFacebookアカウント

---

## 1. Meta for Developers に登録してアプリを作る
1. https://developers.facebook.com/ に、Facebookページ管理者の個人アカウントでログインします。
   初めての場合は「スタート」から開発者登録をします（電話番号かクレジットカードでの本人確認があります）。
2. 「マイアプリ」→「アプリを作成」を押します。
3. アプリ名を入力します（例：`自社Instagram自動投稿`）。
4. ユースケースは **「その他」** を選び、アプリタイプは **「ビジネス」** を選びます。
   （「Instagramでメッセージとコンテンツを管理」が表示される場合は、そちらでも構いません。）
5. 作成後、左のメニューの「アプリの設定」→「ベーシック」で次の2つを確認し、メモします。
   - **アプリID**
   - **app secret**（「表示」を押すと見られます。他人には見せないでください）

> アプリは「開発モード」のままで使えます。自社アカウントだけに投稿するなら、Metaの審査（App Review）は不要です。

## 2. 権限つきのアクセストークンを作る
1. https://developers.facebook.com/tools/explorer/ （グラフAPIエクスプローラ）を開きます。
2. 右側の「Metaアプリ」で、手順1で作ったアプリを選びます。
3. 「ユーザーまたはページ」で **「ユーザーアクセストークン」** を選びます。
4. 「許可を追加」で次の6つにチェックを入れます。
   - `pages_show_list`
   - `pages_read_engagement`
   - `instagram_basic`
   - `instagram_content_publish`
   - `instagram_manage_insights`（ダッシュボード用）
   - `business_management`
5. 「Generate Access Token」を押します。ログイン画面が出たら、**対象のFacebookページとInstagramアカウントを選んで** 許可します。

## 3. 期限のないトークンに変える
2.で作ったトークンは1〜2時間で切れます。次の手順で、期限のない「ページアクセストークン」に変えます。

1. グラフAPIエクスプローラのトークン欄の左にある「ⓘ」→「アクセストークンツールで開く」を押します。
   （または https://developers.facebook.com/tools/debug/accesstoken/ にトークンを貼り付けて「デバッグ」）
2. 下のほうにある **「アクセストークンを延長」** を押し、表示された長いトークンをコピーします（約60日有効）。
3. グラフAPIエクスプローラに戻り、トークン欄に今コピーしたトークンを貼り付けます。
4. 上の入力欄に次の文字を入れて「送信」を押します。
   ```
   me/accounts?fields=name,access_token,instagram_business_account{id,username}
   ```
5. 結果の中から自社のFacebookページを探し、次の2つをメモします。
   - `access_token` の値 → **IG_ACCESS_TOKEN**（これが期限のないページアクセストークンです）
   - `instagram_business_account` の中の `id` → **IG_USER_ID**（数字17桁ほど）

> 確認：手順1のアクセストークンツールで `IG_ACCESS_TOKEN` を調べ、「有効期限: なし（Never）」と出ればOKです。
> Facebookのパスワードを変えた場合や、アプリの権限を外した場合は無効になるため、もう一度この手順で作り直してください。

---

### （参考）パソコンにPythonが入っている場合
手順2のトークンを用意したうえで次を実行すると、手順3を自動で行えます。
```bash
pip install -r requirements.txt
python -m autopost setup-token
```
