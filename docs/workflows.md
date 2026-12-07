# GitHub Actions ワークフロー解説

更新日: 2026-12-04

`.github/workflows/` 配下にある各 yml ファイルの内容を説明します。

## 認証方式の対応表

| workflow | 外部処理の認証方式 | 参照するSecret・token | 権限と対象 |
|---|---|---|---|
| `daily-scrape.yml` | B.LEAGUE公式サイトの公開HTTP、Supabase | GitHub Actions内蔵token、`SUPABASE_URL`、`SUPABASE_SECRET_KEYS` | scrapeは `contents: read`、JSON保存jobは `contents: write`、upsert jobはDB Secretを利用 |
| `scrape.yml` | Supabase Secret key | `SUPABASE_URL`、`SUPABASE_SECRET_KEYS` | Bリーグデータの取得・Supabase投入。server-side専用 |
| `migrate.yml` | PostgreSQL password | `SUPABASE_DB_PASSSWORD` | Supabase接続用。現行workflowのSecret名は綴りを含めこの表記 |
| `deploy-pages.yml` | GitHub Actions内蔵token、Pages OIDC | `GITHUB_TOKEN`、`SUPABASE_URL`、`SUPABASE_PUBLISHABLE_KEYS` | Pages artifactの公開とビルド時の公開キー。Contents writeは不要 |
| `deploy-vercel.yml` | Vercel token | `VERCEL_TOKEN`、`VERCEL_ORG_ID`、`VERCEL_PROJECT_ID` | Vercelへの本番デプロイ。Supabaseの`NEXT_PUBLIC_*`はVercel側の環境変数 |
| `request-publish.yml` | GitHub App installation token（設定時）またはFine-grained PAT（既存経路） | `PUBLISH_APP_ID`、`PUBLISH_APP_PRIVATE_KEY`、`SANDBOX_PAGES_DISPATCH_TOKEN` | GitHub Appは`sandbox-pages`だけを対象にActions write。PATは`sandbox-pages`のActions dispatchだけ。Contents writeは付与しない |
| `sandbox-pages/.github/workflows/accept-source.yml` | GitHub Actions内蔵token | dispatch元はBのPAT、workflow内は`github.token` | 公開先自身のcheckout・commit・Pages deploy。jobごとに権限を限定 |

この表はworkflowのソースコードが参照する名前と権限を示すもので、GitHub SettingsにSecretが登録されていること自体は確認しません。Secretの値、token、秘密鍵は表示・保存・記録しません。

Portfolio作業で使うGitHub App Installation tokenは、ローカルからIssue・PR・CIのGitHub APIを操作するための認証です。Actions workflowへ自動的に引き継がれるものではなく、`SANDBOX_PAGES_DISPATCH_TOKEN`の代替として設定済みとは扱いません。

ローカル用App tokenは最長1時間の短期tokenをコマンドごとに発行し、保存しません。秘密鍵のrotation・失効、Keychain確認、発行障害時の確認順は[`config/README.md`](../config/README.md)に従います。

## 2026-08-29 Secret名の登録確認

GitHub Actions Secretの登録状態は、値を取得せず、管理権限でSecret一覧APIの名前と更新日時だけを確認する。2026-08-29（JST）に `tj-999-comp/B_Stats_Site` の一覧を確認した結果は次のとおりである。`GITHUB_TOKEN` はGitHub Actionsの自動提供tokenであり、Secret一覧には含めない。

