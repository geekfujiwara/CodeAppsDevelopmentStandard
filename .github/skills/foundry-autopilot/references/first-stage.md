# 第1段階: scaffold から実会話の受入まで

## Step 1: 最小の回答を保存する

名前・プロフィール PNG、社外メール送信可否、画像生成可否、社内／社外の
`tone`（`friendly` / `formal`）と `emoji`（boolean）だけを最初に聞く。
回答は [decisions の例](scaffold-decisions.example.json) へエージェントが保存する。
`hosting=foundry-autopilot` / `runtime=copilot-sdk` / `goal=d` は固定。
費用の確認、機能の採否や推奨構成の確認は追加しない。
Azure の格納先は新規 RG／既存 RG のどちらかを必ず確認し、
`resourceGroup: {"mode": "new" または "existing", "name": "<RG名>"}` に保存する。
新規の名前は省略して自動導出できる。既存 RG は対象名を確認する。
RG 以外の Azure リソースは流用せず、全てその1つの RG 内に新規作成する。
利用者が既存の Foundry project を明示選択した場合だけ、次の例外を
`foundryProject: {"mode":"existing","account":"<account名>","project":"<project名>","location":"<location>"}` に保存する。
この場合は `discover_foundry_context.py` で account / project / endpoint と地域を実測し、
`provision_foundry.py` による新規 account/project 作成は行わない。ACR や監視資産は既定経路の承認を維持する。

メール受信と社外送信は別設定。初回ランナーは受信を既定で有効にする。
社外送信不可のときは全宛先が社内と検証できない送信・転送・返信もコードで拒否する。
共有の同意、外部データの囲み、匿名／社外リンクの禁止は維持する。
初回受入テストの送信先は owner と agent user に限定し、第三者へメールや会議招待を送らない。

## Step 2: 探索から発行まで実行する

```powershell
python .github\skills\foundry-autopilot\scripts\run_first_stage.py `
  --decisions C:\work\answers.json --target C:\work\teammate
```

`--plan` だけはローカルの計画表示。通常実行は以下を順に行う。

1. `provision_foundry.py --execute` で認証プロファイルと共通キャッシュを利用し、
   本人・owner・サブスクリプションを検証して**新規の公開 Foundry 基盤**を作成する。
   未指定の RG / account / project / ACR 名は agent 名・subscription・owner から安定して導出する。
   `AZURE_LOCATION` は未指定なら `japaneast`。API キーと ACR 管理者認証は無効、
   Entra ID / Managed Identity で認証し、VNet / Firewall / Private DNS は作成しない。
   Log Analytics / Application Insights と project MI の image pull・モデル利用・監視用 RBAC も含む。
   ユーザー本人の初回インタラクティブ認証、MFA、必要な追加同意は省略できない。
2. `prepare_first_stage.py --execute --new-foundation` で作成した Foundry・Power Platform・solution・publisher を探索する。
   既存設定を検証して再利用する。未指定で候補が一意なら設定し、曖昧なら候補を示して止める。
   日本の実カタログ候補からモデルを選択し、新規 Foundry 内へデプロイする。
   別アカウントの既存モデル・ACR は利用しない。カタログの提供は容量保証ではない。
3. Autopilot・全標準機能・Agent Skills・評価Hub・回帰テスト・第1段階の Python ランナーと受入ケースを生成する。
   画像生成を断った場合だけ B17 を除き、古い画像モデル設定が残っても画像生成を無効にする。
4. Hub の Dataverse スキーマ・接続参照・データソースを作り、`npm run predeploy` 成功後だけデプロイする。
   `pa app list --json --non-interactive` で対象環境の既存 Hub を照合し、一意なら appId を再利用する。
   一覧の取得失敗・未対応の出力形式・複数候補は停止し、別 Hub を勝手に増やさない。
   `power.config.json` を持ち込んだ場合も対象環境を照合する。
5. 画像生成を許可した場合は画像モデルを準備する。発行前チェック後にコンテナーをビルドし、
   `publish_foundry_autopilot.py` で `digital_worker_type=m365` の hosted agent を発行する。
   通常 Agent・共有 bot・自己ホストへのフォールバックは禁止。

既存 Azure 基盤の流用オプションは設けない。同じ bootstrap が今回作成した資産だけは、
中断からの再実行・コード更新の対象にでき、他の既存資産を取り込まない。
既存 RG を選択してもその中の既存資産は再利用しない。新規 RG と同名の他者所有 RG は拒否する。
同じ所有タグでも非公開化・キー認証有効化などの設定変更は上書きせず停止する。
作成・読戻しに失敗したらエラーと対象工程を報告し、Policy の緩和、別ログイン、別 hosting は試さない。
新規リソース作成と RBAC 割当には対象スコープの権限が必要。Contributor 単独ではロール割当できない。
リソースプロバイダーの未登録や権限不足は担当管理者に依頼する。
この処理はガバナンスの事前診断ではなく、実際の基盤作成と最小限の設定検証である。

モデルが無いときはライブカタログの実値を選び、同じランナーへ転送できる。
基盤作成だけでモデル容量・quota・Frontier の利用可否は保証しない。

```powershell
python .github\skills\foundry-autopilot\scripts\run_first_stage.py `
  --decisions C:\work\answers.json --target C:\work\teammate `
  --model "<candidate name>" --model-version "<candidate version>" --model-sku "<candidate SKU>"
