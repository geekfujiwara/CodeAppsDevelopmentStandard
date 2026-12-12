# 社内会議の打診と期限付き招待

Scaffold は専用ランタイム、会議スキル、実 Teams 受入スクリプトを同梱する。外部宛て、グループ会議、複数の同時調整にはこの経路を使わない。入れるだけで書き込みを有効にせず、採用後に設定する。

通常チャットから使う空き照会・予定作成／取消でも、Work IQ 失敗後は Graph や個別 MCP に切り替えない。

1. 採用ユーザー本人の委任 Work IQ `WorkIQAgent.Ask` / `WorkIQ.Read` / `WorkIQ.Act` と Microsoft 365 各リソースへの権限を確認する。Work IQ の `/me` と Teams 1対1のメンバー・テナントを照合し、別の ID・ページ途中・照合不能では停止する。会議ランタイムは検証者のトークンを使わない。
2. [統合 Work IQ MCP のポリシー](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/policy-governance-mcp)を、M365 管理センターの **Agents → Tools → Work IQ MCP → Policy** で確認する。OAuth 同意、ツール公開、パス許可、Exchange/Teams の権限は別。書き込みは既定で拒否される。予定作成には、適用されるポリシーの「書き込み操作を許可」と「作成を許可」の両方を確認する。ポリシー変更はテナント全体に影響するため承認なしでは変更しない。変更直後の 403 は [反映待ちと実効許可の切り分け](troubleshooting.md#114-work-iq-の-create_entity--delete_entity-が拒否され予定を作成取消できない)に従う。
3. [Foundry Routines](https://learn.microsoft.com/azure/foundry/agents/how-to/use-routines) で、現行の採用済みエージェントに読み取り専用の合成入力を送る単発タイマーを作る。`authorization.identity=agent` と `invoke_agent_invocations_api` を指定し、直接 Invocations で同じ JSON が通ることと、ネイティブの `timer_delivery` が1件だけ完了することを別々に確認する。Invocations は直接JSON / JSON文字列のほか、`input`・`payload`・`body`・`data`・`value` のいずれか1つだけに入った既知typeのwrapperを扱う。複数候補・未知形状は拒否し、診断ログに本文値を出さない。既存の B11 が有効なら、存在しない合成ユーザー ID に対する `{"type":"schedule_op","op":"list","args":{"owner_id":"<synthetic-uuid>"}}` を使える。実データを返さない入力を選び、試験ルーチン名を `MEETING_ROUTINE_VERIFICATION_NAME` に設定する。`publish_foundry_autopilot.py --check` は対象エージェントの Entra/AzureRbac Invocations と完了履歴を読み戻す。発行確認後は試験ルーチンを削除する。会議のタイマーは承認済み打診の送信後、ホストのマネージド ID（プロジェクト範囲の `Foundry User`）で作る。会議専用 Logic App、コールバック URL、シークレット、タイマー専用 ID の RBAC は不要。既存の B11 定期実行は変更しない。
4. `MEETING_COORDINATION_ENABLED=true` で発行する。ルーチンは `timer` で打診の送信時刻から3分後に一度だけ起動し、エージェント ID で `invoke_agent_invocations_api` を呼ぶ。ルーチンに保存する入力は照合用のキーと依頼 ID のみ。期限に対応する `timer_delivery` の実行履歴を確認し、保存済み Teams Activity に引き渡す。[Foundry Durable State Store](https://learn.microsoft.com/azure/foundry/agents/concepts/agent-state-store) と ETag で一度だけ処理する。ルーチンのエージェント ID は Teams Activity の本人委任と同じではない。合成依頼で状態共有と採用ユーザー本人の Work IQ 委任を確認できるまで、実業務には使わない。
5. 1対1で目的、相手、会議時間、必要な画像を依頼する。候補の確定前に不明な相手名を補足できる。提案の `打診 <依頼ID>` は打診のみ、`打診 <依頼ID> 3分無返信なら候補1` はその候補に限る無返信条件。候補は15分で失効し、同じ1対1の別依頼に古い承認を流用しない。
6. 最新版を、別々の同意済みテストアカウントで検証する。以下は合成件名を用い、実依頼を再送しない。

```powershell
# Work IQ の共通空き・Teams・招待を検証する（資料なし）
python scripts/test_meeting_coordination_live.py --target . --participant-env <local-env-file> --without-materials --confirm-test-participants --execute

```

Work IQ の `do_action /me/calendar/getSchedule` から完全な共通空きが取得できる場合だけ候補を出す。パスが拒否されたり、片方しか取得できなかったりする場合は停止する。自然言語の `ask` は空きや無返信の証明に使わない。資料の保存・共有は未対応とし、資料を黙って省略して打診・招待しない。

既定は `MEETING_GRAPH_ASSIST_ENABLED=false`。組織で Graph による会議打診が許可されている場合は、
`true` を明示して打診のチャット作成と投稿だけを Graph にできる。採用ユーザー本人の委任
`User.Read`、`Chat.Create`、`ChatMessage.Send` を使い、Graph `/me` を確認してから書き込む。
対象チャット・所属テナントの照合、返信確認、空き照会、招待作成と読み戻しは Work IQ のまま。
経路は候補提示時に固定し、どちらかの拒否・応答不明後に別経路への切り替えや自動再送はしない。

参加者のローカル設定ファイルには本人だけに付与した別の `TEAMS_E2E_GRAPH_CLIENT_ID`、`MEETING_E2E_PARTICIPANT_ID`、`MEETING_E2E_PARTICIPANT_EMAIL` を指定する。検証者は独立した Graph 読み取りで Teams・Outlook の結果を照合するが、そのトークンを会議ランタイムには渡さない。両者は共通認証ヘルパーで済ませた別キャッシュを使う。事前に、テスト招待の取消とテスト投稿の削除を行う担当者・手段を確認する。

実テストでは Foundry の単発ルーチン実行履歴、Teams の送信者・送信時刻、送信後180〜300秒に作成された Outlook の招待1件、双方の同一招待を検証する。Work IQ 経由の本人照合・共通空き・打診・返信確認・招待を、同一依頼・本番バージョンの Application Insights と評価Hub に照合する。テスト後は対象のルーチンを削除する。終了コード2は未計測。合成テストを実テナントの合格としない。

[Work IQ の構造化ツール](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/tool-reference)で、許可された Teams チャットの作成・打診、最新10件の返信確認、`/me/events` の作成と読み戻しを行う。チャット作成・送信のパスが対象テナントで許可されることは実測が必要。無返信の起点は打診の作成結果の送信時刻。通常時の会議ポーリングは行わない。元の打診と対象時間帯を覆えない場合、誤差・返信の曖昧さ・空き競合・資料権限不一致・作成結果不明では停止し、自動再送しない。画像は参加者限定の会議本文リンクで、Exchange のファイル添付ではない。

停止時は会議機能を無効にし、対象の保留ルーチンを Foundry の **Routines** で確認して個別に無効化する。完了したルーチンは必要な実行履歴を確認してから個別に削除できる。既存の定期実行には触れない。

## 単独招待で書き込みだけを検証する

会議調整機能を有効にせず、通常の Teams 1対1で、同意済みの検証者1名だけを招待する日時・一意な合成件名を明示して承認し、`create_calendar_event` を1回試す。同じターンと実行バージョンの Work IQ 作成成功を評価Hub・Application Insights で確認し、受信側で件名・日時・主催者（採用エージェント）・参加者が一致する招待1件を確認する。検証者の Graph はテスト依頼と独立した読み取りに限り、代理作成には使わない。この成功は共通空き・打診・返信確認・Routine を含む会議調整全体の合格ではない。

## 人の回答で会議スキルを E2E 検証する（タイマーなし）

初回の会議スキル受入はこちらを使う。`MEETING_COORDINATION_ENABLED=true` と
`MEETING_COORDINATION_MANUAL_ONLY=true` を設定し、発行前チェック後に既存の検証済み Autopilot を更新する。
採用済み主体・社内ドメイン・選択した打診経路を照合し、このモードだけ Routine 成功証跡は不要。
通常のタイマー付きモードを有効にしたことにはならない。実環境に無断でフラグを設定しない。

```powershell
python scripts\test_meeting_coordination_live.py --target . --participant-env <local-env-file> --manual-response --confirm-test-participants --execute
# 相手本人が Teams の打診へ「m-xxxxxxxxxxxx 1」と回答してから再開
python scripts\test_meeting_coordination_live.py --target . --participant-env <local-env-file> --manual-response --confirm-test-participants --execute --resume
```

参加者設定は `MEETING_E2E_PARTICIPANT_ID` と `MEETING_E2E_PARTICIPANT_EMAIL` のみでよい。
相手のトークンや Graph アプリは不要。相手には事前に協力を依頼し、打診先のエージェントとの1対1で
自分の都合に合う候補番号を本人が回答する。依頼者の「相手は OK と言った」で代用しない。
候補は提案から15分で失効するが、3分の無返信制限・Foundry Routine は使用しない。
検証者は参加者 ID とメールを照合し、ディレクトリの表示名で会議を依頼する。Work IQ の人物検索は
表示名検索であり、メールアドレスを名前として渡さない。打診前に提案されたアドレスが承認済みの
テスト参加者と一致しない場合は停止する。Work IQ 読み取りが 403 の場合も拒否されたパスと原因を
推測せず、ログと既存状態を調査してから対応する。

最初の実行は Skill の発火、Work IQ の共通空き、承認前に招待がないこと、手動モードの打診確認後に
`awaiting-participant`（終了コード2）で終了する。再開時は同じ採用ユーザー・依頼者・相手・実行版・
チャットを束縛し、`返信確認 <依頼ID>` で実返信と共通空きを確認する。受信側の Graph 読み取りで
主催者・参加者・候補日時・招待1件と、同じ版の Application Insights／評価Hub の各段階を照合する。
相手側の招待表示・出欠操作は本人による手動確認として別に記録する。

状態は Git 除外の `.mcp/meeting-manual-e2e.json`（Graph 打診は版別の `.mcp/meeting-manual-graph-v<version>-e2e.json`）。
トレースの打診段階はそれぞれ `workiq-probe-sent` と `graph-probe-sent` を要求する。送信前に処理中状態を保存し、
送信結果不明・版変更・作成済み・完了済みでは再送しない。失敗時は既存の招待とログを調査し、
状態ファイルを消して繰り返さない。投稿は明示承認なく削除しない。後片付けは同じ合成招待の ID に限定する。
