# Changelog

## 2026-12-25

### Issue #109: 公式プロフィールのポジション欠損を補完

- プロフィールのラベル・値形式に加え、成績表の「ポジション」列を読み取る。ページ上で先に現れる非空の値を採用するため、最新行が空欄なら過年度の公式値を使用する
- `scripts/dev/backfill_player_positions.py` に全選手のページング取得、欠損プロフィールの取得結果レポート、positionだけの条件付き更新、更新前バックアップ、件数照合、反映値一致条件付きの復旧を追加
- live DBの選手1,156件について、欠損733件中581件を補完し、値あり1,004件・欠損152件を確認。残りはページに値なし94件、プロフィール404が58件
- スクレイピングとDB更新はIssue #109の今回限りの例外として実施し、完了後に失効。再実行のDB変更権限は付与しない
- 国籍・リーグ別情報の追加はユーザー指定により対象外

## 2026-12-23

### Issue #109: fantasy-players APIへ選手ポジションを追加

- `fantasy-players` Edge Functionの選手行に `players.position` を追加
- CSVヘッダーへ `position` を追加し、未設定値は空欄で返す
- API開発ガイドとテストチェック表を更新

### Issue #113: 公式プロフィールの現在ポジションを選手JSONとDB取込へ追加

- `players.position TEXT NULL` を分割版・統合版の再構築SQLへ追加
- 公式表記の複数ポジションを保持し、空値で既存ポジションを消さないupsert経路を整備
- 選手JSON取込へDB非接続の `--dry-run` と `--limit` を追加
- 単一・複数・欠損・未知表記と空値保護を確認するfixtureテストを追加
- live DBの列追加はユーザー実施済みとの申告を記録。読み取りAPIからの独立確認は未実施

## 2026-08-20

### Issue #16: live・再構築 SQL・テーブル定義のスキーマ契約を同期

- live `players` を読み取り専用で確認し、現行は12列で `nationality` は廃止済みであることを再確認
- `player_slot_category`、`league_registered_nationality`、`birthplace` の責務を明文化
- 再構築手順に、`players` の期待列・想定外列・廃止済み `nationality` を検出する再実行可能な確認SQLを追加
- `01_base_schema.sql`、`05_batch_game_and_players_columns.sql`、`00_rebuild_all.sql`、
  `docs/table_definition.md` の現行列契約を確認

## 2026-08-13

### 作業記録運用とGitHub Issue一覧の再編

- `Issue` をGitHub Issueだけの呼称とし、リポジトリ内の調査・実行記録を「作業記録」へ統一
- `issues/` を `work-records/` へ変更し、Markdownを `work-records/md/`、HTMLを `work-records/` 直下へ整理
- open GitHub Issue 12件を親子関係・関連・優先順位順にまとめ、今回追加した#24・#25へNEW表示を追加
- GitHub Issue状況を関連する番号付き作業記録へ保存し、HTMLがある場合はその末尾へ追加するルールを追加。HTMLは `work-records/design.md` を原則として作成する
- 作業記録の配置・命名・見出しを確認するスクリプトとWorkflowへ更新

### Issue #24 / #25: 未投入試合データ投入後の選手情報整備フロー

- 2026年5月末までの未投入試合データをスクレイピング・DB投入する親Issue #24を起票
- 試合データ投入後にplayer_idの重複整理とプロフィール欠損補完を行う子Issue #25をIssue #24へ紐付け
- 実施順、欠損の扱い、Issue #23の分割ID調査との関係を `docs/flow.md` と `work-records/md/work_record_009.md` に記録
- Issue #21のSQL実行結果（対象117行、追加更新0件、差分0件）を `work-records/md/work_record_008.md` に追記

## 2026-08-05

### Issue #12: players監査・差分補完基盤

- Supabaseの1,000件上限を越えて `players` / `player_id_map` を安定順で全件取得するページングを追加
- live `players` を別JSONへ出力し、正本 `players.json` とのID・重複・欠損・値差分を選手単位で出力する監査コマンドを追加
- プロフィール補完を監査モード既定にし、`--apply` 指定時だけ欠損列の差分を更新するよう変更
- 公式取得成功、公式空欄、404、通信失敗、提案差分、更新結果の選手別レポートを追加
- live 1,100 IDとlocal 693 IDを監査し、liveのみ407 ID、local重複20 ID、共通IDの主な差分を確認
- 追跡済み月次JSON 74ファイル・試合通算130,342行を監査し、スタッフ相当47 IDとダミー1 IDを分類
- 除外48 IDに紐づくlive `player_game_stats` 4,060行、名前履歴59行、所属履歴70行を読み取り確認
- 背番号・出場・先発・正の出場時間を根拠にスタッフ行を除外する共通判定を、playersとplayer_game_statsの抽出へ追加
- 除外後1,052 IDを全件監査し、安全なプロフィール差分166件を提案。帰化3件は自動分類対象外とした
- live実態に合わせて廃止済み `players.nationality` を投入コードとcanonical rebuild SQLから除外
- 監査済みlive、分類、補完提案から1,052行・重複0のレビュー用正本候補を `/tmp` に生成
- Issue #12のlive反映用バックアップSQL、反映SQL、ロールバックSQLを作成し、バックアップ・事前検証・本番反映・反映後検証を完了
- 反映前後の変更内訳・状態判定を行う読み取り専用の検証SQLを追加
- live DBを更新し、安全に確定できなかった残存欠損は子Issue #21へ移管。正本JSONは未更新

### Issue #11: game_team_statsの得点誤マッピング補正完了

- `scripts/db/upsert_games.py` が `TeamPTR` を `game_team_stats.points` に保存していた誤マッピングを修正
- `HomeTeamScore` / `AwayTeamScore` を得点の正本とし、欠損時だけ `2 × fg2m + 3 × fg3m + ftm` へフォールバックするよう変更
- 試合スコアとシュート式が不一致の場合、および変換後pointsの不一致・欠落・余剰・重複を検出した場合はUpsert前に停止する監査を追加
- 追跡済み全74月次JSONをdry-runし、サマリーを持つ5,423試合・10,846チーム行で得点関連の不一致0件を確認
- live DBの10,846行について、`points` と得点依存22列の計23列をバックアップ付きデータパッチで補正
- live DB適用後、試合・チームペア、基礎値、試合スコア、シュート式、PFT復元値、得点依存22列を全件監査し、すべて不整合0件を確認
- canonical rebuild SQL、投入フロー、SQL運用READMEを同期し、詳細を `work-records/md/work_record_006.md` に記録
- JSON、DBカラム、`games`、`player_game_stats.points` は変更対象外

## 2026-08-04

### Issue #10: 2021-22シーズンの試合日時補正完了

- 2022年1月〜4月を再取得し、追跡済み月次JSON 4ファイルを正しい日時へ更新
- 対象303件のschedule_key、対戦、スコア、boxscoreが旧JSONと一致することを確認
- `games` だけを更新する件数ガード・バックアップ付きデータパッチSQLとロールバックSQLを追加
- トランザクションプーラー経由でも一時テーブルのセッション切替に依存しないよう、更新・復旧本体をそれぞれ単一の `DO` 文として実装
- live DBへパッチを適用し、`year = 2020 AND season = '2021-22'` の303件が解消されたことを確認
- 適用後の `year = 2021 AND season = '2021-22'` は618件（既存315件 + 補正303件）
- 調査、再取得、比較、SQL適用、最終確認の詳細を `work-records/md/work_record_005.md` に記録
- 一回限りの運用SQLを `supabase/sql/` に集約し、`YYYYMMDD_<action>_<target>.sql` の命名規則を追加

## 2026-03-10

### 概要
Supabase 上で `games.game_type` の追加と全シーズン向け backfill を実施。テーブル定義ドキュメントに反映。

### 実施内容
- `games` テーブルに `game_type (text)` を追加
- `setu` ベースで全シーズン一括更新
  - `setu::integer <= 100` -> `RS`（Regular Season）
  - `setu::integer >= 101` -> `CS`（Championship Series）
- 必要時はシーズン指定 (`WHERE year = <season_start_year>`) で更新可能
- `player_game_stats.is_playing` を `play_time` ベースで全件更新
  - `play_time = 'DNP'` -> `false`
  - それ以外 -> `true`

