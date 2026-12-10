# 社内会議の打診と期限付き招待

Scaffold は専用ランタイム、会議スキル、実 Teams 受入スクリプトを同梱する。外部宛て、グループ会議、複数の同時調整にはこの経路を使わない。入れるだけで書き込みを有効にせず、採用後に設定する。

1. 採用ユーザーと社内メールドメインを設定する。Graph の採用ユーザー委任 `User.Read` / `Chat.Create` / `Chat.Read` / `ChatMessage.Send` / `Calendars.ReadWrite` / `Files.ReadWrite` と Work IQ の `Read` 同意を確認する。検証者の資格情報でランタイムを代用しない。
2. 32バイトの暗号学的乱数を16進で Key Vault に保存し、該当バージョンの URI を `MEETING_STATE_SECRET_URI` へ設定する。値は版の環境変数やログへ渡さない。ランタイムのマネージド ID に対象シークレットだけの読み取りを許可する。
3. `python scripts/provision_meeting_deadline.py --env .env --agent-principal <hosted-agent-object-id> --execute` で専用の Consumption Logic App を作成する。呼び出し元を採用済みランタイムのマネージドIDに限定し、SASを無効にする。承認を得たうえで、専用Logic AppのマネージドIDに対象Foundryプロジェクトだけの `Foundry Agent Consumer` を割り当てる。既存の定期実行は変更しない。
4. 検証済みのコールバックURLを `MEETING_DEADLINE_URL` に設定し、`SCHEDULE_ENABLED=true`（Invocations用）と `MEETING_COORDINATION_ENABLED=true` で発行する。`publish_foundry_autopilot.py --check` はオンデマンド起動、SAS無効、対象ID・宛先・Consumer 権限を読み戻す。既存の検証済みテンプレートは通常のコード更新経路で発行する。
5. 1対1で目的、相手、会議時間、必要な画像を依頼する。候補の確定前に不明な相手名を補足できる。提案の `打診 <依頼ID>` は打診のみ、`打診 <依頼ID> 3分無返信なら候補1` はその候補に限る無返信条件。候補は15分で失効し、同じ1対1の別依頼に古い承認を流用しない。
6. 最新版を、別々の同意済みテストアカウントで検証する。以下は合成件名・画像を用い、実依頼を再送しない。

```powershell
python scripts/test_meeting_coordination_live.py --target . --participant-env <local-env-file> --confirm-test-participants --execute
```

参加者のローカル設定ファイルには本人だけに付与した別の `TEAMS_E2E_GRAPH_CLIENT_ID`、`MEETING_E2E_PARTICIPANT_ID`、`MEETING_E2E_PARTICIPANT_EMAIL` を指定する。参加者の委任スコープは `User.Read`、`Chat.Read`、`Calendars.Read`（招待本文を読むため `Calendars.ReadBasic` では不足）、`Files.ReadWrite`（[Graph の共有項目取得](https://learn.microsoft.com/graph/api/shares-get) の要件）。認証は両者が共通認証ヘルパーで済ませた別キャッシュを使う。検証前に、テスト件名の招待をエージェント名義で取り消し、専用 OneDrive ファイルとテスト投稿を削除できる担当者・手段を確認する。試験用の件名以外には触らない。

実テストでは参加者側の Teams の送信者と送信時刻、Outlook の招待作成が送信後180〜300秒にあること、双方への招待、双方が同じ画像を読めること、Application Insights と Hub の依頼ID・ランタイムを照合する。終了コード2は未計測。合成テストだけを実テナントの合格としない。

無返信の起点は Graph が返す送信時刻。打診が送信・保存された場合だけ `Delay Until` を1回登録し、対象依頼だけを処理する。通常時の会議ポーリングは行わない。180秒未満や期限から120秒を超えた場合は自動招待せず、起動・送信が曖昧なときは自動再送しない。取得が不完全、曖昧な返信、空き競合、資料権限不一致では停止する。画像は参加者限定の会議本文リンクで、Exchange のファイル添付ではない。

会議タイマーは承認済みの打診ごとに Consumption の実行・アクション分が従量課金となる。停止時は会議機能を無効にし、専用ワークフローに実行中の依頼がないことを確認してから無効化する。既存の定期実行には触れない。
