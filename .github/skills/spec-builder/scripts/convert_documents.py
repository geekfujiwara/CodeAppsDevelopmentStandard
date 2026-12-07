"""spec-builder の入力を staging と単一の spec/SPEC.md へ変換する。"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from document_io import OOXML_SPREADSHEET_EXTENSIONS, SUPPORTED_EXTENSIONS, sha256_of
from excel_io import WorkbookExtractionError, extract_workbook_markdown
from office_io import DocumentExtractionError, extract_document_markdown

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except Exception:
    pass

PENDING_OCR_MARKER = "<!-- pending-ocr -->"
PENDING_SKILLS_MARKER = "<!-- pending-skills -->"
LOCAL_PROCESSORS = {
    "openpyxl",
    "python-docx",
    "python-pptx",
    "pdfplumber",
    "beautifulsoup4",
    "pytesseract",
    "inline-text-copy",
}


@dataclass
class ConversionResult:
    source_path: Path
    relative_path: Path
    staging_path: Path
    status: str
    message: str
    sha256: str


def find_repository_root(start_path: Path) -> Path:
    for candidate in (start_path, *start_path.parents):
        if (candidate / ".git").exists():
            return candidate

    raise RuntimeError("リポジトリルートを特定できませんでした。")


REPOSITORY_ROOT = find_repository_root(Path(__file__).resolve())
DEFAULT_SPEC_DIR = REPOSITORY_ROOT / "spec"
DEFAULT_INPUT_DIR = DEFAULT_SPEC_DIR / "input"
DEFAULT_STAGING_DIR = DEFAULT_SPEC_DIR / "output" / "staging"
DEFAULT_DOCS_DIR = DEFAULT_SPEC_DIR / "output" / "docs"
DEFAULT_SPEC_PATH = DEFAULT_SPEC_DIR / "SPEC.md"
DEFAULT_CACHE_DIR = DEFAULT_SPEC_DIR / ".cache"
DEFAULT_CHECKLIST_PATH = DEFAULT_CACHE_DIR / "conversion-checklist.json"




def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "input フォルダの文書を /spec/output/staging に元ファイル名.拡張子.MD で抽出し、"
            "プレビュー・承認用の単一 SPEC を /spec/SPEC.md に出力する"
        )
    )
    parser.add_argument(
        "--input",
        help=(
            "入力ファイルまたは入力フォルダのパス。"
            f" 省略時は `{DEFAULT_INPUT_DIR}` を使用"
        ),
    )
    parser.add_argument(
        "--spec",
        help=(
            "単一 SPEC の出力ファイル。"
            f" 省略時は `{DEFAULT_SPEC_PATH}`"
        ),
    )
    parser.add_argument(
        "--staging",
        help=(
            "staging 出力フォルダ。"
            f" 省略時は `{DEFAULT_STAGING_DIR}`"
        ),
    )
    parser.add_argument(
        "--docs",
        help=(
            "互換用の5文書ロールアップを出力するフォルダー。指定すると legacy docs mode を有効化する。"
            f" 省略時は `{DEFAULT_DOCS_DIR}`"
        ),
    )
    parser.add_argument(
        "--output",
        help="後方互換オプション（`--docs` と同義。legacy docs mode を有効化する）",
    )
    parser.add_argument(
        "--legacy-docs",
        action="store_true",
        help="旧5文書ロールアップも生成する（既定は単一 spec/SPEC.md のみ）",
    )
    parser.add_argument(
        "--ocr-lang",
        default=os.getenv("SPEC_BUILDER_OCR_LANG", "jpn+eng"),
        help="Tesseract の言語コード。既定: jpn+eng（SPEC_BUILDER_OCR_LANG で変更可）",
    )
    parser.add_argument(
        "--ocr-embedded-images",
        action="store_true",
        help="Word / PowerPoint 内の画像もローカル Tesseract OCR する",
    )
    parser.add_argument(
        "--enable-legacy-office",
        action="store_true",
        help="doc / ppt / xls をローカル LibreOffice で OOXML に一時変換する",
    )
    parser.add_argument(
        "--checklist",
        help=(
            "conversion チェックリスト JSON のパス。"
            f" 省略時は `{DEFAULT_CHECKLIST_PATH}`"
        ),
    )
    parser.add_argument(
        "--overwrite-spec",
        action="store_true",
        help="既存の spec/SPEC.md を明示的に再生成する",
    )
    parser.add_argument(
        "--overwrite-doc-templates",
        action="store_true",
        help=(
            "既存の docs テンプレートも再生成する。承認済み内容を上書きするため"
            " 明示した場合だけ使用する"
        ),
    )
    return parser.parse_args()



def resolve_input_path(input_arg: str | None) -> Path:
    if input_arg:
        return Path(input_arg).expanduser().resolve()

    DEFAULT_INPUT_DIR.mkdir(parents=True, exist_ok=True)
    return DEFAULT_INPUT_DIR



def resolve_output_path(path_arg: str | None, default_path: Path) -> Path:
    if path_arg:
        return Path(path_arg).expanduser().resolve()

    return default_path



def discover_files(
    input_path: Path, staging_dir: Path, docs_dir: Path, spec_path: Path
) -> list[Path]:
    if input_path.is_file():
        return [input_path] if input_path.suffix.lower() in SUPPORTED_EXTENSIONS else []

    output_paths = {staging_dir.resolve(), docs_dir.resolve(), spec_path.resolve()}
    files = [
        path
        for path in sorted(input_path.rglob("*"))
        if path.is_file()
        and path.suffix.lower() in SUPPORTED_EXTENSIONS
        and path.resolve() not in output_paths
        and all(output_path not in path.parents for output_path in output_paths)
    ]
    return files


WORKSPACE_SCAN_EXCLUDE_DIR_NAMES = {
    ".git",
    ".github",
    ".cache",
    "node_modules",
    "dist",
    "build",
    ".venv",
    "venv",
    "__pycache__",
}


def scan_workspace_for_candidates(
    workspace_root: Path,
    input_path: Path,
    staging_dir: Path,
    docs_dir: Path,
    spec_path: Path,
) -> list[Path]:
    """spec/input/ 以外も含め、ワークスペース全体から変換対象になりうるファイルを探す。"""

    input_resolved = input_path.resolve()
    exclude_paths = {
        input_resolved,
        staging_dir.resolve(),
        docs_dir.resolve(),
        spec_path.resolve(),
    }

    candidates: list[Path] = []
    for path in sorted(workspace_root.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if any(part in WORKSPACE_SCAN_EXCLUDE_DIR_NAMES for part in path.parts):
            continue
        if any(excluded == path or excluded in path.parents for excluded in exclude_paths):
            continue
        candidates.append(path)
    return candidates



def write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.rstrip() + "\n", encoding="utf-8")



def sanitize_path_fragment(value: str) -> str:
    normalized = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-._")
    return normalized or "document"



def staging_filename(source_path: Path) -> str:
    return f"{source_path.name}.MD"



def ensure_unique_staging_path(staging_dir: Path, source_path: Path, relative_path: Path) -> Path:
    filename = staging_filename(source_path)
    target = staging_dir / filename
    if not target.exists():
        return target

    suffix = sanitize_path_fragment("__".join(relative_path.parent.parts))
    return staging_dir / f"{source_path.name}.{suffix}.MD"



def read_text_like_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def read_json_list(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []

    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def is_staging_completed(staging_path: Path) -> bool:
    if not staging_path.exists():
        return False
    text = staging_path.read_text(encoding="utf-8")
    return PENDING_OCR_MARKER not in text and PENDING_SKILLS_MARKER not in text


def normalize_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return False


def extraction_config_for(extension: str, args: argparse.Namespace) -> dict[str, object]:
    config: dict[str, object] = {"schema": 1}
    if extension in {
        ".docx", ".pptx",
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff", ".tif",
    }:
        config["ocr_language"] = args.ocr_lang
        config["ocr_embedded_images"] = args.ocr_embedded_images
    if extension in {".doc", ".ppt", ".xls"}:
        config["legacy_office_enabled"] = args.enable_legacy_office
        config["ocr_language"] = args.ocr_lang
        config["ocr_embedded_images"] = args.ocr_embedded_images
    return config


def _build_file_table_rows(results: list[ConversionResult]) -> str:
    rows = []
    for item in results:
        note = item.message.replace("\n", " ")
        rows.append(
            f"| `{item.relative_path.as_posix()}` | `{item.staging_path.name}` | `{item.status}` | {note} |"
        )
    return "\n".join(rows)


def _file_table_header(batch_started_at: str, results: list[ConversionResult]) -> str:
    return (
        f"- Batch converted at: `{batch_started_at}`\n"
        f"- Files: {len(results)}\n"
        "\n"
        "| Source | Staging markdown | Status | Note |\n"
        "| --- | --- | --- | --- |\n"
        f"{_build_file_table_rows(results)}"
    )


def build_compact_spec_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    date_prefix = batch_started_at[:10]
    return f"""# プロジェクト仕様

