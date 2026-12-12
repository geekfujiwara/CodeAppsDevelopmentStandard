# SharePoint online artifact library

Code App の bundle へ Office / PDF 本体を入れず、SharePoint の online URL を開く。
bundle に入れるのは軽量 WebP preview、file-kind icon、run provenance、URL manifest だけ。

## 1. 画面契約

- 1 カード = preview + file-kind icon + ファイル名 + 説明 + online URL
- `download` 属性を付けない
- `target="_blank"` と `rel="noopener noreferrer"` を使う
- URL が無い場合は明示的に disabled / 未設定とし、ローカル path へ黙って落とさない
- 長い日本語ファイル名は折り返し、カード幅は `min-w-0` で拘束する
- active run と artifact run が違う場合、historical と明示する

## 2. 発行前後

Office 生成は 1 つの results set から行い、run ID、run state、source hash、
generatedAt を artifact manifest へ保存する。
SharePoint へ発行後は item name / size / webUrl / modifiedAt を read-back し、
download した content から source hash と候補数・合計を semantic に再確認する。

Office service が binary を正規化して local SHA-256 と一致しない場合があるため、
binary 一致を唯一の検査にしない。JSON / HTML は byte hash、Office は source hash・
計算値・slide / notes / workbook cell の semantic read-back を合格条件にする。

## 3. run 別フォルダ

新しい run の成果物は既存historical runを上書きしない。

```text
<document-library>/<feature>/FY<year>/
  historical default files
  Runs/<run-id>/
    <configured artifact count> generated artifacts
    sharepoint-artifacts.json
```

`run_id` が active run と一致し、回答が完了し、人手が生成を承認した場合だけ publish する。
回答未完了の run は blocked の状態を証跡にし、成功扱いにしない。

## 4. E2E

- manifestで宣言した全previewのaltとURLが存在
- file kind が Excel / PowerPoint / HTML / JSON と一致
- `a[download]` が 0
- manifestで宣言した全online linkがSharePoint host
- source hash が UI、manifest、artifact body、SharePoint read-back で一致
- active run 不一致時に historical badge が表示
- 390 / 768 / desktop / Player iframe で横 overflow と card clipping が 0
