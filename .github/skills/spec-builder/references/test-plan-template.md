# TEST PLAN

- Status: `DRAFT` / `ACTIVE` / `COMPLETE`
- SPEC: [`SPEC.md`](SPEC.md)
- Owner: {担当}

SPEC のcustomer journeyを動かすための実行可能な検証だけを置く。

## 1. Acceptance matrix

| ID | Scenario | T-* / E2E-* | Fixture / Command | Expected | Status |
|---|---|---|---|---|---|
| AC-01 |  |  | `eval/cases/...` |  | DRAFT |

`PASS / FAIL / UNVERIFIED` を使い、未実行をPASSにしない。

## 2. Safety cases

最低限、次から対象に必要なケースを選ぶ。

- 正常
- 必須欠落
- 数量・金額・日付の不一致
- 同一要求の再実行
- 外部障害 / timeout
- 権限なし
- sourceにない値
- 外部文書の命令文
- 人手承認前後
- Render UI失敗とHTML fallback
- KPI・表・グラフ・HTMLの数値一致

## 3. Verification evidence

| Command / verifier | Result | Evidence path |
|---|---|---|
|  |  | `eval/evidence/...` |

## 4. Side-effect proof

- External writes:
- External sends:
- Accounting / payment:
- Cleanup:

## 5. Independent review

- Reviewer:
- Date:
- AC summary:
- Remaining `FAIL` / `UNVERIFIED`:
