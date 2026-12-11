# Microsoft 365 テナント管理 API

確認日: 2026-09-11。公開 API は Microsoft Graph v1.0 を最優先する。公開 API がない操作は、
観測済み private API をログイン済み統合ブラウザ session から直接呼ぶ。フォーム操作は API 失敗時だけ使う。

## API 対応表

| 操作 | 正常系 | 最小権限の目安 | 状態 |
|---|---|---|---|
| 契約 SKU と空き数 | `GET /subscribedSkus` | `LicenseAssignment.Read.All` | 公開 Graph v1.0 |
| ユーザー別ライセンス棚卸 | `GET /users?$select=assignedLicenses,...` | `User.Read.All` | 公開 Graph v1.0 |
| 非アクティブ候補 | `GET /users?$select=signInActivity,...` | `AuditLog.Read.All` + Entra ID P1/P2 | 公開 Graph v1.0 |
| M365 サービス利用状況 | `GET /reports/getOffice365ActiveUserDetail(period='D180')` | `Reports.Read.All` | 公開 Graph v1.0 |
| ユーザー作成 | `POST /users` | `User.Create` | 公開 Graph v1.0 |
| 有効化・無効化 | `PATCH /users/{id}` の `accountEnabled` | `User.EnableDisableAccount.All` + `User.Read.All` | 公開 Graph v1.0 |
| ライセンス付与・解除 | `POST /users/{id}/assignLicense` | `LicenseAssignment.ReadWrite.All` + License Administrator 等 | 公開 Graph v1.0 |
| 組織アプリ/エージェント取得 | `GET /appCatalogs/teamsApps` | `AppCatalog.Read.All` | 公開 Graph v1.0 |
| M365 app package の登録・更新 | `POST /appCatalogs/teamsApps[/{id}/appDefinitions]` | `AppCatalog.ReadWrite.All` | 公開 Graph v1.0、委任のみ |
| Agent Registry の Install/Uninstall | `POST /fd/addins/api/apps` | `AI Administrator` | private API、browser session |
| Agent Registry の Publish/Finalize | `POST /fd/addins/api/v2/actionableApps` | `AI Administrator` | private API、browser session |
| Agent 利用要求の承認 | `POST /fd/addins/api/agentActions/approve` | `AI Administrator` | private API、browser session |
| Agent Entra permission の更新 | `POST /fd/addins/api/v2/AgentPermission/update` | `AI Administrator` | private API、browser session |
| MCP コネクターの Registry 表示・公開対象 | M365 管理センター | `AI Administrator` | 読み取り通信のみ `observed/unsupported` |
| Work IQ MCP の availability / Tools / Policy | M365 管理センター **Agents → Tools → Work IQ MCP** | `AI Administrator`（読み取り: `AI Reader` / Global Reader。Global Administrator は広い代替） | availability と Policy は UI 管理。write contract は UI request を同じ build で 2 回観測するまで `pending observation` |
| Frontier 対象者の有効化 | `GET/POST /admin/api/settings/company/frontier/access` | 製品画面で確認 | private API、browser session |
| Copilot メニューのプレビュー機能 | Copilot 管理画面 | 製品画面で確認 | 読み取り通信のみ `observed/unsupported` |

`signInActivity.lastSuccessfulSignInDateTime` は成功した対話/非対話サインインの最終日時を示す。
値がないユーザーを自動削除・無効化しない。新規、サービス、共有、緊急アクセスアカウントを除外し、
M365 利用状況レポートと所有者確認を加えて候補を確定する。

## CLI

```powershell
# 読み取り専用。詳細には個人情報を含むため report はアクセス制御された場所へ出力する
python .github/skills/admin/scripts/manage_m365_users.py inventory `
  --inactive-days 90 --report-file m365-inventory.json

# 変更は必ず dry-run の PLAN_HASH を承認してから適用
python .github/skills/admin/scripts/manage_m365_users.py license `
  --user user@example.com --add-sku <SKU_PART_NUMBER>
python .github/skills/admin/scripts/manage_m365_users.py license `
  --user user@example.com --add-sku <SKU_PART_NUMBER> `
  --expected-hash <APPROVED_HASH> --apply

python .github/skills/admin/scripts/manage_m365_users.py account `
  --user user@example.com --enabled false
```

新規ユーザーの一時パスワードは引数やファイルへ書かず、実行プロセスの
`M365_NEW_USER_PASSWORD` 環境変数からだけ渡す。出力・plan 表示では必ず伏せる。

## M365 Agents 管理センターの観測結果

2026-09-11、`https://admin.cloud.microsoft/?#/agents/`、admin-main build `2026.9.3.7` で
同じ読み取りを2回実行し、次の request metadata と HTTP status が一致した。公開契約ではないため
`observed/private` とし、origin/path/method/schema allowlist、承認 hash、read-back を必須にする。

