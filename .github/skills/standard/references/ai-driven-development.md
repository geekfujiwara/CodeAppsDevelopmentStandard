# AI 駆動開発: Narrative SPEC / TEST-PLAN / BUILD-BACKLOG standard

AI コーディングで重視するのは、文書量ではなく、**実装者と独立レビュー担当が同じ完了条件へ機械的に戻れること**である。
利用者向けの正は `spec/SPEC.md`、実行可能な完了条件は `spec/TEST-PLAN.md`、
作りながら変わる実装詳細は `spec/BUILD-BACKLOG.md` として分離する。

## 1. SPECはナラティブと図で速く合意する

```text
spec/
├── SPEC.md                 # subgraph Mermaid + customer journey + boundaries
├── TEST-PLAN.md            # approved AC / T / E2E / fixture / evidence
├── BUILD-BACKLOG.md        # mutable fields / API / state / UI / decisions
├── input/                  # original sources
├── output/
│   └── staging/            # source evidence
├── eval/
│   └── cases/              # approved fixtures
└── .cache/
    └── conversion-checklist.json
```

`SPEC.md` は次だけを持つ。

1. 冒頭のsubgraph付きMermaid。日本語カードは `<br/>` で折り返す
2. Mermaid直後のcustomer journey
3. 初回デプロイで動かす1経路
4. 利用者が最後に得る状態
5. Code Apps / Cowork / Dataverse / Foundryの主要責務
6. candidate / final / approvalと高リスク副作用の境界
7. 参照Evidenceとpreviewチェックリスト

SPECへfield、API、state、詳細ルール、`AC-*` / `T-*` / `E2E-*`の一覧を載せない。
詳細は作ってから変わる前提で `BUILD-BACKLOG.md` と `TEST-PLAN.md` へ置く。

旧 `spec/output/docs/` の5文書は既存案件の互換・監査用途にだけ残し、新規案件では生成しない。
同じ要件を複数ファイルへコピーしない。

## 2. 初期提案の既定: Cowork + analytics

社内・社外システムを扱う依頼では、会社の Cowork 利用が許可されている前提で、
`spec/SPEC.md` に次の利用面を最初から提案する。

| 面 | 既定 |
|---|---|
| データ登録 | Cowork は candidate / draft を登録し、final を直接作らない |
| データレビュー | Evidence、差分、欠落、不一致、例外をレビューする |
| データ分析 | 同じ Dataverse 結果から集計・比較・傾向・例外を分析する |
| Render UI | KPI カード、バブルチャート、傾向グラフ、表を返す |
| HTML report | 保存・印刷・共有用の script-free HTML を生成する |

次の3表示は業務分析の基本要件とする。

1. **KPI カード**: 件数、金額、期限、例外率など
2. **バブルチャート優先付け**: X / Y / size / color の意味と優先式を記録
3. **傾向分析**: 時系列、前期比、移動平均、計画差分

不要なら `N/A`・理由・代替・不足データを SPEC に記す。
カード・グラフ・表・HTML は一つの計算結果から作り、数値が同じであることをテストする。
Cowork が利用不可の場合は Code Apps 内 UI または Copilot Studio v2 を代替にするが、
理由と機能差を SPEC に残す。

## 3. preview / approval / implementation の三段ゲート

```text
source evidence
  ↓
spec/SPEC.md preview
  ↓ user preview / explicit OK
TEST-PLAN.md + BUILD-BACKLOG.md + fixtures + failing T-*
  ↓
vertical slice implementation
  ↓
E2E + independent review
  ↓
development deployment
```

### Gate A: SPEC preview

ユーザーへ最初に提示するのは短い `spec/SPEC.md` だけでよい。
図とcustomer journeyを読めば、誰が登録し、誰が見るか、どこからreportが出て、
Foundryが何を提案し、どこで人が承認するかが分かる状態にする。
この段階では fixture、`T-*` / `E2E-*`、コード、cloud resource、deploy を作らない。

### Gate B: explicit approval

ユーザーが `OK`、`承認`、または同等の明示表現を返した後に、
`TEST-PLAN.md` へ `AC-*` を確定し、`BUILD-BACKLOG.md` へ可変詳細を登録して、
fixture と失敗するテストを作る。
チャットの「OK」を SPEC の Status / Change history へ記録する。

SPEC 承認は、開発範囲の受入条件へは適用するが、本番公開・実データ移行・外部共有・社外送信・
権限変更・管理者同意を包括許可しない。

### Gate C: implementation / deployment

テスト失敗を確認した後だけ実装する。predeploy、type-check、lint、unit、integration、E2E を通し、
`SpecQualityReviewer` の独立レビュー後に開発環境へデプロイする。

## 4. 「動くもの」と「正しいもの」を分離しない