- Status: `PREVIEW - USER APPROVAL REQUIRED`
- Generated: `{date_prefix}`
- Source of truth: `spec/SPEC.md`
- Approval gate: この SPEC をユーザーが preview し、明示的に承認するまで fixture・`T-*` / `E2E-*`・実装・デプロイへ進まない

## 1. 目的と完了時の利用者体験

この節は `spec/output/staging/` の Evidence、既存コード、依頼文から確定した事実だけで記入する。
利用者が最後に得る状態を一つに絞り、画面・レコード・レポート・外部操作の結果まで記す。

- **目的**: 要確認
- **利用者**: 要確認
- **完了状態**: 要確認
- **事実 / 仮説 / 推奨**: 各記述へラベルを付け、Evidence のない値を事実扱いしない

## 2. 入力資料と Evidence

{_file_table_header(batch_started_at, results)}

## 3. 対象・対象外

### 対象

- 要確認

### 対象外

- SPEC preview 前の fixture / テスト実装
- SPEC 承認前のアプリ・Agent・Dataverse・外部システムへの書き込み
- 本番公開・実データ移行・外部送信・請求・支払い・権限変更（別承認）

## 4. To-Be 業務フロー

```mermaid
flowchart LR
    INPUT["社内 / 社外の入力"]
    REGISTER["Cowork: データ登録候補"]
    REVIEW["担当者レビュー"]
    CANDIDATE["Dataverse: candidate"]
    ANALYZE["Cowork: データレビュー / 分析"]
    UI["Code Apps / Web: KPI・優先度・傾向"]
    REPORT["Render UI / 表 / HTML レポート"]
    APPROVE{{"利用者承認"}}
    FINAL["確定 adapter"]

    INPUT --> REGISTER --> CANDIDATE --> ANALYZE --> UI --> REPORT
    CANDIDATE --> REVIEW --> APPROVE
    APPROVE -->|承認| FINAL
    APPROVE -->|差戻し| REGISTER
```

