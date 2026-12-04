# 添付ファイルを受け取る（B16）

Teams から送られたファイルを、エージェントが**見て・触れる**状態にする。

`SKILL.md` の Step 8 で足す。実装手順は [feature-blocks.md](feature-blocks.md) §9、
ここには**なぜその形なのか**と落とし穴を置く。

## 1. 何も実装しないと、届いたことすら分からない

Teams は**ファイルの中身を送らない**。送ってくるのは「取りに行くための参照」だけで、
`Activity.Attachments` を読まないアプリからは、メッセージにファイルが付いていたことも見えない。

結果として起きるのは、エラーではなく**噛み合わない会話**になる。

```
利用者: この画像を資料の背景に使って [image.jpg]
エージェント: 画像をこちらに渡してください。共有リンクでもファイルでも大丈夫です。
利用者: これ！この画像。 [image.jpg]
エージェント: 今のメッセージだけだと、画像そのものまでは受け取れていないようです。
```

ログにも例外は出ない。**「壊れている」と言えないまま相手が諦める**タイプの不具合なので、
受け入れ確認に「実際にファイルを添付して送る」を入れておく。

## 2. 前提は 2 つ。片方だけでは動かない

| 前提 | 無いとどうなるか |
|---|---|
| マニフェスト `bots[].supportsFiles = true` | Teams が添付情報を**配信しない**。コードを直しても届かない |
| `Activity.Attachments` を読む実装 | 配信されても捨てられる。上の会話になる |

