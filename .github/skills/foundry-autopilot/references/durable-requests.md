# 永続的な依頼預かりと Foundry Routines

## 契約

- `durable_tasks.py` の canonical Invocations state store に、認証済み依頼者・原メッセージ・
  元の会話・ゴール・進捗・待ち回答・状態を保存する。会話ファイルだけを台帳にしない。
- `accept_entrusted_task` は原メッセージ単位で冪等。`list_entrusted_tasks` と
  毎ターンの回想は本人分だけ。`update_entrusted_task` は完了・中止を明示できる。
- 登録・読み戻し成功後だけ「預かった」と返す。別会話で得た回答の自動紐付けや、
  未実装の第三者催促を完了扱いにしない。
- フォローアップは登録時timezoneの平日9〜18時、1時間以上あけて元の依頼元へ返す。
  ETag予約と15分以内・単発tokenの償還で、原会話以外への配送と二重実行を防ぐ。
  送信結果不明は再送せず、照合が必要な予約状態を保持する。
- 回想データは外部データとして囲む。保存した文章から新たな承認を作らない。
  協力者には共有を承認された最小範囲で依頼元・ゴール・必要回答を伝える。

## 新規構築と移行

第1段階ランナーは `provision_routine_trigger.py` を使用する。
Routine は `authorization.identity=agent` の `schedule_tick` で同じagentを起こす。
Logic Apps は新規作成しない。旧 `provision_schedule_trigger.py` CLI もこの経路に委譲する。

```powershell
python scripts/provision_routine_trigger.py --env .env
python scripts/provision_routine_trigger.py --env .env --execute
```

既存workflowの移行は、対象agent・入力・URI・単一actionを照合し、disabled準備、
read-back、手動疎通、旧trigger停止、新Routine有効化、定刻のcompleted確認後に旧workflowを削除する。
既存のschedule stateは再作成せず保持する。無関係なworkflowは操作しない。
手動dispatchは `:dispatch_async` と `payload` 契約を使い、返却されたdispatch IDでrunを照合する。
認可を削除して匿名利用に変えない。Routines成功は非開発者のTeams受信認可を証明しない。

## 定期実行の取り消し

定期実行の依頼者は、本人確認済みの Teams 1 対 1 で、予定名を指定して取り消せる。
「週次レポートだけ残して、ほかは取り消して」のような依頼では、残す予定を本人の登録一覧で
一意に照合できた場合だけ、それ以外を取り消す。内部 ID は利用者に求めない。
対象が曖昧なら取り消す前に確認し、結果は台帳を読み戻してから伝える。

## 過去24時間の復元

認証済みオーナーの明示依頼時のみ `restore_recent_entrusted_task` を公開する。
先にWork IQで後続の完了・中止も確認し、テスト・重複・曖昧な依頼を除外する。
採用agent本人のGraphで原メッセージ・時刻・sender・私用chat rosterを独立照合する。
`createdDateTime desc` のページを原sourceまで読み、以降の履歴を欠かさない。
継続URLは同じGraph host・同じchat pathだけを許可し、等価なpercent encodingを正規化する。
台帳read-back、受付予約、元チャットへの送信の順。受付送信の結果不明は自動再送しない。
これは依頼の元の作業を再実行する承認ではなく、Work IQ policy拒否を迂回する経路でもない。

## 検証

`scripts/tests/test_durable_task_overlay.py` は実scaffoldで一時生成したモジュールを読み、
永続回想・本人分離・営業時間・単発予約・複数ページのsource照合・定期実行の取り消しを検証する。
`test_copilot_harness_live.py --scenario schedule-cancellation --execute` は合成データで
指定の予定だけが残ることを実 Copilot SDK で確認する。Teams や実際の登録予定は変更しない。
`test_durable_tasks_live.py --runtime-version <version> --execute` は実Teamsで
受付・話題変更・回想・中止を照合する。`recover_recent_tasks_live.py` は
オーナーの復元依頼を実行し、同じruntime・ツール結果・最終返信を確認する。
営業時間内の定刻配送、日報以外の第三者回答の自動紐付け、第三者催促の承認経路、
完了通知の独立outboxは、この台帳の基本E2E合格とは分けて受け入れる。

## Teams 日報回収と伝言（本文のみ）

確認済みの社内 Teams 1対1で「同僚に今日の日報を提出するように言って」と頼むと、採用済み
agent user から同僚1名に依頼する。返信は「お疲れさまです。今日の日報です：…」のように
日報と分かる導入と本文があれば、コードや引用操作は不要。対象本人・同じ1対1・送信後24時間以内の
受付中の依頼に限り、元の依頼者のチャットへ送る。返信先が付く場合は元投稿と照合し、既存依頼の旧コードも受理する。
単なる了承や日報と特定できない雑談は転送しない。

直属でない社内利用者も、本人の1対1で「同僚に『確認が完了しました』と Teams で送って」や
「同僚に今日の日報を提出したことを伝えて」と頼める。Work IQ で宛先を一意に解決し、エージェントの名義で
依頼者と明示された伝言を届け、結果を元チャットに返す。他者の会話の閲覧や任意の委任タスクは許可しない。
添付は対応せず、本文をモデル・評価Hub・台帳には渡さない。

依頼・提出・伝言は `process_daily_report` 限定 Copilot SDK ツールを通る。認可・台帳予約が揃うまで投稿せず、
Work IQ の書き込みが失敗・不明の場合はフォールバックも再送もしない。台帳は会話をまたぐ Foundry
state store を使う。既存の未追跡投稿を推測で関連付けたり、過去の実依頼を再送したりしない。
実機受け入れでは同意済みの協力者が合成本文を手動で返し、依頼チャット・返却チャットの各1件と、
両ターンの配備版・限定ツール実行を照合する。違う相手・チャット・古いコード・繰り返し提出では追加送信0件。

公式契約: [Foundry Routines](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/use-routines)、
[chat messagesの順序とページング](https://learn.microsoft.com/en-us/graph/api/chat-list-messages?view=graph-rest-1.0)。

非開発者の会話、直属メンバーの照会、チーム外への共有の違いは
[会話認可と業務データ共有](interaction-and-sharing.md) を参照。