実案件では上図を Evidence と依頼に合わせて差し替え、社外連携・会計・発注・支払い等の不可逆操作を別境界として明示する。

## 5. 標準アーキテクチャ

```mermaid
flowchart LR
    subgraph EXPERIENCE["利用接点"]
        APP["Code Apps<br>内部業務の既定 UI"]
        COWORK["Cowork<br>登録・レビュー・分析・Render UI・HTML"]
    end
    subgraph STATE["同じ業務状態"]
        DV["Dataverse<br>candidate / final / audit"]
    end
    subgraph OPTIONAL_AI["必要な場合だけ"]
        BROKER["App Service broker<br>JWT / schema / side-effect gate"]
        FOUNDRY["Foundry Prompt Agent<br>Action Proposal"]
    end
    subgraph EXTERNAL["承認後だけ"]
        ADAPTER["deterministic adapter"]
        SYSTEM["社内 / 社外システム"]
    end

    APP <--> DV
    COWORK <--> DV
    APP --> BROKER --> FOUNDRY
    FOUNDRY --> BROKER --> APP
    APP -->|利用者承認| ADAPTER --> DV
    ADAPTER -->|allowlisted action| SYSTEM
```

- 内部利用者の既定 UI は Code Apps とし、外部利用者・匿名公開・Power Platform 外の制約がある場合だけ Power Pages / Azure Static Web を比較する
- Cowork は標準 Microsoft Dataverse プラグインを第一候補とし、同じ candidate / final / audit を扱う
- Foundry はアプリ内で次の操作を提案する Action Proposal Agent として埋め込み、Agent 365 / Teams colleague と取り違えない
- 外部システムへの write は Foundry / Cowork の直接ツールにせず、allowlist 化した確定 adapter へ分離する

## 6. Cowork と分析の既定要件

| 領域 | 既定 | 承認境界 |
|---|---|---|
| データ登録 | Cowork は候補レコード・下書きを作る | 重要項目・外部影響は利用者確認後だけ確定 |
| データレビュー | Evidence、差分、欠落、不一致をレビュー表示する | AI 提案は candidate として保存 |
| データ分析 | 集計・比較・傾向・例外を同じ Dataverse データから分析する | 数値根拠と抽出条件を表示 |
| 結果表示 | KPI カード、バブルチャート、傾向グラフ、表 | Render UI 実表示失敗時は文字フォールバック |
| レポート | 保存・印刷・共有向けのスクリプトなし HTML | HTML 生成は外部共有の承認ではない |

明示的な理由なく次の3つを省略しない。

