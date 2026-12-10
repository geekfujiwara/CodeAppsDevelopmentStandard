# ERP Ontology モデル

## Entity types

| Entity type | Binding table | Key | Main business terms |
|---|---|---|---|
| Customer | `erp_gold.DimCustomer` | `CustomerKey` | 顧客、会社、担当営業 |
| Address | `erp_gold.DimAddress` | `AddressKey` | 都道府県、市区町村、配送先 |
| Product | `erp_gold.DimProduct` | `ProductKey` | 製品、商品番号、色、カテゴリ |
| Product Category | `erp_gold.DimProductCategory` | `ProductCategoryKey` | 商品分類、親分類 |
| Sales Order | `erp_gold.FactSalesOrder` | `SalesOrderKey` | 受注、受注日、状態、受注額 |
| Sales Order Line | `erp_gold.FactSalesOrderLine` | `SalesOrderLineKey` | 明細、数量、単価、売上 |

## Relationships

| Name | Origin | Property | Target | Property |
|---|---|---|---|---|
| placedBy | Sales Order | `CustomerKey` | Customer | `CustomerKey` |
| shipsTo | Sales Order | `ShipToAddressKey` | Address | `AddressKey` |
| billsTo | Sales Order | `BillToAddressKey` | Address | `AddressKey` |
| hasLine | Sales Order | `SalesOrderKey` | Sales Order Line | `SalesOrderKey` |
| forProduct | Sales Order Line | `ProductKey` | Product | `ProductKey` |
| categorizedAs | Product | `ProductCategoryKey` | Product Category | `ProductCategoryKey` |
| hasParentCategory | Product Category | `ParentProductCategoryKey` | Product Category | `ProductCategoryKey` |

`hasParentCategory` は Ontology のみに作る self-relationship である。Fabric semantic model の
self-relationship は対象外のままにし、`erp_gold` table の親子キーを Ontology の物理 binding に使う。
`billsTo` は請求先住所への role-path として保持するが、既定の active relationship は `shipsTo` とし、
曖昧な自動 traversal を避けるため `rel_order_bill_address` は inactive として明示する。

## Property semantics

Ontology entity type は `erp_gold` の 6 table にある 63 property をすべて公開する。
これは raw `SalesLT.*` の全件公開ではなく、curated business layer の監査・分析用属性を完全に見せるためである。

| Suffix / kind | Meaning |
|---|---|
| `Ja` | 固定 Seed で生成した日本語業務表示値。自然言語回答の既定ラベル |
| `Original` | AdventureWorksLT source から保持した元値。監査・照合用 |
| `JPY` | `1 USD = 150 JPY` の固定デモ換算値。実会計・税務・為替には使わない |
| `Demo` | synthetic なデモ値。実連絡先ではない |
| `*Key` | stable entity key または relationship binding key |

`build_ontology_definition.py` は property の schema 存在、entity key、7 physical/entity relationship binding を
出力前に検証する。property-level description / synonym は初回生成へ含め、Ontology Agent だけに依存しない。

## Business calculations

- `売上高 JPY`
- `受注額 JPY`
- `受注件数`
- `平均受注額 JPY`
- `受注数量`
- `平均販売単価 JPY`
- `粗利概算 JPY`

このデモでは上記を Power BI semantic model の governed DAX measure として持ち、Ontology MCP の
`ask_ontology` は同じ `erp_gold` backing data から集計する。
Generation 2 Ontology の TMDL は explicit SQL/Generic/Natural Language metric を表現できるが、
semantic model の DAX measure を TMDL の `projected` / `enrichment` metric として bind する項目は現行仕様で round-trip できない。
そのため、DAX metric の移植を装わず、semantic model では DAX、Ontology では bound-data query と entity relationship を正とする。

## Generation review

`build_ontology_definition.py` で Generation 2 TMDL を作成した場合は getDefinition の read-back を使う。
Semantic model から `Generate Ontology` を使った場合も、次を手動確認する。

1. すべての entity type key が正しい単一列キーになっている
2. `hasLine` と `hasParentCategory` を含む 7 relationship binding が張られている。`hasParentCategory` は Ontology-only である
3. semantic model の DAX measure と Ontology bound-data query の値が一致している
4. original / Japanese / JPY / demo suffix を付けた表示名が混同されていない
5. Ontology Agent の `Test the ontology` で `demo_jp.Reconciliation` と同じ合計になる

生成機能は entity type、property、relationship、metric の開始点を作るが、レビューなしの完成とはみなさない。
