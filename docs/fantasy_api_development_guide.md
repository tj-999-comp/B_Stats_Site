# ファンタジー選手データ API 開発手順書

作成日: 2026-12-07
更新日: 2026-12-08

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
| Secret / 秘密値 | DB接続キーなど、公開すると困る値。Functionのサーバー側だけに置き、Sheets・URL・Gitに書かない。 |
| RLS | DBの行ごとに「誰が読めるか」を制限する仕組み。Function入口のJWT設定とは別の確認事項。 |
| CSV | カンマ区切りのテキスト表。Google Sheetsの`IMPORTDATA`で読み込む。 |
| デプロイ | ローカルのFunctionをSupabase上へ公開すること。公開URLが発行され、外部から呼ばれる。 |
| CORS | ブラウザー上のWebページが別ドメインのAPIを呼ぶときの制限。Sheetsの`IMPORTDATA`だけで使う場合は通常設定しない。 |

迷ったら、「Functionを公開できるか」と「FunctionからDBを読めるか」は別の問題だと考える。`verify_jwt = false`にしても、DBのRLSは別に働く。

## 決定した API 仕様

- ホスティング先: B.LEAGUEデータがある既存 Supabase プロジェクトの Edge Function
- Function 名: `fantasy-players`
- HTTP メソッド: `GET`
- リクエスト: `?date=YYYY-MM-DD`（JSTの試合日）
- 出力: UTF-8 CSV。Google Sheets の `IMPORTDATA` で読み込む。
- 成功時のContent-Type: `text/csv; charset=utf-8`。エラー時は `application/json; charset=utf-8`。
- データの更新・削除: APIからは行わない。
- 認証: Sheetsから呼べるよう公開GETにする。入口の `verify_jwt = false` とFunctionコードの `auth: 'none'` を組み合わせる。URLを知る人は誰でも呼べるため、公開スタッツだけを返す。
- 日付のエラー: `date` が未入力、`YYYY-MM-DD` 形式でない、または実在しない日付の場合は HTTP 400 と JSON を返す。
- 指定日に試合がない場合: 同じシーズン内で指定日より後の最初の試合日を探し、その日の全カードを返す。`game_date` は実際に返す試合日を示す。今季内に次の試合日がなければ HTTP 404 と JSON を返し、来季までは探さない。
- 試合日が見つかっても対象選手が0人の場合: HTTP 200で列名のみのCSVを返す。これは対象データがない正常応答であり、DB読み取りエラーとは区別する。
- 平均期間: 返す試合日のシーズン開始から、その試合日より前に終了した試合まで。
- 出場数: `is_playing` が出場を示す行だけを数え、DNPは平均の分母から除く。列名と実際の意味は #97 で確認する。
- 移籍選手: 今季の移籍前後の出場成績を合算する。CSVの `team_id` と `team_name` は対象試合のチームを示す。
- 今季未出場の選手: 平均を計算できないため候補から除く。
- 平均項目の欠損: 該当値を空欄で返す。必要な平均項目のどれかが欠ける選手のEFFはSheetsで計算しない。
- DB読み取り失敗: HTTP 500 と JSON を返し、空の正常CSVに見せない。
- EFFの計算: Sheets 上の式で行い、平均スタッツの降順に並べる。

指定日のシーズンへの対応付け（特に指定日に試合がない場合）は、B.LEAGUEのシーズン期間と現行DBの値を #97 で照合して確定する。

### Supabase Edge Functionを使う理由と注意点

既存のB.LEAGUEデータがSupabaseにあるため、同じプロジェクトへ読み取り用の小さなFunctionを置けば、別のAPIサーバーやデータ同期処理を増やさずに済む。APIは既存DBを読み取るだけで、Google SheetsがHTTP GETで結果を取得する。

