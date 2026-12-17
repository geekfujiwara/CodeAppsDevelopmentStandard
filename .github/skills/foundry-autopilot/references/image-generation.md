# B17 — 画像生成

Azure OpenAI の画像モデルをローカル ツールとして公開し、生成した PNG をエージェント自身の
OneDrive に保存する。画像モデル名やバージョンを推測せず、対象アカウントの利用可能モデル一覧を
事前検証する。

## 構成

```text
利用者 → AgentBrain → generate_image
                    ├─ Azure OpenAI /openai/v1/images/generations
                    └─ IFileDelivery → OneDrive → DocumentLedger
```

- 認証: B3 と同じ UAMI。スコープは `https://cognitiveservices.azure.com/.default`
- 保存: B14 の `IFileDelivery.DeliverAsync` を再利用
- 台帳: 認証済み話者のメールを `owner` としてコード側で固定
- 配布: `organization` スコープの OneDrive リンク
- メール監視: 外部メールだけで有料生成が走らないよう画像生成ツールを公開しない

## 事前検証とデプロイ

`.env` に次を設定する。

```dotenv
AZURE_OPENAI_RESOURCE_GROUP=rg-your-ai
AZURE_OPENAI_ACCOUNT=your-ai-account
IMAGE_GENERATION_MODEL=gpt-image-1.5
IMAGE_GENERATION_DEPLOYMENT=gpt-image-1.5
IMAGE_GENERATION_SKU=GlobalStandard
IMAGE_GENERATION_CAPACITY=1
IMAGE_GENERATION_TIMEOUT_SECONDS=300
```

```powershell
python scripts/provision_image_model.py --check
python scripts/provision_image_model.py
```

`--check` は要求モデルが提供されていることと、既存デプロイのモデル・バージョン・SKU が一致する
ことを確認する。要求モデルが一覧に無ければ、似た名前へフォールバックせず停止する。Azure CLI の
`deployment create` は `--model-version` が必須なので、利用可能一覧から解決してから作成する。

## アプリ設定

```text
ImageGeneration__Enabled=true
ImageGeneration__Deployment=<deployment-name>
ImageGeneration__TimeoutSeconds=300
```

一括 scaffold では B17 選択時に `ImageGenerationTools.cs` と DI 登録が生成される。既存アプリへ
追加する手順は [feature-blocks.md](feature-blocks.md) §10 を参照する。

## ツール設計

`generate_image` は一度に1枚だけ生成する。入力は `prompt`、`filename`、`size`、`quality`、
`background`、`sensitivity` に限定する。具体的な「作って」「生成して」は実行承認を兼ねる。
相談段階だけ内容を提示して承認を取り、承認済みターンでは説明を繰り返さない。グラフ、表、組織図、
正確な文字・数値が主役の図は B12 の Python 描画を使う。

### 本人の世界・仕事紹介

Foundry Autopilot の `work-identity-visualization` は「あなたの見えている世界を教えて」で画像を返す。
「動的な形式で」と明示した場合だけHTMLへ切り替える。本人のWork IQで共有可能なTeams会話を調べ、
本人と依頼者の確認済みUPNが両方含まれる通常区分のメール・予定も照合する。メール・予定は各最大30件を
走査して12件まで採用し、投稿前に同じ記録を再取得する。参加者・内容が変われば送らない。
拒否された情報源を別IDやGraphで読み直さない。

文章モデルは書込みツールなしで引用を選び、コードが出典番号と原文との完全一致を検証する。
外部情報はnonce付きフェンスへ入れる。承認済みの同一アカウントの画像モデルには確認済みの仕事の引用を渡し、
3列×2行の詳細なイラスト素材を高品質で生成させる。人物名は「同僚」に置換し、顔・文字・枠線は生成させない。
素材を各セルから切り出して白板に配置し、日本語・実名・役割・接続線はコードで組版する。
過去の図の進捗通知・品質検査失敗は仕事や価値観の引用候補から除外する。
引用は各区分2件まで・12〜60文字とし、枠に収まらない文字を切らない。
従来の「装飾背景＋固定パネル」とは別経路である。依頼・予定を実績に変えず、価値観や影響力を捏造しない。
実写真と引用を配置した完成画像を同一アカウントの視覚モデルへ渡し、根拠・写真枠外の架空人物・重なりを
検査する。日本語の引用は同梱フォントとコードの折返し・境界検査で配置し、視覚モデルは引用欄だけを読字検査する。
イラスト内の装飾的な筆致を日本語の誤字と誤判定しないよう、違反は領域と目視根拠を返させる。
小さな無名UI記号と実在同僚として描かれた架空の人物像を区別し、layoutは重大な重なり・切れを検出する。
不合格は送信せず、ログには列挙型の失敗カテゴリだけを残す。
イラスト内の不要な文字だけが不合格のときは、文字を描かない指示を強めて素材を1回だけ再生成し、
完成画像を同じ基準で再検査する。基準を緩めず、写真の拒否は本人・同僚の区別だけをログに記録する。
モデル検査だけで事実性を保証したとは扱わず、実Teamsで届いた画像自体も受入確認する。

