# 異常系・トラブルシュート

## 1. 同意が AADSTS90008（application is misconfigured）で失敗する

**症状**: サインイン後に `error=` 付きで戻り、`must require access to Microsoft Graph by specifying at least 'Sign in and read user profile'`。

**原因**: アプリが Microsoft Graph の `User.Read` を要求していない。ポータルで作ったアプリには既定で付くが、
`az ad app create` や Graph API で作ったアプリには付かない。

**対処**: `User.Read` を追加し、**数分待ってから**やり直す（実測: 追加直後は同じエラーが続き、約 3 分後に解消）。
**恒久対策済み** — mcp-server の `configure_connector_oauth.py` の `ensure_graph_user_read()` が追加する。

## 2. API が 401（`missing scope`）を返す。CLI のトークンでは通る

**原因の例**: 既存テンプレートの検証では、受信した v1 トークンの `aud` と `appid` は API アプリ自身を示し、
`scp` は公開したスコープではなく `User.Read` だった。別のコネクタ設定もこの形式だとは仮定しない。

**対処**: まず署名等を検証した対象 API 向けトークンの `ver` / `aud` / `scp` / `appid`（または `azp`）を
保護された診断で照合する。生トークンは記録しない。新規 API では専用の委任スコープを要求し、合わなければ OAuth 設定を見直す。
既存の OAuth テンプレート用の互換処理例は realtime-speech の `authorizeClaims()`（テスト付き）。
利用者の委任、信頼するクライアント、対象操作の認可を確認できない場合は、クレーム検査を弱めず未検証として止める。

## 3. 統合ブラウザで「新しい接続」を作ると、ポップアップがブロックされ接続が消える

**原因**: VS Code の統合ブラウザはポップアップを開かない。画面は失敗を検知して作成済みの接続を DELETE する。

**対処**: `create_connection.py apply`（ポップアップを使わない）を使うか、利用者に Edge で作成してもらう（`manual`）。

## 4. 接続 API が 403 `InsufficientDelegatedPermissions`（`Connectivity.Connections.*`）

**原因**: Azure CLI 互換のクライアントで取ったトークン。

**対処**: Power Platform CLI のパブリック クライアントで取る。**恒久対策済み** — `create_connection.py` が常にこのクライアントを使う。

同じ 403 でも token exchange の `missing connection ACL` は別問題。
接続の `createdBy` と現在の Power Platform / API Hub token のユーザー・client を照合する。
Azure CLI client の API Hub token、PAC client の API Hub token、Python `auth_helper.py` の
Power Platform token、Player の runtime token を相互に流用しない。
connected connection を管理者が見えても利用者の ACL があるとは限らない。
共有 / role 変更で押し通さず、対象 connection owner の本人同意から作り直す。
**恒久対策済み** — `create_connection.py invoke` は Power Platform と API Hub の両方を
Power Platform CLI client ID で取得し、owner の connection で `Connected` を確認してから呼ぶ。

## 5. 同意画面に「MCP サーバーへのアクセス」と出る

**原因**: mcp-server の `configure_entra_api.py` がスコープの表示名を固定していた。

**対処**: `.env` に `MCP_API_SCOPE_LABEL` / `MCP_API_SCOPE_DESCRIPTION` を設定して再実行する（既存スコープは表示名だけ更新される）。
**恒久対策済み**。

## 6. `pa app add data-source --connection-ref` が論理名を拒否する／接続 ID を解決できない

**原因**: 接続参照の論理名にハイフンが入っている（カスタム コネクタの ID 由来）、または接続参照に接続がバインドされていない。

**対処**: 先に対象の接続を `Connected` にし、`setup_connection_reference.py --connection-id <connection-id>` で
接続参照を作成・バインドしてから追加する。未作成の接続参照を接続作成 plan に指定しない。

**接続は `Connected` だが npm 版 `pa` の一覧に出ない、または追加時に `403`**: npm 版 `pa` と PAC/Python は別の
認証キャッシュを使う。同じテナントに別アカウントがあっても、接続所有者と一致するとは限らない。
承認済み所有者を `PP_AUTH_ACCOUNT` に設定し、`pa auth status` で比較する。不一致なら
`pa auth switch --account <approved-upn>` で承認済みのキャッシュを選び、`deploy_code_app.py --check-auth` を再実行する。
**恒久チェック**: `--check-auth` はアカウント未設定でも失敗し、設定済みのアカウントと一致しない場合は一覧取得前に停止する。
切り替え後も失敗する場合は対象環境・接続権限を診断し、接続作成・権限変更・データソースの手編集で代替しない。

## 7. 「Confirmation required」が出る

正常。`redirectUrl` がポータル以外のとき、同意サーバーはフィッシング対策の確認画面を出す。
表示される作成者が自分で、自分がこの手順で作った接続であることを確かめてから、チェックして Allow access を押す。
**他人から送られた URL でこの画面が出たら Cancel する。**

## 8. `plan` が「Git リポジトリ外のため…判定できません」で止まる

