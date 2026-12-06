"""sales-crm テンプレートが使う Dataverse テーブルを確認・構築する。

既定は読み取り専用（--check）。不足があれば一覧を出して終了コード 1。
  python scripts/setup_crm_dataverse.py                 # 確認のみ
  python scripts/setup_crm_dataverse.py --apply         # 不足テーブル・列・参照を作成（既存は変更しない）
  python scripts/setup_crm_dataverse.py --apply --seed-demo   # 合成デモデータを同名キーで upsert

前提: .env の DATAVERSE_URL / TENANT_ID / SOLUTION_NAME / PUBLISHER_PREFIX。
ソリューションとパブリッシャーは dataverse スキルの Step 0-1 で先に用意する。
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
except Exception:
    pass

from dotenv import load_dotenv
from requests.exceptions import HTTPError

load_dotenv(Path.cwd() / ".env")


def _add_auth_helper_path() -> None:
    starts = [Path(__file__).resolve().parent, Path.cwd()]
    for start in starts:
        for base in [start, *start.parents]:
            candidate = base / ".github" / "skills" / "standard" / "scripts"
            if (candidate / "auth_helper.py").is_file():
                sys.path.insert(0, str(candidate))
                return
    sys.exit("auth_helper.py が見つかりません。.github/skills を含む作業ルートで実行してください。")


_add_auth_helper_path()
from auth_helper import api_get, api_patch, api_post, retry_metadata  # noqa: E402

P = os.getenv("PUBLISHER_PREFIX", "").strip()
SOLUTION = os.getenv("SOLUTION_NAME", "").strip()
if not (P and SOLUTION and os.getenv("DATAVERSE_URL")):
    sys.exit(".env の DATAVERSE_URL / SOLUTION_NAME / PUBLISHER_PREFIX を設定してください。")


def c(name: str) -> str:
    return f"{P}_{name}"


def picklist(name: str, en: str, ja: str, options: list[tuple[str, str]]) -> dict:
    return {"name": c(name), "type": "Picklist", "en": en, "ja": ja, "options": options}


STAGES = [("Prospect", "見込み"), ("Proposal", "提案"), ("Negotiation", "交渉"), ("Won", "受注"), ("Lost", "失注")]

TABLES = [
    {"name": c("crmkpitarget"), "en": "Construction Sales KPI Target", "ja": "建設営業KPI目標", "columns": [
        {"name": c("bidwinrate"), "type": "Integer", "en": "Bid Win Rate", "ja": "入札受注率目標", "min": 0, "max": 100},
        {"name": c("proposalontimerate"), "type": "Integer", "en": "Proposal On-time Rate", "ja": "提案期限遵守率目標", "min": 0, "max": 100},
        {"name": c("preparationcompletionrate"), "type": "Integer", "en": "Bid Preparation Completion Rate", "ja": "入札準備完了率目標", "min": 0, "max": 100},
        {"name": c("leadtimedays"), "type": "Integer", "en": "Proposal Lead Time Days", "ja": "提案リードタイム目標日", "min": 0, "max": 365},
        {"name": c("costvariancerate"), "type": "Decimal", "en": "Estimate Cost Variance Rate", "ja": "見積原価差異目標", "min": 0, "max": 100, "precision": 1},
        {"name": c("clientvisitcount"), "type": "Integer", "en": "Client Visit Target", "ja": "発注者訪問目標", "min": 0, "max": 1000},
    ]},
    {"name": c("crmsalesreport"), "en": "Construction Sales Daily Report", "ja": "営業日報", "columns": [
        {"name": c("reportdate"), "type": "Date", "en": "Report Date", "ja": "報告日"},
        {"name": c("bidparticipated"), "type": "Boolean", "en": "Bid Participated", "ja": "入札参加"},
        {"name": c("bidwon"), "type": "Boolean", "en": "Bid Won", "ja": "入札受注"},
        {"name": c("proposalsubmitted"), "type": "Boolean", "en": "Proposal Submitted", "ja": "提案提出"},
        {"name": c("proposalontime"), "type": "Boolean", "en": "Proposal On-time", "ja": "提案期限遵守"},
        {"name": c("preparationcompleted"), "type": "Boolean", "en": "Preparation Completed", "ja": "入札準備完了"},
        {"name": c("clientvisitcount"), "type": "Integer", "en": "Client Visit Count", "ja": "発注者訪問数", "min": 0, "max": 100},
        {"name": c("leadtimedays"), "type": "Integer", "en": "Proposal Lead Time Days", "ja": "提案リードタイム日", "min": 0, "max": 365},
        {"name": c("costvariancerate"), "type": "Decimal", "en": "Estimate Cost Variance Rate", "ja": "見積原価差異率", "min": -100, "max": 100, "precision": 1},
        {"name": c("description"), "type": "Memo", "en": "Description", "ja": "営業日報メモ"},
    ]},
    {"name": c("crmfiscalperiod"), "en": "CRM Fiscal Period", "ja": "会計期間", "columns": [
        {"name": c("startdate"), "type": "Date", "en": "Start Date", "ja": "開始日"},
        {"name": c("enddate"), "type": "Date", "en": "End Date", "ja": "終了日"},
        {"name": c("fiscalyear"), "type": "Integer", "en": "Fiscal Year", "ja": "年度", "min": 2000, "max": 2100},
        {"name": c("quarter"), "type": "Integer", "en": "Quarter", "ja": "四半期", "min": 1, "max": 4},
    ]},
    {"name": c("crmsalestarget"), "en": "CRM Sales Target", "ja": "売上目標", "columns": [
        {"name": c("targetamount"), "type": "Money", "en": "Target Amount", "ja": "目標金額"},
        {"name": c("fiscalyear"), "type": "Integer", "en": "Fiscal Year", "ja": "年度", "min": 2000, "max": 2100},
        {"name": c("quarter"), "type": "Integer", "en": "Quarter", "ja": "四半期", "min": 1, "max": 4},
        picklist("targettype", "Target Type", "種別", [("Individual", "個人"), ("Team", "チーム"), ("Department", "部門")]),
        {"name": c("department"), "type": "String", "en": "Department", "ja": "部門", "max": 100},
    ]},
    {"name": c("crmlead"), "en": "CRM Lead", "ja": "リード", "columns": [
        {"name": c("companyname"), "type": "String", "en": "Company Name", "ja": "会社名", "max": 200},
        {"name": c("email"), "type": "String", "en": "Email", "ja": "メール", "max": 100},
        {"name": c("phone"), "type": "String", "en": "Phone", "ja": "電話", "max": 50},
        {"name": c("jobtitle"), "type": "String", "en": "Job Title", "ja": "役職", "max": 100},
        picklist("status", "Status", "ステータス", [("New", "新規"), ("Contacted", "連絡済"), ("Qualified", "認定済"), ("Disqualified", "不認定"), ("Converted", "変換済")]),
        picklist("source", "Source", "ソース", [("Web", "Web"), ("Referral", "紹介"), ("Event", "イベント"), ("Advertising", "広告"), ("Other", "その他")]),
        picklist("rating", "Rating", "評価", [("Hot", "ホット"), ("Warm", "ウォーム"), ("Cold", "コールド")]),
        {"name": c("estimatedvalue"), "type": "Money", "en": "Estimated Value", "ja": "想定金額"},
        {"name": c("description"), "type": "Memo", "en": "Description", "ja": "説明"},
    ]},
    {"name": c("crmopportunity"), "en": "CRM Opportunity", "ja": "商談", "columns": [
        {"name": c("amount"), "type": "Money", "en": "Amount", "ja": "金額"},
        picklist("stage", "Stage", "ステージ", STAGES),
        {"name": c("probability"), "type": "Integer", "en": "Probability", "ja": "確度", "min": 0, "max": 100},
        {"name": c("estimatedclosedate"), "type": "Date", "en": "Estimated Close Date", "ja": "クローズ予定日"},
        {"name": c("actualclosedate"), "type": "Date", "en": "Actual Close Date", "ja": "実クローズ日"},
        {"name": c("nextstep"), "type": "String", "en": "Next Step", "ja": "次のアクション", "max": 500},
        {"name": c("description"), "type": "Memo", "en": "Description", "ja": "説明"},
    ]},
    {"name": c("crmactivity"), "en": "CRM Activity", "ja": "営業活動", "columns": [
        picklist("type", "Type", "種別", [("Task", "タスク"), ("Phone Call", "電話"), ("Email", "メール"), ("Meeting", "会議")]),
        {"name": c("duedate"), "type": "DateTime", "en": "Due Date", "ja": "期日"},
        picklist("status", "Status", "ステータス", [("Not Started", "未着手"), ("In Progress", "進行中"), ("Completed", "完了")]),
        picklist("priority", "Priority", "優先度", [("High", "高"), ("Normal", "中"), ("Low", "低")]),
        {"name": c("description"), "type": "Memo", "en": "Description", "ja": "内容"},
    ]},
]

# (参照元, 参照先, Lookup の SchemaName, 英語名, 日本語名)。SchemaName の大文字小文字がそのまま @odata.bind 名になる
LOOKUPS = [
    (c("crmsalestarget"), c("crmfiscalperiod"), f"{P}_FiscalPeriodId", "Fiscal Period", "会計期間"),
    (c("crmopportunity"), "account", c("accountid"), "Account", "取引先企業"),
    (c("crmopportunity"), "contact", c("contactid"), "Primary Contact", "主担当者"),
    (c("crmsalesreport"), c("crmopportunity"), c("opportunityid"), "Opportunity", "案件"),
    (c("crmsalesreport"), "account", c("accountid"), "Account", "発注者"),
    (c("crmactivity"), "account", c("accountid"), "Account", "取引先企業"),
    (c("crmactivity"), "contact", c("contactid"), "Contact", "担当者"),
    (c("crmactivity"), c("crmopportunity"), c("opportunityid"), "Opportunity", "商談"),
    (c("crmactivity"), c("crmlead"), c("leadid"), "Lead", "リード"),
]


def languages() -> tuple[int, set[int]]:
    base = api_get("organizations?$select=languagecode")["value"][0]["languagecode"]
    provisioned = set(api_get("RetrieveProvisionedLanguages()").get("RetrieveProvisionedLanguages", []))
    return base, provisioned | {base}


BASE_LANG, LANGS = 1033, {1033}


def label(en: str, ja: str) -> dict:
    labels = [{"Label": ja if BASE_LANG == 1041 else en, "LanguageCode": BASE_LANG}]
    if 1041 in LANGS and BASE_LANG != 1041:
        labels.append({"Label": ja, "LanguageCode": 1041})
    return {"LocalizedLabels": labels}


def column_body(col: dict) -> dict:
    body = {"SchemaName": col["name"], "DisplayName": label(col["en"], col["ja"]), "RequiredLevel": {"Value": "None"}}
    kind = col["type"]
    if kind == "String":
        body.update({"@odata.type": "#Microsoft.Dynamics.CRM.StringAttributeMetadata", "FormatName": {"Value": "Text"}, "MaxLength": col.get("max", 200)})
    elif kind == "Memo":
        body.update({"@odata.type": "#Microsoft.Dynamics.CRM.MemoAttributeMetadata", "Format": "Text", "MaxLength": 4000})
    elif kind == "Integer":
        body.update({"@odata.type": "#Microsoft.Dynamics.CRM.IntegerAttributeMetadata", "Format": "None", "MinValue": col["min"], "MaxValue": col["max"]})
    elif kind == "Money":
        body.update({"@odata.type": "#Microsoft.Dynamics.CRM.MoneyAttributeMetadata", "PrecisionSource": 2})
    elif kind == "Decimal":
        body.update({
            "@odata.type": "#Microsoft.Dynamics.CRM.DecimalAttributeMetadata",
            "Precision": col.get("precision", 1),
            "MinValue": float(col["min"]),
            "MaxValue": float(col["max"]),
        })
    elif kind in ("Date", "DateTime"):
        body.update({"@odata.type": "#Microsoft.Dynamics.CRM.DateTimeAttributeMetadata", "Format": "DateOnly" if kind == "Date" else "DateAndTime"})
    elif kind == "Boolean":
        body.update({
            "@odata.type": "#Microsoft.Dynamics.CRM.BooleanAttributeMetadata",
            "OptionSet": {
                "@odata.type": "#Microsoft.Dynamics.CRM.BooleanOptionSetMetadata",
                "TrueOption": {"Value": 1, "Label": label("Yes", "はい")},
                "FalseOption": {"Value": 0, "Label": label("No", "いいえ")},
            },
            "DefaultValue": False,
        })
    elif kind == "Picklist":
        body.update({
            "@odata.type": "#Microsoft.Dynamics.CRM.PicklistAttributeMetadata",
            "OptionSet": {"@odata.type": "#Microsoft.Dynamics.CRM.OptionSetMetadata", "IsGlobal": False, "OptionSetType": "Picklist",
                          "Options": [{"Value": 100000000 + i, "Label": label(en, ja)} for i, (en, ja) in enumerate(col["options"])]},
        })
    return body


def table_exists(name: str) -> bool:
    try:
        api_get(f"EntityDefinitions(LogicalName='{name}')?$select=LogicalName")
        return True
    except Exception:
        return False


def attribute_names(table: str) -> set[str]:
    for attempt in range(5):
        try:
            rows = api_get(f"EntityDefinitions(LogicalName='{table}')/Attributes?$select=LogicalName").get("value", [])
            return {r["LogicalName"] for r in rows}
        except HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status != 404 or attempt == 4:
                raise
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{table} の属性一覧を取得できませんでした。")


def entity_set(table: str) -> str:
    return api_get(f"EntityDefinitions(LogicalName='{table}')?$select=EntitySetName")["EntitySetName"]


def upsert_record(entity: str, primary_key: str, key_field: str, key_value: str, body: dict) -> str:
    escaped = key_value.replace("'", "''")
    existing = api_get(f"{entity}?$filter={key_field} eq '{escaped}'&$select={primary_key}&$top=1").get("value", [])
    if existing:
        record_id = existing[0][primary_key]
        api_patch(f"{entity}({record_id})", body)
        return record_id
    return api_post(entity, body)


def check() -> list[str]:
    missing: list[str] = []
    for table in TABLES:
        if not table_exists(table["name"]):
            missing.append(f"table {table['name']}")
            continue
        attrs = attribute_names(table["name"])
        missing += [f"column {table['name']}.{col['name']}" for col in table["columns"] if col["name"] not in attrs]
    for source, _target, schema, _en, _ja in LOOKUPS:
        if table_exists(source) and schema.lower() not in attribute_names(source):
            missing.append(f"lookup {source}.{schema.lower()}")
    return missing


def report_counts() -> None:
    for table in [t["name"] for t in TABLES] + ["account", "contact"]:
        if not table_exists(table):
            continue
        count = api_get(f"{entity_set(table)}?$count=true&$top=1&$select=createdon").get("@odata.count", "-")
        print(f"  {table:32} {count} 件")


def apply() -> None:
    if not api_get(f"solutions?$filter=uniquename eq '{SOLUTION}'&$select=solutionid").get("value"):
        sys.exit(f"ソリューション {SOLUTION} がありません。dataverse スキルの Step 0-1 で作成してから再実行してください。")
    for table in TABLES:
        name = table["name"]
        if not table_exists(name):
            body = {
                "@odata.type": "#Microsoft.Dynamics.CRM.EntityMetadata", "SchemaName": name,
                "DisplayName": label(table["en"], table["ja"]), "DisplayCollectionName": label(table["en"] + "s", table["ja"]),
                "OwnershipType": "UserOwned", "IsActivity": False, "HasActivities": False, "HasNotes": False,
                "PrimaryNameAttribute": c("name"),
                "Attributes": [{"@odata.type": "#Microsoft.Dynamics.CRM.StringAttributeMetadata", "SchemaName": c("name"),
                                "DisplayName": label("Name", "名前"), "IsPrimaryName": True, "RequiredLevel": {"Value": "ApplicationRequired"},
                                "FormatName": {"Value": "Text"}, "MaxLength": 200}],
            }
            retry_metadata(lambda b=body: api_post("EntityDefinitions", b, solution=SOLUTION), f"テーブル {name}")
            print(f"  + table {name}")
            time.sleep(10)
        attrs = attribute_names(name)
        for col in table["columns"]:
            if col["name"] in attrs:
                continue
            retry_metadata(lambda n=name, b=column_body(col): api_post(f"EntityDefinitions(LogicalName='{n}')/Attributes", b, solution=SOLUTION), f"列 {col['name']}")
            print(f"  + column {name}.{col['name']}")
            attrs.add(col["name"])
            time.sleep(5)
    for source, target, schema, en, ja in LOOKUPS:
        if schema.lower() in attribute_names(source):
            continue
        body = {
            "@odata.type": "#Microsoft.Dynamics.CRM.OneToManyRelationshipMetadata",
            "SchemaName": f"{source}_{schema.lower()}_{target}"[:100], "ReferencedEntity": target, "ReferencingEntity": source,
            "Lookup": {"@odata.type": "#Microsoft.Dynamics.CRM.LookupAttributeMetadata", "SchemaName": schema,
                       "DisplayName": label(en, ja), "RequiredLevel": {"Value": "None"}},
        }
        retry_metadata(lambda b=body: api_post("RelationshipDefinitions", b, solution=SOLUTION), f"参照 {schema}")
        print(f"  + lookup {source}.{schema}")
    retry_metadata(lambda: api_post("PublishAllXml", {}), "PublishAllXml")


def quarter_periods(today: date, start_month: int) -> list[tuple[int, int, date, date]]:
    fy = today.year if today.month >= start_month else today.year - 1
    periods = []
    for q in range(4):
        month = start_month + q * 3
        start = date(fy + (month - 1) // 12, (month - 1) % 12 + 1, 1)
        next_month = month + 3
        end = date(fy + (next_month - 1) // 12, (next_month - 1) % 12 + 1, 1) - timedelta(days=1)
        periods.append((fy, q + 1, start, end))
    return periods


def seed_demo(start_month: int) -> None:
    opp_set = entity_set(c("crmopportunity"))
    today = date.today()
    period_set = entity_set(c("crmfiscalperiod"))
    target_set = entity_set(c("crmsalestarget"))
    act_set = entity_set(c("crmactivity"))
    report_set = entity_set(c("crmsalesreport"))
    kpi_set = entity_set(c("crmkpitarget"))
    lead_set = entity_set(c("crmlead"))
    current = None
    for fy, q, start, end in quarter_periods(today, start_month):
        period_name = f"FY{fy} Q{q}"
        pid = upsert_record(period_set, f"{c('crmfiscalperiod')}id", c("name"), period_name, {
            c("name"): period_name,
            c("startdate"): start.isoformat(),
            c("enddate"): end.isoformat(),
            c("fiscalyear"): fy,
            c("quarter"): q,
        })
        for kind, amount, suffix in ((100000000, 300_000_000, "個人目標"), (100000002, 750_000_000, "部門目標")):
            target_name = f"FY{fy} Q{q} {suffix}"
            upsert_record(target_set, f"{c('crmsalestarget')}id", c("name"), target_name, {
                c("name"): target_name,
                c("targetamount"): amount,
                c("fiscalyear"): fy,
                c("quarter"): q,
                c("targettype"): kind,
                f"{P}_FiscalPeriodId@odata.bind": f"/{period_set}({pid})",
            })
        if start <= today <= end:
            current = (start, end)
    start, end = current or (today, today + timedelta(days=90))
    accounts = [
        {"name": "北海建設公社", "domain": "hokkai.example", "lastname": "田中", "firstname": "一郎", "email_name": "tanaka", "title": "工事企画課長", "city": "札幌市"},
        {"name": "東海港湾整備", "domain": "tokaiport.example", "lastname": "加藤", "firstname": "健太", "email_name": "kato", "title": "港湾整備担当", "city": "名古屋市"},
        {"name": "九州交通公社", "domain": "kyushu.example", "lastname": "中村", "firstname": "優", "email_name": "nakamura", "title": "道路計画課", "city": "福岡市"},
        {"name": "関東化学インフラ株式会社", "domain": "kanto-chemical.example", "lastname": "遠藤", "firstname": "美保", "email_name": "endo", "title": "設備技術部 マネージャー", "city": "川崎市"},
        {"name": "関西流域整備公社", "domain": "kansai-river.example", "lastname": "森", "firstname": "直樹", "email_name": "mori", "title": "河川施設整備課長", "city": "大阪市"},
        {"name": "豊橋都市開発", "domain": "toyohashi.example", "lastname": "鈴木", "firstname": "雅子", "email_name": "suzuki", "title": "建設部 部長", "city": "豊橋市"},
    ]
    account_rows: list[tuple[str, str]] = []
    for account in accounts:
        aid = upsert_record("accounts", "accountid", "name", account["name"], {
            "name": account["name"],
            "emailaddress1": f"info@{account['domain']}",
            "address1_city": account["city"],
        })
        contact_email = f"{account['email_name']}@{account['domain']}"
        cid = upsert_record("contacts", "contactid", "emailaddress1", contact_email, {
            "lastname": account["lastname"],
            "firstname": account["firstname"],
            "jobtitle": account["title"],
            "emailaddress1": contact_email,
            "parentcustomerid_account@odata.bind": f"/accounts({aid})",
        })
        account_rows.append((aid, cid))

    deal_specs = [
        ("横浜港湾改修工事 一式", 120_000_000, 100000002, 70, today + timedelta(days=17), "入札条件と仕様書の最終確認", 0),
        ("名古屋高架橋補修工事", 85_000_000, 100000001, 55, today + timedelta(days=24), "補修施工方法と工程案を発注者へ提示", 1),
        ("千葉物流センター新築 基礎・躯体", 210_000_000, 100000000, 35, today + timedelta(days=60), "発注者課題と予算レンジのヒアリング", 5),
        ("福岡浄水場更新工事", 65_000_000, 100000002, 75, today - timedelta(days=6), "決裁者への工期短縮案を提示", 2),
        ("小田原道路補修工事", 54_000_000, 100000003, 100, today - timedelta(days=11), "着工準備会議を設定", 5),
        ("宇都宮トンネル点検更新", 38_000_000, 100000004, 0, today - timedelta(days=31), "", 2),
        ("川崎化学工場 蒸留ユニット更新工事", 280_000_000, 100000002, 68, today + timedelta(days=27), "定修停止期間と切替工程を発注者レビューで確定", 3),
        ("大阪湾南護岸耐震補強工事", 92_000_000, 100000003, 100, today - timedelta(days=62), "施工ヤード確保会議", 4),
        ("長野水処理センター 設備更新工事", 110_000_000, 100000003, 100, today - timedelta(days=103), "VE提案書を着工版へ更新", 4),
        ("静岡臨海バース改良工事", 72_000_000, 100000004, 0, today - timedelta(days=47), "", 1),
        ("横須賀化学基地 配管更新工事", 148_000_000, 100000004, 0, today - timedelta(days=123), "", 3),
    ]
    descriptions = [
        "護岸改修、作業ヤード整備、夜間施工を含む一式案件。",
        "床版・支承・防水工を含む補修提案。",
        "大スパン倉庫の基礎・躯体・外構工事。",
        "既設設備の更新と暫定運転計画。",
        "道路補修の施工計画と交通規制を含む。",
        "競合の一括点検提案により失注。",
        "蒸留塔、配管ラック、熱交換器を含む設備更新。定修時の停止を最小化し、供給継続と施工安全を両立する必要がある。",
        "港湾護岸の耐震補強。潮位制約、漁港運用、夜間施工を3D施工手順で説明して受注。",
        "既設設備を止めずにポンプ、配管、計装を段階更新。運転部門と施工部門の停止条件を先に合意して受注。",
        "基礎杭の施工可否を優先せず価格案だけを提示し、競合の工程確実性が評価されて失注。",
        "高温配管の段階交換。停止時間は説明したが、仮設バイパスと品質試験の保証を示せず失注。",
    ]
    opportunity_ids: dict[str, tuple[str, str, str]] = {}
    for index, (name, amount, stage, probability, close, next_step, party_index) in enumerate(deal_specs):
        aid, cid = account_rows[party_index]
        item = {
            c("name"): name,
            c("amount"): amount,
            c("stage"): stage,
            c("probability"): probability,
            c("estimatedclosedate"): close.isoformat(),
            c("nextstep"): next_step,
            c("description"): descriptions[index],
            f"{c('accountid')}@odata.bind": f"/accounts({aid})",
            f"{c('contactid')}@odata.bind": f"/contacts({cid})",
        }
        if stage in (100000003, 100000004):
            item[c("actualclosedate")] = close.isoformat()
        oid = upsert_record(opp_set, f"{c('crmopportunity')}id", c("name"), name, item)
        opportunity_ids[name] = (oid, aid, cid)
        if stage not in (100000003, 100000004):
            activity_name = f"{name} 発注者打合せ"
            upsert_record(act_set, f"{c('crmactivity')}id", c("name"), activity_name, {
                c("name"): activity_name,
                c("type"): 100000003,
                c("status"): 100000000 if index in (2, 3) else 100000002,
                c("priority"): 100000000 if index == 3 else 100000001,
                c("duedate"): (datetime.now(timezone.utc) + timedelta(days=index - 2)).replace(microsecond=0).isoformat(),
                c("description"): next_step,
                f"{c('opportunityid')}@odata.bind": f"/{opp_set}({oid})",
                f"{c('accountid')}@odata.bind": f"/accounts({aid})",
                f"{c('contactid')}@odata.bind": f"/contacts({cid})",
            })

    lead_specs = [
        ("仙台駅周辺再開発 基礎工事", "東北都市再生株式会社", "lead-tohoku@example.com", 180_000_000, "JR仙台駅周辺の再開発。基礎杭と既設地下道の干渉確認が早期課題。"),
        ("福島水素供給設備 更新候補", "東北エネルギー基盤株式会社", "hydrogen@example.com", 240_000_000, "製造設備・配管・保安計画を一体で更新する候補。停止期間と消防審査が焦点。"),
        ("滋賀物流拠点 道路接続工事", "中部ロジスティクス開発", "shiga-road@example.com", 95_000_000, "物流拠点新設に伴う県道路線接続、夜間規制、切回しの仮説ヒアリングが必要。"),
    ]
    for name, company, email, estimate, description in lead_specs:
        upsert_record(lead_set, f"{c('crmlead')}id", c("name"), name, {
            c("name"): name,
            c("companyname"): company,
            c("email"): email,
            c("status"): 100000001,
            c("source"): 100000001,
            c("rating"): 100000001,
            c("estimatedvalue"): estimate,
            c("description"): description,
        })

    review_specs = [
        ("小田原道路補修工事", 11, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 夜間規制を2段階に分け、早期に交通管理者の合意を取ったため評価。価格差より工程確実性を優先した。\n再現ポイント: 発注者の規制条件を図面化 / 48時間以内に協力会社の夜間施工可否を確認 / 価格案と工程案を同時提示\n発注者の言葉: 工事そのものより、規制を守り切れるかを先に見せてもらえた\n次回へ: 規制条件レビューを初回提案の第1章に置く"),
        ("大阪湾南護岸耐震補強工事", 62, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 潮位・漁港運用・台風時の退避を、施工手順の3D画面で一度に説明できた。発注者の安全審査前に代替手順を提示した。\n再現ポイント: 制約条件を3Dで可視化 / 主案と安全側代替案を同時提示 / 現場代理人を初回から同席\n発注者の言葉: 条件が変わっても戻れる施工計画だと説明できた点が強い\n次回へ: 港湾・河川では潮位条件を提案初期に図示する"),
        ("長野水処理センター 設備更新工事", 103, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 運転部門の停止許容時間を先に確認し、切替・仮設・試運転のゲートを段階別に示した。夜間停止を8時間から5.5時間に短縮できた。\n再現ポイント: 既設停止時間をヒアリング / 運転責任者を見積前レビューへ参加させる / 仮設バイパス案を標準案と比較\n発注者の言葉: 設備だけでなく稼働継続まで考えた提案だった\n次回へ: プラント更新では初回30分を停止条件の棚卸しに使う"),
        ("宇都宮トンネル点検更新", 31, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 点検・補修・進捗報告を一つにせず、個別見積を順番に出した。競合の一括点検提案の方が管理負担が少ないと評価された。\n失注要因: 価値の全体像が遅かった / 点検後の補修判断フロー未提示 / 顧客側作業負担を定量化しなかった\n次回へ: 点検案件は検知から補修判断までを一つの運用フローとして提案する"),
        ("静岡臨海バース改良工事", 47, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 基礎杭の施工可否レビューを価格案の後に回したため、工程の確実性を示せなかった。\n失注要因: 構造・施工可否の確認が遅い / 予備工法を持ち込まなかった / 海象条件の代替案が不明\n次回へ: 港湾案件は土質・潮位・船舶運用のリスクレビューを価格案より先に設定する"),
        ("横須賀化学基地 配管更新工事", 123, "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 定修停止時間の数値だけを提示し、仮設バイパスの容量、切替後の品質試験、復旧判定者を確認していなかった。\n失注要因: 仮設配管の可否が未検証 / 停止短縮の根拠資料不足 / 試運転判定者が未設定\n次回へ: 定修案件は停止条件、仮設、試運転判定を1つの工程表にまとめる"),
    ]
    for deal_name, day_offset, description in review_specs:
        oid, aid, cid = opportunity_ids[deal_name]
        activity_name = f"【案件振り返り】{deal_name}"
        upsert_record(act_set, f"{c('crmactivity')}id", c("name"), activity_name, {
            c("name"): activity_name,
            c("type"): 100000003,
            c("status"): 100000002,
            c("priority"): 100000001,
            c("duedate"): datetime.combine(today - timedelta(days=day_offset), datetime.min.time(), timezone.utc).isoformat(),
            c("description"): description,
            f"{c('opportunityid')}@odata.bind": f"/{opp_set}({oid})",
            f"{c('accountid')}@odata.bind": f"/accounts({aid})",
            f"{c('contactid')}@odata.bind": f"/contacts({cid})",
        })

    kpi_name = f"FY{today.year if today.month >= start_month else today.year - 1} 建設営業KPI"
    upsert_record(kpi_set, f"{c('crmkpitarget')}id", c("name"), kpi_name, {
        c("name"): kpi_name,
        c("bidwinrate"): 35,
        c("proposalontimerate"): 95,
        c("preparationcompletionrate"): 90,
        c("leadtimedays"): 14,
        c("costvariancerate"): 3,
        c("clientvisitcount"): 12,
    })
    report_specs = [
        ("横浜港湾改修 発注者訪問", "横浜港湾改修工事 一式", 3, True, False, True, True, True, 2, 12, 2.1),
        ("名古屋高架橋 補修提案", "名古屋高架橋補修工事", 4, True, False, True, False, False, 1, 18, 4.6),
        ("川崎化学工場 定修条件ヒアリング", "川崎化学工場 蒸留ユニット更新工事", 1, True, False, False, False, True, 1, 9, 1.2),
        ("福岡浄水場 既設更新レビュー", "福岡浄水場更新工事", 2, True, False, True, True, True, 2, 13, 2.8),
    ]
    for title, deal_name, day_offset, bid, won, submitted, ontime, prepared, visits, lead_days, variance in report_specs:
        oid, aid, _cid = opportunity_ids[deal_name]
        upsert_record(report_set, f"{c('crmsalesreport')}id", c("name"), title, {
            c("name"): title,
            c("reportdate"): (today - timedelta(days=day_offset)).isoformat(),
            c("bidparticipated"): bid,
            c("bidwon"): won,
            c("proposalsubmitted"): submitted,
            c("proposalontime"): ontime,
            c("preparationcompleted"): prepared,
            c("clientvisitcount"): visits,
            c("leadtimedays"): lead_days,
            c("costvariancerate"): variance,
            c("description"): "発注者との確認事項、入札準備、協力会社見積の状況を営業日報として記録。",
            f"{c('opportunityid')}@odata.bind": f"/{opp_set}({oid})",
            f"{c('accountid')}@odata.bind": f"/accounts({aid})",
        })
    print("  + 合成デモデータ（会計期間・受注目標・KPI目標・発注者・担当者・案件・営業活動・営業日報）を投入しました")


def main() -> int:
    global BASE_LANG, LANGS
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="確認のみ（既定）")
    parser.add_argument("--apply", action="store_true", help="不足しているテーブル・列・参照を作成する")
    parser.add_argument("--seed-demo", action="store_true", help="合成デモデータを同名キーで冪等投入する（--apply と併用）")
    parser.add_argument("--fiscal-start-month", type=int, default=4, help="年度の開始月（既定 4）")
    args = parser.parse_args()

    print(f"対象: {os.getenv('DATAVERSE_URL')}  ソリューション: {SOLUTION}  接頭辞: {P}")
    if args.apply:
        BASE_LANG, LANGS = languages()
        apply()
        if args.seed_demo:
            seed_demo(args.fiscal_start_month)
    missing = check()
    report_counts()
    if missing:
        print("NG: 不足しているスキーマがあります（--apply で作成できます）")
        for item in missing:
            print(f"  - {item}")
        return 1
    print("OK: sales-crm が必要とするテーブル・列・参照がそろっています")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
