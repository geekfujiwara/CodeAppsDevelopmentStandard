# GitHub Copilot 用・汎用ライブクイズ展開キット

> Status: Approved for implementation
> Scope: 既存のライブクイズ本体は変更せず、公開可能な横展開資産だけをこのディレクトリから管理する。

## 目的

多数の参加者が同時に参加する、管理者進行型のライブクイズを、イベントや組織を選ばず再現できる仕組みにする。

利用者が GitHub Copilot に「ライブクイズを作成して」と依頼すると、Copilot は最初にクイズのテーマと展開先をまとめて確認する。その後は、ブランドと問題の下書き生成、アプリのScaffold、ローカル検証、Azureへの展開、管理・発表・参加URLの提示までを一続きで進める。

既存の実証アプリをそのまま公開テンプレートにはしない。公開するのは、同時接続、採点、チーム戦、発表演出、回復、暗号化ローカルキャッシュ、Azure構成という再利用可能な仕組みだけとする。ブランド、問題、写真、参加条件、アカウント、接続情報は展開ごとに作り直す。

## 30秒の全体像

```mermaid
flowchart LR
  A["ライブクイズを作りたい"] --> B["Copilot スキル<br/>初回確認 1 回"]
  B --> C["Azure接続を検出<br/>展開計画を提示"]
  C --> D["汎用テンプレートをScaffold<br/>ブランド + テーマ + Azure設定"]
  D --> E["秘匿・翻訳・E2E・負荷を検証"]
  E --> F["Azureへ自動展開"]
  F --> G["参加・回答・正解発表を実動作確認"]
  G --> H["管理 / 発表 / 参加URLを提示"]
```

## 利用者のストーリー

