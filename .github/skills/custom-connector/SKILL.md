---
name: custom-connector
description: "Entra ID（OAuth 認可コード）で保護された自前の API を、Power Platform のカスタム コネクタとして作成し、on-behalf-of ログインで接続の作成・接続参照へのバインド・操作の呼び出し確認・Code Apps へのデータソース追加までブラウザ操作なしで進める。公開 API の無い接続作成は、画面の要求を観測した非公開 API（plan → hash 承認 → apply → read-back）で行う。on-behalf-of を使えない場合のブラウザ同意・利用者による手動作成も用意する。Code Apps の CSP で直接読めない公開サイト・公開 API は、認証なし・ホスト固定・GET だけのコネクタ（public-site テンプレート）で読む。"
category: automation
triggers:
  - "カスタムコネクタ"
  - "カスタム コネクタ"
  - "custom connector"
  - "コネクタ 作成"
  - "接続の作成"
  - "OAuth コネクタ"
  - "pac connector"
  - "getConsentLink"
  - "AADSTS90008"
  - "接続 ポップアップ ブロック"
  - "Code Apps から自前 API"
  - "on-behalf-of"
  - "createoboconnection"
  - "外部サイト 取得"
  - "認証なし コネクタ"
---

# カスタム コネクタ作成スキル

自前の API（Azure Functions 等。Entra ID で保護）を、Code Apps・Power Automate・Copilot Studio から
**利用者本人の権限で**呼べるカスタム コネクタにする。正常系は**ブラウザ操作なし**で、コネクタ作成から
接続・接続参照・API 呼び出しの確認まで終わる（on-behalf-of ログイン）。

```
Entra API アプリ（スコープ公開 + Graph User.Read + シークレット + Azure API Connections の事前承認）
   └─ カスタム コネクタ（OpenAPI + OAuth: aad + on-behalf-of）── 接続（利用者ごと）── 接続参照 ── Code Apps のデータソース
```

| 段階 | 方法 | 公開 API |
|---|---|---|
| コネクタの作成・更新 | `pac connector create / update` + ランタイム側の読み戻し | あり |
| 接続の作成（on-behalf-of） | 画面の要求を観測した Power Platform API（`createoboconnection`） | **無い**（[観測 contract](references/connection-api-contract.md)） |
| 接続参照のバインド | Dataverse Web API | あり |
| 操作の呼び出し確認 | コネクタのランタイム URL（Code Apps を介さない） | あり |
| データソース追加 | `pa app add data-source` | あり |

リファレンス: [観測 contract](references/connection-api-contract.md) / [異常系・ブラウザで作る方法](references/troubleshooting.md) / [公開サイト（認証なし）](references/public-site.md) / [パラメータ](references/.env.example)

**新規の Code Apps × Foundry** は下記の同一アプリ・OBO 用手順ではなく、
[専用クライアントによる初回接続](../azure-infra/references/foundry-agent-code-apps.md)を使う。
`--delegated-oauth` で専用スコープとコールバックを確認してから、本人同意と接続参照を依頼する。
以下の OBO 手順は、すでに検証済みの既存構成と OBO を明示的に選択した場合に適用する。

## Step 0: 依存関係と承認境界を自動解決する

[standard の E2E デリバリー契約](../standard/references/end-to-end-delivery.md)に従い、以下の値は質問する前に
`.env`、OpenAPI、既存ソリューション、接続一覧、認証プロファイル、読み取り API / CLI から解決する。
環境・API ホスト・ソリューション・所有者・既存コネクタ・DLP 分類を質問票として一律に確認しない。

| 自動確認するもの | 解決方法 |
|---|---|---|
| 対象環境・ソリューション | 既存 `.env`、アクティブ環境、アプリ・テーブルの所属 |
| API ホストとスコープ | API の OpenAPI / 設定。既存 API がなければ依頼範囲のデプロイ構成 |
| Entra アプリ・接続所有者 | 対象アプリの読み取り結果と、認証済みユーザー。新規同意が必要なら権限を確認 |
| 既存コネクタ・接続参照 | 対象環境のコネクタ一覧、同一アプリ ID、接続参照の読み戻し |
| DLP | 通常は事前診断しない。実際の接続／データソース登録がポリシーで拒否された時だけ対象を診断 |

追加確認は、本人のブラウザー認証・管理者同意、他人名義の接続、DLP の分類変更など、本人または管理者の明示的判断が必要な操作に限る。
質問が必要なら関連項目を一度にまとめ、ブロック対象の操作だけ止めて、コネクタ定義・UI・テストなど無関係な作業を進める。

## Step 1: Entra API アプリを用意する

mcp-server のスクリプトを使う。スコープの表示名は同意画面にそのまま出るので、用途に合わせて `.env` で指定する。

```powershell
python .github/skills/mcp-server/scripts/configure_entra_api.py            # スコープ公開 + CLI の事前承認
python .github/skills/mcp-server/scripts/configure_connector_oauth.py --audience api://<app-id> --scope <scope> --secret-out .secrets/<name>.json
```