デモを先に見せることは推奨する。ただし、動いた画面やモデル応答を受入としない。
最初の縦切りでも、次を一つの経路として作る。

```text
入力 / 登録
  → candidate 保存
  → deterministic validation
  → 人手 preview
  → KPI / graph / table / report
  → 承認
  → allowlisted final action
  → audit
```

UI、API、モデル応答だけを E2E 完了としない。認可、保存先、Evidence、外部副作用まで確認する。

## 5. 受入条件は TEST-PLAN で固定する

受入条件は `TEST-PLAN.md` に置き、`AC-*`、自動テスト `T-*`、実ユーザー経路 `E2E-*` で表す。
SPECへ一覧表を増やさない。

| 種別 | 例 | 役割 |
|---|---|---|
| 業務ルール | `RULE-03` | 数量が注文と異なる場合は確定しない |
| 受入条件 | `AC-07` | 不一致を保留にし、確定系を呼ばない |
| 自動テスト | `T-07` | `AC-07` を fixture とコードで再現する |
| E2E 証跡 | `E2E-07` | 実環境または同等 harness の実行結果 |

一つの `AC` は少なくとも一つの verifier を持つ。

- unit / integration / browser test
- build / type / lint / static validation
- 実 API の read-back
- 実ブラウザー操作
- Cowork の実表示と Output folder の HTML preview
- 業務担当者評価

fixture に必要な観点:

- 正常
- 必須項目欠落
- 数量・金額・日付の不一致
- 再実行 / duplicate
- timeout / external outage
- unauthorized user
- source にない値
- instruction-bearing external document
- approval before / after

## 6. AI、確定処理、人間の境界

| 層 | 担当 | 禁止 |
|---|---|---|
| AI / Cowork / Foundry | 抽出、分類、要約、候補、分析、次の操作提案 | Evidence なし補完、直接承認、外部送信、支払い、権限変更 |
| 確定処理 | schema、照合、権限、冪等性、状態遷移、allowlist | 自然言語だけで成功判定 |
| 人間 | 価格、例外、送信、会計確定、支払い等の承認 | Evidence を見ずに AI 出力を流用 |

Foundry は application-internal Action Proposal Agent として使う。
Application -> Entra protected broker -> Managed Identity -> Foundry -> validated proposal -> UI approval
-> deterministic adapter を基本にし、Agent 365 / Teams colleague は明示依頼時だけとする。

## 7. SPECとBUILD-BACKLOGの役割

詳細クラス図や画面ツリーを先に作らない。次の境界だけを固定する。

- source / system of record
- candidate / final / audit
- synchronous / asynchronous / retry
- human approval
- external side-effect allowlist
- monitoring / recovery / rollback

実装で判明したfield、API、state、UI、connector、idempotency、rollbackの詳細と変更理由は
`BUILD-BACKLOG.md` に記録する。

Code Apps は内部ユーザーの既定 UI、Cowork は標準 Dataverse plugin を使う登録・レビュー・分析面、
Dataverse は candidate / final / audit の共有状態とする。
Power Pages は外部ユーザー、Azure Static Web は Power Platform 外の要件がある場合に比較する。

## 8. 分析出力の同値性

KPI、バブルチャート、傾向、表、HTML は同じ `results.json` または同等の単一計算結果から作る。
異なる層が再計算しない。

テストする項目:

- 行数 / 件数 / COUNT の一致
- 単位と単位ごとの分離
- KPI と表の合計一致
- bubble の x / y / size / color の意味
- trend の期間・sort・欠損期間
- Render UI fallback
- script-free HTML の preview
- 内部識別子の露出なし

## 9. 独立レビューと完了証拠

実装者とは別コンテキストで `SpecQualityReviewer` を動かす。
SPECの図・customer journeyと、`TEST-PLAN.md` の各AC、`BUILD-BACKLOG.md` の変更・証拠を照合し、
各ACを `PASS / FAIL / UNVERIFIED` とする。

完了報告には少なくとも次を含める。

- SPEC status と approval evidence
- 実行した test / lint / build / predeploy コマンド
- success / fail count
- E2E と実ブラウザー / Cowork / API read-back の証跡
- graph / table / HTML の同値性
- external side effect count
- 未検証・未承認・外部依存
- AC / T / E2E の対応

「テストファイルを作った」「URL を発行した」「HTTP 200 だった」だけでは完了としない。

## 10. 参考一次情報

- [Claude Code Best Practices](https://code.claude.com/docs/en/best-practices)
- [Anthropic: Demystifying evals for AI agents](https://www.anthropic.com/research/demystifying-evals-for-ai-agents)
- [GitHub Spec Kit](https://github.github.com/spec-kit/)
- [Kiro Specs](https://kiro.dev/docs/specs/)