### 反映ドキュメント
- `docs/table_definition.md`（`games.game_type` を追加）
- `supabase/rebuild/01_base_schema.sql`（`games.game_type` を追加）
- `docs/flow.md`（`is_playing` 補正ロジックを追記）

## 2026-03-08

### 概要
スクレイパー・DBスキーマの大規模整備。`games` テーブルの `year` カラム定義変更、選手ID管理機能の追加、`players.json` の整備（nationality補完）、試合データの全削除＆再投入を実施。

---

### スキーマ変更

#### `games` テーブル
- **`year` カラムの定義変更**：暦年ではなく「シーズン開始年（Season Year）」を管理するよう変更。
  - 10〜12月の試合 → 当該年、1〜5月の試合 → 前年
  - 例: `2025-01-10` の試合は `year = 2024`（2024-25シーズン）
- **`game_type` カラムの追加**（`20260308c_add_game_type.sql`）：
  - `setu <= 100` → `RS`（レギュラーシーズン）
  - `setu >= 101` → `CS`（チャンピオンシップシリーズ）

#### `players` テーブル
- **`old_player_id` カラムの追加**（`20260308e_add_old_player_id_to_players.sql`）：PlayerID が変わった選手の旧IDを保持

#### `player_id_map` テーブルの新設（`20260308_player_id_aliases.sql`、`20260308b_rename_player_id_map.sql`）
- 選手のPlayerIDが変わったケースを管理するマッピングテーブル
- `old_player_id`（旧ID）→ `player_id`（現ID）

#### トリガー修正（`20260308d_fix_affiliation_trigger.sql`）
- `track_player_affiliation_from_game_stats` に時系列ガードを追加
- 過去データを逆順でUPSERTした際に `valid_to < valid_from` の制約違反が発生するバグを修正

---

### スクレイパー変更

#### `scripts/db/upsert_games.py`
- `_season_year_from_date()` 関数を追加：`game_date` からシーズン開始年を算出
- `_game_type()` 関数を追加：`setu` から `RS`/`CS` を判定
- `player_id_map` を参照して旧IDを新IDに読み替える処理を追加
- `PlayerID=None` のボックススコアレコードをスキップするよう修正（`str(None)='None'` バグ修正）
- `play_by_play` はデフォルト無効（データ量大・運用上非推奨）

#### `scripts/dev/enrich_players_profile.py`
- 404エラー時にクラッシュせずスキップするよう修正
- 503エラー時の指数バックオフリトライ追加（3s→6s→12s）
- `--force` オプション追加（デフォルトは `nationality=null` のみ処理）
- `--upsert` オプション追加（補完後にSupabaseへupsert）
- `--id-map` オプション追加（旧IDで取得）

#### `scripts/db/config.py`
- User-AgentをブラウザUAに変更（Botと判定されていた問題を修正）

#### `scripts/db/db.py`
- `fetch_player_id_map()` 追加：`player_id_map` テーブルから旧→新IDマップを取得
- `fetch_all_players()` 追加

---

### 新規スクリプト

| スクリプト | 用途 |
|---|---|
| `scraper/scripts/build_player_id_map.py` | 旧IDと新IDの照合CSV生成 |
| `scraper/scripts/merge_player_ids.py` | players.json更新 + DB統合 |
| `scraper/scripts/players_csv.py` | players.json ↔ CSV 双方向変換 |

---

### データ投入

試合データを全削除後、以下3シーズン分を再投入：

| シーズン | ファイル数 | 備考 |
|---|---|---|
| 2022-23 | 8 | 10月〜翌年5月 |
| 2023-24 | 8 | 10月〜翌年5月 |
| 2024-25 | 8 | 10月〜翌年5月 |

`players.json`（713人）の `nationality` / `player_slot_category` / `old_player_id` を整備しSupabaseへupsert。

---

### ドキュメント更新

- `docs/table_definition.md`：`year` カラムの説明をシーズン開始年に更新
- `supabase/rebuild/01_base_schema.sql`：`year` カラムにコメント追加
- `docs/workflows.md`：`play_by_play` は運用上使用しない旨を追記
