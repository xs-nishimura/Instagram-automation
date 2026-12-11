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
5. サービスアカウントのメールアドレス（`instagram-autopost@〜.iam.gserviceaccount.com`）をコピーします。

> 会社の組織ポリシーで「サービスアカウントキーの作成」が禁止されているため、鍵（JSON）は作りません。
> 代わりに、GitHub Actions からパスワードなしでログインする「Workload Identity 連携」を使います（手順3）。

## 2. スプレッドシートと画像フォルダを共有する
共有ドライブの「Instagram_自動化ツール」フォルダで、次のように共有します。

| 対象 | 共有相手 | 権限 |
|---|---|---|
| スプレッドシート「Instagram投稿管理」 | サービスアカウントのメールアドレス | 編集者 |
| フォルダ「投稿画像」 | サービスアカウントのメールアドレス | 閲覧者 |

> 「組織外のユーザーとは共有できません」と表示された場合は、Google Workspaceの管理者に、
> サービスアカウント（gserviceaccount.com）との共有を許可してもらうか、共有ドライブのメンバーに追加してもらってください。

## 3. GitHubから鍵なしでログインできるようにする（Workload Identity 連携）
Google Cloud 画面右上の「Cloud Shell をアクティブにする」（ >_ のアイコン）を押し、下の黒い画面に次を貼り付けて Enter。

```bash
PROJECT_ID=instagram-autopost-517201
REPO=xs-nishimura/Instagram-automation
SA=instagram-autopost@$PROJECT_ID.iam.gserviceaccount.com
gcloud config set project $PROJECT_ID
gcloud services enable iamcredentials.googleapis.com sts.googleapis.com
gcloud iam workload-identity-pools create github --location=global --display-name="GitHub"
gcloud iam workload-identity-pools providers create-oidc github-repo --location=global --workload-identity-pool=github --display-name="GitHub repo" --issuer-uri="https://token.actions.githubusercontent.com" --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" --attribute-condition="assertion.repository=='$REPO'"
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
gcloud iam service-accounts add-iam-policy-binding $SA --role=roles/iam.workloadIdentityUser --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$REPO"
echo "GCP_WORKLOAD_IDENTITY_PROVIDER = projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/providers/github-repo"
```

最後に表示される `projects/…/providers/github-repo` を、手順4で登録します。

## 4. GitHubに登録する
GitHubリポジトリの **Settings → Secrets and variables → Actions → Variables タブ** で登録します（秘密情報ではありません）。

| 名前 | 値 |
|---|---|
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | 手順3の最後に表示された `projects/…/providers/github-repo` |
| `SPREADSHEET_ID` | （スプレッドシートのURLの /d/ と /edit の間の文字） |

> リポジトリ名を変えたときは、手順3をやり直してください（ログインできるリポジトリを名前で限定しているため）。