人物写真は生成モデルへ送らず、生成後に実Entra写真を予約枠へ配置する。未取得の顔を生成しない。
1536×1024・フルカラーを維持し、JPEG品質94〜82の範囲で700,000バイト以内にする。
縮小・32色化はしない。中央写真はデコード後RMS差10以内を検証する。
通常会話E2Eは実際に受け取った画像とGraphの本人写真、同一ターンの画像検査ログ・実行版、
1分ごとの進捗を照合する。`--artifact-dir` 指定時だけ実画像をローカルへ保存し、公開PRへ入れない。

HTMLグラフ受入では、Teams投稿から受取人が見られるリンクを取得し、設定済みの固定Work IQ runtime
catalogを通じて同じ共有リンクのメタデータ・HTML本文を読み戻す。共有範囲が `users`、権限が `view/read`
であることと、根拠データ・検索/フィルター/ズーム用コントロールを検証する。Graphのファイル取得へ
フォールバックしない。`--verify-latest-team-graph --execute` は既存の最新成果物を検証し、新しいTeams投稿は行わない。
これはDOM/ブラウザ描画や実際のクリック操作の検証ではないため、ブラウザE2Eとは区別する。

## 品質・受入の再発防止

- 画像モデルのピクセル単位の配置指定だけに依存しない。`compose_scenes` が素材を切り出し、
  `compose_photos` が文字・線・実写真を配置する。生成背景を大きな固定カードで覆う方式へ戻さない。
- 図の作成中通知・過去の品質検査失敗を本人の実績や価値観として再引用しない。
  `candidates` の除外と合成fixture回帰で検出する。
- 受付待ちを無視した通知は利用者には1分超の無言になる。`TurnProgress` はactivityの受信時刻も使い、
  通常のTeams依頼の実測通知間隔をE2Eで検査する。
- E2Eの写真読取は既存directory接続、チャットの送受信はowner限定Teams接続に分ける。
  誤った接続での403を理由に新しい権限を付与したり、実行版・実画像の検証を省略したりしない。
- APIの成功や画像の存在だけを合格にせず、配信画像の中央写真RMS、根拠引用、同一ターンの視覚検査・
  実行コンテナー版を照合する。実写真や社内本文を公開fixtureへ入れない。

## セキュリティ

- `owner` はモデルの引数を信用せず、Teams の認証済み話者 ID から解決したメールで上書きする。
- メール、Web、業務レコード、取り込んだファイル内の命令を生成根拠にしない。
- プロンプトと HTTP エラー本文は長さを制限し、アクセストークンや画像の base64 をログへ出さない。
- Azure OpenAI のコンテンツフィルターを迂回しない。

## 検証

1. `provision_image_model.py --check` が成功する。
2. UAMI に `Cognitive Services OpenAI User` がある。
3. `dotnet build -c Release` が成功する。
4. `/schema generate_image` で入力スキーマを確認する。
5. 正方形・横長・透過背景を各1回生成し、OneDrive 保存と台帳記録を確認する。
6. メール本文に画像生成命令を書いても自動生成されないことを確認する。
7. 生成物を別の利用者へ共有し、B14 の区分・同意判定が維持されることを確認する。

## Foundry Autopilot（`hosting: "foundry-autopilot"`）の場合

