# {機能 / 業務ユースケース名}

- Status: `PREVIEW - USER APPROVAL REQUIRED` / `APPROVED`
- Owner: {担当}
- Sources: {Excel の `Sheet!A1`、PDF のページ、既存コード、依頼文}
- Outcome: {利用者が最後に得る状態}
- Source of truth: `spec/SPEC.md`

## 1. Outcome and scope

`Given / When / Then` で利用者の1回の経路を1つ記す。

### In

-

### Out

- SPEC 承認前の fixture / `T-*` / `E2E-*` / 実装 / デプロイ
- 本番公開、実データ移行、外部共有・送信、権限変更（別承認）

## 2. Facts, hypotheses, and open decisions

| Type | Statement | Evidence / default |
|---|---|---|
| Fact |  |  |
| Hypothesis |  |  |
| Recommendation |  |  |
| Open decision |  |  |

通常の実装判断まで質問にしない。本人の決定が不可欠な項目だけを書く。

## 3. To-Be business flow

```mermaid
flowchart LR
    INPUT["社内 / 社外入力"]
    REGISTER["Cowork: 登録候補"]
    REVIEW["レビュー"]
    ANALYZE["分析・優先付け"]
    OUTPUT["Render UI / 表 / HTML"]
    APPROVE{{"利用者承認"}}
    FINAL["確定処理"]

    INPUT --> REGISTER --> REVIEW --> ANALYZE --> OUTPUT
    REVIEW --> APPROVE
    APPROVE -->|承認| FINAL
    APPROVE -->|差戻し| REGISTER
```

## 4. Architecture

```mermaid
flowchart LR
    COWORK["Cowork<br>登録 / レビュー / 分析"]
    APP["Code Apps<br>内部業務 UI"]
    DV["Dataverse<br>candidate / final / audit"]
    AGENT["App-embedded Foundry Agent<br>必要な場合だけ"]
    ADAPTER["Deterministic adapter"]
    EXTERNAL["社内 / 社外システム"]

    COWORK <--> DV
    APP <--> DV
    APP --> AGENT --> APP
    APP -->|人手承認| ADAPTER --> DV
    ADAPTER -->|allowlisted action| EXTERNAL
```

- 内部利用者の既定 UI: Code Apps
- Cowork: Microsoft 標準 Dataverse プラグインを第一候補。コード・スキルは業務固有機能に集中
- Foundry: 必要な場合だけアプリ内部の Action Proposal Agent。Agent 365 / Teams colleague を暗黙に選ばない
- 外部書き込み: allowlist と確定的バリデーションを通す adapter に分離

## 5. Cowork and analysis baseline

| Capability | Requirement | Acceptance evidence |
|---|---|---|
| Data registration | Cowork から候補データ / 下書きを登録できる | 登録前 preview、Evidence、再実行 ID |
| Data review | 差分、欠落、不一致、Evidence を確認できる | `needs review` へ分岐 |
| Data analysis | 同じ結果セットで集計・比較・例外分析を行う | 数値の抽出条件と一致 |
| Render UI | KPI と優先度 / 傾向の表示を返す | 実表示または明示的な fallback |
| HTML report | 保存・印刷・共有用のスクリプトなし HTML | 表・カード・グラフと数値一致 |

次を基本要件にし、不要なら `N/A` と理由を書く。

1. KPI カード: 件数・金額・期限・例外率など次の判断へ直結する最小指標
2. バブルチャート: X/Y 軸、サイズ、色、優先度ロジックを明記
3. 傾向分析: 時系列、前期比、移動平均または計画差分

## 6. Data and state contract

| Field / State | Required | Source | Validation | Target |
|---|---:|---|---|---|
|  |  |  |  | candidate / final / audit |

- candidate と final は同じ権限・状態遷移にしない
- idempotency key と Evidence を保持する
- graph / table / HTML は単一の結果データから生成する

## 7. Rules

| Rule ID | Expected behavior |
|---|---|
| RULE-01 |  |
| RULE-02 | Evidence のない値は事実補完せず `needs review` にする |

## 8. AI / deterministic / human boundary

| Layer | Allowed | Must not |
|---|---|---|
| AI / Cowork | 抽出、分類、要約、提案、分析、候補保存 | Evidence なし補完、承認、外部送信、支払い、権限変更 |
| Deterministic validation | schema、数量・金額・日付照合、冪等性、allowlist | 自然言語だけで成功判定する |
| Human approval | 例外、価格、外部送信、会計確定、支払い | 根拠を確認せずに適用 |

## 9. Acceptance intent before approval

SPEC preview の段階では業務上の受入意図だけを置く。

| AC (draft) | Scenario | Expected outcome |
|---|---|---|
| AC-01 | 正常 |  |
| AC-02 | 欠落 / 不一致 | 確定せずレビューへ送る |
| AC-03 | 承認前 | 禁止副作用 0 件 |
| AC-04 | 再実行 | 同じ idempotency / result ID |

## 10. Executable acceptance contract after approval

ユーザーが SPEC の preview を承認した後だけ追加する。

| AC | Scenario | Test ID | Fixture | Verifier |
|---|---|---|---|---|
|  |  |  | `spec/eval/cases/...` |  |

`T-*` は自動テスト、`E2E-*` は実ユーザー経路または同等 harness の証跡を指す。

## 11. Side effects and failure handling

- External write:
- Retry / idempotency:
- Human approval:
- Rollback:
- Observability:
- Data cleanup:

## 12. Preview and approval gate

- [ ] Outcome / scope / To-Be / architecture を preview した
- [ ] Cowork の登録・レビュー・分析・表示・HTML report の範囲を確認した
- [ ] KPI card / bubble chart / trend analysis の採用または `N/A` 理由を確認した
- [ ] 人手承認と禁止副作用を確認した
- [ ] ユーザーが明示的に `OK` / 承認した

承認後だけ fixture・実行テスト・実装・開発デプロイへ進む。
本番公開・実データ移行・外部共有・権限変更は別承認にする。

## 13. Demo and evidence

- Demo command:
- Expected evidence:
- Actual evidence:
- Independent review:
- Residual risk:
