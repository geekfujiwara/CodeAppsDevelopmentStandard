# Code Apps トラブルシューティング

Code Apps（TypeScript + React）開発で頻出する問題と対処法。

## チュートリアルの対象も暗い・矢羽へスクロールしない

全面 Radix Overlay による暗幕とスクロールロック、フォーカス復元によるスクロール上書き、
固定ヘッダー・非同期レイアウトを考慮しない枠計測が原因になる。
最初から [標準チュートリアル構成](tutorial-pattern.md) を使う。
恒久対策として `scripts/detect-tutorial-hazards.mjs` を通常の predeploy に組み込み、
スポットライトと Overlay・全面暗幕・ring/shadow 競合の既知パターンを検出する。
静的チェックでは実描画・スクロール完了は判定できないため、実プレイヤーの視覚検証も必要。

> 参考: このリファレンスは [Code Apps スキル一覧](../SKILL.md) から参照する想定です。関連資料や他のリファレンスは `SKILL.md` の冒頭一覧から確認できます。

---

## 1. Dataverse フィルターで GUID にシングルクォートを付けてはいけない

### 症状

`retrieveMultipleRecordsAsync` のフィルターでレコードが 0 件返る。エラーは出ない。

### 原因

Code Apps SDK の OData フィルターでは、GUID 値を文字列としてシングルクォートで囲むと一致しない。
Dataverse Web API / Code Apps SDK では、GUID 比較は **`eq guid-value`（クォートなし）** の形式で書くのが適切。
`eq 'guid-value'` のような書き方は GUID を文字列比較しているように見えやすく、Code Apps SDK では期待どおり動作しない。

### 例

```typescript
// ❌ レコードが返らない
filter: `_parentaccountid_value eq '${accountId}'`

// ✅ 正しい構文
filter: `_parentaccountid_value eq ${accountId}`
```

### 影響範囲

すべてのルックアップ列フィルター（`_xxx_value eq ...`）に共通。
`retrieveMultipleRecordsAsync` / `retrieveRecordAsync` 両方に適用される。

---

## 2. power.config.json の未使用 connectionReferences でデプロイ 400 エラー

### 症状

`pac code push` / `npx power-apps push` で HTTP 400 エラー。

### 原因

`power.config.json` の `connectionReferences` に、環境に存在しない接続参照
（削除済みフロー・Copilot Studio コネクタ等）が残っている。

### 対処

```jsonc
// power.config.json — 使用していない connectionReferences を削除
{
  "connectionReferences": {
    // ❌ 存在しないフロー接続 → 削除する
    // "workflowDetails": { ... }
  }
}
```

### 予防

コネクタやフローを削除した後は、`power.config.json` の `connectionReferences` から
対応エントリを手動削除すること。

---

## 3. pac code push のテレメトリエラーは無視可能

### 症状

デプロイ後に以下のエラーが出力される:
```
CliLogger: failed to initialize OneDS telemetry writer Error: Network request failed
```

### 判断基準

`App pushed successfully` が出力されていればデプロイは成功。
テレメトリ初期化のタイムアウトは pac CLI 内部の telemetry 送信の問題であり、アプリには影響しない。

---

## 4. OData FormattedValue でルックアップ表示名を取得する

### 課題

ルックアップ列（`_ownerid_value` 等）の ID だけでは表示名がわからない。
追加クエリで `systemuser` テーブルを引くのは N+1 問題になる。

### 解決策

`select` にルックアップ列名を含めると、SDK が自動的に OData アノテーションを返す。

```typescript
const result = await client.retrieveMultipleRecordsAsync(
  "opportunities",
  {
    select: ["opportunityid", "name", "_ownerid_value"],  // ← ルックアップ列を含める
    filter: `_parentaccountid_value eq ${accountId}`,
  },
);

const record = result.data[0];

// 表示名の取得
const ownerName = record["_ownerid_value@OData.Community.Display.V1.FormattedValue"];
// → "山田 太郎"
```

### 利用可能なアノテーション

| アノテーション | 内容 |
|---|---|
| `@OData.Community.Display.V1.FormattedValue` | ルックアップ先の表示名 |
| `@Microsoft.Dynamics.CRM.lookuplogicalname` | ルックアップ先のテーブル論理名 |

### 型定義の注意

TypeScript の interface にアノテーション付きプロパティを含める場合:
```typescript
export interface Opportunity {
  opportunityid: string;
  name: string;
  _ownerid_value?: string;
  "_ownerid_value@OData.Community.Display.V1.FormattedValue"?: string;
}
```

---

## 5. MDA レコードフォームへのリンク URL パターン

### 用途

Code Apps から Dynamics 365 / モデル駆動型アプリのレコードフォームを開くリンクを生成する。

### URL パターン

```
https://{org}.crm7.dynamics.com/main.aspx?pagetype=entityrecord&etn={entityLogicalName}&id={recordId}
```

### エンティティ論理名の対応表

| 表示名 | 論理名 |
|---|---|
| 取引先企業 | `account` |
| 営業案件 | `opportunity` |
| 提案製品 | `opportunityproduct` |
| サポート案件 | `incident` |
| 作業指示書 | `msdyn_workorder` |
| 顧客資産 | `msdyn_customerasset` |
| IoT アラート | `msdyn_iotalert` |
| 機能の場所 | `msdyn_functionallocation` |

### 実装例

```typescript
const MDA_BASE = "https://{org}.crm7.dynamics.com/main.aspx";

function getMdaUrl(entityLogicalName: string, recordId: string): string {
  return `${MDA_BASE}?pagetype=entityrecord&etn=${entityLogicalName}&id=${recordId}`;
}
```

> **Note**: `appid` パラメータを省略すると、ユーザーのデフォルト MDA で開く。
> 特定のアプリで開きたい場合は `&appid={app-guid}` を追加する。

---

## 6. Radix ScrollArea が flex-1 だけではスクロールしない

### 症状

`ScrollArea` に `flex-1` を指定しているのに、コンテンツがはみ出してもスクロールバーが表示されない。
コンテンツが見切れる。

### 原因

Radix ScrollArea は **高さが確定していないとスクロールが有効にならない**。
`flex-1` だけでは `min-height: auto`（コンテンツの自然高さ）が適用され、
ScrollArea はコンテンツ全体の高さまで膨張してしまう。

### 解決策

`h-0` を `flex-1` と併用する。`h-0` で min-height を 0 にリセットし、
flex-grow で親の余剰スペースに伸縮させることで、高さが確定しスクロールが有効になる。

```tsx
// ❌ スクロールが効かない
<div className="flex flex-col h-full">
  <div className="shrink-0">ヘッダー</div>
  <ScrollArea className="flex-1">
    <div>長いコンテンツ...</div>
  </ScrollArea>
</div>

// ✅ スクロールが正しく動作
<div className="flex flex-col h-full">
  <div className="shrink-0">ヘッダー</div>
  <ScrollArea className="flex-1 h-0">
    <div>長いコンテンツ...</div>
  </ScrollArea>
</div>
```

### 親コンテナの注意

親要素にも `overflow-hidden` を指定すること。
そうしないと ScrollArea が親を超えて膨張する場合がある。

```tsx
// 右カラム: overflow-hidden で高さを制約
<div className="flex-1 flex flex-col min-w-0 overflow-hidden">
  <ChatPanel />
</div>
```

### 恒久対策（テンプレート自体に混入していた同一バグを修正済み）

`templates/generic-base/src/components/sidebar.tsx` のナビゲーション `ScrollArea` が
`className="flex-1 overflow-visible"` になっており、本項目が警告する典型的な症状（サイドバーの
メニューが多いとスクロールできず下側の項目に到達できない）を scaffold 直後から再現する状態だった。
`overflow-visible` を `h-0` に置き換えて修正済み（ツールチップは `fixed` 位置指定のため祖先の
overflow 設定に影響されず、`h-0`化後も表示に問題は出ない）。新規プロジェクトはこの修正後の
テンプレートを scaffold するため同じ不具合は再発しない。

---

## 7. 長文メッセージはトランケート+展開トグルにする

### 症状

生の HTML やメールヘッダーなど、数千文字のメッセージがチャットバブルに展開され、
レイアウトが崩壊する（横にもはみ出す）。

### 解決策

200〜300文字で省略し、「全文を表示」/「折りたたむ」トグルを付ける。

```tsx
const MSG_TRUNCATE_LEN = 200;

function MessageBubble({ text, isUser }: { text: string; isUser: boolean }) {
  const [expanded, setExpanded] = useState(false);
  const isLong = text.length > MSG_TRUNCATE_LEN;

  return (
    <div className="rounded-2xl px-3 py-2 text-sm whitespace-pre-wrap break-words overflow-hidden ...">
      {isLong && !expanded ? (
        <>
          {text.slice(0, MSG_TRUNCATE_LEN)}…
          <button onClick={() => setExpanded(true)} className="text-xs ...">
            全文を表示
          </button>
        </>
      ) : (
        <>
          {text}
          {isLong && (
            <button onClick={() => setExpanded(false)} className="text-xs ...">
              折りたたむ
            </button>
          )}
        </>
      )}
    </div>
  );
}
```

### 適用場面

- Copilot Studio 会話トランスクリプトのチャット表示
- メール本文やツール呼び出し結果の表示
- JSON / HTML ペイロードの表示

---

## 8. orderBy は必ず配列で渡す（文字列不可）

### 症状

`retrieveMultipleRecordsAsync` が `{ success: false, error: {} }` を返し、
コンソールに以下のエラーが表示される:

```
Invalid operation parameters: orderBy must be an array of strings
```

### 原因

Code Apps SDK の `orderBy` パラメータは **文字列の配列** のみ受け付ける。
文字列を直接渡すとバリデーションエラーになり、クエリが実行されない。

### 例

```typescript
// ❌ 文字列 → バリデーションエラー
const result = await client.retrieveMultipleRecordsAsync(
  "opportunities",
  {
    select: ["opportunityid", "name"],
    filter: `_parentaccountid_value eq ${accountId}`,
    orderBy: "createdon desc",  // ← string はダメ
  },
);

// ✅ 配列 → 正常動作
const result = await client.retrieveMultipleRecordsAsync(
  "opportunities",
  {
    select: ["opportunityid", "name"],
    filter: `_parentaccountid_value eq ${accountId}`,
    orderBy: ["createdon desc"],  // ← string[] が必須
  },
);
```

### 補足

- 複数カラムでソートする場合: `orderBy: ["createdon desc", "name asc"]`
- TypeScript の型定義では `string[]` になっているが、コード補完時に文字列を渡しても tsc エラーにならないケースがあるため注意
- このエラーは HTTP 400 ではなく SDK 内部のバリデーションで発生するため、ネットワークタブには何も出ない

---

## 9. `$select` (select オプション) がカスタムテーブルで 0 件を返す

### 症状

`retrieveMultipleRecordsAsync` に `select` オプションを指定すると、
フィルター条件に一致するレコードが存在するにもかかわらず結果が 0 件になる。
`select` を省略すると正常にレコードが返る。

### 原因

一部のカスタムテーブル（特に Lookup 列が多い中間テーブルやリレーションテーブル）で、
Code Apps SDK が `$select` 付き OData クエリを正しく処理できないケースがある。
原因は SDK 内部の列名解決またはメタデータキャッシュに起因すると推測される。

### 影響を受けやすいテーブルの特徴

- カスタムの中間テーブル（N:N リレーション的な用途）
- Lookup 列が 3 つ以上あるテーブル
- ルックアップ値 (`_xxx_value`) をフィルター条件に使用している場合

### 回避策

```typescript
// ❌ select 指定で 0 件になる場合がある
const result = await client.retrieveMultipleRecordsAsync(
  "rcwr_resourceareapriorities",
  {
    select: ["rcwr_name", "_rcwr_resourceid_value", "_rcwr_territoryid_value"],
    filter: `_rcwr_territoryid_value eq ${territoryId} and rcwr_isactive eq true`,
    orderBy: ["rcwr_priority asc"],
  }
);

// ✅ select を省略して全列取得（確実に動作する）
const result = await client.retrieveMultipleRecordsAsync(
  "rcwr_resourceareapriorities",
  {
    filter: `_rcwr_territoryid_value eq ${territoryId} and rcwr_isactive eq true`,
    orderBy: ["rcwr_priority asc"],
  }
);
```

### 注意

- `select` を省略すると全列が返るため、レスポンスサイズが大きくなる。
  レコード数が少ないマスタ系テーブルでは問題にならないが、
  トランザクション系テーブルでは `top` と併用してレコード数を制限する。
- **標準テーブル**（`bookableresourcebookings` 等）では `select` が正常に動作する。
  問題が起きるのは主にカスタムテーブル。

---

## 10. pac code add-data-source が日本語 DisplayName で「Failed to sanitize string」エラー

### 症状

```
Failed to update database references: Failed to sanitize string 顧客一覧
```

`patch-nameutils.cjs` を適用し、`node -e` で検証しても PAC CLI で同じエラーが再現する。

### 原因

`patch-nameutils.cjs` は `node_modules/@microsoft/power-apps-actions/` 内の `nameUtils.js` を修正するが、
**`pac code add-data-source` は PAC CLI 内蔵の .NET ランタイム経由で別の `nameUtils.js` を実行する**。
PAC CLI の `.stage` ディレクトリ配下には複数バージョンが存在し、パッチの到達が不確実。

### 対処: テーブル表示名を一時的に英語に切り替え

```bash
# 1. API で DisplayName/DisplayCollectionName を英語に変更
python toggle_table_lang.py en

# 2. pac code add-data-source 実行
pac code add-data-source -a dataverse -t {prefix}_tablename

# 3. API で日本語に復元
python toggle_table_lang.py jp
```

### 前提

- `auth_helper.py` が設定済み（Dataverse API 認証）
- `toggle_table_lang.py` にプロジェクトのテーブル定義を記述済み

### 備考

- `npx power-apps add-data-source` が正常に使える環境ではこの問題は発生しない
  （`patch-nameutils.cjs` で解決できる）
- この問題が起きるのは `npx power-apps` がテナント不一致で使えず `pac code` を
  使わざるを得ない環境のみ

---

## 11. `pac code add-data-source` のサービスファイル生成（検証済 2026-06-15 — 修正）

### 2026-06-15 時点の検証結果

`pac code add-data-source -a dataverse -t {table}` は **フル生成**（Model + Service + index.ts）を行う。
以前のバージョンでは最小構成のみだった可能性があるが、現行版では `npx power-apps add-data-source` と同等の生成物が得られる。

### 生成されるファイル（pac code / npx power-apps 共通）

| ファイル | 生成 |
|---|---|
| `.power/schemas/dataverse/*.Schema.json` | ✅ |
| `.power/schemas/appschemas/dataSourcesInfo.ts` | ✅ |
| `src/generated/models/CommonModels.ts` | ✅ |
| `src/generated/models/{Table}Model.ts` | ✅ |
| `src/generated/services/{Table}Service.ts` | ✅ |
| `src/generated/index.ts` | ✅ |

### 推奨: 自前 DataverseService ラッパーの使用

生成された Service クラス（`Inv_productsService.create(...)` 等）はそのまま使えるが、
汎用 CRUD ラッパーを 1 ファイルで管理する方が TanStack React Query との統合が容易。
→ 詳細テンプレート: **build-reference.md Step 6**

---

## 12. `npx power-apps add-data-source` がテナント不一致で 403 エラー

### 症状

```
Error: Request failed with status code 403
```

`--org-url` を指定しても解消しない。内部トークンが別テナント（Power Platform 内部テナント `bffa0856...` 等）に向いている。

### 原因

`npx power-apps add-data-source` は PAC CLI とは**独立した認証コンテキスト**を持つ。
`pac auth create` で正しいテナントに認証していても、`npx power-apps` の内部キャッシュは別テナントのトークンを保持し続ける場合がある。

### 対処

```bash
# キャッシュ済みアカウントとアクティブアカウントを確認
npx power-apps auth-status

# 対象テナントのアカウントへ明示的に切り替える
npx power-apps auth-switch --account user@contoso.com

# 破壊的操作の前に、対象環境を読み取れることを確認
npx power-apps list-connections --environment-id {ENVIRONMENT_ID} --json
```

`logout` は全アカウントのキャッシュを削除するため、テナント切り替えには使わない。
切り替え後も解消しない場合に限り、移行時の代替手段として `pac code add-data-source` を使用する。
その場合、日本語サニタイズ問題には `toggle_table_lang.py` を適用する。

### CLI 0.13.0 での検証結果（2026-07-31）

- `auth-status` はキャッシュ済みアカウントとアクティブ状態を表示する。
- `auth-switch --account {UPN}` は他の npm CLI コマンドが使うアカウントを変更する。
- 非対話モードでは `--account` が必須。省略時の対話選択に依存しない。
- 実テナントでの最終確認は、切り替え後の `list-connections` が対象環境を返すことを確認してから `push` / `add-data-source` を実行する。

### 複数テナント切り替えの実測（2026-08-03）

CLI 0.13.0 のキャッシュに異なる2テナントのアカウントがある状態で、次を確認した。

1. `auth-status --json` は両アカウントを返し、片方だけを `isActive: true` と表示した。
2. 非アクティブ側を `auth-switch --account {UPN} --non-interactive --json` で指定すると、直後の `auth-status` で active が切り替わった。
3. 元の UPN を同じコマンドで指定すると active が復元された。

この検証では対象環境 ID が保存されていなかったため、環境を変更する `push` / `add-data-source` は実行していない。
実案件では上記の読み取り確認を挟み、対象環境とアカウントの組み合わせを確認してから実行する。

### 教訓

`npx power-apps` と `pac code` は認証基盤が異なる:
- `npx power-apps`: npm パッケージ独自のトークンキャッシュ（制御困難）
- `pac code`: PAC CLI 認証プロファイル（`pac auth list` で確認可能）

---

## 13. テンプレートファイル削除時に `use-theme.ts` が消える

### 症状

テンプレートの不要ページを削除する際に `Remove-Item "src/hooks/*" -Force` を実行すると、
`src/hooks/use-theme.ts` も削除され、ビルドが壊れる。

```
TS2307: Cannot find module '@/hooks/use-theme'
```

### 原因

テンプレートの `src/hooks/` ディレクトリにはプロジェクト共通の `use-theme.ts` が含まれている。
ワイルドカード削除で巻き添えになる。

### 対処

テンプレートのサンプルページを削除する際は、**ファイル単位で明示的に削除**する。
`src/hooks/use-theme.ts` は保護すること（変更禁止）。

```powershell
# ✅ 正しい: 個別ファイルを指定して削除
Remove-Item "src/pages/sample-list.tsx","src/pages/sample-detail.tsx","src/pages/kanban.tsx" -Force
Remove-Item "src/types/sample.ts" -Force

# ❌ 危険: ディレクトリごとワイルドカード削除
Remove-Item "src/hooks/*" -Force
```

---

## 14. SDK `executeAsync` が CSP でブロックされる

### 症状

`add-dataverse-api` で生成したサービス（WhoAmI 等）を呼ぶと空エラーが返る。

```typescript
const result = await WhoAmIService.Execute();
// → { success: false, error: {} }
```

ブラウザコンソールに CSP 違反: `Refused to connect to '...' because it violates the document's Content Security Policy`.

### 原因

Code Apps は iframe 内で `connect-src: 'none'` の CSP が適用される。
`executeAsync` は内部で `fetch()` を使用するため CSP でブロックされる。

