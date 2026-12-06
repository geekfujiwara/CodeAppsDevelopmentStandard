# OAuth（Entra ID）API のカスタム コネクタ定義（テンプレート）

| ファイル | 役割 |
|---|---|
| `connector/apiDefinition.swagger.json` | OpenAPI 2.0。`paths` に操作を書く。`operationId` が Code Apps の生成サービスのメソッド名になる |
| `connector/apiProperties.json` | 認証設定（`identityProvider: aad`、スコープに `offline_access`） |

`{{NAME}}` は [custom-connector の deploy_connector.py](../../../custom-connector/scripts/deploy_connector.py) が置き換える。

| 値 | 由来 |
|---|---|
| `API_APP_ID` / `API_SCOPE` | `configure_connector_oauth.py` の出力ファイル（自動） |
| `TENANT_ID` | `--tenant-id` か `.env` |
| `API_HOST` / `CONNECTOR_TITLE` / `PUBLISHER` | `--var NAME=VALUE` |

- `host` にはホスト名だけを書く（`https://` やパスは `schemes` と `basePath`）
- `--delegated-oauth` を使い、API アプリとコネクタ用クライアントを分ける。公開後に実行側設定を読み戻す
- API 側の認可は [Foundry Agent 連携](../../../azure-infra/references/foundry-agent-code-apps.md) の Step 2 に従う
- `CreateRecommendations` は利用者の案件文脈を受け取り、承認済みの Harness 付き Prompt Agent の推奨案を返す
- コネクタのAPIはDataverse、メール、Teams、予定を更新しない。Code Appで確認後に営業活動を保存する
