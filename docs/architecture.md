# 現行構成とデータの流れ

更新日: 2026-12-13

この文書は、B_Stats_Site の現在の実装と GitHub Actions の動作をまとめます。設計中の構成と混同しないよう、稼働中の GitHub Pages 版を中心に記載します。

## システム全体

```mermaid
flowchart TB
    subgraph bleague["外部サービス: B.LEAGUE公式サイト"]
        league_data["日程API<br/>試合詳細HTML"]
    end

    subgraph actions["実行サービス: GitHub Actions"]
        scrape_job["daily-scrape.yml<br/>scrape job"]
        persist_job["persist job"]
        upsert_job["upsert job<br/>upsert_games.pyで変換・検証・UPSERT"]
        pages_build["deploy-pages.yml<br/>build job"]
        generated_data["Actions runner上の生成物<br/>public/data/*.json → apps/web-static/out/<br/>ビルド時生成・非追跡"]
    end

    subgraph repository["Gitリポジトリ: tj-999-comp/B_Stats_Site / main"]
        tracked_json["scraper/data/season_*/<br/>取得JSON (tracked)"]
        web_source["apps/web-static/<br/>Next.js・generate-static-data.mjs"]
        workflow_source[".github/workflows/<br/>daily-scrape.yml・deploy-pages.yml<br/>scripts/scraping/・scripts/db/"]
    end

    subgraph supabase["サービス境界: Supabase project"]
        data_api["Data API<br/>REST / PostgREST"]
        tables[("PostgreSQL<br/>games・teams・game_team_stats<br/>players・player_game_stats")]
        data_api -->|DB操作| tables
    end

    subgraph pages["ホスティングサービス: GitHub Pages"]
        static_site["HTML・JavaScript・静的JSON"]
    end

    browser["利用者のブラウザ"]

    league_data -->|日程API・試合詳細を取得| scrape_job
    scrape_job -->|取得JSON・ログをartifactで渡す| persist_job
    persist_job -->|対象JSONをcommit| tracked_json
    tracked_json -->|保存commitをcheckout| upsert_job
    upsert_job -->|HTTPS / Data API<br/>Secret keyでUPSERT| data_api
    web_source -->|build対象のソース| pages_build
    workflow_source -.->|Workflow定義| actions
    pages_build -->|HTTPS / Data API<br/>Secret keyでSELECT| data_api
    pages_build -->|Next.js export成果物| generated_data
    generated_data -->|Pages artifactをdeploy| static_site
    static_site -->|静的ファイルを配信| browser
```

この図は日次取得からGitHub Pagesへの配信までを対象にします。Fantasy集計用APIは別の利用経路として図示せず、その接続方式は [#40](https://github.com/tj-999-comp/JobChange/issues/40) で確認します。SQL学習サイト用APIは現時点で存在しません。

## 図の補足: 起動・接続・データ保存

### サービス間の接続

| 接続 | 方式とデータ |
|---|---|
| B.LEAGUE公式サイト → GitHub Actions | 公開日程API・試合詳細HTMLをHTTPSで取得 |
| GitHub Actions内のscrape job → persist job | Actions artifactで日次JSONとログを受け渡し |
| GitHub Actions persist job ↔ B_Stats_Siteリポジトリ | 取得JSONを`main`へコミット。upsert jobは保存commitをcheckout |
| GitHub Actions upsert job → Supabase | `supabase-py`からSupabase Data API（REST / PostgREST）をHTTPSで呼び出し、UPSERT |
| GitHub Actions Pages build job → Supabase | `supabase-js`からSupabase Data APIをHTTPSで呼び出し、表示用の列をSELECT |
| GitHub Actions Pages build job → GitHub Pages | `apps/web-static/out/`をPages artifactとしてアップロードし、deploy jobが公開 |
| GitHub Pages → ブラウザ | HTTPSで静的HTML・JavaScript・JSONを配信。ブラウザからSupabaseへの接続はない |

このフローはPostgreSQLへの直接接続ではなくSupabase Data API経由です。Pythonの`supabase-py`はData APIを使い、SQL文を直接実行しません。[Supabase Data REST API](https://supabase.com/docs/guides/api)、[supabase-pyの接続方式](https://supabase.com/docs/reference/python/installing)

### 認証情報とアクセス制御

- SupabaseのURLとSecret keyはGitHub Actions Secretsから各jobの実行環境へ渡します。Secret keyはリポジトリやPages向け成果物へ含めません。
- Pagesのブラウザ利用者はSupabase Authで認証せず、公開済みの静的ファイルだけを読み込みます。
- DB投入とPagesデータ生成はSupabase Secret keyを使うため、これらの要求ではRLS policyが認可境界になりません。Supabase Secret keyはRLSを迂回します。[Supabase API keys](https://supabase.com/docs/guides/getting-started/api-keys)
- 現行API作成時にDB policyを削除した経緯があります。Fantasy APIの接続方式、Postgres権限、RLSの実状態は [#40](https://github.com/tj-999-comp/JobChange/issues/40) で照合します。

### 起動契機

| Workflow | 自動起動 | 手動起動時 |
|---|---|---|
| `daily-scrape.yml` | 毎日14:00〜24:00 JSTの毎正時 | `workflow_dispatch`。JSON保存とDB投入は`main`対象の実行だけ |
| `deploy-pages.yml` | `main`の`apps/web-static/**`・`packages/**`更新時、毎日03:30 JST | `workflow_dispatch`。`main`以外はbuildまででdeployしない |

### データの保存場所と寿命

- 日次取得中のJSON・ログはActions runnerで作られ、job間はActions artifactで受け渡します。
- DB投入元のJSONは `scraper/data/season_*/` に追跡ファイルとして保存されます。
- Supabase PostgreSQLには正規化した試合・チーム・選手のデータが保存されます。
- Pages用JSONはビルド中に `apps/web-static/public/data/` へ生成され、Next.js exportの `apps/web-static/out/` とともにPages artifactへ含まれます。これらの生成ファイルはリポジトリへコミットされません。
- Actions runnerはjob終了後に破棄されます。永続する入力JSON、DBデータ、公開サイトの成果物はそれぞれリポジトリ、Supabase、GitHub Pagesにあります。

## スタッツ1件の流れ: 試合詳細のホームチーム得点

1. `daily-scrape.yml` が `scripts.scraping.daily_batch` を起動し、日程APIから `schedule_key` を取得して試合詳細を読み取ります。日次バッチは JST の対象日を処理し、取得が完了した JSON を `scraper/data/season_YYYY-YYYY/` に保存します。
2. 取得jobが作成した JSON とログは Actions artifact に保存されます。`main` 上で保存可能な結果が得られた場合、別jobが対象日の JSON をリポジトリへコミットします。
3. 続くjobは保存コミットの JSON を使って dry-run 検証を行い、成功した場合に `scripts.db.upsert_games` で Supabase へ UPSERT します。`HomeTeamScore` は変換処理で `game_team_stats.points` に使われ、得点監査も UPSERT 前に行われます。
4. `deploy-pages.yml` は定期実行、Pages 関連ファイルの `main` 更新、または手動実行で開始します。ビルド時に `apps/web-static/scripts/generate-static-data.mjs` が Supabase の `game_team_stats` などを読み取り、`apps/web-static/public/data/games/<schedule_key>.json` を生成します。
5. Next.js の静的 export が JSON を含むHTML・JavaScript成果物を作り、GitHub Pages へデプロイします。試合詳細画面はブラウザから `/B_Stats_Site/data/games/<schedule_key>.json` を読み、`teamStats[].points` をPTSとして表示します。

このため、Pages の利用者のブラウザは Supabase に直接接続しません。表示データはビルド時点のスナップショットとして静的ファイルに含まれます。

## 公開方針、認証とアクセス制御

### 公開方針（Issue #39）

試合情報・成績は公開してよい情報であり、ログイン機能を設けず誰でも見られる状態を維持します。GitHub Pages ではサイト単位で公開・非公開を設定し、JSON ファイルだけを外部から拒否する設定はありません。そのため、Pages の公開サイトに含まれる試合データ JSON も一般公開される前提で、現在の方式を継続します。

サイトに表示する情報はブラウザーに届くため、閲覧者は開発者ツールなどで通信を確認し、表示内容を保存できます。現在は JSON ファイルとしても公開します。ログインによる制限は要件に含めません。

現行の GitHub Pages 版は `apps/web-static/out` をデプロイ成果物としてアップロードし、その中に `/data/*.json` を含みます。公開サイトにデプロイされた JSON は URL から取得できます。CI 内部にだけ存在し Pages へデプロイしないファイルとは扱いが異なります。サイト全体を非公開にする選択肢はありますが、このプロジェクトは個人アカウント所有のリポジトリで、GitHub Pages の private 公開機能は Enterprise Cloud を使う組織の project site 向けです。リポジトリを private に変えるだけでは公開中の Pages を private にできません。公開試合情報を扱い、匿名でのサイト閲覧を維持するため、JSON の公開も受け入れます。別の配信方式へ移行する実装 Issue は作成しません。

`B_Stats_Site` リポジトリは 2026-12-16 時点で public、所有者種別は個人アカウントです。GitHub Pages の private 公開は Enterprise Cloud を使う組織の private/internal repository からの project site が対象です。リポジトリを private にするだけでは現在の Pages を private にできず、利用プランによって公開が続くか、GitHub Free では Pages が公開停止になります。[GitHub Pages のサイト公開範囲](https://docs.github.com/en/enterprise-cloud@latest/pages/getting-started-with-github-pages/about-privately-published-github-pages-sites)、[リポジトリ可視性変更時の注意](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/managing-repository-settings/setting-repository-visibility)

2026-12-16 に GitHub Pages API で設定を確認しました。サイトURLは `https://tj-999-comp.github.io/B_Stats_Site/`、公開状態は `public: true`、公開方式は `workflow`、HTTPS 強制は有効です。最新の `deploy-pages.yml` 実行は 2026-12-15 に成功しています。公開 URL と `data/seasons.json` への HTTP 直接アクセスは、この実行環境で DNS 解決に失敗したため応答を確認できていません。ただし workflow は `apps/web-static/out` 全体を Pages にデプロイし、生成スクリプトは `public/data/*.json` を作るため、設定と実装上、試合データ JSON は公開対象です。

### 認証とアクセス制御の現状

| 対象 | 現状 |
|---|---|
| GitHub Pages の画面 | Supabase Auth による保護は未実施。匿名での公開を継続する方針 |
| Pages の公開データ | デプロイ成果物内の JSON を静的ファイルとして公開。試合情報・成績の公開を許容するため現行方式を継続 |
| スクレイピング・DB投入 | GitHub Actions のサーバー側処理が Supabase Secret を使用 |
| Pages のJSON生成 | GitHub Actions のビルド中に Supabase Secret を使って必要な列を読み取る。Secret はブラウザー向け成果物に含めない |
| DB policy / RLS | API 作成時にDB policyを削除した経緯がある。現在のAPI接続方式、Postgres権限、RLSの適用状態は別途確認する |
| API | 現行APIは Fantasy 集計用。SQL学習サイトからDBを使うAPIは未作成 |

GitHub Pages の公開サイトでは、公開デプロイ成果物に含むファイルを誰でも取得できます。Issue #39 では、公開試合情報を扱いログイン機能を設けない方針に合わせ、現在の JSON 公開を受け入れて現行 Pages 方式を継続すると決めました。Fantasy 集計 API とDB権限・RLSの整理は [#40](https://github.com/tj-999-comp/JobChange/issues/40) で扱います。

## 各構成要素の役割

| 構成要素 | 役割 |
|---|---|
| B.LEAGUE公式サイト | 日程APIと試合詳細HTMLを提供 |
| `scripts/scraping/` | 日程・試合詳細を取得し、試合JSONを作成 |
| `scraper/data/` と `main` | 取得JSONを保存し、DB投入元として保持 |
| `scripts/db/upsert_games.py` | 外部JSONをDB行へ変換し、得点などを検証してUPSERT |
| Supabase PostgreSQL | 試合、チーム、チーム試合成績、選手、選手試合成績を保存 |
| `apps/web-static/scripts/generate-static-data.mjs` | DBをページング読取し、シーズン・試合別の表示用JSONを生成 |
| `apps/web-static` | JSONを読むNext.js静的サイトを生成 |
| GitHub Pages | 静的ファイルを配信 |
| `apps/web-vercel` / `deploy-vercel.yml` | Vercel 構成用の雛形とWorkflow。現行Pagesの表示フローには含めない |

## 処理が止まった場合の直接の影響

| 止まる場所 | 直接の影響 |
|---|---|
| スクレイピング失敗または試合詳細 pending | 不完全な日次JSONは保存されず、その回のDB投入も行われない |
| JSON保存後のDB UPSERT失敗 | 取得JSONはリポジトリに残るが、Supabaseの最新データは更新されない |
| Pages のデータ生成・build失敗 | deploy jobが進まず、新しい静的データはPagesへ公開されない |

ここでは処理フロー上の直接的な影響だけを記載します。監視、復旧、障害対応の設計はこの文書とIssue #28の対象外とし、AWS検証 [#30](https://github.com/tj-999-comp/JobChange/issues/30) で扱います。

## 関連資料

- [スクレイピング〜DB投入フロー](flow.md)
- [GitHub Actions Workflowの動作](workflows.md)
- [Supabase再構築手順](../supabase/rebuild/README.md)
- [プロジェクト概要](../README.md)
