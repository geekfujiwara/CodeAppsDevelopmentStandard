# azure-infra スキル — 異常系・トラブルシュート

テナントガバナンス準拠の Azure 構築で頻出する落とし穴と対処。

## ポリシー / ネットワーク

- **`--public-network-access Enabled` が無視される**
  - 症状: エラー無しで実行できるが値が `Disabled` のまま。
  - 原因: `publicNetworkAccess=Disabled` を Modify 効果で強制する Azure Policy が inline 上書き。
  - 対処: enable と戦わない。**Private Endpoint 化**する。応答 JSON の値で必ず確認する。

- **`This request is not authorized to perform this operation` (403)**
  - `publicNetworkAccess=Disabled` では IP 許可も trusted services バイパスも無効。到達は **Private Endpoint のみ**。
  - Private Endpoint と Private DNS ゾーン（A レコード自動登録）が正しいか確認する。

- **`SecuredByPerimeter` かつ NSP 未関連付け = 全 inbound/outbound 拒否**
  - NSP を作成せずにこのモードにすると完全遮断される。NSP を先に作成・関連付けるか、`Disabled` に戻す。

- **強制ポリシーの対象リソース型を見極める**
  - `PublicNetwork_Modify` 系はリソース型ごとに定義されることが多い。
  - ストレージ限定なら **コンピュート(Microsoft.Web)は公開可**（案 A）。Web も対象なら案 B（Front Door 等）。

## ストレージのファイル配信

- **Azure Files はユーザー委任 SAS に非対応**
  - `getUserDelegationKey` は **Blob 専用**。File 共有の SAS はアカウントキー（または保存済みアクセスポリシー）でしか署名できない。
  - したがって `allowSharedKeyAccess=false` の環境では **Azure Files の署名付き URL を一切発行できない**。
  - 対処: ①ブラウザ直リンクを諦めて **API/Functions のプロキシ配信**（Entra 認証 + Managed Identity で読み出し）にする、
    ②配信目的のファイルは **Blob Storage に置く**（ユーザー委任 SAS が使える）、
    ③参照用途だけなら **パス表示＋リンク**に割り切る。
  - 設計判断: 「SMB マウント/レガシー互換が要る」= Files、「HTTP で配りたい」= Blob。**用途で選ぶ**。

- **Entra 認証必須のエンドポイントは iframe に埋め込めない**
  - Entra ID のサインイン画面は `X-Frame-Options: DENY`。iframe 内でサインインを完了できないため、
    JWT 必須の Function App / APIM をブラウザの `<iframe>` から直接叩く設計は成立しない。
  - 対処: 別タブ遷移にする、またはホスト側で取得したトークンを使ってサーバー経由で配信する。

- **`fileRequestIntent: "backup"` を使う OAuth アクセスには *Privileged* ロールが必要**
  - `Storage File Data Privileged Reader` / `... Privileged Contributor`。通常の `Storage File Data SMB Share Reader` では 403 になる。

## 認証 (MFA)

- **Microsoft 認証後も `/api/me` が `401` / popup が閉じない / `window.closed` の COOP 警告**
  - popup の戻りで SPA が再起動すると、子ウィンドウに再びログイン画面が出る。静的 callback と `same-origin-allow-popups` だけではブラウザの opener 分離を解決できない場合もある。
  - 対処: [ブラウザ認証標準](browser-auth.md)の **同一タブ `loginRedirect`** にする。戻り先は MSAL を初期化する SPA、静的 callback はサイレント更新だけに使う。起動時に `handleRedirectPromise` を完了してから API を呼ぶ。
  - COOP は `same-origin` を維持する。ブラウザ保護 / CSP の無効化、無条件の管理者付与、ID token の API 流用、401 の握り潰しはしない。
  - 古い popup を閉じ、元タブを更新して再試行。JWT の署名 / issuer / audience / tenant / scope と役割、実際に送られる API access token を確認する。トークンや認可コードは表示・記録しない。
  - 未認証の最初の `401` は想定内。認証後の `401` は別問題として通知する。恒久チェックは `scripts/check_browser_auth.mjs`、本人の対話ログインと保護 API の `200` は別ゲート。

- **`interaction_in_progress` / 認証戻りでループする**
  - 初期化の Promise を共有し、`initialize` → `handleRedirectPromise` を待つ。React 再レンダーやルーターから並行して login を開始しない。SPA の戻り先と静的 callback の両方を Entra の SPA redirect URI に登録し、静的 callback を SPA の fallback で置換しない。
  - iframe 内の対話ログインは行わない。トップレベルで開くか、ホストが提供する認証契約を使う。再認証は画面遷移するため、未保存データが保持されるとは案内しない。

