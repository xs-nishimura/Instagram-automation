# Googleスプレッドシート・ドライブとの接続（最初に1回だけ）

ツールは「サービスアカウント」という、ツール専用のGoogleアカウントでスプレッドシートと画像フォルダを読み書きします。
個人のアカウントに依存しないため、担当者が変わっても止まりません。

## 1. Google Cloud でサービスアカウントを作る
1. https://console.cloud.google.com/ に会社のGoogleアカウントでログインします。
2. 画面上部のプロジェクト選択から「新しいプロジェクト」を作ります（名前の例：`instagram-autopost`）。
3. 左メニュー「APIとサービス」→「ライブラリ」で、次の2つを検索して「有効にする」を押します。
   - **Google Sheets API**
   - **Google Drive API**
4. 左メニュー「IAMと管理」→「サービスアカウント」→「サービスアカウントを作成」。
   - 名前：`instagram-autopost`（ロールの付与は不要です。「完了」で閉じます）
5. 作成したサービスアカウントを開き、「鍵」タブ →「キーを追加」→「新しい鍵を作成」→ **JSON** →「作成」。
   JSONファイルがダウンロードされます。**これはパスワードと同じなので、共有ドライブやチャットに置かないでください。**
6. サービスアカウントのメールアドレス（`instagram-autopost@〜.iam.gserviceaccount.com`）をコピーします。

## 2. スプレッドシートと画像フォルダを共有する
共有ドライブの「Instagram_自動化ツール」フォルダで、次のように共有します。

| 対象 | 共有相手 | 権限 |
|---|---|---|
| スプレッドシート「Instagram投稿管理」 | サービスアカウントのメールアドレス | 編集者 |
| フォルダ「投稿画像」 | サービスアカウントのメールアドレス | 閲覧者 |

> 「組織外のユーザーとは共有できません」と表示された場合は、Google Workspaceの管理者に、
> サービスアカウント（gserviceaccount.com）との共有を許可してもらうか、共有ドライブのメンバーに追加してもらってください。

## 3. GitHubに登録する
GitHubリポジトリの **Settings → Secrets and variables → Actions** で登録します。

| 種類 | 名前 | 値 |
|---|---|---|
| Secret | `GOOGLE_SERVICE_ACCOUNT_JSON` | 手順1-5のJSONファイルの中身をすべて貼り付け |
| Variable（Variablesタブ） | `SPREADSHEET_ID` | `1XzYDT-a3CQPrAXw-bC8qv9EoBV-ABoemmEk4e6AMXDk` |

登録したら、手元のJSONファイルは削除してかまいません（再発行できます）。
