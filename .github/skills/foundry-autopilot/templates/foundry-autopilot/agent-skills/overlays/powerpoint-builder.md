## Foundry Autopilot オーバーレイ

- まずスライド構成を示し、明示承認後に同じターンで実行する。
- 通常のPowerPoint依頼は `create_powerpoint_document` を使う。
  このtoolがmanaged code interpreterでPPTXを生成し、containerから実ファイルをdownloadし、
  ZIP・スライド数・発表者ノートを検証してからOneDriveへ保存する。
  別sandboxだけの `/mnt/data/...` pathを `deliver_file` へ渡さない。
- チャット内の画像を使う場合は、会話アセット参照を水和して作業パスへ渡す。base64を会話本文へ展開しない。
- 表紙には背景画像を使い、本文は1枚1メッセージ、カード・図・表を混ぜる。TODOや穴あきプレースホルダーを残さない。
- チャット内画像からの資料だけは `create_presentation_from_conversation` を使う。
- `deliver_file` はagent containerの実local pathを持つ成果物だけに使う。
