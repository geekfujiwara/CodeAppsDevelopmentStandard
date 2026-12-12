# Foundry Autopilot（Foundry ホストで agentUser を持たせる）

Foundry の**ホスト エージェント**（コンテナー）を **Autopilot** として Microsoft 365 に発行すると、
採用（hire）したインスタンスごとに **Entra の agent user アカウント**が払い出される。
自己ホスト方式と同じく、**自分のメールアドレス・予定表・OneDrive・Teams プレゼンス・組織図上の上司**を持つ。

> [foundry-hosted-bot.md](foundry-hosted-bot.md) に書かれている 401 / 502 は
> **`activityprotocol` エンドポイントを Azure Bot に直結する旧経路**の話。
> 本ファイルの Autopilot 経路はそれとは別物で、実機で成立することを確認済み。

## 1. 自己ホストとの使い分け

| 観点 | 自己ホスト（[self-hosted-agent.md](self-hosted-agent.md)） | **Foundry Autopilot**（本ファイル） |
|---|---|---|
| 実行基盤 | App Service（自分で運用） | Foundry hosted agent（コンテナーをマネージドで実行） |
| agentUser アカウント | あり | **あり**（インスタンスごと） |
| Azure Bot リソース | 自分で作る | 不要（発行時に Foundry 側が構成） |
| M365 ツール | Graph を自分で叩く | **Agent 365 の MCP サーバー**（Mail / Calendar / Teams / Word / Excel / OneDrive）を委任トークンで利用 |
| スケール・面倒 | 自分で見る | Foundry が見る |
| 前提 | Agent 365 の開発者・管理者要件 | **Microsoft 365 Frontier for Autopilot** を採用した agent user に割り当てる |
| 向き | 機能ブロック B1〜B17 をフルに作り込む | **素早く「自分のアカウントを持つ同僚」を立てる**、M365 標準ツール中心 |

AI teammate / AIチームメイト / AI チームメイトの既定は **Foundry Autopilot**。
自己ホストは、独自ランタイム等の**明示的な自己ホスト要件**に応じる別経路としてサポートする。
明示的な Agent Template / Foundry Autopilot 要求を、通常 Agent や自己ホストへ黙って代替しない。
前提不足なら停止し、不足・担当者・必要な対応を報告する。経路変更には利用者の明示的な合意が必要。

## 2. 前提（欠けていると必ず途中で失敗する）

