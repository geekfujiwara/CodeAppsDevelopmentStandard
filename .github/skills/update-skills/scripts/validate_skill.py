"""スキル構成と秘匿情報を検証する汎用バリデーター。

検証項目:
  1. SKILL.md が存在し、frontmatter の name がフォルダ名と一致する（kebab-case）。
  2. frontmatter に description / category / triggers がある。
  3. Step 見出し（## / ### Step N）が整数で連番になっている（飛び・重複なし）。
  4. references/ と scripts/ の有無（無ければ警告）。
  5. 秘匿情報スキャン（実 GUID / *.crm*.dynamics.com / 実メール / クライアントシークレット様）。
  6. templates/<name>/scaffold.json があれば、使っている ${VAR} が宣言されているか。
     テンプレート固有の `.env.example` は templates/<name>/references/ を優先する。
  7. 開発デプロイを扱う主要スキルの費用契約（予算未確定を開始条件にしない）があるか。

依存なし（標準ライブラリのみ）。どのリポジトリでも動く。

使い方:
  python validate_skill.py <skill-dir>      # 単一スキルを検証
  python validate_skill.py --all            # SKILLS_DIR 配下を一括検証
  python validate_skill.py --all --skills-dir .github/skills

終了コード: 問題（error）が1件以上なら 1、それ以外は 0。warning は 0 のまま。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# Windows の既定コンソール（cp932 等）でも絵文字・日本語を出力できるようにする
try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass

# 出力先が UTF-8 でない場合は ASCII マーカーにフォールバックする
_UTF8_OUT = (getattr(sys.stdout, "encoding", "") or "").lower().startswith("utf")
MARK_NG = "\u274c" if _UTF8_OUT else "[NG]"
MARK_WARN = "\u26a0\ufe0f " if _UTF8_OUT else "[WARN]"
MARK_OK = "\u2705" if _UTF8_OUT else "[OK]"

# --- 設定（環境変数 .env で上書き可能） ---------------------------------------

DEFAULT_SKILLS_DIR = ".github/skills"

# 誤検出を避けるための許可リスト（公式の well-known なシステム GUID 等）
ALLOWLIST = {
    "00000007-0000-0000-c000-000000000000",  # Dynamics CRM first-party app
    "00000003-0000-0000-c000-000000000000",  # Microsoft Graph
    "00000002-0000-0000-c000-000000000000",  # Azure AD Graph
    "a4c5bee6-25ff-4bb5-b926-b7eb8062ae7a",  # Dynamics CRM mcp.tools 委任スコープ ID（固定）
    "ab3be6b7-f5df-413d-ac2d-abf1e3fd9c0b",  # Enterprise Token Store アプリ ID（固定）
    "6ab48b67-cd74-4ad4-81af-5932984589be",  # Cowork/Token Store 関連の well-known ID（固定）
    "96ff4394-9197-43aa-b393-6a41652e21f8",  # Power Virtual Agents Service 第一者アプリ ID（固定）
    "37f7f235-527c-4136-accd-4a02d197296e",  # Microsoft Graph openid 委任スコープ ID（固定）
    "14dad69e-099b-42c9-810b-d002981feec1",  # Microsoft Graph profile 委任スコープ ID（固定）
    "78ce3f0f-a1ce-49c2-8cde-64b5c0896db4",  # Dynamics CRM user_impersonation 委任スコープ ID（固定）
    "fe053c5f-3692-4f14-aef2-ee34fc081cae",  # Power Apps Wrap UI が要求する第一者 resource app ID（固定）
    "6c3012bf-22c1-4bb5-959b-dff738314144",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "e1fe6dd8-ba31-4d61-89e7-88639da4683d",  # Microsoft Graph User.Read 委任スコープ ID（固定）
    "475226c6-020e-4fb2-8a90-7a972cbfc1d4",  # Power Apps Wrap UI が要求する第一者 resource app ID（固定）
    "0eb56b90-a7b5-43b5-9402-8137a8083e90",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "00000009-0000-0000-c000-000000000000",  # Power BI Service 第一者 app ID（固定）
    "2448370f-f988-42cd-909c-6528efd67c1a",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "8578e004-a5c6-46e7-913e-12f58912df43",  # Power Apps Wrap UI が要求する第一者 resource app ID（固定）
    "5991ee89-0511-4700-b3be-d42ef2e7d61d",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "5322d31f-39c1-4756-9c92-ae069c366b70",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "41e78a9d-569c-4929-ad5e-5ab23eeb83f4",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "d0ac573f-48ce-4693-88c1-8fa719eb8b45",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "5d973cb3-b843-4baf-bc35-646ccb9181ce",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "f0d8fd94-fdad-465b-b174-c37a1470196b",  # Power Apps Wrap UI が要求する委任スコープ ID（固定）
    "b7e6dc6d-f1e8-4753-8033-0f276bb0955b",  # Azure 組み込みロール Storage Blob Data Owner のロール定義 ID（固定）
    "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d",  # Azure Databricks 第一者 resource app ID（全テナント共通）
    "a97b65f3-24c7-4388-baec-2e87135dc908",  # Azure 組み込みロール Cognitive Services User のロール定義 ID（固定）
    "7f951dda-4ed3-4680-a7ca-43fe172d538d",  # Azure built-in AcrPull
    "3913510d-42f4-4e42-8a64-420c390055eb",  # Azure built-in Monitoring Metrics Publisher
    "73c42c96-874c-492b-b04d-ab87d138a893",  # Azure built-in Log Analytics Reader
    "dbc9c667-e97f-4491-aee6-90b9cf960190",  # Azure built-in Privileged Monitoring Data Reader
    "acdd72a7-3385-48ef-bd42-f606fba81ae7",  # Azure built-in Reader
    "236750cd-45ae-4939-ab12-b24b920ced93",  # Dataverse Basic User role template ID
    "8ebe5a00-799e-43f5-93ac-243d3dce84a7",  # Azure 組み込みロール Search Index Data Contributor のロール定義 ID（固定）
    "7ca78c08-252a-4471-8644-bb5ff32d4ba0",  # Azure 組み込みロール Search Service Contributor のロール定義 ID（固定）
    "9cee029c-6210-4654-90bb-17e6e9d36617",  # Power Platform CLI のパブリック クライアント ID（固定）
    "14d82eec-204b-4c2f-b7e8-296a70dab67e",  # Microsoft Graph PowerShell のパブリック クライアント ID（固定）
    "04b07795-8ddb-461a-bbee-02f9e1bf7b46",  # Azure CLI のパブリック クライアント ID（固定）
    "00000000-0000-0000-0000-000000000000",  # 空 GUID（既定値プレースホルダー）
    "00000000-0000-0000-0000-000000000001",  # 開発用モックの定番 ID（プレースホルダー）
    "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",   # プレースホルダー
    "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",   # ドキュメント用プレースホルダー（例示）
    "11111111-2222-3333-4444-555555555555",   # ドキュメント用プレースホルダー（例示）
    "953b9fac-1e5e-e611-80d6-00155ded156f",  # モデル駆動型アプリの既定アイコン webresourceid（全テナント共通の固定値）
    "edfdb190-3791-45d8-9a6c-8f90a37c278a",  # AI Builder GPT Dynamic Prompt テンプレート ID（全環境固定）
    "00000001-0000-0000-0001-00000000009b",  # Dataverse Default Solution（全環境固定）
    "4273edbd-ac1d-40d3-9fb2-095c621b552d",  # 標準フォームコントロール CLASSID（全環境固定）
    "270bd3db-d9af-4782-9025-509e298dec0a",  # Lookup フォームコントロール CLASSID（全環境固定）
    "04b07795-8ddb-461a-bbee-02f9e1bf7b46",  # Azure CLI の well-known パブリッククライアント ID（固定）
    "1950a258-227b-4e31-a9cf-717495945fc2",  # Azure PowerShell の well-known パブリッククライアント ID（固定）
    "7ea7c24c-b1f6-4a20-9d11-9ae12e9e7ac0",  # Microsoft 365 Agents Toolkit の well-known パブリッククライアント ID（固定）
    "14d82eec-204b-4c2f-b7e8-296a70dab67e",  # Microsoft Graph PowerShell の well-known パブリッククライアント ID（固定）
    "5a807f24-c9de-44ee-a3a7-329e88a00ffc",  # Messaging Bot API Application の appId（全テナント共通）
    "fdcc1f02-fc51-4226-8753-f668596af7f7",  # Work IQ 第一者アプリの appId（全テナント共通）
    "6f9230af-2a98-4952-b205-9ede4f9ef548",  # Microsoft Graph sitePage の Text web part 種別 ID（全テナント共通・固定）
    "ea9ffc3e-8a23-4a7d-836d-234d7c7565c1",  # Agent 365 MCP サーバーの第一者 resource app ID（全テナント共通）
    "2a72489c-aab2-4b65-b93a-a91edccf33b8",  # Azure DevOps MCP の第一者 resource app ID（全テナント共通）
}

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FM_NAME_RE = re.compile(r"^name:\s*(.+?)\s*$", re.MULTILINE)
FM_KEY_RE = lambda k: re.compile(rf"^{k}:\s*", re.MULTILINE)
STEP_RE = re.compile(r"^#{2,3}\s+Step\s+(\d+)\b", re.MULTILINE)

GUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
CRM_URL_RE = re.compile(r"https://[a-z0-9-]+\.crm[0-9]*\.dynamics\.com", re.IGNORECASE)
SECRET_RE = re.compile(r"\b[0-9A-Za-z]{2,3}~[0-9A-Za-z._~-]{30,}\b")  # client secret 様
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
EMAIL_ALLOW = ("example.com", "example.org", "contoso.com", "noreply.github.com",
               "contoso.onmicrosoft.com", "example.onmicrosoft.com")
# メールではない `@` トークン（OData バインド注釈・XML 名前空間等）の誤検出を除外する
# 例: parentbotid@odata.bind / value@odata.type / @microsoft.foo
NON_EMAIL_RE = re.compile(r"@(odata|microsoft|xmlns)\.", re.IGNORECASE)
# プレースホルダー的な組織名（<org> / {org} / yourorg）は許容
CRM_PLACEHOLDER = re.compile(r"https://(<org>|\{org\}|yourorg|example|\{[^}]+\})\.crm", re.IGNORECASE)
IGNORED_SCAN_DIRS = {".git", ".power", ".venv", "_scratch", "__pycache__", "coverage", "dist", "node_modules", "venv"}
IGNORED_SCAN_FILES = {"power.config.json"}

# scaffold_from_template.py と同じ規約。UPPER_SNAKE だけを変数と見なす
SCAFFOLD_MANIFEST = "scaffold.json"
TEMPLATE_TOKEN_RE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
PATH_TOKEN_RE = re.compile(r"__([A-Z][A-Z0-9_]*)__")
TEMPLATE_BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".zip", ".pdf", ".woff", ".woff2"}


def load_env(start: Path) -> None:
    """リポジトリルートの .env を環境変数へ読み込む（既存値は上書きしない）。"""
    for parent in [start, *start.parents]:
        envf = parent / ".env"
        if envf.is_file():
            for line in envf.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
            return


class Report:
    def __init__(self, skill: str):
        self.skill = skill
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def print(self) -> None:
        status = MARK_NG if self.errors else (MARK_WARN if self.warnings else MARK_OK)
        print(f"{status} {self.skill}")
        for e in self.errors:
            print(f"   ERROR: {e}")
        for w in self.warnings:
            print(f"   WARN : {w}")


def scan_secrets(path: Path, rep: Report) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:
        return
    rel = path.name
    for i, line in enumerate(lines, 1):
        for g in GUID_RE.findall(line):
            if g.lower() not in ALLOWLIST:
                rep.err(f"{rel}:{i}: 実 GUID らしき値 {g}（プレースホルダーに置換）")
        if CRM_URL_RE.search(line) and not CRM_PLACEHOLDER.search(line):
            rep.err(f"{rel}:{i}: 実 Dataverse URL らしき値（<org> 等に置換）: {line.strip()[:80]}")
        if SECRET_RE.search(line):
            rep.err(f"{rel}:{i}: クライアントシークレット様の文字列を検出")
        for em in EMAIL_RE.findall(line):
            if NON_EMAIL_RE.search(em):
                continue
            if not any(em.lower().endswith(a) for a in EMAIL_ALLOW):
                rep.warn(f"{rel}:{i}: 実メールアドレスらしき値 {em}（admin@example.com 等に置換）")


def is_ignored_scan_path(relative: Path) -> bool:
    parts = relative.parts
    return (
        any(part in IGNORED_SCAN_DIRS for part in parts)
        or relative.name in IGNORED_SCAN_FILES
        or any(parts[index:index + 2] == ("src", "generated") for index in range(len(parts) - 1))
    )


def validate_templates(skill_dir: Path, rep: Report) -> None:
    """`templates/<name>/scaffold.json` を持つテンプレートだけを検査する。

    マニフェストを置いた＝汎用スキャフォルダーで配る宣言、と見なす。置いていない
    テンプレートまで走査すると、TypeScript のテンプレートリテラル `${count}` を
    未宣言の変数として拾い、誤検出だらけになって誰も見なくなる。
    """
    templates = skill_dir / "templates"
    if not templates.is_dir():
        return
    for manifest_path in sorted(templates.rglob(SCAFFOLD_MANIFEST)):
        template = manifest_path.parent
        label = template.relative_to(skill_dir).as_posix()
        env_example = template / "references" / ".env.example"
        if not env_example.is_file():
            env_example = skill_dir / "references" / ".env.example"
        env_keys = set()
        if env_example.is_file():
            for line in env_example.read_text(encoding="utf-8", errors="ignore").splitlines():
                stripped = line.strip().lstrip("#").strip()
                if "=" in stripped:
                    env_keys.add(stripped.split("=", 1)[0].strip())
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            rep.err(f"{label}/{SCAFFOLD_MANIFEST}: JSON として読めない（{error}）")
            continue
        declared = {str(v) for v in manifest.get("variables", [])}
        declared |= {str(v) for v in manifest.get("optionalVariables", [])}
        # 呼び出し側が組み立てる値（パッケージ名など）は .env には現れない
        derived = {str(v) for v in manifest.get("derivedVariables", [])}
        declared |= derived

        used: set[str] = set()
        path_used: set[str] = set()
        for path in template.rglob("*"):
            relative = path.relative_to(template)
            if not path.is_file() or is_ignored_scan_path(relative):
                continue
            path_variables = set(PATH_TOKEN_RE.findall(relative.as_posix()))
            path_used.update(path_variables)
            used.update(path_variables)
            if path.suffix.lower() in TEMPLATE_BINARY_SUFFIXES:
                continue
            try:
                used.update(TEMPLATE_TOKEN_RE.findall(path.read_text(encoding="utf-8")))
            except (UnicodeDecodeError, OSError):
                continue

        undeclared = path_used - declared
        if not manifest.get("preserveUndeclaredVariables", False):
            undeclared |= used - declared
        for name in sorted(undeclared):
            rep.err(f"{label}: 変数 ${{{name}}} が {SCAFFOLD_MANIFEST} で宣言されていない")
        # envOnly: テンプレートのファイルには書かず、--write-env で .env にだけ書く値（環境 ID・URL など）
        env_only = {str(v) for v in manifest.get("envOnly", [])}
        for name in sorted(env_only - declared):
            rep.err(f"{label}: envOnly の {name} が宣言されていない（variables / optionalVariables に書く）")
        for name in sorted(declared - used - env_only):
            rep.warn(f"{label}: {SCAFFOLD_MANIFEST} の {name} はテンプレートで使われていない（.env にだけ書く値なら envOnly に入れる）")
        # 質問（AskUserQuestion で聞く値）は宣言済みの変数だけを指す。選択肢は空にしない
        questions = manifest.get("questions", [])
        for question in questions:
            variable = str(question.get("variable", ""))
            if variable not in declared:
                rep.err(f"{label}: questions の {variable or '(variable なし)'} が宣言されていない変数を指している")
            if not str(question.get("question", "")).strip():
                rep.err(f"{label}: questions の {variable} に question（聞く文）が無い")
            if "choices" in question and not question.get("choices"):
                rep.err(f"{label}: questions の {variable} の choices が空")
        if questions:
            asked = {str(q.get("variable", "")) for q in questions}
            for name in sorted({str(v) for v in manifest.get("variables", [])} - asked):
                rep.warn(f"{label}: 必須の {name} に質問が無い（名前だけで聞くことになる）")
        if env_keys:
            for name in sorted(declared - derived - env_keys):
                rep.warn(f"{label}: {name} が references/.env.example に無い（値の取得元が書かれていない）")


def validate_skill(skill_dir: Path) -> Report:
    rep = Report(skill_dir.name)
    folder = skill_dir.name
    skill_md = skill_dir / "SKILL.md"

    if not skill_md.is_file():
        rep.err("SKILL.md が存在しない")
        return rep

    text = skill_md.read_text(encoding="utf-8", errors="ignore")

    # frontmatter name 一致
    m = FM_NAME_RE.search(text)
    if not m:
        rep.err("frontmatter に name がない")
    else:
        name = m.group(1).strip().strip('"').strip("'")
        if not NAME_RE.match(name):
            rep.err(f"name '{name}' が kebab-case ではない")
        if name != folder:
            rep.err(f"name '{name}' がフォルダ名 '{folder}' と不一致")

    # 必須 frontmatter キー
    for key in ("description", "category", "triggers"):
        if not FM_KEY_RE(key).search(text):
            rep.err(f"frontmatter に {key} がない")

    # Step 整数連番
    steps = [int(x) for x in STEP_RE.findall(text)]
    if steps:
        if len(steps) != len(set(steps)):
            rep.err(f"Step 番号に重複がある: {steps}")
        expected = list(range(steps[0], steps[0] + len(steps)))
        if steps != expected:
            rep.err(f"Step 番号が整数連番でない: {steps}（期待: {expected}）")

    # references / scripts の有無
    if not (skill_dir / "references").is_dir():
        rep.warn("references/ が無い（参考情報・異常系の置き場）")
    if not (skill_dir / "scripts").is_dir():
        rep.warn("scripts/ が無い（利用スクリプトの置き場）")

    if folder in {"standard", "azure-infra", "azure-apps", "architecture", "foundry-autopilot"}:
        for requirement in ("開発デプロイと費用の共通契約", "月額上限の確定を開始条件にしない"):
            if requirement not in text:
                rep.err(f"開発費用の契約が不足: {requirement}")
        if folder == "azure-infra" and "実装先と課金上限" in text:
            rep.err("課金上限の確定を構築の合格条件に戻さない")

    validate_templates(skill_dir, rep)

    # 秘匿情報スキャン（テキスト系ファイルのみ）
    exts = {".md", ".py", ".ps1", ".json", ".jsonc", ".ts", ".tsx", ".env", ".example"}
    for p in skill_dir.rglob("*"):
        if is_ignored_scan_path(p.relative_to(skill_dir)):
            continue
        if p.is_file() and (p.suffix in exts or p.name == ".env.example"):
            scan_secrets(p, rep)

    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description="スキル構成と秘匿情報を検証する")
    ap.add_argument("skill", nargs="?", help="検証するスキルディレクトリ")
    ap.add_argument("--all", action="store_true", help="SKILLS_DIR 配下を一括検証")
    ap.add_argument("--skills-dir", help="スキルのルート（既定: .env の SKILLS_DIR または .github/skills）")
    args = ap.parse_args()

    here = Path.cwd()
    load_env(here)
    skills_dir = Path(args.skills_dir or os.environ.get("SKILLS_DIR", DEFAULT_SKILLS_DIR))

    targets: list[Path] = []
    if args.all:
        if not skills_dir.is_dir():
            print(f"SKILLS_DIR が見つからない: {skills_dir}", file=sys.stderr)
            return 2
        targets = [d for d in sorted(skills_dir.iterdir()) if (d / "SKILL.md").is_file()]
    elif args.skill:
        targets = [Path(args.skill)]
    else:
        ap.print_help()
        return 2

    had_error = False
    for t in targets:
        rep = validate_skill(t)
        rep.print()
        if rep.errors:
            had_error = True
    return 1 if had_error else 0


if __name__ == "__main__":
    raise SystemExit(main())
