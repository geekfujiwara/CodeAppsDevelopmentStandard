---
name: spec-builder
description: "Office 文書・PDF・画像・テキストをローカル parser だけで抽出し、冒頭Mermaidとcustomer journey中心の薄い spec/SPEC.md を作る。詳細テストは TEST-PLAN.md、可変な実装判断は BUILD-BACKLOG.md へ分離し、SPEC preview / OK 後に初回デプロイまで高速に進める。"
category: ai
argument-hint: "[省略可: /path/to/specs — 省略時は spec/input/ を使用]"
user-invocable: true
triggers:
  - "仕様書作成"
  - "仕様書変換"
  - "仕様書を markdown にしたい"
  - "PDF を markdown"
  - "PowerPoint を markdown"
  - "Excel を markdown"
  - "requirements markdown"
  - "spec/input"
  - "画像をOCR"
---

# 仕様書作成スキル（一次情報 → 実行可能な機能 SPEC）

入力資料は **外部 AI / クラウド OCR / Anthropic Skills へ送信しない**。
次の許可済みローカル parser を直接使用する。

| 入力 | ローカル抽出 | Evidence |
|---|---|---|
| xlsx / VBAなしのxlsm | `openpyxl` | `Sheet!A1` |
| docx | `python-docx` | `DOCX!paragraph-N` / `DOCX!table-N` |
| pptx | `python-pptx` | `PPTX!slide-N!shape-M` |
| PDF | `pdfplumber` | `PDF!page-N` |
| HTML | `beautifulsoup4` | `HTML!body` |
| PNG / JPG / TIFF 等 | `pytesseract` + ローカル Tesseract | `IMAGE!page-N` |
| Markdown / text | Python UTF-8 読取 | ファイル・行 |
| doc / ppt / xls | 明示許可時だけローカル LibreOffice → OOXML | 変換元 + OOXML Evidence |

Excel の数式・結合セル・塗りつぶしを保持し、AI の要約誤差を元資料証跡から切り分ける。
依存ライセンスの一次情報と採否は
[文書抽出ライブラリとライセンス方針](references/document-extraction-licenses.md) に記録する。

## 重厚化を避ける基本方針

`spec/SPEC.md` は実行順を決める詳細設計ではなく、利用者が30秒で理解できるナラティブ仕様にする。
同じ情報を5文書やスライスへ複製しない。

- 最初の成果物は「ユーザーが preview する SPEC」
- `SPEC.md` の冒頭にsubgraph付きMermaid図を置き、日本語ラベルを `<br/>` で折り返す
- Mermaidの直後に `Customer journey` を置き、登録→ダッシュボード→分析→レポート→提案→承認を物語として説明する
- レポート例は実ファイルへの相対リンクを置く。preview時に例がなければ、承認後の最初の生成物として追加する
- `SPEC.md` に `AC-*` / `T-*` / `E2E-*` / field table / API table / state table を置かない
- テスト項目は `spec/TEST-PLAN.md`、可変な実装詳細は `spec/BUILD-BACKLOG.md` へ分離する
- Cowork のデータ登録、データレビュー、データ分析、Render UI、HTML レポートを基本利用面として検討する
- KPI カード、バブルチャート優先付け、傾向分析を基本表示にし、不要なら `N/A` と理由を記録する
- Code Apps は内部業務 UI の既定候補。Foundry が必要ならアプリ内 Action Proposal Agent とする
- 詳細は「作って確認してから変更する」前提で、初回デプロイを遅らせない
- SPECで固定するのは利用者体験、主要な責務、candidate / final / approvalの境界、高リスク副作用
- 元資料にない値は `仮説` または `要確認` と分離する
- ユーザーが SPEC を明示的に `OK` / 承認するまで、fixture・`T-*` / `E2E-*`・実装・デプロイへ進まない
- 承認前にも入力整理・Evidence 抽出・既存テンプレート調査・SPEC の改善は進めてよい
- 既存 `spec/SPEC.md` は既定で保護し、`--overwrite-spec` を明示した場合だけ再生成する
- 旧5文書は `--legacy-docs` または `--docs` を明示した互換モードだけで生成する。既定出力ではない

詳しい契約は [AI 駆動開発の最小仕様・テスト標準](../standard/references/ai-driven-development.md)、
SPEC 雛形は [feature-spec-template.md](references/feature-spec-template.md) を参照する。

## フォルダ構造

```
spec/                          ← スキル専用ディレクトリ
├── SPEC.md                    # 冒頭Mermaid + customer journey。preview / OK
├── TEST-PLAN.md               # SPEC承認後: AC / T / E2E / fixture / evidence
├── BUILD-BACKLOG.md           # SPEC承認後: 可変なfield / API / state / UI / decision
├── input/                     # 一次資料。クイックスタートではルートの業務資料を安全に移動・整理
├── output/
│   └── staging/               # ファイル単位の中間 markdown と Evidence
├── eval/                      # SPEC 承認後に作る受入ケース・fixture
│   └── cases/
└── .cache/                    # システム内部用（ユーザーは触らない）
    └── conversion-checklist.json
```

## 最初の依頼を簡単にする

このスキルは **引数なしでも開始できる**。

- 既定入力: `spec/input/`
- 既定 staging 出力: `spec/output/staging/`
- 既定 SPEC 出力: `spec/SPEC.md`
- 既定 checklist: `spec/.cache/conversion-checklist.json`
- `--input` / `--staging` / `--spec` / `--checklist` を指定した場合はそのパスを優先する
- `--legacy-docs` または `--docs`（互換: `--output`）は旧5文書出力を明示した場合だけ使う
- `spec/input/` に変換対象が見つからない場合、`scripts/convert_documents.py` はワークスペース・フォルダ全体をスキャンし、変換候補になりうるファイルがないか確認する。候補が見つかった場合は一覧を提示するので、`spec/input/` へ移動するか `--input` で対象パスを指定する
- 通常は元資料をその場所で読み、`--input` で指定する。クイックスタートの継続が承認された場合は、
  下記の手順でルート直下の業務資料を `spec/input/` へ整理する。その他の移動・削除は利用者の明示依頼が必要。

### クイックスタートから呼ばれた場合

`standard/references/quickstart.md` の資料探索結果を引き継いで実行する。
`.github` に同梱された標準・サンプル、依存パッケージ、生成物、一時 clone、認証ファイルは業務資料ではない。
明示された依頼・ルート直下の業務資料から対象を確定し、必要な追加質問で停止せず `spec/input/` へ移動・整理する。
エージェントが対象を選び、`scripts/organize_input.py --workspace <workspace> --file "<document>"` で計画し、
同じ引数に `--apply` を付けて実行する。複数ファイルは `--file` を繰り返す。
全件を事前検証し、同名ファイル・symlink・ルート外の指定・運用文書（README / AGENTS / LICENSE 等）を拒否する。
内容を照合してから元の場所のファイルを移し、失敗時は原本を保持してエラーを報告する。移動先・元の場所を記録する。
サブフォルダーの資料は元の場所を `--input` で参照してよい。原本の内容と承認済み仕様は保護する。
変換後は単一 `spec/SPEC.md` の preview を作成し、architecture・テンプレートを提案する。
**ユーザーの明示的な SPEC 承認前に fixture / テスト / 実装 / デプロイは開始しない。**
承認後は受入テストを先に作成し、ローカル実装・フル構成・品質ゲート・開発環境へのデプロイ・実動作検証まで継続する。
業務資料から抽出した事実を推測で書き換えず、業界知識による補完は別の「仮説・推奨」として記録する。
資料なしなら空の変換結果で完了とせず、ワークスペース・リポジトリの目的から最適な案を選び仮説を明記して具体化し、
architecture の提案先行モードへ進む。白紙の業務ヒアリングは始めない。
既知事項や通常の実装判断で AskUserQuestion を繰り返さない。資料から分かることを自分で調べる。
本人の判断が不可欠な不足事項の質問は関連するものを一度にまとめ、回答待ちでも独立作業を続ける。

## 処理フロー