| 前提 | 確認方法 |
|---|---|
| Frontier preview program に登録済み | M365 管理センター |
| 採用後、agent user に Microsoft 365 Frontier for Autopilot を割り当てる担当者がいる | `License Administrator` |
| 承認できる管理者がいる（`Global Administrator` または `AI Administrator`） | 事前確認の質問 5 |
| 開発者に Foundry account scope の `Foundry Owner` | Foundry portal / Azure IAM |
| quota を確認するなら subscription scope の `Cognitive Services Usages Reader` | Azure IAM |
| Foundry account 外の ACR へビルド・push する権限 | ACR scope の `Container Registry Tasks Contributor` + `Container Registry Repository Writer` |
| Foundry アカウントが hosted agents 対応リージョンにある | [Learn: hosted agent quickstart](https://learn.microsoft.com/azure/foundry/agents/quickstarts/quickstart-hosted-agent) |

Docker は**不要**。イメージは ACR Tasks（`az acr build`）でクラウド ビルドする。

前提が不足または未確認のまま発行しない。`--check` が成功しても、プレビュー参加・ライセンス・
管理者承認など UI / 担当者による確認が必要な前提を満たしたことにはならない。
確認できなければ停止し、通常 Agent のデプロイや自己ホストで成功扱いにしない。

Global Administrator / AI Administrator は Azure RBAC の `Owner`、`Foundry Owner`、`Foundry User`
を自動では付与しない。既存モデルだけを使う開発者は `Foundry User`、モデルのデプロイ・Agent 公開も
行う開発者は account scope の `Foundry Owner`（または `Foundry Account Owner` + `Foundry User`）を使う。
Foundry ロールは改名移行中なので、スクリプトは新名称でロール定義を探し、
見つからない場合に旧名称へフォールバックする。

| 新名称 | 旧名称 |
|---|---|
| Foundry User | Azure AI User |
| Foundry Owner | Azure AI Owner |
| Foundry Account Owner | Azure AI Account Owner |
| Foundry Project Manager | Azure AI Project Manager |

## 3. 経路の全体像

```
Foundry project
  └─ agent version（kind=hosted, digital_worker_type=m365）   ← 3-1
       └─ agent_endpoint に BotServiceRbac を PATCH           ← 3-2
            └─ POST microsoft365/publish（publishAsAutopilot） ← 3-3
                 └─ M365 管理センターで承認                    ← 3-4
                      └─ Teams で hire → agentUser が誕生      ← 3-5
```

3-1〜3-3 は [`scripts/publish_foundry_autopilot.py`](../scripts/publish_foundry_autopilot.py) が行う。
管理センターでの承認と Teams での採用は UI 操作（下記 §6）。

**Autopilot の発行には `publish_foundry_autopilot.py` を必ず使う。**
汎用 `scripts/deploy.py` や SDK `agents.create_version` の実行だけでは M365 Agent template の発行にならない。
作成・発行する **同じ agent version** の `digital_worker_type=m365` と `blueprint.client_id` を記録し、
下記 publish のテンプレート指定と突き合わせる。

### 3-1. agent version を作る

旧経路との違いはこの 3 点。**どれか 1 つ欠けると agentUser にならない。**

| 要素 | 値 |
|---|---|
| リクエスト ヘッダー | `Foundry-Features: DigitalWorker=V1Preview` |
| ボディ | `"digital_worker_type": "m365"` |
| ボディ | `agent_endpoint.protocol_configuration.activity.enable_m365_public_endpoint = true` |

```http
POST {FOUNDRY_PROJECT_ENDPOINT}/agents/{AGENT_NAME}/versions?api-version={FOUNDRY_API_VERSION}
Foundry-Features: DigitalWorker=V1Preview

{
  "definition": {
    "kind": "hosted",
    "image": "{ACR_LOGIN_SERVER}/{IMAGE_NAME}:{IMAGE_TAG}",
    "cpu": "2", "memory": "4Gi",
    "container_protocol_versions": [{ "protocol": "activity_protocol", "version": "2.0.0" }],
    "environment_variables": { "ModelDeployment": "{AZURE_OPENAI_DEPLOYMENT}", "...": "..." }
  },
  "agent_endpoint": {
    "protocols": ["activity"],
    "protocol_configuration": { "activity": { "enable_m365_public_endpoint": true } }
  },
  "digital_worker_type": "m365"
}
```

応答の `status` が `active` になるまでポーリングする（通常 30 秒以内）。
`activity_protocol` の版はコンテナの受け口に合わせる（`/activity/messages` なら `2.0.0`、`/api/messages` なら `v1`。
食い違うと全チャットが 404 → [troubleshooting.md](troubleshooting.md) #93）。スクリプトは自動で判定する。
併せて返る値を控える。

| 応答フィールド | 用途 |
|---|---|
| `instance_identity.client_id` | この principal に **Foundry User** ロールを与える（3-2 の前に必須） |
| `blueprint.client_id` | **この同じ version** の値を publish の `agenticUserTemplate.AgentIdentityBlueprintId` に設定し、管理センターの承認要求と突き合わせる |
| `blueprint_reference.blueprint_id` | 同上 |

### 3-2. `BotServiceRbac` を PATCH する

`agent_endpoint` に認可スキームを追加する。これが無いと Teams から無反応になる。

```http
PATCH {FOUNDRY_PROJECT_ENDPOINT}/agents/{AGENT_NAME}?api-version={FOUNDRY_API_VERSION}
Foundry-Features: DigitalWorker=V1Preview

{ "agent_endpoint": {
    "protocols": ["activity"],
    "protocol_configuration": { "activity": { "enable_m365_public_endpoint": true } },
    "authorization_schemes": [{ "type": "BotServiceRbac" }] } }
```

### 3-3. Autopilot として M365 に発行する

```http
POST {FOUNDRY_PROJECT_ENDPOINT}/agents/{AGENT_NAME}/microsoft365/publish?api-version={FOUNDRY_API_VERSION}

{
  "agentDisplayName": "{AGENT_DISPLAY_NAME}",
  "publishAsAutopilot": true,
  "publishScope": "Tenant",
  "appVersion": "1.0.0",
  "canRespondWithoutMention": true,
  "accessBoundaries": [
    "read.1on1.developers", "write.1on1.developers",
    "read.group.developers", "write.group.developers"
  ],
  "shortDescription": "...", "fullDescription": "...",
  "developerName": "...", "developerWebsiteUrl": "...",
  "privacyUrl": "...", "termsOfUseUrl": "...",
  "optionalPermissionScopes": [ { "resourceAppId": "...", "scopes": ["..."] } ],
  "useAgenticUserTemplate": true,
  "agenticUserTemplate": {
    "Id": "digitalWorkerTemplate", "File": "agenticUserTemplateManifest.json",
    "SchemaVersion": "0.1.0-preview",
    "AgentIdentityBlueprintId": "<3-1 の応答の blueprint.client_id>",
    "CommunicationProtocol": "activityProtocol"
  }
}
```

`digital_worker_type=m365` で作った **同じ agent version** に対して、
`publishAsAutopilot: true` と **`useAgenticUserTemplate: true` / `agenticUserTemplate`** が
**agentUser を持つ「デジタルな同僚」（Agent template）**にする指定。
`agenticUserTemplate.AgentIdentityBlueprintId` は **その version の応答の `blueprint.client_id` と一致必須**。
別 version・別エージェント・Bot / Teams app の ID を流用せず、一致を確認できなければ発行を止める。
後者が無いと発行は 200 になるのに Agent template にならず、採用できない（→ [troubleshooting.md](troubleshooting.md) #91）。
> **`accessBoundaries` は実質必須**。省くと publish 自体は 200 を返すのに、Teams から話しかけても
> 無応答になり、コンテナー ログに
> `Autopilot activity authorization currently supports only access boundaries ending with '.developers'`
> が出る。公式クイックスタートの `publish-digital-worker.ps1` はこの項目を送っていないので、
> そのまま使うと必ず踏む（→ [troubleshooting.md](troubleshooting.md) #74）。

応答の `teamsAppId` / `titleId` を控える。成功しても**まだ誰も使えない**（承認待ち）。
**HTTP 200 / 通常 Registry 行 / Teams app ID だけでは Agent template の成立や完了を証明しない。**
§6 の Requests の **Type = Agent template** と、承認後の **Agents for your team** からの hire を
手動で確認するまで未完了として扱う。

### 3-4. インスタンス ID のサービス プリンシパルを有効化する

エージェント インスタンスごとに作られる `AgentIdentity` の SP は **`accountEnabled=false` で作成される**。
そのままだと初回ターンのトークン取得が `AADSTS7000112: ... is disabled` で落ちる
（→ [troubleshooting.md](troubleshooting.md) #75）。
[publish_foundry_autopilot.py](../scripts/publish_foundry_autopilot.py) は発行の一部として
`PATCH /beta/servicePrincipals/{id} {"accountEnabled": true}` を自動で行う。

## 4. `optionalPermissionScopes` に何を書くか

Agent 365 の MCP サーバーは**単一の resource app**（`ea9ffc3e-8a23-4a7d-836d-234d7c7565c1`。
全テナント共通の第一者アプリ）配下のスコープとして要求する。

| スコープ | 用途 |
|---|---|
| `McpServers.Mail.All` | メールの読み書き・送信 |
| `McpServers.Calendar.All` | 予定表 |
| `McpServers.Teams.All` | Teams チャット / チャネルへの投稿 |
| `McpServers.OneDriveSharepoint.All` | ファイル |
| `McpServers.Word.All` / `McpServers.Excel.All` | 文書・ブックの操作 |

> **全テナント共通ではない resource app を書くと発行が 400 で落ちる。**
> 例: Azure DevOps MCP（`2a72489c-aab2-4b65-b93a-a91edccf33b8`）は ADO を使っていない
> テナントには servicePrincipal が無く、`dependency_error: Resource app '...' does not exist in the tenant`
> になる。`publish_foundry_autopilot.py` は送信前に Graph の `servicePrincipals` を引いて
> **存在しない resourceAppId を検出して除外**する（[troubleshooting.md](troubleshooting.md) #72）。

## 5. スクリプトで実行する

画像生成（B17）を使うなら、**発行より前に**画像モデルのデプロイメントを作る。
コンテナは `IMAGE_MODEL_DEPLOYMENT` を見てツールを登録するかどうかを決めるので、
後から作っても既存のバージョンには効かない（作り直しになる）。

```powershell
# 画像生成を使うときだけ。.env の IMAGE_MODEL_DEPLOYMENT と同じ名前で作られる
python .github/skills/foundry-autopilot/scripts/provision_image_model.py --execute
```

```powershell
# 前提だけ確認（Azure リソースも M365 も変更しない）
python .github/skills/foundry-autopilot/scripts/publish_foundry_autopilot.py --check

# agent version 作成 → ロール付与 → BotServiceRbac PATCH → Autopilot 発行
python .github/skills/foundry-autopilot/scripts/publish_foundry_autopilot.py --execute

# 送信するボディだけ見たい（既定は dry-run）
python .github/skills/foundry-autopilot/scripts/publish_foundry_autopilot.py
```

**`--container-only` は既存の検証済み Agent template のコード更新専用。**
Requests の Type と Agents for your team からの hire を確認済みのテンプレートだけが対象で、
初回発行・テンプレート未確認・通常 Agent しか無い状態の修復には使わない。
実行時には `--confirm-existing-template` の明示指定も必要。これは管理画面での確認済み宣言であり、
スクリプトが Type を自動検証したことにはならない。既存 version が無い場合も変更前に停止する。
生成される `deploy.ps1` の既定動作は完全な Autopilot 発行であり、コードだけの更新は
`-ContainerOnly -ConfirmExistingTemplate` を明示する。
これらは §3 の完全な発行（`digital_worker_type=m365` と同じ version の blueprint による
テンプレート publish）および §6 の UI 確認が必要。

`--check` は `IMAGE_MODEL_DEPLOYMENT` が指すデプロイメントの実在と
`provisioningState` まで見る。無ければ発行を止める。ここで止めないと、
発行は成功したのに Teams で「画像は作れません」と返るだけの状態になり、
原因がログにも出ない（→ [troubleshooting.md](troubleshooting.md) #78）。

`--execute` は `IMAGE_MODEL_DEPLOYMENT` がある場合、
コンテナの環境変数へ渡したうえで、インスタンス ID に `Foundry User` を
**プロジェクトとアカウントの両方**へ付与する。画像 API はアカウントが提供しているため、
プロジェクト スコープだけでは 401 になる。

必要な値は [.env.example](.env.example) の `=== Foundry Autopilot ===` 節を参照。

## 6. 承認と採用（UI 操作）

1. **承認と公開**: M365 管理センター → **エージェント** → **すべてのエージェント** → **Requests**
   （`https://admin.cloud.microsoft/#/agents/all/requested`）。対象は表示名の行で、
   **Type = Agent template** を手動で確認する。
   「This agent template has 0 instances」・状態 `Pending activate`・Request type `Publish` も確認する
   （**Request type = Publish と Type = Agent template は別項目**）。
   通常 Agent しか無い・Type が違う・確認できない場合は停止し、発行契約を調べる。
   `--container-only` で修復したり、その通常行を公開して代替したりしない。
   行を開いて **Publish** ウィザードを進める（検証済 2026-09-25）。

   | 画面 | 操作 |
   |---|---|
   | Publish to users | ホスト（Copilot / Teams）と公開対象を確認。**Activate**（誰が採用できるか）は `All users` か対象のユーザー / グループ |
   | Apply template | ポリシー テンプレートを選ぶ（既定の Microsoft ポリシーでよい） |
   | Accept permissions | §4 の MCP スコープを確認して **Grant admin consent** |
   | Review and finish | **Publish** |

   - 実行ロール: `Global Administrator` または `AI Administrator`。テナント全体に効く操作なので、
     公開対象と同意の範囲は事前確認の質問 5 の担当者に確認してから進める。
   - 統合ブラウザーで操作するときは、最初に AskUserQuestion で使う Edge プロファイルを確認する。
     背面のタブのままではクリックが届かないので、画面を前面に出してから操作する。
   - **補助的な読み戻し**: 管理センターのセッションで `GET /fd/addins/api/agents` を読み、`titleId` が発行応答と同じ行が
     `isDigitalWorker=true`・`isActivated=true`・`publishedStatus=Active`・`allowedUsersCategory`（`Everyone` など）に
     なっていることを確認する。**これだけで完了にせず、Requests の Type の手動確認と下記 hire を必須にする。**
     未確認の read-back API を推測・新設して代用しない。後から公開対象だけ変えるときは §6-1 の API。
   - **Registry には同じエージェントが 2 行並ぶ。** 表示名の行（Agent template）と、Foundry が自動で登録する
     `AGENT_NAME` の行（通常のエージェント、Not shared）。後者は template の裏にある Foundry エージェントそのものなので
     **Foundry のエージェントを削除してはいけない**（template も止まる）。**Block もしない**。この行はコンテナが使う
     エージェント ID そのもので、Block すると ID が無効になりトークンが取れなくなる（→ [troubleshooting.md](troubleshooting.md) #92）。
     Not shared のままなら利用者には見えない。
2. **採用（hire）**: Teams → **アプリ** → **Agents for your team** → 対象 → **インスタンスを作成**。
   名前（32 文字以内）・エイリアス・ドメイン・**上司（manager）**を指定する。
   数分で agent user アカウントが払い出され、本人から DM が届く。組織図にも並ぶ。
   - 名前・エイリアス・上司は先に AskUserQuestion で確かめる（既定: `AGENT_DISPLAY_NAME`・その小文字・発行した本人）。
   - **採用はユーザーが Teams デスクトップで行う。** 統合ブラウザーでは Teams web が
     「Classic Teams is no longer available」になり、Microsoft 365 Copilot web もサインインで止まるため自動化できない。
   - 払い出しの確認は Graph の `$search="displayName:<名前>"`（`ConsistencyLevel: eventual`）で `users` に
     agent user が現れるかを見る。以降の Step（スコープ付与・写真）はその UPN で進める。
   - **完了証跡**として Requests の Type、承認結果、Agents for your team からの hire と agent user の払い出しを記録する。
     UI を確認できない／採用を実施できないなら「承認待ち／採用待ち」と報告し、完了とは言わない。
     登録までの依頼では Type 確認後も「登録済み・採用未確認」と範囲を限定する。
3. **ライセンス割り当て**: 払い出された agent user に、Microsoft 365 管理センターまたは Entra 管理センターから
   **Microsoft 365 Frontier for Autopilot** を割り当てる。割り当て先は agent user（人間の管理者や sponsor ではない）。
   `Agent 365` SKU の空席は確認・割り当てしない。実行担当は `License Administrator` とし、
   割り当て完了を確認してから次の採用後設定へ進む。
4. **採用後の設定**（インスタンスごと。作り直したらやり直す）。1 本のスクリプトで全部行う。

   ```powershell
   $s = ".github/skills/foundry-autopilot/scripts"
   python $s/setup_autopilot_instance.py --env <チームメイトの .env> `
     --hired-user-id <autopilot-approval.json の hiredUserId>              # 計画だけ表示
   python $s/setup_autopilot_instance.py --env <チームメイトの .env> `
     --hired-user-id <autopilot-approval.json の hiredUserId> --execute
   # Teams で 1 通話しかけてから、不変条件 → 振る舞い（振る舞いは行を積んでから tick で起こす。#96）
   python $s/run_regression_tests.py --target <チームメイト> --env <チームメイトの .env> --check
   python $s/run_regression_tests.py --target <チームメイト> --env <チームメイトの .env> --execute   # 別ターミナル
   python $s/provision_schedule_trigger.py --env <チームメイトの .env> --tick-now
   ```

   `setup_autopilot_instance.py` は採用された agent user を Graph で探し、`.env` に `AGENTIC_USER_ID` / `AGENT_UPN` /
   `AGENT_INSTANCE_APP_ID` を書いてから、次を順に流す（どれも冪等）。

   | 手順 | スクリプト | 無いと |
   |---|---|---|
   | 委任スコープ（Graph: `User.Read Chat.Read ChatMessage.Send Files.Read.All Files.ReadWrite` / Dataverse: `mcp.tools user_impersonation`） | `grant_agent_graph_scopes.py` | リアクションが付かない・貼り付け画像が読めない・Dataverse MCP が 401 |
   | 評価Hubの9テーブル、列、master行 | `setup_evaluation_dataverse.py` | 後続のDataverse privilegeを作れず、Feedback schemaも無い |
   | agent user を Dataverse へ、MCP クライアント登録、ロール | `connect_agent_dataverse.py` | Dataverse の検索が使えない |
   | コンテナの ID に評価ハブのアプリケーション ユーザー | `setup_agent_dataverse_user.py` | 会話ターン・スキル・回帰テストがハブに届かない |
   | 顔写真（`assets/profile.png`） | `set_agent_user_photo.py` | 既定のアイコンのまま |

   - Dataverse のロールは既定で読み取り専用（`DATAVERSE_READ_PREFIX`、既定は `PUBLISHER_PREFIX`）。所有者が広い権限を決めたときだけ
     `.env` に `DATAVERSE_EXISTING_ROLE=System Customizer` のように既存ロールを書く。
   - `ChatMessage.Send` は Teams のリアクション（`REACTIONS_ENABLED=true`、既定で有効）に使う。届いた時点で 👀、
     内容に応じて `react_to_message` で 👍 / ❤️ / 🎉 などを 1 つ付ける。Graph の `chatMessage: setReaction` は委任のみなので
     agent user として付く。スコープが無いと付かないだけで、返事は届く（ログに `No Graph token for reactions`）。
   - 会話ターンは `eval_turns.py` が毎ターン評価ハブの `<prefix>_evalturns` へ書く（#98）。回帰テストの
     「評価Hub: 会話ターンが届いている」は、会話が 1 件でもあるのに行が 0 件なら FAIL にする。
4. **確認**: Teams で会話 → 払い出されたメールアドレス宛にメール送信 → 返信が来ることを見る。
   最初の 1 通だけ `BotServiceRbac ... objectId ab3be6b7-...` が出ることがあるが、Teams の第一者サービス由来で対処不要（#94）。

### 6-1. 利用者を追加する（API）

別のユーザーが Teams から Autopilot を使えるようにするには **2 つとも**必要。

| 要素 | 理由 | 方法 |
|---|---|---|
| template の「Activated for」に追加 | 追加されていないと Teams の **Agents for your team** からインスタンスを作れない。template では「Available to」「Shared with」は適用外 | admin の `agent-template-activate`（`POST /fd/addins/api/v2/agenticapps/{titleId}/allowUsers?overwrite=true`。全置換なので既存 members を含める）→ [m365-tenant-api.md](../../admin/references/m365-tenant-api.md) |
| Foundry プロジェクトに `Foundry User` | `.developers` 境界の判定。無いと話しかけても無応答（troubleshooting #74） | `az role assignment create --role "Foundry User" --scope <project>` |

`titleId`（`T_<GUID>`）は管理センターの詳細 URL `agentdetails/T_...` または `GET /fd/addins/api/agents` から取る。

### 6-1. 利用者を追加する（API）

別のユーザーが Teams から Autopilot を使えるようにするには **2 つとも**必要。

| 要素 | 理由 | 方法 |
|---|---|---|
| template の「Activated for」に追加 | 追加されていないと Teams の **Agents for your team** からインスタンスを作れない。template では「Available to」「Shared with」は適用外 | admin の `agent-template-activate`（`POST /fd/addins/api/v2/agenticapps/{titleId}/allowUsers?overwrite=true`。全置換なので既存 members を含める）→ [m365-tenant-api.md](../../admin/references/m365-tenant-api.md) |
| Foundry プロジェクトに `Foundry User` | `.developers` 境界の判定。無いと話しかけても無応答（troubleshooting #74） | `az role assignment create --role "Foundry User" --scope <project>` |

`titleId`（`T_<GUID>`）は管理センターの詳細 URL `agentdetails/T_...` または `GET /fd/addins/api/agents` から取る。

## 7. 再発行（バージョンを上げる）

同じ `appVersion` で `microsoft365/publish` を再送すると
`UserError: version already exists` になる。イメージを差し替えたら
**新しい agent version を作ってから発行する**（`appVersion` も上げる）。

## 8. 頭脳を GitHub Copilot SDK に差し替える（任意）

公式サンプルの中身は **Foundry Responses API を 1 回呼ぶだけ**で、複数手順の作業は苦手。
**GitHub Copilot SDK**（`github-copilot-sdk`。Copilot CLI と同じランタイムをライブラリとして使う）を
頭脳に据えると、計画立案・多段 MCP / custom tool 呼び出し・コンテキスト圧縮が入る。
ローカル shell / edit / write は公開せず、コード実行は隔離された Toolbox / MCP へ任せる。
モデルは BYOK プロバイダーとして**同じ Foundry デプロイ**を向くので、別枠のモデル費用は増えない。

```python
from copilot import CopilotClient, PermissionHandler, ProviderConfig

session = await client.create_session(
    session_id=session_id,
    provider=ProviderConfig(
        type="azure", base_url=FOUNDRY_PROJECT_ENDPOINT,
        wire_api="responses", bearer_token=<https://ai.azure.com/.default のトークン>,
    ),  # Anthropic は type="anthropic"、Foundry の /anthropic endpoint と同じ bearer_token
    model=<ModelDeployment>,
    mcp_servers={ "mcp_MailServer": {
        "type": "http", "url": "...",
        "headers": {"Authorization": f"Bearer {委任トークン}"} } },
    available_tools=["builtin:skill", "builtin:task_complete", "mcp:*", "custom:my_tool"],
    system_message={"mode": "customize", "content": instructions},
    on_permission_request=PermissionHandler.approve_all,
)
```

Anthropic provider は Messages API を使うため `wire_api` は指定しない。Foundry endpoint は
`https://<resource>.services.ai.azure.com/anthropic`。Copilot SDK の `bearer_token` で短期 Entra ID
トークンを渡せる。`EVAL_JUDGE_DEPLOYMENT` は OpenAI Responses API を使う評価用デプロイとして別途設定する。

| 論点 | やること |
|---|---|
| Agent 365 の MCP | Responses API の `{"type":"mcp", server_url, headers}` を `{"type":"http", url, headers}` に読み替えて `mcp_servers` に渡す。委任トークンはそのまま使えるので**ユーザーの権限のまま**動く |
| トークンの失効 | 委任トークンは 1 時間程度で切れる。**セッションはトークンごと**にキャッシュし、変わったら作り直す（古いセッションは失効トークンを使い続ける） |
| ホスト保護 | `builtin:*` を使わず、shell / edit / write は公開しない。`customize` は SDK の安全セクションを保持する |
| 同時実行 | SDK のセッションは 1 ターンずつ。Teams / M365 Copilot は activity をまとめて投げてくるので、**ターンを直列化**しないと idle 待ちでデッドロックする |
| ランタイム | `CopilotClient.start()` が初回に GitHub Releases からランタイムを取りに行く。**Dockerfile でビルド時に取得**しておく（下記） |

```dockerfile
ENV COPILOT_CLI_EXTRACT_DIR=/opt/copilot-runtime
RUN python -m copilot download-runtime
```

> **コンテナーの環境変数名に `AGENT_` / `FOUNDRY_` の接頭辞は使えない。**
> プラットフォーム予約で、agent version の作成が `invalid_payload` で 400 になる
> （[troubleshooting.md](troubleshooting.md) #73）。切り替えフラグの名前もこれを避ける。

**既存の検証済み Agent template のコード差し替えだけ**なら、
`publish_foundry_autopilot.py --execute --container-only --confirm-existing-template --recycle-sessions --env <.env>` を使える。
`agent_endpoint.version_selector` は既定で `@latest` に流すが、既存チャットのセッションは
作成時の version に固定されるため作り直す（troubleshooting.md #83）。
初回発行や通常 Agent の修復は version 作成だけで済ませず、§3 の完全な発行と §6 の UI 検証を行う。

## 9. scaffold で一気に用意する（`hosting: "foundry-autopilot"`）

初回の標準入口は [run_first_stage.py](../scripts/run_first_stage.py)。
最小の質問から発行・採用後設定・Teams API 会話と Hub ログの受入まで進める。
scaffold 単体を呼んだ場合も、第1段階の Python ランナー・回答 JSON・受入ケースを生成する。
実行契約と承認後の再開は [first-stage.md](first-stage.md) を参照する。

§8 の差し替えを手で行う必要はない。`decisions.json` に `"hosting": "foundry-autopilot"` を入れると
[scaffold_ai_teammate.py](../scripts/scaffold_ai_teammate.py) が次を順に行う。

1. [fetch_autopilot_quickstart.py](../scripts/fetch_autopilot_quickstart.py) が Microsoft 公式の
   クイックスタートを**フォークせずに**取得する
2. [`templates/foundry-autopilot/`](../templates/foundry-autopilot/) のオーバーレイを重ねる
3. `requirements.txt` に `github-copilot-sdk`、`Dockerfile` にランタイムの事前取得を追記する
4. Agent Skills をコンテナーに入る場所（`src/<パッケージ>/skills/`）へ導入する
5. `regression/suite.json` を機能ブロックで絞って書き出す

**上流のファイルで置き換えるのは `main.py` だけ**である。
`create_and_run_host()` に渡すクラスを差し替える 1 行の違いなので、
上流が更新されたら `fetch_autopilot_quickstart.py --force` を流し直せば追随できる。
`agent.py` に アンカーを打って書き換える方式は採らない——上流が 1 行変わるたびに壊れるからである。

**例外は `host_agent_server.py` の 1 箇所だけ**。上流は毎ターンの冒頭に英語固定の
`"Working on your request..."` を送る。日本語で話しかけた相手に英語で返り、しかも
何をしようとしているのかが分からないので、ここだけは差し替える。
書き換えは**オプションの `acknowledge()` フックを呼ぶ形**にとどめ、フックを持たない
エージェントでもそのまま動くようにしてある（→ [progress-updates.md](progress-updates.md) §7）。
アンカーが見つからなければ scaffold は警告を出すだけで止まらない。

| オーバーレイ | 役割 |
|---|---|
| `teammate_agent.py` | `AgentInterface` の実装。MCP の組み立て・委任トークン・頭脳の呼び出し・`acknowledge()` |
| `copilot_brain.py` | Copilot SDK セッション（スキル・カスタム ツール・進捗通知・トークン失効での作り直し） |
| `skill_sync.py` | 同梱スキルを評価ハブの `<prefix>_skill` へ同期（→ [cowork-skills.md](cowork-skills.md)） |
| `test_worker.py` | 評価ハブのキューから回帰テストを実行（→ [regression-tests.md](regression-tests.md)） |
| `image_tools.py` | 画像生成（B17）。生成した画像を会話へ直接投稿する（→ [image-generation.md](image-generation.md)） |
| `file_delivery.py` | `deliver_file` ツール（B14）。成果物を自分の OneDrive に保存し、組織内または指定ユーザー限定リンクを返す |
| `attachment_tools.py` | 添付読み取り（`read_attached_file`: `.md`/`.svg`/Office 等）と同僚への Teams 送信・添付受け渡し（`send_colleague_teams_message`: 既存 1対1 再利用＋`scope="users"` 限定リンク） |
| `owner_sharing.py` / `team_access.py` | 直属チーム判定と、チーム外利用者からの持ち主承認付き資料共有（Invocations 共有 State Store 連携） |
| `incoming_files.py` | 添付の受け取り（B16）。貼り付け画像とクリップのファイルを Graph で取得（→ troubleshooting.md #84） |
| `outbound_formatting.py` | Teams 向け Markdown 正規化と、依頼者が参加していない 1対1 チャット URL の自動除去 |
| `untrusted_content.py` | ツール結果のフェンスと実害操作のガード（→ [prompt-injection.md](prompt-injection.md)） |

`hosting: "foundry-autopilot"` は **`runtime` を `copilot-sdk` に固定する**。
`agents-sdk` を明示すると scaffold はエラーで止まる。意図しない頭脳で動くエージェントが
黙って出来上がるより、そこで止めたほうがよい。

## 10. 評価と回帰テスト

hosted agent は `kind=hosted` なので、Foundry の**継続評価ルールは使えない**
（→ [troubleshooting.md](troubleshooting.md) #76）。トレースを対象にした日次のスケジュール評価に
切り替えれば、同じように Monitor / Evaluations にスコアが出る。

```powershell
# publish_foundry_autopilot.py が scheduled Evaluations を自動構成する。ここでは read-back だけ行う
python scripts/setup_foundry_evaluation.py --check --mode scheduled
python scripts/run_regression_tests.py --execute
```

詳細は [foundry-evaluation.md](foundry-evaluation.md) と
[regression-tests.md](regression-tests.md)。

## 11. 参考

- Learn: `azure/foundry/agents/concepts/autopilot-overview`
- Learn: `azure/foundry/agents/concepts/agent-365-integration`
- Learn: `azure/foundry/agents/how-to/agent-365`（Quickstart: Build your first autopilot）
- サンプル: `microsoft-foundry/foundry-samples` → `samples/python/foundry-autopilot-agent`
