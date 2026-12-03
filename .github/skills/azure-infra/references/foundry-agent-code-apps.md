# Code Apps × Microsoft Foundry Prompt Agent — Entra ID 標準経路

> **既定経路**。API の Public 公開が組織ポリシーで禁止されていなければ、HTTPS で到達可能な App Service API を Entra ID 委任 OAuth と利用者認可で保護する。App Service は Managed Identity で Foundry を呼ぶ。Public 公開は匿名アクセスを意味しない。
> Power Apps Player から Foundry の実応答を受け取る認証済み E2E は未検証のため、実稼働前に下記の受け入れゲートを通す。

```text
Power Apps Player / Code App
    → SDK 生成アクション → カスタム コネクタ（利用者の Entra 委任 OAuth）
    → App Service の中継 API（HTTPS、アクセストークンと利用者権限の検証）
    → Foundry Prompt Agent（App Service の Managed Identity + Azure RBAC）
```

## Step 1: 適用範囲を確認する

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
   Harness の採用条件、モデル互換性、応答とトレースの照合は [Agent 開発・連携の教訓](../../code-apps/references/integration-lessons.md)を参照する。
2. App Service のシステム割り当て Managed Identity から Foundry を呼ぶ。
   実際に使うプロジェクト API / エージェント エンドポイントに必要な[データプレーン権限][foundry-rbac]を
   最小スコープで付与し読み戻す。エージェント エンドポイントへの呼び出しのみなら `Foundry Agent Consumer` を検討する。
   構築用の資格情報・ロールと分け、実行時は `ManagedIdentityCredential` を使う。Foundry の API キーや
   利用者の受信トークンを Foundry への認証に使わない。

## Step 3: App Service の中継 API を実装する

- ステートレスな HTTPS API を用意する。この構成のために Functions のデプロイ用ストレージや VNet を追加しない。
  プランはサポートリージョン、負荷、予算に合わせて選び、固定しない。`.env` / App Service 設定の例は
  [`.env.example`](.env.example)を参照。コネクタ認証用シークレットはアプリのビルドや API の公開応答に含めない。
- 状態確認用の `GET /healthz`（`200`、内部設定は返さない）と、保護された推論用の `POST /api/suggestions` などを分ける。
  対象テナントのアクセストークンの署名、issuer、有効期限、対象 API の audience、`tid`、委任 `scp`、
  利用者 `oid`、許可された OAuth クライアント（v1 の `appid` / v2 の `azp`）、利用者のアクセス範囲を検証する。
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

## Step 4: コネクタを接続し Code App から呼ぶ

1. [カスタム コネクタの標準手順](../../custom-connector/SKILL.md)で専用の Entra スコープと OpenAPI アクションを設定する。
   OAuth の同意、接続作成（対応時は plan → hash 承認 → apply）、`Connected`、専用接続参照とソリューション所属を順に確認する。
   既存 Dataverse 接続参照は使い回さない。アプリ登録の事前承認と OAuth の委任同意を区別する。
   専用委任スコープを要求する場合は [コネクタと API のアプリ登録を分離](../../custom-connector/references/troubleshooting.md#17-oauth-設定が実行側に反映されない)し、公開された OAuth 設定を読み戻してから切り替える。
2. [Code Apps の認証運用](../../code-apps/references/authentication-lifecycle.md)に従い、承認済みの接続所有者を
   `PP_AUTH_ACCOUNT` に設定し、`deploy_code_app.py --check-auth` で npm 版 `pa` のアクティブアカウントを照合する。
   PAC・Python と npm 版 CLI のキャッシュは別。コネクタ専用の接続参照を
   `add_data_source.py --connector <connector-id> --connection-ref <reference> --solution-id <solution-id> --as action`
   で追加し、生成サービスを使う（[Code Apps データソース][code-apps-data]）。
   ブラウザから Broker/API を直接 `fetch` したり、独自の認証ヘッダーに置き換えたりしない。
3. 画面に未接続・生成中・0 件・失敗を区別して表示する。デモ応答は明示し、Live の結果には使わない。
   `npm run predeploy` と `npm run deploy` は実行条件と設定の確認であり、推論成功の証拠ではない。

## Step 5: 実利用者での受け入れゲート

| ゲート | 合格条件 |
|---|---|
| 中継 API | ヘルス `200`、未認証の推論 `401`、認証済みでも未許可のクライアント・利用者を拒否する。 |
| Power Platform 設定 | 対象環境の接続が `Connected`。専用接続参照のバインドとソリューション所属、生成アクションと push を確認する。 |
| **認証済み E2E（実稼働前の受け入れ条件）** | ライセンスのある一般利用者が Power Apps Player で本人接続を許可し、合成入力で生成する。推論 `200` と正しい JSON の画面表示、Broker の相関 ID と Foundry の応答 ID・対象 Agent/モデルが一致することを確認する。管理者や接続所有者だけの検証で代替しない。 |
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
[code-apps-data]: https://learn.microsoft.com/power-apps/developer/code-apps/how-to/connect-to-data
[code-apps-licensing]: https://learn.microsoft.com/power-apps/developer/code-apps/overview#license-end-users-with-power-apps-premium
