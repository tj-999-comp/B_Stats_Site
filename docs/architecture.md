# 現行構成とデータの流れ

更新日: 2026-12-12

この文書は、B_Stats_Site の現在の実装と GitHub Actions の動作をまとめます。設計中の構成と混同しないよう、稼働中の GitHub Pages 版を中心に記載します。

## システム全体

```mermaid
flowchart TB
    subgraph acquisition["1. 外部データ取得"]
        direction LR
        subgraph bleague["外部サービス: B.LEAGUE公式サイト"]
            direction TB
            schedule["日程API"]
            detail["試合詳細HTML"]
            schedule --> detail
        end
        subgraph scrape_job["実行環境: GitHub Actions / daily-scrape.yml scrape job"]
            direction TB
            daily_batch["scripts.scraping.daily_batch"]
            scraped_json["Actions runner上の取得JSON・ログ"]
            daily_batch --> scraped_json
        end
        bleague --> scrape_job
    end

    subgraph persistence["2. リポジトリ保存・DB投入"]
        direction LR
        subgraph persist_job["実行環境: GitHub Actions / persist job"]
            direction TB
            artifact["scrape job artifactからJSON取得"]
            save_json["対象JSONをmainへcommit"]
            artifact --> save_json
        end
        subgraph repository["Gitリポジトリ: tj-999-comp/B_Stats_Site / main"]
            direction TB
            tracked_json["scraper/data/season_YYYY-YYYY/<br/>取得JSON (tracked)"]
        end
        subgraph upsert_job["実行環境: GitHub Actions / upsert job"]
            direction TB
            validate_json["保存commitのJSONをcheckout・dry-run検証"]
            upsert_db["検証成功後にUPSERT"]
            validate_json --> upsert_db
        end
        subgraph database["DB: Supabase project / PostgreSQL"]
            direction TB
            tables[("games / teams / game_team_stats<br/>players / player_game_stats")]
        end
        persist_job --> repository --> upsert_job --> database
    end

    subgraph publication["3. 静的サイト生成・配信"]
        direction LR
        subgraph web_source["Gitリポジトリ内のソース: apps/web-static"]
            direction TB
            generator["scripts/generate-static-data.mjs<br/>Next.js site source"]
        end
        subgraph pages_job["実行環境: GitHub Actions / deploy-pages.yml build job"]
            direction TB
            read_db["Supabaseから表示用データを読取"]
            generate["公開用JSON生成・Next.js export"]
            read_db --> generate
        end
        subgraph site_data["ビルド成果物: Actions runner上で生成・非追跡"]
            direction TB
            json_data["apps/web-static/public/data/*.json"]
            pages_artifact["apps/web-static/out/<br/>HTML / JavaScript / JSON"]
            json_data --> pages_artifact
        end
        subgraph pages_host["配信環境: GitHub Pages"]
            direction TB
            deployed_site["公開された静的サイト"]
        end
        subgraph browser["利用者のブラウザ"]
            direction TB
            display["静的JSONを読み込んで表示"]
        end
        web_source --> pages_job --> site_data --> pages_host --> browser
    end

    acquisition -->|生成JSON・ログをartifactで受け渡し| persistence
    persistence -->|Supabase上のデータをビルド時に読取| publication
```

## スタッツ1件の流れ: 試合詳細のホームチーム得点

1. `daily-scrape.yml` が `scripts.scraping.daily_batch` を起動し、日程APIから `schedule_key` を取得して試合詳細を読み取ります。日次バッチは JST の対象日を処理し、取得が完了した JSON を `scraper/data/season_YYYY-YYYY/` に保存します。
2. 取得jobが作成した JSON とログは Actions artifact に保存されます。`main` 上で保存可能な結果が得られた場合、別jobが対象日の JSON をリポジトリへコミットします。
3. 続くjobは保存コミットの JSON を使って dry-run 検証を行い、成功した場合に `scripts.db.upsert_games` で Supabase へ UPSERT します。`HomeTeamScore` は変換処理で `game_team_stats.points` に使われ、得点監査も UPSERT 前に行われます。
4. `deploy-pages.yml` は定期実行、Pages 関連ファイルの `main` 更新、または手動実行で開始します。ビルド時に `apps/web-static/scripts/generate-static-data.mjs` が Supabase の `game_team_stats` などを読み取り、`apps/web-static/public/data/games/<schedule_key>.json` を生成します。
5. Next.js の静的 export が JSON を含むHTML・JavaScript成果物を作り、GitHub Pages へデプロイします。試合詳細画面はブラウザから `/B_Stats_Site/data/games/<schedule_key>.json` を読み、`teamStats[].points` をPTSとして表示します。

このため、Pages の利用者のブラウザは Supabase に直接接続しません。表示データはビルド時点のスナップショットとして静的ファイルに含まれます。

## 認証とアクセス制御の現状

| 対象 | 現状 |
|---|---|
| GitHub Pages の画面 | Supabase Auth による保護は未実施 |
| Pages の公開データ | JSON を静的ファイルとして配信。URLから取得できる |
| スクレイピング・DB投入 | GitHub Actions のサーバー側処理が Supabase Secret を使用 |
| Pages のJSON生成 | GitHub Actions のビルド中に Supabase Secret を使用。ブラウザへSecretは渡さない |
| DB policy / RLS | API 作成時にDB policyを削除した経緯がある。現在のAPI接続方式、Postgres権限、RLSの適用状態は別途確認する |
| API | 現行APIは Fantasy 集計用。SQL学習サイトからDBを使うAPIは未作成 |

Pages 版に画面上のログイン表示を追加することと、公開JSONそのものを取得できなくすることは別の課題です。JSONの公開を続けるか、別の配信方式でアクセス制御するかは [GitHub Pages の公開 JSON とアクセス制御方針 (#39)](https://github.com/tj-999-comp/JobChange/issues/39) で決めます。Fantasy 集計 API とDB権限・RLSの整理は [#40](https://github.com/tj-999-comp/JobChange/issues/40) で扱います。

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