1. **KPI カード**: 主要件数・金額・期限・例外率など、利用者が次行動を判断する最小指標
2. **バブルチャート優先付け**: X/Y 軸とバブルサイズ・色の意味を明記し、例外 / 案件 / 取引先の優先順位を比較
3. **傾向分析**: 時系列、移動平均、前期比または計画差分を同じ結果データから表示

該当しない場合は `N/A` と理由、代替表示、データ不足条件を記す。グラフ・表・HTML の値は同じ計算結果から作る。

## 7. データ契約と状態

| Field / State | Required | Source | Validation | Storage |
|---|---:|---|---|---|
| 要確認 | 要確認 | 要確認 | 要確認 | candidate / final / audit |

- AI / Cowork が作る候補と、人が承認した確定値を別状態にする
- 同一入力・再実行は同じ候補 ID / 結果 ID を返す
- Evidence、input hash、承認者、時刻、結果を監査可能にする

## 8. 業務ルールと禁止副作用

| Rule | Expected behavior |
|---|---|
| RULE-01 | 要確認 |
| RULE-02 | Evidence がない値は補完事実にせず保留または `needs review` にする |
| RULE-03 | 承認前に外部送信・発注・計上・支払い・権限変更を実行しない |

## 9. プレビュー時の受入意図

ここでは利用者が承認する業務条件だけを記す。`T-*` / `E2E-*` / fixture ファイルは SPEC 承認後に作成する。

| AC (draft) | Scenario | Expected outcome |
|---|---|---|
| AC-01 | 正常入力 | 要確認 |
| AC-02 | 欠落・不一致 | 確定せずレビューへ送る |
| AC-03 | 承認前 | 禁止副作用が 0 件 |
| AC-04 | 同じ入力の再実行 | 重複せず同じ結果 ID |

## 10. 未決事項

進行を止める本人判断だけを記す。通常の実装判断・既存資料から解決できる値は質問票にしない。

| Decision | Why it blocks | Safe default / owner |
|---|---|---|
| 要確認 | 要確認 | 要確認 |

## 11. プレビュー / 承認ゲート

ユーザーはこの `spec/SPEC.md` だけをレビューする。

- [ ] 目的・対象・対象外が正しい
- [ ] To-Be フローと構成が正しい
- [ ] Cowork / Code Apps / Foundry の担当分離が正しい
- [ ] KPI カード・バブルチャート・傾向分析の採用または `N/A` 理由が正しい
- [ ] 承認境界と禁止副作用が正しい

明示的な「OK / 承認」を受けたら、同じ SPEC 内で次を固定し、`spec/eval/cases/` と `T-*` / `E2E-*` を生成して実装へ進む。
本番公開、実データ移行、外部共有、社外送信、権限変更は個別承認が必要であり、SPEC 承認だけで包括許可にならない。

## 12. 承認後の実行順

1. `AC-*` を確定し、fixture を先に作成する
2. `T-*` を先に失敗させる
3. 最小の縦切りを実装する
4. KPI・バブルチャート・傾向・表・HTML の同値性を検証する
5. Cowork / app / API / Dataverse / 外部副作用境界を E2E で検証する
6. predeploy / build / test / lint を通過後だけ開発環境へデプロイする
7. `SpecQualityReviewer` が `PASS / FAIL / UNVERIFIED` を残し、変更点を SPEC・fixture・実装へ反映する

## 13. 変更履歴

- {date_prefix}: 初回 SPEC preview を生成（理由: 単一文書で preview → approval → tests → deploy を開始するため）
"""


def build_business_requirements_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    date_prefix = batch_started_at[:10]
    return f"""# 業務要件

## 1. 変換対象ファイル

{_file_table_header(batch_started_at, results)}

## 2. 概要

- **対象業務 / 目的**: 要確認
- **プロジェクト背景**: 要確認
- **スコープ**: 要確認

## 3. ステークホルダー / ロール

| ロール | 担当業務 | 主な関心事 |
| --- | --- | --- |
| 要確認 | 要確認 | 要確認 |

## 4. ユーザーストーリー

<!-- staging の内容を根拠に As a [ロール], I want [機能], so that [価値]. 形式で記載 -->

- As a 要確認, I want 要確認, so that 要確認.

## 5. 業務フロー

<!-- staging の業務フロー図・手順を転記・整理する -->

要確認

## 6. 未確定事項 / 要確認事項

| # | 項目 | 確認先 | 期限 | ステータス |
| --- | --- | --- | --- | --- |
| 1 | 要確認 | 要確認 | 要確認 | open |

