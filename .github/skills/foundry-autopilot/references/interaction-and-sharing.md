# Autopilot の会話認可と業務データ共有

## 初回 scaffold で再現できる範囲

[第1段階](first-stage.md)の `run_first_stage.py` で新規プロジェクトを生成・発行し、管理者による Agent template 承認・採用後に `--resume` で受入を続ける。定期起動は agent identity の Foundry Routines、依頼の記憶は [永続台帳](durable-requests.md) を使う。復元はオーナーの明示依頼でのみ実行される。初回 scaffold が、採用済みインスタンスの会話対象を自動拡張することはない。

生成される `search_company_people` の `direct_reports=true` は、上司の正確な氏名または業務 UPN を入力に、直属の有効な Entra Member を検索する。Work IQ を優先し、確認できた非対応・不完全な結果や読み取り通信障害に限り、採用 agent user の Graph を使う。認証・ポリシー拒否は切り替えない。Graph の[委任権限](https://learn.microsoft.com/en-us/graph/api/user-list-directreports?view=graph-rest-1.0)や属性の読み取りが不足していれば失敗とし、空の名簿とも、共有許可とも扱わない。この照会のために追加の権限は自動付与しない。

## 会話を許可する設定

Microsoft の [Autopilot TypeSpec](https://github.com/Azure/azure-rest-api-specs/blob/99aa1b09f5ef59e56dedd40d56a1c76c756afcb5/specification/ai-foundry/data-plane/Foundry/src/agents/models.tsp#L903-L938) では、`agent_endpoint.authorization_schemes` の `AccessBoundary` はネイティブ Activity Protocol の受信専用。`read.responds_to: ["allowlisted"]` は採用済みインスタンスの利用許可リスト（マネージャーを暗黙に含む）を参照し、空配列はユーザーメッセージを拒否する。チャネル認証とテナント照合は残る。書き込みポリシーも送信先制御もない。

[採用できる人](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/autopilot-lifecycle)、採用済みインスタンスに話しかけられる人、業務データを受け取れる人は別々に設定する。社内のチーム外協力者も、会話させるにはインスタンスの会話許可対象に含める。職制だけで許可リストへ自動連動するとは仮定しない。

`AccessBoundary` は同一エンドポイントの唯一のスキームであり、`Entra` スキームを必要とする Foundry Routine（`/invocations`）とは同一エンドポイントで併用できない。一方で、M365 管理センターで Agent template を承認（`publish_approval_status == "approved"`）した後に `publish_foundry_autopilot.py --enable-tenant-access --execute` で `authorization_schemes` を `[{"type": "BotServiceTenant"}, {"type": "Entra"}]` へ更新すると、採用済み ID と Routine の定期・単発起動を維持したまま `.developers` 境界を外して同一テナントの利用者と Teams 1対1 会話できる（本番実機検証済み）。

## チーム外共有と会話分離の実装（検証済）

- 会話に応じることと、業務データ・ツール・履歴にアクセスすることをサーバー側（`teammate_agent.py`・`team_access.py`・`owner_sharing.py`）で分離する。判定は Graph で照合した認証済みテナント ID と Entra object ID を使い、表示名やモデルの自己申告を信頼しない。
- オーナーおよび `TEAM_SHARING_MANAGER_QUERY` で直属と確認できたメンバーは通常のチーム業務機能を利用できる。直属と確認できない同一テナント利用者は、業務プロンプト・ツール・添付・履歴を持たない単発モデル呼び出し（`_general_conversation`、アカウントオリジン `AsyncOpenAI`）で会話に応じる。
- チーム外利用者からの社内ファイル共有依頼は `owner_sharing.py` が処理する。承認前は一切の本文・要約・リンクを返さず、Work IQ / Graph で特定した実所有者の Teams 1対1 チャットへ承認依頼を送る。所有者が特定ユーザー権限を付与して `共有承認 <id>` を返した後にのみ、`cTag` と所有者を再照合して依頼者へ正規リンクを届ける（[詳細](document-sharing.md)）。
- 社内同僚への Teams 連絡（`send_colleague_teams_message`）では既存の 1対1 チャットを優先再利用してウェルカム挨拶の重複を防ぎ、依頼者が参加していない 1対1 チャットの URL は `strip_inaccessible_teams_links` で応答から自動除去する。添付ファイル（`.md`・`.svg`・Office 文書等）は `read_attached_file` でローカル安全ディレクトリから読み取り、依頼者・受取人限定の `scope="users"` リンクで受け渡す。

