# Run-scoped workflow（再実行・履歴保全）

年度デモや審議フローを「既存レコードを初期化する」方式にすると、監査履歴が失われ、
同じ reset を再送したときに duplicate や 2 active run が発生する。
再実行は immutable な新 run として作る。

## 1. 契約

1. 固定履歴は更新・削除しない。
2. 再実行対象だけ新しい run を作り、`predecessor` を保持する。
3. 同じ環境・年度に `active=true` は 1 件だけ。
4. request key を idempotency key とし、同じ key の再試行は同じ run を再利用する。
5. seed は `name` / natural key で冪等にし、途中失敗後も不足分だけ再作成する。
6. switch 前に候補、照会、回答の件数を read-back する。
7. switch 後に active 1 件と source hash、件数、監査イベントを read-back する。

```text
fixed FY histories
   -> archived run n
   -> reset request
   -> inactive staged run n+1
   -> configured candidate count / configured review count / all pending responses
   -> count read-back
   -> archive n
   -> activate n+1
   -> exactly-one-active read-back
```

## 2. live と fixture の切り分け

Power Apps host では Dataverse failure を fixture へ黙ってフォールバックしない。
bundle 内 fixture は source hash の照合・分析根拠の補完だけに使い、
Dataverse の候補集約・回答・run 状態と drift があれば明示エラーにする。
local browser の fixture は UI 開発用で、live と同じ表示には使わない。

## 3. 監査

最低限、次を audit details に保存する。

- request key、predecessor run、successor run
- before / after version、候補・照会・回答件数
- source hash、snapshot date
- actor channel、occurredAt、read-back hash
- external send 0 または別承認の対象

reset、message approval、response write、materialization は別 action として記録する。

## 4. 成果物化

`completedCount == expectedCount` の完了条件を満たさない run は、生成・公開を止める。
完了後の成果物は run ID の子フォルダへ置き、historical artifact の URL を上書きしない。
manifest と各 Office / HTML / JSON には run ID、run state、source hash、
materializedAt を含める。

## 5. E2E

最低限、次を 1 件の固定 fixture と live read-back で確認する。

- 同じ request key を 2 回送っても run が増えない
- 1 回目を途中で止め、同じ key で再試行して不足分だけ完成する
- active は常に 1 件以下で、最終的に 1 件
- fixed fiscal years の hash / count が変わらない
- archived run の回答と成果物 URL が保持される
- incomplete run の成果物化は exit code 2 の「blocked」とし、成功にはしない
