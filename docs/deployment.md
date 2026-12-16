# デプロイガイド

更新日: 2026-12-16

## 構成1: GitHub Pages

### 必要なGitHub Secrets

| Secret名 | 説明 |
|---------|------|
| `SUPABASE_URL` | SupabaseプロジェクトURL |
| `SUPABASE_SECRET_KEYS` | ビルド時に公開用データを読み取る Supabase Secret key |

### デプロイ手順

1. GitHubリポジトリの Settings > Pages で GitHub Actionsをソースに設定
2. 上記Secretsを設定
3. `main`ブランチへの `apps/web-static/**` または `packages/**` の変更、毎日のスケジュール、または `main` を対象にした手動実行でデプロイ（他ブランチの手動実行はビルドのみ）

`deploy-pages.yml` は Actions runner 上で `SUPABASE_URL` と `SUPABASE_SECRET_KEYS` を使い、Supabase から試合情報・成績を読み取って公開用 JSON を生成します。その JSON を含む静的サイトを GitHub Pages へデプロイします。ブラウザーは Supabase に接続せず、公開済みの静的 JSON を読み込みます。Supabase Secret はビルド時の環境変数として使い、ブラウザー向け成果物に含めません。

リポジトリサイトの想定URLは `https://tj-999-comp.github.io/B_Stats_Site/` で、Next.js の `basePath` は `/B_Stats_Site` です。

試合情報・成績は公開してよい情報として扱い、ログインなしで誰でもサイトと JSON を見られる状態を維持します。CI の内部ビルド成果物に JSON があるだけなら公開されませんが、現行 workflow は `apps/web-static/out` 全体を Pages にアップロードし、ブラウザーは `/data/*.json` を直接読み込みます。そのため `out` に含まれる試合データ JSON は Pages の公開 URL から取得できます。GitHub Pages にはファイル単位のアクセス制御がありません。表示内容をブラウザーへ届ける以上、閲覧者が開発者ツールなどで確認・保存することもできます。

この公開範囲を許容し、GitHub Pages の現在の配信方式を継続します。試合情報・成績を公開できること、ログイン機能を追加しないことを理由とします。別の配信方式へ移行する実装 Issue は作成しません。

リポジトリの現在の可視性は public です。2026-12-16 に GitHub Pages API で `public: true`、公開方式 `workflow`、HTTPS 強制有効を確認しました。最新の Pages workflow は 2026-12-15 に成功しています。JSON URL への直接 HTTP 取得は実行環境の DNS 解決に失敗して未確認ですが、サイト設定と workflow の成果物から JSON は公開対象です。Pages の private 公開は Enterprise Cloud を使う組織の private/internal repository 由来の project site が対象で、この個人アカウント所有のリポジトリでは利用できません。リポジトリを private にするだけで Pages の JSON を隠すこともできません。[GitHub Pages の private 公開](https://docs.github.com/en/enterprise-cloud@latest/pages/getting-started-with-github-pages/about-privately-published-github-pages-sites)

DBが更新されても、Pages 上の表示データは次回の静的データ生成・デプロイ後に更新されます。RLSを変更する場合は、Web実装とは別のDB作業としてバックアップ・検証・修正・ロールバックの手順を用意する。

## 構成2: Vercel

### 必要なGitHub Secrets

| Secret名 | 説明 |
|---------|------|
| `VERCEL_TOKEN` | VercelのAPIトークン |
| `VERCEL_ORG_ID` | Vercel組織ID |
| `VERCEL_PROJECT_ID` | VercelプロジェクトID |

### デプロイ手順

1. [Vercel](https://vercel.com) でプロジェクトを作成
2. Vercel側で環境変数を設定
   - `NEXT_PUBLIC_SUPABASE_URL`（値は `SUPABASE_URL` と同じ）
   - `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`（値は `SUPABASE_PUBLISHABLE_KEYS` と同じ）
3. 上記GitHub Secretsを設定
4. `main`ブランチへのプッシュで自動デプロイ（`apps/web-vercel/`変更時）

`deploy-vercel.yml`はGitHub SecretのVercel認証情報だけを使います。Supabaseの`NEXT_PUBLIC_SUPABASE_URL`と`NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`は、Vercelプロジェクト側の環境変数として設定します。

## スクレイパーの自動実行

### 必要なGitHub Secrets

| Secret名 | 説明 |
|---------|------|
| `SUPABASE_URL` | SupabaseプロジェクトURL |
| `SUPABASE_SECRET_KEYS` | Supabaseシークレットキー |

現行の`scrape.yml`は`workflow_dispatch`だけで、定期実行は設定されていません。手動実行はGitHub ActionsのWorkflow dispatchから可能です。

### Supabaseマイグレーション

| Secret名 | 用途 |
|---|---|
| `SUPABASE_DB_PASSSWORD` | `migrate.yml`の`PGPASSWORD`。現行workflowが参照するSecret名を綴りどおり記載 |

`SUPABASE_DB_PASSSWORD`は既存のGitHub Secret名で、`PASSWORD`ではありません。改名する場合はSecret登録、workflow、手動実行手順を同時に切り替える必要があるため、このIssueでは本番Secretを変更しません。

## 作業記録の手動公開要求

公開要求は`.github/workflows/request-publish.yml`のmainへの`work-records/**` push、またはWorkflow dispatchから実行します。検証済みの固定commit SHAと、`publish: true`の対象basenameを指定してください。公開先`sandbox-pages`へのdispatchは、`PUBLISH_APP_ID`と`PUBLISH_APP_PRIVATE_KEY`が両方登録されている場合はGitHub App installation token、それ以外は既存の`SANDBOX_PAGES_DISPATCH_TOKEN`（Fine-grained PAT）を使います。GitHub Appは`sandbox-pages`だけを対象にActions writeを要求し、PATは`sandbox-pages`だけに限定してActionsのRead and writeだけを付与します。どちらもContents writeは付与しません。GitHub App Secretの登録、公開先へのinstall、手動・push起点のE2E、旧PATの失効は管理者の確認後に行います。期限、rotation、失効手順は[`docs/workflows.md`](workflows.md)に記録しています。
