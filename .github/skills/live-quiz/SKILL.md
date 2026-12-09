---
name: live-quiz
description: "多数同時接続の管理者進行型ライブクイズを、GitHub Copilot でテーマ・Azure接続先・主管理者からScaffoldし、秘匿情報検査、品質試験、Azure展開、実動作検証まで一続きで構築・更新する。"
category: architecture
argument-hint: "[任意: クイズのテーマ、対象者、想定人数]"
user-invocable: true
triggers:
  - "ライブクイズ"
  - "同時接続クイズ"
  - "リアルタイムクイズ"
  - "チーム戦クイズ"
  - "クイズアプリをAzureへ"
  - "クイズをScaffold"
  - "live quiz"
  - "live-quiz"
---

# ライブクイズ展開スキル

管理者進行、参加者同時接続、個人戦 / チーム戦、正解発表、結果復旧を備えたクイズを、
サニタイズ済みテンプレートから生成してAzureへ展開する。

通常のAzure基盤・認証・Policy判断は [azure-infra](../azure-infra/SKILL.md)、
資料からの要件抽出は [spec-builder](../spec-builder/SKILL.md)、共通承認契約は
[standard](../standard/SKILL.md) に従う。まず [ナラティブSPEC](references/narrative-spec.md)、
[構成](references/architecture.md)、[公開境界](references/privacy-and-secret-safety.md) を読む。

## ワークフロー（正常系）

### Step 1: 初回確認をまとめて行い、既知値を検出する

1. クイズのテーマ、対象者、言語、問題数、個人戦 / チーム戦、想定同時接続数を確認する。
2. Azureの展開アカウント、Tenant、Subscription、Region、Resource Groupの新規 / 既存、
   Resource Prefix、主管理者UPN、許可するTenant / ドメインを一度に確認する。
3. Azure CLIの既存キャッシュとワークスペース設定を先に調べ、未確定の承認事項だけを聞く。
   Resource Group未指定時は安全な候補 `rg-<slug>-<region>-dev` を提示する。

```powershell
python .github/skills/live-quiz/scripts/detect_azure_target.py `
  --slug <app-slug> --region <azure-region> `
  --expected-account <upn> --expected-tenant <tenant-id> `
  --expected-subscription <subscription-id>
```

### Step 2: 私有値を含まないテンプレートから生成する

1. `scaffold.json` の未解決値を `--questions` で列挙し、既存設定・CLI・資料・安全な既定値から埋める。
2. `APP_NPM_NAME`、`APP_NPM_SCOPE`、`APP_SHORT_NAME_UPPER` は `APP_SLUG` / `APP_SHORT_NAME` から導出する。
3. まず `--dry-run` で生成計画を確認し、`--write-env` を使って実値を生成先のGit除外済み `.env` だけへ書く。

```powershell
python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/live-quiz/templates/live-quiz-azure `
  --target <output> --env <resolved-answers.env> --dry-run

python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/live-quiz/templates/live-quiz-azure `
  --target <output> --env <resolved-answers.env> --write-env <output>/.env
```

### Step 3: 問題とブランドを生成先だけで具体化する

1. `${QUIZ_THEME}` と学習目標に沿う問題、3択、正解、解説、出典候補、必要な翻訳を下書きする。
2. 事実問題は承認済み資料または公式出典で確認し、生成した根拠を作らない。
3. 顧客資料、実イベント問題、個人写真、参加者情報は生成先の非公開領域にだけ置き、
   公開テンプレートまたは標準リポジトリへコピーしない。
4. 正解、解説、出典、発表画像は現在問題が開く前にクライアントへ送らない。

### Step 4: ローカルで品質と公開境界を検証する

生成先で次を順に実行する。失敗したままAzure操作へ進まない。

```powershell
python <standard-root>/.github/skills/live-quiz/scripts/validate_public_boundary.py . --generated --tracked
npm install
npm run build
npm test
npm run test:e2e
npm run test:load
```

既定の容量プロファイルは [capacity-profiles.md](references/capacity-profiles.md) を使う。
Scaffold後のテンプレート値、ブランド、翻訳、API保護、キャッシュ秘匿、再接続を回帰検証する。

### Step 5: Azure認証キャッシュと展開先を確定する

1. 生成先の `scripts/auth_helper.ps1` で、承認済みアカウント・Tenant・Subscriptionの
   対話サインインを1回だけ行い、選択情報をWindows DPAPIで保護する。
2. `Status` とAzure target検出を再実行し、Tenant / Subscription / Resource Groupが承認済み計画と一致することを確認する。
3. 認証トークン、AuthenticationRecord、`.env`、実UPNを標準リポジトリへコピーしない。

```powershell
.\scripts\auth_helper.ps1 Login `
  -Account <approved-upn> -Tenant <tenant-id> -Subscription <subscription-id>
.\scripts\auth_helper.ps1 Status
```

### Step 6: Azure Policy・名前・費用のプレフライトを行う

1. [azure-infra](../azure-infra/SKILL.md) のPolicy、Private Link、Managed Identity、RBAC契約を使う。
2. Resource GroupのタグとLocation、SignalR / Front Door / FunctionsのProvider、Private Endpoint、
   公開ネットワーク、診断先、RBAC権限を確認する。
3. `deploy.ps1 -WhatIf` で対象Resource Groupと既存資産だけを確認し、別Tenantや別Resource Groupへ
   展開しない。費用見込みと停止方法は [capacity-profiles.md](references/capacity-profiles.md) を報告する。

### Step 7: インフラとアプリを展開して再開可能な証跡を残す

```powershell
.\scripts\deploy.ps1 -WhatIf
.\scripts\deploy.ps1 -Confirm:$false
```

新規Resource GroupとEntraアプリは名前・markerで冪等に解決する。
途中中断した場合は、同じ `.env` と認証キャッシュを使って同じコマンドを再実行する。
インフラ変更なしの更新は `-PackageOnly`、インフラだけは `-InfrastructureOnly` を使う。
結果不明のデプロイを同じZIPで自動再送しない。Azureのdeployment historyを読み、未確定状態を人へ報告する。

### Step 8: 実動作を確認し、イベント容量を切り替える

1. `/healthz`、SignalR mode、未認証API `401`、Service Workerのroot scope、CSP、
   保護Blob / Queue、静的資産を確認する。
2. 実アカウントで参加→開始→回答→締切→正解発表→順位→終了→レビューを少なくとも1経路通す。
3. 管理者、発表、参加URLを実測で取得して返す。
4. イベント前は `Warm`、終了後は `Idle`。検証できない本人操作や管理者同意は
   `UNVERIFIED` として明示し、「全て完了」と報告しない。

```powershell
.\scripts\uat_preflight.ps1 -ExpectedAlwaysReadyInstances 0
.\scripts\event_capacity.ps1 Warm
.\scripts\event_capacity.ps1 Idle
```

## 出力

- 生成プロジェクト、非公開 `.env`、質問下書きのレビュー対象
- 単体 / E2E / 負荷 / 公開境界検査の結果
- 実際の管理・発表・参加URL
- Azure Resource Group、容量状態、再開方法、Warm / Idle手順
- 未検証の本人操作、管理者同意、Policy / RBAC制約