### 対処

**postMessage ベースの SDK メソッドのみが CSP 安全**:

| メソッド | CSP 安全 | 用途 |
|---|---|---|
| `retrieveMultipleRecordsAsync` | ✅ | 一覧取得 |
| `retrieveRecordAsync` | ✅ | 単一レコード取得 |
| `createRecordAsync` | ✅ | レコード作成 |
| `updateRecordAsync` | ✅ | レコード更新 |
| `deleteRecordAsync` | ✅ | レコード削除 |
| `executeAsync` | ❌ | カスタムアクション（CSP ブロック） |
| `fetch()` 直接 | ❌ | 全て（CSP ブロック） |

`WhoAmI` が必要な場合は `systemuser` テーブルの `azureactivedirectoryobjectid` で
SDK `getContext().user.objectId`（Entra AAD Object ID）から systemuserid をマッピングする。

---

## 15. GUID 比較でフィルタが機能しない

### 症状

Lookup 列の `_xxx_value` でフィルタしても該当レコードが返らない。

```typescript
const myRecords = allRecords.filter(r => r._ownerid_value === currentUserId);
// → 常に空配列
```

### 原因

Dataverse API は GUID を大文字小文字混在で返す（例: `A1B2c3D4-...`）。
JavaScript の `===` 比較は大文字小文字を区別するため一致しない。

### 対処

```typescript
// ✅ 正しい: toLowerCase() で統一
const myRecords = allRecords.filter(
  r => r._ownerid_value?.toLowerCase() === currentUserId.toLowerCase()
);
```

すべての GUID 比較（`_resource_value`, `_userid_value`, `systemuserid` 等）で `.toLowerCase()` を適用する。

---

## 16. 初回デプロイコマンドの選択

### 症状

`npx power-apps push` が認証エラーで失敗する。

### 原因

npm CLI のアクティブアカウントが対象環境と異なる。

### 対処

**`auth-status` → `auth-switch` → `power-apps init` → `power-apps push` の順で実行する**:

```bash
# ✅ Step 1: npm CLI の実行アカウントを対象テナントへ切り替える
npx power-apps auth-status
npx power-apps auth-switch --account user@contoso.com

# ✅ Step 2: power.config.json を生成
npx power-apps init --environment-id {ENVIRONMENT_ID} --display-name "AppName"

# ✅ Step 3: ビルド＆初回デプロイ（solution-id は GUID）
npm run build
npx power-apps push --environment-id {ENVIRONMENT_ID} --solution-id {SOLUTION_ID}

# ⚠ power.config.json が未生成だと push は失敗する
#   エラー: "power.config.json is required to push an app"
```

### 備考

- npm CLI は独自の MSAL 認証を使用するため、PAC CLI のプロファイルではなく `auth-status` で確認する
- `power-apps push` は `npm run build` の成果物（`dist/`）を Power Platform にアップロードする
- `--environment-id` でターゲット環境、`--solution-id` でソリューション GUID を指定する
- 初回デプロイ後に `power.config.json` に `appId` が追記され、2回目以降は `--solution-id` を省略可能
- npm CLI で解消できない場合のみ `pac code init` / `push` を移行時の代替手段として使う

### npm CLI 0.13.0 実デプロイ検証（2026-08-03）

`samples/geek-expense` の一時コピーを Managed Environment と既存の unmanaged solution に対して検証した。

1. `npm install` → `auth-status` → `init` で `power.config.json` を生成
2. 接続参照を指定した `add-data-source` で Dataverse 生成コードを取得
3. `npm run deploy -- --solution-id {GUID}` で predeploy、TypeScript/Vite build、初回 push が成功
4. `power.config.json` に `appId` が保存され、`list-codeapps` で同じアプリを確認
5. 続けて引数なしの `npm run deploy` を実行し、同じ app ID への反復 push が成功

実ビルドで見つかった SDK 1.2.7 の型変更（structured operation options、`IOperationResult.data`、
`executeAsync` の operation object）と Recharts 3 の optional value はサンプルへ反映済み。

---

## 17. Dataverse ルックアップ書き込み時の odata.bind 形式エラー（0x80048d19）

### 症状

`createRecordAsync` / `updateRecordAsync` で HTTP 400 エラー:
```
code: 0x80048d19
message: "Error identified in Payload provided by the user for Entity..."
```

### 原因

ルックアップ列への書き込み時に **読み取り用のプロパティ名** を使ってしまっている。

- 読み取り時: `_geek_customerid_value` （アンダースコア付き）
- 書き込み時: `geek_customerid@odata.bind` （論理名 + @odata.bind）

### 例

```typescript
// ❌ 読み取り形式で書き込もうとする → 400 エラー
const data = {
  "_geek_customerid_value@odata.bind": `/accounts(${accountId})`,
};

// ✅ 正しい書き込み形式
const data = {
  "geek_customerid@odata.bind": `/accounts(${accountId})`,
};
```

### 汎用ルール

| 操作 | プロパティ形式 | 例 |
|---|---|---|
| 読み取り（select / filter） | `_logicalname_value` | `_geek_customerid_value` |
| 書き込み（create / update） | `logicalname@odata.bind` | `"geek_customerid@odata.bind": "/accounts(guid)"` |

### 注意

- `@odata.bind` の値は **相対 URI**（`/tablename(guid)` 形式）
- 複数のルックアップ列を書き込む場合、すべてのルックアップで同じルールが適用される
- Web API ドキュメントでは `_field_value` はリードオンリーと明記されている

---

## 18. FormModal の保存ボタンが動かない — DOM 操作パターンの罠

### 症状

`FormModal` コンポーネントの保存ボタンをクリックしても、子コンポーネントの submit ロジックが発火しない。

### 失敗パターン（やってはいけない）

```typescript
// ❌ 1. hidden submit ボタン + getElementById
<button type="submit" id="hidden-submit" style={{ display: 'none' }} />
// → Radix Dialog が Portal レンダリングするため getElementById で見つからない

// ❌ 2. form.requestSubmit()
document.getElementById('my-form')?.requestSubmit()
// → 同上。Dialog 内の要素は document.body 直下の Portal にマウントされる

// ❌ 3. formId + HTMLFormElement
<form id={formId}> + <button type="submit" form={formId}>
// → React 19 + Radix Portal で form 属性の関連付けが機能しない
```

### 正解パターン: React Ref で関数を渡す

```typescript
// 親コンポーネント
const submitRef = useRef<(() => void) | null>(null);

<FormModal
  onSave={() => { submitRef.current?.() }}
>
  <MyForm submitRef={submitRef} onSubmit={handleSubmit} />
</FormModal>

// 子コンポーネント（<form> 要素は使わない）
function MyForm({ submitRef, onSubmit }) {
  const [data, setData] = useState(initialData);

  const doSubmit = () => {
    onSubmit(data);
  };

  // ref に submit 関数を登録
  submitRef.current = doSubmit;

  return (
    <div className="space-y-4">
      {/* form fields - <form> タグ不要 */}
    </div>
  );
}
```

### なぜこのパターンが正しいか

1. **Radix Dialog は Portal レンダリング** — Dialog 内のコンテンツは React ツリー外のDOMノードに配置されるため、`getElementById` / `form` 属性によるリンクが機能しない
2. **React の単方向データフロー** — DOM 操作ではなく、state と ref で制御するのが React の設計思想
3. **`<form>` 要素は不要** — ブラウザのフォーム submit イベントに依存せず、JavaScript で直接データを収集・送信する

---

## 19. ScrollArea がモーダル内でスクロールしない

### 症状

`@radix-ui/react-scroll-area`（shadcn/ui の `ScrollArea`）をモーダル内に配置しても、コンテンツが溢れた時にスクロールしない。

### 原因

ScrollArea は内部で独自のスクロールバーを描画するため、親要素の高さ計算が複雑になる。  
Flexbox レイアウト内で `flex-1` を指定しても、`min-height: 0` がないと高さが確定せずスクロールが発生しない。

### 解決策: ネイティブ overflow を使う

```tsx
// ❌ ScrollArea — モーダル内で動作しない場合が多い
<ScrollArea className="flex-1">
  <div className="px-6 py-6">{children}</div>
</ScrollArea>

// ✅ ネイティブ overflow — 確実に動作する
<div className="flex-1 overflow-y-auto min-h-0">
  <div className="px-6 py-6">{children}</div>
</div>
```

### ポイント

- `flex-1` + `min-h-0` + `overflow-y-auto` の3点セットが必須
- `min-h-0` がないと Flexbox が子要素の高さをそのまま伸ばしてしまいスクロールが発生しない
- モーダル全体を `flex flex-col max-h-[90vh]` にし、ヘッダー/フッターに `flex-shrink-0` を付ける

---

## 20. SelectTrigger がグリッドレイアウトで文字溢れする

### 症状

`SelectTrigger` がグリッドセル内で横幅を超えて拡がり、レイアウトが崩れる。選択値が長いテキストの場合にセルからはみ出す。

### 原因

shadcn/ui デフォルトの `SelectTrigger` は `w-fit` + `whitespace-nowrap` が設定されているため、  
コンテンツ幅に応じて無制限に拡がる。

### 修正

```tsx
// SelectTrigger コンポーネントの className を修正
// ❌ w-fit + whitespace-nowrap + line-clamp-1
// ✅ w-full + min-w-0 + truncate

<SelectPrimitive.Trigger
  className={cn(
    // w-full で親幅に従う
    "flex w-full items-center justify-between gap-2 ...",
    // 子要素の値テキストを truncate
    "*:data-[slot=select-value]:min-w-0 *:data-[slot=select-value]:truncate",
    className
  )}
>
```

### ポイント

- `w-full` で親コンテナの幅に収まるようにする
- `*:data-[slot=select-value]:min-w-0` + `truncate` で値テキストを省略表示
- CSS Grid の子要素は `min-width: 0` を明示しないとオーバーフローする（Grid の仕様）

---

## 21. `createBrowserRouter` で初期画面が 404 になる（検証済 2026-05-28）

### 症状

Power Apps にデプロイ後、アプリを開くと初期画面が 404（Not Found）になる。
サイドバーのメニューをクリックするとデータは表示されるが、初回ロード時のみ 404。

### 原因

Power Apps は Code Apps を **iframe 内**の独自パス（`powerplatformusercontent.com`）でホストする。
`createBrowserRouter` は History API を使うため、ブラウザの実際のパスが `/dashboard` ではなく
Power Apps ホストのパスになり、ルーティングが一致しない。

### 対処

**`createHashRouter` を使用する**。URL フラグメント（`#/dashboard`）を使うためホストパスに依存しない。

```typescript
// ❌ Power Apps iframe 内で 404 になる
import { createBrowserRouter, Navigate } from "react-router-dom";
export const router = createBrowserRouter([...]);

// ✅ Hash ルーティングで確実に動作
import { createHashRouter, Navigate } from "react-router-dom";
export const router = createHashRouter([...]);
```

### 補足

- サイドバーの `NavLink` の `to` プロパティはそのまま（`/dashboard` 等）で動作する
- `createHashRouter` は Power Pages でも必須（同じ理由）
- ディープリンクの `basename` 設定は不要になる

## 25. Dataverse に接続できない / データが空で返る（検証済 2026-06-15）

### 症状

Power Apps にデプロイ後、アプリは表示されるがテーブルのデータが一切取得できない。
ブラウザコンソールに明確なエラーは出ず、クエリが空配列を返すか、
`TypeError: client.retrieveMultipleRecordsAsync is not a function` になる。

### 原因

`getClient()` を **引数なしで呼んでいる**。

`@microsoft/power-apps/data` の `getClient` は `dataSourcesInfo` が **必須引数**:

```typescript
// SDK 型定義（node_modules/@microsoft/power-apps/dist/data/powerAppsData.d.ts）
export declare function getClient(dataSourcesInfo: DataSourcesInfo): DataClient;
```

引数なしだと SDK がデータソース情報を持たず、Power Apps ランタイムとの postMessage 通信が確立されない。

### 原因パターン

**パターン A**: `vite-env.d.ts` に手動で `declare module "@microsoft/power-apps/data"` を書いている

```typescript
// ❌ vite-env.d.ts で SDK の型を上書きしてしまう
declare module "@microsoft/power-apps/data" {
  interface PowerAppsClient {
    get(url: string): Promise<Response>;
    post(url: string, options?: RequestInit): Promise<Response>;
  }
  export function getClient(): PowerAppsClient;  // ← 引数なしで定義
}
```

→ TypeScript が SDK の正式な `.d.ts` より `vite-env.d.ts` を優先し、`getClient()` が引数なしで型チェックを通ってしまう。
→ 実行時に `DataClient` ではなく `undefined` が返り、Dataverse に接続不可。

**パターン B**: 古いドキュメントのコードをそのまま使用

```typescript
// ❌ 旧パターン: 引数なし + 生 HTTP メソッド
const client = getClient();
const result = await client.get(`inv_products?$select=inv_name`);
```

→ `DataClient` には `get` / `post` / `patch` メソッドは存在しない。
→ SDK 公式の `retrieveMultipleRecordsAsync` / `createRecordAsync` 等を使用すること。

### 対処

**① `vite-env.d.ts` から SDK 手動型宣言を削除:**

```typescript
// ✅ CSS モジュール宣言のみ残す
declare module "*.css" {
  const content: string;
  export default content;
}
```

**② `dataverse-service.ts` で `getClient(dataSourcesInfo)` を使用:**

```typescript
import { getClient } from "@microsoft/power-apps/data";
import type { IOperationOptions } from "@microsoft/power-apps/data";
import { dataSourcesInfo } from "../../.power/schemas/appschemas/dataSourcesInfo";

const client = getClient(dataSourcesInfo);

export const DataverseService = {
  async GetItems<T>(dataSourceName: string, options?: IOperationOptions): Promise<T[]> {
    const result = await client.retrieveMultipleRecordsAsync<T>(dataSourceName, options);
    if (!result.success) throw result.error;
    return result.data ?? [];
  },
  // CreateItem, UpdateItem, DeleteItem も同様
};
```

**③ Hook で OData 文字列ではなく IOperationOptions オブジェクトを使用:**

```typescript
// ❌ OData クエリ文字列
DataverseService.GetItems("inv_products", "$select=inv_name&$orderby=inv_name asc");

// ✅ IOperationOptions オブジェクト
DataverseService.GetItems<Product>("inv_products", {
  select: ["inv_productid", "inv_name"],
  orderBy: ["inv_name asc"],
});
```

---

## 15. サイドバーの幅がページ遷移で崩れる（検証済 2026-05-28）

### 症状

サイドバーのメニューをクリックすると、サイドバーの幅が不安定に変化する。
ページによってはサイドバーが極端に狭くなったり広がったりする。

### 原因

サイドバーが Flex レイアウト内に固定幅なしで配置されている場合、
コンテンツの量に応じて flex アイテムとして伸縮してしまう。

### 対処

**サイドバーを `fixed` ポジション + 固定幅（`w-64`）にする。**
メインコンテンツは `ml-64` でサイドバー分のオフセットを確保する。

```tsx
// ❌ flex 内に幅指定なしで配置 → ページ遷移で幅が崩れる
<div className="flex flex-1">
  <Sidebar />
  <div className="flex-1">
    <Outlet />
  </div>
</div>

// ✅ fixed + 固定幅 → 安定したレイアウト
<aside className={cn(
  "fixed top-16 bottom-0 z-40 flex flex-col border-r border-border bg-background transition-all duration-300 overflow-y-auto",
  isCollapsed ? "w-16" : "w-64",
)}>
  <nav>...</nav>
</aside>

<div className={cn(
  "flex-1 flex flex-col transition-all duration-300",
  isCollapsed ? "md:ml-16" : "md:ml-64"
)}>
  <Outlet />
</div>
```

### ポイント

- `fixed` にすることでフロー外に配置され、メインコンテンツの幅計算に影響しない
- 折りたたみ時は `w-16`（アイコンのみ表示）
- モバイル時はオーバーレイ + スライドイン（`-left-64 md:left-0`）
- メインコンテンツは `md:ml-64` / `md:ml-16` で左マージンを付ける

---

## 16. `useMutation` の `onSuccess` で変数を参照できない（検証済 2026-05-28）

### 症状

`useMutation` の `onSuccess` コールバック内で mutation に渡した変数（ID 等）にアクセスできず、
`undefined` エラーやキャッシュ無効化が不正確になる。

### 原因

`onSuccess` の第1引数は mutation の**レスポンスデータ**であり、入力変数ではない。
入力データ（送信した ID やペイロード）は第2引数 `variables` で取得する。

### 対処

```typescript
// ❌ 第1引数だけ使おうとして variables にアクセスできない
useMutation({
  mutationFn: ({ id, data }) => updateRecord(id, data),
  onSuccess: (result) => {
    // result は API レスポンス。id が取れない
    queryClient.invalidateQueries({ queryKey: ["record", result.id] }); // undefined!
  },
});

// ✅ 第2引数 variables で入力データにアクセス
useMutation({
  mutationFn: ({ id, data }: { id: string; data: UpdateInput }) => updateRecord(id, data),
  onSuccess: (_data, variables) => {
    queryClient.invalidateQueries({ queryKey: ["record", variables.id] });
  },
});
```

### `onSuccess` コールバックの引数

| 引数 | 型 | 内容 |
|---|---|---|
| 第1引数 `data` | `TData` | `mutationFn` の戻り値（API レスポンス） |
| 第2引数 `variables` | `TVariables` | `mutate()` に渡した入力データ |
| 第3引数 `context` | `TContext` | `onMutate` が返した値（楽観的更新用） |

---

## 17. Power Apps プラットフォームのコンソール警告は無視してよい

### 症状

Power Apps 上でアプリを開くとブラウザコンソールに以下のような警告が大量に表示される:

```
Warning: React.createElement: type is invalid -- expected a string or a class/function...
Warning: componentWillReceiveProps has been renamed, and is not recommended for use...
```

### 原因

これらは Power Apps ホストシェル（`es6.webplayer-host-ui.js` / `@fluentui` コンポーネント）から
出力されるものであり、**自アプリのコードが原因ではない**。

### 判断基準

| ソース | 対応 |
|---|---|
| `es6.webplayer-host-ui.js` / `powerapps-client.js` | ✅ 無視 |
| `@fluentui/react` / `office-ui-fabric-react` | ✅ 無視（Power Apps シェル由来） |
| 自アプリの chunk（`index-xxx.js`） | ❌ 調査必要 |

### 対処

ブラウザ DevTools のコンソールフィルタでソースを確認する。
Power Apps プラットフォーム由来の警告はアプリの動作に影響しないため修正不要。

---

## 18. cmdk (Combobox) の `onSelect` が値を小文字化する

### 症状

shadcn/ui の `Combobox`（内部で cmdk ライブラリを使用）で、選択した値が小文字に変換される。
大文字小文字が混在する ID やスキーマ名でフィルタが一致しなくなる。

### 原因

cmdk ライブラリの `CommandItem` の `onSelect` コールバックは、
内部で `value.toLowerCase()` を適用した値を引数として渡す。

```tsx
// ❌ callback arg は小文字化されている
<CommandItem
  value="MyAgent_Schema"
  onSelect={(val) => {
    // val === "myagent_schema" ← 小文字化されている！
    onValueChange(val);
  }}
/>
```

### 解決策

コールバック引数を使わず、`options` 配列から元の `value` を参照する。