## 7. 備考

- `spec/output/staging/` の markdown を根拠に整理すること
- 情報不足は推測せず `要確認` として残すこと

## 8. 要件変更履歴

- 記載ルール: 変更内容と理由を必ず併記する（例: `{date_prefix}: xxx を変更（理由: xxx）`）
"""


def build_functional_requirements_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    date_prefix = batch_started_at[:10]
    return f"""# 機能要件

## 1. 変換対象ファイル

{_file_table_header(batch_started_at, results)}

## 2. 機能一覧

<!-- Must / Should / Could / Won't で優先度を記載 (MoSCoW) -->

| # | 機能名 | 優先度 (MoSCoW) | 概要 | 受け入れ条件 |
| --- | --- | --- | --- | --- |
| 1 | 要確認 | Must | 要確認 | 要確認 |

## 3. データモデル候補

### Dataverse テーブル候補

| テーブル名 | 主な列 | マスタ / リレーション | 備考 |
| --- | --- | --- | --- |
| 要確認 | 要確認 | 要確認 | 要確認 |

## 4. UI 要件

<!-- コンポーネント選定は architecture スキル（.github/skills/architecture/SKILL.md）の判断フローを優先する -->
<!-- ここでは要件の列挙にとどめ、選定の確定は architecture スキルで行う（Cowork プラグイン第一候補・Canvas Apps は常に対象外・外部ユーザー向けは Azure 既定） -->

### Code Apps / Model-Driven Apps

- 要確認

### Copilot Cowork プラグイン（データ入力の接点）

- 要確認

## 5. 自動化要件

### Power Automate フロー候補

- 要確認

## 6. AI / 連携要件

<!-- Copilot Studio の採用可否・v1/v2 の選択、AI Builder（AI プロンプト優先）は architecture スキルの判断フローに従う -->

### Copilot Studio / AI Builder

- 要確認

### 外部連携

- 要確認

## 7. 非機能要件

<!-- 区分は test-requirements.md の非機能テストと一致させる -->

| 区分 | 内容 | 指標 |
| --- | --- | --- |
| パフォーマンス | 要確認 | 要確認 |
| セキュリティ | 要確認 | 要確認 |
| 可用性 | 要確認 | 要確認 |
| スケーラビリティ | 要確認 | 要確認 |
| ユーザビリティ | 要確認 | 要確認 |

## 8. 備考

- `spec/output/staging/` の markdown を根拠に整理すること
- 情報不足は推測せず `要確認` として残すこと

## 9. 要件変更履歴

- 記載ルール: 変更内容と理由を必ず併記する（例: `{date_prefix}: xxx を変更（理由: xxx）`）
"""


def build_design_requirements_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    date_prefix = batch_started_at[:10]
    return f"""# 設計要件

<!-- 全体構成・コンポーネント選定・構築フェーズは architecture スキル（.github/skills/architecture/SKILL.md）を正とする -->
<!-- 本ドキュメントには architecture スキルの判断フロー・設計アウトプットテンプレートで確定した結果を転記する -->

## 1. 変換対象ファイル

{_file_table_header(batch_started_at, results)}

## 2. Power Platform 全体構成案

<!-- architecture スキルの設計アウトプットテンプレート（references/design-patterns.md §2）に従い、Mermaid 構成図（複数カラム形式の subgraph）で記載する -->

要確認

## 3. コンポーネント設計

<!-- architecture スキルの「コンポーネント構成」表と整合させる（Cowork プラグイン第一候補・Canvas Apps は常に対象外） -->

| コンポーネント | 種別 | 役割 | 依存 | 備考 |
| --- | --- | --- | --- | --- |
| 要確認 | 要確認 | 要確認 | 要確認 | 要確認 |

## 4. セキュリティ / 権限 / 監査

| 区分 | 内容 | 対応方針 |
| --- | --- | --- |
| 認証 / 認可 | 要確認 | 要確認 |
| データアクセス制御 | 要確認 | 要確認 |
| 監査ログ | 要確認 | 要確認 |

## 5. 設計上のリスク

| # | リスク | 影響度 | 発生確率 | 対応方針 |
| --- | --- | --- | --- | --- |
| 1 | 要確認 | 高/中/低 | 高/中/低 | 要確認 |

## 6. Phase 1 確認事項

- 要確認

## 7. 実装タスク分解

<!-- 開発着手前に確認・合意する粒度で記載。フェーズ順序は architecture スキルの「構築フェーズ」（Phase 2〜7）に沿って分解する -->

