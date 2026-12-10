---
name: fabric
description: "AdventureWorksLT を Fabric SQL Database に保存し、決定的な日本風 ERP データへ変換して、共有セマンティックモデル、Ontology、Power BI、Copilot Cowork の読み取り専用デモを構築・検証・反復する。F0 On-demand Billing では既存容量を再利用し、Cowork は Power BI レポート経由で接続する。"
category: data
triggers:
  - "Microsoft Fabric"
  - "Fabric"
  - "Fabric IQ ERP"
  - "Fabric IQ"
  - "Fabric SQL Database"
  - "Fabric Ontology"
  - "AdventureWorks"
  - "AdventureWorksLT"
  - "日本風 ERP デモ"
  - "Cowork から Fabric"
  - "Power BI"
  - "Power BI と Ontology"
  - "セマンティックモデルから Ontology"
---

# Fabric IQ 日本風 ERP デモ

このスキルは、AdventureWorksLT の業務キーと元金額を保護したまま、再現可能な日本語表示・円デモ換算を作る。
Fabric Ontology と Power BI は同じ `erp_gold` と業務定義を共有し、Copilot Cowork は Power BI semantic model / report を利用する。

## 適用方針

| 原則 | 実行 |
|---|---|
| 容量を増やさない | 既存 F0 On-demand Billing 容量を検出し、その `capacityId` に専用 workspace を割り当てる。SKU 変更・新容量・共有停止は承認外 |
| 原本を壊さない | `SalesLT` を変更せず、`demo_jp` View / 出力へ分離する |
| AI 任せにしない | 日本語固有名・住所・分類は固定 mapping と Seed で決定する |
| 同じ意味を共有する | Ontology と Power BI semantic model を同じ `erp_gold` table・business term・計算契約へ bind する |
| Cowork の現行経路を守る | report / semantic model を入口にする。Ontology を直接 grounding する経路として説明しない |
| 送信を止める | Cowork のメール・文書・会議は下書き。利用者が report で確認してから送信する |
| 証跡を残す | 件数・TotalDue・Reconciliation・Ontology Agent・Cowork・権限制約を read-back する |

## サブリファレンスと資産

| 資産 | 用途 |
|---|---|
| [scripts/build_demo_data.py](scripts/build_demo_data.py) | CSV export から再現可能な日本風 Dim / Fact CSV と manifest を生成する |
| [scripts/build_semantic_model_definition.py](scripts/build_semantic_model_definition.py) | Fabric SQL DirectQuery の TMDL semantic model definition を生成する |
| [scripts/deploy_semantic_model.py](scripts/deploy_semantic_model.py) | 生成 definition を Fabric REST API へ idempotent deploy し、item definition を read-back する |
| [scripts/build_report_definition.py](scripts/build_report_definition.py) | Fabric が生成した空 PBIR を base に、ERP KPI・地域・製品・推移・顧客 visual を追加する |
| [scripts/build_ontology_definition.py](scripts/build_ontology_definition.py) | Fabric generation-2 Ontology の table / entity / relationship / report resource link を TMDL で生成する |
| [scripts/deploy_ontology.py](scripts/deploy_ontology.py) | Ontology definition を create / update し、service normalization 後の全 part を canonical read-back する |
| [scripts/verify_ontology_mcp.py](scripts/verify_ontology_mcp.py) | Ontology MCP の initialize / tools / entity list / business query を Entra 委任トークンで検証する |
| [templates/demo_jp.sql](templates/demo_jp.sql) | Fabric SQL Database 内に `demo_jp` View と Reconciliation を作る |
| [templates/demo_jp_gold.sql](templates/demo_jp_gold.sql) | semantic model / Ontology 用の `erp_gold` 物理テーブルを materialize する |
| [templates/dax-measures.dax](templates/dax-measures.dax) | 売上・受注・粗利概算の governed measure |
| [references/deployment-runbook.md](references/deployment-runbook.md) | F0 / workspace / SQL / semantic model / Ontology / Cowork のデプロイ手順 |
| [references/ontology-model.md](references/ontology-model.md) | Entity type・relationship・metric のレビュー契約 |
| [references/troubleshooting.md](references/troubleshooting.md) | Fabric API / TMDL の異常系と恒久対策 |

Fabric 容量・workspace 共通処理は [data-platform](../data-platform/SKILL.md) を再利用する。
Cowork の一般的な配布・権限・出力契約は [cowork](../cowork/SKILL.md) を再利用する。

### Step 1: SPEC と承認境界を確認する

