# 仕様書 markdown 変換ガイド（ローカル parser + Tesseract）

## 1. 何を作るか

このスキルの既定出力は単一の `spec/SPEC.md` へ集約する。

```
spec/
├── SPEC.md                    # 冒頭Mermaid + customer journey
├── TEST-PLAN.md               # 承認後: AC / T / E2E / fixture / evidence
├── BUILD-BACKLOG.md           # 承認後: 可変な実装詳細・変更履歴
├── input/                     # 変換元ドキュメントを置く
├── output/
│   └── staging/               # ファイル単位 markdown
├── eval/
│   └── cases/                 # SPEC 承認後の正常 / 異常 / 回帰 fixture
└── .cache/                    # システム内部用
    └── conversion-checklist.json
```

## 2. 推奨コマンド

まずリポジトリルートで preflight/bootstrap を実行する。

```bash
npm install
# または再実行時
npm run setup
```

### macOS / Linux

```bash
cd .github/skills/spec-builder/scripts
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python convert_documents.py
```

### Windows (PowerShell)

```powershell
cd .github\skills\spec-builder\scripts
powershell -ExecutionPolicy Bypass -File run_windows.ps1
```

## 3. 既定パス

- 入力: `<repo-root>/spec/input/`
- staging: `<repo-root>/spec/output/staging/`
- SPEC: `<repo-root>/spec/SPEC.md`
- checklist: `<repo-root>/spec/.cache/conversion-checklist.json`
- pending JSON: checklist と同じ `spec/.cache/` に自動配置

`spec/input/` に変換対象がない場合、`convert_documents.py` はワークスペース・フォルダ全体をスキャンし、変換候補になりうるファイル（対応拡張子）がないか確認する。見つかった場合は候補一覧を提示するので、`spec/input/` に移動するか `--input` で対象パスを指定する。
**「移動」は元ファイルの削除まで含む。** `spec/input/` へコピーした後、元の場所のファイルを残したままにしない（重複ファイルがワークスペースに残るのを防ぐため）。
オプション:

```bash
python convert_documents.py \
  --input /absolute/path/to/input \
  --staging /absolute/path/to/staging \
  --spec /absolute/path/to/spec/SPEC.md \
  --checklist /absolute/path/to/.cache/conversion-checklist.json
```

旧5文書が必要な移行案件だけ:

```bash
python convert_documents.py --legacy-docs
```

画像:

```bash
python convert_documents.py --input /path/to/images --ocr-lang jpn+eng
```

Office 埋め込み画像:

```bash
python convert_documents.py --ocr-embedded-images --ocr-lang jpn+eng
```

旧 Office 形式（既定では拒否）:

```bash
python convert_documents.py --enable-legacy-office
```

## 4. 出力ファイル命名

`staging` の各ファイルは次の命名に統一する。

- `元のファイル名.元の拡張子.MD`
- 例: `要件定義.docx.MD`, `画面設計.xlsx.MD`, `menu.png.MD`

同名衝突時は相対ディレクトリ由来のサフィックスを自動付与する。

xlsx / xlsm の staging は `excel_io.py` が直接生成し、Evidence を `シート名!セル座標` で残す。
塗りつぶし色と数式も取り込むため、現行 / AI 化シートの視覚差を後続の仕様判断へ追跡できる。
変換済み xlsx は `processor: openpyxl` / `is_completed: true` となる。

## 5. ローカル processor

- `openpyxl`: xlsx / VBAなしのxlsm
- `python-docx`: docx
- `python-pptx`: pptx
- `pdfplumber`: PDF
- `beautifulsoup4`: HTML
- `pytesseract`: 画像
- `inline-text-copy`: UTF-8 text / Markdown
- `libreoffice+...`: 明示許可した旧 Office 形式

外部 AI やクラウド OCR へ文書を送信する processor は使用しない。
旧 `pending_ocr.json` / `pending_skills.json` は読み込まず、
変換実行時に検出されれば削除する。

Evidence 単位:

- Excel: `Sheet!A1`
- Word: `DOCX!paragraph-N` / `DOCX!table-N`
- PowerPoint: `PPTX!slide-N!shape-M`
- PDF: `PDF!page-N`
- Image: `IMAGE!page-N`
- HTML: `HTML!body`

## 6. single SPEC の構成

`spec/SPEC.md` は preview 時点で次を持つ。

Status の既定は `PREVIEW - USER APPROVAL REQUIRED` とする。

1. **冒頭Mermaid**: subgraph付き、利用者・Cowork・Code Apps・Foundry・shared state・承認後adapter
2. **日本語折返し**: カード文字は `<br/>` で明示的に折り返す
3. **Customer journey**: Cowork登録→Code Apps確認→分析→HTML report→Foundry提案→人手承認をナラティブで説明
4. **最初の1経路**: 初回デプロイで動く業務と完了時の利用者状態
5. **変えない境界**: candidate / final / approval、外部副作用、権限の分離
6. **Evidence**: sourceとstaging
7. **Preview decision**: 短いチェックリスト

Mermaidの形は少なくとも次を含む。

```mermaid
flowchart LR
    subgraph INPUT["入力<br/>社内・社外"]
        SOURCE["文書・業務データ"]
    end
```

SPEC preview / ユーザーの明示的な `OK` 前に fixture・`T-*` / `E2E-*`・実装・デプロイを作らない。
承認後は `TEST-PLAN.md` へAC・T・E2E・fixtureを置き、`BUILD-BACKLOG.md` へ可変詳細を書く。
SPECへテスト一覧やfield / API / state tableを追記しない。

## 7. 旧 docs の構成（`--legacy-docs` の互換用途）

### index.md
- ドキュメント一覧（各 docs へのリンク・役割・主な利用者）
- 処理状況テーブル
- 開発利用フロー（番号付き手順）

### business-requirements.md
- 概要（対象業務・プロジェクト背景・スコープ）
- ステークホルダー / ロール（表）
- ユーザーストーリー（As a…I want…so that…形式）
- 業務フロー
- 未確定事項 / 要確認事項（表）
- 要件変更履歴（理由を併記）

### functional-requirements.md
- 機能一覧（MoSCoW 優先度・受け入れ条件の表 — 受け入れ条件の正はここ）
- Dataverse テーブル候補（表）
- UI 要件 / 自動化要件 / AI 連携要件（コンポーネント選定は `.github/skills/architecture/SKILL.md` の判断フローを優先。Cowork プラグイン第一候補・Canvas Apps は常に対象外・外部ユーザー向けは Azure 既定）
- 非機能要件（パフォーマンス・セキュリティ・可用性・スケーラビリティ・ユーザビリティの表 — test の非機能テストと区分を一致させる）
- 要件変更履歴（理由を併記）

### design-requirements.md

> ★ 全体構成・コンポーネント選定・構築フェーズは `.github/skills/architecture/SKILL.md` を正とし、
> architecture スキルの判断フロー・設計アウトプットテンプレート（`references/design-patterns.md` §2）で確定した結果を転記する。

- Power Platform 全体構成案（architecture スキルのテンプレート準拠、Mermaid 構成図）
- コンポーネント設計（表 — architecture スキルの「コンポーネント構成」表と整合させる）
- セキュリティ / 権限 / 監査（表）
- 設計上のリスク（影響度・発生確率・対応方針の表）
- Phase 1 確認事項
- 実装タスク分解（タスク・依存・優先度・見積の表 — フェーズ順序は architecture スキルの「構築フェーズ」に沿う）
- 要件変更履歴（理由を併記）

### test-requirements.md
- テスト戦略
- テストシナリオ（前提条件・操作手順・期待結果・優先度の表）
- 受け入れ条件（functional の機能 # を参照し確認方法を定義 — 条件本文の正は functional 側、二重管理しない）
- 非機能テスト（合格基準の表 — 区分は functional の非機能要件と一致させる）
- 要件変更履歴（理由を併記）