```tsx
// ✅ option.value をそのまま使う
<CommandItem
  value={option.value}
  onSelect={() => {
    onValueChange(option.value);  // ← 元の大文字小文字を保持
  }}
/>
```

### 影響範囲

- `src/components/ui/combobox.tsx` の `onSelect` ハンドラ
- Combobox を使用しているすべてのページ（エージェント選択、テリトリー選択等）
- Dataverse のスキーマ名は大文字小文字混在（例: `geek_MyAgent`）のため、この問題を踏みやすい

---

## 19. 連続文字列（HTML / URL）が `break-words` で折り返せない

### 症状

ユーザーが HTML コードや長い URL を入力した場合、チャットバブルやテーブルセルから
テキストがはみ出す。`whitespace-pre-wrap` + `break-words` を指定しても効果がない。

### 原因

`overflow-wrap: break-word`（Tailwind の `break-words`）は、
**単語の区切り（スペース）がある前提** で折り返しを行う。
`<div class="very-long-unbroken-html-string-without-spaces">` のように
スペースが一切ないテキストでは折り返されない。

### 解決策

`break-all` + `overflow-hidden` + `min-w-0` の 3 点セットを使う。

```tsx
// ❌ スペースのない長文が折り返されない
<div className="whitespace-pre-wrap break-words">
  {longUnbrokenText}
</div>

// ✅ 任意の位置で折り返し + はみ出し防止
<div className="whitespace-pre-wrap break-all overflow-hidden min-w-0">
  {longUnbrokenText}
</div>
```

### 各クラスの役割

| クラス | 役割 |
|---|---|
| `break-all` | 単語の途中でも折り返す（`word-break: break-all`） |
| `overflow-hidden` | はみ出したコンテンツを非表示にする（安全弁） |
| `min-w-0` | flex 子要素のデフォルト `min-width: auto` をリセット。これがないと flex コンテナがコンテンツ幅まで広がる |

### 適用場面

- チャットメッセージバブル（ユーザー入力に HTML/URL が含まれうる場合）
- インラインテーブルのテキストセル
- ツール呼び出し結果の表示パネル

---

## 22. デプロイ後にアセット（CSS / JS / フォント）が 404 になる（検証済 2026-06-15）

### 症状

`pac code push` / `npx power-apps push` でデプロイ後、アプリを開くと白画面。
ブラウザの DevTools ネットワークタブで CSS・JS・フォントファイルがすべて 404。

### 原因

`vite.config.ts` に `base: "./"` が未設定。デフォルトの `base: "/"` では、
ビルド出力の HTML が `/assets/index-xxx.js` のようなルート相対パスでアセットを参照する。
Power Apps はアプリを `powerplatformusercontent.com` の深いサブディレクトリでホストするため、
ルート相対パスでは正しいファイルに到達できない。

### 対処

```typescript
// vite.config.ts
export default defineConfig({
  base: "./",  // ← 必須: 相対パスでアセットを参照
  // ...
})
```

### 確認方法

ビルド後に `dist/index.html` を開き、`<script>` と `<link>` のパスを確認する。

```html
<!-- ❌ base 未指定 → ルート相対パス → 404 -->
<script type="module" src="/assets/index-xxx.js"></script>

<!-- ✅ base: "./" → 相対パス → 正しく解決 -->
<script type="module" src="./assets/index-xxx.js"></script>
```

→ 詳細: [ビルドリファレンス Step 2](build-reference.md)

---

## 23. `@microsoft/power-apps` の `Failed to resolve module specifier` エラー（検証済 2026-06-15）

### 症状

デプロイ後、ブラウザコンソールに以下のエラーが表示されアプリが起動しない:

```
Uncaught TypeError: Failed to resolve module specifier "@microsoft/power-apps".
Relative references must start with either "/", "./", or "../".
```

### 原因

`vite.config.ts` の `rollupOptions.external` に `@microsoft/power-apps` が含まれている。
`external` に指定されたパッケージはバンドルに含まれず、ビルド出力に
`import { getClient } from "@microsoft/power-apps/data"` のようなベアモジュール指定子が残る。
ブラウザはインポートマップなしではベアモジュール指定子を解決できない。

### 対処

```typescript
// vite.config.ts
build: {
  rollupOptions: {
    // ❌ @microsoft/power-apps を external にしてはならない
    // external: ["@microsoft/power-apps"],

    output: {
      manualChunks: (id) => {
        if (id.includes('node_modules')) {
          // ✅ @microsoft/power-apps は vendor に含める
          return 'vendor'
        }
      },
    },
  },
},
```

### 補足

`@microsoft/power-apps` はルートエクスポート（`"."`）を提供していない。
インポートは必ずサブパスを指定する:

```typescript
// ❌ ビルドエラー: "." is not exported
import { getClient } from "@microsoft/power-apps";

// ✅ サブパスインポート
import { getClient } from "@microsoft/power-apps/data";
import { getContext } from "@microsoft/power-apps/app";
```

→ 詳細: [ビルドリファレンス Step 2](build-reference.md)

---

## 24. WOFF2 フォントが Power Apps ストレージプロキシで破損する（検証済 2026-06-15）

### 症状

デプロイ後、ブラウザコンソールに以下の警告が表示される:

```
Failed to decode downloaded font: .../assets/geist-latin-wght-normal-xxx.woff2
OTS parsing error: Size of decompressed WOFF 2.0 is less than compressed size
```

テキストは表示されるが、カスタムフォント（Geist 等）がフォールバックフォントに置き換わる。

### 原因

Power Apps のストレージプロキシ（`powerplatformusercontent.com/powerapps/appruntime/.../storageproxy/...`）が
WOFF2 バイナリファイルを配信する際に、Content-Encoding やバイナリ処理の不整合でファイルが破損する場合がある。

### 対処

1. **システムフォントを使う（推奨）**: カスタム WOFF2 フォントの代わりに OS 標準フォントを使用する。

```css
/* index.css — システムフォントスタック */
:root {
  --font-sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
    "Helvetica Neue", Arial, "Noto Sans JP", sans-serif;
}
```

2. **CDN フォントを使う**: Google Fonts 等の CDN から読み込む（CSP の `font-src` 追加が必要）。

3. **許容する**: フォント破損は視覚的な問題のみ。アプリの機能には影響しない。ブラウザはシステムフォントにフォールバックする。

### 影響範囲

- `@fontsource/geist` 等の npm フォントパッケージ
- `public/` や `assets/` に配置した `.woff2` / `.woff` ファイル
- `.ttf` / `.otf` でも同様の問題が発生する可能性がある

---

## 25. サンプルを流用すると `styles/index.pcss` / `plugins/plugin-power-apps.ts` が欠落しビルド失敗（検証済 2026-06-15）

### 症状

テンプレート scaffold を経ずにサンプル（`samples/geek-*`）の `src/` だけを別プロジェクトにコピーして開発を始めると、
`npm run build` が以下のいずれかで失敗する:

```
[@tailwindcss/vite:generate:build] Can't resolve '../styles/index.pcss' in '.../src'
```

```
error TS2307: Cannot find module './plugins/plugin-power-apps' or its corresponding type declarations.
```

### 原因

テンプレートが scaffold するファイルのうち、**`src/` の外にあるファイルがコピー漏れする**。

| ファイル | 参照元 | 役割 |
|---|---|---|
| `styles/index.pcss` | `src/index.css` の `@import "../styles/index.pcss"` | Tailwind v4 テーマ（CSS Variables 一式） |
| `plugins/plugin-power-apps.ts` | `vite.config.ts` の `import { powerApps, POWER_APPS_CORS_ORIGINS } from "./plugins/plugin-power-apps"` | Vite 開発サーバー用プラグイン（**`apply: "serve"` の dev 専用**） |

`plugin-power-apps.ts` は `apply: "serve"` のため**本番ビルドの実行には不要**だが、
`vite.config.ts` の `import` 文がトップレベルにあるため、ファイルが存在しないとビルドが起動しない。

### 対処

1. **正攻法**: テンプレートから scaffold し、含まれる `styles/` と `plugins/` を残したまま `src/` を実装する
   （サンプルをそのまま出発点にしない → [新規テーマ開始チェックリスト](new-theme-checklist.md)）。
2. **既にサンプルを流用してしまった場合**: 不足ファイルをサンプルから補完する。
   - `styles/index.pcss` … 任意のサンプル（`samples/geek-*/styles/index.pcss`）からコピーし、配色を調整
   - `plugins/plugin-power-apps.ts` … 任意のサンプル（`samples/geek-*/plugins/plugin-power-apps.ts`）からコピー（中身は全テーマ共通）

### 予防

テンプレートが scaffold するインフラは `src/` だけではない。
プロジェクト直下の **`styles/` `plugins/` `vite.config.ts` `index.html`** も含めて一式で扱う。

---

## 26. `DataSourcesInfo` 型は `@microsoft/power-apps` からエクスポートされない（検証済 2026-06-15）

### 症状

`src/lib/dataSourcesInfo.ts` を手書きする際に型注釈を付けようとすると、import がすべて失敗する:

```
error TS2307: Cannot find module '@microsoft/power-apps' ...          // ルート import
error TS2305: Module '"@microsoft/power-apps/data"' has no exported member 'DataSourcesInfo'.
```

### 原因

`@microsoft/power-apps`（v1.2.2）は **`DataSourcesInfo` という型を公開エクスポートしていない**。
`/data` サブパスが公開するのは `getClient` / `IOperationOptions` / `IOperationResult` / `DataClient` のみ。
内部型（`IDataSourceInfo` 等）は `internal/...` にあり、公開 API として import すべきではない。

### 対処（推奨）: 生成ファイルをそのまま re-export する

`src/lib/dataSourcesInfo.ts` で型を手書きせず、SDK が生成した `dataSourcesInfo` を再エクスポートする。
型は生成オブジェクトから推論されるため、手書きの型注釈は不要。

```typescript
// src/lib/dataSourcesInfo.ts
import { dataSourcesInfo } from "../../.power/schemas/appschemas/dataSourcesInfo";

export default dataSourcesInfo;
```

フロー/コネクタや SDK で追加できないテーブルを足す場合のみ spread する:

```typescript
import { dataSourcesInfo as powerInfo } from "../../.power/schemas/appschemas/dataSourcesInfo";

export default {
  ...powerInfo,
  // SDK の add-data-source で追加できなかったテーブル/コネクタのみここに足す
};
```

### どうしても型注釈が必要な場合

`getClient` の引数型から導出する（公開 API の範囲で完結する）:

```typescript
import { type getClient } from "@microsoft/power-apps/data";
type DataSourcesInfo = Parameters<typeof getClient>[0];
```

→ 関連: [データソースパターン](data-source-patterns.md)

## 27. カラムの多い一覧がページ全体からはみ出す（ページ番号ボタン氾濫 + 横スクロール未格納）（検証済 2026-07-29）

### 症状

`ListTable` を使う一覧画面（列数が多い・件数が多い）で、次の 2 つの見た目崩れが同時に起きる。

1. 総ページ数ぶんの番号ボタン（`1 2 3 ... 30` 等）が全部並び、ページネーション行がカード幅からはみ出す。
2. カラム数が多くテーブルの内容幅が画面幅を超えると、テーブル内で横スクロールする代わりに**ページ全体**が横に伸びてしまう（ヘッダー・サイドバーごと横スクロールが発生する、またはレイアウトが崩れる）。

### 原因

1. `list-table.tsx` のページネーションが `Array.from({ length: totalPages }, ...)` で **全ページ番号を無条件描画**していたため、ページ数が増えるとボタン列がそのまま伸び続けていた。
2. `src/pages/_layout.tsx` のメインコンテンツ側（サイドバーと横並びの `flex` アイテム）に `min-w-0` が付いていなかった。Flex アイテムは既定で `min-width: auto` となり、中の `<table>`（`white-space: nowrap` で内容ぶん伸びる）を最小限まで縮められない。その結果、`Table` コンポーネント自身が持つ `overflow-x-auto`（`src/components/ui/table.tsx`）が効かず、はみ出しが祖先のフレックスコンテナ（＝ページ全体）まで伝播してしまう。

### 対処（恒久対策・`list-table.tsx` と `_layout.tsx` 双方に適用）

**1. ページ番号ボタンを先頭/末尾/現在ページ±1＋省略記号に限定する**（`list-table.tsx`）:

```tsx
// handlePageChange の直後に追加
const getPageNumbers = (current: number, total: number): (number | "ellipsis")[] => {
  const delta = 1
  const range: number[] = []
  const withDots: (number | "ellipsis")[] = []
  let last: number | undefined

  for (let i = 1; i <= total; i++) {
    if (i === 1 || i === total || (i >= current - delta && i <= current + delta)) {
      range.push(i)
    }
  }
  for (const i of range) {
    if (last !== undefined) {
      if (i - last === 2) withDots.push(last + 1)
      else if (i - last > 2) withDots.push("ellipsis")
    }
    withDots.push(i)
    last = i
  }
  return withDots
}
```

```tsx
// ページ番号ボタンの描画（Array.from(...) を置き換える）
<div className="flex items-center gap-1">
  {getPageNumbers(currentPage, totalPages).map((page, idx) =>
    page === "ellipsis" ? (
      <span key={`ellipsis-${idx}`} className="w-8 h-8 flex items-center justify-center text-muted-foreground">
        <MoreHorizontal className="h-4 w-4" />
      </span>
    ) : (
      <Button key={page} variant={currentPage === page ? "default" : "outline"} size="sm"
        onClick={() => handlePageChange(page)} className="w-8 h-8 p-0">
        {page}
      </Button>
    )
  )}
</div>
```

`lucide-react` の import に `MoreHorizontal` を追加すること。

**2. `_layout.tsx` のメインコンテンツ側フレックスチェーンに `min-w-0` を通す**:

```tsx
// ❌ min-w-0 が無いと、中の横長テーブルがページ全体を押し広げる
<div className={`flex-1 flex flex-col transition-all duration-300 relative z-0 ${isCollapsed ? 'md:ml-16' : 'md:ml-64'}`}>
  <main className="flex-1 flex flex-col overflow-visible">
    <div className="flex-1 p-6 max-w-full">
      <Outlet />
    </div>
  </main>
</div>

// ✅ min-w-0 を通すことで Table 自身の overflow-x-auto が効き、テーブル内だけで横スクロールする
<div className={`flex-1 flex flex-col min-w-0 transition-all duration-300 relative z-0 ${isCollapsed ? 'md:ml-16' : 'md:ml-64'}`}>
  <main className="flex-1 flex flex-col min-w-0 overflow-visible">
    <div className="flex-1 min-w-0 p-6 max-w-full">
      <Outlet />
    </div>
  </main>
</div>
```

`TableHead` / `TableCell` は既定で `whitespace-nowrap` のため、`min-w-0` さえ通せば列は折り返さず、テーブルの外枠（`rounded-md border` を包む `Table` コンポーネントの `overflow-x-auto`）だけがスクロールコンテナになる。ヘッダー・サイドバーの幅は変わらない。

> **恒久対策済み**: `components/list-table.tsx` の `getPageNumbers`（ページ番号限定表示）と `pages/_layout.tsx` の `min-w-0` チェーンとして全 20 サンプルに適用済み（`scripts/_patch_table_overflow.py` で一括適用、適用後にスクリプト自体は削除）。新規スキャフォールド時もこの2点を含めること。

