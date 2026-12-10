---
name: azure-apps
description: "Azure 上で動く完成アプリをテンプレート単位でScaffoldし、共通Azure基盤へ接続して品質検証・デプロイ・実動作確認まで進める。用途別テンプレートの正本は templates/ に置き、基盤判断は azure-infra へ委譲する。"
category: architecture
argument-hint: "[任意: アプリ種別、テーマ、想定利用者]"
user-invocable: true
triggers:
  - "Azure アプリ"
  - "Azure app"
  - "Azure上でアプリ"
  - "Azure テンプレート"
  - "Functions Web アプリ"
  - "ライブクイズ"
  - "リアルタイムクイズ"
  - "同時接続クイズ"
  - "live quiz"
---

# Azure Apps スキル

Azure 上の完成アプリを、用途別 `templates/` からScaffoldして構築する。
Azure Policy、Private Link、Managed Identity、RBAC、VNet、配備経路などの基盤判断は
[azure-infra](../azure-infra/SKILL.md) に委譲し、このスキルはアプリ固有のUX、テンプレート、品質、公開境界、実動作検証を担当する。

共通契約は [standard](../standard/SKILL.md) を使う。テンプレート一覧と選定基準は
[template-selection.md](references/template-selection.md) を参照する。
展開費用は **開発デプロイと費用の共通契約** に従い、月額上限の確定を開始条件にしない。
必要なモデルのデプロイやAzure従量課金は、依頼範囲・Policy・明示された上限の中で行う。

## テンプレート

| Template | 用途 | 入口 |
|---|---|---|
| `live-quiz` | 多人数同時接続、管理者進行、個人戦 / チーム戦、SignalR、暗号化問題pack | [templates/live-quiz/](templates/live-quiz/) |

新しいAzureアプリ用途は独立Skillを追加せず、ここにテンプレートとして追加する。
Skillはプラットフォーム単位、Templateはアプリ用途単位とする。

## ワークフロー

### Step 1: アプリ種別を決める

1. 依頼・既存資料・対象者からテンプレート候補を調べる。
2. 直接一致するテンプレートがあればそれを使う。なければ既存の近いテンプレートとの差分を説明する。
3. 仕様で未確定のアプリ種別、テーマ、外部公開、Tenant / Subscriptionだけをまとめて確認する。

### Step 2: Azure基盤の前提を確定する

1. [azure-infra の事前確認](../azure-infra/SKILL.md#step-0-実装先と承認境界を確定する) に従う。
2. Account、Tenant、Subscription、Region、Resource Group、RBAC担当、Policyを調べる。
   Subscription解決は既存の `azure-infra/scripts/resolve_azure_target.py` を再利用する。
3. インフラ判断をこのSkillへ複製せず、解決結果だけをテンプレートの変数へ渡す。
4. 必要最小限の容量と停止方法を記録し、明示された予算上限・課金禁止・組織制限にだけ停止する。

### Step 3: テンプレートをScaffoldする

1. `scaffold.json` の `--questions` を使い、既存設定・CLI・資料・安全な既定値で解決する。
2. `--dry-run` で計画を確認後、`--write-env` で実値を生成先のGit除外済み `.env` へだけ書く。

```powershell
python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/azure-apps/templates/<template> `
  --target <output> --env <resolved-answers.env> --dry-run

python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/azure-apps/templates/<template> `
  --target <output> --env <resolved-answers.env> --write-env <output>/.env
```

### Step 4: テンプレート固有の要件を実装する

1. テンプレートの `README.md` と `references/` を読み、テンプレート固有の正常系を実行する。
2. 実顧客資料、UPN、Subscription ID、接続情報、写真、回答、ログを公開標準へコピーしない。
3. `live-quiz` の場合は [workflow](templates/live-quiz/references/workflow.md) に従い、
   問題生成、秘匿、チーム戦、容量、Warm / Idleまで進める。

### Step 5: 公開境界とローカル品質を検証する

```powershell
python <standard-root>/.github/skills/azure-apps/scripts/validate_public_boundary.py . --generated --tracked
npm install
npm run build
npm test
npm run test:e2e
npm run test:load
```

失敗したままAzure操作へ進まない。公開テンプレートと生成先の両方で、実GUID・実UPN・実Azure URL・Secret・未解決変数が無いことを確認する。

### Step 6: Azureへ展開して実動作を確認する

1. テンプレートのdeployスクリプトは `azure-infra` の認証・Policy・Private Link・RBAC契約を使う。
2. `WhatIf` とプレデプロイ検査の後に新規Resource Group / 更新 / PackageOnlyを選ぶ。
3. HTTP 200だけで完了とせず、未認証`401`、管理権限、UI、API、reconnect、結果保存、ヘルスを実測する。
4. 未確認の管理者同意、MFA、本人認証、Policy制約は `UNVERIFIED` とし、「全て完了」と報告しない。

### Step 7: テンプレートだけで完結させる

1. 課題が単一テンプレートで再現したら、そのテンプレートと共有スクリプトへ回帰テストを追加する。
2. 複数テンプレートで必要なら共通処理を `azure-apps/scripts/` または `azure-infra` へ昇格する。
3. 新しい用途ごとにSkillを増やさない。テンプレート追加とカタログ更新で配布する。

## 出力

- 選定したtemplateと理由
- 生成先、Git除外済み `.env`、未解決の本人承認だけ
- 仕様・テスト・公開境界・負荷・Azure `WhatIf` の証跡
- 管理・参加・API URL、再実行方法、容量 / cleanup方法