```
[spec/input/]
     │
     ├─ xlsx / xlsm ───────→ excel_io.py / openpyxl
     ├─ docx / pptx / PDF ─→ office_io.py / 許可済み parser
     ├─ 画像 (PNG/JPG 等) ──→ pytesseract + ローカル Tesseract
     ├─ HTML / text ───────→ beautifulsoup4 / UTF-8
     └─ doc / ppt / xls ───→ --enable-legacy-office 時だけ LibreOffice
                                        │
                                        ▼
                                              [spec/output/staging/]
                                                          │
                                                 (統合)
                                                          │
                                                   [spec/SPEC.md]
                                                       │
                                          ┌──────── USER PREVIEW / OK ────────┐
                                          │                                  │
                                修正して再 preview                       承認後
                                                                             ↓
                                              [spec/eval/cases/] + T-* / E2E-* + implementation
```

## 基本フロー

1. `scripts/convert_documents.py` で input 配下を走査する
   - `spec/input/` に変換対象がなければ、ワークスペース・フォルダ全体をスキャンして変換候補ファイルの有無を確認し、見つかった場合は一覧を提示する
2. 各ファイルの staging ファイルを `spec/output/staging/` に作成する
   - ファイル名は `元のファイル名.元の拡張子.MD`（例: `要件定義.docx.MD`）
3. 各文書はローカル parser で staging を作成する。外部委譲の pending manifest は作らない
4. 画像 OCR はローカル Tesseract、Office 埋め込み画像は `--ocr-embedded-images` 指定時だけ処理する
5. `spec/SPEC.md` に、冒頭Mermaid、customer journey、初回1経路、主要な責務・承認境界だけをまとめる
6. ユーザーへ単一 SPEC の preview を提示し、`OK / 承認` または修正点を待つ
7. 承認後だけ `spec/TEST-PLAN.md` を作り、最初の経路を `AC-*` / `T-*` / `E2E-*` へ分解する。
   可変な実装詳細は `spec/BUILD-BACKLOG.md` に登録し、`spec/eval/cases/` へfixture、実コードへテストを先に追加して失敗を確認する
8. 承認後のテスト・実装・predeploy・開発デプロイを行い、`SpecQualityReviewer` で独立レビューする
9. `spec/.cache/conversion-checklist.json` を更新する
   - 新規ファイルはチェックリストへ追加
   - `is_completed=false` または更新差分ありのファイルのみ再処理
   - 全件完了時は `spec/SPEC.md` の Status と preview / approval 履歴を更新する

## staging → single SPEC 統合フロー

staging の変換完了後、同じ内容を複数文書へ分割せず、`spec/SPEC.md` を更新する。

1. `spec/.cache/conversion-checklist.json` を読み、`is_completed=false` のファイルがないか確認する
2. `is_completed=false` が残っていれば、対象の staging ファイルを読んで内容を補完する
3. 全 staging を横断し、次を `spec/SPEC.md` へ統合する
   - 事実 / 仮説 / 推奨 / 要確認
   - 30秒で理解できるsubgraph Mermaid
   - 利用者、登録・管理・分析・提案・承認を説明するcustomer journey
   - Code Apps / Cowork / Dataverse と、必要な場合だけ application-embedded Foundry Action Proposal Agent
   - KPI / 優先度 / 傾向 / Render UI / HTML reportをjourneyから理解できる説明
   - AI / 確定処理 / 人手承認 / 外部副作用の分離
4. field / state / API / UI の詳細はSPECに増やさず、承認後に `BUILD-BACKLOG.md` へ移す
5. 既存の承認済み SPEC は保護し、差分を明示的に統合する
6. 推測で埋めず、情報不足は `要確認` として残す

旧5文書が明示的に要求された場合だけ `--legacy-docs` を使う。
その場合も利用者向けの正は `SPEC.md`、実行可能なテストは `TEST-PLAN.md`、可変詳細は `BUILD-BACKLOG.md` とする。

## ローカル OCR 方針

画像の出力先とファイル名は次に統一する。

