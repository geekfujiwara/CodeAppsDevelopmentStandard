"""Build the skills-only Cowork package from the Code Apps CRM schema."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "cowork" / "construction-sales"
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / ".github" / "skills" / "cowork" / "scripts"))
from check_visual_output import check, compose  # noqa: E402

SKILL_TABLES = {
    "sales-activity-sync": ("dailyReport", "activity", "opportunity", "account", "contact", "systemuser"),
    "target-gap-planner": ("period", "target", "opportunity", "activity", "account", "contact", "systemuser", "transactioncurrency"),
    "manager-blocker-review": ("period", "target", "opportunity", "activity", "systemuser", "transactioncurrency"),
    "construction-deal-prep": ("opportunity", "account", "contact", "activity"),
    "construction-bid-review": ("opportunity", "dailyReport", "activity", "kpiTarget", "account"),
    "construction-case-review": ("opportunity", "account", "activity"),
}
MANIFEST_FIELDS = {
    "$schema", "manifestVersion", "version", "id", "developer", "name", "description", "icons", "accentColor", "agentSkills",
}
SYSTEM_COLUMNS = {
    "opportunity": ("ownerid", "modifiedon", "transactioncurrencyid"),
    "activity": ("ownerid", "createdon"),
    "target": ("ownerid", "transactioncurrencyid"),
    "dailyReport": ("ownerid",),
    "kpiTarget": ("ownerid",),
}
STANDARD_TABLES = {
    "systemuser": ("システムユーザー", "systemusers", "systemuserid", "fullname",
                   ("fullname", "internalemailaddress", "azureactivedirectoryobjectid", "parentsystemuserid")),
    "transactioncurrency": ("通貨", "transactioncurrencies", "transactioncurrencyid", "currencyname",
                            ("isocurrencycode",)),
}
SCHEMA_EXPORT = """
import { readFile } from "node:fs/promises"
import { join } from "node:path"
import { loadEnv, transformWithEsbuild } from "vite"
const source = join("src", "crm", "schema.ts")
const { VITE_PUBLISHER_PREFIX, VITE_CRM_STALL_DAYS } = loadEnv("production", process.cwd(), "VITE_")
const env = { VITE_PUBLISHER_PREFIX, VITE_CRM_STALL_DAYS }
const { code } = await transformWithEsbuild(await readFile(source, "utf8"), source, {
  define: { "import.meta.env": JSON.stringify(env) }
})
const { ENTITIES, PREFIX, STALL_DAYS } = await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"))
process.stdout.write(JSON.stringify({ ENTITIES, PREFIX, STALL_DAYS }))
"""


def load_crm_schema() -> dict:
    result = subprocess.run(
        ["node", "--input-type=module", "--eval", SCHEMA_EXPORT],
        cwd=ROOT, check=True, stdout=subprocess.PIPE, encoding="utf-8",
    )
    schema = json.loads(result.stdout)
    if not re.fullmatch(r"[a-z][a-z0-9]*", schema["PREFIX"]):
        raise ValueError("VITE_PUBLISHER_PREFIX must match the Dataverse publisher prefix.")
    return schema


def logical_name(entity: dict) -> str:
    primary = entity["idField"]
    if not re.fullmatch(r"[a-z][a-z0-9_]*id", primary):
        raise ValueError(f"Cannot derive the table logical name from primary key {primary!r}.")
    return primary.removesuffix("id")


def render_schema(schema: dict, tables: tuple[str, ...]) -> str:
    entities = schema["ENTITIES"]
    lines = [
        "# 建設営業コックピットの CRM スキーマ",
        "",
        "この参照は Code Apps のスキーマから生成した対象範囲。接続・権限の証明ではない。",
        "対象テーブルを標準 Microsoft Dataverse の `describe` で再確認し、論理名・型・選択肢の意味と参照先が合う場合だけ使う。",
        "検索が必要なときは標準接続の `search` でテーブルを特定する。別の DB・テーブル・権限に切り替えない。",
        "`read_query` にはテーブルの**論理名**と、そのツールの `describe` で確認した列を使う。EntitySet は照合用。",
        "Lookup の SQL 論理名・OData の `_..._value`・書き込み用の列は混同しない。",
        "案件・担当・期間を絞り必要列だけ取得する。0 件・取得不足・権限エラーを区別し、全件確認できない場合は合計を断定しない。",
        "",
    ]
    for key in tables:
        if key in STANDARD_TABLES:
            label, entity_set, primary, display, columns = STANDARD_TABLES[key]
            lines += [
                f"## {label} — `{key}`",
                f"EntitySet: `{entity_set}` / 主キー: `{primary}` / 主表示: `{display}`",
                "参照列: " + "、".join(f"`{col}`" for col in columns),
                "",
            ]
            continue
        entity = entities[key]
        lines += [
            f"## {entity['label']} — `{logical_name(entity)}`",
            f"EntitySet: `{entity['entitySet']}` / 主キー: `{entity['idField']}` / 主表示: `{entity['nameField']}`",
            "",
            "| Code Apps の表示 | 列の論理名 | 型・選択肢・参照先 |",
            "|---|---|---|",
        ]
        for field in entity["fields"]:
            detail = field["type"]
            if field.get("target"):
                detail += f" → `{logical_name(entities[field['target']])}`"
            if field.get("options"):
                detail += " — " + "、".join(f"{o['label']} = `{o['value']}`" for o in field["options"])
            lines.append(f"| {field['label']} | `{field['name']}` | {detail} |")
        for column in SYSTEM_COLUMNS.get(key, ()):
            lines.append(f"| 標準参照列 | `{column}` | 読み取りのみ |")
        lines.append("")

    if "systemuser" in tables:
        lines += [
            "担当者は所有者 Lookup で絞る。`systemuserid` と Entra オブジェクト ID は別。",
            "名前だけで本人やチームに結び付けず、特定できない場合は利用者に確認する。",
            "",
        ]
    if "period" in tables:
        lines += [
            f"Code Apps の停滞閾値: **{schema['STALL_DAYS']} 日**。",
            "通貨は `transactioncurrencyid` から確認し、通貨をまたいで加算しない。",
            "",
        ]
    if "activity" in tables or "dailyReport" in tables:
        lines += [
            "## レコードの登録・更新を許すスキル向け",
            "",
            "この参照は書き込みを許可しない。SKILL.md が許した操作だけ行う。",
            "`create_record` / `update_record` には現在のツール定義に従い、確認したテーブル論理名と列値を渡す。",
            "Lookup は対象の主キーを再確認する。ツールが `relatedTable` と `recordId` を含む JSON 文字列を求める場合は、"
            "Lookup 列そのものにその文字列を指定する。`_..._value` や `@odata.bind` は渡さない。",
            "指定した日付は本人のタイムゾーンと入力型を確認し、報告日・案件予定日は日付、営業活動の期日は日時として扱う。",
            "書き込みツールが無い、権限が足りない、または承認が得られない場合は下書きのまま理由を報告し、別の経路で実行しない。",
            "",
        ]
    lines += [
        "画面・成果物では業務名を表示し、CRM の内部 ID、環境 URL、個人アドレス、不要な原文を載せない。",
        "",
    ]
    return "\n".join(lines)


def skill_names(manifest: dict) -> list[str]:
    if set(manifest) != MANIFEST_FIELDS:
        raise ValueError("A skills-only manifest must not declare connectors or other app capabilities.")
    entries = manifest["agentSkills"]
    if not isinstance(entries, list) or not 1 <= len(entries) <= 20:
        raise ValueError("A Cowork package must declare between 1 and 20 skills.")
    names = []
    for entry in entries:
        match = re.fullmatch(r"\./skills/([a-z0-9]+(?:-[a-z0-9]+)*)", entry.get("folder", ""))
        if not match or len(match[1]) > 64:
            raise ValueError(f"Invalid skill folder: {entry!r}")
        names.append(match[1])
    if len(set(names)) != len(names) or set(names) != set(SKILL_TABLES):
        raise ValueError("Manifest skills must match the CRM scenario map without duplicates.")
    return names


def load_manifest(path: Path) -> dict:
    content = path.read_text(encoding="utf-8")
    for name in (
        "COWORK_PLUGIN_ID",
        "COWORK_DEVELOPER_NAME",
        "COWORK_DEVELOPER_URL",
        "COWORK_PRIVACY_URL",
        "COWORK_TERMS_URL",
    ):
        value = os.getenv(name, "").strip()
        if not value:
            raise ValueError(f"{name} is required in .env before building the Cowork package.")
        content = content.replace(f"{{{{{name}}}}}", value)
    manifest = json.loads(content)
    try:
        manifest["id"] = str(UUID(manifest["id"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("COWORK_PLUGIN_ID must be a valid UUID.") from exc
    developer = manifest.get("developer") or {}
    if not isinstance(developer.get("name"), str) or not developer["name"].strip():
        raise ValueError("COWORK_DEVELOPER_NAME must not be blank.")
    for name, field in (
        ("COWORK_DEVELOPER_URL", "websiteUrl"),
        ("COWORK_PRIVACY_URL", "privacyUrl"),
        ("COWORK_TERMS_URL", "termsOfUseUrl"),
    ):
        value = developer.get(field)
        parsed = urlsplit(value) if isinstance(value, str) else None
        if not parsed or parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError(f"{name} must be an HTTPS URL without embedded credentials.")
    return manifest


def build(plugin: Path = PLUGIN) -> Path:
    manifest = load_manifest(plugin / "manifest.json")
    names = skill_names(manifest)
    if not (plugin / "skills").is_dir():
        raise ValueError("Missing skills folder.")
    if {d.name for d in (plugin / "skills").iterdir() if d.is_dir()} != set(names):
        raise ValueError("Every source skill folder must be declared in the manifest.")
    schema = load_crm_schema()

    with tempfile.TemporaryDirectory(prefix="construction-sales-cowork-") as work:
        staged = compose(plugin / "skills", Path(work))
        rendered_manifest = Path(work) / "manifest.json"
        rendered_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        files = {
            "manifest.json": rendered_manifest,
            "color.png": plugin / "color.png",
            "outline.png": plugin / "outline.png",
        }
        for name in names:
            skill = staged / name / "SKILL.md"
            text = skill.read_text(encoding="utf-8")
            parts = text.split("\n---\n", 1)
            if len(parts) != 2 or not text.startswith("---\n"):
                raise ValueError(f"{name}: SKILL.md must start with YAML frontmatter.")
            metadata = yaml.safe_load(parts[0][4:])
            if not isinstance(metadata, dict) or metadata.get("name") != name:
                raise ValueError(f"{name}: frontmatter name must match the folder.")
            description = metadata.get("description")
            if not isinstance(description, str) or not description.strip() or len(description) > 1024:
                raise ValueError(f"{name}: a usable description of up to 1024 characters is required.")
            metadata["metadata"] = {"author": manifest["developer"]["name"], "version": manifest["version"]}
            head = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False).rstrip()
            skill.write_text(f"---\n{head}\n---\n{parts[1]}", encoding="utf-8", newline="\n")
            ref = skill.parent / "references" / "crm-schema.md"
            ref.parent.mkdir(exist_ok=True)
            ref.write_text(render_schema(schema, SKILL_TABLES[name]), encoding="utf-8", newline="\n")
            for rel in ("SKILL.md", "references/crm-schema.md", "scripts/report_builder.py", "scripts/report-template.html"):
                part = skill.parent / rel
                if part.is_file():
                    files[f"skills/{name}/{rel}"] = part

        findings = check(staged)
        if findings:
            raise ValueError("\n".join(f"{item.skill}: {item.message}" for item in findings))

        output = plugin / "dist" / "construction-sales-cowork.zip"
        bundle = Path(work) / output.name
        with ZipFile(bundle, "x") as archive:
            for name, file in sorted(files.items()):
                archive.writestr(ZipInfo(name), file.read_bytes(), compress_type=ZIP_DEFLATED)
        output.parent.mkdir(exist_ok=True)
        output.write_bytes(bundle.read_bytes())
        return output


if __name__ == "__main__":
    print(f"Built skills-only Cowork package: {build()}")
