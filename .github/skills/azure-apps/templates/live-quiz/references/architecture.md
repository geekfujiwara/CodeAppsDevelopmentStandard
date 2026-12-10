# ライブクイズ構成

```mermaid
flowchart LR
  U["参加者<br/>スマートフォン / PC"] --> F["Azure Front Door Premium<br/>WAF"]
  U --> S["Azure SignalR Service<br/>クライアント接続"]
  F --> A["Azure Functions Flex<br/>認証・状態・回答"]
  A --> B["Private Blob<br/>問題・参加者・回答・結果"]
  A --> Q["Private Queue<br/>回答集計イベント"]
  Q --> A
  A -. "短命トークン / broadcast" .-> S
  U --> C["ブラウザー"]
  C --> I["IndexedDB<br/>AES-GCM問題パック"]
  C --> W["Service Worker<br/>shell / hashed assets"]
```

- Entra IDでAPIと管理操作を保護する。
- Serverが時刻、締切、回答受付、重複拒否、正解、採点、順位を正本として持つ。
- SignalRが多数の長時間接続をFunctionsのHTTP実行枠から分離する。
- 回答はユーザー・問題ごとの独立Blobへ書き、Queueで集計する。
- Service Workerは `/api/*`、認証、回答、管理データを保存しない。
- IndexedDBには暗号化済み問題パックだけを保存し、現在問題の鍵だけを開示する。
- Front Door / SignalR / Private Endpoint / Functionsの実値は生成先の環境で決め、標準テンプレートへ含めない。

容量と実値確認は [capacity-profiles.md](capacity-profiles.md)、失敗時の復旧は
[troubleshooting.md](troubleshooting.md) を使う。
