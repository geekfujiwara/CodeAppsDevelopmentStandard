# Code Apps × Microsoft Foundry Prompt Agent — Entra ID 標準経路

> **既定経路**。API の Public 公開が組織ポリシーで禁止されていなければ、HTTPS で到達可能な App Service API を Entra ID 委任 OAuth と利用者認可で保護する。App Service は Managed Identity で Foundry を呼ぶ。Public 公開は匿名アクセスを意味しない。
> **新規構築は API とコネクタ専用アプリ登録を最初から分け、Entra v2 の認可コードと本人同意で接続する。**
> OBO（同意の省略）や既存接続の修復を前提にしない。Power Apps Player からの新規接続 E2E は未検証のため、実稼働前に下記の受け入れゲートを通す。

```text
Power Apps Player / Code App
    → SDK 生成アクション → カスタム コネクタ（利用者の Entra 委任 OAuth）
    → App Service の中継 API（HTTPS、アクセストークンと利用者権限の検証）
    → Foundry Prompt Agent（App Service の Managed Identity + Azure RBAC）
```

## Step 1: 適用範囲を確認する

- **対象 Power Platform tenant と Azure subscription を先に解決する**。
  同じ業務環境では `TENANT_ID` と Azure subscription の `tenantId` を一致させるのを既定とし、
  cross-tenant は明示承認した別設計に限定する。具体的な cache-first / default Edge / subscription ID
  の決め方は [同一テナント Azure target と App Service 配備](azure-target-and-deploy.md)を使う。
- 既に利用者が閲覧できる入力だけで提案・要約などの単発 JSON 応答を生成する場合に検討する。
  標準の Prompt Agent が対象。Hosted Agent、M365 / Teams 公開、Agent Template / Autopilot は別経路。
- API の Public 公開と App Service → Foundry の公開エンドポイント送信が組織ポリシー・データ分類で許可されるなら、
  **Entra ID 認証・認可で保護した Public API を既定経路**として選ぶ。まずこの最小構成を提案し、ネットワーク要件がないのに
  Private Link / VNet を追加して複雑性や運用負荷を増やさない。Public endpoint は認証なしで公開せず、未認証アクセスを拒否する。
- 既定経路より強いセキュリティやネットワーク制御が求められる場合は、要件・費用・運用負荷を説明したうえで、
  次の選択肢を**追加オプションとして提案**する。必要なものだけを選び、全てを一律に追加しない。

  | オプション | 強化内容 / 適用条件 |
  |---|---|
  | 入口の IP 制限 | 安定して特定できる呼び出し元の送信元に限定できる場合に App Service のアクセス制限を追加する。Power Platform コネクタの送信元 IP 範囲と変更・リージョン要件を確認できない場合は採用しない。 |
  | WAF / Front Door 等 | 公開入口で WAF・エッジ防御が必要な場合に追加する。コネクタからの経路、オリジン保護、認証の継続を実際の経路で検証する。 |
  | Private Link / VNet | Public API または依存先の非公開化がポリシー・データ分類で必須の場合に選ぶ。App Service と Foundry の受信/送信、VNet 統合、Private DNS、Power Platform コネクタからの到達性を個別に設計する。 |
  | API Management | 複数 API の一元的な認可ポリシー、クォータ、レート制限、監査が必要な場合に API gateway として追加する。 |

  Private Link を選ぶ場合は [ネットワーク設計](secure-website.md)と
  [App Service の受信/送信の違い][app-service-network]を参照し、Private Endpoint だけで全経路が閉じると仮定しない。
- コネクタと接続参照は Code App と同じソリューションに置く。Player 検証には、利用条件を満たす
  ライセンスまたは課金設定と、意図した利用者のアプリ・接続へのアクセスを用意する
  （[Code Apps の要件][code-apps-licensing]）。未充足でも開発・ビルド・push を妨げない。

## Step 2: Prompt Agent と推論用の ID を分ける