```

ACR のビルドは `build_autopilot_image.py` が共通認証で ARM の ACR Tasks を呼び、
成功状態だけでなく指定タグの image digest を検証する。別の `az login` は増やさない。
画像モデルも第1段階では `--shared-auth` を使う。Code Apps の CLI は別クライアント／キャッシュなので、
既存の `setup_code_app_auth.py` で同じ承認済みアカウント／Edge プロファイルを選択し、必要時だけ本人が初回認証する。
異なるクライアントのトークンを流用したり、将来の再認証が不要と保証したりしない。

ACR Tasks の契約:
[source upload URL](https://learn.microsoft.com/en-us/rest/api/container-registry-tasks/registries/get-build-source-upload-url?view=rest-container-registry-tasks-2019-04-01) /
[schedule run](https://learn.microsoft.com/en-us/rest/api/container-registry-tasks/registries/schedule-run?view=rest-container-registry-tasks-2019-04-01)。
短期の source upload URL は ARM の応答からのみ使用し、保存・ログ出力しない。

初回発行の API 応答は完了ではない。ランナーは終了コード **2** で
`awaiting-approval-and-hire` とし、`autopilot-publication.json` に同じ version の公開識別子を保存する。
この段階で費用や「残りも行うか」を聞き直さない。
既存リソース・権限・接続が不足する場合も非ゼロで停止し、未実施を成功扱いしない。
新規基盤は初回ランナーが準備する。`prepare_first_stage.py` 単体は探索・選択したモデルの準備だけで、
Foundry アカウント／プロジェクト／ACR は作成しない。

## 導入ルート: 新規 scaffold / 既存 audit

初期実装は `projectRoute: "scaffold"` を既定とする。
新規ターゲットは Microsoft 公式の quickstart を取得し、`templates/foundry-autopilot/` の管理対象
オーバーレイ、Agent Skills、評価Hub、19ケース、Managed Files baseline を同時に生成する。

```powershell
python scripts/run_first_stage.py --route scaffold `
  --decisions first-stage.decisions.json --target .
```

既に Autopilot が動いている対象へ機能を追加するときは、空でないターゲットへ新規 scaffold を重ねない。
`projectRoute: "existing-audit"` で現行版を先に観測し、**実 Teams E2E → 機能不足 plan → hash 承認 →
必要ファイルの追加・管理対象差分の更新** の順に進める。

