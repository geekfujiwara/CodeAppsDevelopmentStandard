# 文書抽出ライブラリとライセンス方針

## 結論

Anthropic の文書 Skills（`docx` / `pdf` / `pptx` / `xlsx`）は公式 README と
各 skill の `LICENSE.txt` で **Apache License 2.0** とされています。
Apache-2.0 に従えば商用利用、改変、再配布も可能ですが、再配布時には
ライセンス、帰属、変更表示、NOTICE 相当の保持が必要です。

一方、`anthropics/skills` リポジトリ全体を一括で Apache-2.0 と見なしては
いけません。公式 README は「many skills」、つまり skill ごとのライセンスを
確認する必要があると述べ、root の第三者通知には BSD / GPLv3 等も含まれます。
したがって、リポジトリ全体または video / その他 skill をまとめて同梱する場合は、
対象 skill と transitive dependency ごとに別途監査が必要です。

ただし、このリポジトリの `spec-builder` は Anthropic Skills のコード、
プロンプト、scripts、NOTICE を同梱・委譲しません。
ライセンス差分の追跡と顧客データの外部処理を避けるため、
文書変換はすべて以下のローカル parser で実装します。

## 採用する直接依存

| コンポーネント | 用途 | ライセンス | 根拠 |
|---|---|---|---|
| `openpyxl` | xlsx / VBAなしのxlsm のセル・数式・色・結合セル | MIT | PyPI の License / GitHub |
| `python-docx` | docx の段落・表 | MIT | upstream `LICENSE` / PyPI |
| `python-pptx` | pptx のスライド・shape・表・notes | MIT | upstream `LICENSE` / PyPI |
| `pdfplumber` | PDF のページ別テキスト・表 | MIT | upstream `LICENSE.txt` / PyPI |
| `Beautiful Soup 4` | HTML の本文抽出 | MIT | PyPI metadata / upstream |
| `Pillow` | 画像デコード | MIT-CMU / PIL Software License | PyPI metadata / upstream |
| `pytesseract` | Tesseract Python wrapper | Apache-2.0 | PyPI metadata / upstream |
| `defusedxml` | XML 読み取り防御 | PSF License 2.0 | PyPI metadata / upstream |

すべてローカルの Python process で実行し、入力ファイルを外部 API、LLM、
クラウド OCR、Skills マーケットプレースへ送信しません。

## システム依存

### Tesseract OCR

- ライセンス: Apache-2.0
- 用途: 画像入力と明示指定した Office 埋め込み画像
- 配布方針: バイナリ・traineddata はこのリポジトリへ同梱しない
- 利用者側: 必要言語の traineddata を含めてローカルへ導入する

Tesseract がない場合、画像抽出は placeholder を作らず、明示的な
`DocumentExtractionError` で失敗させます。

### LibreOffice

- 用途: `--enable-legacy-office` を指定した `.doc` / `.ppt` / `.xls` の
  `.docx` / `.pptx` / `.xlsx` 一時変換
- 配布方針: バイナリを同梱・再配布しない
- 既定: 無効。利用者が別途導入し、明示的に有効化した場合だけ使う

LibreOffice を製品へ同梱する場合は、その時点の正確な配布物とライセンス表記を
別途レビューします。現在の skill は外部コマンドを起動するだけです。

## 使用しない候補

### Anthropic Skills

公式に Apache-2.0 と明記された文書 Skills でもあり、法的に使用不能という
結論ではありません。今回採用しない理由は、次の運用上のリスクです。

- skill フォルダー単位のライセンス・変更履歴を継続管理する必要がある
- scripts / prompts / dependencies を公開標準へ取り込む際の NOTICE 管理が増える
- 本標準から別サービスやエージェントへ処理を委譲するように見えやすい
- 顧客資料を外部エージェントへ渡す構成へ誤設定できる

### MarkItDown

Microsoft MarkItDown 自体は MIT で、候補として問題ありません。
しかし、今回必要な Evidence 粒度（Excel セル、Word 段落、PPT スライド、
PDF ページ）を確実に制御するため、直接 parser を採用します。

## 依存更新時のゲート

依存パッケージや変換経路を追加するときは、次を確認してから採用します。

1. PyPI / upstream の公式ライセンスを確認する
2. SPDX が不明、独自条項、copyleft、再配布義務が曖昧なら採用しない
3. optional dependency を含む実際の install target を確認する
4. source だけでなく transitive dependency も確認する
5. バイナリを同梱する場合は第三者通知・ソース提供義務を別途レビューする
6. 依存先へ入力を送る API / telemetry / cloud OCR の有無を確認する

## 参考となる一次情報

- [anthropics/skills README](https://github.com/anthropics/skills)
- [Anthropic docx LICENSE.txt](https://github.com/anthropics/skills/blob/main/skills/docx/LICENSE.txt)
- [Anthropic pdf LICENSE.txt](https://github.com/anthropics/skills/blob/main/skills/pdf/LICENSE.txt)
- [Anthropic pptx LICENSE.txt](https://github.com/anthropics/skills/blob/main/skills/pptx/LICENSE.txt)
- [Anthropic xlsx LICENSE.txt](https://github.com/anthropics/skills/blob/main/skills/xlsx/LICENSE.txt)
- [Microsoft MarkItDown LICENSE](https://github.com/microsoft/markitdown/blob/main/LICENSE)
- [openpyxl PyPI metadata](https://pypi.org/project/openpyxl/)
- [python-docx LICENSE](https://github.com/python-openxml/python-docx/blob/master/LICENSE)
- [python-pptx LICENSE](https://github.com/scanny/python-pptx/blob/master/LICENSE)
- [pdfplumber LICENSE](https://github.com/jsvine/pdfplumber/blob/stable/LICENSE.txt)
- [Beautiful Soup 4 PyPI metadata](https://pypi.org/project/beautifulsoup4/)
- [Pillow LICENSE](https://github.com/python-pillow/Pillow/blob/main/LICENSE)
- [pytesseract LICENSE](https://github.com/madmaze/pytesseract/blob/master/LICENSE)
- [defusedxml LICENSE](https://github.com/tiran/defusedxml/blob/main/LICENSE)
- [Tesseract OCR LICENSE](https://github.com/tesseract-ocr/tesseract/blob/main/LICENSE)