- 出力先: `spec/output/staging/`
- ファイル名: `元のファイル名.元の拡張子.MD`
- OCR は `pytesseract` + ローカル Tesseract のみを使用する
- 既定言語は `jpn+eng`。`--ocr-lang` または `SPEC_BUILDER_OCR_LANG` で変更する
- multi-page TIFF / GIF はフレームごとに `IMAGE!page-N` としてOCRする
- OCR 言語や埋め込み画像設定を checklist の extraction config に保存し、変更時は staging を再生成する
- Tesseract 実行ファイルまたは言語データがなければ明示的に失敗し、placeholder を成功扱いしない
- Word / PowerPoint 内画像は `--ocr-embedded-images` の場合だけOCRし、指定なしは処理停止して保留を明示する

## Excel 直接抽出方針

xlsx / xlsm は `scripts/excel_io.py` で確定的に変換する。

- 値はセル値のまま出力し、Evidence は `シート名!セル座標`
- 数式は数式文字列として保持する
- 結合セルの先頭値を保持し、後続空セルは省略する
- 塗りつぶし色を保持し、現行 / AI 化シートの視覚差を root cause として追跡できるようにする
- `xl/vbaProject.bin` を含むマクロ付き workbook はセルだけを完了扱いせず、明示的に拒否する
- OOXML spreadsheet 変換の失敗は pending placeholder にせず、依存不足・破損・読取失敗として明示的に停止する

## Office / PDF 直接抽出方針

- docx: 段落・表を `python-docx` で文書順へ抽出
- pptx: スライドごとの shape・表・chart 系列・notes を `python-pptx` で抽出
- PDF: ページ単位のテキスト・表を `pdfplumber` で抽出
- HTML: script / style / noscript を除外し、`beautifulsoup4` で本文を抽出
- スキャンPDFにテキスト層がなければ成功扱いせず、ページ画像として明示的にOCR入力へ回す
- `.doc` / `.ppt` / `.xls` は既定で拒否する。明示的に `--enable-legacy-office` を付け、
  ローカル LibreOffice が利用可能な場合だけ一時 OOXML へ変換する。
  変換後の xls は `libreoffice+openpyxl` へ渡す
- 未対応の OLE / SmartArt / Web video / linked picture 等は省略せず、明示的に処理停止する

## 旧5文書 `spec/output/docs/` は互換モード

既存案件で移行済みの文書がある場合だけ、`--legacy-docs` または `--docs` を指定して利用する。
`--overwrite-doc-templates` は承認済み旧文書の再生成に明示的な場合だけ使う。
新規案件で作り始めない。旧文書と `spec/SPEC.md` / `TEST-PLAN.md` / `BUILD-BACKLOG.md` に差異がある場合は後者を正として更新する。

### index.md
- ドキュメント一覧（各 docs へのリンクと役割）
- 処理状況テーブル
- 開発利用フロー（番号付き手順）

### business-requirements.md
- 概要（対象業務・プロジェクト背景・スコープ）
- ステークホルダー / ロール（ロール・担当業務・関心事の表）
- ユーザーストーリー（As a…I want…so that…形式）
- 業務フロー
- 未確定事項 / 要確認事項（項目・確認先・期限・ステータスの表）
- 要件変更履歴（変更理由を必ず併記）

### functional-requirements.md
- 互換用の機能一覧。受入本文と状態は `TEST-PLAN.md`、実装詳細は `BUILD-BACKLOG.md` を参照し、重複管理しない
- `SPEC.md`、`TEST-PLAN.md`、`BUILD-BACKLOG.md` へのリンクだけを置く
- Dataverse テーブル候補（テーブル名・主な列・リレーション）
- UI 要件（Code Apps / Model-Driven Apps / Cowork プラグイン — 選定の確定は [architecture スキル](../architecture/SKILL.md) を優先）
- Power Automate の自動化要件
- Copilot Studio / AI Builder の利用余地（採用可否・v1/v2 判断は architecture スキルに従う）
- 外部連携
- 非機能要件（パフォーマンス・セキュリティ・可用性・スケーラビリティ・ユーザビリティ — test-requirements の非機能テストと区分を一致させる）
- 要件変更履歴（変更理由を必ず併記）

### design-requirements.md