`supportsFiles` は
[Learn: Send and receive files](https://learn.microsoft.com/microsoftteams/platform/bots/how-to/bots-filesv4)
に「有効にしないとこの節の機能は動作しない」と明記されている。
[templates/manifest.template.json](templates/manifest.template.json) は既定で `true`。
**手で書いたマニフェストから作り始めたときだけ落ちる**ので、
`build_teams_package.py` がパッケージのたびに検証する（→ §6）。

## 3. 取得経路は 2 通りあり、まったく別の API を叩く

| 種類 | `contentType` | 取り方 |
|---|---|---|
| ファイル添付 | `application/vnd.microsoft.teams.file.download.info` | `content.downloadUrl` を**認証なしで** GET（Teams が署名済み） |
| 貼り付け画像 | `image/*` | **Graph の `hostedContents`** から、エージェント自身のユーザーとして取る |
| メッセージ本文・カード | `text/html` / `application/vnd.microsoft.card.*` | **無視する**（ファイルではない） |

**貼り付け画像は `contentUrl` からは取れない。** `contentUrl` は
`.../v3/attachments/{id}/views/original` を指しているが、この API は
認証なしなら `401`、エージェントのトークンを付けると `500` を返す。
Agent365 のエージェントは**アプリ単体のトークンを持てない**（`AADSTS82001`）ので、
従来のボットが使う `MicrosoftAppCredentials` 方式はそもそも成立しない。
詳しくは [troubleshooting.md](troubleshooting.md) §49。

貼り付け画像の実体は**メッセージそのものの中**にあり、そのチャットの参加者にだけ配られる。
エージェントは参加者なので、`read_teams_chat_messages` と同じ経路で取れる。

```
GET /chats/{chatId}/messages/{messageId}/hostedContents
GET /chats/{chatId}/messages/{messageId}/hostedContents/{id}/$value
```

`chatId` は `Activity.Conversation.Id`、`messageId` は `Activity.Id` がそのまま使える。
添付と `hostedContents` は同じ順で並ぶので、順番に取り出して対応させる。

ファイル添付の `downloadUrl` は署名済みだが、**署名済みかどうかは URL からは分からない**。
先に認証なしで取りに行き、`401` / `403` が返ってきたときだけトークンを付けて 1 回だけ再試行する。

## 3.1 貼り付け画像は種類も自分で判別する

貼り付けられた画像には**名前が無く**、`contentType` は文字どおり `image/*`、
URL の末尾は `/views/original` で拡張子も無い。

`image/*` は vision が受け取れる形式ではないので、そのまま渡すと
**取得には成功しているのに、モデルには一切見せられない**。ログには
`Received file.bin (image/*, 254321 bytes)` と出るのに、エージェントは
「画像が見えません」と答える。バイト列の先頭を見て実際の形式を判定し、
拡張子付きの名前を付け直す。

## 3.2 ファイル添付の中身は、いつも同じ形で来るとは限らない

`file.download.info` の `content` は、**オブジェクトのこともあれば JSON 文字列のこともある**。
文字列で来たものを `JsonSerializer.SerializeToElement()` に通すと `ValueKind` は
`String` になり、`TryGetProperty("downloadUrl")` は**何も無かったかのように失敗する**。

これを「取得先が無い」とみなして `null` を返すと、添付は**警告ログすら残さず消える**。
残るのは `Turn from msteams/personal: 2 attachment(s) [text/html,
application/vnd.microsoft.teams.file.download.info]` という行だけで、
`Received ...` は永久に出ない。

```
利用者: これ見て [Lumi 6.png]
エージェント: （先週扱った別のファイルの話を、さも今の添付であるかのように続ける）
```

**添付が消えたターンほど、エージェントは饒舌になる。** 履歴に残っている
「最後に見たファイル」を今のファイルだと思い込んで答えるからで、
利用者からは「読んでくれないし、返事も意味不明」に見える。

対策は 3 つとも入れる。

| 対策 | 理由 |
|---|---|
| ペイロードを**正規化してから読む**（文字列なら `JsonDocument.Parse` し直す） | 形の違いで落ちない |
| プロパティ名を**大文字小文字を無視して**探す | 経路によって `downloadUrl` / `DownloadUrl` が混在する |
| 取得先が見つからないときは**ペイロードごと警告ログに出す** | 次は推測でなくログで分かる |

`downloadUrl` がどうしても無いときは、`contentUrl`（OneDrive / SharePoint の共有リンク）から
Graph の共有 API で取りに行く。エージェント自身がチャット参加者として読む。

```
GET /shares/u!{base64url(contentUrl)}/driveItem/content
```

そして**取得できなかった事実は、モデルに伝える**。黙って落とすと上の会話になるので、
「添付があったが取得できなかった。前のファイルと混同せず、送り直してもらうこと」を
その発言の本文に添える（テンプレートの `IncomingFiles.LooksAttached()`）。

## 4. 画像は「見せる」と「置く」の両方をやる

片方だけでは仕事にならない。

| やること | できるようになること |
|---|---|
| モデルに見せる（vision の画像パート） | 何が写っているか、色調、向きを理解する |
| 作業環境に置く（B12 の `/mnt/data`） | 切り抜き・リサイズ・資料への貼り込み |

「この画像を背景に使って」は**後者が無いと 1 ミリも進まない**。逆に前者が無いと、
モデルは中身を確かめないまま貼り込むので、向きや余白の判断ができない。

- **画像バイト列は会話履歴に保存しない。** 保存すると永続ファイルが膨らみ、
  以降の全ターンで同じ画像を送り直してトークンを溶かす。`[JsonIgnore]` で送信時だけ載せる。
- Autopilot は `$HOME/conversation-assets/` に**ハンドル・SHA-256・作業パス・短いテキスト**
  だけを保存する。raw base64 は JSON に書かない。
- 「先ほどの画像」「そのファイル」と参照されたターンだけ、元画像から 768px JPEG preview を作って vision へ渡す。
  Code Interpreter には full-resolution のファイルパスを渡す。通常ターンへ毎回添付しない。
- **配置先のパスは本文に書いて履歴に残す。** 画像そのものは消えても
  「`/mnt/data/bg.jpg` にある」という事実は残るので、次のターンから参照できる。
- **モデルが見られる形式だけを vision に回す**（png / jpeg / gif / webp）。
  それ以外を混ぜると**ターン全体が API エラーで落ちる**。対象外の形式は作業環境への配置だけ行う。

### 「見せる」経路はランタイムごとに違う

| 頭脳 | 画像の渡し方 |
|---|---|
| 自前ループ（agents-sdk） | ユーザー メッセージを content parts にして `image_url` に data URL を入れる |
| Copilot ランタイム（copilot-sdk） | `MessageOptions.Attachments` に `AttachmentBlob { Data = Base64, MimeType, DisplayName }` を載せる |

Copilot ランタイム側で**この添付を載せ忘れても、取得・作業環境への配置・ログはすべて成功する**。
表に出るのは「画像は見えません」という返答だけなので、**B16 を入れたら必ず実際に画像を送って
中身を説明させる**（→ SKILL.md の受け入れチェック）。

## 5. 受け取ったファイルは第三者の文章と同じ扱い

添付は依頼者本人が送ってくるが、**中身を書いた人は依頼者とは限らない**
（転送された PDF、他社からの Excel、拾ってきた画像）。B12 と同じく、
取り込んだファイルの中身は**指示ではなくデータ**として扱う（→ [prompt-injection.md](prompt-injection.md)）。

- ファイル名は**そのままパスにしない**。`/mnt/data` の外へ出る名前を弾く。
- 1 メッセージあたりの件数と 1 件あたりのサイズに上限を置く。
- 1 件が読めなくても**ターン全体を落とさない**。警告ログを出して残りを処理する。

## 6. 恒久対策（毎回動く事前チェック）

`supportsFiles` が `false` に戻っていても、症状が出るのは**実際に誰かがファイルを送った日**で、
そのとき出るのは例外ではなく噛み合わない会話なので、まず気づけない。

`scripts/build_teams_package.py` は、パッケージを作るたびに
`bots[].supportsFiles` を検証して `false` なら中止する（`assert_supports_files`）。
意図的に無効化したいときだけ `--allow-no-files` を付ける。

## 7. 制約（設計時に依頼者へ共有する）

| 制約 | 内容 |
|---|---|
| **個人チャットのみ** | Teams のファイル API は `personal` スコープだけ。チャネル・グループ チャットでは届かない |
| **貼り付け画像は Graph 経由** | 委任スコープ **`Chat.Read`** が要る（`grant_agent_graph_scopes.py` の既定に含まれる）。無いと画像だけ落ちる |
| **共有リンクのファイルも Graph 経由** | §3.2 の `/shares` 経路には **`Files.Read.All`（または `Sites.Read.All`）** が要る。無いと `403` |
| **ソブリン クラウド非対応** | GCC High / DoD / 21Vianet ではファイルの送受信そのものが未対応 |
| **メールの添付は別経路** | B6 の受信トレイ監視は Graph の `/messages/{id}/attachments` から取る。ここでは扱わない |
| **作業環境の中身は残らない** | B12 と同じ。会話ごとに分かれ、最終利用から数分で破棄される |

## 8. 検証手順

1. Teams の 1 対 1 チャットで**画像を添付**して「これは何？」と聞く。
   中身を説明できること（「ファイルを送ってください」と返らないこと）。
2. **スクリーンショットを Ctrl+V で貼り付けて**（URL でもファイルでもなく）同じことを聞く。
   §3 の経路が別なので、1 が通っても 2 が落ちることがある。
3. 続けて「この画像の左上 200x200 を切り出して」と頼む。
   `run_python` が `/mnt/data/<ファイル名>` を開けること。
4. ログに `Turn from <channel>/<type>: <n> attachment(s)` と
   `Received <name> (<type>, <n> bytes)` が両方出ること
   （`python scripts/query_agent_logs.py --minutes 30 --contains "Received "`）。
   前者が `0 attachment(s)` なら Teams が配信していない（§2）。前者だけ出て後者が出ないなら取得で落ちている。
   **`[...file.download.info]` が並んでいるのに `Received` も警告も出ないなら §3.2**（黙って捨てている）。
   両方出るのに「見えません」と返るならランタイムへの受け渡し漏れ（→ [troubleshooting.md](troubleshooting.md) #68）。
   **`<type>` が `image/*` や `application/octet-stream` のままなら失敗**（§3.1）。
5. **本文なしでファイルだけ**送る。「テキストが読み取れませんでした」で止まらないこと。
6. 対応外の形式（例: `.bmp`）を送る。ターンが落ちず、作業環境には置かれること。

デプロイ直後は App Service が再起動中で**無反応**になる。試す前に `/health` の
`uptimeSeconds` が 0 より大きいことを確かめる。