| 候補 | この用途での利点 | 注意点 | 判断 |
| --- | --- | --- | --- |
| Supabase Edge Function | DBと同じサービス内に置ける。公開URLをSheetsから呼べる。既存プロジェクトを使える。 | 公開設定にするとURLを知る人は誰でも呼べる。DB権限は別途確認が必要。 | 採用 |
| Google Apps Script Webアプリ | Google Sheetsと同じサービス内で作れ、HTTPヘッダーや秘密値をコードから扱える。 | Supabaseへの接続情報をApps Script側にも管理し、別のコード・公開設定・利用枠を保守することになる。 | SupabaseにAPIを置く方針に合わせて不採用 |
| VercelのAPI | HTTP APIを置ける。 | 現在このサイトにVercel版はなく、新たなアプリ・ホスティング先を保守することになる。 | 今回は採用しない |
| Google Colab | 試験的なデータ取得や一時実行に使える。 | ランタイムは停止・削除されることがあり、常時呼び出せるAPIの置き場所には向かない。[Colab FAQ](https://research.google.com/colaboratory/faq.html) | テスト用途に限定 |

2026-12-08時点で、SupabaseのFreeプランにはEdge Functionの呼び出しが組織全体で月500,000回まで含まれる。Functionごとの実行制限はメモリ256MB、CPU時間2秒、Freeプランの最大実行時間150秒。Google Apps ScriptのURL Fetch枠は個人アカウントで1日20,000回、Google Workspaceで1日100,000回だが、ユーザー単位で、変更される場合がある。現在のSupabase組織の契約プランと使用量はこの作業では確認していない。料金・上限は変わり得るため、利用開始時に[Supabase料金表](https://supabase.com/pricing)、[Functionの制限](https://supabase.com/docs/guides/functions/limits)、[Apps Scriptの割り当て](https://developers.google.com/apps-script/guides/services/quotas)を再確認する。Sheets利用の実際の使用量は各サービスのDashboardで確認する。

CLIが作るサンプルFunctionはAPIキーを要求する設定の場合がある。そのままではSheetsの `IMPORTDATA` から呼べないため、公開関数として `auth: 'none'` を使う。これは呼び出し元を認証しない設定であり、DBの読み取り権限を与える設定ではない。FunctionからDBを読む方法、RLS、必要なキーは #97 で確認し、秘密値はFunction側だけに置く。[Supabaseの公開Function認証](https://supabase.com/docs/guides/functions/auth)

### CSV に含める列

1行は「指定日の1試合 × そのチームの1選手」とする。名前は表示用、IDは照合用。

| 列 | 意味 |
| --- | --- |
| `game_date` | 試合日（JST） |
| `season` | 試合のシーズン。現行DBの値と表示形式は #97 で照合する。 |
| `schedule_key` | 試合を識別するID |
| `team_id` | 選手側チームID |
| `team_name` | チーム名（表示用） |
| `opponent_team_id` | 対戦相手チームID |
| `player_id` | 選手ID |
| `player_name` | 選手名（表示用） |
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

列の順序は上表のとおり。対戦相手はIDのみ返し、チーム名・選手名は表示のために返す。1試合に出る両チームについて、対象チームごとに選手1人を1行として出力する。出場選手と試合日の所属を結び付ける実データ上の方法は #97 で確認する。

CSVの形の例（数値・ID・名前は説明用の架空値）:

```csv
game_date,season,schedule_key,team_id,team_name,opponent_team_id,player_id,player_name,games_played,average_points,average_total_rebounds,average_assists,average_steals,average_blocks,average_fouls_drawn,average_turnovers,average_blocks_received,average_fouls,average_fga,average_fgm,average_fta,average_ftm
2026-12-07,2026-27,51000001,100,チームA,200,7001,選手A,10,15.2,6.1,3.4,1.2,0.8,4.1,2.0,0.3,2.1,12.0,5.5,4.0,3.0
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

`IMPORTDATA`は呼び出し時に任意のログイン用HTTPヘッダーを追加できない。そのため、今回のAPIは公開データのみを返す公開GETエンドポイントにする。

1. テキストエディターでリポジトリの `supabase/config.toml` を開く。
2. 既存の設定は削除・変更しない。ファイル末尾に次を追加する。

   ```toml
   [functions.fantasy-players]
   verify_jwt = false
   ```

3. 保存する。

この設定は「Supabase入口で、ログイン済みユーザーのJWTを必須にしない」という意味。Functionのコード側も `withSupabase({ auth: 'none' }, ...)` にして、呼び出し元のAPIキーを要求しないようにする。CLIが作ったサンプルコードに `auth: ['publishable', 'secret']` がある場合は、そのまま使わず、実装時に公開用の設定へ置き換える。Function名の`fantasy-players`と設定名が同じでないと別Functionの設定になる。

この設定をすると、SheetsだけでなくURLを知る人なら誰でも呼び出せる。返却するのはチーム・選手の公開スタッツだけにし、入力日付を検査して、DBを書き換える処理を作らない。[認証の公式説明](https://supabase.com/docs/guides/functions/auth)

### ステップ8: SecretsとDBの読み取り権限を確認する

#### 今入力するSecretはあるか

この段階では**追加するSecretはありません**。SupabaseはFunction用の`SUPABASE_URL`やAPIキーを実行環境へ提供する。値をDashboardからコピーしてソースコードやSheetsへ貼らない。

#### なぜDBの権限を別に確認するのか

Functionの公開設定と、Functionからテーブルを読めるかは別。公開GETを許可しても、DBのRLSが読み取りを拒否することがある。逆に、特権キーを使うとRLSを迂回するため、必要性が確認できるまで選ばない。

実際に `games` や `player_game_stats` を読み取る権限・RLS・キーの選び方は、#97のデータ調査で確認してから決める。`auth: 'none'` はAPIを誰でも呼べるようにする設定であり、FunctionにDBの読み取り権限を与える設定ではない。Supabaseの `service_role` / `SUPABASE_SECRET_KEYS` は強い権限を持つ値なので、Sheets、URL、ブラウザーコード、Gitへ絶対に出さない。[Secretsの公式説明](https://supabase.com/docs/guides/functions/secrets)

### ステップ9: ローカル実行（今回は省略）

この手順では、Docker Desktopを導入せず `supabase start` と `supabase functions serve` も実行しない。Functionのローカル確認は必須ではなく、Supabaseへデプロイした後に公開URLで確認する。後日ローカル実行を希望する場合はDocker互換ランタイムが必要。このリポジトリの初期migrationは旧テーブル構成なので、ローカルDBを作り直したり本番データをコピーしたりせず、先に#97で現行スキーマとの違いを確認する。

### ステップ10: 正常・異常ケースを確認する

API実装後に行う確認項目。この手順ではローカル実行を省略するため、#97のデータ確認と実装が終わってSupabaseへデプロイした後、公開URLで確認する。

| 確認ケース | URLの例 | 期待する結果 |
| --- | --- | --- |
| 試合のある日 | `...?date=2026-12-07` | HTTP 200、CSVヘッダーとその日のカード・選手行 |
| 指定日に試合がないが、今季内に後日の試合がある | `...?date=YYYY-MM-DD`（今季の試合がない日） | HTTP 200、次に試合がある日の全カード。CSVの `game_date` が実際の試合日 |
| 日付の書式が違う | `...?date=2026/12/07` | HTTP 400、JSONエラー |
| 日付を省略 | `.../fantasy-players` | HTTP 400、JSONエラー |
| 今季内に次の試合日がない | 正しい日付 | HTTP 404、JSONエラー。来季の試合は探さない |
| DB読み取りに失敗 | 正常な日付 | HTTP 500、JSONエラー。空の正常CSVに見せない |

JSONエラーの本文例:

| HTTP状態 | 場合 | JSON本文の例 |
| --- | --- | --- |
| 400 | `date` が未入力、または形式違い | `{"error":"date must be YYYY-MM-DD"}` |
| 404 | 今季内に次の試合日がない | `{"error":"no upcoming games remain in this season"}` |
| 500 | DB読み取りに失敗 | `{"error":"failed to read data"}` |

エラー応答には内部のSQL、キー、接続情報を含めない。

`?date=...`はクエリパラメータ。URLで条件を指定している。HTTPステータスはリクエスト結果の番号で、200は成功、400は入力エラー、500番台はサーバー側のエラーを表す。

### ステップ11: CSVの内容を確かめる

公開URLのCSVをGoogle Sheetsまたはテキストエディターで確認する。1行が「1試合の1チームの1選手」になっているか、日付・シーズン・試合ID・チームID・対戦相手ID・選手ID・表示名・出場試合数・EFF計算に必要な平均スタッツがあるかを見る。スタッフ行や、指定日（またはスキップ後の日）の対戦相手でないチームが混ざっていないことも確認する。

平均値は小数1桁などへ先に丸めない。必要な平均項目に空欄がある選手では、Sheets側のEFF欄も空欄にする。実際の列名、`is_playing` の意味、所属の判定、移籍前後のデータを集められるかは#97で確認する。

### ステップ12: Supabaseへ公開して確認する

「デプロイ」はFunctionをSupabaseの公開サーバーへ送る操作。完了すると外部からURLで呼べる。このAPIは匿名アクセスを許可するため、#97のデータ権限・読み取り専用動作・公開するCSV内容を確認してから行う。ローカルテストを省いた場合は、デプロイ後にステップ10・11の確認を行う。Supabase CLIはDockerなしでもAPI経由でFunctionをデプロイできる。[公式クイックスタート](https://supabase.com/docs/guides/functions/quickstart)

1. Project RefがB.LEAGUE用のものと一致することを確認する。
2. `supabase/functions/fantasy-players/` のFunctionコードと `supabase/config.toml` をGit差分で確認する。
3. #97のデータ権限・読み取り専用動作・公開するCSV内容の確認が済んでから、次を実行する。

   ```bash
   supabase functions deploy fantasy-players --project-ref YOUR_PROJECT_REF
   ```

4. 完了後の公開URLは次の形になる。

   ```text
   https://YOUR_PROJECT_REF.supabase.co/functions/v1/fantasy-players?date=2026-12-07
   ```

5. ブラウザーでURLを開き、CSVが返るか確認する。日付を変えた場合に、該当日または同じシーズン内で次に試合がある日のCSVになることも確認する。エラー時はDashboardのEdge FunctionsからFunctionを開き、Logs（実行記録）を見る。

デプロイコマンドは本番のSupabaseプロジェクトへFunctionを公開する。CLIが確認を求めたらProject RefとFunction名を読み直す。違う接続先なら中止する。

## Google スプレッドシートから使う

公開後のAPI URLをSheetsのセルに設定する。例:

```text
=IMPORTDATA("https://YOUR_PROJECT_REF.supabase.co/functions/v1/fantasy-players?date=2026-12-07")
```

日付を変えたときに、対戦カード、候補選手、ID、平均スタッツが切り替わることを確認する。APIエラーやデータ未更新を正常な空欄・0点と誤認しないようにする。Sheets公式の[IMPORTDATA仕様](https://support.google.com/docs/table/25273)を参照する。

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
