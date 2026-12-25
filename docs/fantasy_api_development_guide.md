# ファンタジー選手データ API 開発手順書

作成日: 2026-12-07
更新日: 2026-12-12

## この手順書の目的

Google スプレッドシートで、指定日に試合をするチームと選手を確認し、シーズン平均スタッツから平均 EFF を計算して高い順に並べるための読み取り専用 API を作る。初めて API を作る人が、Supabase の準備、必要ならローカル確認、公開まで順番に進められるようにする。ローカル確認は必須ではなく、この手順ではDockerを使わずに進められる。

API は試合カードと選手ID・チームID・平均スタッツを返す。EFF の計算は Google スプレッドシートで行う。カードのレアリティ、ポジション一致、チーム編成ボーナス、最適な5人の組み合わせは計算しない。

## 先に用語を確認する

| 用語 | この作業での意味 |
| --- | --- |
| API | 別のアプリからURLでデータを受け取る窓口。今回はSheetsが呼び出す。 |
| エンドポイント | APIのURL。例: `/functions/v1/fantasy-players`。 |
| GET | データを読むためのHTTPリクエスト。今回は読むだけなのでGETにする。 |
| クエリパラメータ | URL末尾の条件。`?date=2026-12-07`なら日付を渡す。 |
| Edge Function | Supabase上で動く小さなサーバー処理。URLから呼ぶとDBを読み、結果を返す。 |
| Supabaseプロジェクト | DB、API、認証などをまとめた1つの環境。今回は既存のB.LEAGUE用を使う。 |
| Project Ref | Supabaseプロジェクトを識別する英数字。ホストAPIのURLを作るときに使う。 |
| CLI | ターミナルからSupabaseを操作する道具。関数のひな形作成、設定、デプロイで使う。 |
| Docker互換ランタイム | ローカルPC上でSupabaseのDB等をコンテナとして動かす仕組み。今回はローカル実行を省くため使わない。 |
| `config.toml` | Supabase CLIの設定ファイル。ローカル設定やFunctionごとのJWT検証設定を書く。 |
| JWT | ログイン済みユーザーを識別する認証トークン。今回の公開Sheets関数では呼び出し元に持たせない想定。 |
| `verify_jwt` | Supabaseの入口でJWTを必須にするかどうか。`false`は入口で必須チェックしないという意味で、DB権限を与える設定ではない。 |
| `auth: 'none'` | Functionのコード側で、ログイン情報のない呼び出しも受け付ける設定。URLを知る人なら誰でも呼べる。 |
| Secret / 秘密値 | DB接続キーなど、公開すると困る値。FunctionまたはGitHub Actionsのサーバー側だけに置き、Sheets・URL・ブラウザー・公開ファイル・Gitへ出さない。 |
| RLS | DBの行ごとに「誰が読めるか」を制限する仕組み。Function入口のJWT設定とは別の確認事項。 |
| CSV | カンマ区切りのテキスト表。Apps Scriptの`UrlFetchApp`で取得し、`Utilities.parseCsv`で表に変換する。 |
| デプロイ | ローカルのFunctionをSupabase上へ公開すること。公開URLが発行され、外部から呼ばれる。 |
| CORS | ブラウザー上のWebページが別ドメインのAPIを呼ぶときの制限。今回はApps Scriptのサーバー側`UrlFetchApp`から呼ぶため、ブラウザーのCORS制限には依存しない。 |

迷ったら、「Functionを公開できるか」と「FunctionからDBを読めるか」は別の問題だと考える。`verify_jwt = false`にしても、DBのRLSは別に働く。

## 決定した API 仕様

- ホスティング先: B.LEAGUEデータがある既存 Supabase プロジェクトの Edge Function
- Function 名: `fantasy-players`
- HTTP メソッド: `GET`
- リクエスト: `?date=YYYY-MM-DD`（JSTの試合日）
- 出力: UTF-8 CSV。Google Apps Script の `UrlFetchApp` でGETし、`Utilities.parseCsv` で読み込む。
- 成功時のContent-Type: `text/csv; charset=utf-8`。エラー時は `application/json; charset=utf-8`。
- データの更新・削除: APIからは行わない。
- 認証: Sheetsから呼べるよう公開GETにする。入口の `verify_jwt = false` とFunctionコードの `auth: 'none'` を組み合わせる。URLを知る人は誰でも呼べるため、公開スタッツだけを返す。
- 日付のエラー: `date` が未入力、`YYYY-MM-DD` 形式でない、または実在しない日付の場合は HTTP 400 と JSON を返す。
- 指定日に試合がない場合: 同じシーズン内で指定日より後の最初の試合日を探し、その日の全カードを返す。`game_date` は実際に返す試合日を示す。今季内に次の試合日がなければ HTTP 404 と JSON を返し、来季までは探さない。
- 試合日が見つかっても対象選手が0人の場合: HTTP 200で列名のみのCSVを返す。これは対象データがない正常応答であり、DB読み取りエラーとは区別する。
- 平均期間: 返す試合日のシーズン開始から、その試合日より前に終了した試合まで。
- 出場数: `play_time` が0より大きい試合だけを数え、DNPは平均の分母から除く。`is_playing` だけでは正の出場時間を持つ行も取りこぼすため、分母判定には使わない。
- 移籍選手: 今季の移籍前後の出場成績を合算する。CSVの `team_id` と `team_name` は対象試合のチームを示す。
- 今季未出場の選手: 平均を計算できないため候補から除く。
- 平均項目の欠損: 該当値を空欄で返す。必要な平均項目のどれかが欠ける選手のEFFはSheetsで計算しない。
- DB読み取り失敗: HTTP 500 と JSON を返し、空の正常CSVに見せない。
- EFFの計算: Sheets 上の式で行い、平均スタッツの降順に並べる。

確認済みの現行DBではシーズン値は `2026-27` の形式で、シーズン開始年は `games.year = 2026`。今季だけを対象にし、来季は検索しない。将来の対戦カードはDBへ保存せず、B.LEAGUE公式サイトのスケジュールをFunctionから取得する。DB内の `games` は終了済み試合の履歴として扱う。

### 静的サイトのSupabase読み取り（Issue #102）

GitHub Pagesにはサーバー処理がないため、ブラウザーからDBへ直接接続する方式は使わない。PagesをビルドするときにGitHub ActionsがSupabaseから必要なデータだけを読み、公開用JSONを生成する。Next.jsの静的サイトは同じサイト内のJSONを読み込む。

- JSON生成では `SUPABASE_URL` と `SUPABASE_SECRET_KEYS` をGitHub ActionsのSecretとして使う。値は生成処理の環境内だけで使い、Next.jsのブラウザー向け変数には渡さない。
- これらは日次スクレイピングですでに使っているリポジトリSecretと同じ名前。GitHubの `Settings > Secrets and variables > Actions` で名前が登録済みかだけを確認し、値を表示・コピーしない。新しく登録する場合は、Supabase DashboardのProject URLとサーバー専用キーを使い、Publishable keyではなくSecret key（旧画面では `service_role` と表示される場合がある）を選ぶ。サーバー専用キーはRLSを迂回できるため、GitHub ActionsのSecret以外へ置かない。
- 公開JSONに出すのは画面表示に必要な列だけ。生成物は公開サイトから誰でも取得できるため、秘密情報や公開しない列は書き出さない。
- 生成するファイルは `seasons.json`（シーズン一覧）、`seasons/<シーズン>.json`（そのシーズンの試合・順位・選手平均得点）、`games/<schedule_key>.json`（試合詳細）。`apps/web-static/public/data/` はビルド時に生成する作業用データで、Gitへコミットしない。
- GitHub Actionsの `Deploy to GitHub Pages` を開き、`Run workflow`で`main`を選んで実行すると、①DBから公開用データを読む、②JSONを生成、③Next.jsを静的ファイルへ変換、④GitHub Pagesへ公開、の順で進む。生成に失敗した場合は後続の公開まで進まない。
- Pagesは毎日03:30（日本時間）に再ビルドする。日次スクレイピングの後にデータを更新する想定。すぐに更新したい場合はGitHub Actionsの `Deploy to GitHub Pages` を手動実行する。
- Secretが不足してJSONを生成できない場合、ビルドを失敗させて古いデータを新しい公開データとして扱わない。
- この変更はサイトの読み取り方法だけを切り替える。live DBの匿名アクセス権変更は別途ユーザーが確認して実行する。

GitHub ActionsのSecretはリポジトリの `Settings > Secrets and variables > Actions` で管理する。現在の日次スクレイピングWorkflowも `SUPABASE_URL` と `SUPABASE_SECRET_KEYS` を参照する。Secretの値を確認のために画面へ表示したり、コードへ貼ったりしない。

#### #102のブランチで生成・ビルドを確認する

この確認は本番サイトへ公開せず、GitHub Actions上でデータ生成と静的サイトのビルドだけを行う。専用の自動テストはまだないため、処理結果とページ表示を人が確認する。

1. GitHubリポジトリの `Actions` を開き、左側から `Deploy to GitHub Pages` を選ぶ。
2. `Run workflow` を開き、ブランチ欄で `codex/issue-102-static-site-supabase` を選び、実行ボタンを押す。ブランチが一覧にない場合は、先にそのブランチのコードがGitHubへPushされていることを確認する。
3. 実行されたWorkflowの `build` を開き、`Generate public static data` と `Build static site` の両方が成功したことを確認する。Secretの値はログへ出さない。
4. feature branchでの実行では `deploy` が `skipped` になることを確認する。これは本番Pagesへ公開しないための正常な結果。
5. `build` が失敗した場合は、失敗したステップのエラーを確認する。JSON生成失敗なら、SupabaseのProject URL・サーバー専用キー・GitHub Secret名・DB列名を確認する。秘密値そのものをログへ貼らない。
6. `build` が成功したら、Artifacts欄に `github-pages` があればダウンロードし、展開した `data/seasons.json`、`data/seasons/<シーズン>.json`、`data/games/<schedule_key>.json` があることを確認する。JSONに選手名・試合情報が含まれることと、Secretや不要列が含まれていないことを見る。Artifactが画面に表示されない場合は、`Build static site` の成功と `deploy` のskipを確認すれば、このブランチ確認の完了条件を満たす。
7. このブランチ実行では公開URLの画面確認は行わない。本番公開後にトップページ、試合一覧、試合詳細を開き、読み込みエラーがなく情報が表示されることを確認する。

`deploy` ジョブは `main` からの実行だけ許可する設定。`main` の手動実行または日次スケジュールではビルド成功後にPagesへ公開されるため、feature branchの確認中は `main` を選ばない。