承認済み `spec/SPEC.md`、`spec/TEST-PLAN.md`、`spec/BUILD-BACKLOG.md` を読む。
AdventureWorks は合成デモとし、本番 ERP 書込み、顧客移行、実為替、外部自動送信を scope に入れない。

既存 F0 容量と Azure resource group の所在を読み取り専用で確認し、容量の新規作成・SKU 変更・pause は自動で行わない。
F0 は provisioned CU が 0 で、対応カテゴリを On-demand Billing で従量課金する。

### Step 2: 既存容量と workspace を計画する

Fabric API の capacity と Azure Resource Manager の容量 ID を照合する。
専用 workspace が無ければ、既存容量の Fabric `capacityId` を使って作成する。
workspace は Azure resource group の子リソースではなく容量へ割り当てるため、同じ RG を維持する対象は Azure 側の Fabric 容量である。

実 ID、UPN、token は `.env` または Git-ignored なローカル証跡へ置き、公開 Skill や SPEC に書かない。

### Step 3: AdventureWorksLT を用意して日本風 View を適用する

Fabric SQL Database の Sample data 機能で `AdventureWorksLT` を取り込む。
原本 `SalesLT` は変更せず、SQL editor で `templates/demo_jp.sql` を実行する。

Fabric UI の Sample data ボタンが利用できない場合は、Microsoft 公開 AdventureWorksLT CSV と
`scripts/load_adventureworkslt.js` を使う。`mssql` は Git-ignored な `.local/` へ導入し、
access token はコマンド引数や公開ファイルへ出さず環境変数で渡す。
公式 CSV の CP1252-like source は loader が UTF-8 fatal decode 後の Windows-1252 fallback で読む。
既存 `SalesLT` に以前 UTF-8 で読込んだ文字化けがある場合は、同じ source で
`--repair-source-text` を使い、key-based text column のみを修復して `demo_jp` / `erp_gold` を再構築する。

```powershell
npm install --prefix .local/fabric-sql-client mssql
$env:NODE_PATH = (Resolve-Path .local/fabric-sql-client/node_modules).Path
$env:FABRIC_SQL_ACCESS_TOKEN = az account get-access-token --resource https://database.windows.net --query accessToken -o tsv
$env:FABRIC_SQL_SERVER = "<server-fqdn>"
$env:FABRIC_SQL_DATABASE = "<database-name>"
node .github/skills/fabric/scripts/load_adventureworkslt.js `
  --source-dir .local/adventureworkslt-source `
  --apply-demo-jp `
  --apply-demo-gold

node .github/skills/fabric/scripts/load_adventureworkslt.js `
  --source-dir .local/adventureworkslt-source `
  --repair-source-text
```

CSV export を扱う場合は、先にローカル変換して照合できる。

```powershell
python .github/skills/fabric/scripts/build_demo_data.py `
  --source-dir .local/adventureworks-export `
  --out .local/adventureworks-jp `
  --fx-rate 150 `
  --seed 20251209