- **`RequestDisallowedByAzure: ... without authenticating through MFA`**
  - 原因: トークンが MFA 未実施（`amr=pwd`）。SSO キャッシュで MFA プロンプトが出ないことがある。
  - 対処: 実際に MFA を完了する。`scripts/ensure_az_mfa.ps1` はトークンの `amr` を判定し、
    MFA 済みならキャッシュ再利用、未 MFA のときのみ claims-challenge で MFA を要求する。

- **Power Platform の対象 tenant と Azure CLI の active tenant が違う**
  - 症状: `az account show` は成功するが、App Service / Foundry / Entra app が別 tenant の subscription に作成される。
  - 原因: Azure CLI の cache はプロジェクトの `.env` と自動同期せず、前回の既定 subscription が残っている。
  - 対処: [Azure target と配備](azure-target-and-deploy.md) の
    `resolve_azure_target.py --tenant-id <TENANT_ID> --subscription-id <SUBSCRIPTION_ID>` で read-only 確認する。
    同じ tenant に複数 subscription があれば ID を必須にし、cross-tenant fallback はしない。
  - target tenant が cache に無い場合だけ `--authenticate` を付ける。Windows は WAM を一時無効化して
    OS 既定の Edge を開き、終了時に元の CLI 設定を復元する。

- **Azure CLI の browser / webview login が起動しない**
  - 症状: `Failed to start webview` / `Status_Unexpected`。
  - 対処: 手作業で config を変更しっぱなしにせず、
    `resolve_azure_target.py --authenticate` を使う。script が `core.enable_broker_on_windows=false`
    を一時設定し、default Edge login の後に元の値へ戻す。

## デプロイ (Functions Flex Consumption)

- **アプリ設定の日本語（JSON の表示名など）が化ける・`az functionapp config appsettings set` が引用符やカンマで壊す**
  - 原因: 日本語 Windows の az は設定ファイル（`--settings @file`）や出力を cp932 で扱い、成功で返る。`az.cmd` 経由だと
    コマンドラインの JSON の引用符・カンマも cmd に解釈される。
  - 対処: 値を `json.dumps(..., ensure_ascii=True)` で ASCII（`\uXXXX`）にしてファイルで渡し、Function 側で JSON として読む。
    az は `PYTHONIOENCODING=utf-8` / `PYTHONUTF8=1` で呼ぶ。**適用後に読み戻して一致を確かめる**
    （恒久対策済み: code-apps の `templates/agm-qa-assist/scripts/configure_azure.py`）。

- **`Key based authentication is not permitted on this storage account`**（デプロイ時）
  - 原因: 共有キー禁止環境で、deployment ストレージ認証がキーベースのまま。
  - 対処: **作成時に** `--deployment-storage-auth-type SystemAssignedIdentity` を指定する。
    作成後の ARM PATCH は Kudu(Legion) に反映されにくいため、**作り直す**のが確実。
    MI に対象ストレージの `Storage Blob Data Contributor` を付与しておく。

- **`your app will not start`（functionapp create 時）**
  - バックエンドストレージが private のため、作成時に `--vnet` / `--subnet` を**同時指定**する必要がある。
  - `--allow-shared-key-access false` だけを指定して作ったストレージでも、テナントのポリシーで `publicNetworkAccess=Disabled` に
    なることがある。作成後に `az storage account show --query publicNetworkAccess` で確認する。
  - Flex Consumption の稼働には、ストレージの **blob と queue** の Private Endpoint（と Private DNS ゾーン）で足りた（検証済 2026-10）。
    サブネットは `Microsoft.App/environments` に委任する。

- **Managed Identity でのトークン発行が 401 `PermissionDenied`**
  - ロールの付与・変更は反映に数分かかる（実測 2〜6 分）。反映を待ってから再試行する。
  - ロール名から推測せず `dataActions` を確認する。例: Azure AI Speech の `issueToken` は
    「Cognitive Services Speech User」では拒否され、発行操作の dataAction だけを持つカスタム ロールでも
    `Principal does not have access to API/Operation` で拒否された（検証済 2026-10）。
  - 範囲で反映時間が大きく違った（新しいサービス プリンシパルで実測: リソース グループ範囲の Foundry User → 約 2 秒で 200、
    リソース範囲 → 約 12 分 401 のあと 200）。リソース範囲で付けたら 15 分以上待ってから判断する。
  - 削除の反映も遅れる。ロールを外した直後の成功で「不要」と判断しない（10 分以上あける）。