**対処**: 作業フォルダーで `git init` し、`.gitignore` に `.mcp/` と `.secrets/` を追加する。

## 9. on-behalf-of を有効にしたのに plan が `mode: consent` になる

**症状**: `deploy_connector.py` は成功し、Dataverse の `connectors.connectionparameters` も `enableOnbehalfOfLogin: "true"` なのに、
RP（`api.powerapps.com` の `apis/{connector}`）は `"false"` のまま。RP の `changedTime` が更新前の時刻で止まっている。

**原因**: 同じ環境で、同じ API アプリ（リソース）に on-behalf-of を有効にした別のコネクタがある（検証用の複製など）。
2 つ目の更新は Dataverse には保存されるが RP に同期されず、エラーも返らない。

**対処**: 不要なほうのコネクタの接続を消し、Dataverse の `connectors(<connectorid>)` を削除してから、もう一度 `deploy_connector.py` で更新する。
**恒久対策済み** — `deploy_connector.py` の `find_obo_conflicts()`（更新前に止める）と `_verify_runtime_sync()`（更新後に RP を読み戻す）。

## 10. 接続のスクリプトがデバイス コード認証で止まる

**原因**: `TENANT_ID` が未設定で、`auth_helper` がテナント別のキャッシュ（`auth_record_<tenant>_<client>.json`）を見つけられない。

**対処**: プロジェクトの `.env` に `TENANT_ID` / `ENV_ID` / `DATAVERSE_URL` を書く。シェルごとに環境変数で渡すと付け忘れる。

## 11. `pac connector create` が「Connector name must be alphanumeric, '-', or '_' and start with alphanumeric」で止まる

**原因**: pac はコネクタ名を `apiDefinition.swagger.json` の `info.title` から作る。日本語や空白を含む題名は使えない。

**対処**: `info.title` を英数字・ハイフン・アンダースコアにし（例: `Contoso-Listing`）、日本語の説明は `info.description` と操作の `summary` に書く。
Code Apps の生成サービスの名前も題名から作られる（`Contoso_ListingService`）。
**恒久対策済み** — `deploy_connector.py` の `validate_definition()` が pac を呼ぶ前に題名を検査する。

## 12. 接続の作成・`invoke` が `SSLEOFError: UNEXPECTED_EOF_WHILE_READING` で落ちる

**症状**: 環境の Power Platform API（`*.environment.api.powerplatform.com`）への要求が、TLS の途中で切れる。同じ要求を数秒後に送ると通る。

**原因**: 社内のプロキシ・TLS 検査（Global Secure Access 等）を通る経路で、長い応答や接続の再利用のときに切れることがある。API 側の不具合ではない。

**対処**: 送り直す。コネクタの作成（pac）は終わっていることがあるので、スクリプトを再実行して既存のコネクタ・接続を使う。
**恒久対策済み** — `create_connection.py` の `_request()` と `invoke`（GET のみ）が一時的な通信エラー（`is_transient()`）を 3 回まで送り直す。

## 13. 公開サイトを取得する操作が 20〜30 秒かかる

**症状**: 認証なしのコネクタで公開ページを取得すると、`invoke` が 200 を返すまで 20〜30 秒かかる（ページ自体は 1 秒程度で返る）。

**原因**: コネクタのランタイム（API Management）経由の初回呼び出しと、取得先の応答の遅さが重なる。

**対処**: Code Apps 側は呼び出しに時限（60 秒など）を付け、待っている間は進み具合を表示する。失敗したときの代わりの入力
（ページの内容の貼り付け）を用意する（[public-site.md](public-site.md)）。

## 14. DLP の事前確認で、公開サイトのホストが「未分類」で NG になる

**症状**: `check_dlp.py --custom-host <host>` が「`<host>` が未分類です」と NG を出す。既定の分類（例: Non-business）に入る。

**対処**: 標準コネクタ（Dataverse 等）と同じグループに入るかを確かめる。同じなら動作はするが、外部サイトのホストを使うことを
テナント管理者に伝え、`set_dlp_custom_connector.py`（dry-run → 承認 → `--apply`）で明示的に分類してもらう。分類の変更はテナント全体に効く。

## ブラウザで接続を作る方法（on-behalf-of を使えない場合）

他社 API など、API アプリに Azure API Connections を事前承認できない場合だけ使う。plan が `mode: consent` を選ぶ（`--mode consent` で明示も可）。

**同意（apply）**: apply は接続を作成し、`http://127.0.0.1:53682/start` を表示して待つ。**接続の所有者本人のブラウザ**で開き、
アカウントを選んで（初回は同意画面で Accept）、「Confirmation required」で作成者が本人であることを確かめてチェック → Allow access。
`Connected` を読み戻して接続参照にバインドする。失敗したら作成した接続を削除する。

**利用者が自分で作る（manual）**: URL を渡し、作成を API で確認する。

```powershell
python .github/skills/custom-connector/scripts/create_connection.py manual --connector <shared_…> --connection-reference <論理名>
```