```

入力は次の 6 ファイルを `SalesLT.<table>.csv` 形式で要求する。
欠落列、key 重複、不明な foreign key、数量・金額異常、NaN / 無限大 / 0 以下の換算率は明示的な失敗にする。
公式 sample に元からある Header SubTotal と明細合計の差は補完せず `sourceIntegrityWarnings` へ保存し、
SQL Reconciliation の `SourceSubTotalToLineDifference` でも表示する。

### Step 4: 件数・金額を再照合する

`demo_jp.Reconciliation` を読み、次の差分が 0 であることを確認する。

- `OrderCountDifference`
- `SubTotalDifference`
- `TotalDueDifference`
- `TotalDueJPYDifference`

semantic model / Ontology 用には `erp_gold` の再現可能な物理テーブルを作る。
`erp_gold.Reconciliation` の count と TotalDueJPY も確認する。

固定換算 `1 USD = 150 JPY` はデモ値であり、実会計・税務・報告に使用しない。
ローカル CSV では `manifest.json` の source hash、row count、fx rate、synthetic flag を保存する。

### Step 5: semantic model と Power BI report を作る

`demo_jp` の Dim / Fact View を同じ semantic model に追加し、関係と `templates/dax-measures.dax` を構成する。
日付・地域・製品・顧客・状態で分析できる ERP report を作る。

SQL analytics endpoint の OneLake metadata がまだ同期していない場合、Direct Lake 作成を成功扱いせず、
`build_semantic_model_definition.py` + `deploy_semantic_model.py` で DirectQuery TMDL model を作る。
definition には `erp_gold` の 6 table、relationship、Japanese label、DAX measure を含め、deploy 後に getDefinition で read-back する。

semantic model から Ontology を生成する予定なら、semantic model の Read と Build 権限があることを確認する。
Power BI report と Cowork は、Ontology とは別 item のまま同じ semantic model を共有する。

### Step 6: Ontology を生成し、手動でレビューする

既存 semantic model の関係・DAX measure を UI で取り込みたい場合は `Generate Ontology` を使う。
code-first、再現性、Git diff を優先する場合は `build_ontology_definition.py` で
Generation 2 TMDL を生成し、同じ `erp_gold` table を entity / relationship へ bind する。
builder は `erp_gold` の 6 table・63 property を schema から一括生成し、各 property に
Original / Ja / JPY / Demo / key の意味と検索 synonym を付ける。
`ProductCategory` には `ParentProductCategoryKey -> ProductCategoryKey` の
Ontology-only self-relationship `hasParentCategory` を初回から含める。
semantic model の self-relationship は非対応のため追加しない。
生成前に存在しない property、欠落した relationship layer、binding されていない entity relationship を
検証し、部分 definition を出力しない。
両経路とも生成後に `references/ontology-model.md` と照合し、特に次を確認する。

- entity type key
- relationship binding
- source property mapping
- property-level description / synonym と Original / Ja / JPY / Demo の区別
- DAX measure と Ontology bound-data query の集計式・値が一致すること
- business-friendly な entity / relationship 名
- `ProductCategory` の parent / child hierarchy

Ontology Agent の `Test the ontology` は `demo_jp.Reconciliation` と同じ合計を返すこと。
MCP E2E ではメタデータ文字列だけでなく、固定 fixture の
`SO71774 -> placedBy -> Customer`、`71774-110562 -> forProduct -> Product`、
`ProductCategoryKey 5 -> hasParentCategory -> ProductCategoryKey 1` を
実データ値まで照合する。
Generation 2 TMDL の DAX `projected` / `enrichment` metric は現行 API で round-trip できないため、DAX を直接移植したとはみなさない。
semantic model の DAX measure と Ontology の bound-data query を別経路として同値性テストする。
再配備は `deploy_ontology.py --update` を使い、生成した 19 part と getDefinition の全 part を
service binding・synonym quote・既存 lineage tag を考慮した canonical comparison で照合する。
Ontology Agent で property enrichment や hierarchy を後付けする場合は、その変更を
`build_ontology_definition.py` に戻し、次回の初回生成で再現できるまでは完成扱いにしない。
Ontology rule は業務ポリシーが SPEC で明示された場合だけ追加する。
生成直後は完成扱いにしない。

### Step 7: Cowork を Power BI report へつなぐ

Copilot Cowork の Fabric IQ plugin を使い、Power BI report を Attach、URL、または report 名で指定する。
現行 Cowork は report とその背後の semantic model を grounding し、Ontology、Lakehouse、Eventhouse、SQL database item、
または semantic model の直接名参照を grounding 対象にしない。

回答:

- `元レポートで確認する` 前提を残す
- Cowork の回答には現行仕様で Power BI への引用リンクが自動付与されないため、共有前に元 report を再確認する
- Power BI report と金額・件数を照合する
- メール・文書・会議を下書きで止める
- 共有・送信・外部 action は人が承認する

### Step 8: E2E と独立レビューを行う

`spec/TEST-PLAN.md` の T-01〜T-04 と E2E-01〜E2E-04 を実行し、結果を PASS / FAIL / UNVERIFIED で記録する。
最低限、次の証跡を残す。

1. source と demo の件数・金額が一致
2. Ontology Agent が business term で質問できる
3. Cowork が report を参照して同じ売上を回答する
4. 権限がない利用者は参照できない
5. 自動外部送信 0 件

最後に `SpecQualityReviewer` で AC ごとの証拠を独立確認する。

## 公式情報（2026-12-09 確認）

- [AdventureWorks サンプル](https://learn.microsoft.com/ja-jp/sql/samples/adventureworks-install-configure?view=sql-server-ver17)
- [Fabric On-demand Billing](https://learn.microsoft.com/en-us/fabric/enterprise/on-demand-billing)
- [Ontology from semantic models](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-generate-from-semantic-models)
- [Ontology Agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-agent)
- [Fabric IQ in Copilot Cowork](https://learn.microsoft.com/en-us/fabric/iq/connectors/cowork-overview)
- [Connect agents to Fabric with Fabric IQ](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/fabric-iq)