2 本目はリダイレクト URI、自分自身のスコープ、**Graph の `User.Read`**（無いと同意が AADSTS90008）、シークレットに加え、
**Azure API Connections（`fe053c5f-3692-4f14-aef2-ee34fc081cae`）をスコープの事前承認クライアント**に追加する。
これが on-behalf-of で同意画面を出さない条件になる（使わないなら `--no-obo`）。

## Step 2: API 側の認可をコネクタに合わせる

対象テナントの署名・issuer・audience・有効期限を検証し、対象利用者の委任アクセストークンだけを受け付ける。
`appid` / `azp` と `scp` は実際のコネクタ経路で照合し、トークンのバージョンや値を一律に仮定しない。
既存 OAuth テンプレートの検証例では API アプリ自身がクライアントの v1 トークンに `User.Read` が入った。
これは Graph 用アクセストークンや `User.Read` の有無だけで API を許可してよいという意味ではない。

新規 API では、対象 API の委任スコープ、許可されたクライアント、利用者に許可された操作を照合する。
専用の委任スコープが必須の API では、[Microsoft の OBO 構成](https://learn.microsoft.com/microsoft-copilot-studio/advanced-custom-connector-on-behalf-of)に沿って
コネクタの OAuth クライアントと API のリソースを分ける。Step 1 の同一アプリ用スクリプトをそのまま使わず、
クライアントに対象 API の必要な委任権限だけを設定し、コネクタのリソースには API の Application ID URI を指定する。
既存テンプレートとの互換が必要な場合は、[既存構成の検証例](references/troubleshooting.md#2-api-が-401missing-scopeを返すcli-のトークンでは通る)と実トークンの契約を確認して選定する。

## Step 3: コネクタを作成する

```powershell
python .github/skills/update-skills/scripts/scaffold_from_template.py `
  --template .github/skills/custom-connector/templates/oauth-api --target <出力先> --dry-run
```

`connector/` の `paths` を API に合わせて書き換え、作成する（更新は `--connector-id <GUID>` を付ける）。
`info.title` は pac がコネクタ名に使うので英数字・ハイフン・アンダースコアだけにする（日本語は `description`）。

> **認証なしの公開サイト・公開 API**（Code Apps の CSP でブラウザから読めない外部ページ）は、テンプレート `public-site` を使い、
> `--secret-file` を付けずに作成する。Step 1・2 は不要で、Step 6 の plan は `mode: noauth`（同意なしで Connected）になる。
> ホスト固定・GET だけ・利用者の操作ごとに 1 ページの約束は [public-site.md](references/public-site.md)。
テンプレートの `apiProperties.json` は on-behalf-of が有効（`IsOnbehalfofLoginSupported: true` と `enableOnbehalfOfLogin: "true"`）。

```powershell
python .github/skills/custom-connector/scripts/deploy_connector.py --connector-dir <出力先>/connector `
  --secret-file .secrets/<name>.json --solution <solution> `
  --var API_HOST=<host> --var CONNECTOR_TITLE="<表示名>" --var PUBLISHER="<発行元>"
```

スクリプトは次を自動で行う。

1. 同じ API アプリで on-behalf-of を有効にした別コネクタが無いことを確かめる（あれば止まる）
2. `pac connector create / update` を実行し、Dataverse からコネクタ ID（`shared_…`）を読む
3. ランタイム側（PowerApps RP）に認証方式、クライアント、リソース URI、テナント、スコープ、リダイレクト、on-behalf-of が反映されたことを読み戻す（`[sync] ランタイム側に反映済み`）
4. コネクタ固有のリダイレクト URI を Entra アプリへ登録する

`--delegated-oauth` 経路は、API と分離したクライアントの設定を受け取り、**クライアント側**にコネクタ固有の
コールバックを登録・検証する。`--skip-redirect` は使わない。既存の OBO 構成を移行するコマンドではない。

最後に表示される `connector: shared_…` を以降で使う。

## Step 4: 接続を試し、ポリシー拒否がある場合だけ調べる

環境チェックの明示依頼がなければ、DLP の事前診断・分類変更を挟まず Step 5 へ進む。
接続またはデータソース追加がポリシー理由で拒否された場合だけ [admin の権限確認付き復旧](../admin/references/development-recovery.md) を使い、
対象コネクタとAPIホストのポリシー状態を必要範囲に限定して確認する。既存ポリシーに従う代替経路があれば先に試す。
Business / Non-business 分類の変更は、影響範囲を確認し、権限と管理者承認がある場合に限り dry-run → apply → 読み戻し → 元の操作を 1 回リトライする。
分類変更を無断で行わず、DLP を無効化・回避しない。変更権限や承認がない場合は、その変更だけを保留して必要なロール・承認者を示す。

## Step 5: 接続を作成する

新規接続では先に plan を作る。対象環境・接続所有者の認証と plan の内容を照合し、ハッシュの承認後に apply する。
plan はコネクタ定義を読み、OBO 対応なら `mode: obo` と表示する。

```powershell
python .github/skills/custom-connector/scripts/create_connection.py plan --environment <environment-id> `
  --connector <shared_…> --display-name "<表示名>"
python .github/skills/custom-connector/scripts/create_connection.py apply --plan .mcp/connection-plan.json --plan-hash <sha256>
```

apply は on-behalf-of 接続を作成し（名前はサーバーが `shared-<コネクタ>-<GUID>` の形で決める）、`Connected` を読み戻す。
すでに対象コネクタの正常な接続があれば、承認済みの接続を再利用し重複作成しない。

> OBO を予定していて plan が `mode: consent` なら、コネクタの OBO 設定とランタイムの同期結果を確認する。
> on-behalf-of を使えない API でブラウザ同意する方法、所有者にポータルで作ってもらう方法は [troubleshooting](references/troubleshooting.md#ブラウザで接続を作る方法on-behalf-of-を使えない場合) を参照。

## Step 6: 検証済み接続に専用の接続参照を作る

Code App ルートで、[認証運用](../code-apps/references/authentication-lifecycle.md)に沿って本手順の接続所有者を `PP_AUTH_ACCOUNT` に設定する。
`--check-auth` で npm 版 `pa` のアカウントと接続一覧の取得を確認してから、`Connected` の接続 ID を明示して作成する。

```powershell
python .github/skills/code-apps/scripts/deploy_code_app.py --check-auth
python .github/skills/code-apps/scripts/setup_connection_reference.py --api-id <shared_…> `
  --solution-name <solution> --prefix <prefix> --logical-name <reference> --connection-id <connection-id>
```

接続参照に未検証の ID は指定しない。バインドとソリューション所属を読み戻し、別コネクタの `.env` キー・参照は上書きしない。

## Step 7: 操作を呼んで確かめる

画面からの実行を検証する前に、接続経由で対象の操作を 1 回呼ぶ。値は表示せず、ステータスと応答の形だけを出す。
POST などは OpenAPI と同じ `--method` と合成の `--body` を指定する。

```powershell
python .github/skills/custom-connector/scripts/create_connection.py invoke --connector <shared_…> `
  --connection-name <接続名> --path <操作のパス>
```

`200` と契約どおりの応答、API の保護されたログで想定利用者からの呼び出しを確認する。
ランタイムの認証で単体実行を確認できなければ、別経路のトークンを流用せず未検証と記録し、Step 8 の Player で確認する。
Foundry モデルを呼び出す API の場合は、モデルのデプロイやコネクタ単体呼び出しだけで終わらず、
次の Step 8 で実際の Code Apps 画面から推論結果まで確認する（[Foundry Entra ID 標準経路とネットワーク強化オプション](../azure-infra/references/foundry-agent-code-apps.md)）。

## Step 8: Code Apps に追加して呼ぶ

```powershell
python .github/skills/code-apps/scripts/add_data_source.py --connector <shared_…> `
  --connection-ref <論理名> --solution-id <GUID> --as action
```

`src/generated/services/<Title>Service.ts` が生成され、OpenAPI の `operationId` がメソッドになる。
生成サービスは遅延読み込みにする（未追加でもビルドできる。realtime-speech の `token.ts` の方式）。
初回起動時にプレイヤーが「Allow &lt;アプリ&gt; to access your data?」を出したら、接続が「Connection Complete」と表示されることを確かめ、利用者本人が Allow する。

## Step 9: 後片付け

```powershell
python .github/skills/custom-connector/scripts/create_connection.py status --connector <shared_…>
python .github/skills/custom-connector/scripts/create_connection.py delete --connector <shared_…> --connection-name <name> --yes
```

検証用に作った接続は `delete` で消す（読み戻しで消えたことを確認する）。検証用のコネクタを作った場合も、
接続を消してから Dataverse の `connectors(<connectorid>)` を削除する（残すと本番コネクタの on-behalf-of が同期されない）。

## 検証チェックリスト

- [ ] 環境・ソリューション・接続・既存アプリ・API ホストを `.env` / API / CLI で解決し、質問を真の承認ブロッカーに限定した
- [ ] アプリに自分自身のスコープ・Graph `User.Read`・Azure API Connections の事前承認があり、シークレットは `.secrets/` にだけある
- [ ] 対象 API 向けの委任トークンを実コネクタ経由で検証し、未許可ユーザー・クライアントとアプリ専用トークンを拒否する
- [ ] `deploy_connector.py` が `[sync] ランタイム側に反映済み（on-behalf-of=有効）` とリダイレクト URI を表示した
- [ ] DLP 事前診断を行わず接続を試した。拒否された場合のみ最小範囲を診断し、必要な分類変更は承認後に読み戻した（拒否がなければDLP変更なし）
- [ ] 認証なしのコネクタは https・GET だけで、取得先の利用規約を確かめ、取得に失敗したときの代わりの入力（貼り付け）を用意した
- [ ] 接続が `Connected` になり、その接続 ID で接続参照のバインド・所属を読み戻した（OBO 対応時は承認済み plan を使用）
- [ ] 認証済みの実行で `200` と期待する応答を得て、API のログで想定利用者からの呼び出しを確認した
- [ ] Foundry連携では、デプロイ済み Code Apps の操作から Foundry の実推論と結果表示／保存までを E2E で確認した。未接続モックは完了扱いしていない
- [ ] 検証用の接続・コネクタを削除した
