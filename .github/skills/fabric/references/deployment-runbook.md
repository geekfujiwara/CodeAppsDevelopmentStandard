# Fabric IQ 日本風 ERP デモ デプロイ手順

## 前提

- 承認済み `spec/SPEC.md`
- `geek cdx` プロファイルでサインインできること
- 既存の F0 On-demand Billing 容量を再利用すること。容量を新規作成、SKU 変更、共有停止しないこと
- Fabric workspace は Azure resource group 内の子リソースではないため、既存容量の `capacityId` へ割り当てる
- Ontology tenant setting、Fabric item 作成権限、semantic model の Read / Build、Power BI report の Read を確認する

## Step 1: 既存容量を検出する

Fabric API `GET /v1/capacities` と Azure Resource Manager の既存容量を照合し、対象の F0 容量だけを選ぶ。

- Azure の容量 `resourceGroup` は既存 RG を維持する
- Fabric API の `capacityId` と Azure Resource ID は別物として扱う
- F0 は provisioned CU 0。対象カテゴリが On-demand Billing で課金されるため、不要な反復・AI 生成を避ける

## Step 2: 専用 workspace を作る

`POST /v1/workspaces` で開発用 workspace を作り、既存容量の `capacityId` を指定する。workspace は既存容量へ割り当て、
既存の他 workspace のデータを変更しない。

## Step 3: AdventureWorksLT を Fabric SQL Database へ用意する

1. workspace の **New item** から **SQL database** を作る
2. データベースを作成し、Microsoft Learn の手順どおり **Sample data** から AdventureWorksLT を取り込む
3. `SalesLT.Customer`, `Product`, `ProductCategory`, `Address`, `SalesOrderHeader`, `SalesOrderDetail` の行数を記録する

UI の Sample data が使えない、またはサインイン画面が描画されない場合は、
Microsoft の公開 AdventureWorksLT CSV を Git-ignored なローカル作業先へ取得し、
`scripts/load_adventureworkslt.js` を Entra access token 付きで実行する。
loader は既存 `SalesLT` object が 1 つでもあれば停止し、原データを置換しない。
既存ロードが UTF-8 decode の文字化けを含む場合は、同じ source で
`load_adventureworkslt.js --repair-source-text` を使って text column だけ key-based repair する。

## Step 4: 日本風 Gold View を作る

`templates/demo_jp.sql` を SQL query editor で実行する。

```sql
SELECT * FROM [demo_jp].[Reconciliation];
```

受注件数差、SubTotal 差、TotalDue 差、TotalDueJPY 差はすべて 0 でなければならない。
公式 sample の Header SubTotal と Detail LineTotal の既知差は `SourceSubTotalToLineDifference` として表示し、
0 を要求しない。固定換算値には `1 USD = 150 JPY（デモ値）` の visible note を付ける。

## Step 5: セマンティックモデルとレポートを作る

1. `demo_jp` の Dimension / Fact View だけを semantic model に追加する
2. `templates/dax-measures.dax` の measure を追加する
3. ontology-model に記載した relationship を設定する
4. ERP 売上レポートを新規作成し、受注件数・顧客数・受注額・売上高・地域・製品・顧客・受注状態・期間を
   10 visual 以内で確認でき、固定換算注記が画面上に表示されるようにする
5. report と semantic model の Refresh / RLS / sensitivity を確認する

Direct Lake の OneLake Catalog 同期が `NotFound` になる場合は、`erp_gold` を使う DirectQuery TMDL を
`scripts/build_semantic_model_definition.py` で生成し、`scripts/deploy_semantic_model.py` で配備する。
HTTP 200 / 201 だけでなく `getDefinition` の table / relationship parts を read-back する。
再配備は `deploy_semantic_model.py --update` を使い、definition 内の measure・relationship を再読込して照合する。
同名 semantic model が複数ある場合は `--model-id` を使い、list API の全ページを確認したうえで
display name / type / explicit ID の一致を要求する。

## Step 6: Ontology を生成してレビューする

再現可能な code-first 経路では `scripts/build_ontology_definition.py` を使い、Generation 2 TMDL item definition を
`scripts/deploy_ontology.py` で create / `--update` し、getDefinition の 19 parts と内容をすべて read-back する。
同名 Ontology が複数ある場合は `--ontology-id` を必須にし、一覧 API の continuation を最後まで確認する。
生成定義は 6 table、63 property、7 entity relationship を含める。
`ProductCategory` の `hasParentCategory` は `ParentProductCategoryKey -> ProductCategoryKey` へ binding し、
semantic model には自己参照 relationship を追加しない。
semantic model の table / relationship / DAX measure を GUI 生成で再利用したい場合は semantic model の **Generate Ontology** を使う。
いずれの場合も `references/ontology-model.md` の entity type、key、relationship、metric を確認する。
必要な変更だけ手動で補正し、Ontology Agent または MCP の `ask_ontology` で売上合計を `Reconciliation` と照合する。
API authoring 後は `scripts/verify_ontology_mcp.py` で initialize、entity type list、business query の順に検証する。
`--expected-order-count` と `--expected-total-due-jpy` は live response の文字列だけでなく数値も確認する。
さらに固定 fixture で実 traversal を行う。

1. `SO71774 -> placedBy -> Customer` の CustomerKey 29847、顧客名、会社名
2. `71774-110562 -> forProduct -> Product` の ProductKey 836、製品名
3. `ProductCategoryKey 5 -> hasParentCategory -> ProductCategoryKey 1`

関係名の文字列だけでなく上記の実値がすべて返るまで `verified` にしない。

## Step 7: Cowork でデモする

現行 Cowork は Ontology、Lakehouse、Eventhouse、SQL database item を直接 grounding しない。
Power BI report を Attach するか、report URL / report 名を入力する。

推奨プロンプト:

> この ERP レポートで、直近のサンプル期間の売上上位地域、製品、顧客を要約してください。金額は円で、元レポートで確認できる値だけを使用してください。

続けて:

> この結果から営業レビュー用の一段落を作り、Power BI レポートで確認した後に送れるメール下書きを作ってください。

Cowork の回答には現行仕様で引用リンクが自動付与されないため、送信前に report を開いて数値を確認する。

## Step 8: Read-back と証跡

- workspace / SQL database / semantic model / report / ontology の URL と item ID をローカル証跡へ保存する
- `Reconciliation` の結果
- Ontology Agent の質問と回答
- Cowork の質問と回答
- 権限なし利用者の拒否結果
- 外部送信が 0 件であること

公開リポジトリには token、実 item ID、実 UPN、認証ファイル、顧客データを保存しない。