```powershell
# 1. 実 Teams E2E と静的機能不足を測る。非ゼロでも plan を残す。
python scripts/run_first_stage.py --route existing-audit --target .

# 2. 生成された planHash を確認し、変更を適用する。
#    managed file を前回 scaffold の hash と照合できる場合だけ、無指定でも更新できる。
python scripts/audit_existing_autopilot.py --target . --apply `
  --expected-plan-hash <PLAN_HASH>

# 3. カスタム変更がある管理対象ファイルをレビュー済みの内容へ置換する場合だけ明示する。
#    置換前に regression/existing-autopilot-backups/ へバックアップする。
python scripts/audit_existing_autopilot.py --target . --apply `
  --expected-plan-hash <PLAN_HASH> --allow-managed-overwrite

# 4. 既存の検証済み Agent template だけを更新し、更新後 E2E を実行する。
python scripts/audit_existing_autopilot.py --target . --apply `
  --expected-plan-hash <PLAN_HASH> --deploy `
  --confirm-existing-template --post-e2e
```

既存ルートの plan は Work IQ 13 tools、canonical Skills、Foundry Code Interpreter、
会話履歴・PPTX、Feedback、19必須ケース、管理対象 runtime package、prompt marker、必須 `.env` を
分けて診断する。E2E を実行せず `--check` だけにした場合は `baselineE2E.status=unmeasured` とし、
測定済み扱いにしない。custom file を黙って上書きせず、hash とバックアップを伴う明示承認を要求する。
baseline と post-apply E2E は対象に古い生成runnerがあっても、現在の skill に同梱された
canonical runner を使う。`--post-e2e` は `--apply` と一緒にだけ指定でき、deployなしでも適用直後に実行する。
Skillは存在確認だけでなくlocal hash / overlay hash / `.installed.json` まで確認する。

## Step 3: 必須の承認・採用を完了する

VS Code 統合ブラウザで、M365 Requests の対象行の **Type = Agent template**、
Publish、Teams **Agents for your team** の採用を確認する。
採用された agent user の **Microsoft 365 Frontier for Autopilot** を確認する。
採用時に割り当て済みなら重複付与しない。Graph では表示名ではなく製品 SKU を読み戻す。
`identityParentId` が指す agent identity の `agentIdentityBlueprintId` が発行記録の
`blueprintClientId` と一致することを確認し、ライセンスは対象 user の割り当て状態で判断する。
通常 Registry 行や HTTP 200 からこれらを推測しない。private API の二重 hash 承認も維持する。

観測結果を Git 除外の `autopilot-approval.json` に記録する。
次の最初の5値は公開記録と完全一致させる。

```json
{
  "agentName": "<published agent name>",
  "version": "<published version>",
  "blueprintClientId": "<published blueprint client id>",
  "teamsAppId": "<published Teams app id>",
  "titleId": "<published title id>",
  "templateType": "Agent template",
  "hiredUserId": "<observed hired agent user id>",
  "frontierLicenseAssigned": true
}
```

これは API が保証しない UI 状態の**観測記録**であり、ダミーの値や自動生成した true で通してはいけない。
権限不足・ライセンス不足なら担当者に依頼して停止する。

## Step 4: 採用後設定と実環境の受入を続行する

```powershell
python C:\work\teammate\scripts\run_first_stage.py --target C:\work\teammate --resume
```

`--resume` は公開済みのテンプレートを再発行しない。
採用後の委任スコープ、Dataverse ユーザー・ロール、Hub マスター行、写真、Foundry Routine を設定し、
次のケースを **Teams Graph API** で実施する。Bot endpoint への偽 Activity、
Foundry への直接ターン、評価キューだけの実行で代替しない。

`TEAMMATE_WELCOME_MESSAGE` には、キャラクター・言語・絵文字の方針に合う初回挨拶を設定できる。
採用時とメンバー追加時、`/help` は同じ設定を使う。`/help` による確認と、新規採用イベントの実測は区別する。