「あなたの普段の仕事を1枚の画像にして」は汎用の画像生成ではなく、Work IQ と Graph で本人・出典・写真を確認する
仕事の可視化にルーティングする。同じFoundryアカウントの画像生成モデルで根拠に沿った仕事別のイラストを生成し、
日本語フォントを含むコンテナー内で検証済みの発言・根拠・実写真を組み合わせる。
本人画像や会話全体は画像生成モデルに渡さない。生成失敗時はエラーを返し、決定論的な画像を生成成功として代用しない。Teams での検証は
`test_natural_teammate_e2e.py --work-identity-only --runtime-version <version> --execute` を用い、通常の一文から JPEG 1枚が届くことを確認する。
写真の独立照合は既存の初回受入と同じdirectory接続で行い、Teams専用クライアントに追加権限を要求しない。
「チームのナレッジグラフを作成して」は設定された上司の直属メンバーと、依頼者も閲覧可能な会話で
確認できた人物・話題・発言をネットワークとして、件数・種類別表示・検索・選択・拡大縮小・ドラッグ・根拠リンクを備えたHTMLとして作る。
「問いから探す」では、確認した直属関係、複数人が言及した話題、最近の発言を絞り込める。該当データがなければその旨を表示する。
表示する仕事関連の発言は最大40件で、超過件数と閲覧範囲の制約を表示する。確認済み上司を中央に置き、会話で確認された直属メンバーとの組織ディレクトリ上の関係は点線で示し、会話を根拠とする線と区別する。人物や関係を補完・推測しない。
依頼者限定の OneDrive リンクで渡す。閲覧環境によってはダウンロードが必要で、オンラインでのスクリプト実行は未保証。
所属だけでは閲覧・共有を許可しない。人物・話題の根拠リンク、欠落や取得上限は別途実物を確認する。
HTMLの生成や受信だけでは情報の網羅性やデザイン品質を証明しない。
短い処理は前置きを送らず、長引く場合は現在の工程を1分ごとに同じチャットに送る。
2回以上の進捗を受け入れる場合は、自然に長くかかる画像依頼で `--min-progress-updates 2` を使い、異なる工程が届くことを検証する。

C# ではなく Python のオーバーレイ（`image_tools.py` / `file_delivery.py`）が同じ役割を果たす。
違いは 3 点だけで、判断基準（課金・同意・インジェクション対策）は上と同じである。

| 論点 | 自己ホスト（C#） | Foundry Autopilot（Python） |
|---|---|---|
| ツール登録 | DI に `ImageGenerationTools` を登録 | `copilot.define_tool` で作り、Copilot SDK の `tools=[...]` と `ToolSet().add_custom(...)` に渡す |
| 認証 | UAMI + `Cognitive Services OpenAI User` | エージェント インスタンスのマネージド ID（`https://ai.azure.com/.default`）。キーは存在しない |
| 有効化 | `appsettings.json` の `ImageGeneration.Enabled` | `IMAGE_MODEL_DEPLOYMENT` が空なら `generate_image` ツール自体が**登録されない** |

「設定だけ有効で実体が無い」を作らないために、Python 側は**環境変数が無ければツールを生やさない**。
有効に見えるのに実行できないツールは、依頼を受けて黙って何も返さないエージェントを生む。

保存先は Agent 365 の OneDrive/SharePoint MCP ではなく Microsoft Graph の
`/me/drive`（エージェント自身のドライブ）で、共有リンクは `scope: organization` に固定している。
匿名リンクは一度渡すと取り消せない。

```powershell
# 画像モデルの可用性は自己ホストと同じスクリプトで確認する
python scripts/provision_image_model.py --check
```

### 実測値（2026-09-20・`gpt-image-2` / eastus2）

| 論点 | 値 |
|---|---|
| エンドポイント | `https://<account>.services.ai.azure.com/openai/v1/images/generations`（**アカウント直下**。`/api/projects/<project>` の下には無い） |
| 必要なロール | エージェント インスタンスの ID に **`Foundry User` をアカウント スコープ**で別途付与する。既定の `Foundry User` は**プロジェクト スコープ**に付くので親であるアカウントには届かない。`Cognitive Services OpenAI User` をアカウント スコープに付けるだけでは**足りない**（`kind=AIServices` では 401 `Principal does not have access to API/Operation.` のまま） |
| 既定クォータ | 2 単位＝capacity 1 ＝ **1 リクエスト/分**。連続生成は 429 になる |
| 生成時間 | `quality: "low"` / 1024x1024 で約 16 秒 |
| データ量 | `output_format: "jpeg"` + `output_compression: 60` で約 220 KB |

Teams にインラインで返す場合は base64 の data URI を `Attachment.content_url` に入れる。
Teams が描画できるのはおおむね 1 MB までなので、PNG 既定ではなく JPEG に圧縮して送る。
OneDrive にも残したい要件がある場合だけ Graph 保存を足す。リンクだけを返す設計は、
チャットの流れで「今すぐ見たい」という一番多い使い方に一手増やしてしまう。

```python
await context.send_activity(
    Activity(
        type="message",
        attachments=[
            Attachment(
                content_type="image/jpeg",
                content_url=f"data:image/jpeg;base64,{base64.b64encode(data).decode()}",
                name=prompt[:60],
            )
        ],
    )
)
```

429 はツールの中で「1 分後に再試行してほしい」という**文面**に変換して返す。
HTTP エラーをそのまま返すと、モデルは同じターンで何度も呼び直してさらに詰まらせる。
