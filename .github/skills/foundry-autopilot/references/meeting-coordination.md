# 社内会議の打診と期限付き招待

Scaffold は専用ランタイム、会議スキル、実 Teams 受入スクリプトを同梱する。外部宛て、グループ会議、複数の同時調整にはこの経路を使わない。入れるだけで書き込みを有効にせず、採用後に設定する。

1. 採用ユーザーと社内メールドメインを設定する。Graph の採用ユーザー委任 `User.Read` / `Chat.Create` / `Chat.Read` / `ChatMessage.Send` / `Calendars.ReadWrite` / `Files.ReadWrite` と Work IQ の `Read` 同意を確認する。検証者の資格情報でランタイムを代用しない。
2. 32バイトの暗号学的乱数を16進で Key Vault に保存し、該当バージョンの URI を `MEETING_STATE_SECRET_URI` へ設定する。値は版の環境変数やログへ渡さない。ランタイムのマネージド ID に対象シークレットだけの読み取りを許可する。
3. `SCHEDULE_ENABLED=true` / `SCHEDULE_TICK_MINUTES=1` / `MEETING_COORDINATION_ENABLED=true` を設定し、`provision_schedule_trigger.py --env .env --execute` で既存の対象タイマーを更新する。更新前に周期変更の運用影響を確認する。`publish_foundry_autopilot.py --check` は Logic App の周期・宛先・認証を読み戻す。既存の検証済みテンプレートは通常のコード更新経路で発行する。
4. 1対1で目的、相手、会議時間、必要な画像を依頼する。候補の確定前に不明な相手名を補足できる。提案の `打診 <依頼ID>` は打診のみ、`打診 <依頼ID> 3分無返信なら候補1` はその候補に限る無返信条件。候補は15分で失効し、同じ1対1の別依頼に古い承認を流用しない。
5. 最新版を、別々の同意済みテストアカウントで検証する。以下は合成件名・画像を用い、実依頼を再送しない。

```powershell
python scripts/test_meeting_coordination_live.py --target . --participant-env <local-env-file> --confirm-test-participants --execute
```

参加者のローカル設定ファイルには本人だけに付与した別の `TEAMS_E2E_GRAPH_CLIENT_ID`、`MEETING_E2E_PARTICIPANT_ID`、`MEETING_E2E_PARTICIPANT_EMAIL` を指定する。参加者の委任スコープは `User.Read`、`Chat.Read`、`Calendars.Read`（招待本文を読むため `Calendars.ReadBasic` では不足）、`Files.ReadWrite`（[Graph の共有項目取得](https://learn.microsoft.com/graph/api/shares-get) の要件）。認証は両者が共通認証ヘルパーで済ませた別キャッシュを使う。検証前に、テスト件名の招待をエージェント名義で取り消し、専用 OneDrive ファイルとテスト投稿を削除できる担当者・手段を確認する。試験用の件名以外には触らない。

実テストでは参加者側の Teams の送信者と送信時刻、Outlook の招待作成が送信後180〜300秒にあること、双方への招待、双方が同じ画像を読めること、Application Insights と Hub の依頼ID・ランタイムを照合する。終了コード2は未計測。合成テストだけを実テナントの合格としない。

無返信の起点は Graph が返す送信時刻。1分周期のため実行は180秒ぴったりではなく、120秒の猶予を超えた起動は予約を行わない。取得が不完全、曖昧な返信、空き競合、資料権限不一致では停止する。画像は参加者限定の会議本文リンクで、Exchange のファイル添付ではない。
