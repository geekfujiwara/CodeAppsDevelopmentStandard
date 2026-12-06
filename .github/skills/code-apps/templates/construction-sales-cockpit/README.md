# construction-sales-cockpit — 建設営業コックピット

建設業向けの案件・入札・KPI・営業活動・Cowork を、Code Apps と Dataverse で一つにする完全テンプレート。
`generic-base` を継承し、データ接続前でも `VITE_DEMO_MODE=true` で画面を確認できる。

## 含まれる機能

- **Today**: 期限切れ活動、優先案件、今期の受注見込み、建設営業 KPI
- **案件ルーム**: 発注者、ステージ、入札日、確度、準備度、過去事例、3D サンプル
- **入札管制**: 締切・準備度・不足日報をリスク順に表示
- **Pipeline**: 受注実績、着地見込み、案件重力、KPI 因果と週次推移
- **Cowork Mission Center**: 案件準備、営業日報、入札レビュー、振り返り、目標差分、障害レビュー
- **CRUD**: リード、発注者、発注者担当者、営業活動、営業日報、受注目標、KPI 目標
- **Foundry（任意）**: 過去事例から営業活動を提案。結果を環境・アプリ・本人・案件ごとに保存し、明示ボタンでのみ再生成
- **性能**: ルート分割、Tailwind の探索範囲限定、閉じたフォームの Lookup 取得停止、3D の on-demand render

## Dataverse

`PUBLISHER_PREFIX` を使い、次の業務テーブルを `scripts/setup_crm_dataverse.py` で確認・作成する。

| テーブル | 用途 |
|---|---|
| `{prefix}_crmopportunity` | 案件 |
| `{prefix}_crmactivity` | 営業活動・案件振り返り |
| `{prefix}_crmsalesreport` | 営業日報・入札 KPI |
| `{prefix}_crmkpitarget` | 建設営業 KPI 目標 |
| `{prefix}_crmlead` | 案件リード |
| `{prefix}_crmsalestarget` | 受注目標 |
| `{prefix}_crmfiscalperiod` | 会計期間 |
| `account` / `contact` / `systemuser` | 発注者・担当者・利用者 |

すべての論理名は [`src/crm/schema.ts`](src/crm/schema.ts) に集約する。画面・Cowork 依頼文へ `prefix_crm...` を直書きしない。

## 空ディレクトリから生成

```powershell
python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/code-apps/templates/construction-sales-cockpit `
  --target <出力先> --var PUBLISHER_PREFIX=<prefix> --dry-run

python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/code-apps/templates/construction-sales-cockpit `
  --target <出力先> --var PUBLISHER_PREFIX=<prefix>

Set-Location <出力先>
Copy-Item .env.example .env
python -m pip install -r requirements.txt
npm install --no-audit --no-fund
npm run build
```

## 実データへ接続

1. `python scripts/setup_crm_dataverse.py` で不足を読み取り専用確認する。
2. 承認後に `--apply` を付ける。架空データが必要なら `--apply --seed-demo`。
3. `npm run deploy -- --solution-id <SOLUTION_ID>` で同じソリューションへ初回 push する。
4. `setup_connection_reference.py` と `add_data_source.py` で専用 Dataverse 接続参照を追加する。
5. `.env` の `VITE_DEMO_MODE=false` で再デプロイする。
6. `python scripts/verify_crm_crud.py --expected-url <DATAVERSE_URL>` でメタデータを読み取り、承認後だけ `--apply` で一時CRUDを行う。公式 SDK が未導入なら `python -m pip install --pre PowerPlatform-Dataverse-Client` を使う。

## Cowork

[`cowork/construction-sales`](cowork/construction-sales/README.md) は、Code Apps と同じプロンプトを6つのスキルへ対応付ける**スキル専用プラグイン**。
標準の Microsoft Dataverse プラグインを使い、MCP コネクタは重複して同梱しない。

```powershell
python scripts/build_cowork_plugin.py
python -m unittest scripts/test_cowork_plugin.py
```

公開前に `COWORK_PLUGIN_ID` と developer / privacy / terms を `.env` で指定する。実際の登録・インストール・本人接続・書き込みは別ゲートで確認する。

## Foundry 案件推奨（任意）

標準経路は [Foundry Agent を Code Apps に接続する](../../../azure-infra/references/foundry-agent-code-apps.md)。
`agent-broker/` は Entra JWT と `Agent.Access` を検証し、App Service の Managed Identity から Harness 付き Prompt Agent の専用 Responses API を呼ぶ。

```powershell
Push-Location agent-broker
npm install --no-audit --no-fund
npm test
npm run build
Pop-Location
```

次に、`agent-connector/` から OAuth カスタムコネクタを生成・配備し、本人接続でテストする。
最後に Code Apps へ生成サービスを追加し、`.env` の `VITE_FEATURE_FOUNDRY_AGENT=true` で再配備する。
保存済み結果の表示だけを Player の Foundry 接続成功にしない。初回または再生成を押して、Broker と Foundry の新しい応答 ID を確認する。

## 検証

```powershell
npm run test
npm run lint
npm run build
npm run predeploy
python -m unittest scripts/test_cowork_plugin.py
Push-Location agent-broker
npm test
Pop-Location
```

配備後は、接続・本人同意・Dataverse CRUD・Foundry E2E・Cowork 実タスクをローカルbuildとは別に確認する。
送信・予定作成・案件ステージ変更・営業活動登録は利用者確認前に実行しない。
