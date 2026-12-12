# Autopilot の会話認可と業務データ共有

## 初回 scaffold で再現できる範囲

[第1段階](first-stage.md)の `run_first_stage.py` で新規プロジェクトを生成・発行し、管理者による Agent template 承認・採用後に `--resume` で受入を続ける。定期起動は agent identity の Foundry Routines、依頼の記憶は [永続台帳](durable-requests.md) を使う。復元はオーナーの明示依頼でのみ実行される。初回 scaffold が、採用済みインスタンスの会話対象を自動拡張することはない。

生成される `search_company_people` の `direct_reports=true` は、上司の正確な氏名または業務 UPN を入力に、直属の有効な Entra Member を検索する。Work IQ を優先し、確認できた非対応・不完全な結果や読み取り通信障害に限り、採用 agent user の Graph を使う。認証・ポリシー拒否は切り替えない。Graph の[委任権限](https://learn.microsoft.com/en-us/graph/api/user-list-directreports?view=graph-rest-1.0)や属性の読み取りが不足していれば失敗とし、空の名簿とも、共有許可とも扱わない。この照会のために追加の権限は自動付与しない。

## 会話を許可する設定

Microsoft の [Autopilot TypeSpec](https://github.com/Azure/azure-rest-api-specs/blob/99aa1b09f5ef59e56dedd40d56a1c76c756afcb5/specification/ai-foundry/data-plane/Foundry/src/agents/models.tsp#L903-L938) では、`agent_endpoint.authorization_schemes` の `AccessBoundary` はネイティブ Activity Protocol の受信専用。`read.responds_to: ["allowlisted"]` は採用済みインスタンスの利用許可リスト（マネージャーを暗黙に含む）を参照し、空配列はユーザーメッセージを拒否する。チャネル認証とテナント照合は残る。書き込みポリシーも送信先制御もない。

[採用できる人](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/autopilot-lifecycle)、採用済みインスタンスに話しかけられる人、業務データを受け取れる人は別々に設定する。社内のチーム外協力者も、会話させるにはインスタンスの会話許可対象に含める。職制だけで許可リストへ自動連動するとは仮定しない。

`AccessBoundary` は同一エンドポイントの唯一のスキーム。旧 publish の `accessBoundaries` や一般 Agent の `BotServiceTenant` と同一ではない。[Routine の呼び出しは `AzureRbac` / `Entra` が必要](https://learn.microsoft.com/en-us/azure/foundry/agents/concepts/agent-endpoint-authorization#routine-authorization)。既存インスタンスの設定を削除したり、利用者へ開発権限を付与したりして代用しない。別エンドポイント案も、採用済み ID と Teams 経路、元の状態ストア、Routine の本人実行・元会話返却を保持できる正式な手順を検証するまで有効にしない。

## チーム外共有の受け入れ仕様（未実装）

- 会話に応じることと、第三者の業務情報を読み込んで回答することを分ける。判定はサーバー側で認証済みテナントと Entra object ID を使い、表示名・モデルの申告・前回の名簿だけを信頼しない。
- 直属メンバー同士では、チーム共有可と確認でき、受領者の元データ権限や組織ポリシーに適合する情報を、都度承認なしで共有できる。所属はデータの閲覧・再配布権限を上書きしない。
- チーム外の同一テナント協力者には、雑談・公開情報・本人に返せる内容で会話できる。他者の社内情報は、所有者または共有を許可できる原依頼者に、文書やメッセージの版、宛先、範囲を示して確認する。承認のない段階では本文・要約・リンク・添付・機微なメタデータを返さない。
- 承認は認証済みの承認者、出典・版、受領者、共有範囲、有効期限に結び付ける。承認後も利用規程・ラベル・アクセス権を再検証し、拒否・失効・権限不明は共有しない。モデルには未認可の本文を渡さず、Teams の返信だけでなくメール、ファイル、定期配信、検索・台帳の出力も同じ境界で扱う。
- 実機受入は同じ採用済みインスタンスと実行版で、直属メンバーへの共有可、チーム外との会話可、承認前の漏洩なし、承認後の限定共有、別人・別資料・変更版への承認流用不可、会話許可外の拒否、異動時の共有停止、Routine 継続を個別に照合する。
