# アーキテクチャ設計 リファレンス

## 0. 複合パターン早見表

多くの要件は複数コンポーネントの組み合わせになる。以下のパターンで判断する:

| パターン                | 構成                                                     | 典型的なユースケース                  |
| ----------------------- | -------------------------------------------------------- | ------------------------------------- |
| **CRUD + 通知**         | Code Apps + Power Automate                               | インシデント管理、資産管理、申請管理  |
| **対話 + データ操作**   | Copilot Studio + Dataverse（ナレッジ）                   | ヘルプデスク、FAQ、データ照会         |
| **対話 + 外部連携**     | Copilot Studio + MCP Server / コネクタ                   | メール処理、ドキュメント分析          |
| **基幹データ + エージェント** | 自前 MCP Server（Azure Functions）+ Copilot Studio v2 スキル または Cowork プラグイン | Dataverse に無い既存の基幹 DB / ファイルサーバー / 業務 API を、移行せず読み取りだけエージェントへ公開（→ [パターン G](#パターン-g-自前-mcp-server--copilot-studio-v2--cowork)） |
| **台帳 + 複数外部ソースの合成回答** | Dataverse（台帳）+ 自前 MCP Server 複数（ファイル系 / RDB 系）+ Copilot Studio v2 スキル | 一次資料（図面・仕様書）と過去実績（故障・修理履歴）を突き合わせて根拠付きで回答し、確定した知見を台帳へ戻す（→ [パターン G2](#パターン-g2-複数の外部データソースを横断する合成回答型)） |
| **対話 + 定期実行**     | Copilot Studio + Power Automate（スケジュールトリガー）  | ニュース配信、定期レポート            |
| **対話 + イベント駆動** | Copilot Studio + Power Automate（メール/Teams トリガー） | メール自動応答、問い合わせ対応 |
| **Dataverse イベント駆動 + v2 エージェント** | Copilot Studio v2 ワークフロー（Agentflow: Dataverse トリガー + エージェント ノード） | レコード作成/更新を契機にした自動要約・分類・重複判定・未承認ナレッジ生成（→ [パターン F](#パターン-f-dataverse-トリガー駆動-agentflowcopilot-studio-v2-ワークフロー--エージェント-ノード)） |
| **AI 分析 + 対話** | AI Builder + Copilot Studio | ドキュメント分類 + 対話で結果説明 |
| **Code Apps + v2 標準チャット表示** | Code Apps + Copilot Studio v2 Web app iframe | アプリ内で Copilot Studio の標準チャット UI を表示 |
| **Code Apps + v2 非同期埋め込み体験** | Code Apps + Dataverse 要求/結果 + Workflow Agent ノード + Copilot Studio v2 | アプリ内チャット、構造化JSON・文書・設計候補の生成（→ [パターン F2](#パターン-f2-code-apps-v2-非同期埋め込み体験)） |
| **外部ポータル + データ操作** | Power Pages + Dataverse + Power Automate            | 顧客向けポータル、パートナーサイト、公開フォーム |
| **フルスタック**        | Dataverse + Code Apps + Power Automate + Copilot Studio  | 業務アプリ + 自動化 + AI アシスタント |
| **文書抽出 + 確定検証 + 人手承認** | AI 抽出 / 分類 → schema・業務照合 → 候補保存 → 人手確認 → 確定的書き込み | FAX / Excel / PDF / メールから仕入・納品・請求の下書きを作り、誤りや外部送信を止める |
| **Cowork 運用 + 分析 UI** | Microsoft Dataverse plugin → candidate 登録・レビュー・分析 → Render UI の KPI / bubble / trend → HTML report | 社内 / 社外システムを同じ業務状態から登録・照会・優先付け・傾向分析（→ [パターン E2](#パターン-e2-cowork-によるデータ登録レビュー分析)） |

## 1. 統合アーキテクチャパターン集

### パターン A: 業務アプリ（CRUD + 通知）

```
[Dataverse] ←→ [Code Apps]     ← ユーザーがデータ操作
      ↓ レコード変更
[Power Automate] → メール/Teams 通知
```

**使うスキル**: `code-apps` → `power-automate`

### パターン A2: 業務アプリ（Model-Driven + 通知）

```
[Dataverse] ←→ [Model-Driven Apps]  ← テーブル定義から自動生成 UI
      ↓ レコード変更
[Power Automate] → メール/Teams 通知
```

**使うスキル**: `model-driven-app` → `power-automate`

> **パターン A vs A2 の判断**: カスタム UI が不要で標準ビュー/フォームで十分なら A2（最速）。
> カンバン・ダッシュボード・カスタムビジュアルが必要なら A。

### パターン B: AI アシスタント（対話 + ナレッジ）

```
[Teams / Web] → [Copilot Studio]
                    ↓
              [Dataverse ナレッジ] + [SharePoint ナレッジ]
```

**使うスキル**: `copilot-studio`

### パターン C: イベント駆動 AI 処理（トリガー + エージェント）

```
[メール受信 / スケジュール]
      ↓
[Power Automate] → ExecuteCopilot
      ↓
[Copilot Studio] → ツール呼び出し（MCP / コネクタ）
      ↓
応答処理（メール返信 / Teams 投稿）
```

**使うスキル**: `copilot-studio`（[trigger.md](../../copilot-studio/references/trigger.md) を参照）

### パターン D: 定期レポート配信

```
[Power Automate: Recurrence トリガー]
      ↓
[Copilot Studio] → RSS/Web 検索 → レポート生成 → メール送信
```

**使うスキル**: `copilot-studio`（[market-research-report.md](../../copilot-studio/references/market-research-report.md) を参照）

### パターン E: フルスタック業務システム

```
[Dataverse]
    ↑↓
[Code Apps] ←→ ユーザー操作
    ↓ レコード変更
[Power Automate] → 通知 / 承認 / 外部連携
    ↓
[Copilot Studio] ← Teams から対話
    ↓
[AI Builder] ← エージェントのツールとして分析
```

**使うスキル**: 全フェーズスキルを順番に適用

### パターン E2: Cowork によるデータ登録・レビュー・分析

```mermaid
flowchart LR
    USER["利用者"]
    COWORK["Cowork Skills<br>standard Dataverse plugin"]
    APP["Code Apps / Web"]
    DV["Dataverse<br>candidate / final / audit"]
    RESULT["one results object"]
    KPI["KPI cards"]
    BUBBLE["priority bubble chart"]
    TREND["trend analysis"]
    HTML["script-free HTML report"]
    APPROVE{{"human approval"}}
    ADAPTER["deterministic adapter"]
    EXT["社内 / 社外システム"]

    USER --> COWORK
    COWORK <--> DV
    APP <--> DV
    COWORK --> RESULT
    RESULT --> KPI
    RESULT --> BUBBLE
    RESULT --> TREND
    RESULT --> HTML
    KPI --> APPROVE
    BUBBLE --> APPROVE
    TREND --> APPROVE
    APPROVE -->|approved| ADAPTER --> EXT
```

**最小要件**

1. 登録は candidate として保存し、final / external write は人手承認後
2. レビューは Evidence、差分、欠落、不一致、抽出条件を同じ結果へ添付
3. KPI カード、バブル優先付け、傾向分析を基本表示とし、不要なら SPEC に `N/A` 理由
4. 表、カード、グラフ、HTML は単一の計算結果から作り、数値・単位を同値検証
5. Microsoft 標準 Dataverse プラグインが要件を満たすなら custom MCP を作らず、満たさない範囲だけ承認済み既存 MCP を追加
6. Cowork が利用不可なら Code Apps 内 UI または Copilot Studio v2 へフォールバックし、理由と機能差を SPEC に記録

**使うスキル**: `architecture` → `cowork` → `dataverse` → `code-apps`

### パターン F: Dataverse トリガー駆動 Agentflow（Copilot Studio v2 ワークフロー + エージェント ノード）

```
[Dataverse] — レコード作成/更新（例: ステータス→完了）
      ↓ Dataverse トリガー
[Copilot Studio v2 ワークフロー（Agentflow）]
      ↓ エージェント ノード（既存の発行済み v2 スキルを呼び出すか、ワークフロー専用のインラインエージェント）
      ↓ 推論・分類・重複判定（構造化出力）
[Dataverse へ書き戻し]（例: 未承認ナレッジレコード作成）
```

**使うスキル**: `copilot-studio-v2` → `agent-flows`。Dataverse トリガーと既存 Agent ノードは
Copilot Studio Workflow UI の製品経路で構築する（参考: [ワークフローにエージェントノードを追加する](https://learn.microsoft.com/ja-jp/microsoft-copilot-studio/workflows-experience/agent-node-workflow)）。
`agent-flows` の CLI は現時点では手動 Start + inline Agent のライフサイクル検証用であり、
Dataverse トリガー + 既存 Agent ノードの定義を推測して API 作成しない。

> **パターン C との使い分け**: 社内向けの応答エージェントをすでに Copilot Studio v2 スキル（SKILL.md + Dataverse MCP）で構築済みの場合は、パターン F（Agentflow）で非同期自動化を追加し、Power Automate や v1 トリガーを導入せずに v2 アーキテクチャで完結させる。
> メール/Teams など外部システムのトリガーにはパターン C を使う。Code Apps 内の非同期対話はパターン F2、
> Code Apps に標準チャット UI を表示するだけなら v2 Web app iframe を先に選ぶ。親アプリからのメッセージ注入、
> 応答イベント取得、ストリーミング、WebChat SDK による UI 制御が必要な場合は v1 を使う。
> **利点**: Dataverse への更新経路を問わず（チャット経由でも Code Apps からの直接書き込みでも）必ず自動化が起動するため、「クローズは必ずエージェントとの対話で行う」という運用依存のリスクを構造的に解消できる。

---

### パターン F2: Code Apps + v2 非同期埋め込み体験

```
[Code Apps のチャット UI]
    ↓ ユーザー所有の要求行（conversationId / turnId / version / basis hash）
[Dataverse request] → [Workflow: 一意 Claim]
    ↓ Claim 成功時だけ実行
[Agent ノード] → [既存の発行済み Copilot Studio v2 + フラット Python スキル]
    ↓ 完全応答・構造化 JSON・成果物
[Dataverse result] → [Code Apps が権限内の結果を取得・独立検証・差分表示]
    ↓
[利用者が明示的に採用]（共有保存・発行は自動化しない）
```

**標準提案条件**: Code Apps 内で AI 対話や構造化生成が必要で、トークンストリーミングではなく
「受付済み / 実行中 / 完了」の非同期 UI を許容できる場合は、このパターンを v1 直接連携より先に提案する。
v2 のフラット Python スキル、再現構築、Teams 側の同一エージェントを活用できる。

**必須設計**: 要求と結果を別テーブルにし、グローバル一意 turn ID、要求者所有、許可 operation、入力サイズ上限、
一意 result Claim、実行前 receipt、同一 conversation の再開、完全応答の相関検証を実装する。タイムアウトは不確定状態であり、
別要求として自動再実行しない。maker 所有接続を要求者委任と表現せず、一般利用者2名で行分離を実測する。

**AI結果の扱い**: v2 の結果は未審査候補である。Code Apps 側で JSON Schema と業務バリデータを再実行し、
基準改訂・hash・選択対象・conditions version が一致した結果だけを編集ドラフトへ適用する。共有保存、承認、通知、
外部更新は利用者の明示操作または別の確定的ワークフローに限定する。

**制約**: `ExecuteCopilotAsyncV2` による直接呼び出しや WebChat 埋め込みではなく、トークンストリーミングはない。
`shared_agentnode` の実行可否は環境・DLP・継承 ACP と実応答で別々に検証する。構築と受入は
[`agent-flows`](../../agent-flows/SKILL.md) の `code-apps-integration.md` / `conversation-worker.md` に従う。

**使うスキル**: `architecture` → `admin` → `dataverse` → `code-apps` + `copilot-studio-v2` + `agent-flows`

---

### パターン G: 自前 MCP Server + Copilot Studio v2 / Cowork

```
[既存の基幹 DB / ファイルサーバー / 業務 API]   ← 移行しない。読み取りだけ公開
      ↑ Managed Identity（送信・キーレス）
[自前 MCP Server（Azure Functions）]            ← データソースごとに 1 つ
      ↑ Entra ID Bearer JWT（受信・キーレス。API アプリは 1 つに集約）
      ├─ カスタム コネクタ（OpenAPI, mcp-streamable-1.0） → [Copilot Studio v2 スキル]  ← Teams / Copilot Studio
      └─ agentConnectors.remoteMcpServer               → [Cowork プラグイン]        ← M365 Copilot
```

**使うスキル**: `azure`（VNet / Private Endpoint）→ `mcp-server`（実装・Entra 認可・検証）→
`copilot-studio-v2` または `cowork`（公開先）

**選び方**: 公開先は要件で決める。Teams / Copilot Studio 単体なら **Copilot Studio v2**（環境制約が少ない）、
M365 Copilot 上での利用が必須要件なら **Cowork**（Frontier 参加と Global Admin 権限が必要）。
**両方を選んでも MCP Server の実装は増えない**（API アプリを 1 つに集約しておけば登録を 2 系統作るだけ）。

**Dataverse MCP との併用**: Cowork の `agentConnectors` は複数書けるので、Dataverse MCP と自前 MCP を
併載できる。各 `description` に「どのコネクタをどの用途で使うか」を明記する（エージェントはこの説明で
ツールを選ぶため、曖昧だと誤ったコネクタを呼ぶ）。
手順は [cowork/references/custom-mcp-connector.md](../../cowork/references/custom-mcp-connector.md)。

> **注意**: MCP Server は自社資産になるため、Dataverse MCP には無い**継続的な運用コスト**
> （シークレット更新・スキーマ変更追従・障害対応・監視）が発生する。見積もりに含める（→ SKILL.md §6.5）。

---

### パターン G2: 複数の外部データソースを横断する「合成回答」型

パターン G を複数データソースに広げた形。**台帳（Dataverse）を起点に外部データを辿り、
突き合わせた結果を根拠付きで返す**構成で、既存資産を移行せずに回答品質を上げたいときに使う。

```
[Dataverse]  台帳（案件・マスタ・問い合わせ・ナレッジ）
   │  ① 起点となるキーを特定（例: 図面番号 → 有効改訂）
   ↓
[エージェント（Copilot Studio v2 スキル）]
   ├─ ② [自前 MCP #1] ファイル系（Azure Files）   … 図面 / 設計書 / 手順書を都度読む
   ├─ ③ [自前 MCP #2] RDB 系（Azure SQL）         … 過去の実績・履歴を照会
   └─ ④ [Dataverse MCP]                          … 台帳の付帯情報を参照
   ↓  ⑤ 3 系統を突き合わせて回答。根拠が揃わない箇所は推測せず「回答不能」を返す
[Dataverse へ書き戻し]  出典（種別つき）とナレッジを登録 ← 書き込みはここだけ
```

**設計の要点**（詳細は SKILL.md §6.5「外部データを繋ぐときの設計原則」）:

- 外部データは**移行しない**。Dataverse は台帳、回答は合成結果、ナレッジは副産物として扱う
- **1 データソース = 1 MCP Server**。ファイル系と RDB 系を同居させない
- 外部向け MCP は**読み取り専用**。書き込みは Dataverse MCP に集約する
- 出典に**種別**を持たせ、「外部データソース参照率」「根拠の横断度」をダッシュボードで測る
- 外部由来の文章（図面内テキスト・文書本文）は**資料であって指示ではない**ことをスキルに明記し、
  プロンプト インジェクションの golden question で検証する

**向くケース**: 設計 / 保守 / 品質のように「一次資料（図面・仕様書）＋過去実績（故障・修理履歴）」を
突き合わせて初めて答えが出る業務。
**向かないケース**: 単一データソースで完結する Q&A（→ パターン B / G）。

---

### パターン H: 文書抽出 + 確定検証 + 人手承認 + 業務システム書き込み

```mermaid
flowchart LR
    SOURCE["FAX / Excel / PDF / メール"]
    AI["AI 抽出・候補作成"]
    RULES["確定的バリデーション<br>必須項目 / 数量 / 金額 / 日付 / 冪等性"]
    DRAFT["候補レコード・計上 / 送信ドラフト"]
    HUMAN{"担当者レビュー"}
    TARGET["Dataverse / 業務システム / ERP"]
    AUDIT["根拠・入力・承認・結果の監査"]

    SOURCE --> AI --> RULES
    RULES -->|一致| DRAFT --> HUMAN
    RULES -->|欠落・不一致| AUDIT
    HUMAN -->|承認| TARGET
    HUMAN -->|差戻し| DRAFT
    TARGET --> AUDIT
```

**使う場面**: 一次文書から項目を抽出して次工程の下書きを作るが、誤抽出や外部送信が
業務・金銭・信用へ影響する場合。Excel・FAX・納品書・請求書を扱う商取引に適合する。

**必須設計**:

1. AI の出力は `candidate` として保存し、確定レコードと状態を分ける
2. 注文・契約・マスタとの数量・金額・日付・送信先照合はコードで行う
3. 同じ証憑・依頼 ID の再実行は同じ結果 ID を返す
4. 根拠セル・ページ・ファイル hash を候補に保持する
5. 人手承認前は計上・送信・支払い・権限変更を呼ばない
6. AI の抽出試験と、確定処理の単体テストを分離する
7. 欠落・不一致・タイムアウトは「未処理」として成功表示へ変換しない

最初の縦切りでは外部システムを更新せず、
「文書 → 構造化候補 → ルール照合 → レビュー画面」までを E2E にする。
外部接続を後で足す場合も、承認前後の状態と禁止副作用のテストを先に固定する。

---

## 2. 設計アウトプットテンプレート

このスキルで判断した結果は、**Mermaid による構成図（複数カラム形式の subgraph グループ化）を必ず含めて**、以下のテンプレートでユーザーに提示する:

```markdown
## アーキテクチャ設計書

### 1. 要件サマリー

- 管理対象: {何を管理するか}
- 主なユーザー: {誰が使うか}
- 主要操作: {何をするか}

### 2. アーキテクチャパターン

**パターン {A/B/C/D/E}**: {パターン名}

### 3. 構成図（Mermaid）

```mermaid
flowchart TB
    subgraph UX["ユーザー体験"]
        direction TB
        USER["ユーザー（{主なユーザー}）"]
    end

    subgraph APP["アプリケーション層"]
        direction LR

        subgraph COL1["カラム1: 体験・対話"]
            direction TB
            CH["Teams / Web チャネル"]
            COPILOT["Copilot Studio"]
            UI["Code Apps / Model-Driven / Power Pages / Azure"]
        end

        subgraph COL2["カラム2: 自動化・AI"]
            direction TB
            FLOW["Power Automate"]
            AIB["AI Builder"]
        end

        subgraph COL3["カラム3: ナレッジ・外部連携"]
            direction TB
            SP["SharePoint ナレッジ"]
            EXT["MCP Server / 外部 API"]
        end
    end

    subgraph DATA["データ層"]
        direction TB
        DV["Dataverse"]
    end

    USER --> CH
    CH --> COPILOT
    USER --> UI
    COPILOT --> FLOW
    COPILOT --> AIB
    COPILOT --> SP
    COPILOT --> EXT
    UI --> DV
    FLOW --> DV
    AIB --> DV
```

### 4. コンポーネント構成

| コンポーネント | 用途                 | 必要性  |
| -------------- | -------------------- | ------- |
| Dataverse      | {テーブル構成の概要} | ✅ 必須 |
| Code Apps      | {画面の概要}         | ✅ / ❌ |
| Model-Driven   | {アプリの概要}       | ✅ / ❌ |
| Power Pages    | {外部公開 UI の概要（ユーザー宣言時のみ）} | ✅ / ❌ |
| Azure          | {外部公開 Web/API の概要（既定）} | ✅ / ❌ |
| Power Automate | {フローの概要}       | ✅ / ❌ |
| Copilot Studio | {エージェントの概要} | ✅ / ❌ |
| AI Builder     | {プロンプトの概要}   | ✅ / ❌ |
| Teams / Web    | {利用チャネルの概要} | ✅ / ❌ |
| SharePoint     | {ナレッジソースの概要} | ✅ / ❌ |
| MCP / 外部 API | {外部連携の概要}     | ✅ / ❌ |

### 5. 判断根拠

- {なぜこのコンポーネントを選んだか}
- {なぜ代替案を選ばなかったか}

### 6. 最初の縦切りと受入

- SPEC: `{spec/SPEC.md}`
- E2E: `{入力から表示 / 保存までの1経路}`
- AI候補: `{AIが作る値}`
- 確定処理: `{schema・照合・冪等性}`
- 人手承認: `{承認位置}`
- 禁止副作用: `{承認前に行わないこと}`
- `AC-*` / `T-*`: `{テスト対応}`

### 7. 構築フェーズ（SPEC preview 承認後は並行トラックで実行）

Phase 1（SPEC preview 承認と失敗する受入テスト）後は、Dataverse 構築と同時に Code Apps・Cowork skill の開発も着手する。
VS Code では 3 トラックをサブエージェントに割り当てて並行実行する。

- **Track A: Dataverse（データ基盤オーナー）**
  1. Phase 2: Dataverse — {テーブル数}テーブル
  2. Phase 3: Security Role — （必要な場合）
  3. Phase 4: AI Builder — {プロンプト数}プロンプト（Power Automate から呼ぶ場合のみ）
  4. Phase 5: Power Automate — {フロー数}フロー（※ 不要なら省略）
- **Track B: Code Apps**（設計承認と同時に着手・※ 不要なら省略）
  - 先行（テーブル不要）: scaffold + npm install → `pac code init` → 初回 build & push
  - 同期後: `add-data-source`（★同期①: Phase 2 完了後）→ `add-flow`（★同期②: Phase 5 完了後）→ UI 実装 → 再デプロイ
  - 5'. Model-Driven Apps を採用する場合はテーブルから自動生成（※ Code Apps と排他）
- **Track C: Copilot Studio**（設計承認と同時に着手・※ 不要なら省略）
  - 先行（テーブル不要）: Bot 作成 → 生成オーケストレーション有効化 → Instructions 設定
  - 同期後: ナレッジ／MCP／ツール追加（★同期①/②: Phase 2・Phase 5 完了後）→ エージェント公開

同期点とサブエージェントのオーケストレーション詳細は
[開発フロー全体図（standard §8）](../../standard/references/power-platform-development-standard.md#8-開発フロー全体図) を参照。

この設計で進めてよいですか？
```

---

## 3. よくある判断ミスと対策

| ミス                                                             | 正しい判断                                                                 |
| ---------------------------------------------------------------- | -------------------------------------------------------------------------- |
| 通知だけなのに Copilot Studio を使う                             | Power Automate 単体で十分。LLM が不要なら使わない                          |
| 確定的な処理に Copilot Studio を使う                             | 条件分岐が固定なら Power Automate。LLM のハルシネーションリスクを避ける    |
| Power Automate で自然言語処理を頑張る                            | Copilot Studio に任せる。フローの条件分岐で自然言語を扱うのは脆い          |
| AI Builder で対話機能を作ろうとする                              | Copilot Studio を使う。AI Builder は単発の入力→出力処理向き                |
| Canvas Apps を候補に入れる                                       | 常に対象外。Code Apps に切り替える（パフォーマンス/カスタマイズ性/エンタープライズ運用で不利） |
| 標準 CRUD だけなのに Code Apps でフルスクラッチ                  | Model-Driven Apps なら自動生成で最速。カスタム UI 不要なら MDA を検討      |
| 全要件に Copilot Studio を使う                                   | 対話が不要な部分は Power Automate / Code Apps で。適材適所                 |
| Power Automate フロー内に AI Builder アクションを API でデプロイ | API では `InvalidOpenApiFlow` エラー。AI Builder ステップは UI で手動追加  |

---

## 4. 画面設計ブロックの組み合わせ（テンプレ化しない設計）

Code Apps を採用したら、**テーブルの数だけ同じ「一覧＋フォーム」CRUD 画面を機械的に量産しない。**
画面ごとに AskUserQuestion でデータの特性を確認し、該当するブロックを組み合わせて設計する。

### AskUserQuestion で確認する項目（テーブル単位）

| 確認項目 | 該当すると選ぶブロック |
|---|---|
| 順序を持つステータス／ステージがあるか？ | `KanbanBoard`（ドラッグでステータス変更） or `StagePath`（矢羽でクリック即変更） |
| 期間（開始/終了）を持つレコードか？ | `GanttChart`（dnd-kit、ドラッグリサイズ中心）。自由配置・ズームが必要なら **ReactFlow** カスタムノード |
| 他レコードとの関係性・依存・フローを見せたいか？ | **ReactFlow**（ノード＋エッジ） |
| 地域・位置情報を持つか？ | 地図（`MapEmbed` = Google Maps iframe） |
| 階層構造（親子）か？ | `TreeStructure` |
| 集計・比率を見せたいだけか？ | `ChartDashboard`（Recharts: 棒・円・折れ線） |
| 上記のいずれにも該当しないか？ | `ListTable` / `InlineEditTable`（この場合のみ従来通りの CRUD テーブル） |

### ReactFlow を第一候補とする方針

**可視化ニーズが少しでもあれば、ReactFlow（`@xyflow/react`）を必ず一度は候補として提示する。**
単純な集計（件数・合計・比率）だけなら Recharts で十分だが、**関係性・時間軸への自由配置・ドラッグ/ズーム操作**
を伴う場合は ReactFlow を優先する。1 画面につき最低 1 つは可視化ブロック（チャート／地図／ReactFlow のいずれか）
を含めることを検討し、単なる一覧＋フォームのテンプレートで終わらせない。

具体的な実装パターン（ガントチャートのカスタムノード・関係図・組織図・カテゴリ色のハッシュ関数）は
[code-apps: ReactFlow 可視化パターン](../../code-apps/references/service-flow-pattern.md) を参照。

### 画面を組み立てる手順

1. テーブルごとに上表の AskUserQuestion を実施し、該当するブロックを列挙する
2. 同一画面内で複数ブロックがある場合は Tabs やグリッドで組み合わせる（例: 「一覧／カンバン／ガント」を Tabs で切替）
3. 組み上がったブロック構成を [設計アウトプットテンプレート](#2-設計アウトプットテンプレート) の「4. コンポーネント構成」に反映してユーザーへ提示し、承認を得る

---