表示された URL を所有者が **Microsoft Edge** で開き、「作成」→ サインインする（統合ブラウザはポップアップが開かない。#3）。
新しい接続が `Connected` になったらバインドまで進む。

## 15. 公開サイトのコネクタが、コネクタを直接呼ぶと 200 なのに、Code Apps の画面ではどのページも取得できない

### 症状

`create_connection.py invoke`（直接呼ぶ）では 200 で HTML が返る。Code Apps の画面で呼ぶと、どの URL でも失敗する（`InvalidResponse`）。
応答の宣言を直して成功するようになっても、日本語が化けて解析結果が空になる。
Console に出る `Permissions policy violation: unload` と `webplayer-host-ui.js … React.createElement: type is invalid` はプレイヤー本体の警告で、原因ではない。

### 原因

Code Apps の SDK（`@microsoft/power-apps` の `runtimeDataClient`）は、JSON・画像・ファイル以外の応答（`text/html` など）を次のように扱う。

1. 本文を **1 バイト = 1 文字**で文字列にする（`String.fromCharCode`。UTF-8 の日本語が化ける）
2. 操作に**状態コードの応答情報**（生成された `dataSourcesInfo` の `responseInfo["200"]`）があると、その文字列を `JSON.parse` し、HTML は必ず失敗する。
   swagger の応答に `schema` を書かなくても、`"200"` で宣言すると `type: "void"` で生成されるので同じく失敗する

直接呼ぶ確認では SDK を通らないので見えない。

### 対処

- swagger の応答は **`"default"` だけ**で宣言する（テンプレート `public-site` は対応済み）。`add_data_source.py` でデータソースを追加し直し、
  `dataSourcesInfo` の操作が `"responseInfo": { "default": … }` になったことを確かめる
- アプリ側で、受け取った文字列をバイト列に戻してページの charset で読み直す（[public-site.md](public-site.md)「受け取り」）
- **恒久対策済み** — `deploy_connector.py` の `validate_definition()` が、JSON 以外を返す操作を状態コードで宣言していると作成前に止める

## 16. OBO 接続作成が `AADSTS65001` で止まる

スコープ公開・クライアント事前承認と、対象利用者に対する OAuth の委任同意は別。
[Entra の同意トラブルシュート](https://learn.microsoft.com/troubleshoot/entra/entra-id/app-integration/troubleshoot-consent-issues)に沿って、
対象テナント・クライアント・リソース・接続所有者に絞り、今回要求する委任スコープの同意を確認する。
同意が必要なら本人、または承認済みの管理者が必要最小限の範囲で行う。全利用者への同意や追加の Graph 権限を自動付与しない。
同意の読み戻しと重複接続がないことを確認し、同じ承認済み plan を一度だけ再実行する。解消しない場合は再作成を繰り返さない。

## 17. OAuth 設定が実行側に反映されない

**症状**: `pac connector update` は成功し、Dataverse の定義も新しいが、PowerApps RP の `clientId` や
`resourceUri` は旧設定のまま。OBO が前後とも有効ならフラグ比較だけでは分からない。
`changedTime` が新しくても、対応する OAuth 設定が更新されたとは限らない。

1. 対象の環境・コネクタ ID・接続参照を照合する。コネクタの OAuth クライアントと保護対象 API を分け、
   `clientId` はコネクタ専用アプリ、`resourceUri` は API の Application ID URI、
   スコープは完全修飾した `api://<api-app-id>/<scope>` を設定する。コネクタ固有のリダイレクト URI は OAuth クライアントに登録する。
   `User.Read` 単独を認可したり、Broker の対象 API スコープの検査を省略したりしない。
2. Dataverse だけに保存された場合は、対象を固定し、承認後に **Custom connectors → Security → Update connector**、
   または [Microsoft の `paconn update`][paconn-update] に沿う公開処理で**既存 ID に対して**再発行する。
   `connectionParameters` だけの非対応 PATCH、全コネクタの公開、接続の一括削除はしない。
   シークレットは許可された保管先から注入し、コマンドログや応答ダンプに残さない。CLI が新規のデバイスコード認証を要求する場合は
   [標準のブラウザー方針](../../standard/references/browser-automation.md)に従い、本人のセッションでポータルを使う。
3. 実行側設定を読み戻し、OAuth が一致してから API 側を切り替える。変更前の接続のトークンを流用せず、
   利用者本人が同じアカウントで新しい接続に同意して Player で選択する。`firstPartyLogin` の `400` と、
   API 側の `expired_token`／スコープ不足の `401` は区別し、許可期限・同意・実行ログから原因を特定する。
   `Connected` や管理者の成功だけではなく実利用者の操作で確認する。

**恒久チェック**: `deploy_connector.py` の `_verify_runtime_sync()` は、公開 OAuth 設定を比較し、不一致の項目名だけを報告して停止する。
Dataverse の保存や `204` だけで後続の接続作成・切り替えに進まない。

[paconn-update]: https://learn.microsoft.com/connectors/custom-connectors/paconn-cli#update-an-existing-custom-connector
