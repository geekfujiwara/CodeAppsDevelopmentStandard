# 社内会議の打診と期限付き招待

Scaffold は専用ランタイム、会議スキル、実 Teams 受入スクリプトを同梱する。外部宛て、グループ会議、複数の同時調整にはこの経路を使わない。入れるだけで書き込みを有効にせず、採用後に設定する。

1. 採用ユーザー本人の委任 Work IQ `WorkIQAgent.Ask` / `WorkIQ.Read` / `WorkIQ.Act` と Microsoft 365 各リソースへの権限を確認する。依頼者と打診先の社内 Teams 1対1のメンバー照合には同じ採用ユーザーの Graph `User.Read` / `Chat.Read` を使う。検証者のトークンをランタイムに使わない。
2. [統合 Work IQ MCP のポリシー](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/policy-governance-mcp)を、M365 管理センターの **Agents → Tools → Work IQ MCP → Policy** で確認する。OAuth 同意、ツール公開、パス許可、Exchange/Teams の権限は別。作成・送信はテナントの明示許可が必要で、ポリシー変更はテナント全体に影響するため承認なしでは変更しない。
3. `python scripts/provision_meeting_deadline.py --env .env --agent-principal <hosted-agent-object-id> --execute` で専用の Consumption Logic App を作成する。呼び出し元を採用済みランタイムのマネージドIDに限定し、SASを無効にする。承認を得たうえで、専用Logic AppのマネージドIDに対象Foundryプロジェクトだけの `Foundry Agent Consumer` を割り当てる。既存の定期実行は変更しない。
4. 検証済みコールバックを `MEETING_DEADLINE_URL` に設定し、`SCHEDULE_ENABLED=true`（Invocations 用）と `MEETING_COORDINATION_ENABLED=true` で発行する。[Foundry Durable State Store](https://learn.microsoft.com/azure/foundry/agents/concepts/agent-state-store) のエージェント共有ストアをホストのマネージド ID で利用し、ETag で一度だけ処理する。会議専用の Key Vault シークレットや状態書き込み用の HTTP 受付は不要。`publish_foundry_autopilot.py --check` でオンデマンド起動・SAS 無効・対象 ID・宛先・Consumer 権限を確認する。合成依頼で Activity と Invocations の同一状態を読み戻すまで、実業務には使わない。
5. 1対1で目的、相手、会議時間、必要な画像を依頼する。候補の確定前に不明な相手名を補足できる。提案の `打診 <依頼ID>` は打診のみ、`打診 <依頼ID> 3分無返信なら候補1` はその候補に限る無返信条件。候補は15分で失効し、同じ1対1の別依頼に古い承認を流用しない。
6. 最新版を、別々の同意済みテストアカウントで検証する。以下は合成件名を用い、実依頼を再送しない。

```powershell
# Work IQ の共通空き・Teams・招待を検証する（資料なし）
python scripts/test_meeting_coordination_live.py --target . --participant-env <local-env-file> --without-materials --confirm-test-participants --execute

# 空き照会・OneDrive への Graph 併用を承認した場合の資料付き検証
python scripts/test_meeting_coordination_live.py --target . --participant-env <local-env-file> --confirm-test-participants --execute
```

既定は Work IQ の `do_action /me/calendar/getSchedule` から完全な共通空きが取得できる場合だけ候補を出す。パスが拒否されたり、片方しか取得できなかったりする場合は停止する。自然言語の `ask` は空きや無返信の証明に使わない。必要に応じ別途承認を得て `MEETING_GRAPH_ASSIST_ENABLED=true` を設定すると、空き照会と OneDrive 資料のアップロード・参加者限定共有だけを採用ユーザーの Graph（`Calendars.ReadWrite` / `Files.ReadWrite`）に固定する。Work IQ 拒否後に動的に切り替える設定ではない。Teams 打診・返信・招待の書き込みと確認はこの設定でも Work IQ のまま。

参加者のローカル設定ファイルには本人だけに付与した別の `TEAMS_E2E_GRAPH_CLIENT_ID`、`MEETING_E2E_PARTICIPANT_ID`、`MEETING_E2E_PARTICIPANT_EMAIL` を指定する。参加者の委任スコープは `User.Read`、`Chat.Read`、`Calendars.Read`（招待本文の照合）、資料付きの場合は `Files.ReadWrite`（[Graph の共有項目取得](https://learn.microsoft.com/graph/api/shares-get) の要件）。両者は共通認証ヘルパーで済ませた別キャッシュを使う。事前に、テスト招待の取消、テスト投稿と資料の削除を行う担当者・手段を確認する。

実テストでは Teams の送信者・送信時刻、送信後180〜300秒に作成された Outlook の招待1件、双方の同一招待、資料付きなら双方が同一画像を読めることを検証する。Work IQ 経由の打診・返信確認・招待と選んだ共通空きの経路を、同一依頼・本番バージョンの Application Insights と評価Hub に照合する。終了コード2は未計測。合成テストを実テナントの合格としない。

[Work IQ の構造化ツール](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/tool-reference)で、許可された Teams チャットの作成・打診、最新10件の返信確認、`/me/events` の作成と読み戻しを行う。チャット作成・送信のパスが対象テナントで許可されることは実測が必要。無返信の起点は打診の作成結果の送信時刻で、打診が送信・保存された場合だけ `Delay Until` を1回登録する。通常時の会議ポーリングは行わない。元の打診と対象時間帯を覆えない場合、誤差・返信の曖昧さ・空き競合・資料権限不一致・作成結果不明では停止し、自動再送しない。画像は参加者限定の会議本文リンクで、Exchange のファイル添付ではない。

会議タイマーは承認済みの打診ごとに Consumption の実行・アクション分が従量課金となる。停止時は会議機能を無効にし、専用ワークフローに実行中の依頼がないことを確認してから無効化する。既存の定期実行には触れない。
