# 設定契約

| 値 | 用途 | 保存先 |
|---|---|---|
| `APP_DISPLAY_NAME` / `APP_SHORT_NAME` / `EVENT_LABEL` | UI、Entraアプリ表示 | Scaffoldされたソース |
| `APP_SLUG` / `APP_NPM_*` | フォルダー、profile、パッケージ | Scaffoldされたソース |
| `QUIZ_THEME` | 問題生成の指示 | 生成先 `.env`、問題下書きレビュー |
| `AZURE_ACCOUNT` / `AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` | 認証・誤配布防止 | 生成先 `.env` + DPAPI profile |
| `AZURE_RESOURCE_GROUP` / `AZURE_LOCATION` / `RESOURCE_PREFIX` | Azure target / naming | 生成先 `.env` |
| `PRIMARY_ADMIN_UPN` | 初回主管理者のID binding | 生成先 `.env`、Function app setting |
| `ACCESS_TENANT_DOMAIN_MAP` | home tenantとUPN domainの対応 | 生成先 `.env`、Function app setting |
| `DIAGNOSTIC_WORKSPACE_RESOURCE_ID` | 任意の診断集約先 | 生成先 `.env` |
| `ALWAYS_READY_INSTANCES` | 通常 / イベント開始前容量 | 生成先 `.env`、Bicep parameter |
| `EXPECTED_PARTICIPANTS` | load profileの目標 | 生成先 `.env`、テスト |

Tenant IDだけを許可条件にせず、JWTの`tid`、検証済みUPNのdomain、`oid`、issuer、audience、
scope、expiry、`acct`を同時に確認する。表示名や任意の`email` claimだけで管理権限を与えない。