| 区分 | Secret名 | 一覧での状態 | workflow上の用途 |
|---|---|---|---|
| 登録済み | `SANDBOX_PAGES_DISPATCH_TOKEN` | 確認済み | 既存PAT経路の`sandbox-pages` workflow dispatch |
| 登録済み | `SUPABASE_DB_PASSSWORD` | 確認済み | `migrate.yml`のPostgreSQL接続 |
| 登録済み | `SUPABASE_PUBLISHABLE_KEYS` | 確認済み | `deploy-pages.yml`の公開キー |
| 登録済み | `SUPABASE_URL` | 確認済み | scraperとPages buildの接続先 |
| 旧名のみ登録 | `SUPABASE_SECRET_KEY` | 確認済み | 現行workflowは参照しない単数形 |
| 未登録 | `SUPABASE_SECRET_KEYS` | 一覧にない | `scrape.yml`のserver-side Secret key |
| 未登録 | `VERCEL_TOKEN` | 一覧にない | `deploy-vercel.yml`の本番デプロイ |
| 未登録 | `VERCEL_ORG_ID` | 一覧にない | `deploy-vercel.yml`の組織ID |
| 未登録 | `VERCEL_PROJECT_ID` | 一覧にない | `deploy-vercel.yml`のプロジェクトID |
| 未登録 | `PUBLISH_APP_ID` | 一覧にない | GitHub App移行時のApp ID |
| 未登録 | `PUBLISH_APP_PRIVATE_KEY` | 一覧にない | GitHub App移行時の秘密鍵 |

この確認ではSecret値、PATの発行主体・有効期限・対象repository・権限詳細は取得していない。`SUPABASE_SECRET_KEY` は現行の `scrape.yml` が参照する `SUPABASE_SECRET_KEYS` とは別名であるため、管理者が値を表示せず、旧名の用途と現行名の登録要否を確認する必要がある。未登録のVercel Secretは、Vercelデプロイを実行する場合だけ管理者が登録状態を確認する。

---

## daily-scrape.yml — B.LEAGUE試合データの日次取得・保存・投入

