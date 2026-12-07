---
name: spec-builder
description: "Office ドキュメント・画像等の一次情報を、セル / ページ単位の根拠・1ページ機能SPEC・実行可能な受入テストへ変換する。xlsx は openpyxl で直接抽出し、既存の承認済み仕様を保護しながら最小スライスで開発へ渡す。"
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

PDF / PowerPoint / Word / legacy Excel などは **skills** で読み取り、
画像ファイル（PNG/JPG 等）は **agent-ocr** で OCR する。

**xlsx は外部 AI へ渡さず、`openpyxl` でセル座標付き Markdown へ直接抽出する。**
これは数式・結合セル・塗りつぶしの根拠を保持し、AI の要約誤差を受入条件から切り分けるためである。

## 重厚化を避ける基本方針

`business / functional / design / test` の 4 文書と index は、
案件全体を俯瞰する **ロールアップ文書**として使う。
実装は、機能ごとの 1〜3 ページ `SPEC.md` と実行可能テストを正にする。

- 小さい案件で 5 文書すべてへ同じ内容を重複して書かない
- 画面・内部クラス構造・後で変えられる技術詳細を先に固定しない
- 先に固定するのは入出力、業務ルール、失敗時挙動、外部副作用、人手承認、受入条件
- 元資料にない値は補完事実にせず、`仮説` または `要確認` と分離する
- 未決事項があっても、回答を要する外部操作だけを保留し、ローカル実装とテストは進める
- `spec/output/docs/` の既存承認内容は再変換で上書きしない。明示的な `--overwrite-doc-templates` の場合だけ再生成する

詳しい契約は [AI 駆動開発の最小仕様・テスト標準](../standard/references/ai-driven-development.md)、
SPEC 雛形は [feature-spec-template.md](references/feature-spec-template.md) を参照する。

## フォルダ構造

```
spec/                          ← スキル専用ディレクトリ
├── input/                     # 一次資料。クイックスタートではルートの業務資料を安全に移動・整理
├── output/                    # 全出力はここに入る（ユーザーが参照）
│   ├── staging/               # ファイル単位の中間 markdown
│   ├── docs/                  # 案件全体のロールアップ
│   │   ├── index.md
│   │   ├── business-requirements.md
│   │   ├── functional-requirements.md
│   │   ├── design-requirements.md
│   │   └── test-requirements.md
│   └── slices/                # 実装単位。1 スライスに 1 SPEC
│       └── S01-short-name/
│           └── SPEC.md
├── eval/                      # 受入ケース・golden / adversarial fixture
│   └── cases/
└── .cache/                    # システム内部用（ユーザーは触らない）
    ├── conversion-checklist.json
    ├── pending_ocr.json
    └── pending_skills.json
```

## 最初の依頼を簡単にする

このスキルは **引数なしでも開始できる**。

- 既定入力: `spec/input/`
- 既定 staging 出力: `spec/output/staging/`
- 既定 docs 出力: `spec/output/docs/`
- 既定 checklist: `spec/.cache/conversion-checklist.json`
- `--input` / `--staging` / `--docs`（互換: `--output`）/ `--checklist` を指定した場合はそのパスを優先する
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
変換・統合後は **architecture・テンプレート選定・開発環境へのフル構成デプロイ・実動作検証まで継続**する。
業務資料から抽出した事実を推測で書き換えず、業界知識による補完は別の「仮説・推奨」として記録する。
資料なしなら空の変換結果で完了とせず、ワークスペース・リポジトリの目的から最適な案を選び仮説を明記して具体化し、
architecture の提案先行モードへ進む。白紙の業務ヒアリングは始めない。
既知事項や通常の実装判断で AskUserQuestion を繰り返さない。資料から分かることを自分で調べる。
本人の判断が不可欠な不足事項の質問は関連するものを一度にまとめ、回答待ちでも独立作業を続ける。

## 処理フロー

```
[spec/input/]
     │
     ├─ xlsx ─────────────→ excel_io.py / openpyxl ───────────────┐
     ├─ 画像 (PNG/JPG 等) ──→ spec/.cache/pending_ocr.json    ──→ agent-ocr
     │                                                                  │
     └─ その他の文書 ──────→ spec/.cache/pending_skills.json ──→ anthropics/skills
                                                                        │
                                                          ┌─────────────┘
                                                          ▼
                                              [spec/output/staging/]
                                                          │
                                                 (統合)
                                                          │
                                              [spec/output/docs/]
                                         ├── index.md
                                         ├── business-requirements.md
                                         ├── functional-requirements.md
                                         ├── design-requirements.md
                                         └── test-requirements.md
```

## 基本フロー

1. `scripts/convert_documents.py` で input 配下を走査する
   - `spec/input/` に変換対象がなければ、ワークスペース・フォルダ全体をスキャンして変換候補ファイルの有無を確認し、見つかった場合は一覧を提示する
2. 各ファイルの staging ファイルを `spec/output/staging/` に作成する
   - ファイル名は `元のファイル名.元の拡張子.MD`（例: `要件定義.docx.MD`）
