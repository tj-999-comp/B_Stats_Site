# fantasy-players API テスト手順書・チェック表

作成日: 2026-12-11

## 目的

Issue #98 の読み取り専用APIについて、別の担当者がデプロイ済みFunctionを安全に確認するための手順書。コード変更やDB変更をせず、HTTPレスポンス、CSV内容、Functionログを確認する。

## 対象環境

- Supabase Project Ref: `qfmshiofngobktwfhltv`
- Function: `fantasy-players`
- エンドポイント: `https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players`
- 認証: 公開GET。呼び出しにAPIキーを付けない。
- APIは読み取り専用。テスト中にDBの権限やデータを変更しない。

## 1. 正常な試合日のCSVを確認する

リポジトリ内ではなく、ターミナルから実行する。

```bash
curl --silent --show-error \
  --dump-header /tmp/fantasy-players-headers.txt \
  --output /tmp/fantasy-players.csv \
  'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players?date=2026-12-07'

head -n 6 /tmp/fantasy-players-headers.txt
head -n 5 /tmp/fantasy-players.csv
```

確認すること:

- HTTP `200`。
- `Content-Type: text/csv; charset=utf-8`。
- CSVにヘッダーと1行以上のデータがある。
- ヘッダーは `game_date,season,schedule_key,team_id,team_name,opponent_team_id,player_id,player_name,position,games_played,average_points,average_total_rebounds,average_assists,average_steals,average_blocks,average_fouls_drawn,average_turnovers,average_blocks_received,average_fouls,average_fga,average_fgm,average_fta,average_ftm,average_eff` の順。
- `position` はDBのプロフィール値と一致し、未設定なら空欄。
- 同じ試合の両チームで `schedule_key` が同じ、`opponent_team_id` が相手の `team_id` と一致する。
- `average_eff` の降順。空欄は末尾。同値の場合は `schedule_key`、`team_id`、`player_id` の昇順。
- `games_played` は1以上。平均値は小数1桁などに丸められていない。

CSVは `/tmp/fantasy-players.csv`、レスポンスヘッダーは `/tmp/fantasy-players-headers.txt` に保存される。macOSのFinderでは `⌘+Shift+G` を押して `/tmp` を開く。`/tmp` はリポジトリやworktreeの外にある。

## 2. 指定日に試合がない場合のスキップを確認する

B.LEAGUE公式スケジュールで「その日に試合がなく、同じシーズン内に後日の試合がある日」を1つ選ぶ。`DATE_WITH_NO_GAME` をその日付に置き換えてGETする。

```bash
curl --silent --show-error \
  --dump-header /tmp/fantasy-players-skip-headers.txt \
  --output /tmp/fantasy-players-skip.csv \
  'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players?date=DATE_WITH_NO_GAME'
```

確認すること:

- HTTP `200` とCSV。
- 全行の `game_date` が、公式スケジュール上の次の試合日と一致する。
- 返るカードが、その次の試合日の全カードである。
- 次のシーズンの試合へ進んでいない。

## 3. 入力エラーとシーズン終了を確認する

各コマンドのHTTP状態とJSON本文を記録する。

```bash
curl -i 'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players?date=2026/12/07'
curl -i 'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players'
curl -i 'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players?date=2027-06-01'
curl -i -X POST 'https://qfmshiofngobktwfhltv.supabase.co/functions/v1/fantasy-players?date=2026-12-07'
```

期待結果:

| ケース | 期待するHTTP状態 | 確認内容 |
| --- | ---: | --- |
| 日付形式が不正 | 400 | JSON `{"error":"date must be YYYY-MM-DD"}` |
| `date` がない | 400 | JSONエラー |
| シーズン外（2027-06-01） | 404 | JSON `{"error":"no upcoming games remain in this season"}` |
| GET以外（POST） | 405 | `Allow: GET` ヘッダー |

## 4. データが0件になる場合

- 対象選手がいない場合の仕様は、HTTP `200` でCSVヘッダーだけを返すこと。
- 本番DBを変更したり、所属・試合データを壊したりして0件を作らない。自然に該当する日がない場合、このケースは「未実施」と記録する。
- ヘッダーだけになった場合、Supabase Dashboard の対象Functionログから `fantasy-players counts` を確認する。
- 正常な試合日では `games`、`affiliations`、`candidates`、`statsRows`、`averagedPlayers`、`outputRows` がそれぞれ0より大きいことを確認する。0があれば、その段階を不具合箇所として報告する。
- ログにはIPアドレス等が含まれ得るため、共有するのは `fantasy-players counts` の件数部分だけにする。

DB読み取り失敗や公式スケジュール取得失敗を故意に起こすテストは、本番環境では行わない。モックまたは隔離した検証環境が用意できない場合は「未実施」とする。

## 5. 最終チェック表

- [ ] 対象Project Refが `qfmshiofngobktwfhltv` と一致する。
- [ ] 正常な試合日がHTTP 200・CSVで、ヘッダーとデータ行を返す。
- [ ] CSVの列名と列順が仕様どおり。
- [ ] `position` がプロフィール値と一致し、未設定の選手では空欄。
- [ ] 対戦カードの `schedule_key` と対戦相手IDが整合している。
- [ ] `average_eff` が降順、空欄が末尾、同値順が安定している。
- [ ] 同シーズンの試合日スキップが正しい。
- [ ] 不正日付と日付省略がHTTP 400・JSON。
- [ ] シーズン外日付がHTTP 404・JSON。
- [ ] POSTがHTTP 405で `Allow: GET` を返す。
- [ ] 公開リクエストにAPIキーが不要で、レスポンスに秘密情報がない。
- [ ] DB・FunctionログにDB変更や秘密情報出力がない。
- [ ] 0件、DB失敗、外部取得失敗の未実施ケースを明記する。

## 6. テスト報告

別担当者からの報告には、次を含める。

- 実行日時（JST）
- 対象Project RefとFunction
- ケースごとのHTTP状態、Content-Type、合否
- 正常CSVのデータ行数と、EFF降順・カード整合性の確認結果
- 未実施ケースと理由
- `fantasy-players counts` の件数（必要な場合）
- 秘密情報、IPアドレス、郵便番号、Cookieを含めない