> ★ 全体構成・コンポーネント選定・構築フェーズは [architecture スキル](../architecture/SKILL.md) を正とする。
> 本ドキュメントには architecture スキルの判断フロー・[設計アウトプットテンプレート](../architecture/references/design-patterns.md#2-設計アウトプットテンプレート)で確定した結果を転記する。

- Power Platform 全体構成案（architecture スキルのテンプレート準拠、Mermaid 構成図）
- コンポーネント設計（種別・役割・依存の表 — architecture スキルの「コンポーネント構成」表と整合させる）
- セキュリティ / 権限 / 監査（区分・内容・対応方針の表）
- 設計上のリスク（リスク・影響度・発生確率・対応方針の表）
- Phase 1 確認事項
- 実装タスク分解（タスク・依存・優先度・見積の表 — フェーズ順序は architecture スキルの「構築フェーズ」に沿う）
- 要件変更履歴（変更理由を必ず併記）

### test-requirements.md
- テスト戦略（テスト方針・環境・自動化範囲）
- テストシナリオ（`T-*`、`E2E-*`、fixture、実行コマンドを含む）
- 受け入れ条件（functional-requirements の機能 # を参照し確認方法を定義 — **条件本文の正は functional 側、二重管理しない**）
- 非機能テスト（区分・テスト内容・合格基準の表 — 区分は functional の非機能要件と一致させる）
- 要件変更履歴（変更理由を必ず併記）

## SPEC preview と実装へ渡す前の二段ゲート

### Gate A: preview

次を満たした `spec/SPEC.md` だけをユーザーへ提示する。

- [ ] 目的・対象・対象外と To-Be 業務フローがある
- [ ] SPEC冒頭にsubgraph付きMermaidがあり、日本語カードが `<br/>` で折り返される
- [ ] Mermaid直後のcustomer journeyで登録・確認・分析・提案・承認を物語として理解できる
- [ ] Code Apps / Cowork / Dataverse と必要な Foundry Action Proposal Agent の責務がある
- [ ] KPI カード、バブルチャート、傾向分析の採用または `N/A` 理由がある
- [ ] AI・確定処理・人間承認・禁止副作用の境界がある
- [ ] field / API / state / AC / T / E2E の詳細一覧がSPECへ入り込んでいない
- [ ] `Status: APPROVED` またはチャット上の明示的な `OK` がある

### Gate B: 承認後

SPEC 承認後、実装へ渡す前に次を固定する。

- [ ] 元資料の Evidence へ追跡できる
- [ ] `spec/TEST-PLAN.md` と `spec/BUILD-BACKLOG.md` を作成した
- [ ] 正常例と最低 1 件の異常例が fixture にある
- [ ] `AC-*` と `T-*` の対応がある
- [ ] AI・確定処理・人間承認の境界がある
- [ ] 外部送信・会計確定・支払い・権限変更等の禁止副作用をテストできる
- [ ] KPI カード、バブルチャート、傾向、表、HTML が同じ計算結果を参照する
- [ ] 受入テストを先に実行し、期待どおり失敗した記録がある
- [ ] 実装後に `SpecQualityReviewer` が SPEC・TEST-PLAN・BUILD-BACKLOGとdiffを独立レビューする

ゲートが不足している場合、全面要件ヒアリングへ戻さず、その経路に必要な不足だけを
質問または明示的な仮説として追加する。

## 実行例

```bash
cd .github/skills/spec-builder/scripts
python convert_documents.py
```

## 参照

- [変換ガイド](references/conversion-guide.md)
- [文書抽出ライブラリとライセンス方針](references/document-extraction-licenses.md)
- [AI 駆動開発標準](../standard/references/ai-driven-development.md)
- [機能 SPEC テンプレート](references/feature-spec-template.md)
- [TEST-PLAN テンプレート](references/test-plan-template.md)
- [BUILD-BACKLOG テンプレート](references/build-backlog-template.md)
- [受入ケーステンプレート](references/acceptance-case-template.json)
- [architecture スキル](../architecture/SKILL.md) — 全体構成・コンポーネント選定の正（design-requirements / UI・AI 連携要件はこちらを優先して参照）