利用者は [CodeAppsDevelopmentStandard](https://github.com/geekfujiwara/CodeAppsDevelopmentStandard) から `azure-apps` スキルを起動し、`live-quiz` テンプレートを選択する。Copilot は最初に、次の判断材料を一度に確認する。

- クイズのテーマ、対象者、言語、問題数、難易度
- 個人戦とチーム戦のどちらを使うか
- 想定同時接続数
- クイズ名、短い識別名、ブランド
- AzureのTenant、Subscription、Region
- Resource Groupを新規作成するか、既存を使うか
- Azure展開を行うアカウント
- クイズの主管理者。展開担当者と別のUPNでもよい
- 許可する参加者Tenantまたはメールドメイン

既知の情報はAzure CLI、OSの認証キャッシュ、ワークスペースの設定から先に検出し、確認済みの値は聞き直さない。Resource Groupが未指定なら、例えば `rg-<app-slug>-<region>-dev` のような安全な候補を提示し、新規作成する選択肢も示す。

利用者が展開計画を承認すると、Copilot は公開用テンプレートから新しいワークスペースをScaffoldする。テーマに沿う架空のサンプル問題と、実イベントで置き換える問題スキーマを同時に生成する。Copilotが生成した問題は「確認前の下書き」とし、事実確認が必要な正解・解説は根拠付きでレビューできる状態にする。

その後、通常の設計判断ごとに止まらず、型チェック、単体・E2E・翻訳・負荷・秘匿検査を行い、BicepとアプリをAzureへ展開する。認証やMFAなど本人しかできない操作だけを待ち、完了後にURLと再実行・Warm / Idle・後片付けの手順を返す。

## 公開GitHubを前提にした境界

公開資産に入れるのは、プレースホルダー付きの設定、サニタイズ済みテンプレート、架空の問題と画像、汎用Bicep・スクリプト・Copilot skill・prompt・Reference、ダミーテストだけとする。

公開資産に入れないものは、トークンやシークレット、実在UPN・Tenant / Subscription / Object ID、実際のAzureリソース名やURL、本番の問題・正解・参加者・回答・結果、顧客資料、内部資料、その派生物、実写や個人を特定できる写真、認証キャッシュ、ローカル展開設定である。

実値は生成された個別ワークスペースにだけ保存し、公開Gitの追跡対象外にする。Azure CLIやOS保護ストアの認証を再利用し、トークンをプロジェクトファイルへ書き出さない。公開前には、allowlist、Secret検出、GUID・UPN・ホスト名の検査を必須とする。

## 汎用化の考え方

アプリ名、イベント名、色や文言、言語、問題、写真、許可Tenant / ドメイン、主管理者、Azureの接続先、Region、Resource Group、容量、保持期間、診断先は、ソースコードへ直接書かない。生成時設定と型検証された環境変数へ分離し、参加・管理・発表・APIが同じ設定を参照する。

特に、イベント固有の図表や写真は、公開テンプレートのダミー素材へ置き換える。リアルタイム用の状態、採点、チーム戦、正解発表、SignalR、Blob / Queue、Front Door、Private Endpoint、暗号化パック、Service Workerは汎用機構として残す。

## 問題のScaffold

`live-quiz` テンプレートは最初に「何のテーマのクイズか」を必ず確認する。回答をもとに、対象者と学習目標、難易度、問題数、アイスブレイクの有無を提案し、質問・3択・正解・解説・出典候補・多言語文言を下書きする。

公開テンプレートでは架空の教材だけを使う。利用者資料から作る場合、その資料と生成した問題は非公開の生成先に置き、Gitへ追加しない。正解・解説・発表画像は現在問題が開く前にキャッシュやAPIへ漏れず、既存の暗号化パック方式を引き継ぐ。

## CodeAppsDevelopmentStandardへの置き場所

一般的なCode Appsとは違い、この方式は長時間接続、WebSocket / SignalR、同時回答、Queue集計、イベント時容量、Private Linkを持つAzureアプリである。Skillは用途ごとに増やさず、Azure上の完成アプリを所有する `azure-apps` のテンプレートとして追加する。

```text
.github/
  prompts/live-quiz.prompt.md
  skills/azure-apps/
    SKILL.md
    scripts/
    tests/
    references/
    templates/live-quiz/
      README.md
      scaffold.json
      apps/
      infra/
      scripts/
      references/
      tests/
```

`azure-apps` はAzure完成アプリの選定・Scaffold・品質・実動作検証を持つ。クイズ固有部分は `live-quiz` テンプレート、認証・初回確認は `standard`、AzureセキュリティとPolicyは `azure-infra`、資料の取り込みは `spec-builder`、構成判断は `architecture` へ委譲し、同じ処理を複製しない。

## 自動化と人の承認

初回の計画承認後は、繰り返し質問せず、Scaffold、テスト、Azure展開、実動作確認まで進む。途中中断しても、TenantとSubscriptionを照合した上で同じ計画から安全に再開し、同じResource GroupやEntraアプリを二重作成しない。

人の操作を必要とするのは次だけとする。

- 対話サインイン、MFA、組織の管理者同意
- Tenant / Subscription / Resource Groupの選択承認
- 新しい有料SKUや、明示されていない大きな費用の発生
- RBAC付与権限のない管理者への依頼
- 本番データ・顧客資料・社外公開・既存データ削除

通常の命名、開発用の安全な既定値、合成データ、テスト、アプリ展開は初回承認の範囲で進める。

## 完了のイメージ

公開リポジトリをcloneした状態に実値や秘密がなくても、Copilotはテーマと展開先の確認から生成を開始できる。生成されたクイズは、未認証APIの保護、権限分離、回答の重複拒否、問題秘匿、Service WorkerのAPI非キャッシュ、再接続、個人戦・チーム戦、正解発表、結果出力を備える。

Azure展開後は、管理・発表・参加の各URLを実際に開き、参加から回答、締切、正解発表まで通す。失敗時は「URLを発行したので完了」とせず、検証済みの状態と未検証の操作を分け、次に安全に再開できる証跡を残す。

## 今回の対象外

- 既存ライブクイズ本体や本番データの変更
- 実在する問題・顧客資料・写真の公開
- 認証、同意、権限確認を省略する方法
- 完全オフラインでの回答成立
- すべてのTenantやネットワークPolicyを無条件に通す単一構成

承認後、詳細なテスト契約、公開ファイルallowlist、Scaffold manifest、`azure-apps` Skill、prompt、`live-quiz` テンプレート実装を追加した。