- **定期実行**は毎日14:00〜24:00 JSTの毎正時（05:00〜15:00 UTC）に、その日の試合を取得します。24:00は直前の日中と同じ対象日の最終回です。シーズンは日次バッチの既定値を使います。GitHub Actionsの混雑時は起動が遅延したり、予定されていた実行が省略されたりすることがあります。 [GitHub Actionsの定期実行仕様](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- **手動実行**は Actions の **Daily B.League game scrape → Run workflow** から行います。`target_date` はJSTの `YYYY-MM-DD`、`season` は例として `2026-27` を指定できます。空欄の場合、対象日はJST前日、シーズンは日次バッチの既定値です。`dry_run` を有効にすると、公式サイトへアクセスせず対象日・シーズン・保存先を確認できます。
- 定期実行と手動実行は同じキューで直列に処理します。GitHub Actionsの混雑時には起動が遅れることがあります。
- `main` で取得が完了すると、対象日のJSONを `scraper/data/season_YYYY-YYYY/` へ保存し、そのファイルだけをコミットします。JSONを保存したコミットSHAを指定して、次のjobが同じ保存済みJSONを読み込みます。
- 試合が1件以上ある場合、まず `python -m scripts.db.upsert_games --input <対象JSON> --dry-run --with-player-id-map` でDB上の選手ID対応を含めて変換・重複キー・得点整合性を確認し、成功後に同じ入力で通常モードを実行してSupabaseへupsertします。`play_by_play` は投入しません。
- 試合なしの日は0件JSONをリポジトリへ保存し、DB upsertは実行しません。pending、取得失敗、dry-runではJSON保存とDB upsertを行いません。不完全なデータをDBへ流さず、artifactには実行ログを残します。
- DB投入には `SUPABASE_URL` と `SUPABASE_SECRET_KEYS` のGitHub Actions Secretが必要です。`SUPABASE_SECRET_KEYS` が未登録または無効の場合、JSONのリポジトリ保存後にupsert jobが失敗するため、Secretを登録・確認してから再実行してください。値は表示・ログ出力しません。
- 自動保存とDB投入は `main` で起動した実行だけを対象にします。手動実行はActionsのWorkflow dispatchで `main` を選択してください。`dry_run` では公式サイトへのアクセス、リポジトリ保存、DB更新を行いません。
- 各実行のJSONとログは `b-league-daily-<run_id>-<run_attempt>` artifactにも保存されます。JSONのリポジトリ保存後にDB jobが失敗した場合は、同じ対象日・シーズンで **Run workflow** を実行し、保存済み内容を再取得・保存してから冪等なupsertを再試行できます。

| 終了コード | Actionsの結果と成果物 |
|---|---|
| 0 | 取得成功または試合なし。`main` の通常実行では対象日JSONをリポジトリへ保存します。試合がある場合はdry-run検証後にDBへupsertし、試合なしではDB投入を省略します。 |
| 1 | 取得・解析失敗。Workflowもfailureになり、今回のログに失敗内容を保存します。 |
| 3 | 試合詳細が未公開または不足。Workflowはfailureにせず、warningとStep Summaryで `pending` と対象キーを示します。不完全なJSONはリポジトリへ保存せず、DB投入もしません。 |

failure・pendingの場合はartifactの `daily_batch.log` と、生成されていれば `schedule_fetch_log.json`・`game_detail_fetch_log.json` を確認します。pendingの `daily_batch.log` には対象キー、欠けた詳細セクション、タブ別outcomeを記録します。試合詳細が公開されるか通信が回復したら、後続の定期実行または **Run workflow** で元の対象日とシーズンを指定して再取得します。DB投入jobだけが失敗した場合は、同じ対象日・シーズンの **Run workflow** で保存・upsertを再試行します。**Re-run jobs** で日付の指定がない場合は、再実行時の日時から対象日を計算します。

## scrape.yml — Bリーグ統計データのスクレイピング

**ファイル:** `.github/workflows/scrape.yml`

### トリガー

| トリガー | 説明 |
|---|---|
| `workflow_dispatch` | GitHub UI または API からの手動実行 |

日次の取得は [daily-scrape.yml](#daily-scrapeyml--bleague試合データの日次取得) で扱います。

### 処理概要

1. リポジトリをチェックアウト
2. Python 3.11 をセットアップ
3. `scraper/requirements.txt` の依存パッケージをインストール
4. 引数なしで `python -m scripts.scraping.scraper` を起動し、後段で `python -m scripts.db.upsert_games` を実行

### 必要なシークレット

| シークレット名 | 説明 |
|---|---|
| `SUPABASE_URL` | Supabase プロジェクトの URL |
| `SUPABASE_SECRET_KEYS` | Supabase の Secret key（旧service_role相当） |

`workflow_dispatch` だけが定義されています。現行の引数なし呼び出しではスクレイパーが取得を開始せず、後段の投入CLIも入力省略時はシーズン別ディレクトリを探索しません。

---

## validate-work-record-filenames.yml — 作業記録の配置・命名規則チェック

**ファイル:** `.github/workflows/validate-work-record-filenames.yml`

### トリガー

| トリガー | 説明 |
|---|---|
| `push` | `work-records/**` の変更時に自動実行 |
| `pull_request` | `work-records/**` を含むPRで実行 |
| `workflow_dispatch` | 手動実行 |

### 処理概要

1. リポジトリをチェックアウト
2. Python 3.11 をセットアップ
3. `scripts/dev/validate_work_record_filenames.py` を実行
   - `work-records/` 直下のMarkdownが `README.md` と `design.md` だけであることを検査
   - 作業記録が `work-records/md/work_record_###.md` 形式であることを検査
   - ファイル番号と `# 作業記録 ###:` の見出し番号が一致することを検査
   - HTMLが `work-records/work_record_###.html` にあり、同番号のMarkdownが存在することを検査
4. `scripts/dev/sync_github_issue_status.py --check` を実行し、最新の作業記録にGitHub API上の全オープンIssue（Pull Request除外）が記載されていることを検査

Issue状況を更新する場合は、リポジトリルートで次を実行する。

```bash
python -m scripts.dev.sync_github_issue_status \
  --repo tj-999-comp/B_Stats_Site \
  --write
```

このコマンドはGitHub APIから全オープンIssueとsub-issuesの親子関係を取得し、`github_issue_status_policy.json` の優先度設定を使って、番号が最大の作業記録のMarkdown末尾へ `work_record_010.html` と同じツリー・優先順位表を生成した後、対応するHTMLを再生成する。確認だけを行う場合は `--check` を使う。

## request-publish.yml — 作業記録の公開要求

**ファイル:** `.github/workflows/request-publish.yml`

### トリガー

- `push`（`main`ブランチの`work-records/**`変更時）
- `workflow_dispatch`（手動復旧経路）

自動実行ではpushの差分から変更された番号付き作業記録のbasenameだけを抽出します。対象metadataの`publish: true`、同名Markdown・metadata・HTMLの存在、生成元validatorなどの検証に成功したbasenameごとに、`sandbox-pages`へ1件ずつ公開要求をdispatchします。差分に番号付き作業記録がない場合、対象metadataが`publish: true`でない場合、または`work-records/README.md`など無関係な変更だけの場合はdispatchしません。

PR、`pull_request`、fork向けのtriggerは定義していません。Secretを使うdispatch jobは、`main`へのpushまたは利用者が明示した手動実行でのみ動作します。

### 処理概要

1. 自動実行ではpushのbefore/after SHAから変更対象を抽出し、手動実行では入力形式を検査する
2. 対象SHAをcheckoutして`HEAD`と一致することを確認する
3. filename、metadata、HTML再生成、HTML・CSS・URL安全性、fixtureを検証する
4. 対象metadataの`publish: true`、`project_id: B_Stats_Site`、同名Markdown・metadata・HTMLの存在を確認する
5. `sandbox-pages`の`accept-source.yml`へ`project_id`、`source_commit_sha`、`target_basename`だけをworkflow dispatchする

このworkflowは公開先リポジトリをcheckout、編集、commit、pushしません。公開先側の受入・provenance・Pages反映は公開先workflowの責務です。公開要求元の検証成功は公開承認を意味しません。

### 自動triggerの停止と切り戻し

自動公開要求だけを止める場合は、`.github/workflows/request-publish.yml`の`push` triggerを削除して`workflow_dispatch`を残す変更をmainへ反映します。これにより手動公開要求を復旧経路として維持できます。緊急時はActions画面でworkflow自体を一時停止できますが、その場合は手動経路も停止するため、原因確認後にworkflowを再有効化してください。

誤dispatchや障害が発生した場合は、まず自動triggerを停止し、`sandbox-pages`側の受入workflowとprovenance・Pages公開結果を確認します。生成元のmain変更を戻す必要がある場合は、原因となったcommitをrevertして検証workflowを通し、必要な作業記録だけを固定SHA指定の手動実行で再送します。公開先の反映済みデータを直接このrepositoryから削除・上書きせず、公開先のrollback手順に従います。

### dispatch用Secretの運用

| Secret名 | 設定内容 |
|---|---|
| `PUBLISH_APP_ID` | GitHub AppのApp ID。GitHub App経路へ切り替える場合だけ登録する |
| `PUBLISH_APP_PRIVATE_KEY` | 上記Appの秘密鍵。値はログ、artifact、Issue、PR、作業記録へ出力しない |
| `SANDBOX_PAGES_DISPATCH_TOKEN` | 段階移行中のFine-grained PAT。repository accessは`tj-999-comp/sandbox-pages`だけ、Repository permissionsは`Actions: Read and write`だけ（Contents writeは付与しない） |

2026-08-29時点のB側 `request-publish.yml` は、App IDと秘密鍵が両方登録されている場合に限り、`actions/create-github-app-token`で`sandbox-pages`だけを対象とする短期installation tokenを発行し、`Actions: write`を要求してdispatchします。App Secretが未設定でPATが登録されている場合は既存のFine-grained PATへ戻ります。片方だけ設定された場合や、両方の認証経路が未設定の場合はdispatch前に失敗します。公開先Issue [sandbox-pages#25](https://github.com/tj-999-comp/sandbox-pages/issues/25)は完了状態ですが、Appのinstall、B側Secret登録、疎通確認、旧PAT失効は未実施です。

### GitHub Appへの段階移行

GitHub公式の[workflow dispatch API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event)は、GitHub App installation access tokenに `Actions: write` を要求する。App経路へ切り替える場合は、次の順序を守る。

1. 管理者がAppの対象repositoryを `tj-999-comp/sandbox-pages` だけにしてinstallする。B側repositoryへのContents writeや、workflowファイル編集用のWorkflows権限は付与しない。
2. `PUBLISH_APP_ID` と `PUBLISH_APP_PRIVATE_KEY` をB側Actions Secretへ登録する。既存PATはこの時点で失効させない。
3. `request-publish.yml` の手動実行を、固定SHA・単一の公開対象で1件だけ行い、ログの認証方式表示がGitHub Appであること、`sandbox-pages`側の受入、provenance、Pages deploy、公開URL、Slack通知を確認する。dispatchは管理者が明示的に行う。
4. push起点についても、許可された小さい変更を1件で確認する。自動公開を実行できない場合は、workflow runの構成と必要jobの成功条件を読み取りで確認し、実dispatchは管理者の承認後に行う。
5. App経路の成功を確認した後、旧PATを失効し、`SANDBOX_PAGES_DISPATCH_TOKEN`を削除または未使用状態にする。失敗時はPATを残した段階へ戻し、固定SHAの手動実行で復旧する。

移行後も `sandbox-pages` 側の `accept-source.yml` が行う固定SHA checkout、commit、Pages deploy、Slack通知の責務は変わらない。B側はdispatchの認証方式だけを切り替える。

PATは作成時に有効期限を設定し、最大90日で運用します。期限の14日前をrotation開始目安とし、新PATを同じSecretへ登録して手動公開要求を1件テストした後、旧PATをGitHubで失効させます。漏えいまたは不要化が判明した場合は、直ちにPATを失効させてSecretを削除または置換し、該当Actions実行を監査します。PAT値、期限付きtoken、API応答をworkflowのmetadata・artifact・ログ・作業記録へ保存しません。

### Secretの変更・障害時手順

1. 変更前に対象workflow、参照名、対象repository、必要権限を確認する。
2. rotationでは新しい資格情報を同じSecret名へ登録し、固定SHAの手動公開要求など最小の疎通確認を行う。
3. 成功を確認してから旧資格情報を失効し、Actions実行履歴と失敗の有無を監査する。
4. dispatch障害時は自動triggerを停止して公開先の受入・provenance・Pages反映を確認する。原因となったsource commitを推測で再送せず、固定SHAを指定した手動実行で復旧する。
5. 秘密値はログ、artifact、workflow出力、Issue、PR、作業記録へ記録しない。

---

## deploy-pages.yml — GitHub Pages へのデプロイ

**ファイル:** `.github/workflows/deploy-pages.yml`

### トリガー

| トリガー | 説明 |
|---|---|
| `push` (main ブランチ) | `apps/web-static/**` または `packages/**` への変更時に自動実行 |
| `workflow_dispatch` | 手動実行 |

### 処理概要

1. **build ジョブ**
   - リポジトリをチェックアウト
   - pnpm 9 と Node.js 20 をセットアップ
   - `pnpm install --frozen-lockfile` で依存パッケージをインストール
   - `pnpm --filter web-static build` で Next.js 静的サイトをビルド
   - `apps/web-static/out` を GitHub Pages アーティファクトとしてアップロード

2. **deploy ジョブ**（build 完了後に実行）
   - GitHub Pages にデプロイ

### 必要なシークレット

| シークレット名 | 説明 |
|---|---|
| `SUPABASE_URL` | Supabase プロジェクトの URL |
| `SUPABASE_PUBLISHABLE_KEYS` | Supabase の Publishable key |

> `deploy-pages.yml` では上記シークレットを `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` にマッピングしてビルド時に利用します。

---

## deploy-vercel.yml — Vercel へのデプロイ

**ファイル:** `.github/workflows/deploy-vercel.yml`

### トリガー

| トリガー | 説明 |
|---|---|
| `push` (main ブランチ) | `apps/web-vercel/**` または `packages/**` への変更時に自動実行 |
| `workflow_dispatch` | 手動実行 |

### 処理概要

1. リポジトリをチェックアウト
2. pnpm 9 と Node.js 20 をセットアップ
3. Vercel CLI をグローバルインストール
4. `pnpm install --frozen-lockfile` で依存パッケージをインストール
5. `vercel deploy --prod` で Vercel の本番環境にデプロイ

### 必要なシークレット

| シークレット名 | 説明 |
|---|---|
| `VERCEL_TOKEN` | Vercel の認証トークン |
| `VERCEL_ORG_ID` | Vercel の組織 ID |
| `VERCEL_PROJECT_ID` | Vercel のプロジェクト ID |