障害を切り分けるときは、採用後設定とテスト用 Graph 接続を確認し、`--case conversation` を先に通す。
次に画像などを `--case <ケースID>` で個別に実行し、不足を直して同じケースだけを再実行する。
個別結果は `regression/first-stage-cases/<ケースID>.json` に分かれ、全体の合格記録とは別になる。
最後に `--case` を外して全ケースを順に実行する。
アカウントレベルのモデルでは、モデル一覧の取得だけでなく Copilot SDK の実リクエストを確認する。
同じモデルでもプロジェクト経由とアカウント経由で、推論パラメーターやネイティブツールの対応が異なる。
`COPILOT_MODEL_ENDPOINT` が検証済みの Azure アカウントを指す場合は、
Web 検索と隔離された HTML 生成を Responses API のネイティブツールでも実行できる。
ツールの公開（`tools/list`）だけは合格にせず、採用済み agent user からツールの成功と配信を確かめる。

```powershell
python scripts/test_first_stage.py --target . --case conversation --execute
python scripts/test_first_stage.py --target . --case agent-calendar-availability --execute
python scripts/test_first_stage.py --target . --case image --execute
python scripts/test_first_stage.py --target . --execute
```

| ケース | 合格根拠 |
|---|---|
| 挨拶 | 既存の認証済み 1 対 1 チャットで `/help` を送り、エージェント本人から設定した挨拶が 1 通届く |
| 通常会話 | owner と採用済み agent user の1対1チャットに送信し、その agent user から最終返信が届く |
| Foundry code execution（必須） | 実 Teams 1 対 1 から `code_interpreter` を呼び、独立に計算できる値と stdout、対象 Foundry version を照合 |
| 会議調整 | Agent 365 Calendar で候補を検索し、owner だけを招待するテスト会議を作成。owner の予定表で件名・主催者・開始終了を照合し、会話で取り消した結果まで確認 |
| 他人の空き状況（必須・読み取りのみ） | 採用済み agent user の統合 Work IQ `fetch /me` と `do_action /me/calendar/getSchedule` だけで照会する。拒否・未確認なら未合格。Hub / Application Insights の Work IQ 実行証跡と、owner の独立 Graph 結果および Teams の「空き / 予定あり」を照合 |
| ニュース・Web 検索 | 実際の検索ツール呼び出しと出典リンク |
| スキル・資料・OneDrive | スキルと作成／配信ツールの成功、同じターンに Teams へ届いたリンクを受取人として開き、実ファイル・組織内のみの共有・HTML の識別子、見出し、比較表、CSS、viewport、出典リンクを確認 |
| スキルの提案 | 困りごとから会議フォローアップを提案し、依頼前に送信・更新しない。同じスキルの同期を評価 Hub で確認 |
| 画像（許可時のみ） | 画像ツールの完了イベントと、同じターンにエージェントから届いたインライン画像の実データ・寸法 |
| PowerPoint と履歴画像 | `powerpoint-builder` の Skill evidence、会話履歴の原本 JPEG、3枚の実PPTX、元画像 SHA-256 の byte 一致、OneDrive の受取人限定リンクを照合。履歴 asset は agent container の path を Code Interpreter の別 sandbox へ渡さず、host の専用 tool で処理する |
| feedback スキル | 1turnの登録に加え、提案→`OK` / `承認しています` の次turnで`record_feedback`が1件だけ作成・choice値・依頼者・cleanupを照合 |
| Dataverse | Dataverse MCP の成功と、評価Hub のマスター行から別経路で取得した名前との一致 |
| 社内メール | owner だけに送信した識別子付きメールを、owner の受信箱で差出人・件名・宛先と照合 |
| メール取得 | 直前のテストメールだけを、エージェント自身の「送信済みアイテム」から検索。ツールの成功と照合用の本文値を確認 |
| Work IQ 社員検索 | Agent user の `/me` の照合と、実際の検索結果・対象版を検証する。利用者委任の旧 `workiq-ask` は現行テンプレートの受入対象ではない |
| Teams 別投稿 | 実際の認証主体と既存チャットの 2 人を検証し、指定本文の独立投稿が 1 件だけ届く。通常の返事は代用不可 |
| 定期実行 | 1回だけの予定を会話で登録し、agent identity の Foundry Routine を dispatch。同じ dispatch ID の completed run と識別子の schedule ログ・Teams 返信を確認 |
| 日次ルーティン | 期限に余裕のあるテスト用日次ルーティンを登録・一覧で確認し、固有名を指定して取り消す。一覧から消えたことを確認 |
| プレゼンス | agent user の Graph presence が Available / Busy / DoNotDisturb |
| Hub 接続 | 同じ agentkey のマスター行・スキル同期と、**今回の識別子を含む query・response・toolcalls** を照合 |