→ 関連: [コンポーネントカタログ](component-catalog.md#listtable-の列定義)、[プレデプロイレビュー](pre-deploy-review.md)
---

## 28. `pac code push -s` を後から付けてもソリューションに入らない（検証済 2026-06-15）

### 症状

`pac code push -env {ENVIRONMENT_ID} -s {SOLUTION_NAME}` は成功する（`App pushed successfully`）のに、
Power Apps ポータルのソリューションにアプリが出てこない。Dataverse を直接見ても存在しない。

```
pac env fetch --xml "<fetch><entity name='canvasapp'>...</entity></fetch>"
→ canvasapps({APP_ID}) Does Not Exist
```

### 原因

Power Apps API 上のアプリの `almMode` が `Environment` になっている。
`almMode` が `Solution` に切り替わるのは **`power.config.json` の `appId` が未割当の初回 push のみ**。
既に `Environment` で作られたアプリは、後から `-s` を付けても無視される。
`pac code init` にソリューション指定オプションは無い（`-env / -n / -d / -b / -f / -a / -l / -c`）。

### 対処

- **予防（正常系）**: ソリューションを先に用意し、**最初の `pac code push` から必ず `-s {SOLUTION_NAME}` を付ける**。
- **復旧**: Power Apps ポータル → 対象ソリューション → **既存の追加 → アプリ → コード アプリ** で手動追加する
  （[Learn: ALM for code apps](https://learn.microsoft.com/en-us/power-apps/developer/code-apps/how-to/alm)）。
  CLI での復旧手段は 2026-06 時点で存在しない。

→ 関連: [ソリューション ALM](solution-alm.md)

---

## 29. 接続参照のソリューション コンポーネント種別は環境ごとに違う（10132 / 10121 など。検証済 2026-10-07）

### 症状

Dataverse Web API で接続参照をソリューションへ追加しようとすると失敗する。

```
AddSolutionComponent (ComponentType: 10029)
→ Cannot add CustomAPIResponseProperty ... does not exist
```

別の環境で検証した `10132` を固定値にしても、環境によっては失敗する（2026-10-07、ある環境の接続参照は `10121`）。

```
AddSolutionComponent (ComponentType: 10132)
→ Invalid component type provided
```

作成時の追加失敗を握りつぶすと、接続参照はソリューションの外に残り、ソリューション内の既存 CR も見つけられない（同じ種別で検索するため、再実行のたびに CR が増える）。

`pac` でも失敗する。

```
pac solution add-solution-component -ct 10029
→ The provided Component Type Id (10029) is not known
```

### 原因

- 接続参照（`connectionreference`）の `componenttype` は、**その環境のエンティティの `ObjectTypeCode`**（10000 以上は環境ごとに採番される）。`10132` も `10121` も「ある環境での値」で、固定値にできない。`10029` は `CustomAPIResponseProperty`。
- 値は `EntityDefinitions(LogicalName='connectionreference')?$select=ObjectTypeCode` で取得する。
- `pac solution add-solution-component` は**数値を受け付けない**。`--componentType` には**型名**を渡す。

### 対処

```powershell
# Web API（数値）: スクリプトが ObjectTypeCode を取得して使い、最後にソリューションに入ったことを読み戻す
# （入っていなければ NG で止まる）
python .github/skills/code-apps/scripts/setup_connection_reference.py

# pac（型名）
pac solution add-solution-component -sn {SOLUTION_NAME} -c {CONNECTION_REFERENCE_ID} -ct connectionreference
```

> `RemoveSolutionComponent` は `ComponentId` パラメータを受け付けない（`is not a valid parameter`）。
> 誤って追加した接続参照の除去はポータル（ソリューション → 対象行 → 削除 → このソリューションから削除）で行う。

→ 関連: [ソリューション ALM](solution-alm.md)

---

## 30. `npx power-apps` と `pac` は認証キャッシュが別（更新 2026-07-31）

### 症状

`pac auth list` では正しい環境にサインイン済みなのに、npm CLI 側だけ失敗する。

```
npx power-apps list-connections
→ ServiceToServiceEnvironmentNotFound / 403
```

### 原因

`@microsoft/power-apps` の npm CLI は **PAC CLI とは独立した認証キャッシュ**を持つ。
別テナントのアカウントが残っていると、環境 ID が解決できずテナント不一致エラーになる。

### 対処

```powershell
npx power-apps auth-status
npx power-apps auth-switch --account {UPN}
npx power-apps list-connections --environment-id {ENVIRONMENT_ID} --json
```

対象アカウントが一覧にない場合のみ `login --account {UPN}` で追加する。`logout` は全キャッシュ削除なので切り替えには使わない。

> `npx power-apps list-connection-references` は応答が返らずハングすることがある。
> 接続参照の確認は `pac code list-connection-references -env {DATAVERSE_URL} -s {SOLUTION_ID}` を使う。

---

## 31. CLI オプションの落とし穴（検証済 2026-06-15）

| 症状 | 原因 | 対処 |
|---|---|---|
| `npx power-apps delete-data-source --data-source x` → `unknown option` | フラグ名が違う | `-n` / `--data-source-name`（`--force` で確認スキップ） |
| `pac solution list --json \| ConvertFrom-Json` が日本語名で失敗 | PowerShell の既定コンソールが cp932 | `[Console]::OutputEncoding = [Text.Encoding]::UTF8` を先に実行 |
| `pac env fetch --xml "... top='50' ..."` が拒否される | ページング属性と `top` は併用不可 | `count='50'` を使う |
| `pac code init` / `add-data-source` が `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING)` を出す | libuv のシャットダウン時ノイズ | 無害。終了コード 0 なら無視してよい |
| `power-apps init` が `power.config.json` 生成後に同じ assertion を出して終了コード 1 | CLI 0.13.0 の Windows 終了処理 | `power.config.json` の内容を確認し、後続の `add-data-source` が成功すれば初期化済みとして継続する |
| `add-data-source` / `list-codeapps --environment-id ...` が `unknown option` | CLI 0.13.0 は help と実装が不一致 | `init` 後のプロジェクトで `--environment-id` を外し、`power.config.json` の環境を使う |
| `-cr {未存在の論理名}` → `Failed to resolve connection ID for reference` | 接続参照は自動作成されない | 先に [setup_connection_reference.py](../scripts/setup_connection_reference.py) を実行 |


---

## 32. `count: true` の件数が 5000 で止まる／ページャの総ページ数がずれる（検証済 2026-08-04）

### 症状

- `retrieveMultipleRecordsAsync` に `count: true` を渡して取得した `result.count` が、
  実際のレコード数（5000 件超）に関わらず常に `5000` になる。
- 上記の `count` を総ページ数計算（`Math.ceil(count / pageSize)`）にそのまま使うと、
  実際にはまだ後続ページが存在するのに最終ページ扱いになり、途中でデータが見えなくなる。
- ページ移動のたびに `count: true` を送っていると、一覧の初期表示・ページ切替が体感で遅くなる。

### 原因

1. Dataverse の `@odata.count` アノテーションはプラットフォーム側で 5000 件が上限。
   結果セットが 5000 件を超えていても `count` は `5000` を返す（SDK の型定義コメントにも明記）。
2. `count` を「正確な総件数」として `totalPages` 計算に使い続けると、5000 件超のテーブルで
   実際のページ数と表示上のページ数が食い違う。
3. `count: true` は `@odata.count` の集計コストが毎回乗るため、全ページ取得時に指定すると
   不要なオーバーヘッドになる。

### 対処（恒久対策: [データソースパターン「ページングと総件数」](data-source-patterns.md#ページングと総件数count-true5000-件上限)）

1. `count === 5000` のときは実件数として表示せず「5000+ 件」「5000 件以上」と明示する。
2. レコード数が 5000 件を超える可能性がある画面では、総件数ページャ（ページ番号 + 総ページ数）ではなく
   `skipToken` による「次へ」方式に切り替える。総ページ数を前提にした UI を作らない。
3. `count: true` は総件数キャッシュがない場合（初回取得または検索条件変更時）のみ送り、以降のページ取得では
  省略して取得済みの総件数を再利用する（React Query の `keepPreviousData` と併用）。

> **恒久対策済み**: `data-source-patterns.md` の「ページングと総件数」節に、
> `count: true` の実装例・5000 件上限の UI 表現・`skipToken` への切り替え基準・
> 総件数キャッシュ方針を追加済み。新規の一覧実装時はこの節を必ず参照すること。

→ 関連: [データソースパターン](data-source-patterns.md#ページングと総件数count-true5000-件上限)、[コンポーネントカタログ](component-catalog.md#listtable-の列定義)

---

## 33. MultiSelectPicklist で 400 エラーになる／選択状態が復元されない

### 症状

- `createRecordAsync` / `updateRecordAsync` で MultiSelectPicklist を保存すると HTTP 400 になる。
- すべての選択を解除して保存すると 400 になる。
- 取得した値が文字列のままで、チェックボックスまたはマルチセレクト UI の選択状態が復元されない。

### 原因

Dataverse Web API は MultiSelectPicklist を `"100,200,300"` のようなカンマ区切り文字列で扱うが、
生成 TypeScript 型と UI state は `number[]` で扱う。配列をそのまま書き込む、列クリア時に空文字列
（`""`）を送る、または取得値を deserialize せず UI に渡すと、上記の問題になる。

### 対処

`@microsoft/power-apps/data` の SDK ヘルパーを service 層の境界で使う。対象の論理列名を
`const MULTISELECT_FIELDS = [...] as const` としてテーブルごとに一元管理し、次を徹底する。

1. `list` / `get` の戻り値を UI に返す直前に `deserializeMultiSelectPicklistFields` で変換する。
2. `create` / `update` の SDK 呼び出し直前に `serializeMultiSelectPicklistFields` で変換する。
3. 空配列（`[]`）は **`null` に serialize され、列をクリアする**。空文字列は送らない。

`serializeMultiSelectPicklistFields` は入力を破壊せずシャローコピーを返す。対して
`deserializeMultiSelectPicklistFields` は in-place で変換するため、取得したレコードに適用してから
UI state に渡す。

```typescript
import {
  deserializeMultiSelectPicklistFields,
  serializeMultiSelectPicklistFields,
} from "@microsoft/power-apps/data"

const MULTISELECT_FIELDS = ["{prefix}_categories"] as const

const recordForUi = deserializeMultiSelectPicklistFields(record, MULTISELECT_FIELDS)
const payload = serializeMultiSelectPicklistFields(formState, MULTISELECT_FIELDS)
```

→ 関連: [データソースパターン](data-source-patterns.md#multiselectpicklist複数選択列)、
[コンポーネントカタログ](component-catalog.md#multiselectpicklist-の選択-ui)

---

## 34. scaffold 直後に詰まる 3 点（検証済 2026-08-10、更新 2026-08-23）

`generic-base` を degit して `npm install` した直後、手順どおりに進めても止まる箇所が 3 つある。
いずれもコードの問題ではなく、テンプレート／ドキュメント側の不整合。

### 34.1 `npx power-apps` が `could not determine executable to run`

```
npm error could not determine executable to run
```

`@microsoft/power-apps` **1.2.12 以降で `@microsoft/power-apps-cli` が依存から削除された**。
旧テンプレートの SDK バージョン範囲 `^1.0.17` でも 1.2.12 以降が解決されるため、
CLI と `power-apps` bin がインストールされず `npx power-apps` を実行できない。

```bash
npm install @microsoft/power-apps@latest
npm install -D @microsoft/power-apps-cli@latest
```

2026-08-23 時点の検証済み最新版は SDK 1.3.0 / CLI 1.0.0。
`templates/generic-base/package.json` と全サンプルへ反映済みで、`scripts/validate_sample.py` は
テンプレートを基準に SDK / CLI の両方を検証する。
古いテンプレートから作ったプロジェクトでは手動で足す。

### 34.2 CLI 0.13.0 で `npx power-apps push --environment-id` が `unknown option`

```
error: unknown option '--environment-id'
```

CLI 0.13.0 はhelpに表示した `--environment-id` を実行時に拒否する。
CLI 1.0.0 では `push` / `add-data-source` / `list-codeapps` のhelpに同オプションがあり、最新版では環境IDを明示する。

```bash
npx power-apps push --environment-id {ENVIRONMENT_ID} --solution-id {SOLUTION_ID_GUID}   # 初回
npx power-apps push                                     # 2 回目以降
```

0.13.0を使い続ける場合は `--environment-id` を外し、`power.config.json` の環境を使う。
→ [CLI リファレンス](cli-reference.md#グローバルオプション)

### 34.3 `npm run predeploy` が `.env の ENV_ID が未設定` で落ちる

`scripts/pre-deploy-check.mjs` の必須キーは **`ENV_ID`** だが、
`references/.env.example` は `ENVIRONMENT_ID` を案内している。
両方を同じ値で `.env` に置くのが確実。

```env
ENVIRONMENT_ID=00000000-0000-0000-0000-000000000000
ENV_ID=00000000-0000-0000-0000-000000000000
```

---

## 35. Python ヘルパースクリプトが `.env` を読まない／`UnicodeEncodeError` で落ちる（検証済 2026-08-10）

### 症状

```
DATAVERSE_URL が .env に設定されていません（または --environment-id を指定）
```

プロジェクト直下に `.env` があり、そこで `cd` しているのに読まれない。

```
UnicodeEncodeError: 'cp932' codec can't encode character '\u2705' in position 0
```

### 原因

- `check_code_apps_environment.py` などは **スクリプト自身の親ディレクトリ**を遡って `.env` を探す
  （`for _p in _SCRIPT_DIR.parents:`）。カレントディレクトリは見ない。
  スキルをリポジトリ外から参照して実行すると、プロジェクトの `.env` に到達しない。
- 日本語 Windows の既定コンソールは cp932 なので、`✅` / `⚠️` を含む出力で例外になる。

### 対処

プロセス環境変数として渡し、出力エンコーディングを UTF-8 に固定する。

```powershell
$env:DATAVERSE_URL  = "https://<org>.crm.dynamics.com"
$env:TENANT_ID      = "<tenant-guid>"
$env:PYTHONIOENCODING = "utf-8"
python <skill>/scripts/check_code_apps_environment.py --environment-id <env-guid>
```

`--environment-id` のように引数で渡せるものは引数を優先する。


---

## 36. Dataverse の JSON 列をそのまま描画して "Minified React error #31" で落ちる（検証済 2026-08-10）

### 症状

一覧は表示できるのに、行をクリックして詳細モーダルを開いた瞬間に画面が真っ白になる。

```
Minified React error #31; Objects are not valid as a React child
(found: object with keys {path})
```

### 原因

Memo 列に格納した JSON を `JSON.parse` した結果を、そのまま JSX に埋め込んでいる。
生成元によって同じフィールドが文字列だったりオブジェクトだったりするため、
サンプルデータでは動いても本番データで落ちる。
（例: ツール呼び出しの `arguments` が `"{\"path\":\"...\"}"` のときと `{ path: "..." }` のときがある）

### 対処

描画の直前で必ず文字列へ正規化するヘルパーを通す。列の型を信用しない。

```typescript
export function formatToolArguments(value: unknown): string {
  if (value === null || value === undefined) return ""
  if (typeof value === "string") return value
  try { return JSON.stringify(value) } catch { return String(value) }
}
```

型定義側も `arguments?: unknown` にしておくと、生の値を JSX へ渡した時点で
TypeScript が気付いてくれる。

---

## 37. `power-apps push` 後もブラウザが古いバンドルを表示する（検証済 2026-08-10）

### 症状

ビルドと push は成功しているのに、プレイヤーで開くと修正前の挙動のまま。
画面上部に「このアプリの古いバージョンを使用しています。更新してください」の
バナーが出ることがある。

### 原因

Power Apps プレイヤーが直前のバンドルをキャッシュしている。

### 対処

バナーの「更新」を押すか、プレイヤー URL を再読み込みする。
Playwright で検証する場合は `page.reload()` ではなく `page.goto(playerUrl)` の方が確実。

なお、プレイヤーはアプリを **入れ子の iframe**
（`*.environment.api.powerplatformusercontent.com`）で描画するため、
自動操作は `page.frameLocator(...)` 経由で行う。
行クリックが "element is not stable" でタイムアウトするときは
`.click({ force: true })`、同名ボタンが複数あるときは `{ exact: true }` を使う。

### 追記: push 出力の新しい URL で開き直しても古いままのことがある（検証済 2026-09-05）

`pa app push` が出力する **新しい `hint=` / `sourcetime=` 付き URL** を、
まっさらなページ（`forceNew: true`）で開いても古いバンドルが配信されることがある。
このとき画面上部には英語で次のバナーが出る。

```
You're using an old version of this app. Refresh to use the latest version.
```

バナーの「Refresh」を押すのが唯一の確実な解決で、**URL を変えても効かない**。
ただしこのバナーはプレイヤーのシェル側（iframe の外）にあり、
`locator.click()` は `Element is outside of the viewport` でタイムアウトする。
`force: true` でも失敗するため、**DOM イベントを直接発火**させる。

```javascript
await page.evaluate(() => {
  const b = [...document.querySelectorAll('button')].find(x => x.innerText.trim() === 'Refresh')
  b && b.dispatchEvent(new MouseEvent('click', { bubbles: true }))
})
await page.waitForTimeout(15000)
```

検証順序は次のとおり。

1. `pa app push` の出力 URL を `forceNew: true` で開く
2. **バナーの有無を必ず確認する**（無ければそのまま検証してよい）
3. 出ていれば上記 `dispatchEvent` で Refresh
4. ナビゲーションのラベルなど「変わったはずの箇所」を `innerText` で確認してから本題の検証に入る

画面を削除した場合の確認は、削除したパスへ
`location.hash = "#/<削除したパス>"` で遷移して 404 になることまで見る。
ナビから消えているだけではルート定義が残っている可能性がある。

## 38. ダッシュボードの KPI カードを押しても「何も起きない」（検証済 2026-08-13）

### 症状

「要確認 12 件」のような KPI カードをクリックしても画面が変わらないように見える。
また KPI が 6 枚あると縦を占有し、下のグラフが初期表示で見えない。

### 原因

- クリックで同じページの**最下部**にドリルダウン領域を開く実装だった。開いてはいるが
  スクロールしないと見えないため、ユーザーからは無反応と区別できない。
- KPI カードが既定パディング（`py-6`）＋ `text-3xl` のまま `lg:grid-cols-3` で 2 段になっていた。

### 対処

1. 押せる KPI は `<Link to="/turns?view=attention">` にして**一覧画面へ遷移**させる。
   押せることが分かるよう矢印アイコンとホバー色を付け、遷移先の無い KPI はリンクにしない。
2. 遷移先は `useSearchParams` でクエリを読み、**タブの初期選択**に反映する（件数バッジ付き、`replace: true`）。
3. KPI は `py-3 px-3` + `text-xl` に詰め、`grid-cols-2 sm:grid-cols-3 lg:grid-cols-6` で 1 行に並べる。
4. 「要確認」の判定は `src/lib/` に置いてダッシュボードと一覧で共有する（閾値の二重定義を避ける）。

**恒久対策済み**: `scripts/pre-deploy-check.mjs` のチェック 9 が、リンクに書いたクエリキーを
どの画面も `useSearchParams().get()` で読んでいない場合に警告する。
書き方は [デザインパターン「ダッシュボードは『数字 → 一覧』の導線として作る」](design-pattern.md)。

## 39. 既存テーブルに列を追加したのに `Could not find a property named '...'`（検証済 2026-08-13）

### 症状

セットアップスクリプトで列を追加し、`EntityDefinitions(...)/Attributes` にも列が見えているのに、
アプリからの読み取りが次のエラーで落ちる。

```json
{"error":{"code":"0x80060888","message":"Could not find a property named 'geek_conversation' on type 'Microsoft.Dynamics.CRM.geek_evalturn'."}}
```

### 原因

列の作成（Metadata API）と、Web API が公開する `$metadata` の更新は別。**発行していないと
`$metadata` が古いまま**なので、実体はあるのに `$select` / `$filter` から見えない。
待っても直らない。テーブルを新規作成した直後は自動で発行されるため、
「最初は動いたのに、あとで足した列だけ見えない」という形で出る。

### 対処

列を追加するスクリプトの**最後に必ず発行を入れる**。テーブル新規作成のときだけでなく、
既存テーブルへの列追加でも必要。

```powershell
# 発行しないと Web API の $metadata が古いままで、追加した列を $select しただけで落ちる
Invoke-Dataverse POST "PublishAllXml" -Body @{} | Out-Null
```

```python
api_post("PublishAllXml", {})
```

発行後は `?$select=<新しい列>&$top=1` を 1 回叩いて、200 が返ることを確認してからアプリを触る。

## 40. アプリから積んだ評価ジョブが待機中／実行中のまま進まない（検証済 2026-08-13）

### 症状

コマンドセンターで「再実行」を押すとジョブ行は増えるのに、実行履歴の状態が変わらない。
あるいは一度 `実行中` になったまま、いつまで経っても `完了` にならない。

### 原因

- **消化する常駐側が居ない。** アプリはキュー行を作るだけなので、拾って回す常駐プロセスを
  作っていなければ待機中のまま溜まる。開発者PCのタスクスケジューラは、ユーザーが押した
  ボタンの受け皿にはならない
- **常駐側を Always On の無いプランに置いている。** App Service の Free/Shared は
  `alwaysOn` を設定できず、アイドルでワーカーごとアンロードされる。走行中のジョブは
  `実行中` のまま取り残される
- **待機中しか拾わない実装。** 取り残された行を誰も戻さないので、永久に復旧しない

### 対処

1. 常駐ワーカー（`BackgroundService` など）を用意し、**Always On が有効なプラン**に置く
2. 拾う前に孤児を回収する。進捗更新で `modifiedon` が動くのを利用し、
   `status eq 実行中 and modifiedon lt (now - 15分)` を待機中へ戻す
3. 進捗は数件ごとに書き戻す。書き戻し間隔が長いと、正常なジョブまで孤児と誤判定される

### 確認

`geek_evaljobs` を `requestedon desc` で数件引き、`status` / `targetcount` / `donecount` が
進むことを見る。`donecount` が止まったまま `modifiedon` だけ古くなっていれば、ワーカーが死んでいる。

---

## 41. `power-apps share` が principal／権限／環境エラーになる（検証済 2026-08-23）

### 症状・原因・対処

| 症状 | 主な原因 | 対処 |
|---|---|---|
| principal が存在しない、または解決できない | メールアドレスの誤記、別テナントのユーザー、サービスプリンシパルの application/client ID を指定した | 対象テナントのユーザーメールまたは Entra **object ID** を使う。サービスプリンシパルも object ID を指定する |
| 共有操作が forbidden／権限不足になる | CLI のアクティブアカウントにアプリ共有権限がない | `npx power-apps auth-status` で主体を確認し、アプリ所有者または共有可能な権限を持つアカウントへ `auth-switch` する |
| コマンドは成功したが意図した環境で共有されない、またはアプリが見つからない | `power.config.json` と対象環境が違う、push と share で `--environment-id` が不一致 | push と share の両方に同じ `--environment-id` を明示し、実行前に `auth-status` と `power.config.json` を確認する |
| `--access` が拒否される、または過剰な編集権限を付けた | `play` / `edit` 以外を指定した、通常利用者へ `edit` を指定した | 値は `play` または `edit` のみ。既定は `play` とし、`edit` は共同開発者など必要な主体だけに分離する |

CI/CD では `--non-interactive --json` を付け、終了コードが 0 のときだけ後続処理へ進む。
principal 一覧を環境別変数として管理し、開発環境の object ID を本番環境へ流用しない。

**恒久対策済み**: [CLI リファレンスの `share`](cli-reference.md#share) に最小権限・環境明示・自動化の
標準を集約し、`scripts/validate_cli_reference.py` が CLI help と主要オプション／実行例の整合を検証する。

## 42. Badge に動的な値を複数連結すると長文でカードからはみ出す（検証済 2026-08-27）

### 症状

一覧・詳細のカードに `<Badge>KPI: {name} +{value}{unit}</Badge>` のように複数の動的な値を
連結して表示すると、KPI 名や説明文が長い場合にバッジの横幅がカード幅を超えてはみ出す。

### 原因

shadcn の `Badge`（`components/ui/badge.tsx`）は既定で `whitespace-nowrap shrink-0 w-fit` を
持つ。ステータス等の**固定・短文の enum ラベル**（`{STATUS_LABEL[...]}` のような単一の式）を
1 行で見せるための設計であり、複数の式を連結した**可変長の合成テキスト**（名前＋数値＋単位など）を
入れると、`flex-wrap` の親の中でもバッジ自体が縮まずカード外にはみ出す。

### 対処

可変長の値を連結して表示するバッジには、個別に折り返し用のクラスを追加する。

```tsx
<Badge variant="secondary" className="max-w-full h-auto whitespace-normal break-words text-left">
  KPI: {c.kpiName} +{c.value}{c.unit}
</Badge>
```

**恒久対策済み**: `scripts/pre-deploy-check.mjs` のチェック 7d が、`<Badge>` の子要素に `{...}` 式が
2 つ以上連結され、かつ `className` に `max-w-full` / `truncate` / `break-words` / `whitespace-normal` /
`line-clamp` のいずれも無い箇所を警告する（enum の単一ラベル表示は式が 1 つのため誤検出しない）。

## 43. ルックアップ列を `_value` 注釈なしで `$filter` に使うと 400 エラーが空リストとして握りつぶされる（検証済 2026-08-27）

### 症状

「プロジェクトから直接 KPI を紐づけたのに、詳細画面に何も表示されない」というように、
Dataverse へは正しく保存されているのに一覧画面には何も表示されない。ブラウザの開発者ツールを
開くと `$filter=geek_aicoeprojectid eq <GUID>` へのリクエストが **400** で失敗している。

### 原因

Dataverse Web API では、ルックアップ（単一値ナビゲーションプロパティ）列を等価比較でフィルタする場合、
列の論理名をそのまま使う `geek_aicoeprojectid eq <GUID>` は **無効な OData 構文**で 400 になる。
`_geek_aicoeprojectid_value eq <GUID>`（`_value` 注釈付き）でなければならない。

さらに悪いことに、`DataverseService.ListRecords` は失敗時に `throw` するが、呼び出し側が
`const { data = [] } = XXX.useList(...)` と既定値付きで受けているため、**エラーが握りつぶされて
「データ 0 件」の空状態としてそのまま描画される**。コンソールを見ない限り、機能が全く動いていない
ことに気づけない。

### 対処

ルックアップ列で `$filter` する場合は必ず `entities.ts` の `LOOKUP_VALUE.xxx`（`_${COL.xxx}_value`）を使う。

```tsx
// ❌ 400 エラーになり、UI では「データ0件」に見える
ProjectTasks.useList({ filter: `${COL.projectId} eq ${id}` })

// ✅ 正しい書き方
ProjectTasks.useList({ filter: `${LOOKUP_VALUE.projectId} eq ${id}` })
```

**恒久対策済み**: `scripts/pre-deploy-check.mjs` のチェック 10 が、`filter:` テンプレートリテラル内で
`${xxxId} eq` の形式（`Id` で終わる補間かつ `_value` 注釈や `LOOKUP_VALUE` 経由でないもの）を検出し、
デプロイをブロックする（誤検出を避けるため `LOOKUP_VALUE.*` や既に `_value` で終わる式はスキップする）。

## 44. 半円ゲージのパーセント表示をアークに重ねると読みづらい（検証済 2026-08-27）

### 症状

RadialBarChart で作った半円（スピードメーター）ゲージで、達成率の数字を `absolute inset-0` で
チャートの上に重ねて表示すると、特に値が小さい/大きいときにアークの線と数字が重なって読みづらい。

### 原因

`cy="100%"` で中心をコンテナ下端に置く半円ゲージは、アークの両端がちょうどコンテナ下端中央に
集まる。そこへ `absolute` + `items-end justify-center` で数字を重ねると、アークの線がまさに
数字の描画位置を通過し、視覚的に重なる。

### 対処

数字をチャートに重ねず、チャートの**下に通常のブロック要素として**並べる（`absolute` を使わない）。

```tsx
<div className="w-full max-w-[220px] aspect-[2/1]">
  <ResponsiveContainer width="100%" height="100%">...</ResponsiveContainer>
</div>
<span className="text-2xl font-bold">{pct}%</span>
```

## 45. 詳細画面にチャート/テーブルを後から追加すると初期の `max-w-2xl` で窮屈になる（検証済 2026-08-27）

### 症状

シンプルなテキストフィールドのみを前提に `max-w-2xl`（672px）で作った詳細画面に、後からドーナツ
グラフ＋テーブルのような横に並べるセクションを追加すると、テーブルが折り返せず横スクロール
バーが出る、チャートとテーブルが窮屈に見えるなど「なんか細い」印象になる。

### 原因

詳細ページは基本的にテキスト中心のフォームとして `max-w-2xl` を初期値にしがちだが、チャートや
テーブルなど横幅を要する要素を追加する際にこの制約を見直さないと、コンテンツ量に対してコンテナが
狭すぎる状態になる。

### 対処

チャート/テーブルを含むセクションを追加する時点で、詳細ページの最大幅を `max-w-4xl`〜`max-w-5xl`
程度に広げる。あわせて、2 カラムにする `grid-cols-[...]` のブレークポイントも `lg:` ではなく
`xl:` にするなど、コンテナ幅とセットで見直す（狭い時は縦積みのままにして横スクロールを避ける）。

---

## 46. `npx power-apps` が `could not determine executable to run` になる

### 症状

これまで動いていた手順どおりに実行しても、どのサブコマンドでも同じエラーしか出ない。

```
npm error could not determine executable to run
```

`npm ls @microsoft/power-apps-cli` では CLI が正しくインストールされている。

### 原因

`@microsoft/power-apps-cli` 1.0.x で **bin 名が `power-apps` から `pa` にリネームされ、
コマンドが group 化された**。`npx` は「そのパッケージの bin に旧名が無い」としか言えないため、
エラーメッセージからは原因が読み取れない。

| 旧 | 新 |
|---|---|
| `npx power-apps init` | `npx pa app init` |
| `npx power-apps push` | `npx pa app push` |
| `npx power-apps share` | `npx pa app share` |
| `npx power-apps add-data-source` | `npx pa app add data-source` |
| `npx power-apps auth-status` / `auth-switch` | `npx pa auth status` / `npx pa auth switch` |
| `npx power-apps list-connections` | `npx pa connection list` |

全対応表は [CLI リファレンスの旧コマンド対応表](cli-reference.md#旧コマンド対応表)。

### 対処

```bash
npx pa --help        # bin 名と group 一覧を確認
npx pa app --help    # app group のサブコマンドを確認
```

`package.json` の `scripts.deploy` を新コマンドへ更新する。

```jsonc
{
  "scripts": {
    "deploy": "npm run build && npm run predeploy && npx pa app push"
  }
}
```

### 恒久対策（実装済み）

`scripts/pre-deploy-check.mjs` の**チェック 11** が、`node_modules/@microsoft/power-apps-cli/package.json`
の `bin` キーを読み、`package.json` の `scripts.*` が呼んでいる `npx <name>` が実在する bin か、
かつ `pa` の場合に `app` group が付いているかを検証して失敗させる。
`npm run predeploy` を通せば、CLI を上げた直後にコマンド名の不一致を検出できる。

---

## 47. 生成された `MicrosoftDataverseService` に `GetNextPageWithOrganization` が無い

### 症状

CLI を 1.0.x に上げて `npx pa app add data-source` をやり直したあと、既存のページング処理がビルドできない。

```
error TS2551: Property 'GetNextPageWithOrganization' does not exist on type 'MicrosoftDataverseService'.
```

### 原因

CLI 1.0.x の生成物から `GetNextPage*` 系のヘルパーメソッドが削除された。
ページングは `ListRecordsWithOrganization` の **`$skiptoken` 引数**で行う設計に変わっている。

`ListRecordsWithOrganization` は**位置引数**である点に注意する。

```ts
ListRecordsWithOrganization(
  organization, entityName, prefer?, accept?, x_ms_odata_metadata_full?,
  MSCRM_IncludeMipSensitivityLabel?, $select?, $filter?, $orderby?, $expand?,
  fetchXml?, $top?, $skiptoken?, partitionId?
)
```

### 対処

`@odata.nextLink` から `$skiptoken` を取り出して次ページを要求するループを、薄いラッパーとして実装する。
無限ループを避けるため上限ページ数と「トークンが変化しなければ打ち切る」条件を必ず入れる。

```ts
// src/data/dataverse-client.ts
const MAX_PAGES = 20;

function readSkipToken(nextLink: string | undefined): string | null {
  if (!nextLink) return null;
  return new URL(nextLink, ORGANIZATION).searchParams.get("$skiptoken");
}

export async function listAll(
  entitySetName: string,
  options: { select?: string; filter?: string; orderBy?: string; top?: number } = {},
): Promise<Record<string, unknown>[]> {
  const rows: Record<string, unknown>[] = [];
  let skipToken: string | undefined;

  for (let page = 0; page < MAX_PAGES; page += 1) {
    const res = await MicrosoftDataverseService.ListRecordsWithOrganization(
      ORGANIZATION,
      entitySetName,
      PREFER_FORMATTED,
      undefined,
      undefined,
      undefined,
      options.select,
      options.filter,
      options.orderBy,
      undefined,
      undefined,
      options.top,
      skipToken,
    );

    rows.push(...(res.data?.value ?? []));

    const next = readSkipToken(res.data?.["@odata.nextLink"] as string | undefined);
    if (!next || next === skipToken) break;
    skipToken = next;
  }

  return rows;
}
```

> `GetOrganizations` / `GetMetadata*` / `GetEntities*` など、他の探索系ヘルパーも同様に削除されている。
> CLI を上げたら、まず `src/generated/services/MicrosoftDataverseService.ts` の実際のメソッド一覧を確認する。

---

## 48. CLI 移行後、スキル自身の検証・bootstrap スクリプトが壊れたまま放置される

### 症状

CLI のリネーム対応（`power-apps` → `pa`）でドキュメント・サンプルを一斉更新したのに、
後日スキルの自己検証を回すと全件失敗する。

```
$ python .github/skills/code-apps/scripts/validate_cli_reference.py
ERROR: share --help の取得に失敗しました (exit 1): 'power-apps' is not recognized as an internal or external command

$ python .github/skills/code-apps/scripts/validate_sample.py
❌ geek-approval
   • package.json の devDependencies に '@microsoft/power-apps-cli': '^1.0.1' を指定してください
...
0/21 サンプルが OK
```

また `bootstrap.mjs` は常に `⚠️ npx power-apps 未検出` を出し続ける。

### 原因

CLI 移行の**影響範囲にスキル自身のツールが含まれている**ことを見落とした。
`*.md` / `package.json` は grep で機械的に置換できるが、次の 4 種類は置換対象から漏れやすい。

| 漏れやすい場所 | 具体例 | 症状 |
| --- | --- | --- |
| 検証スクリプトの**期待値** | `validate_sample.py` が旧 deploy 文字列・旧 setup コマンド列を assert | 移行が完了した瞬間に全サンプルが自分の検証で落ちる |
| 検証スクリプトの**実行コマンド** | `validate_cli_reference.py` が `power-apps share --help` を spawn | 存在しない bin を叩いて exit 1 |
| **bootstrap / preflight** の存在確認 | `npx --no-install power-apps --version` | 恒久的に「未検出」を報告し、ユーザーが無視するようになる |
| Python スクリプトの**案内文（print）** | `setup_dataverse.py` / `setup_connection_reference.py` の「次はこれを実行」 | ユーザーが死んだコマンドをコピペする |
| **バージョンピンの取りこぼし** | サンプル 21 件の `"@microsoft/power-apps-cli": "^1.0.0"` | テンプレートだけ上げてサンプルが取り残される |

### 対処

**1. CLI 移行のチェックリストを固定する**

```
□ SKILL.md / references/*.md のコマンド文字列
□ samples/**/package.json と template-snapshot の CLI ピン（全件、テンプレートだけで終わらせない）
□ scripts/validate_*.py の「期待値」と「spawn するコマンド」
□ scripts/bootstrap.mjs（preflight）の存在確認コマンドと node_modules フォールバックのパッケージ名
□ *.py の print() による次アクション案内
□ 生成物ヘッダーコメント（dataSourcesInfo.ts の "Auto-generated by ..."）
□ .gitignore テンプレートのコメント
```

**2. 移行後に必ず全検証スクリプトを実行して exit 0 を確認する**

```powershell
python .github/skills/code-apps/scripts/validate_sample.py
python .github/skills/code-apps/scripts/validate_cli_reference.py
node   .github/skills/standard/scripts/bootstrap.mjs
npm run predeploy
```

ドキュメントの grep が 0 件になっても、**スクリプトが exit 0 になるまでは移行は完了していない**。

**3. `--help` の出力を信用しない**

同じ移行で、`--help` に載っているのに実行すると `unknown option` になるフラグが 3 つ見つかった。
`validate_cli_reference.py` のように `--help` を正としてドキュメントを検証していると、
**実際には拒否されるフラグを「正しい」と判定してしまう**。
フラグを追加・維持するときは必ずダミー値で実行して受理されることを確かめる。

```powershell
npx pa app share --environment-id 00000000-0000-0000-0000-000000000000   # error: unknown option
npx pa app share --cloud public                                          # error: unknown option
```

### レビュー観点

- 「ドキュメントを N ファイル更新した」で移行完了と報告しない。**実行して緑になったか**で判断する。
- 自己検証スクリプトを持つスキルは、そのスクリプト自体が移行対象であることを前提にする。
- 移行 PR には、検証スクリプトの実行結果（exit code）を必ず添える。

---

## 49. 一覧の詳細をモーダルで作ると作り直しになる／矢羽（chevron）に枠線が出ない（検証済 2026-09-05）

### 症状

1. `ListTable` の行クリックで `FormModal` を開く「一覧＋モーダル詳細」を実装したところ、
   レビューで **「詳細はモーダルでやらない、画面埋め込みにして」** と差し戻され、フォーム一式を作り直した。
2. Salesforce 風の矢羽（`clip-path: polygon(...)` で切り抜いたステージ表示）に選択状態の枠線を付けようと
   `ring-2` / `outline` / `border` を当てたが、**枠線が矢羽の形に沿わず消えたように見える**。

### 原因

1. **モーダルは「一覧 → 詳細 → 一覧」の往復が必要な業務画面と相性が悪い。**
   ステージ切り替え・検索・詳細編集を行き来する画面では、詳細が一覧と同時に見えている方が使われる。
   加えて `ListTable` に内蔵された `FormModal` は **保存ボタンが未配線**（`renderForm` を渡したときだけ描画される
   ガワだけの実装）なので、どのみちページ側で状態を持つ必要がある。→ 最初から埋め込みパネルで作るのが正解。
2. `clip-path` は **ボーダー・アウトライン・リング・ボックスシャドウを含めて要素全体を切り抜く**。
   矩形の `ring` を矢羽で切り抜けば、当然「矢羽の内側の矩形」しか残らず枠線に見えない。

### 対処

**1. 詳細は同一画面に埋め込む（モーダルを使わない）**

```tsx
// 一覧の直前に置き、開いたらスクロールして見せる
const detailRef = useRef<HTMLDivElement>(null)
const isDetailOpen = form !== null
useEffect(() => {
  if (isDetailOpen) detailRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" })
}, [isDetailOpen])

<div ref={detailRef} className="scroll-mt-4">
  {form && <DetailPanel form={form} onChange={setForm} onSave={submit} onClose={close} onDelete={askDelete} />}
</div>

<ListTable data={rows} columns={cols} onRowClick={openDetail} />   {/* renderForm は渡さない */}
```

- フォーム状態は **ページ側** に持つ（`useState<Input | null>`）。`null` が「閉じている」を兼ねる。
- 削除だけは `ConfirmDialog`（モーダル）でよい。取り消せない操作の確認はダイアログが適切。
- 一覧のタブ／ステージを切り替えたら開いている詳細は閉じる。文脈が変わったのに古い詳細が残ると混乱する。

**2. 矢羽の枠線は「二重 clip-path」で作る**

外側に枠線色の要素、内側に塗りの要素を置き、**同じ clip-path を両方に当てて** パディング分だけ枠線に見せる。

```tsx
const clip = `polygon(0 0, calc(100% - 18px) 0, 100% 50%, calc(100% - 18px) 100%, 0 100%, 18px 50%)`

<button style={{ clipPath: clip, marginLeft: -16 }}
        className={selected ? "p-[3px] bg-foreground/70" : "p-[3px] bg-transparent"}>
  <span style={{ clipPath: clip }} className="flex h-full w-full flex-col bg-gradient-to-br ...">
    ...
  </span>
</button>
```

- 先頭のセルだけ左ノッチ（`18px 50%`）を外す。
- 負の `marginLeft` でノッチ幅ぶん重ねて連結する。
- 非選択は `opacity` ではなく **塗りのアルファ**（`from-sky-500/25`）を下げる。`opacity` だと文字まで薄くなる。

### レビュー観点

- 一覧と詳細を往復する業務画面では、**モーダルを既定にしない**。埋め込みパネルを第一候補にする。
- `ListTable` に `renderForm` を渡すと保存が効かないガワのモーダルが出る。詳細を自前で持つなら渡さない。
- `clip-path` を使った要素に `ring` / `border` / `shadow` を期待しない。枠線が要るなら入れ子にする。

---

## 50. 使い方ガイド（オンボーディング）実装でビルド・チェックが止まる 3 点（検証済 2026-09-05）

### 症状

1. `guide-provider.tsx` に Context とフックをまとめたら `npm run lint` が失敗する。

   ```
   error  Fast refresh only works when a file only exports components.
          Move your React context(s) to a separate file  react-refresh/only-export-components
   ```

2. 一覧の行クリックで別画面の詳細へ飛ばすため `new URLSearchParams` でクエリを組んだところ、
   `npm run predeploy` のチェック 9 が **「遷移先で読まれていないクエリパラメータが 3 件」** と警告する。
   遷移先では `useSearchParams` で正しく読んでいるのに消えない。

3. ツアーのスポットライトが**ルート遷移直後だけ対象からずれる**／`autoClick` が効かない。

### 原因

1. eslint の `react-refresh/only-export-components` は、**コンポーネントを export するファイルからの
   非コンポーネント export**（`createContext` の戻り値・カスタムフック）を許さない。
2. `scripts/pre-deploy-check.mjs` のチェック 9 は `navigate("/path?key=...")` を**文字列として静的に解析する**。
   `` navigate(`/incidents?${new URLSearchParams({ id })}`) `` はキー名がソース上に現れないため、
   「遷移元が付けたキー」を特定できず未使用扱いになる。
3. 遷移先の DOM は React Query のフェッチ後に描画されるため、遷移直後は `data-tour` 要素がまだ存在しない。
   1 回だけ `getBoundingClientRect()` を測る実装では、その時点の（存在しない or 旧画面の）位置で固定される。

### 対処

**1. Context とフックは `.ts` に分離する**

```
src/components/guide/guide-context.ts    # createContext + useGuide（コンポーネントを含めない）
src/components/guide/guide-provider.tsx  # GuideProvider のみ export
```

同じ理由で `ThemeProvider` / `SidebarProvider` などもこの分割にする。**後から分割すると import の書き換えが
全画面に波及する**ので、Provider を作る時点で 2 ファイルにしておく。

**2. クエリ付き遷移はリテラルのテンプレート文字列で書く**

```tsx
// NG: キー名が静的解析できない
navigate(`/incidents?${new URLSearchParams({ id: record.id })}`)

// OK: キー名がソース上に現れる。値だけ補間する
navigate(`/incidents?id=${record.id}`)
navigate(`/incidents?new=1&status=${encodeURIComponent(status)}`)
```

値に `&` `#` `スペース` が入りうるなら `encodeURIComponent()` を掛ける。キー名は必ずリテラルで書く。

**3. ハイライト位置は定期的に測り直す**

```tsx
useEffect(() => {
  if (!open) return
  const measure = () => {
    const el = document.querySelector<HTMLElement>(`[data-tour="${step.target}"]`)
    setRect(el ? el.getBoundingClientRect() : null)   // 未描画中は null → カードを画面中央に出す
  }
  measure()
  const timer = window.setInterval(measure, 200)      // 遷移・遅延描画・スクロールに追従
  window.addEventListener("resize", measure)
  return () => { window.clearInterval(timer); window.removeEventListener("resize", measure) }
}, [open, step])
```

`autoClick` も同様に **`setInterval(150ms)` × 最大 20 回のポーリング**で要素の出現を待ってから `.click()` する。

### レビュー観点

- Provider を新規作成したら、その場で `context.ts` / `provider.tsx` に割る。lint 待ちにしない。
- `navigate()` のクエリはリテラル。`URLSearchParams` はブックマーク URL の**読み取り側**でだけ使う。
- ツアー・ポップオーバーなど「他要素の位置に依存する UI」は、単発測定ではなく再測定ループで実装する。
- `autoClick` に削除・送信など破壊的操作を指定しない。ガイドが実データを壊す。

> 実装一式は [使い方ガイドパターン](onboarding-guide-pattern.md) を参照。

---

## 51. MCP 接続の更新ボタンが反応せず、同意モーダルが閉じない（検証済 2026-09-11）

### 症状

Code App 起動時の接続モーダルに MCP カスタムコネクタが表示されるが、「接続の更新」を押しても
何も起きず、モーダルが開いたままになる。ブラウザコンソールには同一 connection ID の
`Encountered two children with the same key`、`useMemo changed size`、`React.createElement: type is invalid`
が繰り返し出る。

### 原因

MCPカスタムコネクタを Code App のデータソースへ直接追加し、同じ接続が同意一覧へ重複して渡されている。
これは接続資格情報の更新失敗ではなく、Power Apps の同意UIが重複行を処理できない状態。

### 対処

MCP Server は Copilot Studio のツールとして接続し、Code App は Copilot Studio と Dataverse のみにする。
ページ画像のような画面表示データは投入時に検証して Dataverse の索引へ保存し、Code App はそこから読む。
SDK管理ファイルを手編集せず、CLIで直接MCPデータソースを削除して再デプロイする。

```powershell
npx pa app remove data-source --connector <shared_mcp_connector_id> --force --non-interactive
npm run predeploy
npm run deploy
```

最新版へ更新後、接続モーダルにMCP接続が無いことを確認する。古い版のバナーが出た場合は
[デプロイ後の旧バンドル](#37-power-apps-push-後もブラウザが古いバンドルを表示する検証済-2026-08-10)の手順で更新する。

**恒久対策済み**: `scripts/pre-deploy-check.mjs` が `.power` と `src/generated` の `/api/mcp` / `InvokeServer`
を検出し、直接MCPデータソースが残るデプロイを拒否する。Plant Design & Maintenanceサンプルの
`check:sample` も直接MCPサービス参照を拒否し、Dataverse画像キャッシュ経由を検査する。




## 52. カスタムコネクタの接続参照が `isn't a valid connection reference logical name` で拒否される（検証済 2026-10-01）

### 症状

`setup_connection_reference.py --api-id <カスタムコネクタの API ID>` で作った接続参照を
`pa app add data-source --connection-ref` に渡すと、論理名が無効だとして失敗する。

### 原因

カスタムコネクタの API ID はハイフンを含む（例: `shared_<prefix>-5f<name>-20...-5f<hash>`）。
旧実装は API ID をそのまま論理名に埋め込んでいたため、`pa` CLI の規則（英字で始まり英数字と `_` のみ）に反した。

### 対処

論理名を英数字だけに正規化して作り直す。無効な名前の接続参照は削除する。

**恒久対策済み**: `scripts/setup_connection_reference.py` の `build_logical_name()` が英数字以外を除去し、
`assert_valid_logical_name()` が新規作成・流用の両方で検証する。無効な名前の既存接続参照は流用しない。

## 53. `pa app add data-source --connection-ref` が `Failed to resolve connection ID for reference` で失敗する（検証済 2026-10-01）

### 症状

接続を作る前に接続参照だけを用意し、データソースを追加しようとすると失敗する。

### 原因

`pa app add data-source` はコネクタ定義の取得に、接続参照へ**バインド済みの接続**を使う。
OAuth のカスタムコネクタの接続は利用者本人のサインインでしか作れないため、先に用意できていない。

### 対処

利用者本人がコネクタの接続を作成 → `pac connection list` で接続 ID を確認 →
`setup_connection_reference.py --connection-id <id>`（または既存接続参照へバインド）→ データソースを追加する。

**恒久対策済み**: `setup_connection_reference.py` が未バインドの接続参照を検出すると、この失敗と次の手順を表示する。

## 54. マイクを SDK に渡しても音声認識の結果が出ない（エラーも出ない）（検証済 2026-10-01）

### 症状

音声系 SDK にマイク（`MediaStream` や既定マイク）を渡して認識を開始すると、Code Apps 上でだけ途中結果も確定結果も来ない。
同じコードは単体のブラウザ タブでは動く。

### 原因

SDK が内部で作る `AudioContext` がユーザー操作として扱われず開始しない、または内部の `blob:` AudioWorklet が
`script-src` でブロックされ、音声が SDK に届いていない。

### 対処

クリック ハンドラ内で自前の `AudioContext` を開始し、自前で PCM に変換して SDK の Push ストリームへ書き込む。
→ [デバイス・メディア](device-media.md) §2・§3、ローカル再現は [ホスト再現テスト](host-emulation-testing.md)。

## 55. ヘッドレス試験で認識結果が崩れる・ブラウザ プロセスが残る（検証済 2026-10-01）

### 症状

疑似マイクの自動試験で、前回は正確だった文字起こしが崩れる（同じ語の繰り返しなど）。
タスク マネージャーにヘッドレス Edge が残っている。

### 原因

Edge は子プロセスを先に止めると親のブラウザー プロセスが作り直す。残ったプロセスが疑似マイクを再生し続けて
CPU を使い、次の試験の音声処理（メインスレッドの ScriptProcessor）が乱れた。

### 対処

親（`--type` の無いブラウザー プロセス）から止め、残存が 0 になるまで繰り返す。

**恒久対策済み**: `scripts/run_headless_media_test.ps1` が親から順に停止し、残存数を毎回表示する（残れば警告）。

## 56. 文字起こしが途中から無言で止まる（エラーも `canceled` も出ない）（検証済 2026-10-01）

### 症状

Azure AI Speech SDK のストリーミング認識が、開始から数秒以上たったあとで突然止まる。途中結果も確定も来なくなるが、
エラーやキャンセルのイベントは出ない。停止ボタンを押すと、止まった時点の文だけが確定として出る。
Console には `Creating a worker from 'data:…' violates the following Content Security Policy directive` が 1 回だけ出る。

### 原因

SDK は送信の待ち合わせに `data:` URL の Worker タイマーを使う。Code Apps の既定 CSP で Worker の読み込みが拒否され、
待ち合わせのタイマーが永久に発火しないため、送信ループがそこで止まる。待ち合わせは送信開始 5 秒以降に
チャンクがまとめて届いたとき（メインスレッドの一時停止など）にだけ発生するため、短い試験では再現しない。

### 対処

`speechConfig.setProperty(sdk.PropertyId.WebWorkerLoadType, "off")` を設定する。音声の取り込みは同一オリジンの
AudioWorklet にする（[デバイス・メディア](device-media.md) §3・§4）。`worker-src data:` は追加しない。

**恒久対策済み**: `scripts/run_headless_media_test.ps1` がブラウザの CSP 違反を毎回数えて警告する。
停止に耐えるかは [ホスト再現テスト](host-emulation-testing.md) Step 4 で確認する。

## 57. SharePoint のファイル作成が 400 `Route did not match`／ファイル作成のメソッドが生成されない（検証済 2026-10-02）

### 症状

- リストを指定してデータソースを追加すると、`<List>Service` の CRUD しか生成されず、`CreateFile` が無い
- `SharePointService.CreateFile(siteUrl, …)` が 400 `Route did not match` になる

### 原因

- テーブル（リスト）として追加したデータソースには、コネクタの操作が含まれない。両方に対応するコネクタは `--as table` / `--as action` を選ぶ
- SharePoint コネクタのランタイムは、パスの dataset（サイト URL）を**二重エンコード**で受ける。SDK はパス引数を 1 回しかエンコードしない
  （ランタイムに直接送って確認: 1 回 → 400、2 回 → 200）

### 対処

`add_data_source.py --connector sharepoint --as action` で操作を追加し、dataset は `encodeURIComponent(siteUrl)` を渡す。
本文（`format: binary`）は base64 文字列で渡す（SDK がバイナリに戻す）。例は [コネクタ リファレンス](connector-reference.md#ファイルを保存する操作として追加する)。

**恒久対策済み**: `add_data_source.py` に `--as` を追加し、`--as action` と `--dataset` / `--table` の同時指定を実行前に止める（`validate_kind()`）。

## 58. ホスト再現テストで Dataverse の読み込みが終わらない（画面が「読み込み中」のまま）（検証済 2026-10-02）

### 症状

ホスト再現環境（`serve_host_emulation.mjs`）やローカルで開くと、`ListRecordsWithOrganization` などの Promise が
解決も拒否もされず、画面が読み込み中のまま止まる。エラーも出ない。

### 原因

コネクタの呼び出しは Power Apps のホストとの通信で実行される。ホストが無いと応答が返らない。
本番でもホストとの通信が詰まると同じ状態になる。

### 対処

コネクタ呼び出しは**タイムアウト付き**で待ち、失敗として画面に出す（例: 一覧 20 秒、作成 30 秒、ファイル 120 秒）。
ホスト再現テストでは、テスト用ビルドだけで有効な環境変数（例: `VITE_DEV_LOCAL_CORPUS=1`）で同梱データに切り替える
（[ホスト再現テスト](host-emulation-testing.md) Step 1）。
## 59. 画面の撮影で、前の内容のカードが残り、新しいカードが見えない（motion の AnimatePresence）（検証済 2026-10-02）

### 症状

`capture_host_screens.ps1`（ヘッドレス Edge の仮想時間）で撮ると、一覧を入れ替えた後も前の項目が残り、新しい項目は枠線や線の位置だけあって中身が見えない。

### 原因

`AnimatePresence` の出る・入るアニメーション（`initial` / `exit`）が仮想時間の撮影では進まず、
出る項目は消えないまま、入る項目は `opacity: 0` のまま止まる。実機でも、アニメーションが完了しないと前の内容が残る作りになる。

### 対処

- 表示・非表示をアニメーションの完了に依存させない。入るアニメーションは CSS（tw-animate-css の `animate-in fade-in-0 slide-in-from-bottom-3`）にし、
  `motion` は並び替えの `layout` だけに使う
- 一覧を丸ごと入れ替える場面（発言者が替わったなど）は、親（`LayoutGroup` など）の `key` を替えて作り直す
## 60. コネクタ経由で生成 AI の応答をストリームで受け取れない（検証済 2026-10-02）

### 症状

カスタム コネクタの操作で Server-Sent Events を返す API を呼ぶと、全文がそろってからまとめて返る（途中経過が出ない）。

### 原因

コネクタのランタイムは応答をまとめて返す。ストリームを中継しない。

### 対処

コネクタでは短期チケットだけを取り、ストリーム API はブラウザから `fetch` で直接呼ぶ（azure-infra の [トークン ブローカー](../../azure-infra/references/token-broker.md) の応用）。
次の 3 つがそろわないと動かない。

1. Code Apps の CSP の `connect-src` に API のオリジン（`configure_code_app_csp.py --directive Connect-Src --source https://<host> --apply`、`--assert` で確認）
2. API 側の CORS に Code Apps のオリジン（`https://<env>.environment.api.powerplatformusercontent.com`）。事前確認（OPTIONS）の 204 を確かめる
3. ホスト再現テストでは、チケットをビルドに埋め込まず同じオリジンのファイルから読む（15 分で失効し、ビルドに数分かかると試験の途中で切れる）
## 61. ホスト再現テストで、`getContext()` を待つ処理が終わらない（検証済 2026-10-02）

### 症状

テスト用ビルドをローカルで配信すると、ログインユーザーを使う処理（自分の配信かどうかの判定など）が始まらない。エラーも出ない。

### 原因

`getContext()` は Power Apps のホストからの応答を待つ。ホストの外では応答が来ず、Promise が解決しない。

### 対処

`getContext()` は時間切れ（数秒）と競争させ、取れなければ「不明」として先へ進める。不明のときは、自分を前提にした自動の切り替え（自動で別画面へ移るなど）はしない。

```ts
const user = await Promise.race([
  getContext().then((c) => ({ objectId: c.user?.objectId ?? "" })),
  new Promise<{ objectId: string }>((r) => setTimeout(() => r({ objectId: "" }), 4000)),
])
```

## 62. ヘッドレスの E2E で、React の入力欄に値を入れても反映されない（検証済 2026-10-02）

### 症状

DevTools プロトコルで `el.value = "…"` を入れて Enter を送っても、制御された入力欄（`value` + `onChange`）の state が変わらない。

### 対処

`HTMLInputElement.prototype` の `value` の setter で入れてから `input` イベントを送る（React が変更として拾う）。Enter は `keydown` を `bubbles: true` で送る。

```js
const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set
setter.call(el, "0360"); el.dispatchEvent(new Event("input", { bubbles: true }))
el.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }))
```

非表示のタブ（台本タブを開いている間の記録の表など）の中の要素は描画されないため、先にタブを切り替えてから探す。

## 63. 業務テンプレートから生成した直後に、生成サービスの import で型エラーになる（検証済 2026-10-02）

### 症状

scaffold 直後（データソース追加前）の `tsc` / `npm run build` が `Cannot find module '@/generated/services/...'` で止まる。

### 原因

生成サービスは `npx pa app add data-source` で作られる。静的 import しているとデータソースが無い状態ではビルドできない。
カスタム コネクタのサービス名は表示名から作られるため、環境ごとに変わることもある。

### 対処

`import.meta.glob("../../generated/services/*Service.ts")` で遅延解決するモジュールを 1 つ置き、各所はそこから import する。
見つからなければ `{ success: false, error }` を返して画面に追加手順を出す。カスタム コネクタは**操作名**（例: `GetAnswerTicket`）を持つサービスを探す。
`templates/agm-qa-assist/src/lib/agm/services.ts` が実装例（scaffold 直後に typecheck・lint・build・単体テストが通ることを確認済み）。

## 64. ヘッドレス撮影・E2E を途中で止めると、Edge が残ってアプリを動かし続ける（検証済 2026-10-02）

### 症状

次の撮影や E2E が極端に遅くなる（ビルド 21 分、台本の再生が数倍遅い）、生成 AI のチケットが試験の途中で切れる、LIVE の遅れが数十秒になる。

### 原因

撮影スクリプトを外から止めると `finally` の後片付けが走らず、ヘッドレス Edge（一時プロファイル）が残る。
残った Edge はアプリを動かし続ける（文字のリハーサル・LIVE の配信・回答案の生成）。2 つ残っていた。

### 対処（恒久対策済み）

`capture_host_screens_realtime.mjs` は起動前に同じ接頭辞（`agm-cdp-`）の一時プロファイルの Edge を止め、SIGINT / SIGTERM でも自分の Edge を止める。
自前の E2E でも同じ処理を入れる。重さを感じたら `Get-CimInstance Win32_Process -Filter "Name='msedge.exe'"` の `--user-data-dir` を確認する。

## 65. 入力欄で素早く Enter を押すと、1 つ前の値で確定される（検証済 2026-10-02）

### 症状

株主番号のその場編集で「0360」と打って Enter → 「036」で保存される。E2E（#62 の方法）でも再現する。

### 原因

`onKeyDown` の確定処理が state（`value`）を読んでいる。最後の `onChange` の再描画より先に Enter が処理されると、state はまだ 1 文字前。

### 対処

確定は `e.currentTarget.value`（入力欄の今の値）を使う。state は表示のためだけに使う。

```tsx
onKeyDown={(e) => { if (e.key === "Enter") commit(e.currentTarget.value) }}
onBlur={(e) => commit(e.currentTarget.value)}
```

## 66. E2E で localStorage に設定を入れても、アプリが既定値で起動する（検証済 2026-10-02）

### 症状

「この端末だけの設定」（localStorage）を E2E から入れても反映されない。`about:blank` や別ページで入れた値・`Page.addScriptToEvaluateOnNewDocument` で入れた値が、起動時の読み込みに間に合わない。

### 原因

localStorage はオリジンごと。別ページではオリジンが違い、新規ドキュメント前のスクリプトは自動開始より後に評価されることがある。

### 対処

アプリの URL に一度移動 → `localStorage.setItem` → `Page.reload`（`ignoreCache: true`）。設定を読み込んでから自動開始する作りにしておく（`templates/agm-qa-assist/scripts/test/e2e-stt.mjs`）。

## 67. E2E の途中で生成が 401 / Failed to fetch、設定画面が既定値のまま（チケット切れ・CSP・CORS のポート）（検証済 2026-10-02）

### 症状

- 長い E2E の後半で回答案・再認識が 401 になる
- 別のポート（例: 4175）で配信すると、Function の `/config` が CORS で失敗し、設定画面の選択肢が既定値だけになる。エラーは画面に出ない
- `serve_host_emulation.mjs --connect-src` に Function だけを渡すと、`CSP 違反: connect-src …/dev-ticket.json` で回答案の生成が `Failed to fetch` になり、生成を待つ E2E が終わらない

### 原因

- 開発用ビルドに同梱するチケット（`dev-ticket.json`）は 15 分で切れ、コネクタが無いので取り直せない
- Function の CORS は環境のオリジンと決まったローカル ポート（4173 / 3000）だけを許可している
- ホスト再現の配信は Code Apps の既定どおり `connect-src` を `'none'` + 指定値にする。テスト用ビルドだけが読むチケットは同じオリジンなので `'self'` が要る（本番には不要）

### 対処（恒久対策済み）

`templates/agm-qa-assist/scripts/test/_preflight.mjs` を E2E の最初に呼ぶ。チケットの残り時間（既定 300 秒、疑似マイクは再生時間 + 120 秒）、配信の CSP の `connect-src` に `'self'` と Function があるか、配信オリジンが CORS で許可されているか（OPTIONS）を確かめ、足りなければ直し方を出して止める。`e2e-cockpit.mjs` は `--max-minutes`（既定 12）で打ち切る。

## 68. テンプレートの書き出しは成功するのに、生成後のビルドだけ落ちる（src の外の import）（検証済 2026-10-02）

### 症状

`src` から `../../../spec/eval/stt-compare.json` のように src の外を import していると、書き出しの INCLUDE に足し忘れても書き出しと `--check` は成功し、scaffold 後の `tsc` で初めて `Cannot find module` になる。

### 対処（恒久対策済み）

`templates/agm-qa-assist/scripts/export_template.py` が書き出し後と `--check` で、テンプレート内のすべての相対 import がテンプレートか `generic-base` の中で解決できるかを確かめ、解決できなければ終了コード 1。

## 69. 3D 画面がヘッドレス / 仮想デスクトップでだけ真っ黒になる（ソフトウェア描画 + 環境マップ）（検証済 2026-10-04）

### 症状

GPU のある PC では正しく見えるのに、ヘッドレス Edge や GPU の無い仮想デスクトップでは、光が当たる面が黒くなる。エラーも警告も出ない。

### 原因

GPU が無いと Chromium は SwiftShader（ソフトウェア描画）で WebGL を動かす。three.js の `PMREMGenerator` で作った環境マップ（`scene.environment`）がこの経路で正しく作られず、反射の計算が黒になる。

### 対処（恒久対策済み）

`WEBGL_debug_renderer_info` で描画器名を取り、`SwiftShader` / `llvmpipe` / `Software` を含むときは環境マップを使わず、半球光を強めて補う。判定は描画器を作った後に評価する getter にする（クラスのフィールド初期化子は constructor 本体より前に動くため常に偽になる）。`scripts/capture_3d.mjs` は既定でソフトウェア描画、`--gpu` で GPU 経路を撮れるので、両方で確認する。詳細: [3D 資産の共通利用](3d-asset-sharing.md)。

## 70. 写真素材に色を合わせると色かぶりする / 芝生が白っぽく光る（検証済 2026-10-04）

### 症状

- 利用者が選んだ外壁色を写真素材に掛けると、木目やレンガの元の色と混ざって緑や紫に寄る
- 芝生が白く粉をふいたように見える

### 原因

- 色のある写真テクスチャに指定色をそのまま乗算すると、元の色相と二重に掛かる
- 芝生は粗さが低い部分が残り、環境光の鏡面反射が強く出る。法線も強すぎる

### 対処（恒久対策済み）

- 塗装・金属・屋根などは取り込み時にテクスチャを無彩色（輝度だけ）にし、指定色を「線形色 ÷ テクスチャ平均」で掛ける（上限 4）。レンガ・木・タイル・芝生は元の色を残して比率だけ合わせる
- 芝生は粗さの下限 0.8、法線の強さ 0.35、鏡面 0.1、明るさ 0.55 を素材ごとの値として manifest に持つ。three.js と Blender は同じ manifest と同じ式を使う
- `scripts/validate_3d_assets.py` が、無彩色であるべき素材の彩度・粗さの範囲・光沢フラグの欠落を検出する

## 71. three.js のローダーや fetch がエラーを出さずに何も表示しない（既定 CSP）（検証済 2026-10-04）

### 症状

`GLTFLoader.load` / `FileLoader` / `fetch('./data.json')` / Draco・KTX2 デコーダーを使った画面が Power Apps 上でだけ空になる。ローカルでは動く。

### 原因

Code Apps の既定 CSP は `connect-src 'none'`、`worker-src` なし、`img-src 'self' data:`（`blob:` なし）。ローダーは XHR / fetch / Worker / blob URL を使うため、すべて止まる。画像を `<img>` で読む `TextureLoader` だけは通る。

### 対処（恒久対策済み）

`npm run predeploy` のチェック 13（`scripts/detect-csp-hazards.mjs`）がデプロイ前に検出する。JSON は import でバンドルし、テクスチャは `public/` に置いて相対パスで読む。CSP を追加した環境では `.env` に `CODE_APP_CSP_ALLOW=connect-src` などを書いて外す。1 行だけ許すときは `// csp-ok: <理由>`。詳細: [CSP 構成](csp.md)。

## 72. 家具の GLB と建物で素材名が衝突し、片方の色が変わる（検証済 2026-10-04）

### 症状

家具を置くと建物の床や壁の色が変わる、または Blender で家具が建物の素材で描かれる。

### 原因

GLB の素材名（`wood` など）と建物側の素材ライブラリのキーが同じで、名前で引くキャッシュや Blender の `bpy.data.materials` で同じものとして扱われる。

### 対処（恒久対策済み）

共通利用する資産は素材名に名前空間の接頭辞（例: `furn_`）を付ける。`scripts/validate_3d_assets.py --material-prefix furn_` が接頭辞の無い素材を検出する。

## 73. 同梱した GLB の家具が白い・テクスチャが無い（Console に `Couldn't load texture blob:`）（検証済 2026-10-04）

### 症状

ローカルではテクスチャ付きで表示される GLB が、Power Apps 上（既定 CSP）では形だけ白く表示される。画面にエラーは出ず、Console に `THREE.GLTFLoader: Couldn't load texture blob:...` が出る。`public/` に置いた GLB は読み込み自体が失敗する。

### 原因

- GLTFLoader は GLB に埋め込まれた画像を `URL.createObjectURL` で `blob:` URL にし、`<img>`（`img-src`）または ImageBitmapLoader（fetch = `connect-src`）で読む。既定 CSP は `img-src 'self' data:`・`connect-src 'none'` なので両方拒否される
- `public/` の GLB を `GLTFLoader.load(url)` で読むと fetch になり `connect-src 'none'` で拒否される
- ホスト再現（既定 CSP）で確認: `<img src=blob:>` と `fetch(blob:)` は拒否、`createImageBitmap(Blob)` は成功

### 対処（恒久対策済み）

GLB は `import.meta.glob("./models/*.glb", { query: "?inline" })` で base64 のモジュールにして動的 import し（`assetsInclude: ["**/*.glb"]`）、[templates/csp-safe-gltf.ts](../templates/csp-safe-gltf.ts) の `createCspSafeGltfLoader()` で読む（埋め込み画像を `createImageBitmap(Blob)` でデコードする）。`samples/plant-design-maintenance` の GLB 取り込みもこのローダーに切り替えた（以前は `blob:` を許可する URL 変更で、Power Apps 上ではテクスチャが落ちていた）。同梱前に `scripts/validate_3d_assets.py --allow-embedded-images` で、外部 URI・KTX2 など CSP で読めない形式が無いことを確かめる。

## 74. ソフトウェア描画の内見だけ天井が茶色い（GPU では正常）（検証済 2026-10-04）

### 症状

GPU の無い環境（VDI・ヘッドレス試験）で室内を見ると、天井が床と同じ茶色に染まる。GPU のある PC では白い。

### 原因

#69 の対策で環境マップを外すと、下向きの面（天井）は半球光の地面色だけで照らされる。地面色に床の色を使っていると、天井が床の色になる。

### 対処（恒久対策済み）

ソフトウェア描画のときだけ、半球光の地面色を白へ 65% 寄せる。`scripts/capture_3d.mjs` は既定（ソフトウェア描画）と `--gpu` の両方で撮り、片方だけで起きる差を見つける。

## 75. TypeScript と Python で同じ式なのに寸法が 1mm ずれる（丸め）（検証済 2026-10-04）

### 症状

Three.js と Blender で同じ式から作った部材（段・開口など）の座標が、まれに 0.001 ずれる。材質ごとの頂点数を比べるテストは通る。

### 原因

JS の `Math.round` は四捨五入、Python の `round` は偶数丸め（`round(0.5) == 0`、`round(2.5) == 2`）。

### 対処（恒久対策済み）

Python 側は `math.floor(x * 1000 + 0.5) / 1000` で丸める。寸法を導く関数は、頂点数ではなく両方の出力（座標の配列）そのものを `npm test` で突き合わせる。

## 76. Power Apps のプレイヤーでアプリが白紙のまま（アプリの枠が表示されない）（検証済 2026-10-05）

### 症状

`apps.powerapps.com/play/...` を開くと、上部のヘッダーだけが表示され、アプリの領域が白紙のまま。Console に `Refused to` などの CSP 違反は出ない。自動操作のブラウザ（VS Code 統合ブラウザ等）で起きた。

### 切り分け

- アプリを載せる iframe（`id="fullscreen-app-host"`）が `display: none`・0×0 のまま、frame の URL は `about:blank`。iframe の `src`（`https://<env>.environment.api.powerplatformusercontent.com/powerapps/appruntime/<appId>/.../index.html`）への要求は 200
- iframe の **`src` を直接開くとアプリは正常に表示される**（同じビルド・同じ CSP ヘッダー）。アプリの不具合ではなく、プレイヤー側でアプリの枠を表示する段階で止まっている
- 同じ Console に出る `React.createElement: type is invalid` は `content.powerapps.com` のプレイヤー自身の警告で、アプリとは無関係

### 対処

- 実機確認（3D・CSP・データ）は、iframe の `src` を直接開いて行う。`?debug3d` のような明示フラグのクエリも付けられる
- プレイヤーの枠が出ない件は、別のブラウザ（利用者の通常の Edge）で再生して再現するかを確かめ、再現しなければブラウザ側の問題として扱う
- この状態ではプレイヤーが新しい版を読み込めず、iframe の `src` は**古い版のまま**のことがある（「You're using an old version of this app」→ Refresh でも変わらない）。デプロイ直後の版を直接開くには、Power Apps API のアプリ情報 `properties.appUris.codeAppPackageUri.value`（`https://<blob>/<パッケージキー>/index.html`）からパッケージキーを取り、`.../runtimeproxy/<パッケージキー>/index.html` に差し替える。

  ```python
  # GET https://api.powerapps.com/providers/Microsoft.PowerApps/apps/{appId}?api-version=2016-11-01
  # スコープ: https://service.powerapps.com/.default（standard の auth_helper.get_token）
  key = app["properties"]["appUris"]["codeAppPackageUri"]["value"].split("/")[-2]
  runtime = old_src.rsplit("/runtimeproxy/", 1)[0] + f"/runtimeproxy/{key}/index.html"
  ```

## 77. 3D の画面を開くとアプリ全体が「Unexpected Application Error」になる（drei の Environment が HDR を取得）（検証済 2026-10-04）

### 症状

工事画面を開くと React Router の既定のエラー画面に切り替わる。Console に `Connecting to 'https://raw.githack.com/pmndrs/drei-assets/…/potsdamer_platz_1k.hdr' violates … connect-src` と `Could not load potsdamer_platz_1k.hdr: Failed to fetch`。

### 原因

drei の `<Environment preset="city">` は HDR を実行時に CDN から `fetch` する。#71 のローダーと違い、失敗は `Suspense` から ErrorBoundary まで伝わり、画面全体が落ちる。ローカルの `vite` では CSP が無いので再現しない。

### 対処（恒久対策済み）

`<Environment>` を外し、`hemisphereLight` と `directionalLight` で照らす。`detect-csp-hazards.mjs` の `drei-environment`（チェック 13）が `src` の `<Environment preset/files>` を、`pre-deploy-check.mjs` のチェック 14 が `dist` に残った `pmndrs/drei-assets` を、それぞれエラーにする。同じ書き方の drei / R3F のローダー フック（`useGLTF(url)` など）は `three-loader-hook`、`?inline` の無い `.glb` / `.hdr` などの import は `asset-url-import` で検出する。

## 78. 3D のラベルを付けると「Attempted to synchronously unmount a root while React was already rendering」（検証済 2026-10-04）

### 症状

施工中の部位にラベルを出すと、再描画のたびに Console にこのエラーが並ぶ。画面は動くが、切り替えが重くなる。

### 原因

drei の `<Html>` はラベルごとに別の React root を作り、親の描画中にそれを unmount する。

### 対処（恒久対策済み）

ラベルは Canvas の外の DOM（`position: absolute` のボタン）に置き、`useFrame` で 3D 座標を `vector.project(camera)` して `transform` を更新する。`pre-deploy-check.mjs` のチェック 14 が drei の `<Html>` を警告する。→ [3D 施工進捗モデル](three-d-progress-model.md)

## 79. 共通ヘッダーの選択を消したら、別画面の保存先が空になる（暗黙の既定値に依存）（検証済 2026-10-04）

### 症状

ヘッダーの「今の現場」選択を外した後、KY・ヒヤリハット・日報の画面で保存しても「現場は必須です」になる。選ぶ場所も無い。

### 原因

共有の Context が「先頭の工事を自動で選ぶ」処理を持ち、各画面はそれに依存していた。ヘッダーを外すときに自動選択も外したため、選択値が常に空になった。依存している画面は型エラーにならない。

### 対処

共有の選択値を外す前に、使っている画面を `grep`（例: `useProject()` / `selectedProjectId`）で洗い出す。各画面の見出しに選択欄を置き、未選択なら案内を表示する。選択は `localStorage` に記憶し、記憶した ID が一覧に無ければ未選択として扱う。

## 80. `manualChunks` で `@react-three` を分けたら「Circular chunk: three-vendor -> vendor -> three-vendor」（検証済 2026-10-04）

### 原因

`@react-three/fiber` と `drei` は React に依存し、React は別のチャンク（vendor）にある。three 系をまとめて分けると、互いに import し合う。

### 対処

別チャンクに分けるのは React に依存しない `three` 本体だけにする（`if (id.includes("/three/")) return "three-vendor"`）。three 本体だけで約 750 KB あり、分けると 3D を使わない画面の初回読み込みが軽くなる。

## 81. 3D の画面をヘッドレス Edge で撮ると背景だけが写る / Edge に接続できない（検証済 2026-10-05）

### 症状

- 固定時間（25 秒）待って撮っても、GLB の解析が終わらず背景だけが写る（空きメモリ 1 GB 程度の端末）
- `--use-angle=swiftshader --enable-unsafe-swiftshader` を付けて起動すると、Edge が DevTools の準備前に終了し、接続できないことがある（#69 の黒い画面とは別。起動の段階で失敗する）

### 対処（恒久対策済み）

`capture_3d.mjs` に `--ready "<JS の式>" [--ready-timeout 180]` を足した。描画の準備完了を確かめてから撮り、条件が満たされなければ終了コード 1 になる。`--fail-on-error` を付けると、ページのエラーが 1 件でもあれば終了コード 1 になる。SwiftShader の起動オプションで接続できないときは、既定の描画経路で 1 回だけ起動し直す。

## 82. Dataverse のファイル列を Range で分割取得すると、最後のチャンクだけ 416 になる（検証済 2026-10-05）

### 症状

4 MB ずつ `Range: bytes=<start>-<start+4MB-1>` で取得すると、ファイル末尾を超える最後の要求が `416 Requested Range Not Satisfiable` になる（4.16 MB の GLB で発生）。一般的な HTTP サーバーのように末尾で切り詰めない。画像列の `$value?size=full` は大きすぎる Range でも 206 で全体を返す。

### 対処（恒久対策済み）

保存時にファイルサイズを記録し（construction-cockpit では `gc_modelmapping.fileSize`）、取得側は `Math.min(start + 4MB, size) - 1` で末尾を止める。テンプレートの `src/lib/binary.ts` の `downloadInChunks` が期待サイズで止め、途中で切れたら例外にする。`scripts/test-cad-import.mjs` は末尾超えを 416 で失敗させる擬似サーバーで検証する。

## 83. GLB の部品名で対応付けたのに、読み込むと一致しない（GLTFLoader がノード名を書き換える）（検証済 2026-10-05）

### 症状

CAD の部品名「IfcSlab 床」で対応付けを保存したのに、読み込んだモデルでは一致しない。階ごとの同名グループ「Columns」が 1 つしか対応付かない。

### 原因

GLTFLoader はノード名を `PropertyBinding.sanitizeNodeName` で整形し（空白 → `_`、`[]\.:/` を除去）、同名ノードに `_1`、`_2` を付けて一意にする。

### 対処（恒久対策済み）

対応付けのキーは **読み込み後のノード名** を使う（取り込み画面の一覧も読み込み後の名前を表示する）。同じ作業に複数の部品を割り当てた場合は、名前ではなく作業ごとに部品を集め、下から順の施工単位にする（`applyCadRules`）。スクリプトで対応付け JSON を作る場合は `PropertyBinding.sanitizeNodeName` で同じ整形をする（`scripts/cad-sample.mjs`）。

## 84. Three.js の画面を画像にしたいが、`preserveDrawingBuffer` を付けずに `toDataURL` すると真っ黒になる（検証済 2026-10-05）

### 対処

R3F の `useFrame`（priority 0）の中で、別カメラで `gl.render(scene, camera)` → 直後に `gl.domElement.toDataURL()` を呼ぶ。同じタスク内で読めば描画バッファはまだ消えておらず、続く通常フレームが上書きするため画面もちらつかない。材質を一時的に差し替える場合は `finally` で必ず戻す。CSP で `blob:` を使えないため、出力は `data:` URL（JPEG）にして `img-src data:` で表示する。テンプレートの `SnapshotCapturer`（`project-model-3d.tsx`）と `task-snapshot.ts` を参照。

## 85. 登録画面（`/xxx/new`）を追加すると、predeploy が「ナビから到達できないページ」と警告する

### 対処（恒久対策済み）

一覧の「登録」ボタンから開く `/<一覧>/new` は、詳細ルート `/<一覧>/:id` と同じく一覧から到達できる。`pre-deploy-check.mjs` の隠しページ判定で、親パスがナビにある `/new` も除外した（3 つのコピーで同一）。

## 86. 進み具合のダイアログが最初の段から進まない（ローカルの試験では通る）（検証済 2026-10-05）

### 症状

デプロイした版を自動操作のブラウザで開くと、「3D モデルを生成しています」のダイアログが最初の段（解析）のまま 5 分以上閉じない。縮尺の自動調整も「合わせています…」のまま。Console にエラーは出ない。ローカルのヘッドレス試験では通る。

### 原因

段の間の待ちを `requestAnimationFrame` で作っていた。画面に見えていないページ（背景のタブ・自動操作のブラウザ）では
- `requestAnimationFrame` が呼ばれない（待ちが永久に解決しない）
- タイマー（`setTimeout`）も間引かれ、数分たつと 1 分に 1 回しか動かない（短いタイマーに切り替えても、候補を 9 回試すだけで 10 分以上かかる）

ヘッドレスのブラウザは描画もタイマーも普通に動くので再現しない。最初は `requestAnimationFrame` と 50ms のタイマーの早い方にしたが、デプロイした版でまだ止まった。

### 対処

見えていないページでは `MessageChannel`（間引かれない）で次のタスクに回し、見えているときだけ `requestAnimationFrame` とタイマーの早い方で進める（[3d-asset-sharing.md](3d-asset-sharing.md)「生成の進み具合」の `nextFrame`）。
画面から通す試験は `capture_3d.mjs --simulate-hidden`（`requestAnimationFrame` を止め、`visibilityState = hidden`、タイマーを 5 秒以上に間引く。`--simulate-hidden 60000` で実際の間引きに近づける）でも通す。
試験側の待ちは `window.__origSetTimeout` を使う。**恒久対策済み** — `scripts/capture_3d.mjs` の `--simulate-hidden`。

## 87. 自動処理（縮尺の自動調整など）が画面では一度も動かない。単体の試験・純関数の評価は通る（検証済 2026-10-06）

### 症状

物件情報を取り込んで図面を入れると、縮尺の自動調整が動くはずなのに、バナーは「横幅を 7.58 m 前後にすると一致します」のまま変わらない。生成すると既定の横幅（9.1m）の建物になる。単体の試験・Node で解析と生成を直接呼ぶ評価では、正しい縮尺で生成できる。
また、図面の並びを「入れ替え」ボタンで直した後に、縮尺を合わせ直さない。

### 原因

- 自動処理の条件（表示中の解析結果が、今の設定で解析したものか）を判定する記録を、**生成ボタンの中の解析でしか更新していなかった**。画面の解析（設定が変わるたびに走る）では記録しないので、条件が常に偽になり、一度も発火しない
- 「同じ入力では 2 回まで」の回数を数える鍵が、階のキーだけだった。入れ替えで図面が変わっても鍵が同じで、入れ替え前の並びで回数を使い切っていた

純関数の評価は画面の状態（記録・回数・発火条件）を通らないので見えない。

### 対処

- 発火条件に使う状態は、それを作る**すべての経路**（画面の解析・生成時の解析）で更新する。後から終わった古い解析で上書きしないよう、最後に依頼した設定と一致するときだけ反映する
- 回数・一度きりの鍵には、**入力の識別**（画像の長さと末尾など、軽い要約）を含める
- 画面を通す評価（[sample-authoring-guide.md](sample-authoring-guide.md) §6.2）で、自動処理が動いたかを結果に残す（バナーの文言・設定値）。純関数の評価だけで完了にしない

## 88. コネクタで外部ページ（text/html）を取得すると、画面ではどの URL でも失敗する／日本語が化ける（検証済 2026-10-06）

### 症状

カスタム コネクタを直接呼ぶ（`create_connection.py invoke`）と 200 で HTML が返るのに、Code Apps の画面で生成サービスを呼ぶと、どの入力でも `InvalidResponse` で失敗する。
応答の宣言を直すと成功するが、日本語が化けて解析結果が空になる。Console の `Permissions policy violation: unload`・`webplayer-host-ui.js … React.createElement` はプレイヤー本体の警告で、原因ではない。

### 原因

SDK（`@microsoft/power-apps` の `runtimeDataClient`）は JSON・画像・ファイル以外の応答を 1 バイト = 1 文字の文字列にし、
生成された `dataSourcesInfo` の操作に状態コードの応答情報（`responseInfo["200"]`。swagger に schema が無くても `void` で生成される）があると `JSON.parse` する。

### 対処

swagger の応答を `"default"` だけにしてデータソースを追加し直し、アプリ側で文字列をバイト列に戻して charset で読み直す
（custom-connector の [public-site.md](../../custom-connector/references/public-site.md)「受け取り」、troubleshooting #15）。
**恒久対策済み** — `scripts/pre-deploy-check.mjs` の 15（JSON 以外を返す操作が状態コードで宣言されていたら止める）、custom-connector の `validate_definition()`。

## 89. 3D の撮影（capture_3d.mjs）を繰り返すと端末が極端に重くなる。以降の試験・コマンドがすべて遅い（検証済 2026-10-07）

### 症状

撮影や画面の通し試験を何度か実行した後、ビルド・試験・簡単なコマンドまで数分かかるようになる。`Edge の CDP に接続できませんでした` で撮影が失敗し始める。

### 原因

撮影のたびに起動したヘッドレスの Edge（1 回あたり 5〜9 プロセス）が終了後も残っていた（6 回分で約 40 プロセス）。

- 停止コマンドが user-data-dir の `\` を `\\` に二重化して PowerShell の `-like` に渡しており、パスが一致せず何も止めていなかった
- Edge が途中で落ちると評価の応答が返らず、Node は「解決しない top-level await」（`Warning: Detected unsettled top-level await`）のまま終了し、`finally` の後片付けが動かない
- SwiftShader で接続できず起動し直すとき、最初の Edge の親プロセスだけを止めて子プロセスが残る

### 対処

user-data-dir の部分一致（`$_.CommandLine.Contains('<path>')`）で探して止める。接続が切れたら応答待ちをすべて失敗にする。`process.on("exit")` で必ず止める。全体の時限 `--timeout`（既定 900 秒）。
後片付けは**実際に残っていないかを数えて**確かめる（正常終了・時限・接続断の 3 通り）。**恒久対策済み** — `scripts/capture_3d.mjs` の `killEdgeSync()`・`--timeout`。

## 90. 画像から作った 3D の外壁に、床から天井までの縦の隙間がある／下の階だけの部分の天井が抜けている（検証済 2026-10-07）

### 症状

外観で、ドアでも窓でもない縦の細い隙間が外壁に見える。上の階が下の階より小さい建物で、バルコニーの下などの天井が無く、外から室内が見える。部屋・設備・階段の数は正しく、解析の指標では見えない。

### 原因

- 開口として拾う下限（0.5m）より狭い外壁の途切れ（トイレ上の 0.33m の小窓、記号で途切れた壁、隅の際の窓）が、窓にも壁にもならずに空きのまま残っていた。実データ 11 件のほぼ全件で、外から部屋の中まで抜けていた
- 屋根は建物の外接矩形の最上部、天井は最上階の床の範囲にしか作っておらず、下の階だけの部分には何も無かった

### 対処

[3d-asset-sharing.md](3d-asset-sharing.md)「外皮の閉じ」。外壁の途切れを窓か壁に決め、食い違いの抜けを塞ぎ、下の階だけの部分に陸屋根を作る。「外から壁を通らずに部屋へ入れるセルの数」を試験の指標にする（0 であること）。

## 91. テンプレートの試験が手元では通るのに、CI・新しい端末では Python の import で落ちる（検証済 2026-10-07）

### 症状

テンプレートから生成したプロジェクトの `npm test` が、CI で `ModuleNotFoundError: No module named 'numpy'`（`'PIL'`）で落ちる。手元では全件通る。

### 原因

Node の試験の中から Python（Blender と共有の計算・素材の検証）を呼んでおり、その依存を宣言していなかった。開発した端末にはたまたま入っていた。

### 対処

テンプレートに `requirements.txt` を同梱し、`scaffold.json` の `nextSteps` と README の手順に `python -m pip install -r requirements.txt` を入れる。
**依存の宣言は、何も入っていない環境で確かめる**（`python -m venv` で新しい仮想環境を作り、`requirements.txt` だけを入れて試験を回す）。
テンプレートの CI（生成 → install → test → build）で毎回確かめる。**恒久対策済み** — `.github/workflows/perse3d-studio.yml`。

## 92. 日本語PDFは文字抽出できても字形が欠ける・数字の抽出が別の漢字になる

### 症状・原因

`pdf-lib` と `fontkit` でNoto Sans JPをサブセット埋め込みしたPDFが、ToUnicodeの文字抽出では正常でも描画時に字形を欠いた。
全グリフ埋め込み後も `locl` 等の代替字形により数字のToUnicodeが不一致となり、価格・電話番号等が別の文字に抽出された。

### 対処・恒久対策

静的なRegularフォントをライセンスとともに同梱し、`subset: false` と
`features: { vert: false, vrt2: false, locl: false, liga: false, clig: false }` で埋め込む。
対応しない文字・画像は具体的なエラーにする。フォントサイズを削るために、検証せずサブセットへ戻さない。

**恒久対策済み** — `templates/perse3d-studio/src/lib/brochure-pdf.ts` のフォント設定・文字/画像検証と
`tests/brochure.test.mjs`。PDF構造だけでなく、PyMuPDFで価格・電話・面積・免許番号の抽出、
各文字を描画した領域の濃淡差、A4範囲内、画像枚数を検査する（抽出/描画試験はPyMuPDFがある場合）。

## 93. 大きなPDFのダウンロード操作でブラウザとの接続が切れる

### 症状・対処

数MBの日本語PDFを巨大なdata URLにしてダウンロードすると、出力クリック後に検証用Edgeとの接続が失われた。
フォントバイトの復元処理を省メモリ化しても再現した。同じ画面でBlob URLのダウンロードにすると実ファイルを取得できた。
ブラウザ内部の原因までは断定しない。企業拡張・ポリシーを無効化しない。

**恒久対策済み** — `templates/perse3d-studio/src/components/brochure-panel.tsx` は
`URL.createObjectURL(new Blob(...))` でダウンロードし、開始後に一時URLを解放する。
`scripts/portal-brochure-scenario.mjs` は実ダウンロードの完了とPDF実体・ページ数・日本語を確認する。
画面の「成功」表示やダウンロード用リンクの生成だけでは成功とみなさない。

## 94. 対応サイトを増やしたが、DLP未分類やサイトの認証要求で自動取得できない

HTML解析の不具合と、環境ポリシー/取得制限を区別する。新ホストのDLPチェックがNGなら接続を追加しない。
管理設定を無承認で変更したり、403・認証要求を迂回したりせず、
利用者が権限を確認した本文の貼り付け/保存HTML/画像アップロードを代替経路として明示する。

**恒久対策済み** — `templates/perse3d-studio/src/lib/listing.ts` の `normalizePropertyUrl` と
`components/listing-import.tsx` はサイト別に自動取得の可否を分け、未対応サイトでは外部接続を呼ばない。
`tests/portal-import.test.mjs` はURL・文字コード・本文/HTML・JSON-LDを検証し、
`scripts/portal-brochure-scenario.mjs` は新サイトへのリクエストが0件であることを検査する。

## 95. キャッシュがあるのに push で追加認証を要求される

`auth status` はアカウント情報の表示にとどまり、push が必要とするすべてのリソースのトークン更新を
保証しない。CLI はキャッシュからサイレント更新するため、非対話シェルであるだけでは失敗とは限らない。
TTY を必須とする一律ガードは入れない。

実際に「session has expired and could not be renewed silently」「Interactive sign-in is required」が
返った場合だけ、`npx --no pa auth login --non-interactive` でブラウザ認証する。
CLI 1.3.0 の明示的な login は非対話シェルでもブラウザを開く。device-code は使わない。
再試行して同じ追加認証要求が出た場合は停止し、条件付きアクセス・要求対象リソースを確認する。
HTTP 403/429 やネットワークエラーをキャッシュ破損として扱わず、キャッシュ削除・logout の反復をしない。

Python/SDK の `auth_helper` は共有 OS キャッシュを再利用するが、CLI は別 client ID・専用キャッシュであり、
直接引き継ぐ公開オプションは CLI 1.3.0 では確認できない。`CI=true` によるサービスプリンシパル切替で
ユーザー認証の問題を隠さない。詳しくは [共通認証](../../standard/references/auth-patterns.md) を参照。

## 96. 接続作成と参照解決をキャッシュ優先の正常フローにする

### 症状・原因

`auth login` は成功しても、接続参照解決に必要な追加認証が未完了なことがある。
Dataverse の `connection create --use-sso` もサービス側で拒否される場合があり、
非対話シェルでフラグを外すだけではブラウザ作成へ進まない。
また、最初の既存接続参照は期限切れ接続を指したり、他アプリと共有されていたりする。
`connection list` / `connector list` は CLI 1.3.0 で `--environment-id` を受け付けず、
対象はアプリの `power.config.json` から決まる。

### 恒久対策

- `scripts/pa_cli.py`: 実行プロジェクトの `.env` 優先、設定環境との一致、公式ローカルCLIの直接起動。
  `npx` の誤解決やPACの互換エラーに依存しない。JSON不正・失敗レスポンスを空一覧として扱わない。
- 認証エラーだけ `--allow-interactive` の承認付きで必要な実コマンドを Windows の独立コンソールへ切り替える。
  `auth login` を繰り返さない。終了コードのみを返し、CLI出力・トークンを保存しない。
  timeout・ウィンドウ閉鎖・403・429等は明示的エラー。CIモード切替、device-code、キャッシュ削除はしない。
- `setup_connection_reference.py`: 専用接続のSSO作成→明示的拒否かつ部分作成無しならブラウザへ。
  作成前後の差分が一意で `Connected`、対象コネクタ・環境が一致する場合だけ採用する。
  新IDは読み戻し後に保存して参照作成の途中失敗から再開できる。結果不明時は再作成せずIDを確認する。
- 接続参照は指定名またはソリューション固有名のみ。同名・同一バインドは再利用し、
  異なるバインドを変更せず停止する。所属・バインドを読み戻した後に `.env` の3キーを保存する。
- `add_data_source.py`: 接続と所属を事前検証し、既存の同じDataverseデータソースは再利用する。
  別バインドや複数バインドは止め、CLIによる重複生成を防ぐ。終了コード0だけでなく設定と生成サービスも確認する。
- `scripts/test_connection_workflow.py` に回帰試験を追加。
  SSO拒否後のブラウザ作成はオフライン試験で検証し、全企業の条件付きアクセスで成功すると保証しない。
  ブラウザ経路でも失敗したら、承認済みEdgeプロファイルの統合ブラウザで
  **Power Apps → 対象環境 → 接続 → 新しい接続 → Microsoft Dataverse** を開き、
  `--connection-id` を指定して再開する。ツールが利用不可の場合だけ本人の作成を依頼する。

## 97. CRM CRUD試験の列長・Lookup名・SDK返却形式

contact の `fullname` は計算列なので `lastname` に書き込む。テスト名に更新用suffixを付けると
MaxLengthを超えることがある。LookupのNavigationPropertyとReferencingAttributeも同じとは限らない。
SDK 1.1.0 の `records.list()` は旧 `get()` のページ列挙ではなく、平坦な `QueryResult` を返す。

**恒久対策済み**: `templates/sales-crm/scripts/verify_crm_crud.py` が全テーブルの名前列MaxLength、
EntitySetName、主キー、NavigationProperty/ReferencingAttributeを最初の書き込み前に照合する。
`read_records()` は平坦なレコードとして照合し、試験固有IDだけを逆順cleanup・不在確認する。
メタデータ確認は既定で読み取りのみ、CRUDは承認済み `--apply`。
SDKのCRUD、型チェック/build、配信後の画面CRUDと同意、ロール別アクセス・AI/承認は別ゲートで記録する。
ソリューションの展開で既存ファイルを削除しない場合は、余剰ファイルの可能性とzipの保存時点を明記する。

## 98. Code Apps の重い依存や推論を初期表示で常に動かしている

### 症状

Today や営業一覧だけを開いても、Pipeline 用チャート、3D、未表示フォームの Lookup、重い生成機能が初期読み込みや再訪で発火する。
画面の表示内容は変わらないのに、起動後のCPU・ネットワーク・Foundry の回数が増える。

### 原因

- `manualChunks` が `node_modules` 全体を `vendor` に集約し、遅延ルートが初期入口の静的依存へ戻っている
- Tailwind がリポジトリ全体を探索して未使用クラスまで CSS を生成している
- Dialog / 編集モードが閉じていても Lookup を含む query が有効
- 3D が静止状態にも毎フレーム render し、離脱時に controls や scene の資源を残している
- AI 推論の query key に案件更新時刻を入れ、focus・再訪・データ更新を再生成として扱っている

### 対処

画面を `lazy()` で分け、`three` 等は本当に独立した依存だけを手動チャンクへ入れる。Tailwind は
`@import "tailwindcss" source(none)` と `@source "../src"` を使う。Lookup query は表示中のフォームと必要な参照先だけを
`enabled` にする。3D は change / resize のときだけ render を coalesce し、controls と scene 全体を破棄する。
AI の成功結果は環境・アプリ・利用者・対象レコードで保存し、再訪時は再利用する。再生成ボタンを押した場合だけ新しい推論を行い、
失敗時に前回結果を上書きしない。根拠を読めなくなった保存結果は表示しない。

**恒久対策済み** — generic-base の `vite.config.ts` / `styles/index.pcss` と
`scripts/detect-performance-hazards.mjs` が広域 vendor と Tailwind 探索を検査し、
`CODE_APP_INITIAL_JS_GZIP_LIMIT_KIB` が `dist/index.html` から初期静的 JavaScript の gzip 合計を測る。
パフォーマンスの静的検査と Player の接続・CRUD・AI E2E は別のゲートで記録する。

## キャッシュ更新が追加認証を要求する場合

Python共有キャッシュが使えてもnpm CLIの別resource認証が必要な場合がある。
恒久対策は `setup_code_app_auth.py` による初回設定保存と接続resourceの確認、
`pa_cli.interactive_allowed` / `auth_preferences.interactive_allowed` による
保存済み承認・CI禁止の毎回判定、`verify_cli_account` によるアカウント照合。
通常運用は [認証運用](authentication-lifecycle.md) に従う。
キャッシュ破棄・device-code・トークン寿命延長で回避しない。

## CRMのステージ矢羽をBPFと誤認する場合

営業CRMの自動履歴は標準scaffoldの同期プラグインで生成する。
MCPでは内部Createの親チェーンから商談writerが省略される場合があるため、
親stepだけの許可判定や祖先SharedVariablesへの許可格納に依存しない。
tag方式でSandboxFabricの重複キー例外が発生した例もあるが、重複キー名は未確認で原因を断定しない。
標準はHMAC署名を任意の`{prefix}_historypermit`列で渡して保存前に除去する。
偽造・別本人・別correlation・期限切れを拒否し、直接履歴編集の保護を解除しない。
要求署名鍵はsecure configurationで再利用する。exportには含まれないので移行先で別途登録する。

**恒久対策済み**: `deploy_opportunity_rules.py`の`preflight()`が既存テーブル種別・Choice列・署名列型・
他プラグインを含むassemblyと署名identityを配備前に検証する。
`test_sales_crm_stage_history.py`とC#34項目が省略親・署名除去・偽造拒否を回帰検証する。
`verify_stage_update.py`の実環境13項目では署名列の明示null読み戻し・同値再送・rollback・cleanupを確認する。
本人MCPの成功はSDK成功とは別に検証し、一時トレース設定は実会話照合後に復元する。

ステージ矢羽は通常テーブルのChoice列を表示するReact部品で、BPFではない。
履歴保護プラグインの「進捗履歴は…直接変更できません」はBPFの製品エラーではない。
商談本体と履歴の実メタデータ、呼び出したテーブル・操作・送信列を確認する。
正しい商談更新から内部エラーが伝播する可能性もあるため、エラー文だけで直接編集と断定しない。
正しい本体更新でも失敗する場合はツール入出力・プラグイントレースを取得し、保護解除で回避しない。

**恒久対策済み**: `templates/sales-crm/scripts/setup_crm_dataverse.py` の `table_exists()` と
`validate_stage_column()` が通常のcheck/apply経路で種類・列型を検証する。
全既存テーブルを最初のメタデータ書き込み前に検証し、404以外の取得失敗を伝播する。
`scripts/test_sales_crm_table_types.py` で誤種別、Choice以外、403/500、書込前停止を回帰検証する。
