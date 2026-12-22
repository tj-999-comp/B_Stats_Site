# AWS全体置換構成の机上検討

作成日: 2026-12-22

## 目的と前提

[JobChange Issue #29](https://github.com/tj-999-comp/JobChange/issues/29) に基づき、現行のスクレイピング、取得JSON保存、PostgreSQL、静的サイト生成、公開配信をAWSで代替できそうか、公開資料と現行実装から机上で整理します。AWS上での実行検証、AWSアカウントの作成、リソース構築、データ移行は行いません。

置換先の想定として、試合データの取得から公開までをつなぐエンドツーエンド構成を選びます。GitHubはソースコード管理に継続利用し、GitHub Actionsはコード変更時の検証とAWS処理の起動に使う案です。SupabaseとGitHub Pagesを停止する判断や移行作業は、この机上検討には含めません。記載した構成は設計案であり、AWS上で動作確認した構成ではありません。

試合情報・成績は公開データとして扱い、サイトは匿名で閲覧できる状態を維持します。S3 bucketを非公開にしても、CloudFrontから配信するサイトとデータは誰でも取得できます。

## 現行構成からの置き換え

| 現行 | AWS置換案 | 主な変更 |
|---|---|---|
| GitHub Actionsでスクレイピング | EventBridge Scheduler + ECS Fargate task | Python処理をコンテナ化し、AWS上で定期実行 |
| 取得JSONをGit管理 | Amazon S3 raw bucket | JSONを非公開で保存し、versioningで履歴を保持 |
| PythonでJSONを変換してSupabase Data APIへUPSERT | ECS Fargate + Amazon RDS for PostgreSQL | S3 JSONをDB行へ変換し、TLS接続でRDSへUPSERT |
| Supabase PostgreSQL / Data API | Amazon RDS for PostgreSQL | private subnetに配置。投入用と参照用のDB roleを分離 |
| GitHub Actionsのビルド中にSupabaseをSELECT | VPC内AWS CodeBuild | RDSへread-only SQL queryを実行して静的サイトを生成 |
| Pages成果物 | Amazon S3 site bucket | 生成HTML・JavaScript・公開JSONを非公開bucketへ配置 |
| GitHub Pages | Amazon CloudFront + S3 OAC | HTTPSで配信し、S3 originはCloudFront経由の読取だけ許可 |
| Actions secretsのDB資格情報 | AWS Secrets Manager + IAM task/build role | 用途別資格情報を実行時に取得 |

GitHubリポジトリ自体はソースコードの管理元として残します。アプリケーション実行とデータ保管はAWSへ移し、GitHub Actionsに長期AWS access keyは置きません。

## 処理の流れ

1. EventBridge SchedulerがECS Fargateの取り込みtaskを起動します。
2. Fargate上のPython scraperがB.LEAGUEの日程APIと試合詳細HTMLをHTTPSで取得します。
3. 取得したJSONをS3 raw bucketへ保存します。
4. 同じ処理フローが保存済みJSONを読み、現行のDB行形式へ変換します。
5. Fargate taskがRDS PostgreSQLへTLS接続し、投入用DB roleでUPSERTします。
6. UPSERT完了後、Fargate taskがAWS CodeBuildを起動します。コード変更時はGitHub ActionsがOIDCでAWS roleを引き受け、同じCodeBuild projectを起動します。
7. VPC内のCodeBuildがRDSへread-only roleでSQL SELECTを実行し、Next.js静的サイトと公開用JSONを生成します。
8. CodeBuildが生成物をS3 site bucketへ配置し、CloudFrontの対象distributionをinvalidationします。
9. CloudFrontがS3 OAC経由で静的ファイルを取得し、HTTPSで利用者へ配信します。

```mermaid
flowchart TB
    scheduler["EventBridge Scheduler"] -->|定期起動| ingest["ECS Fargate task\nPython scraper・取込処理"]
    league["B.LEAGUE\n日程API・試合詳細HTML"] -->|HTTPS取得| ingest
    ingest -->|取得JSONを保存| raw["S3 raw bucket\n非公開・versioning"]
    raw -->|保存済みJSONを読込| transform["Fargate内の変換処理\nJSON → DB行"]
    transform -->|TLS / UPSERT| db[("Amazon RDS\nPostgreSQL・private subnet")]

    ingest -->|UPSERT成功後に起動| build["AWS CodeBuild\nVPC内・Next.js静的生成"]
    github["GitHub repository"] --> gha["GitHub Actions\nCI・OIDC"]
    gha -->|対象roleでStartBuild| build
    github -->|CodeBuild source| build
    db -->|SQL SELECT\nread-only role| build
    build -->|HTML・JS・公開JSON| site["S3 site bucket\n非公開・Block Public Access"]
    build -->|cache invalidation| cf
    site -->|OAC / 読取| cf["Amazon CloudFront"]
    browser["利用者のブラウザー"] -->|HTTPS| cf

    secrets["AWS Secrets Manager"] -.->|DB資格情報| ingest
    secrets -.->|read-only資格情報| build
    ingest -.-> logs["Amazon CloudWatch Logs"]
    build -.-> logs
```

取り込み処理の中でJSON保存と変換・UPSERTを連続実行します。障害時に処理全体を再実行できるよう、UPSERTの冪等性、処理単位のログ、保存済みJSONからの再投入手順を確認します。公開データの静的生成は、DB更新後とWebコード更新後の両方で起動します。

## セキュリティ設計

| 境界 | 初期設定 | 確認項目 |
|---|---|---|
| RDS | Public accessを無効にし、private subnetへ配置。保存時暗号化と自動backupを設定 | インターネットからRDSへ直接接続できず、復旧用backupを確認できる |
| DB network | RDS Security Groupの5432番をFargateとCodeBuildのSecurity Groupからだけ許可 | 他のsource、CIDR、用途からの接続を拒否 |
| DB権限 | Fargate用write roleとCodeBuild用read-only roleを分ける | CodeBuildからINSERT/UPDATE/DELETEできない |
| 通信 | Fargate・CodeBuildからRDSへTLS接続 | 証明書検証を有効にし、平文接続を拒否 |
| 資格情報 | Secrets Managerに格納し、各実行roleは使うsecretだけ参照可能 | GitHub Secrets、コード、ログ、公開成果物に資格情報がない |
| raw JSON | S3 Block Public Access、server-side encryption、versioningを有効化 | 匿名アクセスが拒否され、必要な再処理用履歴がある |
| site assets | S3 Block Public Accessを有効化。OACで対象CloudFront distributionだけにreadを許可 | S3 URLは拒否され、CloudFront URLからだけ取得できる |
| GitHubからAWS | OIDC trust policyを対象repository、branchまたはGitHub Environmentへ限定 | 長期Access Keyが不要で、他repositoryからroleを引受けできない |
| デプロイrole | CodeBuild起動と対象distributionのinvalidationに限定 | IAM変更、他bucket、他projectへの権限を持たない |
| 実行role | Fargateは対象raw bucket、RDS secret、対象CodeBuild projectを利用。CodeBuildはsource、DB read secret、対象site bucketを利用 | `*` resourceや不要な管理権限がない |
| 監査・費用 | CloudTrail、CloudWatch Logs、AWS Budgetsを設定 | 認証・設定変更・処理失敗と利用額を追跡できる |

CloudFront OACはS3 originを直接公開しないための制御です。CloudFrontが配る試合情報や成績を秘密にするものではありません。認証や特定利用者へのアクセス制限を後から求める場合は、静的な公開サイトの方式を見直して認証・認可を別途設計します。

FargateとCodeBuildはVPCのprivate subnetに配置し、B.LEAGUE、GitHub、必要なpackage registryへの外向きHTTPS通信にはNAT Gateway等を使います。NAT Gatewayは継続費用とデータ処理費用があるため、実際に必要な外部通信先を絞り、VPC endpointで置き換えられるAWS宛通信を分けます。

## Issue #29に対する机上比較と選択

比較では、静的配信だけを置き換える案と、データ取得からサイト公開までを置き換える案を扱います。学習対象としては後者を選びます。サービス間のつながりに加え、スクレイピング、DB権限、サイト生成、公開配信までの責務を一つの構成図で説明できるためです。この選択は机上検討の対象範囲を定めるもので、実装や移行を決定するものではありません。

| 比較対象 | 学べること・設計で確認すること | 主な費用要因 | 運用負荷 | 判断 |
|---|---|---|---|---|
| 静的配信だけをS3 + CloudFrontへ置き換える案 | OAC、HTTPS、cache、GitHub OIDC | CloudFront、S3、log | 小 | 構成は単純だが、取得やDB更新のAWS化は学習対象から外れる |
| スクレイピングから公開までの一連処理をAWSへ置き換える案 | Fargate、S3、RDS、CodeBuild、VPC、DB権限、公開配信の責務を一通り学べる | Fargate実行時間、NAT、RDS稼働時間・storage・backup、S3、CloudFront、CodeBuild、CloudWatch | 大。network、database、retry、secret、deploymentを設計・運用する | **選択**。全体のつながりを机上で説明できる |

この資料では実額を算出しません。費用はregion、taskのCPU・memory・実行時間、NAT通信量、DB容量・backup、JSON・サイト容量、CloudFront転送量で変わります。RDSとNAT Gatewayは継続利用時の費用要因になり、短時間のtask実行とは費用の性質が異なります。AWSアカウントを作成せず、公開されている料金情報から費目と変動要因を把握する段階に留めます。

## 机上検討で整理する項目

- EventBridge SchedulerからECS Fargate taskを起動する役割分担と、失敗時の再試行・記録の考え方を示す。
- 取得JSONをS3 raw bucketに保存し、再処理に使う想定を示す。
- FargateからRDSへのTLS接続、write role、RDSをprivateに置く理由を整理する。
- CodeBuildがread-only roleでデータを読み、静的サイトを生成する流れを示す。
- GitHub ActionsからOIDCでCodeBuildを起動する想定と、資格情報の保管場所を整理する。
- S3 site bucketとCloudFront OACの役割、公開データは利用者から取得できることを説明する。
- 障害時の影響、ログの確認先、再実行・復旧で必要になる作業を想定として記載する。
- 主な費用要因と、料金を左右する前提条件を記載する。

各項目は資料と現行実装から整理した設計上の想定です。AWSリソースでの接続・権限・実行結果は未確認です。

## 今回の対象外

- AWSアカウントの作成、AWSリソースの作成、AWS上での実行検証。
- SupabaseからRDSへのデータ移行、既存コードの改修、CloudFrontでの公開。
- 実測に基づく費用算出と、シーズン全体の移行判断。

これらを実施した結果として説明できることはありません。構成の実現性、実費、運用結果は未確認として扱います。

## 参考資料

- [Amazon CloudFrontでS3 originへのアクセスを制限する](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-restricting-access-to-s3.html)
- [Amazon S3のIAMアクセス制御](https://docs.aws.amazon.com/AmazonS3/latest/userguide/security_iam_service-with-iam.html)
- [AWS IAMのOIDC federation](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_oidc.html)
- [AWS Well-Architectedの最小権限原則](https://docs.aws.amazon.com/wellarchitected/2025-02-25/framework/sec_permissions_least_privileges.html)
- [Amazon CloudFront料金](https://aws.amazon.com/cloudfront/pricing/)
- [Amazon CloudFront従量課金と無料枠](https://aws.amazon.com/cloudfront/pricing/pay-as-you-go/)
- [Amazon S3料金](https://aws.amazon.com/s3/pricing/)
- [AWS Pricing Calculator](https://calculator.aws/)