## 8. conversion-checklist の運用

- 新規ファイルが `spec/input/` に増えたらチェックリストへ追加
- `is_completed=false` のファイルは再処理対象
- 既存ファイルでも `source_sha256` が変わったら再処理対象
- 全件完了時は `spec/SPEC.md` を preview し、ユーザー承認後に開発を進める

## 9. 処理ルール

- 画像は必ずローカル Tesseract。実行ファイル・言語データがなければ失敗する
- xlsx / xlsm は openpyxl で直接抽出し、pending を作らない
- VBA project を含む workbook はセルだけの抽出で完了扱いしない
- docx / pptx / PDF / HTML は許可済みのローカル parser で直接抽出する
- PPT chart の category / series / value を表へ抽出する
- multi-page TIFF / GIF はページごとにOCRし、OCR設定変更時はキャッシュを再生成する
- PDF の一部ページだけが抽出できた場合は成功にせず、画像OCRへ回す
- 旧 Office 形式は `--enable-legacy-office` の場合だけローカル LibreOffice を使う
- 外部 API、クラウド OCR、Anthropic Skills へ資料を送らない
- 推測で埋めず、情報不足は `要確認`
- OCR / parser の失敗を placeholder や成功へ変換しない
- 既存 SPEC は既定で保護する。明示的に再生成する場合だけ `--overwrite-spec` を使う
- 旧 docs は `--legacy-docs` 指定時だけ生成し、既存内容は `--overwrite-doc-templates` なしで保護する

ライセンスと採否は
[文書抽出ライブラリとライセンス方針](document-extraction-licenses.md) を参照する。

## 10. staging → SPEC preview 後の開発フロー

staging が全件完了したら、以下の流れで開発に入る。

1. **SPEC preview**: `spec/SPEC.md` に冒頭Mermaid、customer journey、初回1経路、承認境界をまとめる
2. **ユーザー承認**: 明示的な `OK / 承認` を待つ。修正なら SPEC だけを更新して再 preview する
3. **作業文書**: 承認後に `TEST-PLAN.md` と `BUILD-BACKLOG.md` を作る
4. **受入設計**: `TEST-PLAN.md` に `AC-*`・`T-*`・`E2E-*`・fixtureを作る
5. **テスト先行**: 最小縦切りの実装前に期待どおり失敗する
6. **実装 / E2E**: 入力→candidate→レビュー→分析 UI→human approval→final adapter を通す
7. **レビュー / デプロイ**: predeploy と `SpecQualityReviewer` 後だけ開発環境へデプロイする
8. **変更管理**: 実装で変わった詳細と理由は `BUILD-BACKLOG.md` に記録する

## 11. 最初の実装経路を TEST-PLAN で定義する

全体文書を重厚に完成させてから開発に入らない。
SPEC 承認後、最初の1経路の受入ケースを `TEST-PLAN.md` と `spec/eval/cases/` に置き、実装前に失敗させる。
別ファイルの機能 SPEC は作らず、SPECはナラティブのまま保つ。

- `AC-*` と `T-*` を対応付ける
- 正常、必須欠落、不一致、再実行、権限、障害を fixture 化する
- AI、確定的検証、人手承認の境界を記す
- 会計確定、外部送信、支払い等の承認前禁止副作用をテストで表す
- `SpecQualityReviewer` が SPEC・diff・証跡を独立レビューする

雛形:

- [feature-spec-template.md](feature-spec-template.md)
- [test-plan-template.md](test-plan-template.md)
- [build-backlog-template.md](build-backlog-template.md)
- [acceptance-case-template.json](acceptance-case-template.json)
- [AI 駆動開発標準](../../standard/references/ai-driven-development.md)

## 12. 備考

`convert_documents.py` は `spec/output/staging/`・`spec/SPEC.md` の preview 土台作成と
`spec/.cache/conversion-checklist.json` の更新を担当する。
現在の抽出は同期的に完了し、pending manifest は作らない。
`spec/SPEC.md` は抽出 Evidence から明示的に更新する。