3. 画像ファイルは `spec/.cache/pending_ocr.json` に記録し、agent-ocr で後続処理する
4. 画像以外の文書は `spec/.cache/pending_skills.json` に記録し、skills で後続処理する
5. `spec/output/docs/` に既存の 5 つのロールアップ文書を作成する
   - `index.md`（ドキュメント一覧・開発利用フロー）
   - `business-requirements.md`
   - `functional-requirements.md`
   - `design-requirements.md`
   - `test-requirements.md`
6. 最初に実装する 1 スライスを選び、`spec/output/slices/Sxx-*/SPEC.md` を
   [1ページ雛形](references/feature-spec-template.md) で作る
7. 受入条件を `AC-*` に分解し、`spec/eval/cases/` へ fixture、
   実コードへ `T-*` のテストを先に追加して失敗を確認する
8. `spec/.cache/conversion-checklist.json` を更新する
   - 新規ファイルはチェックリストへ追加
   - `is_completed=false` または更新差分ありのファイルのみ再処理
   - 全件完了時は既存 `spec/output/docs/` を参照して開発を継続

## staging → docs 統合フロー

staging の変換完了後、以下の手順で docs を更新する。

1. `spec/.cache/conversion-checklist.json` を読み、`is_completed=false` のファイルがないか確認する
2. `is_completed=false` が残っていれば、対象の staging ファイルを読んで内容を補完する
3. 全 staging ファイルを横断し、各 docs の `要確認` を実際の要件に書き換える：
   - `business-requirements.md` → ステークホルダー・ユーザーストーリー・業務フロー
   - `functional-requirements.md` → 機能一覧(MoSCoW)・データモデル・非機能要件
   - `design-requirements.md` → 全体構成・コンポーネント・リスク・実装タスク分解（★全体構成・コンポーネント選定は [architecture スキル](../architecture/SKILL.md) の判断を正として転記する）
   - `test-requirements.md` → テストシナリオ・受け入れ条件（functional の機能一覧 # と対応。条件本文の正は functional 側）
4. `index.md` の処理状況テーブルも合わせて更新する
5. 既存 docs は保護し、差分を SPEC・受入条件へ明示的に統合する
6. 推測で埋めず、情報不足は `要確認` として残す

## agent-ocr 更新方針

画像の出力先とファイル名は新構成に合わせる。

- 出力先: `spec/output/staging/`
- ファイル名: `元のファイル名.元の拡張子.MD`
- OCR 抽出時は表を markdown table 化し、判読不能箇所は `[判読不可]` と明記する

`pending_ocr.json` の `staging_markdown_path` を使って、対象ファイルを更新する。
`pending_ocr.json` の `ocr_prompt_hint` を agent-ocr の抽出指示として利用する。

## Excel 直接抽出方針

xlsx は `scripts/excel_io.py` で確定的に変換する。

- 値はセル値のまま出力し、Evidence は `シート名!セル座標`
- 数式は数式文字列として保持する
- 結合セルの先頭値を保持し、後続空セルは省略する
- 塗りつぶし色を保持し、現行 / AI 化シートの視覚差を root cause として追跡できるようにする
- xlsx 変換の失敗は pending placeholder にせず、依存不足・破損・読取失敗として明示的に停止する

## anthropics/skills 更新方針

画像および xlsx 以外の文書は `pending_skills.json` を使って処理する。

- `source_path` の元ファイルを anthropics/skills で読み取り
- `context_hint` を参照してどの観点で内容を抽出するかを確認する
- 抽出 markdown を `staging_markdown_path` に反映
- 処理済み後、`docs` の 5 文書を更新

補足: anthropics/skills（Claude）は画像読解も可能だが、このスキルでは OCR の責務を agent-ocr に固定する。

## `spec/output/docs/` で整理する観点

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
- 機能一覧（MoSCoW 優先度・受け入れ条件の表 — **受け入れ条件の正はここ**）
- 各 Must / Should は対象の `SPEC.md` と `AC-*` へリンクする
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

## 実装へ渡す前のゲート

最初のスライスは、次を満たすまで専門スキルへ渡さない。

- [ ] 元資料の Evidence へ追跡できる
- [ ] 正常例と最低 1 件の異常例が fixture にある
- [ ] `AC-*` と `T-*` の対応がある
- [ ] AI・確定処理・人間承認の境界がある
- [ ] 外部送信・会計確定・支払い・権限変更等の禁止副作用をテストできる
- [ ] 受入テストを先に実行し、期待どおり失敗した記録がある
- [ ] 実装後に `SpecQualityReviewer` が SPEC と diff を独立レビューする

ゲートが不足している場合、全面要件ヒアリングへ戻さず、そのスライスに必要な不足だけを
質問または明示的な仮説として追加する。

## 実行例

```bash
cd .github/skills/spec-builder/scripts
python convert_documents.py
```

## 参照

- [変換ガイド](references/conversion-guide.md)
- [AI 駆動開発標準](../standard/references/ai-driven-development.md)
- [機能 SPEC テンプレート](references/feature-spec-template.md)
- [受入ケーステンプレート](references/acceptance-case-template.json)
- [architecture スキル](../architecture/SKILL.md) — 全体構成・コンポーネント選定の正（design-requirements / UI・AI 連携要件はこちらを優先して参照）