| # | タスク | 依存タスク | 優先度 | 見積 (h) | 担当 |
| --- | --- | --- | --- | --- | --- |
| 1 | 要確認 | なし | 高 | 要確認 | 要確認 |

## 8. 備考

- `spec/output/staging/` の markdown を根拠に整理すること
- 情報不足は推測せず `要確認` として残すこと

## 9. 要件変更履歴

- 記載ルール: 変更内容と理由を必ず併記する（例: `{date_prefix}: xxx を変更（理由: xxx）`）
"""


def build_test_requirements_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    date_prefix = batch_started_at[:10]
    return f"""# テスト要件

## 1. 変換対象ファイル

{_file_table_header(batch_started_at, results)}

## 2. テスト戦略

- **テスト方針**: 要確認
- **テスト環境**: 要確認
- **自動化範囲**: 要確認

## 3. テストシナリオ

<!-- functional-requirements.md の機能一覧と対応させて記載 -->

| # | シナリオ名 | 前提条件 | 操作手順 | 期待結果 | 優先度 |
| --- | --- | --- | --- | --- | --- |
| 1 | 要確認 | 要確認 | 要確認 | 要確認 | 高/中/低 |

## 4. 受け入れ条件

<!-- 受け入れ条件の正（Source of Truth）は functional-requirements.md の機能一覧。条件本文をここへ転記せず、機能 # を参照して確認方法のみを定義する -->

| # | 機能 #（functional 参照） | 機能名 | 確認方法 |
| --- | --- | --- | --- |
| 1 | 要確認 | 要確認 | 要確認 |

## 5. 非機能テスト

<!-- 区分は functional-requirements.md の非機能要件と一致させる -->

| 区分 | テスト内容 | 合格基準 |
| --- | --- | --- |
| パフォーマンス | 要確認 | 要確認 |
| セキュリティ | 要確認 | 要確認 |
| 可用性 | 要確認 | 要確認 |
| スケーラビリティ | 要確認 | 要確認 |
| ユーザビリティ | 要確認 | 要確認 |

## 6. 備考

- `spec/output/staging/` の markdown を根拠に整理すること
- 情報不足は推測せず `要確認` として残すこと

## 7. 要件変更履歴

- 記載ルール: 変更内容と理由を必ず併記する（例: `{date_prefix}: xxx を変更（理由: xxx）`）
"""


def build_index_doc(batch_started_at: str, results: list[ConversionResult]) -> str:
    completed = sum(1 for r in results if r.status in {"success", "already-completed"})
    pending = len(results) - completed
    date_prefix = batch_started_at[:10]
    return f"""# 要件定義書 インデックス

- Batch converted at: `{batch_started_at}`
- 変換ファイル数: {len(results)} ({completed} 完了 / {pending} 処理待ち)

## ドキュメント一覧

| ドキュメント | 説明 | 主な利用者 |
| --- | --- | --- |
| [業務要件](business-requirements.md) | 対象業務・ステークホルダー・ユーザーストーリー・業務フロー | PO / BA / 開発者 |
| [機能要件](functional-requirements.md) | 機能一覧(MoSCoW)・データモデル・非機能要件 | 開発者 / アーキテクト |
| [設計要件](design-requirements.md) | 全体構成・コンポーネント・リスク・実装タスク分解 | アーキテクト / 開発者 |
| [テスト要件](test-requirements.md) | テストシナリオ・受け入れ条件・非機能テスト | QA / 開発者 |

## 処理状況

{_file_table_header(batch_started_at, results)}

## 開発利用フロー

1. `spec/output/staging/` の変換完了を確認する（`conversion-checklist.json` で `is_completed=true`）
2. staging の内容を元に各 docs の `要確認` を実際の要件に更新する
3. 機能要件の MoSCoW 優先度を PO と合意する
4. 設計要件の実装タスク分解を確定させ、開発に着手する
5. テスト要件の受け入れ条件を機能要件と紐付ける
6. 変更が発生した場合は各 docs の **要件変更履歴** に記録する

## 備考

