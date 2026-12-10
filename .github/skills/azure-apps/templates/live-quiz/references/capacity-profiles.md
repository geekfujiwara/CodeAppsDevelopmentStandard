# 容量プロファイル

## 既定

| Profile | 対象 | Functions | SignalR | 前提 |
|---|---:|---|---|---|
| Local | 開発 | loopback | SSE | 合成ID、永続Blobなし |
| Smoke | 20–50 | Always Ready 0 | Premium P1 | 初回実帳ログイン、Policy確認 |
| Event 300 | 300 + reconnect tabs | 12 Always Ready、2 GB、HTTP 32、最大40 on-demand | Premium P1 1,000接続想定 | 450接続耐性試験 |

既定のEvent 300プロファイルは参加者300、10%の追加タブを含める450接続耐性とする。
300回答を1秒以内に受け付ける負荷試験で、`429` / `5xx`が0、重複回答が0、欠損が0であることを確認する。

## コスト操作

- 通常はAlways Ready 0。
- イベント1時間前に `event_capacity.ps1 Warm`。
- 終了後に `Idle`。
- SignalR Premium、Front Door Premium、Private Endpoint等の基礎課金は`Idle`でも止まらない。
- 月額上限をデプロイ合格条件にしないが、明示された支出制限、不要な高価SKU、長期予約、実値との差は事前に報告する。

## 試験

`npm run test:load` はローカルで450接続、150 / 150 / 150のteam balance、300回答burstを確認する。
クラウドの実負荷試験は実参加者データを使わず、専用の合成IDと専用Resource Groupで行う。
