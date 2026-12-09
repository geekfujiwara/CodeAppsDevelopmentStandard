# Microsoft Fabric リファレンス

## 使う場面

- Power BI・OneLake・Microsoft 365 と一体で分析する。SaaS で運用負荷を下げたい。
- 業務エンティティと関係（例: 店舗 → 冷凍庫 → 計測値 / 作業指示）を **Fabric IQ Ontology** で明示的にモデル化し、
  グラフで辿る・エージェントに MCP で問い合わせさせる。
- Dataverse の業務データを Link to Fabric で分析側に持ち込む。
- 既存 F0 On-demand Billing capacity を使って評価し、Power BI semantic model を Ontology と Copilot Cowork の共通の意味層にする。

## 構成要素と作成方法

| 要素 | 作成 | API |
|---|---|---|
| Fabric capacity（既存 F0 または F2 以上） | 既存容量を検出して優先。新規が承認済みの場合だけ `deploy_platform.py`（ARM） | `Microsoft.Fabric/capacities@2023-11-01` |
| workspace | `deploy_platform.py`（post step） | `POST /v1/workspaces`（`capacityId` は Fabric の capacity ID。ARM ID ではない） |
| Lakehouse | 同上 | `POST /v1/workspaces/{id}/lakehouses` |
| Ontology item | 同上 | `POST /v1/workspaces/{id}/items`（`type: "Ontology"`） |
| SQL database in Fabric | Fabric REST API | `POST /v1/workspaces/{id}/items`（`type: "SQLDatabase"`） |
| entity type / relationship / binding（Generation 2） | TMDL definition + item definition REST | `create` / `getDefinition` / `updateDefinition`。`.platform`、`tables/`、`entities/`、`relationships.tmdl`、`entityRelationships.tmdl` |
| entity type / relationship / binding（旧 experience） | **Fabric UI** | 旧 JSON experience。新規は Generation 2 TMDL を優先 |
| semantic model からの Ontology 生成 | Fabric UI の **Generate Ontology** | 生成後に key / relationship / metric binding を手動レビュー |
| テーブルデータ | data-migration | OneLake DFS + `POST .../lakehouses/{id}/tables/{table}/load`（preview） |

Azure resource group は ARM の Fabric capacity のスコープ。Fabric workspace は resource group の子ではなく、
Fabric `capacityId` を workspace へ割り当てる。

## F0 On-demand Billing

F0 は provisioned CU 0 の容量で、Fabric IQ、SQL Database、Power BI Semantic Models など対応カテゴリを
On-demand Billing で利用できる。特性:

- 既存 F0 を再利用し、新容量・SKU 変更・共有 capacity の pause を要求しない
- capacity ごとの spend limit / quota / billing category を確認する
- Ontology Agent の dynamic AI consumption と UI を開いたままの自動 refresh を最小化する
- 他 workspace と容量を共有する場合、停止は所有者確認なしに行わない
- storage charge は capacity pause と無関係に残り得る

Microsoft Learn の Ontology MCP 記事は F2/Premium を前提に記載する場合がある一方、
F0 On-demand Billing 文書は Fabric IQ を課金カテゴリに含める。
対象 F0 で `initialize`、`tools/list`、entity list、natural-language query が成功した実績を根拠にするが、
他テナントでは live preflight で再確認する。

## 命名規則（実測）

- capacity 名: 英小文字と数字のみ。ハイフン不可。
- Lakehouse / Ontology 名: 英数字とアンダースコアのみ。ハイフン不可。
- workspace 名: ハイフン可。

## Ontology の code-first / UI 構成（Step 6）

1. Generation 2 は TMDL definition を生成し、Ontology create / updateDefinition へ送る。
2. getDefinition で `tables/`、`entities/`、`relationships.tmdl`、`entityRelationships.tmdl`、`.platform` を read-back する。
3. 旧 experience、`Generate Ontology`、inheritance や metadata の UI 補正だけ Edge プロファイルを確認する。
4. `verify_platform.py --check fabric-mcp` で現行 `list_ontology_entities`、旧 fallback `list_ontology_entity_types` の entity 数を確認する。
5. `ask_ontology`（旧 tool `search_ontology`）へ business question を送り、行数・合計を SQL / semantic model の正解と照合する。

## Ontology MCP

```text
POST https://api.fabric.microsoft.com/v1/mcp/dataPlane/workspaces/{workspaceId}/items/{ontologyId}/ontologyEndpoint
Authorization: Bearer <https://api.fabric.microsoft.com/.default>
Accept: application/json, text/event-stream
```

- protocol `2025-06-18`。`initialize` → `notifications/initialized` → `tools/list` → `tools/call`。
- 実測ツール（2026-12 current）: `list_ontology_entities`、`list_ontology_rules`、`ask_ontology`。旧 tenant では `list_ontology_entity_types` / `search_ontology`。
- ツール実行の失敗は HTTP 200 の `result.isError=true` で返る。`verify_platform.py` は `blocked` と判定する。

これは Foundry / MCP client 向けの直接 Ontology 経路である。Copilot Cowork の Fabric IQ plugin とは別物で、
Cowork は現時点で Power BI report と背後の semantic model を grounding し、Ontology / Lakehouse / Eventhouse /
SQL Database item を直接参照しない。

## コスト

- paid capacity は稼働中に前払い課金される。専用容量なら `manage_compute.py stop --target fabric` で `Paused` にする。
- F0 は upfront cost がなく、対応カテゴリを On-demand Billing で課金する。既存共有容量を pause しない。
- Paused 中は Ontology MCP・Lakehouse 読み書きとも使えない。検証時だけ `start` する。

## 参考（Microsoft Learn）

- [Fabric IQ Ontology 概要](https://learn.microsoft.com/fabric/iq/ontology/overview)
- [Fabric On-demand Billing](https://learn.microsoft.com/fabric/enterprise/on-demand-billing)
- [Semantic model から Ontology を生成](https://learn.microsoft.com/fabric/iq/ontology/how-to-generate-from-semantic-models)
- [Ontology (new) item definition](https://learn.microsoft.com/rest/api/fabric/articles/item-management/definitions/ontology-definition)
- [Fabric IQ in Copilot Cowork](https://learn.microsoft.com/fabric/iq/connectors/cowork-overview)
- [Ontology MCP サーバー](https://learn.microsoft.com/fabric/iq/ontology/how-to-use-ontology-mcp-server)
- [Lakehouse Load Table API](https://learn.microsoft.com/rest/api/fabric/lakehouse/tables/load-table)
- [OneLake へのアクセス](https://learn.microsoft.com/fabric/onelake/onelake-access-api)