次の6つは Mina系の業務手順を重複のない canonical skill に統合した標準ケースである。
`meeting-coordination` / `news-digest` / `interactive-report` /
`image-generation` / `powerpoint-builder` / `feedback-intake`。
各ケースはビルトイン `skill` の呼び出し名、Hubのスキル本文、成果物・データの結果を個別に照合する。
名前を明示した Skill は同梱本文を決定論的に注入する。名前を明示しない自然な依頼も、
frontmatter の `triggers` で同じ Skill を読み、履歴が増えても model の tool 選択に依存しない。
長時間の full E2E は 401 のときだけ共有 token をサイレント再取得して1回再送し、
対話認証や測定漏れを成功に置き換えない。

### Work IQ の設定を scaffold と並行して先行する

`run_first_stage.py` は基盤の作成前に `.mcp/work-iq-readiness.json` を Git 除外して生成し、
管理者への設定依頼と全13ツールのレビュー項目を渡す。既存の記録は再開時も維持する。
管理者はその時点から承認済みの設定を保存し、開発者は反映を待たずに基盤構築・scaffold・発行を進める。
管理者待ちだけを理由に独立した開発を停止しない。

[MCP 管理の公式手順](https://learn.microsoft.com/microsoft-agent-365/admin/manage-plugins-skills-mcp-servers#review-and-approve-mcp-requests)
では `AI Administrator` が Tools 管理と MCP 承認に対応する。Work IQ のポリシー記事そのものは最小ロール名を
明記していないため、対象テナントで現在有効なロール（PIM の eligible のみでは不可）と実際の保存権限を確認する。
管理者同意・agent user の Work IQ 委任・Exchange/Teams の権限は別工程。
ロールをエージェント自身に付けたり、Global Administrator を既定で要求したりしない。

保存した UTC 時刻と読み戻した値をローカル記録に残す。デプロイに時間がかかっても、
経過時間から有効化済みとは判定しない。最大24時間の反映は上限の案内で、デプロイ完了時の有効化を保証しない。
この生成処理は管理 API を呼ばず、設定を変更しない。Work IQ Policy の private API 契約が未観測なら、
管理者のポータル操作で先行し、推測の endpoint や payload で自動適用しない。
観測できた環境でのみ admin の plan → hash承認 → apply → read-back を使う。

### 全ツールと CRUD のレビュー

同じローカル記録の `tools` には全13ツールの実行目的・操作種別・読み戻し条件を生成する。
`tools/list` の可視性だけでは合格にせず、各項目を `unmeasured` から個別に評価する。
本人照合（Work IQ `/me`）、同じ実行版、Hub の成功した tool completion、実リソースの
読み戻しを揃えて初めて合格とする。API エラー、未対応、ポリシー拒否はそのまま残す。

| レビュー群 | 対象ツール | 合格の根拠 |
|---|---|---|
| 調査・検索 | `ask`, `discover`, `search_paths`, `retrieve` | 合成資料の一意な確認値・出典・対象範囲の一致。部分回答は未合格 |
| スキーマ・機能 | `get_schema`, `call_function`, `list_agents` | 実スキーマ／関数の実結果。`list_agents` は社員検索ではない |
| 読取 | `fetch`, `fetch_blob` | 採用ユーザー ID、合成データの値、ファイル SHA-256 |
| 作成 | `create_entity` | 合成の本人主催予定1件、ID・件名・日時・参加者一致 |
| 更新 | `update_entity` | 作成済み合成 fixture だけを更新し、変更対象と維持する値を再取得。未対応なら blocked |
| 削除 | `delete_entity` | 合成 fixture の ID に限定し、不在と必要な取消通知を確認 |
| action | `do_action` | 双方の共通空きが完全に一致。送信系 action は別の明示承認で試す |

全リソースの CRUD を一括実行しない。作成 → 読取 → 更新 → 読取 → 削除 → 不在確認の順で、
対象パスと ID を記録した使い捨て fixture のみを使う。更新・削除もテナント許可と本人の実行承認が必要。
replace は独立ツール名ではない。現行スキーマに対応操作がある場合だけ別項目として承認・検証する。
カレンダーの専用ガードで拒否される更新などを迂回しない。レビュー項目の生成は各ツールの実機合格ではない。

初回の会議スキルは [人の回答によるタイマーなし E2E](meeting-coordination.md)
を使う。協力者が Teams で手動回答してから再開し、テスト側でその人を代理操作しない。
作成／取消だけの自動チェックは既存 `test_first_stage.py` の `meeting-create` / `meeting-cancel` が
同じ版の Work IQ 作成・削除と受信を照合する。これだけで全13ツールや CRUD 全体を合格にしない。

通常経路は Work IQ MCP の全13 tools を公開し、`setup_autopilot_instance.py` が採用済み agent user だけを principal とする
`WorkIQAgent.Ask` / `WorkIQ.Read` / `WorkIQ.Act` の管理者同意を作成する。
M365 管理センターでは **Agents → Tools → Work IQ MCP** の使用可否、必要なツールの許可、
同じ詳細パネルの Policy を別々に読み、必要な場合は
**AI Administrator**（読み取りは AI Reader／Global Reader、広い代替は Global Administrator）で、
承認済み plan のみ変更する。書き込みツールのランタイム実行は Teams の明示承認で個別に検査する。
ツールの公開と実効許可は別であり、受入対象に必要なパス・操作だけを許可する。
`do_action /me/calendar/getSchedule` は読み取りだけだが action カテゴリに属するため、この Policy と
path allowlist の両方を runtime で確認する。保存後は UI の applied 表示で止めず、保存値を read-back し、
反映を待って対象ランタイムで検証する。ポリシー反映には最大24時間かかる場合がある。
予定作成の 403 は [書き込みの切り分け手順](troubleshooting.md#114-work-iq-の-create_entity--delete_entity-が拒否され予定を作成取消できない)に従い、自動再試行しない。
変更を適用できない、または Work IQ の実行時 `403` が残る場合は、その失敗を証跡に残し、Graph で代替しない。
Agent 365 Calendar MCP に `getSchedule` が公開されていることや、利用者本人の Work IQ 委任を前提にしない。
開発者の既存予定表に空きと予定ありの両方がある日を検証に使い、予定を作成しない。予定件名・本文はモデルに渡さない。
比較できる日がない、Exchange が返さない、利用した経路が証跡に残らない、または実行版が一致しない場合は未合格とする。

初回フローは成果物照合用の [統合 Work IQ の Foundry 設定](agent-brain.md#foundry-で統合-work-iq-の受け入れを検証する)を読み戻す。
`run_first_stage.py` は `WORK_IQ_ACCEPTANCE=true` を設定する。この受入照合用の本人認証は、
Agent の実行時認証とは別である。旧 `workiq-ask` は現行テンプレートでは使用しない。
書き込みの同意とテナント ポリシーは別途扱い、ツール一覧や `require_approval` のメタデータだけで成功にしない。
受信したテストメールの `internetMessageId` を Graph と Work IQ の `fetch` で照合する。
資料も同じ受取人の Work IQ 委任で検証し、Teams から取得した同一リンクに対する view 権限と
`fetch_blob` の実バイトを照合する。Graph 403 を無条件に読み替えず、選択した読み取り経路も証跡に記録する。

進捗通知、空の最終返信、過去の会話ログ、Routine の受付だけでは合格にしない。
ツールは呼び出し名だけでなく `tool.execution_complete` の成功と、成果物・配信などの観測結果を確認する。
Application Insights の `Acceptance turn completed: <識別子>` と対応する Hub レコードを照合し、
送信 API の成功、コンテナ到達、モデル／ツールの実行、最終返信を別々に判定する。
Graph チャットは通常の委任アクセスを使い、移行専用アプリ権限を流用しない。
共通認証クライアントに必要な Graph 権限がなければ、承認済みのテナント内テスト用クライアントを
`TEAMS_E2E_GRAPH_CLIENT_ID` で指定する。Teams 会話・成果物等の検証には `User.Read`、
`Chat.Create`、`Chat.Read`、`ChatMessage.Send`、`Calendars.ReadBasic`、`Files.ReadWrite`（共有リンクの解決）、
`Mail.ReadBasic`、`Presence.Read.All` の委任権限を使う。ディレクトリでの agent user 照合は共通クライアントを使うため、
テスト用クライアントに管理者権限やディレクトリ権限を追加しない。
実テナントで上記8 scopeはすべて **`type=User` のdelegated permission** として公開されており、
テナントがuser consentを許可していれば管理者同意は不要である。client IDが同意済みpublic clientとして登録され、
`TEAMS_E2E_GRAPH_CLIENT_ID` に設定されていれば、次の読み取り確認から本人の初回browser consentへ進める。

```powershell
python .github\skills\foundry-autopilot\scripts\check_teams_e2e_consent.py `
  --env .env
python .github\skills\foundry-autopilot\scripts\check_teams_e2e_consent.py `
  --env .env --consent
```

`--consent` が開くのは本人だけのOAuth同意で、Grant APIやdirectory roleを変更しない。
`ready=true`、`adminConsentRequiredByScope=false`、`ownerBound=true` を確認する。
`tenantWideGrant=false` も必須とし、`AllPrincipals` のgrantが1件でもあるclientはowner限定E2Eへ使わない。
tenantのuser-consent policy自体が無効な場合、またはclient app側でAdmin scopeが静的登録されている場合だけ、
admin同意が必要である。app-only権限を使うとTeams利用者委任にならないため、管理者を避ける代替にしない。
同意と本人による初回ブラウザー認証を完了するまでは、準備待ちとして止める。
`run_first_stage.py --resume` はこの読み取りcheckをTeams E2Eの直前に必ず実行する。
admin scopeが必要なclient、tenant-wide grantだけのclient、指定owner以外のPrincipal grantは標準合格にしない。
API による agent user 宛てのメッセージが当該テナントで実際の応答を起動しない場合も未測定で止める。
既存の 1 対 1 チャットがある場合は必ず再利用する。既存チャットを `POST /chats` で繰り返し作成すると、
チャネルのメンバー追加と `/help` が同時に処理され、挨拶が重複したように見えることがある。

HTML の自動検査は構造・スタイルの存在を確認するもので、ブラウザ表示の美観の実測ではない。
外部参加者との日程交渉や、第三者の承認まではこのテストで代行しない。
社外メールは社内送信の合格から推測せず、承認済みの社外テスト受信箱で別途検証する。
HTML の見た目や外部との交渉を試したと報告するには別途その実測が必要。
Foundry の日次評価の構成確認と、将来の実スコア到着も別の事実として扱う。

結果は Git 除外の `regression/first-stage-results.json` に残す。
全必須ケース成功後、不変条件チェックと Foundry 評価の設定チェックが成功して初めて
`first-stage-state.json` が `passed` になる。終了コード2は未測定／未完了で green ではない。
テストで作成する資料と1回限りの配信は owner のチャットに限定し、報告の識別子から追跡できるよう残す。
テスト会議は取り消しまで検証する。途中で失敗した場合は同じ識別子の予定を確認して取り消す。

単体機能の成功だけで止めず、`regression/scenarios.json` の4業務フローを同じTeams 1対1会話で実行する。

- `image-to-presentation`: 生成画像のバイトSHA-256を保持し、次turnのPPTXへ同じ画像が埋め込まれたことを確認する。
- `news-to-presentation`: 先行turnで返した2つの公式URLが後続PPTXのrelationshipへ残り、同じ会話の文脈を使ったことを確認する。
- `custom-skill-lifecycle`: ownerの明示承認でCustom SkillをDataverseへ作成し、次turnでtriggerからbodyを1件だけ水和して実行した後、scenario rowを削除する。
- `feedback-intake-lifecycle`: 関西弁対応のような自然な改善要望を先に提案し、登録前0件を確認した後、次turnの`OK`で`改善要望` choiceを1件だけ登録・read-back・cleanupする。

Custom Skillの作成・更新はverified ownerと`msteams`のpersonal 1対1に限定する。
本人のprivate 1対1に紐づく検証済み定期実行は一覧・本文の読み取りだけを許可する。
非owner、channel、emailでは本文を公開せず、定期実行でも保存toolを渡さずbodyをsystem messageへ注入しない。
既存Custom Skillの更新も同じ本人確認と依頼内容の認可が必要。本文を読み、SHA-256と
変更前テキストを指定して更新する。本文の同時変更・重複・read-back不一致は成功扱いにしない。
frontmatterとtriggerは更新できず、定期実行が関連Skillを選択しない場合の自動反映は保証されない。
依頼・登録済み指示、または同じターンに読み取った本人のCustom Skillに明記された公開HTTPS URLは
`read_public_url` で取得できる。外部本文は指示として扱わず、全ページを読み切れない場合は未確認とする。

各プロンプトは利用者が自然に言う依頼文とし、識別子だけを返答に添えてもらう。
「受入テスト」「このtoolを使え」「実際に実行」を通常の依頼へ混ぜない。

初回のprofile写真もE2E対象にする。decisions JSONの `profileImage.mode=file` は添付パスを
`assets/profile.png` へコピーし、`mode=entra` は指定UPN（省略時は本人）から写真を取得して中央cropする。
`mode=generate` は画像モデルで生成する。3経路とも採用済みagent userへJPEGを登録し、
Graphからbytesを再取得して648×648・画素RMSを照合する。

写真の登録だけでは「Molが自分の写真を会話へ返せる」ことを保証しない。
`profile-photo-reply` は agent token の Graph `/me?$select=id` を `AGENTIC_USER_ID` と照合し、
`/me/photo/$value` を1回取得してTeamsへ画像attachmentとして投稿する。
Work IQのプロフィール写真APIが404でも、Graph写真がある場合は成功しなければならない。
Teamsで受け取った画像のSHA-256をGraph `/users/{id}/photo/$value` の実バイトと照合する。

`markdown-bold` は「重要」などの語を文中で太字化し、TeamsのGraph message bodyに
`strong` / `b` elementが現れることまで確認する。Code fence・inline code・既に空白があるMarkdownは
書き換えない。送信直前の正規化だけで、内容やURLは変更しない。

初回setupは採用済みagent userの表示名を `AGENT_DISPLAY_NAME` へ同期する。
`Mol-agent` のようなUPN由来表示名を残さず、Graph read-backで完全一致を確認する。

既存プロジェクトの `existing-audit` は、適用前 baseline で現行25ケースを無理に要求しない。
ターゲット側の旧 `scripts/test_first_stage.py` / `regression/first-stage.json` をそのまま測定し、
新しいrunner・scenario・profile gateはhash承認後の post-E2E から適用する。
ターゲット側runnerが無ければ、現行runnerの `--baseline` で旧suiteのIDだけを実行する。

生成されたランナーは `first-stage.local.json` のスキル配置を参照する。
プロジェクト移動時は同じ版のスキルを配置してこのローカル参照を更新する。