### Supabase Edge Functionを使う理由と注意点

既存のB.LEAGUEデータがSupabaseにあるため、同じプロジェクトへ読み取り用の小さなFunctionを置けば、別のAPIサーバーやデータ同期処理を増やさずに済む。APIは既存DBを読み取るだけで、Google SheetsがHTTP GETで結果を取得する。

| 候補 | この用途での利点 | 注意点 | 判断 |
| --- | --- | --- | --- |
| Supabase Edge Function | DBと同じサービス内に置ける。公開URLをSheetsから呼べる。既存プロジェクトを使える。 | 公開設定にするとURLを知る人は誰でも呼べる。DB権限は別途確認が必要。 | 採用 |
| Google Apps Script Webアプリ（APIホストとして） | Google Sheetsと同じサービス内で作れ、HTTPヘッダーや秘密値をコードから扱える。 | Supabaseへの接続情報をApps Script側にも管理し、別のコード・公開設定・利用枠を保守することになる。 | APIホストとしては不採用。Sheetsに紐づくApps ScriptをAPIクライアントとして使うこととは別の判断。 |
| VercelのAPI | HTTP APIを置ける。 | 現在このサイトにVercel版はなく、新たなアプリ・ホスティング先を保守することになる。 | 今回は採用しない |
| Google Colab | 試験的なデータ取得や一時実行に使える。 | ランタイムは停止・削除されることがあり、常時呼び出せるAPIの置き場所には向かない。[Colab FAQ](https://research.google.com/colaboratory/faq.html) | テスト用途に限定 |

2026-12-08時点で、SupabaseのFreeプランにはEdge Functionの呼び出しが組織全体で月500,000回まで含まれる。Functionごとの実行制限はメモリ256MB、CPU時間2秒、Freeプランの最大実行時間150秒。Google Apps ScriptのURL Fetch枠は個人アカウントで1日20,000回、Google Workspaceで1日100,000回だが、ユーザー単位で、変更される場合がある。現在のSupabase組織の契約プランと使用量はこの作業では確認していない。料金・上限は変わり得るため、利用開始時に[Supabase料金表](https://supabase.com/pricing)、[Functionの制限](https://supabase.com/docs/guides/functions/limits)、[Apps Scriptの割り当て](https://developers.google.com/apps-script/guides/services/quotas)を再確認する。Sheets利用の実際の使用量は各サービスのDashboardで確認する。

CLIが作るサンプルFunctionはAPIキーを要求する設定の場合がある。今回のFunctionはSheetsから呼べる公開GETとして `auth: 'none'` を使う。これは呼び出し元を認証しない設定であり、DBの読み取り権限を与える設定ではない。生テーブルへの匿名読み取りは制限する方針なので、FunctionからDBを読むための秘密キーはサーバー側のFunctionにだけ置き、URL、Sheets、Apps Script、Gitへ出さない。[Supabaseの公開Function認証](https://supabase.com/docs/guides/functions/auth)

### CSV に含める列

1行は「指定日の1試合 × そのチームの1選手」とする。名前は表示用、IDは照合用。

| 列 | 意味 |
| --- | --- |
| `game_date` | 試合日（JST） |
| `season` | 試合のシーズン。例: `2026-27`。 |
| `schedule_key` | 試合を識別するID |
| `team_id` | 選手側チームID |
| `team_name` | チーム名（表示用） |
| `opponent_team_id` | 対戦相手チームID |
| `player_id` | 選手ID |
| `player_name` | 選手名（表示用） |
| `position` | 選手ポジション。公式プロフィールの値を保持し、未設定時は空欄。 |
| `games_played` | 平均の分母にした出場試合数 |
| `average_points` | 平均得点 |
| `average_total_rebounds` | 平均トータルリバウンド |
| `average_assists` | 平均アシスト |
| `average_steals` | 平均スティール |
| `average_blocks` | 平均ブロック |
| `average_fouls_drawn` | 平均被ファウル |
| `average_turnovers` | 平均ターンオーバー |
| `average_blocks_received` | 平均被ブロック |
| `average_fouls` | 平均ファウル |
| `average_fga` / `average_fgm` | 平均フィールドゴール試投数 / 成功数 |
| `average_fta` / `average_ftm` | 平均フリースロー試投数 / 成功数 |
| `average_eff` | `player_game_stats.efficiency` のシーズン平均。Sheets側のEFF計算と照合する参考値。 |

列の順序は上表のとおり。対戦相手はIDのみ返し、チーム名・選手名は表示のために返す。`position` は `players.position` の現在値を返し、複数ポジション表記はそのまま保持する。未設定の場合はCSVの空欄にする。1試合に出る両チームについて、対象チームごとに選手1人を1行として出力する。試合日の候補選手は対象チームの所属情報から選び、シーズン平均は `player_id` 単位で集計する。移籍前後で `team_id` が異なる選手も、同じ `player_id` の正の出場時間を持つ試合を合算することを、今季2チームで出場した2選手の実データで確認済み。`average_eff` は公開FunctionのCSVに追加されている照合用の列であり、候補一覧の順位は各平均スタッツからSheets側で計算する。

CSVの形の例（数値・ID・名前は説明用の架空値）:

```csv
game_date,season,schedule_key,team_id,team_name,opponent_team_id,player_id,player_name,position,games_played,average_points,average_total_rebounds,average_assists,average_steals,average_blocks,average_fouls_drawn,average_turnovers,average_blocks_received,average_fouls,average_fga,average_fgm,average_fta,average_ftm,average_eff
2026-12-07,2026-27,51000001,100,チームA,200,7001,選手A,PG/SG,10,15.2,6.1,3.4,1.2,0.8,4.1,2.0,0.3,2.1,12.0,5.5,4.0,3.0,18.9
```

B.LEAGUE公式のEFFは、得点・アシスト・ブロック・スティール・被ファウル・トータルリバウンドを加点し、ターンオーバー・被ブロック・ファウル・シュート失敗を減点する。2Pと3Pの失敗数の合計は `FGA - FGM` なので、Sheets の式は次の形にできる。

```text
平均EFF = average_points
         + average_total_rebounds
         + average_assists
         + average_steals
         + average_blocks
         + average_fouls_drawn
         - average_turnovers
         - average_blocks_received
         - average_fouls
         - (average_fga - average_fgm)
         - (average_fta - average_ftm)
```

平均値を小数1桁などに丸めてから計算すると、丸め誤差が出る。APIは可能な限り未丸めの平均値を返す。Sheetsでは必要な平均項目がすべて数値のときだけ上式を計算し、空欄があればEFF欄も空欄にする。

### #97 の実データ確認結果と集計手順

2026-27シーズンのlive DBを読み取りSQLで確認した。Functionで再現するときは、次の順序で扱う。

1. 指定日以降で同シーズン内に最初に試合がある日を公式スケジュールから探す。カードごとに実際の試合日、ホーム・アウェイの `team_id`、対戦相手IDを得る。日程はDBへ保存しない。
2. その日の2チームに所属する候補選手を所属情報から選ぶ。現行所属は `player_affiliations` の有効な所属を使う。今季出場がない選手は平均を作れないので候補から除く。
3. 各候補選手について `player_game_stats` と `games` を `schedule_key` で結合し、対象シーズンかつ対象試合日より前に終了した試合だけを見る。
4. `play_time` が0より大きい行だけを採用し、`player_id` ごとに出場試合数と各スタッツの平均を計算する。ここでは所属先の `team_id` で絞らないため、移籍前後の記録が同じ平均に含まれる。
5. CSVの `team_id` は次の試合で出場する所属チームを示す。選手のシーズン平均を集計する `player_id` とは別の役割である。

確認結果:

| 確認項目 | 実データの結果 | APIでの扱い |
| --- | --- | --- |
| 出場行の判定 | `is_playing=true` は2,530行すべて正の出場時間。`is_playing=false` の3,432行中、2,884行は正の出場時間、548行はDNP。正の出場時間を持つ行は合計5,414行。 | `is_playing` ではなく、正の `play_time` を分母判定に使う。 |
| EFF・平均項目の欠損 | 出場5,414行で公式EFF欠損0件、必要スタッツ欠損0件。 | 現在の対象データでは平均計算に必要な値が揃っている。 |
| EFF式との照合 | 5,414行中5,363行一致、51行不一致。51行すべて公式EFFが計算値より1低い。 | 1点差は許容し、Sheetsでは平均スタッツからEFFを計算する。 |
| 現行所属との照合 | 今季出場した351選手で有効な所属があり、全員の所属チームが最新出場時の `team_id` と一致。 | 次試合の候補選手は所属情報で選ぶ。所属情報が将来の移籍を即時反映する保証はない。 |
| 今後の日程 | DBには今日以降の試合がなく、収録済み試合は終了済み。 | 指定日以降のカードは公式スケジュールから都度取得し、DBへ追加しない。 |

個別照合では、選手ID `15811`（佐藤卓磨）は20試合、得点合計126・平均6.3、リバウンド合計46・平均2.3、アシスト合計26・平均1.3だった。DBの公式EFF合計は101で、公式プロフィール表示の102と1点差がある。この差はAPI用途への影響が小さいものとして許容した。

移籍をまたぐ集計も、異なる2チームで出場した選手を `player_id` でまとめて確認した。

| 選手ID | 選手名 | 出場チームID | 合算出場試合数 | 得点平均 |
| --- | --- | --- | ---: | ---: |
| `51000717` | デジョン・ジャロウ | `706`, `726` | 10 | 14.1 |
| `51000515` | ラウリー・アルキンズ | `712`, `726` | 21 | 18.6667 |

この確認により、移籍前後の成績は選手ID単位で合算し、次試合の所属チームは別に出力する仕様とする。

## Supabase の作業手順

### ステップ1: 正しいSupabaseプロジェクトを見つける

この作業では、B.LEAGUEの試合・選手データがすでに入っているSupabaseプロジェクトを使う。プロジェクトを新規作成すると別の空DBになるので、作らない。

1. Webブラウザーで [Supabase Dashboard](https://supabase.com/dashboard) を開き、普段のSupabaseアカウントでログインする。
2. プロジェクト一覧から、B.LEAGUEのDBが入っているプロジェクトをクリックする。表示名だけで確信が持てなければ、ここでは進まず、Project Settingsを変更しない。
3. 左下の歯車アイコン（Project Settings）を開き、`General` の中の `Project Reference` または `Reference ID` を確認する。公式の表記場所は `Settings > General > Project Settings > Reference ID`。
4. Project Refをメモ帳へ一時的に控える。これはキーやパスワードではなくプロジェクトIDだが、以降のURLやCLIコマンドでどのプロジェクトを指すか確認するために使う。
5. ブラウザーのURLが `https://<ここがProject Ref>.supabase.co` の形なら、`< >`の間がProject Ref。
6. 左側の `Table Editor` を開き、テーブル一覧に `games`、`player_game_stats`、`players` があるかを見る。表を編集したり、行を削除したりしない。

ここでの「Project Ref」はSupabase上のリモートプロジェクトを示す値。リポジトリの `supabase/config.toml` にある `project_id = "bleague-stats"` はローカル開発用の呼び名で、同じ値だと決めつけない。確認場所は[Supabase公式用語集](https://supabase.com/docs/guides/graphql#term-reference)にも記載されている。

### ステップ2: 作業場所を確認する

1. Finderまたはターミナルで、リポジトリ `B_Stats_Site` の一番上（ルート）を作業場所にする。
2. このリポジトリには `supabase/config.toml` がもうある。`supabase init` は「Supabaseの初期フォルダーを新しく作る」コマンドなので、重ねて実行しない。
3. `supabase/migrations/20260221_init.sql` は古いテーブル構成で、現在の正本スキーマと一致しない。API作業で `supabase db reset`、migrationの適用、DB再構築をしない。

### ステップ3: Supabase CLIを準備する

#### CLIとは

CLIは、ターミナル（文字でパソコンへ指示するアプリ）からSupabaseを操作する道具。今回のFunctionをリポジトリ内のファイルとして管理するために使う。

1. ターミナルを開く。
2. このリポジトリの基準に合わせ、Node.js 20.19以上の20系を使う。HomebrewでCLIを入れるためにNode.jsが必要という意味ではなく、リポジトリ内の他の開発作業との互換性のため。
3. macOSでHomebrewが使える場合は次を実行する。HomebrewはmacOS用のアプリ・ツール導入コマンド。

   ```bash
   brew install supabase/tap/supabase
   ```

4. インストール後、次を実行する。

   ```bash
   supabase --version
   ```

   バージョン番号が表示されればCLIが見つかっている。`command not found`と出たら、CLIが未導入かターミナルのPATHが未更新なので、その時点で止める。
5. この手順ではDocker Desktopを導入しない。`supabase start` とローカルの `supabase functions serve` は省略し、クラウド上のSupabaseへデプロイした後に確認する。Dockerはローカルテストを行いたい場合だけ必要。

CLIのインストール方法は[Supabase公式CLIガイド](https://supabase.com/docs/guides/local-development/cli/getting-started)を参照する。CLIのインストール時にHomebrewがCommand Line Toolsの更新を求めた場合は、macOSの「システム設定 > 一般 > ソフトウェアアップデート」から更新する。これはSupabase CLIのバージョン違いではない。

### ステップ4: CLIへログインし、対象プロジェクトを見分ける

1. ターミナルで、リポジトリのルートに移動する。Finderでフォルダーを開いてからターミナルで開く方法でもよい。
2. 次を入力する。

   ```bash
   supabase login
   ```

   CLIが案内する認証手順に従う。ログイン用トークンが表示・入力されても、Issue、Sheets、ソースコードには貼らない。
3. 次を入力して、アカウントで見えるSupabaseプロジェクトを一覧表示する。

   ```bash
   supabase projects list
   ```

4. 一覧の `ID` と `NAME` を確認する。`NAME`がB.LEAGUE用プロジェクトの表示名と一致する行を探し、その行の `ID` がProject Ref。
5. その `ID` がステップ1で控えたProject Refと同じことを確かめる。違う場合はコマンドを続けず、Dashboardで選んだプロジェクトをもう一度確認する。

### ステップ5: 作業フォルダーとSupabaseプロジェクトを紐づける

「link（リンク）」は、これからこのフォルダーで行うSupabaseコマンドの接続先を指定する操作。DBの表やデータを変更する操作ではない。

1. ターミナルが `B_Stats_Site` のルートにいることを確認する。
2. `YOUR_PROJECT_REF` をステップ4で確認した実際のIDに置き換えて実行する。

   ```bash
   supabase link --project-ref YOUR_PROJECT_REF
   ```

3. 成功メッセージが出たら、リンク完了。エラーや予想外のプロジェクトIDが出たら、先へ進まず止める。

`YOUR_PROJECT_REF`を文字どおり入力しない。山括弧も付けない。自分が選んだプロジェクトのIDに置き換えるための説明用文字列。

### ステップ6: Functionの入れ物を作る

Functionは、HTTPリクエストを受け取り、処理結果を返す1つのプログラム。ここでは名前をURLの一部にも使うので、小文字とハイフンにする。

1. 次を実行する。

   ```bash
   supabase functions new fantasy-players
   ```

2. リポジトリに `supabase/functions/fantasy-players/index.ts` ができたことを確認する。
3. これはローカルに空のひな形を作った段階。まだSupabase上には公開されておらず、本番DBも変更していない。

コードはTypeScript / Denoで書く。DenoはEdge Functionの実行環境。Supabase Dashboardのブラウザーエディターからも作れるが、現在そのエディターにはGitの履歴やロールバックがない。今回はリポジトリ内のファイルを正本にする。[Dashboard手順の注意](https://supabase.com/docs/guides/functions/quickstart-dashboard)

### ステップ7: Sheetsから呼ぶための入口設定をする

スプレッドシートに紐づくApps Scriptから `UrlFetchApp.fetch` でGETする。今回のAPIは公開データだけを返すため、公開GETエンドポイントとして呼び出し、Sheets側にAPIキーやSupabaseの秘密キーを置かない。

1. テキストエディターでリポジトリの `supabase/config.toml` を開く。
2. 既存の設定は削除・変更しない。ファイル末尾に次を追加する。

   ```toml
   [functions.fantasy-players]
   verify_jwt = false
   ```

3. 保存する。

この設定は「Supabase入口で、ログイン済みユーザーのJWTを必須にしない」という意味。Functionのコード側も `withSupabase({ auth: 'none' }, ...)` にして、呼び出し元のAPIキーを要求しないようにする。CLIが作ったサンプルコードに `auth: ['publishable', 'secret']` がある場合は、そのまま使わず、実装時に公開用の設定へ置き換える。Function名の`fantasy-players`と設定名が同じでないと別Functionの設定になる。Apps Scriptはこの公開URLへ日付だけを渡し、HTTPヘッダーへ秘密値を追加しない。

この設定をすると、SheetsだけでなくURLを知る人なら誰でも呼び出せる。返却するのはチーム・選手の公開スタッツだけにし、入力日付を検査して、DBを書き換える処理を作らない。[認証の公式説明](https://supabase.com/docs/guides/functions/auth)

### ステップ8: SecretsとDBの読み取り権限を確認する

#### 今入力するSecretはあるか

この段階では**追加するSecretはありません**。SupabaseはFunction用の`SUPABASE_URL`やAPIキーを実行環境へ提供する。値をDashboardからコピーしてソースコードやSheetsへ貼らない。

#### なぜDBの権限を別に確認するのか

Functionの公開設定と、Functionからテーブルを読めるかは別。公開GETを許可しても、DBのRLSが読み取りを拒否することがある。逆に、特権キーを使うとRLSを迂回するため、必要性が確認できるまで選ばない。

確認した live DB では主要テーブルに匿名SELECTポリシーがある。ユーザーは生テーブルへの匿名読み取りを制限する方針を選び、静的サイトをビルド時生成JSONへ切り替えることにした。API Functionは公開GETの入口とし、DB接続用の秘密キーをサーバー側だけで使う。`auth: 'none'` はAPIを誰でも呼べるようにする設定であり、FunctionにDBの読み取り権限を与える設定ではない。秘密キーをSheets、URL、ブラウザーコード、公開ファイル、Gitへ出さない。[Secretsの公式説明](https://supabase.com/docs/guides/functions/secrets)

### ステップ9: ローカル実行（今回は省略）

この手順では、Docker Desktopを導入せず `supabase start` と `supabase functions serve` も実行しない。Functionのローカル確認は必須ではなく、Supabaseへデプロイした後に公開URLで確認する。後日ローカル実行を希望する場合はDocker互換ランタイムが必要。このリポジトリの初期migrationは旧テーブル構成なので、ローカルDBを作り直したり本番データをコピーしたりしない。

### ステップ10: 正常・異常ケースを確認する

API実装後に行う確認項目。この手順ではローカル実行を省略するため、Issue #102 の静的サイト対応を含む先行作業が終わり、FunctionをSupabaseへデプロイした後に公開URLで確認する。

| 確認ケース | URLの例 | 期待する結果 |
| --- | --- | --- |
| 試合のある日 | `...?date=2026-12-07` | HTTP 200、CSVヘッダーとその日のカード・選手行 |
| 指定日に試合がないが、今季内に後日の試合がある | `...?date=YYYY-MM-DD`（今季の試合がない日） | HTTP 200、次に試合がある日の全カード。CSVの `game_date` が実際の試合日 |
| 日付の書式が違う | `...?date=2026/12/07` | HTTP 400、JSONエラー |
| 日付を省略 | `.../fantasy-players` | HTTP 400、JSONエラー |
| 今季内に次の試合日がない | 正しい日付 | HTTP 404、JSONエラー。来季の試合は探さない |
| DB読み取りに失敗 | 正常な日付 | HTTP 500、JSONエラー。空の正常CSVに見せない |
| GET以外のメソッド | POSTなど | HTTP 405、`Allow: GET`ヘッダー |

JSONエラーの本文例:

| HTTP状態 | 場合 | JSON本文の例 |
| --- | --- | --- |
| 400 | `date` が未入力、または形式違い | `{"error":"date must be YYYY-MM-DD"}` |
| 404 | 今季内に次の試合日がない | `{"error":"no upcoming games remain in this season"}` |
| 500 | DB読み取りに失敗 | `{"error":"failed to read data"}` |

エラー応答には内部のSQL、キー、接続情報を含めない。

`?date=...`はクエリパラメータ。URLで条件を指定している。HTTPステータスはリクエスト結果の番号で、200は成功、400は入力エラー、500番台はサーバー側のエラーを表す。

### ステップ11: CSVの内容を確かめる

公開URLのCSVをGoogle Sheetsまたはテキストエディターで確認する。1行が「1試合の1チームの1選手」になっているか、日付・シーズン・試合ID・チームID・対戦相手ID・選手ID・表示名・ポジション・出場試合数・EFF計算に必要な平均スタッツがあるかを見る。`position` が選手プロフィールと一致し、未設定なら空欄であることも確認する。スタッフ行や、指定日（またはスキップ後の日）の対戦相手でないチームが混ざっていないことも確認する。

平均値は小数1桁などへ先に丸めない。必要な平均項目に空欄がある選手では、Sheets側のEFF欄も空欄にする。今季は出場時間が正の行が5,414件あり、公式EFF欠損は0件だった。成績平均の分母は正の出場時間を持つ試合数とする。移籍選手の平均は同一 `player_id` の今季出場を所属チーム間で合算する。

### ステップ12: Supabaseへ公開して確認する

「デプロイ」はFunctionをSupabaseの公開サーバーへ送る操作。完了すると外部からURLで呼べる。このAPIは匿名GETを許可するため、秘密キーをFunction側に限定し、読み取り専用の処理と公開するCSV内容を確認する。ローカルテストを省いた場合は、デプロイ後にステップ10・11の確認を行う。Supabase CLIはDockerなしでもAPI経由でFunctionをデプロイできる。[公式クイックスタート](https://supabase.com/docs/guides/functions/quickstart)

1. Project RefがB.LEAGUE用のものと一致することを確認する。
2. `supabase/functions/fantasy-players/` のFunctionコードと `supabase/config.toml` をGit差分で確認する。
3. Issue #102 の静的サイト対応を完了し、Functionの読み取り専用動作と公開CSV内容を確認してから、次を実行する。

   ```bash
   supabase functions deploy fantasy-players --project-ref YOUR_PROJECT_REF
   ```

4. 完了後の公開URLは次の形になる。

   ```text
   https://YOUR_PROJECT_REF.supabase.co/functions/v1/fantasy-players?date=2026-12-07
   ```

5. ブラウザーでURLを開き、CSVが返るか確認する。日付を変えた場合に、該当日または同じシーズン内で次に試合がある日のCSVになることも確認する。エラー時はDashboardのEdge FunctionsからFunctionを開き、Logs（実行記録）を見る。

デプロイコマンドは本番のSupabaseプロジェクトへFunctionを公開する。CLIが確認を求めたらProject RefとFunction名を読み直す。違う接続先なら中止する。

## Google スプレッドシートから使う（Apps Script）

今回の構成では、Supabase Edge FunctionがAPI、Apps Scriptがスプレッドシート側の呼び出し元である。Apps ScriptをWebアプリとしてデプロイする必要はない。HTML Serviceのダイアログから `google.script.run` でサーバー側関数を呼び、その関数が `UrlFetchApp.fetch` でAPIへGETする。[HTML Serviceからサーバー関数を呼ぶ方法](https://developers.google.com/apps-script/guides/html/communication)、[UrlFetchApp](https://developers.google.com/apps-script/reference/url-fetch/url-fetch-app)、[CSV解析](https://developers.google.com/apps-script/reference/utilities/utilities#parsecsvcsv)を参照する。

### スプレッドシートの構成

| シート | 用途 |
|---|---|
| `操作` | メニューから取得日を選ぶ。日付はポップアップで選択する。 |
| `APIデータ` | APIが返すCSVをヘッダー行ごと保存する。Apps Scriptが取得成功後に内容を更新する。 |
| `候補一覧` | 平均スタッツから平均EFFを計算し、候補選手をEFF降順で表示する。 |

### Apps Scriptの接続

1. スプレッドシートで **拡張機能 > Apps Script** を開く。スプレッドシートに紐づくプロジェクトを使う。
2. `.gs` ファイルに `API_URL`、`onOpen`、`showDatePicker`、`fetchFantasyPlayersForDate(date)` を置き、HTMLファイル `DatePicker` に日付入力と取得ボタンを置く。`.gs` ファイル名は任意だが、HTML名と `createHtmlOutputFromFile` の名前は一致させる。
3. `API_URL` には `https://<Project Ref>.supabase.co/functions/v1/fantasy-players` の形でURLを設定する。Project Refは公開識別子であり、APIキーや秘密値をURL、Apps Script、シートへ追加しない。
4. `onOpen` が追加する **スタッツ取得 > 試合日を選んで取得** を選び、ポップアップの日付を指定する。
5. 取得ボタンは選択した `YYYY-MM-DD` を `google.script.run` で `fetchFantasyPlayersForDate(date)` に渡す。関数は `?date=YYYY-MM-DD` を付けてAPIをGETし、HTTP状態とCSVヘッダーを確認してから `Utilities.parseCsv` で解析する。
6. 200以外、または想定外のCSVではエラーを表示する。検証後にだけ `APIデータ` シートを書き換える。HTTP 200でヘッダーのみの場合は、API仕様上、対象選手が0人の正常応答である。

初回実行ではApps Scriptの権限確認が出る。外部リクエストとスプレッドシート編集に必要な権限だけを確認して許可する。実行が止まったように見える場合は、Apps Scriptの **実行数（Executions）** で `fetchFantasyPlayersForDate` の実行履歴とエラーを確認し、Supabase DashboardのFunctionログと時刻を照合する。`showDatePicker`だけが履歴にあり、取得関数がなければ、HTMLの取得ボタンから `google.script.run` への呼び出しがつながっていない。

### 候補一覧の計算と表示

`候補一覧`の見出しは次の順にする。

```text
順位 | 平均EFF | 選手名 | チーム | 対戦相手 | 平均得点 | 平均リバウンド | 平均アシスト | 平均ブロック | 平均スティール
```

APIの1行は「1試合 × 1チーム × 1選手」で、`team_id` と `team_name`、`opponent_team_id` を含む。APIは対戦相手名ではなくIDを返す。名前表示が必要なら、`APIデータ`の `team_id` / `team_name` を対応表として `opponent_team_id` を検索する。候補一覧の平均EFFは各平均スタッツからSheets側で計算し、降順で並べる。APIの `average_eff` は元データ照合用の参考値として使い、候補一覧の計算値と差があれば両方の定義を確認する。

EFFは平均スタッツを丸める前に計算する。平均項目が欠けている場合はEFFを空欄にし、順位一覧へ含めない。表示形式は `0.00` に設定すると、15も `15.00` と表示できる。順位、ID、出場試合数は整数の表示形式を維持する。

### 利用時の確認

| 確認 | 合格条件 |
|---|---|
| 日付選択 | ポップアップで選んだ日付がAPIへ渡る。 |
| 正常取得 | `APIデータ`のCSV列とAPI応答が一致し、候補一覧に選手が表示される。 |
| 順位 | 平均EFFの高い順に並び、順位列が1から振られる。 |
| 日付変更 | 別日を選んで再取得すると、その日または同じシーズン内で次に試合がある日のカード・候補へ切り替わる。 |
| エラー | HTTPエラーやCSV形式不正がポップアップに表示され、正常な0件データとして扱われない。失敗時に前回のAPIデータが残る場合は、前回取得分と分かるようにする。 |

### 2026-12-11 利用者による確認結果

利用者が公開APIとGoogleスプレッドシートで確認し、以下は期待どおり動作したとの報告を受けた。入力した具体的な日付とHTTPレスポンス本文は記録していない。

| ケース | 利用者確認結果 |
|---|---|
| 有効な試合日を選び、APIから候補を取得 | 成功。APIデータがシートへ書き込まれ、候補一覧に表示された。 |
| 別の日付へ変更 | その日付に対応する試合・候補へ切り替わった。 |
| 試合のない日を指定 | 同一シーズン内の次の試合日へ切り替わった。 |
| 日付形式が不正 | 期待したエラー応答になった。 |
| シーズン内に次の試合日がない | 期待したエラー応答になった。 |

この結果は利用者の実行確認に基づく。ここで個別のAPIログやレスポンス本文を独立に照合したものではない。

### 2026-12-12 利用者による追加確認結果

利用者から、次の2ケースも問題なく動作したと確認した。

| ケース | 利用者確認結果 |
|---|---|
| EFF計算に必要な平均スタッツが欠損 | 不完全な選手行を正常なEFF順位として扱わないことを確認。 |
| DB読み取り失敗 | エラーとして扱われ、正常な0件応答と誤認しないことを確認。 |

この確認も利用者の実行報告に基づく。個別のAPIログやエラー本文は記録していない。

不正日付、試合なし、EFF欠損、DB読み取り失敗のAPI応答は、前節の正常・異常ケース表で確認する。公開URLは認証なしで呼べるため、公開スタッツ以外を返さず、秘密値をクエリやシートへ追加しない。

### 更新頻度・キャッシュ・データ鮮度

- 現在のスプレッドシートは、メニューからユーザーが実行したときだけ取得する。Apps Scriptの時間主導トリガーは設定しない。
- 取得のたびにAPIへGETする。Functionコードには `CacheService` や `Cache-Control` の明示設定がないため、アプリケーション側で前回レスポンスを再利用しない。
- 試合日程はFunctionがB.LEAGUE公式スケジュールをリクエスト時に確認する。選手平均は、その時点でSupabaseへ保存済みの確定試合データに基づく。スクレイピング・DB投入より前の試合成績は反映されない。
- Apps ScriptのURL Fetch利用枠とSupabase Edge Functionの契約・呼び出し枠は変更され得る。利用開始時は公式の[Apps Script割り当て](https://developers.google.com/apps-script/guides/services/quotas)、[Supabase料金](https://supabase.com/pricing)、[Edge Function制限](https://supabase.com/docs/guides/functions/limits)で現行値を確認する。

日付選択ポップアップで正常終了メッセージが出た時点が直近の成功取得である。現在のシート構成では成功日時をセルへ記録しないため、前回のデータが残る場合は、取得に失敗した後の古い結果でないかをApps Scriptの実行履歴で確認する。

## Issue の進め方

Issue は次の順に進める。前の工程の完了条件を満たしてから次へ移る。

1. [#96 APIの実行場所とレスポンス仕様を決める](https://github.com/tj-999-comp/B_Stats_Site/issues/96)
2. [#97 試合・選手・チーム・平均EFFのデータを確認する](https://github.com/tj-999-comp/B_Stats_Site/issues/97)
3. [#98 読み取り専用のGETランキングAPIを実装する](https://github.com/tj-999-comp/B_Stats_Site/issues/98)
4. [#99 GoogleスプレッドシートからAPIを読み込む](https://github.com/tj-999-comp/B_Stats_Site/issues/99)
5. [#100 APIの確認・公開・運用手順をまとめる](https://github.com/tj-999-comp/B_Stats_Site/issues/100)

## 今回の対象外

- Vercel版サイト/API Route
- カードレアリティ、ポジション、応援バッジ等の加点
- チーム編成ボーナスや「最適な5人」の組み合わせ最適化
- 怪我・欠場の予測、将来の成績予測
- APIからのDB書き込み
