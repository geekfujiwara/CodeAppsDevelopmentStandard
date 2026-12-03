# 第1段階: scaffold から実会話の受入まで

## Step 1: 最小の回答を保存する

ネットワークは、Public endpoint がポリシーで禁止されず、より強い分離の要望もない場合、
**Entra ID / Managed Identity で保護する Public 構成を既定提案**とする。選択ネットワーク / IP 制限、
Private Endpoint、hosted agent の managed / BYO VNet egress 分離、データ依存先の Private Link は、
要望がある場合の追加候補として費用・運用負荷とともに説明する。
[Foundry Agent Service のネットワーク選択肢](https://learn.microsoft.com/azure/foundry/agents/concepts/networking-options)と
[VNet 構成](https://learn.microsoft.com/azure/foundry/agents/how-to/virtual-networks)を確認し、
M365 Autopilot の公開経路が保たれるか実際の接続経路で検証する。Private Endpoint で M365 callback まで閉じると仮定しない。
現在の `provision_foundry.py` と同梱 template は Public 構成のみを自動作成するため、選択ネットワークや
private 構成が必要ならこの既定フローでリソース作成を始めず、対応する設計・実装・検証が必要と報告する。
hosted agent の VNet 注入は Foundry account の作成時に決定し、後から追加・変更できないため、
強化案を選ぶ場合は最初の Azure 書き込み前に確定する。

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
   本人・owner・サブスクリプションを検証して**新規の Public + Entra 認証 Foundry 基盤**を作成する。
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
   発行前に Application Insights の接続先とワークスペースを確認し、接続の認証と project MI の RBAC を整える。
   日次トレース評価とアプリの相関ログは別工程として読み戻す。
   通常 Agent・共有 bot・自己ホストへのフォールバックは禁止。

新規基盤では同じ bootstrap が今回作成した資産だけを再実行・コード更新の対象にする。
既存 RG を選択してもその中の未承認資産は再利用しない。新規 RG と同名の他者所有 RG は拒否する。
明示的に既存 project を選んだ場合は、既存の監視接続を再利用する。未接続の場合は承認済みの
workspace ベース Application Insights を `FOUNDRY_INSIGHTS_RESOURCE_ID` で指定する。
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

## Step 3: 必須の承認・採用を完了する

VS Code 統合ブラウザで、M365 Requests の対象行の **Type = Agent template**、
Publish、Teams **Agents for your team** の採用を確認する。
採用された agent user に **Microsoft 365 Frontier for Autopilot** を割り当てる。
採用時に付与済みなら重複付与しない。対象ユーザーの割り当て状態を確認し、
`identityParentId` の agent identity が発行記録の `blueprintClientId` と一致することを Graph で読み戻す。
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

`--resume` は公開済みのテンプレートを再発行しない。採用後の委任スコープ、Dataverse、Hub、写真を設定し、
まず `--diagnose` で Graph から 1 ターン実送信し、同じ返信と Application Insights を照合する。
疎通後に Logic App を設定し、**Teams Graph API** で全ケースを実行する。
Bot endpoint への偽 Activity、Foundry への直接ターン、評価キューだけの実行で代替しない。

挨拶は `TEAMMATE_WELCOME_MESSAGE` で設定し、採用・メンバー追加・`/help` で同じ文を使う。
既存チャットの `/help` と新規採用イベントは別々の観測。採用済みインスタンスを作り直さない。
既存の 1 対 1 チャットは参加者2人を照合して再利用する。毎回 `POST /chats` を呼ぶと、
メンバー追加の挨拶と `/help` が同時に届くことがある。

障害時は [復旧手順](troubleshooting.md#112-既存-autopilot-の監視と実-teams-による復旧)を使う。
`--case <ID>` で失敗したケースだけを再実行し、最後に `--case` なしで全ケースを通す。

| ケース | 合格根拠 |
|---|---|
| 挨拶（`welcome`） | `/help` に対し、同じ認証済みチャットに設定済みの挨拶が1件届く |
| 通常会話 | owner と採用済み agent user の1対1チャットに送信し、その agent user から最終返信が届く |
| 会議調整（`workiq-calendar`） | Agent 365 Calendar で候補を検索し、owner だけを招待するテスト会議を作成。実際の予定で件名・主催者・30分・参加者を照合し、取り消しまで確認 |
| ニュース・Web 検索 | 実際の検索ツール呼び出しと出典リンク |
| スキル・資料・OneDrive（`skills-document`） | スキルと作成・配信ツールの成功。実 Teams で届いたリンクを受取人として開き、共有範囲と実 HTML の識別子・見出し・比較表・CSS・viewport・出典を照合 |
| スキル提案（`skill-recommendation`） | 困りごとに合う提案、依頼前は読み取り・提案に留める。同じスキルの Hub 同期を確認 |
| 画像（許可時のみ） | 成功した画像ツールに対応する Teams 画像のバイトを実際にデコードする |
| Dataverse | 成功した MCP と、別に読んだ Hub マスター行の名前が一致する |
| メール送信・取得（`internal-mail` / `mail-retrieve`） | 開発者の受信箱で差出人、件名、宛先を照合。エージェントの送信済みアイテムからその一通をツールで取得し、本文の照合値を確認 |
| Teams 別投稿（`owner-chat`） | 既存の同じ2人のチャットに、本人が指定した本文の独立投稿が1件届く。通常の返事は代用しない |
| 定期実行 | 1回だけの予定を会話で登録し、Logic App 自身の trigger を実行。成功した run と同じ識別子の schedule ログ・Teams 返信を確認 |
| 日次ルーティン（`routine`） | 初回時刻まで余裕のあるテスト用日次登録を一覧で確認し、固有名を指定して削除。一覧から消えたことまで確認 |
| プレゼンス | agent user の Graph presence が Available / Busy / DoNotDisturb |
| Hub 接続 | 同じ agentkey のマスター行・スキル同期と、**今回の識別子を含む query・response・toolcalls** を照合 |

ツールの開始でなく成功イベントを取り、Graph の受付・コンテナー到達・ツール完了・Teams 最終返信を分ける。
進捗通知、空の最終返信、過去の会話ログ、Logic App の HTTP 202 だけでは合格にしない。
Graph チャットは通常の委任アクセスを使い、移行専用アプリ権限を流用しない。
共通認証クライアントに必要な Graph 権限がないときは、開発者本人に割り当てた承認済み単一テナント アプリを
`TEAMS_E2E_GRAPH_CLIENT_ID` で指定し、本人のブラウザー認証を完了する。
疎通は `User.Read`、`Chat.Read`、`ChatMessage.Send`（初回チャット作成のみ `Chat.Create`）。
全受入では `Calendars.ReadBasic`、`Mail.ReadBasic`、`Presence.Read.All` と、Graph で共有リンクを検証する場合の
`Files.ReadWrite` を使う。ディレクトリ照合は既存の共通クライアントのため、テスト用アプリに管理権限を加えない。
API による agent user 宛てのメッセージが当該テナントで実際の応答を起動しない場合も未測定で止める。

統合 Work IQ を求められた場合は `.env` に `WORK_IQ_ACCEPTANCE=true` を設定し、
[統合 Work IQ の接続](agent-brain.md#foundry-で統合-work-iq-の受け入れを検証する)を先に確認する。
受取人本人の委任で `fetch` のメールと `fetch_blob` の OneDrive 実バイトを検証する。
これは統合 Work IQ の読み取りの証跡であり、M365 管理ポリシーの変更や書き込みの成功を示さない。

HTML の自動検査は構造・スタイルの存在を確認するもので、ブラウザ表示の美観の実測ではない。
外部参加者との日程交渉や、第三者の承認まではこのテストで代行しない。
HTML の見た目や外部との交渉を試したと報告するには別途その実測が必要。
Foundry の日次評価の構成確認と、将来の実スコア到着も別の事実として扱う。

結果は Git 除外の `regression/first-stage-results.json` に残す。
個別結果は `regression/first-stage-cases/`、疎通とログの分類は `regression/first-stage-diagnostic.json` に分かれ、全体結果を上書きしない。
全必須ケース成功後、不変条件チェックと Foundry 評価の設定チェックが成功して初めて
`first-stage-state.json` が `passed` になる。終了コード2は未測定／未完了で green ではない。
テストで作成する資料と1回限りの配信は owner のチャットに限定し、報告の識別子から追跡できるよう残す。
テスト会議は取り消しまで検証する。途中で失敗した場合は同じ識別子の予定を確認して取り消す。

生成されたランナーは `first-stage.local.json` のスキル配置を参照する。
プロジェクト移動時は同じ版のスキルを配置してこのローカル参照を更新する。
既存プロジェクトでケースを更新するときは、標準のランナーとケース定義を同じ版でそろえる。