- **企業ネットワークからの zip デプロイが接続リセット (10054)**
  - 大容量 POST が企業プロキシで切られる。**CI(GitHub Actions 等)からデプロイ**する。
    Functions の publish エンドポイントは公開のため runner から到達できる（storage には触れない）。

- **`az webapp deploy` が 502 / timeout / CLI 切断を返す**
  - 症状: deploy command は失敗したが、Kudu は deployment を受理して後で完了する。
  - 原因: クライアント応答と App Service の deployment lifecycle が一致しない。
  - 対処: 同じ ZIP をすぐ再送しない。`deploy_app_service_zip.py` が保存した state と
    deployment history から直前より新しい deployment ID を探し、`resume` で completion / health を確認する。
  - 新しい deployment ID が 1 件も無い場合は `ambiguous` として止める。受理の有無を確認できた後だけ、
    明示的な plan の再作成と hash 承認で再試行する。

- **remote Oryx build で `tsc: not found` / `npm install` が長時間停止する**
  - 原因: `NODE_ENV=production` などで devDependencies が省かれ、Kudu の remote build が前提と違う。
  - 対処: build / test / lock file に基づく production dependency 同梱を CI / ローカルで済ませ、
    prebuilt ZIP を配備する。Oryx を使わない場合は `SCM_DO_BUILD_DURING_DEPLOYMENT=false` /
    `ENABLE_ORYX_BUILD=false` と read-back する。secret / `.env` を ZIP に含めない。

## Code Apps × Foundry Agent

| 症状 | 切り分けと対処 |
|---|---|
| Functions のパッケージ配備が Blob `403` | Functions のデプロイ用コンテナに対するネットワーク到達性と Managed Identity のアクセス権を別々に確認する。ストレージの公開禁止を解除しない。ストレージ不要の中継で、App Service と Foundry の公開経路が許可される場合は[Entra ID 中継の標準経路](foundry-agent-code-apps.md)を使う。追加の防御が必要なら同資料の選択肢を検討する。 |
| コネクタから `Connected` は読めるが、直接の実行テストが `Bad authorization header scheme` | コネクタ ランタイムのトークン交換で拒否されている。Broker の JWT 検証や Foundry の RBAC に到達した証拠ではない。PAC トークンや SDK 内部の認証ヘッダーを転用せず、ライセンスと本人接続を整え、生成アクションを実 Player から呼ぶ。 |
| 接続は `Connected` だが Player はサインイン・同意・ライセンス表示で停止 | 配備成功とは分けて記録する。対象利用者の条件を解消後、合成データで応答まで再検証する。サインイン遷移だけではライセンス拒否と断定しない。 |
| Broker から Foundry が `401` / `403` | 呼び先が Classic か現行の Responses API かを区別し、App Service の送信 ID、プロジェクト/エージェント、必要なデータプレーン ロールのスコープと反映を確認する。保持する本人トークンの流用、管理者ロール・API キーへの切り替えはしない。 |
| Broker / connector / Player のうち 1 つだけが `403 missing connection ACL` | 接続所有者本人と、呼出し token の client / owner を照合する。Power Platform connectivity token、Dataverse token、API Hub runtime token、Player の connection consent は別キャッシュ。接続共有や管理者昇格で回避せず、所有者の connection で plan を作り直す。 |

OBO の委任同意 (`AADSTS65001`) と npm CLI の接続一覧欠落/`403` は、
[カスタム コネクタのトラブルシュート](../../custom-connector/references/troubleshooting.md)で切り分ける。

## フロントエンド / 配信

- **動画等で `net::ERR_ABORTED`**
  - video 要素が初回リクエストをキャンセルし Range で再要求する**正常挙動**。
  - サーバが `206 Partial Content` + `Content-Range` を返せていれば問題ない。

## PowerShell スクリプト

- **`$Stage`(パラメータ) と関数引数 `$stage` の衝突**
  - PowerShell は変数名が大文字小文字非区別。関数引数は別名（例 `$target`）にする。
- **az の非0終了で停止しない**
  - `$PSNativeCommandUseErrorActionPreference = $true`（PS 7.3+）を設定する。
- **`$pid` は予約変数**（プロセス ID）。別名を使う。