1. 対象プロジェクトで、承認済みのモデル デプロイ、バージョン、SKU/リージョン、データ所在地の条件を確認する。
   指定モデルが使えなければ明示し、無断で差し替えない。新規のエージェント定義と実行は
   [Prompt Agent のクイックスタート][prompt-agent]に従い、バージョン付き定義と Responses API を使う。
   既存の Classic の threads/runs は[移行ガイド][migrate]を参照し、新規構成へ引き継がない。
   プレビュー、対象リージョン、モデル・機能の条件を満たすなら Copilot Harness を最初に評価する。
   新規の Agent 専用エンドポイントで、合成入力の `status=completed`、意図したモデル、JSON の結果と応答 ID を
   確認してから接続工程へ進む。詳細は [Agent 開発・連携の教訓](../../code-apps/references/integration-lessons.md)を参照する。
2. App Service のシステム割り当て Managed Identity から Foundry を呼ぶ。
   実際に使うプロジェクト API / エージェント エンドポイントに必要な[データプレーン権限][foundry-rbac]を
   最小スコープで付与し読み戻す。エージェント エンドポイントへの呼び出しのみなら `Foundry Agent Consumer` を検討する。
   構築用の資格情報・ロールと分け、実行時は `ManagedIdentityCredential` を使う。Foundry の API キーや
   利用者の受信トークンを Foundry への認証に使わない。

## Step 3: Entra の API と OAuth クライアントを分けて中継 API を作る

- 承認済みの Entra アプリ登録を **2 件**用意する。API の登録は単一テナント、Application ID URI は
  `api://<BROKER_API_APP_ID>`、`api.requestedAccessTokenVersion` は `2`、専用の委任スコープを有効化する。
  コネクタの登録は別の単一テナント confidential client とし、作成時は不要な権限や SPA / public client を設定しない。
  下のコマンドが対象 API 向けの委任権限だけを設定・読み戻しし、専用シークレットを Git 除外のファイルへ保存する。
  既存の異なる権限上書き・Graph 権限追加・OBO 事前承認・テナント全体への同意は行わない。
  組織が本人同意を許可しない場合は、最初の接続の前に対象アプリのスコープだけの同意を管理者へ依頼する。

  ```powershell
  python .\.github\skills\mcp-server\scripts\configure_connector_oauth.py `
    --audience <FOUNDRY_BROKER_RESOURCE_URI> --scope <FOUNDRY_BROKER_SCOPE> `
    --connector-client-id <FOUNDRY_BROKER_CLIENT_ID> --secret-out .\.secrets\foundry-connector.json
  ```

- ステートレスな HTTPS API を用意する。この構成のために Functions のデプロイ用ストレージや VNet を追加しない。
  プランはサポートリージョン、負荷、予算に合わせて選び、固定しない。`.env` / App Service 設定の例は
  [`.env.example`](.env.example)を参照。コネクタ認証用シークレットはアプリのビルドや API の公開応答に含めない。
- 状態確認用の `GET /healthz`（`200`、内部設定は返さない）と、保護された推論用の `POST /api/suggestions` などを分ける。
  対象テナントのアクセストークンの署名、issuer、有効期限、対象 API の audience、`tid`、委任 `scp`、
  利用者 `oid`、許可された OAuth クライアント、利用者のアクセス範囲を検証する。
  この新規経路では `ver=2.0` とし、`aud` は **API のアプリケーション ID（GUID）**、`azp` は **専用クライアント ID**、
  `scp` は対象 API の**委任スコープ名**を照合する。トークン取得に使う `api://…/<scope>` と `aud` を混同しない。
  [App Service の Entra 認証][app-service-auth]を使う場合も業務上の認可は API 側で行う。
  受信トークンの形式と許可条件は実コネクタの経路で確かめる。対象 API としての委任が確認できなければ
  OAuth 設定を見直す。Graph 用トークンや `User.Read` 単独を API の許可条件にしない（[クレーム検証][claims]）。
- 利用者が生成を依頼した時だけ、必要最小限のコンテキストを送る。入力件数とサイズを制限し、参照データは
  命令ではなくデータとして分離する。最初の Agent には業務書き込み用のツール・権限を与えない。
  OpenAPI の `200` に JSON スキーマを定義し、サーバーでも応答と根拠を検証する。
  タイムアウト・上流エラー・応答不正を空の成功にしない。
  提案の保存や送信はアプリの確認操作に分離する。
