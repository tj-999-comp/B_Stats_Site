# ファンタジー選手データ API 開発手順書

作成日: 2026-12-07

## この手順書の目的

Google スプレッドシートで、指定日に試合をするチームと選手を確認し、シーズン平均スタッツから平均 EFF を計算して高い順に並べるための読み取り専用 API を作る。初めて API を作る人が、Supabase の準備、ローカル確認、公開まで順番に進められるようにする。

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
| CLI | ターミナルからSupabaseを操作する道具。関数のひな形作成、ローカル起動、デプロイで使う。 |
| Docker互換ランタイム | ローカルPC上でSupabaseのDB等をコンテナとして動かす仕組み。CLIのローカル起動で使う。 |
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

## 今回の API 仕様案

- ホスティング先: 既存 Supabase プロジェクトの Edge Function
- Function 名: `fantasy-players`
- HTTP メソッド: `GET`
- リクエスト: `?date=YYYY-MM-DD`（JSTの試合日）
- 出力: UTF-8 CSV。Google Sheets の `IMPORTDATA` で読み込む。
- データの更新・削除: APIからは行わない。
- 指定日に試合がない場合: 試合カードなしとして、ヘッダーのみの CSV を返す案。
- EFFの計算: Sheets 上の式で行い、平均スタッツの降順に並べる。

### CSV に含める列

1行は「指定日の1試合 × そのチームの1選手」とする。名前は表示用、IDは照合用。

| 列 | 意味 |
| --- | --- |
| `game_date` | 試合日（JST） |
| `season` | 試合のシーズン |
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

平均値を小数1桁などに丸めてから計算すると、丸め誤差が出る。APIは可能な限り未丸めの平均値を返す。より厳密に合わせる必要があれば、合計値と `games_played` を返して Sheets 側で割る。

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

### ステップ3: CLIとローカル実行環境を準備する

#### CLIとは

CLIは、ターミナル（文字でパソコンへ指示するアプリ）からSupabaseを操作する道具。今回のFunctionをリポジトリ内のファイルとして管理するために使う。

1. ターミナルを開く。
2. Node.js 20以上を使えることを確認する。Supabase CLIをnpm経由で実行するときに必要。
3. macOSでHomebrewが使える場合は次を実行する。HomebrewはmacOS用のアプリ・ツール導入コマンド。

   ```bash
   brew install supabase/tap/supabase
   ```

4. インストール後、次を実行する。

   ```bash
   supabase --version
   ```

   バージョン番号が表示されればCLIが見つかっている。`command not found`と出たら、CLIが未導入かターミナルのPATHが未更新なので、その時点で止める。
5. ローカルでSupabase全体を起動して試す段階では、Docker DesktopなどのDocker互換ランタイムを導入し、アプリを起動する。ターミナルで `docker --version` がバージョンを返すことを確認する。

CLIのインストール方法は[Supabase公式CLIガイド](https://supabase.com/docs/guides/local-development/cli/getting-started)、Docker等の前提条件は[Edge FunctionのCLI Quickstart](https://supabase.com/docs/guides/functions/quickstart)を参照する。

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

この設定は「Supabase入口で、ログイン済みユーザーのJWTを必須にしない」という意味。Functionのコード側も認証なし（Supabaseの現行方式では`auth: 'none'`）にする必要がある。Function名の`fantasy-players`と設定名が同じでないと別Functionの設定になる。

この設定をすると、SheetsだけでなくURLを知る人なら誰でも呼び出せる。返却するのはチーム・選手の公開スタッツだけにし、入力日付を検査して、DBを書き換える処理を作らない。[認証の公式説明](https://supabase.com/docs/guides/functions/auth)

### ステップ8: SecretsとDBの読み取り権限を確認する

#### 今入力するSecretはあるか

この段階では**追加するSecretはありません**。SupabaseはFunction用の`SUPABASE_URL`やAPIキーを実行環境へ提供する。値をDashboardからコピーしてソースコードやSheetsへ貼らない。

#### なぜDBの権限を別に確認するのか

Functionの公開設定と、Functionからテーブルを読めるかは別。公開GETを許可しても、DBのRLSが読み取りを拒否することがある。逆に、特権キーを使うとRLSを迂回するため、必要性が確認できるまで選ばない。

実際に `games` や `player_game_stats` を読み取る権限・RLS・キーの選び方は、#97のデータ調査で確認してから決める。Supabaseの `service_role` / `SUPABASE_SECRET_KEYS` は強い権限を持つ値なので、Sheets、URL、ブラウザーコード、Gitへ絶対に出さない。[Secretsの公式説明](https://supabase.com/docs/guides/functions/secrets)

### ステップ9: ローカル実行の意味を理解してから試す

ローカル実行は自分のPCだけでFunctionを動かすこと。Supabase上に公開する「デプロイ」とは別。

1. Docker互換ランタイムが起動していることを確認する。
2. `supabase start` でローカルのSupabase（DBやAPIなど）を起動する。
3. 別のターミナルを開き、Functionをローカルで待ち受ける。

   ```bash
   supabase functions serve fantasy-players
   ```

4. ローカルの呼び出しURLは次の形。

   ```text
   http://127.0.0.1:54321/functions/v1/fantasy-players?date=2026-12-07
   ```

5. `http://127.0.0.1` は自分のPCを表すため、このURLは他の人からは開けない。

注意: このリポジトリの初期migrationは旧テーブル構成。ローカルDBが今の正本スキーマやB.LEAGUEデータを持つとは限らない。ローカル起動後にデータがない場合も、APIの失敗と決めつけない。`supabase db reset`で作り直したり、本番データをコピーしたりせず、まず#97で現在のスキーマ・ローカル検証方法を確認する。

### ステップ10: 正常・異常ケースを確認する

API実装後、次のURLを試す。`YOUR_PROJECT_REF`ではなく、ローカル実行中は`127.0.0.1`のURLを使う。

| 確認ケース | URLの例 | 期待する結果 |
| --- | --- | --- |
| 正しい試合日 | `...?date=2026-12-07` | CSVヘッダーとその日のカード・選手行 |
| 日付の書式が違う | `...?date=2026/12/07` | 入力エラー。CSVデータ扱いにしない |
| 日付を省略 | `.../fantasy-players` | 入力エラー |
| 試合のない日 | `...?date=2026-07-01` | ヘッダーのみ、または合意した「試合なし」応答 |
| DB読み取りに失敗 | 正常な日付 | エラーと分かるHTTP応答。空の正常CSVに見せない |

`?date=...`はクエリパラメータ。URLで条件を指定している。HTTPステータスはリクエスト結果の番号で、200は成功、400は入力エラー、500番台はサーバー側のエラーを表す。

### ステップ11: 公開前にCSVを確かめる

CSVの1行が「1試合の1チームの1選手」になっているか確認する。最低限、日付・試合ID・チームID・対戦相手ID・選手ID、表示名、試合数、EFF計算に必要な平均スタッツがあること。スタッフ行や、指定日の対戦相手でないチームが混ざっていないことも確認する。

平均値は小数1桁などへ先に丸めない。平均の対象期間、移籍前後の合算、DNPを試合数に含めるかは#97で決めてから固定する。

### ステップ12: Supabaseへ公開する（最後に行う）

「デプロイ」はFunctionをSupabaseの公開サーバーへ送る操作。完了すると外部からURLで呼べる。このAPIは匿名アクセスを許可する設計なので、確認を終えてから公開する。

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

5. ブラウザーでURLを開き、CSVが返るか確認する。エラー時はDashboardのEdge FunctionsからFunctionを開き、Logs（実行記録）を見る。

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