| 画面 | Method / path | Query parameter 名 | Status |
|---|---|---|---|
| Registry | `GET /fd/addins/api/agents` | `limit`, `returnIfCacheIsNotReady`, `scopes`, `sortBy`, `sortOrder`, `workloads` | `200` |
| Registry | `GET /admin/api/agents/actionsconfig` | なし | `200` |
| Registry | `GET /admin/api/agents/eligibilityconfig` | なし | `200` |
| Agent preferences | `GET /admin/api/agentmanagement/preferences` | なし | `200` |
| Requests / Local agents Frontier | `GET /admin/api/copilotsettings/settings` | なし | `200` |
| Copilot preferences | `GET /admin/api/copilot/getPreferences` | なし | `200` |
| Tools | `GET /admin/api/agentssettings/agenttools` | なし | `200` |
| Tools pending requests | `GET /admin/api/agentssettings/titles/requests/pending` | なし | `200` |
| Power Platform resource query | `POST https://<tenant-region>.tenant.api.powerplatform.com/resourcequery/resources/query` | `api-version` | `200` |

Work IQ の Tool 一覧に `ask` / `do_action` 等が表示されても、個別実行の許可を意味しない。
[MCP 管理の公式手順](https://learn.microsoft.com/microsoft-agent-365/admin/manage-plugins-skills-mcp-servers#review-and-approve-mcp-requests)
では `AI Administrator` が Tools 管理と MCP 承認に対応する。Work IQ Policy 固有の最小ロール名は同ポリシー記事には明記されないため、
現在有効なロールと対象テナントでの保存権限を確認する。PIM の eligible のみ・OAuth scope のみを有効ロールと扱わない。
設定担当は人間の管理者で、採用エージェントに管理ロールを付けない。初回 scaffold と並行して承認済み設定を先行し、
保存時刻・読み戻しを記録する。デプロイ完了時に反映済みとは保証せず、実機で操作を照合する。
runtime の 403 だけでは拒否した層は特定できない。Work IQ が明示した拒否理由と、availability / Tools / Policy の UI 状態を分けて記録する。
テナント既定と信頼プラットフォームの設定を区別し、ホストの製品名だけで適用先を推定しない。
変更は影響範囲を確認して承認を得たうえで、対象機能に必要なツール・パス・操作だけに絞る。予定作成のために更新・置換・削除まで一括で許可しない。
[ポリシーの変更](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/policy-governance-mcp)は保存状態を読み戻し、最大24時間の反映時間を見込む。実効許可は対象ランタイムで検証する。
write request の private API は、VS Code 統合ブラウザで正常 UI request を2回観測し、
契約 hash と read-back を固定するまで適用しない。

書き込みは次を確認済み。ID は GET inventory から解決し、文書へ固定しない。

| 操作 | Method / path | payload / query の契約 |
|---|---|---|
| Install / Uninstall | `POST /fd/addins/api/apps` | `WorkloadManagementList[].Command` は `DEPLOY` / `UNDEPLOY`。割り当ては `Members`, `DeployToEveryone`, `UserAssignmentCategory` |
| Publish / Finalize | `POST /fd/addins/api/v2/actionableApps` | `Apps[].Command` は `APPROVE` / `FINALIZEPACKAGE`。`AppId`, `Workload`, version/etag を送る |
| Agent 利用要求の承認 | `POST /fd/addins/api/agentActions/approve?workload=SharedAgent` | `{ "requestIds": ["<request-id>"] }` |
| Entra permission Grant / Revoke | `POST /fd/addins/api/v2/AgentPermission/update` | `ActiveDirectoryAppId`, `PermissionRequestData[]` |
| Deployment status | `GET /fd/addins/api/deploymentRequestStatus/{requestId}` | `POST` が返す `appManagementRequestID` を完了まで poll。状態は `appsManagementStatus[].status`（`Success` 等） |
| Agent details read-back | `GET /fd/addins/api/availableAgents/details/{id}` | `assignedUsersAndGroups`, `isDeployed`, permissions/status を照合 |
| Cowork プラグイン新規（ステージ） | `POST /fd/addins/api/apps/uploadCustomApp?workloads=MetaOS` | multipart: `AppFile`, `Locale`, `ContentMarket`, `WorkloadType=MetaOS`, `ActionType=DEPLOY`（`ProductId` なし）。runner の `stageCustomApp()` |
| Cowork プラグイン新規（確定） | `POST /fd/addins/api/v2/actionableApps`（`agent-publish`） | `Apps[0]` = `AppId=<titleId>`, `Command=FINALIZEPACKAGE`, `Workload=MetaOS`, `Version`, `MosOperationId` |
| Cowork プラグイン新規（公開対象） | `POST /fd/addins/api/availableAgents`（`agent-allow`） | `WorkloadManagementList[0]` = `ProductID`/`AppsourceAssetID`/`TitleID`=`<titleId>`, `Command=ALLOW`, `Workload=SharedAgent`。`UserAssignmentDetails` |
| Cowork プラグイン新規（事前インストール） | `POST /fd/addins/api/apps`（`agent-lifecycle`） | `Command=DEPLOY`, `Workload=MetaOS`, **`MosOperationId` 必須**（無いと非同期で `OperationId is null or empty`） |
| Cowork プラグイン更新（ステージ） | `POST /fd/addins/api/apps/uploadCustomApp?workloads=MetaOS` | multipart: `AppFile`, `ProductId=<titleId>`, `Locale`, `ContentMarket`, `WorkloadType=MetaOS`, `ActionType=UPDATEAPP`。応答 `appDetail` の `mosOperationId` / `latestVersion` を次に使う（`ActionType=DEPLOY` は既存 ID で 500「already been deployed」） |
| Cowork プラグイン更新（確定） | `POST /fd/addins/api/apps`（`agent-update-app`） | `WorkloadManagementList[0]` = `ProductID`/`TitleID`=`<titleId>`, `Command=UPDATEAPP`, `Version=<latestVersion>`, `AppType=LOB`, `Workload=MetaOS`, `MosOperationId`。`SendEmailToUsers=false`、割り当ては送らない（既存の公開対象・Connect を維持） |
| Agent template の「Activated for」（インスタンス作成者） | `POST /fd/addins/api/v2/agenticapps/{titleId}/allowUsers?workloads=SharedAgent&overwrite=true`（`agent-template-activate`） | `{"members":[{"id":"<Entra object id>","type":"User"\|"Group"}],"userAssignmentCategory":"SpecificUsers"\|"Everyone"}`。**`overwrite=true` は全置換**なので既存 members を含めて送る。読みは `GET /fd/addins/api/availableAgents/details/{titleId}?workload=SharedAgent&extendedProperties=AllowedUsersAndGroups` の `appDetail.allowedOnboardingUsersAndGroups` / `allowedOnboardingUsersCategory` |

```powershell
python .github/skills/admin/scripts/manage_m365_portal_api.py frontier-access `
  --payload-file frontier-plan.json
# 承認後、同じ入力に --expected-hash <APPROVED_HASH> --apply

python .github/skills/admin/scripts/manage_m365_portal_api.py agent-publish `
  --payload-file publish-plan.json
python .github/skills/admin/scripts/manage_m365_portal_api.py agent-request-approve `
  --payload-file request-approval-plan.json --workload SharedAgent
python .github/skills/admin/scripts/manage_m365_portal_api.py agent-permission-update `
  --payload-file permission-update-plan.json

# Agent template のインスタンス作成者。先に runner の readTemplateActivation(page, titleId) で現状を読み、
# 既存 members に追加分を足した全件を payload にする（overwrite=true のため）
python .github/skills/admin/scripts/manage_m365_portal_api.py agent-template-activate `
  --title-id T_<GUID> --payload-file template-activate-plan.json
```

`PermissionRequestData[]` の各要素は portal bundle の request builder と同じ
`Type` (`Scope` / `Role`)、`Action` (`Grant` / `Revoke`)、`ResourceId`、`Scope`、`AppId` を送る。
このAPIはHTTP `200`（全件成功）または`207`（項目別結果）を返す。`agentActions/approve` は利用要求の
承認であり、Entra permission のGrantではないため代用しない。

実測状況は区別する。Install/Uninstallはwrite、poll、details read-backまで成功済み。Agent template の
`allowUsers`（Activated for）は 2026-09-25 に Foundry Autopilot の template で UI 保存を捕捉し、write 後の details
読み戻しで追加したユーザーが `allowedOnboardingUsersAndGroups` に入ることを確認済み（応答に requestId は無く同期反映）。
同日、planner → hash 承認 → `build_browser_bundle.mjs` → runner `executeApprovedPlan` の経路でも write 200・
read-back 200・`readBackMembersVerified=true` を 2 回実測した（同一 members の冪等送信）。
template では「Available to」「Shared with」は適用外で、利用者が hire できるかどうかは「Activated for」だけが決める。
Cowork プラグインの新規登録
（`stageCustomApp(DEPLOY)` → `agent-publish` FINALIZEPACKAGE → `agent-allow` → `agent-lifecycle` DEPLOY）は使い捨ての検証用
プラグインで private API だけで実行し、各 `appsManagementStatus[].status=Success` まで実測済み。Cowork プラグイン更新
（`uploadCustomApp` + `agent-update-app`）は write、poll（`UpdateApp` / `Success`）、Cowork 側の Version 表示まで成功済み
（管理センターの Tools 詳細パネルの Version は反映が遅れる）。Publish/Finalizeと
Entra permission更新はportal bundleからendpoint/body/response contractを捕捉しplan/runner契約テストまで
完了しているが、成功するmutationは未実測。検証専用packageのGraph登録はcached tokenに`AppCatalog.*`
scopeがなくHTTP `403`でwrite前に停止した。既存agentを代用せず、disposable agentまたは管理者指定の
検証専用agentを用意してから実測する。この条件を満たすまでは「完全なAPI-only」と判定しない。

`READY_FOR_BROWSER_API` のplanだけを、VS Code統合ブラウザの`page`とともに
`runApprovedPlan(page, planPath, expectedHash)`へ渡す。この一括入口はplan fileのhash検証後にだけ送信する。

統合ブラウザのツール sandbox は `page` しか持たず（`import` / `require` / `URL` なし）、管理センターの CSP は
`addScriptTag` を拒否する。その場合は次の手順で同じ runner を実行する（2026-09-25 に `agent-template-activate` で実測成功）。

```powershell
# 承認済み plan を hash 検証して配信フォルダへ置き、PLAN_FILE_SHA256 を控える
node .github/skills/admin/scripts/build_browser_bundle.mjs <serve-dir> <plan.json> <PLAN_HASH>
# 配信フォルダだけを 127.0.0.1 で公開（作業後に停止する）
python -m http.server 8765 --bind 127.0.0.1 --directory <serve-dir>
```

ツール側では `page.context().newPage()` で `http://127.0.0.1:8765/` を開いて `runner.js` と `plan.json` を読み、
`crypto.subtle` で `plan.json` の SHA-256 が `PLAN_FILE_SHA256` と一致することを確かめてから
`const R = new Function(runnerSource)()` → `R.executeApprovedPlan(page, R.validatePlan(plan))` を実行する。
`page.request` は `Storage.getCookies` 未対応で失敗するので使わない。runnerは
VS Code 統合ブラウザの
同一 session GET から `ajaxsessionkey` と `x-admin*` / `x-ms-mac*` headers をメモリ内だけで継承する。
値をログや戻り値へ出さずに direct `fetch` し、deployment poll と `readBack` を実行する。
通常の `fetch` だけでは write が HTTP 400 になるため、session header 継承を省略しない。
`readBack` を再取得して
対象状態を照合する。401/403/404、schema 不一致、read-back 不一致なら停止し、フォーム操作を選択肢として提示する。

## 非公開 API の捕捉基準

公開 API がない操作は VS Code 統合ブラウザだけで調査する。Playwright MCP サーバーや単体
Playwright は使わない。画面を開く前に使用プロファイルを確認し、サインインはユーザーが直接行う。

記録してよい項目:

- 確認日時、画面 URL、操作名、portal build/version
- request の origin、path、query parameter の名前、HTTP method
- request/response JSON のフィールド名と型、HTTP status、correlation ID
- 必要な token audience と管理ロール。token 値そのものは記録しない

記録禁止:

- `Authorization`、Cookie、CSRF token、client secret、password
- UPN、氏名、テナント ID、実 GUID、応答本文中の業務データ
- 署名付き URL と preauthenticated download URL

採用条件は、同じ読み取り操作を2回実行して endpoint と schema が一致し、公開 API がないことを
Learn で確認し、秘密情報を除いた fixture で契約テストを作れること。Cookie/CSRF に依存する通信は
ログイン済み統合ブラウザ内の direct API を正常系とし、token/Cookie を外へ取り出さない。非公開 API は
`observed/private`、確認日、portal build を併記し、変更系は dry-run、影響範囲、承認ハッシュ、
read-back を必須にする。画面 click/form 操作は direct API を実行できない場合だけ使う。

## 公式資料

- [List subscribedSkus](https://learn.microsoft.com/graph/api/subscribedsku-list)
- [Assign license](https://learn.microsoft.com/graph/api/user-assignlicense)
- [List users](https://learn.microsoft.com/graph/api/user-list)
- [Create user](https://learn.microsoft.com/graph/api/user-post-users)
- [Update user](https://learn.microsoft.com/graph/api/user-update)
- [Publish teamsApp](https://learn.microsoft.com/graph/api/teamsapp-publish)
- [Update teamsApp](https://learn.microsoft.com/graph/api/teamsapp-update)