- 承認済みの IaC / デプロイ ID を再利用し、[App Service の Entra 認証による配備][app-service-deploy]で配備する。
  配備のために SCM の基本認証を有効化しない。配備後に HTTPS 設定、Managed Identity と保護ルートを読み戻す。
  App Service ZIP は `deploy_app_service_zip.py` の plan → apply → resume を使い、CLI の 502 / timeout 後に
  同じ ZIP を無条件で再送しない。Node 等は lock file から事前に build 済み artifact を作る。

## Step 4: 最初から最終設定でコネクタを公開する

1. [コネクタ テンプレート](../../custom-connector/templates/oauth-api)を `scaffold_from_template.py` で生成する。
   Swagger の操作パス、`operationId`、要求と `200` の JSON スキーマを Broker と一致させる。
   対象の環境・PAC アカウント・ソリューションを照合し、プロジェクトの `ENV_ID` / `TENANT_ID` と同じ値を使う。

   ```powershell
   python .\.github\skills\update-skills\scripts\scaffold_from_template.py `
     --template .\.github\skills\custom-connector\templates\oauth-api --target <生成先>
   ```

2. 初回から `--delegated-oauth` を指定する。[Generic OAuth 2.0][oauth-fields] にテナント固定の
   `/oauth2/v2.0/authorize`、`/oauth2/v2.0/token`（取得・更新）、完全修飾された専用スコープと `offline_access` を設定する。
   認証基盤は Microsoft Entra ID。接続・参照を私的な API で作成したり、同意を OBO で省略したりしない。

   ```powershell
   python .\.github\skills\custom-connector\scripts\deploy_connector.py `
     --delegated-oauth --connector-dir <生成先>\connector --secret-file .\.secrets\foundry-connector.json `
     --environment <ENV_ID> --tenant-id <TENANT_ID> --solution <SOLUTION_NAME> `
     --var API_HOST=<BROKER_HOST> --var CONNECTOR_TITLE=<CONNECTOR_TITLE> --var "PUBLISHER=<PUBLISHER>"
   ```

3. スクリプトがクライアント登録と公開された OAuth 設定を照合し、コネクタ固有のコールバックを**クライアント側**に登録して読み戻す。
   ここまで通ってから利用者に接続を依頼する。公開後に中断したときは、確認した Dataverse の `connectorid` を
   `--connector-id` で渡して続行する。同じコネクタの公開設定を確認する経路で、旧コネクタを新方式へ上書きしない。

## Step 5: 利用者に本人接続と接続参照を一度に依頼する

- **開発担当から渡すもの**: 対象環境、ソリューション、コネクタ表示名、操作名と合成入力、希望する接続参照の論理名。
  資格情報やトークンは渡さない。開発用の接続・参照は、Code Apps の CLI が使用する承認済みアカウントで作成する。
- **利用者に依頼してよい操作**: Maker ポータルの対象環境で **接続 → 新しい接続 → 対象コネクタ** を選び、本人がサインイン・同意する。
  コネクタの[**Test** タブ][connector-test]で本人接続を選び、合成入力に対して操作が `200` と正しい推論結果を返すことを確認する。
  続けて、**ソリューション → 対象ソリューション → 新規 → その他 → 接続参照**で、
  同じコネクタと接続を選択し、[接続参照][connection-reference]を作成する。開発担当へは参照の**論理名**を返す。
  既に正しい参照があれば再作成しない。Dataverse 自体の接続参照とは分ける。
- 自動化しても本人のサインイン・MFA・同意は代理しない。[統合ブラウザー方針](../../standard/references/browser-automation.md)に従い、
  利用者の Edge プロファイルを確認してから操作する。接続が `Connected` でも Test の成功までは Code Apps へ組み込まない。
- connection owner、Dataverse connection reference の作成主体、Code Apps の `pa` account、Player の実利用者を
  それぞれ読み戻す。`missing connection ACL` のときは管理者共有や owner 変更で隠さず、
  同じ接続所有者・client ID・API Hub token で再計画する。

## Step 6: 手動作成した参照を検証し Code Apps へ組み込む

