# Code Apps・Foundry・Cowork 連携の教訓

対象は、Code Apps の業務画面に Foundry の推論結果を表示し、必要な作業を Cowork に引き継ぐ構成。
**作成・配備・接続・本人の画面操作を別々に判定する。** 一方の接続の成功をもう一方の証拠にしない。

| 領域 | 実装・運用に反映すること | 検証・完了の証拠 |
|---|---|---|
| Code Apps の公開と利用資格 | ソリューション所属の公開済みアプリ、対象環境、利用者の共有権限、ライセンスまたは従量課金を分けて確認する。アプリ一覧に見えないだけで未配備と判断せず、対象環境・アプリ ID が一致する Player URL で切り分ける。 | `predeploy` はローカル検証。push 後の公開状態を読み戻し、対象利用者での Player 起動とデータ取得は別途確認する。 |
| CLI と接続の所有者 | PAC、npm 版 `pa`、Python の共通キャッシュ、Player のブラウザーは別。接続所有者と `PP_AUTH_ACCOUNT` を合わせ、`deploy_code_app.py --check-auth` で確認する。Dataverse と推論用コネクタは専用の接続参照に分け、SDK の生成アクションを使う。 | CLI に接続が見えることと、その利用者が Player から呼べることを別々に確認。生成ファイル手編集やブラウザーからの直接 `fetch` は使わない。 |
| 中継 API の構成 | [Entra ID 中継の標準経路](../../azure-infra/references/foundry-agent-code-apps.md)に従う。許可された公開 HTTPS と Managed Identity を使い、組織ポリシーで非公開が必須なら Private Link 等を選ぶ。配備のためにストレージの公開禁止や SCM の基本認証を緩めない。 | 特定の中継先・Foundry 送信 ID を読み戻す。ヘルス `200`、保護ルートの未認証 `401` は、認証済み推論の証拠ではない。 |
| Prompt Agent の選択 | 新規の Code Apps 向け Foundry 推論は新しい Prompt Agent と Responses API。**プレビューを許可され、対象リージョン・モデル・機能が対応する場合は Copilot Harness を最初に評価する。** 現行プレビューでは既存 Agent の Harness を切り替えられない。Classic 移行では別名で作成し、本人 E2E まで切り戻し先を保持する。 | `kind=prompt`、`harness.type=microsoft_copilot_preview`、アクティブな版、承認済みのモデル デプロイを読み戻す。プレビューは SLA がなく、Microsoft は本番利用を推奨していない。 |
| Harness の実行経路とモデル | [Harness の公式手順][harness]に従い Agent 専用の Conversations → Responses を使う。単発の推論は会話を使い回さない。モデルのカタログ掲載、配備成功、アカウント／プロジェクト直下の Responses 成功を互換性の証拠にしない。 | 対象 Agent の同じ経路で `status=completed`、意図したモデル、応答 ID、JSON の必須項目・根拠 ID を検証する。HTTP `200` でも `failed` は失敗。必要に応じて応答を読み戻す。 |
| レート制限とフォールバック | `429` や `rate_limit_exceeded` は対象モデルの実効 TPM/RPM、レスポンスヘッダー、入力の大きさで切り分ける。ARM の容量変更が同時に実行側へ届くとは限らない。承認されていないモデル・ランタイムには切り替えない。 | データプレーンの新しい上限を確認し、承認済みの同一構成で合成入力を再試行。失敗やタイムアウトを空の成功にしない。 |
| 認可と生成後の操作 | 中継 API は API 向けの委任スコープとクライアント、利用者権限を検証する。Foundry は別の Managed Identity と最小スコープの RBAC で呼ぶ。参照データは命令から分離し、推論だけなら Harness の不要なファイル・シェル・Web・サブエージェントと業務書き込みツールを無効にする。 | 不正トークンを拒否し、提案の表示だけでは登録・送信が起きないことを確認。保存・送信は対象と内容を表示した後、本人が別操作で承認する。 |
| OAuth の保存と実行側への公開 | [新規構築の標準経路](../../azure-infra/references/foundry-agent-code-apps.md)では API と OAuth クライアントを分け、初回から Entra v2 の本人同意で接続する。Dataverse 側の保存や OBO フラグだけで後続に進まない。既存設定が古い場合の再発行は[異常系](../../custom-connector/references/troubleshooting.md#17-oauth-設定が実行側に反映されない)とする。 | `deploy_connector.py` で実行側の OAuth とコールバックを照合 → 本人接続で合成入力の推論 → 専用の接続参照を作成・検証 → Code Apps の生成と実利用者 E2E。 |
| 障害の切り分けとトレース | `firstPartyLogin` の `400` は接続・同意側、Broker の `expired_token` やスコープ不足の `401` は推論前の認可拒否。別の試行の時刻や相関 ID を混同しない。Foundry の Application Insights は Broker・Player のログとは別に設定・確認する。 | Player の操作時刻 → Broker の相関 ID・応答 ID → Foundry の対象 Agent・時間帯・成功 span を照合する。ID の形式が異なる場合は完全一致したと書かない。トークン・個人識別子・業務本文は診断ログに出さない。 |
| Code Apps から Cowork への引き継ぎ | コピーした業務依頼文は、Code Apps の接続情報やテーブル定義を継承しない。スキルの `description` を依頼文の用語に合わせ、テーブル・列・Lookup・選択肢をスキーマの正本から生成して同梱する。標準 Dataverse が利用できるなら[業務スキルだけを配布](../../cowork/references/standard-dataverse-plugin.md#4-必要な場合だけ業務スキルを配布する)し、接続を重複させない。 | ZIP の `agentSkills`、各 `SKILL.md` と参照ファイル、コネクタ 0 件を検査。実行時にも標準プラグインで対象環境とスキーマを確認。未確認の真偽値や数値を `false` やゼロに置換して保存しない。 |
| Cowork の受け入れ | 配布・インストール済みでも、自動選択や本人権限の確認にはならない。新しいタスクでアプリからコピーした依頼文を使い、業務スキルと標準 Dataverse ツールが使われることを確かめる。 | [skill package lifecycle](../../cowork/references/skill-package-lifecycle.md) の 5 状態を別々に確認する。ZIP/launchInfo、enabled、connected、新しい task での selected / executed、承認前 write 0 と承認後 exact read-back を記録する。 |
| 初期 bundle とデータ取得 | `lazy()` のルート分割後も `node_modules` 全体を `vendor` に入れると初期入口へ戻る。チャート・3D・生成サービスのような重い依存だけを遅延し、フォームを開くまで Lookup を取得しない。Tailwind の探索もアプリのソースへ限定する。ページング上限で途切れた一覧を「全件」と見せない。 | `dist/index.html` から静的 import の推移閉包を計算した gzip 合計を記録し、`lazy` の対象ルート・必要な Lookup・閉じたフォームのリクエスト数を試験する。継続トークンが進まない、または上限を超えた場合は一覧をエラー表示する。 |
| 3D の CPU とメモリ | 見た目が静止していても `requestAnimationFrame` の連続描画、controls、地面・グリッド・model の resource が残るとタブ切替後も CPU / GPU / メモリを使う。 | 操作・resize・damping 時だけ描画し、離脱時に controls、scene の geometry / material / texture、renderer を破棄する。反復表示してレンダリング・リソース増加を確認する。 |
| 推論結果の再利用 | AI 応答の表示と再生成を同じトリガーにすると、案件の再訪・focus・データ更新で高価な推論が再実行される。成功結果は環境・アプリ・利用者・対象レコード単位で保持し、初回生成と明示した再生成だけを呼ぶ。 | 生成の時刻と応答 ID を表示し、再訪では追加の Foundry 呼び出しが 0 件。再生成の失敗では前回の検証済み結果を保持し、根拠を読めなくなった結果は非表示にする。 |
| Foundry Autopilot との境界 | [公式 Autopilot][autopilot] は Hosted Agent を Agent Template として発行する別経路。対応と権限を確認できる場合に、Code Apps 側や Hosted Agent が呼ぶ**独立した補助推論**の第一候補として Harness 付き Prompt Agent を評価する。Autopilot 本体や Agent Template を Prompt Agent で置き換えない。 | 補助推論の成功と、同じ版の blueprint、M365 Requests の `Type = Agent template`、Teams での採用と agent user の払い出しを別々に確認。 |

## 実測済みと未検証を分けて記録する

- **構成限定で実測済み（2026年12月）**: ある GPT‑6.2 Sol の構成では、アプリが `reasoning.effort` を送っていなくても
  Harness の実行中に同パラメーターの非対応エラーで終了した。アカウント直下での対照試験は成功したが、Harness の成功ではない。
  承認を得た別の GPT‑6.1 Sol 構成で、実効クォータの反映後に Agent 専用経路の完了・応答の読み戻し・Foundry の成功 span を確認した。
  これは検証時の組み合わせの結果であり、特定モデルの普遍的な対応可否や固定の既定モデルを示すものではない。
- **配置・設定まで実測済み**: 既存コネクタを再発行して専用クライアントと委任スコープをランタイムから読み戻し、対応する Broker を配備した。
  **本人の新しい接続での推論と結果表示は受け入れ待ち**。旧 Agent の削除や実稼働判定はしない。
- **個人インストールと実行まで実測済み（2026年12月）**: skill-only ZIP を作成者本人へインストールし、
  `launchInfo` で 1 skill / 0 connector / blockStatus なしを確認した。Cowork で業務スキルを有効化し、
  Microsoft Dataverse 標準プラグインを本人で接続した新しい task で、読み取り・承認 preview・対象 1 行の更新・
  version / audit / Code Apps 反映を確認した。これは構成実測であり、別テナントでの package state や権限を推測しない。
- **性能改善を実測済み（2026年12月）**: 一構成でチャンク分割・Tailwind 探索範囲の絞り込み・閉じたフォームの Lookup 抑止・
  3D の on-demand 描画を行い、初期 JavaScript は 321.4 → 170.7 KiB gzip、CSS は 29.0 → 12.9 KiB gzip だった。
  値は当該画面・依存関係での実測であり、一般的な固定上限や全アプリの速度保証ではない。
- **推論の再利用を実測済み（2026年12月）**: 同じ案件・利用者・環境で成功結果を保存し、再訪・focus・Dataverse 更新では再生成せず、
  手動ボタンだけで更新する回帰試験を通した。本人の Player での推論・再訪は別ゲートとして実測する。

[harness]: https://learn.microsoft.com/azure/foundry/agents/how-to/use-tools-skills-copilot-harness
[autopilot]: https://learn.microsoft.com/azure/foundry/agents/how-to/agent-365