- 情報不足は推測せず `要確認` として残すこと
- `要確認` が残っているセクションは必ず PO / BA と確認すること
- {date_prefix} 現在の情報が反映されています
"""


def main() -> int:
    args = parse_args()
    input_path = resolve_input_path(args.input)
    output_staging = resolve_output_path(args.staging, DEFAULT_STAGING_DIR)
    spec_path = resolve_output_path(args.spec, DEFAULT_SPEC_PATH)
    docs_dir = resolve_output_path(args.docs or args.output, DEFAULT_DOCS_DIR)
    checklist_path = resolve_output_path(args.checklist, DEFAULT_CHECKLIST_PATH)
    cache_dir = checklist_path.parent
    legacy_docs_requested = bool(args.legacy_docs or args.docs or args.output)

    if not input_path.exists():
        raise SystemExit(
            "入力パスが存在しません:"
            f" {input_path}"
            f" 既定入力フォルダを使う場合は `{DEFAULT_INPUT_DIR}` にファイルを配置してください。"
        )

    files = discover_files(input_path, output_staging, docs_dir, spec_path)
    if not files:
        candidates = scan_workspace_for_candidates(
            REPOSITORY_ROOT, input_path, output_staging, docs_dir, spec_path
        )
        if candidates:
            candidate_list = "\n".join(
                f"  - {path.relative_to(REPOSITORY_ROOT)}" for path in candidates
            )
            raise SystemExit(
                f"`{input_path}` に変換対象ファイルが見つかりません。"
                " ワークスペース全体をスキャンしたところ、以下の変換候補ファイルが見つかりました。"
                f" `{DEFAULT_INPUT_DIR}` に移動するか `--input` で対象を指定してください。\n"
                f"{candidate_list}"
            )
        raise SystemExit(
            "変換対象ファイルが見つかりません（ワークスペース全体をスキャンしましたが候補もありませんでした）。"
            f" 対応拡張子: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    output_staging.mkdir(parents=True, exist_ok=True)
    if legacy_docs_requested:
        docs_dir.mkdir(parents=True, exist_ok=True)

    batch_started_at = datetime.now(timezone.utc).isoformat()
    print("📄  文書は許可済みのローカル parser だけで抽出します。外部 AI へ送信しません。")

    base_dir = input_path if input_path.is_dir() else input_path.parent
    results: list[ConversionResult] = []
    processed_count = 0

    existing_checklist = read_json_list(checklist_path)
    checklist_by_relative: dict[str, dict[str, object]] = {}
    for item in existing_checklist:
        relative = item.get("relative_path")
        if isinstance(relative, str) and relative:
            checklist_by_relative[relative] = item
    updated_checklist: list[dict[str, object]] = []

    for source_path in files:
        relative_path = source_path.relative_to(base_dir)
        relative_key = relative_path.as_posix()
        sha256 = sha256_of(source_path)
        previous = checklist_by_relative.get(relative_key, {})
        previous_staging = previous.get("staging_markdown_path")
        if isinstance(previous_staging, str) and previous_staging:
            staging_path = Path(previous_staging)
        else:
            staging_path = ensure_unique_staging_path(output_staging, source_path, relative_path)
        ext = source_path.suffix.lower()
        extraction_config = extraction_config_for(ext, args)
        previous_sha256 = previous.get("source_sha256")
        previous_completed = normalize_bool(previous.get("is_completed"))
        previous_processor = previous.get("processor")
        actual_completed = previous_completed and is_staging_completed(staging_path)
        local_processor = (
            isinstance(previous_processor, str)
            and (
                previous_processor in LOCAL_PROCESSORS
                or previous_processor.startswith("libreoffice+")
            )
        )
        should_reprocess = (
            not actual_completed
            or previous_sha256 != sha256
            or not staging_path.exists()
            or not local_processor
            or previous.get("extraction_config") != extraction_config
        )

        processor = "unknown"
        status = "failed"
        message = "ローカル抽出に失敗"
        is_completed = False

        if not should_reprocess:
            status = "already-completed"
            message = "既存 staging を再利用"
            is_completed = True
            processor = str(previous_processor or "unknown")

            results.append(
                ConversionResult(
                    source_path=source_path,
                    relative_path=relative_path,
                    staging_path=staging_path,
                    status=status,
                    message=message,
                    sha256=sha256,
                )
            )
            updated_checklist.append({
                "source_path": str(source_path),
                "relative_path": relative_key,
                "staging_markdown_path": str(staging_path),
                "source_sha256": sha256,
                "processor": processor,
                "extraction_config": extraction_config,
                "is_completed": is_completed,
                "updated_at": batch_started_at,
            })
            print(f"✅ already-completed: {relative_key} -> {staging_path.name}")
            continue

        if ext in OOXML_SPREADSHEET_EXTENSIONS:
            try:
                workbook_markdown = extract_workbook_markdown(source_path)
            except WorkbookExtractionError as exc:
                raise SystemExit(
                    f"Excel 抽出に失敗しました: {relative_key}. {exc}"
                ) from exc
            write_text(staging_path, workbook_markdown)
            processor = "openpyxl"
            status = "success"
            message = "xlsx cells extracted with evidence coordinates"
            is_completed = True
            print(f"✅ extracted-spreadsheet: {relative_key} -> {staging_path.name}")
        elif ext in {".md", ".txt"}:
            try:
                text = read_text_like_file(source_path)
            except UnicodeDecodeError as exc:
                raise SystemExit(
                    f"UTF-8 以外のテキストはローカルで解釈できません: {relative_key}"
                ) from exc
            write_text(staging_path, text or "_抽出結果なし_")
            processor = "inline-text-copy"
            status = "success"
            message = "utf-8 text copied"
            is_completed = True
            print(f"✅ copied-text: {relative_key} -> {staging_path.name}")
        else:
            try:
                extraction = extract_document_markdown(
                    source_path,
                    ocr_language=args.ocr_lang,
                    ocr_embedded=args.ocr_embedded_images,
                    enable_legacy_office=args.enable_legacy_office,
                )
            except DocumentExtractionError as exc:
                raise SystemExit(
                    f"文書抽出に失敗しました: {relative_key}. {exc}"
                ) from exc
            write_text(staging_path, extraction.markdown)
            processor = extraction.processor
            status = "success"
            message = f"{processor} local extraction"
            is_completed = True
            print(f"✅ extracted-{processor}: {relative_key} -> {staging_path.name}")

        results.append(
            ConversionResult(
                source_path=source_path,
                relative_path=relative_path,
                staging_path=staging_path,
                status=status,
                message=message,
                sha256=sha256,
            )
        )
        updated_checklist.append({
            "source_path": str(source_path),
            "relative_path": relative_key,
            "staging_markdown_path": str(staging_path),
            "source_sha256": sha256,
            "processor": processor,
            "extraction_config": extraction_config,
            "is_completed": is_completed,
            "updated_at": batch_started_at,
        })
        processed_count += 1

    cache_dir.mkdir(parents=True, exist_ok=True)

    for obsolete_manifest in (
        cache_dir / "pending_ocr.json",
        cache_dir / "pending_skills.json",
    ):
        if obsolete_manifest.exists():
            obsolete_manifest.unlink()
            print(f"🧹 removed obsolete: {obsolete_manifest}")

    checklist_path.parent.mkdir(parents=True, exist_ok=True)
    write_text(
        checklist_path,
        json.dumps(
            sorted(updated_checklist, key=lambda item: str(item["relative_path"])),
            ensure_ascii=False,
            indent=2,
        ),
    )
    print(f"📝 wrote: {checklist_path}")

    if spec_path.exists() and not args.overwrite_spec:
        print(
            f"🔒 既存 SPEC を保護しました: {spec_path}. "
            "staging の差分を preview 内容へ明示的に統合してください。"
        )
    else:
        write_text(spec_path, build_compact_spec_doc(batch_started_at, results))
        print(f"📝 wrote: {spec_path}")

    preserved_docs: list[Path] = []
    if legacy_docs_requested:
        business_doc = docs_dir / "business-requirements.md"
        functional_doc = docs_dir / "functional-requirements.md"
        design_doc = docs_dir / "design-requirements.md"
        test_doc = docs_dir / "test-requirements.md"
        index_doc = docs_dir / "index.md"

        doc_builders = {
            business_doc: build_business_requirements_doc,
            functional_doc: build_functional_requirements_doc,
            design_doc: build_design_requirements_doc,
            test_doc: build_test_requirements_doc,
            index_doc: build_index_doc,
        }
        for path, builder in doc_builders.items():
            if path.exists() and not args.overwrite_doc_templates:
                preserved_docs.append(path)
                continue
            write_text(path, builder(batch_started_at, results))
            print(f"📝 wrote: {path}")

        if preserved_docs:
            print(
                "🔒 既存 docs を保護しました。staging の差分を仕様へ統合してください: "
                + ", ".join(path.name for path in preserved_docs)
            )
    if processed_count == 0 and not args.overwrite_doc_templates:
        print(f"✅ 未完了変換はありません。既存の `{spec_path}` を preview してください。")

    print(f"📁 staging: {output_staging}")
    print(f"📄 spec preview: {spec_path}")
    if legacy_docs_requested:
        print(f"📁 legacy docs: {docs_dir}")
    print(f"📋 checklist: {checklist_path}")
    print(
        "次のステップ: spec/SPEC.md をユーザー preview して明示的に承認してもらい、"
        "承認後に AC / fixture / T-* / E2E-* と実装を生成してください。"
    )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