1. [Code Apps の認証運用](../../code-apps/references/authentication-lifecycle.md)に従い、
   `PP_AUTH_ACCOUNT` を承認済みの作成者に合わせ、`deploy_code_app.py --check-auth` で npm 版 `pa` のアクティブアカウントを照合する。
   PAC・Python・npm 版 `pa`・Player のブラウザーは別の認証を使用する。
2. 初期化済みの Code App ルートで、利用者が作成した接続参照を指定して生成する。

   ```powershell
   python .\.github\skills\code-apps\scripts\deploy_code_app.py --check-auth
   python .\.github\skills\code-apps\scripts\add_data_source.py --connector <SHARED_CONNECTOR_ID> `
     --connection-ref <CONNECTION_REFERENCE_LOGICAL_NAME> --solution-id <SOLUTION_ID> --as action
   ```

   ラッパーは同じ環境・ソリューション・コネクタの参照と `Connected` なバインドを追加前に確認する。
   不一致なら参照を勝手に作り直さず利用者に差分を伝える。生成されたサービスの `operationId` を使い、
   生成物の手編集やブラウザーの直接 `fetch`、接続 ID 直バインドで代替しない（[Code Apps データソース][code-apps-data]）。
3. 画面では未接続・生成中・0 件・失敗を区別し、デモを Live と表示しない。
   `npm run predeploy` を通してから `npm run deploy` し、意図した対象へ共有する。

## Step 7: 実利用者での受け入れゲート

| ゲート | 合格条件 |
|---|---|
| 中継 API | ヘルス `200`、未認証の推論 `401`、認証済みでも未許可のクライアント・利用者を拒否する。 |
| Power Platform 設定 | 公開側の OAuth と callback、本人接続での Test の推論成功、専用接続参照のバインドとソリューション所属、生成アクションと push を確認する。 |
| **認証済み E2E（実稼働前の受け入れ条件）** | ライセンスのある一般利用者が Power Apps Player で本人接続を許可し、合成入力で生成する。推論 `200` と正しい JSON の画面表示、Broker の相関 ID・Foundry の応答 ID・対象 Agent/モデルを照合する。管理者接続や Test の結果だけで代替しない。 |
| 接続の維持 | アクセス トークンの有効期限を越え、同じ接続で再ログインなしに推論できることまで確認する。初回成功だけで更新トークンが動いたと判定しない。 |
| 異常時・副作用 | 未許可ユーザー、接続失効、推論エラーを表示でき、確認前に元データ更新や送信が起きないことを確認する。 |

[ブラウザ自動化方針](../../standard/references/browser-automation.md)に従って Edge プロファイルを確認し、
VS Code 統合ブラウザで検証する。本人のサインイン・MFA・同意は利用者が行う。
ログには結果・所要時間・相関 ID を記録し、アクセストークンや業務入力本文を記録しない。
ライセンス・本人同意で止まった場合や、CLI の疎通だけの場合は **E2E 未検証** と記録する。
失敗の切り分けは[トラブルシュート](troubleshooting.md#code-apps--foundry-agent)を参照。

[app-service-network]: https://learn.microsoft.com/azure/app-service/networking-features
[app-service-auth]: https://learn.microsoft.com/azure/app-service/configure-authentication-provider-aad
[app-service-deploy]: https://learn.microsoft.com/azure/app-service/deploy-authentication-types
[prompt-agent]: https://learn.microsoft.com/azure/foundry/agents/quickstarts/prompt-agent
[migrate]: https://learn.microsoft.com/azure/foundry/agents/how-to/migrate
[foundry-rbac]: https://learn.microsoft.com/azure/foundry/concepts/rbac-foundry
[claims]: https://learn.microsoft.com/entra/identity-platform/claims-validation
[oauth-fields]: https://learn.microsoft.com/connectors/custom-connectors/connection-parameters#oauth-20
[connector-test]: https://learn.microsoft.com/connectors/custom-connectors/define-openapi-definition#test-the-connector
[connection-reference]: https://learn.microsoft.com/power-apps/maker/data-platform/create-connection-reference
[code-apps-data]: https://learn.microsoft.com/power-apps/developer/code-apps/how-to/connect-to-data
[code-apps-licensing]: https://learn.microsoft.com/power-apps/developer/code-apps/overview#license-end-users-with-power-apps-premium
