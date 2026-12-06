import { createRecord, deleteRecord, getRecord, isDemoMode, listRecords, updateRecord, type DataverseRow } from "@/lib/dataverse-client"
import { ActivityStatus, ActivityType, col, ENTITIES, OpportunityStage, TargetType, type EntityDef, type EntityKey, type FieldDef } from "@/crm/schema"

export type FormValue = string | number | boolean | null
export type FormValues = Record<string, FormValue>

export const lookupKey = (field: string) => `_${field}_value`

const str = (v: unknown) => (typeof v === "string" && v.length > 0 ? v : undefined)
const num = (v: unknown) => (typeof v === "number" ? v : undefined)

export function formatted(row: DataverseRow, key: string): string | undefined {
  return str(row[`${key}@OData.Community.Display.V1.FormattedValue`])
}

export function displayValue(row: DataverseRow, field: FieldDef): string {
  const key = field.type === "lookup" ? lookupKey(field.name) : field.name
  if (field.type === "picklist") {
    const value = num(row[field.name])
    return field.options?.find((option) => option.value === value)?.label ?? (row[field.name] == null ? "" : String(row[field.name]))
  }
  return formatted(row, key) ?? (row[key] == null ? "" : String(row[key]))
}

function selectFor(def: EntityDef): string[] {
  const fields = def.fields.map((f) => (f.type === "lookup" ? lookupKey(f.name) : f.name))
  return [def.idField, ...fields, ...(def.ownerScoped ? ["_ownerid_value"] : []), "createdon", "modifiedon"]
}

export async function listEntity(def: EntityDef): Promise<DataverseRow[]> {
  if (isDemoMode) return [...(DEMO_ROWS[def.key] ?? [])]
  return listRecords(def.entitySet, { select: selectFor(def), orderby: def.orderby })
}

export async function getEntity(def: EntityDef, id: string): Promise<DataverseRow> {
  if (isDemoMode) {
    const row = (DEMO_ROWS[def.key] ?? []).find((item) => String(item[def.idField]) === id)
    if (!row) throw new Error("指定されたレコードが見つかりません")
    return { ...row }
  }
  return getRecord(def.entitySet, id, selectFor(def))
}

export async function removeEntity(def: EntityDef, id: string): Promise<void> {
  if (isDemoMode) {
    const rows = DEMO_ROWS[def.key]
    if (!rows) return
    const index = rows.findIndex((item) => String(item[def.idField]) === id)
    if (index >= 0) rows.splice(index, 1)
    return
  }
  await deleteRecord(def.entitySet, id)
}

export function toFormValues(def: EntityDef, row?: DataverseRow): FormValues {
  const values: FormValues = {}
  for (const field of def.fields) {
    const raw = row?.[field.type === "lookup" ? lookupKey(field.name) : field.name]
    if (raw == null) values[field.name] = field.type === "boolean" ? false : null
    else if (field.type === "date") values[field.name] = String(raw).slice(0, 10)
    else if (field.type === "datetime") values[field.name] = toLocalInput(String(raw))
    else values[field.name] = raw as FormValue
  }
  return values
}

function toLocalInput(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ""
  const pad = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toBody(def: EntityDef, values: FormValues, isCreate: boolean): DataverseRow {
  const body: DataverseRow = {}
  for (const field of def.fields) {
    if (field.readOnly || !(field.name in values)) continue
    const value = values[field.name]
    const empty = value === null || value === ""
    if (field.type === "lookup") {
      // 既存の参照解除は $ref の DELETE が必要なため、空欄の更新は送らない
      if (!empty && field.nav && field.target) body[`${field.nav}@odata.bind`] = `/${ENTITIES[field.target].entitySet}(${value})`
      continue
    }
    if (empty) {
      if (!isCreate) body[field.name] = null
      continue
    }
    if (field.type === "money" || field.type === "number" || field.type === "picklist") body[field.name] = Number(value)
    else if (field.type === "datetime") body[field.name] = new Date(String(value)).toISOString()
    else body[field.name] = value
  }
  return body
}

export function missingRequired(def: EntityDef, values: FormValues): string[] {
  return def.fields.filter((f) => f.required && !f.readOnly && (values[f.name] === null || values[f.name] === "")).map((f) => f.label)
}

export async function saveEntity(def: EntityDef, values: FormValues, id?: string): Promise<void> {
  if (isDemoMode) {
    const rows = DEMO_ROWS[def.key] ?? (DEMO_ROWS[def.key] = [])
    let row: DataverseRow | undefined
    if (id) {
      row = rows.find((item) => String(item[def.idField]) === id)
      if (!row) throw new Error("更新対象のレコードが見つかりません")
    } else {
      row = {
        [def.idField]: `${def.key}-${Date.now()}`,
        createdon: new Date().toISOString(),
      }
      if (def.ownerScoped) row._ownerid_value = "user-1"
      rows.unshift(row)
    }
    for (const field of def.fields) {
      if (field.readOnly || !(field.name in values)) continue
      const value = values[field.name]
      if (value === null || value === "") {
        row[field.name] = null
        if (field.type === "lookup") delete row[lookupKey(field.name)]
      } else if (field.type === "lookup") {
        row[lookupKey(field.name)] = String(value)
      } else if (field.type === "money" || field.type === "number" || field.type === "picklist") {
        row[field.name] = Number(value)
      } else if (field.type === "datetime") {
        row[field.name] = new Date(String(value)).toISOString()
      } else {
        row[field.name] = value
      }
    }
    row.modifiedon = new Date().toISOString()
    return
  }
  if (id) await updateRecord(def.entitySet, id, toBody(def, values, false))
  else await createRecord(def.entitySet, toBody(def, values, true))
}

// ── 集計用の型付きモデル ────────────────────────────────────

export interface Opportunity {
  id: string; name: string; accountId?: string; contactId?: string; stage?: number
  amount: number; probability: number; closeDate?: string; actualCloseDate?: string
  nextStep?: string; description?: string; ownerId?: string; modifiedOn?: string
}
export interface Activity {
  id: string; name: string; type?: number; status?: number; dueDate?: string
  opportunityId?: string; accountId?: string; contactId?: string; description?: string
  ownerId?: string; createdOn?: string; modifiedOn?: string
}
export interface Target { id: string; name: string; amount: number; fiscalYear: number; quarter: number; type?: number; periodId?: string; ownerId?: string }
export interface Period { id: string; name: string; start: string; end: string; fiscalYear: number; quarter: number }
export interface User { id: string; name: string; email?: string; managerId?: string; entraId?: string }
export interface Party { id: string; name: string; email?: string; accountId?: string }

const DEMO_ROWS: Record<EntityKey, DataverseRow[]> = {
  kpiTarget: [
    {
      [ENTITIES.kpiTarget.idField]: "kpi-target-1",
      [col("name")]: "2026年度 建設営業KPI",
      [col("bidwinrate")]: 35,
      [col("proposalontimerate")]: 95,
      [col("preparationcompletionrate")]: 90,
      [col("leadtimedays")]: 14,
      [col("costvariancerate")]: 3,
      [col("clientvisitcount")]: 12,
      _ownerid_value: "user-1",
      modifiedon: "2026-11-30T09:00:00Z",
    },
  ],
  dailyReport: [
    {
      [ENTITIES.dailyReport.idField]: "report-1",
      [col("name")]: "横浜港湾改修 発注者訪問",
      [col("reportdate")]: "2026-11-28",
      [lookupKey(col("opportunityid"))]: "opp-1",
      [lookupKey(col("accountid"))]: "acct-1",
      [col("bidparticipated")]: true,
      [col("bidwon")]: false,
      [col("proposalsubmitted")]: true,
      [col("proposalontime")]: true,
      [col("preparationcompleted")]: true,
      [col("clientvisitcount")]: 2,
      [col("leadtimedays")]: 12,
      [col("costvariancerate")]: 2.1,
      [col("description")]: "仕様書の差分を発注者と確認。協力会社見積の期限を再調整。",
      _ownerid_value: "user-1",
      createdon: "2026-11-28T16:00:00Z",
    },
    {
      [ENTITIES.dailyReport.idField]: "report-2",
      [col("name")]: "名古屋高架橋 補修提案",
      [col("reportdate")]: "2026-11-27",
      [lookupKey(col("opportunityid"))]: "opp-2",
      [lookupKey(col("accountid"))]: "acct-3",
      [col("bidparticipated")]: true,
      [col("bidwon")]: false,
      [col("proposalsubmitted")]: true,
      [col("proposalontime")]: false,
      [col("preparationcompleted")]: false,
      [col("clientvisitcount")]: 1,
      [col("leadtimedays")]: 18,
      [col("costvariancerate")]: 4.6,
      [col("description")]: "補修施工方法のレビューが追加。協力会社との見積調整が必要。",
      _ownerid_value: "user-1",
      createdon: "2026-11-27T17:30:00Z",
    },
  ],
  period: [
    {
      [ENTITIES.period.idField]: "period-q4",
      [col("name")]: "2026年度 第4四半期",
      [col("startdate")]: "2026-10-01",
      [col("enddate")]: "2026-12-31",
      [col("fiscalyear")]: 2026,
      [col("quarter")]: 4,
    },
    {
      [ENTITIES.period.idField]: "period-q1",
      [col("name")]: "2027年度 第1四半期",
      [col("startdate")]: "2027-01-01",
      [col("enddate")]: "2027-03-31",
      [col("fiscalyear")]: 2027,
      [col("quarter")]: 1,
    },
  ],
  target: [
    {
      [ENTITIES.target.idField]: "target-1",
      [col("name")]: "山田太郎 個人目標",
      [col("targettype")]: TargetType.Individual,
      [col("targetamount")]: 300000000,
      [col("fiscalyear")]: 2026,
      [col("quarter")]: 4,
      [lookupKey(col("fiscalperiodid"))]: "period-q4",
      _ownerid_value: "user-1",
    },
    {
      [ENTITIES.target.idField]: "target-2",
      [col("name")]: "佐藤花子 個人目標",
      [col("targettype")]: TargetType.Individual,
      [col("targetamount")]: 250000000,
      [col("fiscalyear")]: 2026,
      [col("quarter")]: 4,
      [lookupKey(col("fiscalperiodid"))]: "period-q4",
      _ownerid_value: "user-2",
    },
    {
      [ENTITIES.target.idField]: "target-3",
      [col("name")]: "鈴木健一 個人目標",
      [col("targettype")]: TargetType.Individual,
      [col("targetamount")]: 200000000,
      [col("fiscalyear")]: 2026,
      [col("quarter")]: 4,
      [lookupKey(col("fiscalperiodid"))]: "period-q4",
      _ownerid_value: "user-3",
    },
  ],
  account: [
    { accountid: "acct-1", name: "北海建設公社", telephone1: "011-000-1001", emailaddress1: "hokkai@example.com", address1_city: "札幌市" },
    { accountid: "acct-2", name: "豊橋都市開発", telephone1: "0532-00-1002", emailaddress1: "toyohashi@example.com", address1_city: "豊橋市" },
    { accountid: "acct-3", name: "東海港湾整備", telephone1: "052-000-1003", emailaddress1: "tokai-port@example.com", address1_city: "名古屋市" },
    { accountid: "acct-4", name: "九州交通公社", telephone1: "092-000-1004", emailaddress1: "kyushu@example.com", address1_city: "福岡市" },
    { accountid: "acct-5", name: "関東化学インフラ株式会社", telephone1: "044-000-1005", emailaddress1: "kanto-chemical@example.com", address1_city: "川崎市" },
    { accountid: "acct-6", name: "関西流域整備公社", telephone1: "06-0000-1006", emailaddress1: "kansai-river@example.com", address1_city: "大阪市" },
  ],
  contact: [
    { contactid: "contact-1", lastname: "田中", firstname: "一郎", fullname: "田中 一郎", parentcustomerid: "acct-1", _parentcustomerid_value: "acct-1", jobtitle: "工事企画課長", emailaddress1: "tanaka@example.com", telephone1: "090-1000-0001" },
    { contactid: "contact-2", lastname: "鈴木", firstname: "雅子", fullname: "鈴木 雅子", parentcustomerid: "acct-2", _parentcustomerid_value: "acct-2", jobtitle: "建設部 部長", emailaddress1: "suzuki@example.com", telephone1: "090-1000-0002" },
    { contactid: "contact-3", lastname: "加藤", firstname: "健太", fullname: "加藤 健太", parentcustomerid: "acct-3", _parentcustomerid_value: "acct-3", jobtitle: "港湾整備担当", emailaddress1: "kato@example.com", telephone1: "090-1000-0003" },
    { contactid: "contact-4", lastname: "中村", firstname: "優", fullname: "中村 優", parentcustomerid: "acct-4", _parentcustomerid_value: "acct-4", jobtitle: "道路計画課", emailaddress1: "nakamura@example.com", telephone1: "090-1000-0004" },
    { contactid: "contact-5", lastname: "遠藤", firstname: "美保", fullname: "遠藤 美保", parentcustomerid: "acct-5", _parentcustomerid_value: "acct-5", jobtitle: "設備技術部 マネージャー", emailaddress1: "endo@example.com", telephone1: "090-1000-0005" },
    { contactid: "contact-6", lastname: "森", firstname: "直樹", fullname: "森 直樹", parentcustomerid: "acct-6", _parentcustomerid_value: "acct-6", jobtitle: "河川施設整備課長", emailaddress1: "mori@example.com", telephone1: "090-1000-0006" },
  ],
  lead: [
    {
      [ENTITIES.lead.idField]: "lead-1",
      [col("name")]: "仙台駅周辺再開発 基礎工事",
      [col("companyname")]: "東北都市再生",
      [col("email")]: "lead@example.com",
      [col("status")]: 100000000,
      [col("source")]: 100000001,
      [col("rating")]: 100000000,
      [col("estimatedvalue")]: 180000000,
      createdon: "2026-11-28T09:00:00Z",
      _ownerid_value: "user-2",
    },
  ],
  opportunity: [
    {
      [ENTITIES.opportunity.idField]: "opp-1",
      [col("name")]: "横浜港湾改修工事 一式",
      [lookupKey(col("accountid"))]: "acct-1",
      [lookupKey(col("contactid"))]: "contact-1",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "北海建設公社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "田中 一郎",
      [col("stage")]: OpportunityStage.Negotiation,
      [col("amount")]: 120000000,
      [col("probability")]: 70,
      [col("estimatedclosedate")]: "2026-12-18",
      [col("nextstep")]: "入札条件と仕様書の最終確認",
      [col("description")]: "護岸改修、作業ヤード整備、夜間施工を含む一式案件。",
      _ownerid_value: "user-1",
      modifiedon: "2026-11-28T09:30:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-2",
      [col("name")]: "名古屋高架橋補修工事",
      [lookupKey(col("accountid"))]: "acct-3",
      [lookupKey(col("contactid"))]: "contact-3",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "東海港湾整備",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "加藤 健太",
      [col("stage")]: OpportunityStage.Proposal,
      [col("amount")]: 85000000,
      [col("probability")]: 55,
      [col("estimatedclosedate")]: "2026-12-25",
      [col("nextstep")]: "補修施工方法と工程案を発注者へ提示",
      [col("description")]: "床版・支承・防水工を含む補修提案。",
      _ownerid_value: "user-1",
      modifiedon: "2026-11-27T14:00:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-3",
      [col("name")]: "千葉物流センター新築 基礎・躯体",
      [lookupKey(col("accountid"))]: "acct-2",
      [lookupKey(col("contactid"))]: "contact-2",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "豊橋都市開発",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "鈴木 雅子",
      [col("stage")]: OpportunityStage.Prospect,
      [col("amount")]: 210000000,
      [col("probability")]: 35,
      [col("estimatedclosedate")]: "2027-01-30",
      [col("nextstep")]: "発注者課題と予算レンジのヒアリング",
      [col("description")]: "大スパン倉庫の基礎・躯体・外構工事。",
      _ownerid_value: "user-2",
      modifiedon: "2026-11-30T11:10:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-4",
      [col("name")]: "福岡浄水場更新工事",
      [lookupKey(col("accountid"))]: "acct-4",
      [lookupKey(col("contactid"))]: "contact-4",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "九州交通公社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "中村 優",
      [col("stage")]: OpportunityStage.Negotiation,
      [col("amount")]: 65000000,
      [col("probability")]: 75,
      [col("estimatedclosedate")]: "2026-11-25",
      [col("nextstep")]: "決裁者への工期短縮案を提示",
      [col("description")]: "既設設備の更新と暫定運転計画。",
      _ownerid_value: "user-2",
      modifiedon: "2026-11-15T16:20:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-5",
      [col("name")]: "小田原道路補修工事",
      [lookupKey(col("accountid"))]: "acct-2",
      [lookupKey(col("contactid"))]: "contact-2",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "豊橋都市開発",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "鈴木 雅子",
      [col("stage")]: OpportunityStage.Won,
      [col("amount")]: 54000000,
      [col("probability")]: 100,
      [col("estimatedclosedate")]: "2026-11-20",
      [col("actualclosedate")]: "2026-11-20",
      [col("nextstep")]: "着工準備会議を設定",
      _ownerid_value: "user-1",
      modifiedon: "2026-11-20T10:00:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-6",
      [col("name")]: "宇都宮トンネル点検更新",
      [lookupKey(col("accountid"))]: "acct-4",
      [lookupKey(col("contactid"))]: "contact-4",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "九州交通公社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "中村 優",
      [col("stage")]: OpportunityStage.Lost,
      [col("amount")]: 38000000,
      [col("probability")]: 0,
      [col("estimatedclosedate")]: "2026-10-31",
      [col("actualclosedate")]: "2026-10-31",
      [col("nextstep")]: "",
      [col("description")]: "競合の一括点検提案により失注。",
      _ownerid_value: "user-3",
      modifiedon: "2026-10-31T18:00:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-7",
      [col("name")]: "川崎化学工場 蒸留ユニット更新工事",
      [lookupKey(col("accountid"))]: "acct-5",
      [lookupKey(col("contactid"))]: "contact-5",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "関東化学インフラ株式会社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "遠藤 美保",
      [col("stage")]: OpportunityStage.Negotiation,
      [col("amount")]: 280000000,
      [col("probability")]: 68,
      [col("estimatedclosedate")]: "2026-12-28",
      [col("nextstep")]: "定修停止期間と切替工程を発注者レビューで確定",
      [col("description")]: "蒸留塔、配管ラック、熱交換器を含む設備更新。定修時の既設停止を最小化し、供給継続と施工安全を両立する必要がある。",
      _ownerid_value: "user-1",
      modifiedon: "2026-11-30T15:45:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-8",
      [col("name")]: "大阪湾南護岸耐震補強工事",
      [lookupKey(col("accountid"))]: "acct-6",
      [lookupKey(col("contactid"))]: "contact-6",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "関西流域整備公社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "森 直樹",
      [col("stage")]: OpportunityStage.Won,
      [col("amount")]: 92000000,
      [col("probability")]: 100,
      [col("estimatedclosedate")]: "2026-09-30",
      [col("actualclosedate")]: "2026-09-30",
      [col("nextstep")]: "施工ヤード確保会議",
      [col("description")]: "港湾護岸の耐震補強。潮位制約、漁港運用、夜間施工を3D施工手順で説明して受注。",
      _ownerid_value: "user-1",
      modifiedon: "2026-09-30T17:15:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-9",
      [col("name")]: "長野水処理センター 設備更新工事",
      [lookupKey(col("accountid"))]: "acct-6",
      [lookupKey(col("contactid"))]: "contact-6",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "関西流域整備公社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "森 直樹",
      [col("stage")]: OpportunityStage.Won,
      [col("amount")]: 110000000,
      [col("probability")]: 100,
      [col("estimatedclosedate")]: "2026-08-20",
      [col("actualclosedate")]: "2026-08-20",
      [col("nextstep")]: "VE提案書を着工版へ更新",
      [col("description")]: "既設設備を止めずにポンプ、配管、計装を段階更新。運転部門と施工部門の停止条件を先に合意して受注。",
      _ownerid_value: "user-1",
      modifiedon: "2026-08-20T12:30:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-10",
      [col("name")]: "静岡臨海バース改良工事",
      [lookupKey(col("accountid"))]: "acct-3",
      [lookupKey(col("contactid"))]: "contact-3",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "東海港湾整備",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "加藤 健太",
      [col("stage")]: OpportunityStage.Lost,
      [col("amount")]: 72000000,
      [col("probability")]: 0,
      [col("estimatedclosedate")]: "2026-10-15",
      [col("actualclosedate")]: "2026-10-15",
      [col("nextstep")]: "",
      [col("description")]: "基礎杭の施工可否を優先せず価格案だけを提示し、競合の工程確実性が評価されて失注。",
      _ownerid_value: "user-2",
      modifiedon: "2026-10-15T18:10:00Z",
    },
    {
      [ENTITIES.opportunity.idField]: "opp-11",
      [col("name")]: "横須賀化学基地 配管更新工事",
      [lookupKey(col("accountid"))]: "acct-5",
      [lookupKey(col("contactid"))]: "contact-5",
      [`${lookupKey(col("accountid"))}@OData.Community.Display.V1.FormattedValue`]: "関東化学インフラ株式会社",
      [`${lookupKey(col("contactid"))}@OData.Community.Display.V1.FormattedValue`]: "遠藤 美保",
      [col("stage")]: OpportunityStage.Lost,
      [col("amount")]: 148000000,
      [col("probability")]: 0,
      [col("estimatedclosedate")]: "2026-07-31",
      [col("actualclosedate")]: "2026-07-31",
      [col("nextstep")]: "",
      [col("description")]: "高温配管の段階交換。停止時間を短縮できると説明したが、仮設バイパスと品質試験の保証を示せず失注。",
      _ownerid_value: "user-1",
      modifiedon: "2026-07-31T17:00:00Z",
    },
  ],
  activity: [
    {
      [ENTITIES.activity.idField]: "activity-1",
      [col("name")]: "横浜港湾改修 発注者打合せ",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("duedate")]: "2026-12-02T10:00:00",
      [lookupKey(col("opportunityid"))]: "opp-1",
      [lookupKey(col("accountid"))]: "acct-1",
      [lookupKey(col("contactid"))]: "contact-1",
      [col("description")]: "仕様書の差分と提出期限を確認。",
      _ownerid_value: "user-1",
      createdon: "2026-11-20T09:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-2",
      [col("name")]: "名古屋高架橋 補修提案レビュー",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.InProgress,
      [col("duedate")]: "2026-12-03T15:00:00",
      [lookupKey(col("opportunityid"))]: "opp-2",
      [lookupKey(col("accountid"))]: "acct-3",
      [lookupKey(col("contactid"))]: "contact-3",
      _ownerid_value: "user-1",
      createdon: "2026-11-26T09:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-3",
      [col("name")]: "千葉物流センター ヒアリング準備",
      [col("type")]: ActivityType.Task,
      [col("status")]: ActivityStatus.NotStarted,
      [col("duedate")]: "2026-11-28T17:00:00",
      [lookupKey(col("opportunityid"))]: "opp-3",
      [lookupKey(col("accountid"))]: "acct-2",
      [lookupKey(col("contactid"))]: "contact-2",
      _ownerid_value: "user-2",
      createdon: "2026-11-21T09:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-4",
      [col("name")]: "福岡浄水場 工期短縮案の提出",
      [col("type")]: ActivityType.Task,
      [col("status")]: ActivityStatus.NotStarted,
      [col("duedate")]: "2026-11-20T17:00:00",
      [lookupKey(col("opportunityid"))]: "opp-4",
      [lookupKey(col("accountid"))]: "acct-4",
      [lookupKey(col("contactid"))]: "contact-4",
      _ownerid_value: "user-2",
      createdon: "2026-11-18T09:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-5",
      [col("name")]: "川崎化学工場 定修停止計画レビュー",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.InProgress,
      [col("priority")]: 100000000,
      [col("duedate")]: "2026-12-04T14:00:00",
      [lookupKey(col("opportunityid"))]: "opp-7",
      [lookupKey(col("accountid"))]: "acct-5",
      [lookupKey(col("contactid"))]: "contact-5",
      [col("description")]: "運転責任者と工事部が、停止時間・バイパス・品質確認の順序をレビューする。3D工程と切替チェックリストを持参。",
      _ownerid_value: "user-1",
      createdon: "2026-11-30T10:10:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-6",
      [col("name")]: "【案件振り返り】小田原道路補修工事",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-11-20T16:00:00",
      [lookupKey(col("opportunityid"))]: "opp-5",
      [lookupKey(col("accountid"))]: "acct-2",
      [lookupKey(col("contactid"))]: "contact-2",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 夜間規制を2段階に分け、早期に交通管理者の合意を取ったため評価。価格差より工程確実性を優先した。\n再現ポイント: 発注者の規制条件を図面化 / 48時間以内に協力会社の夜間施工可否を確認 / 価格案と工程案を同時提示\n発注者の言葉: 工事そのものより、規制を守り切れるかを先に見せてもらえた\n次回へ: 規制条件レビューを初回提案の第1章に置く",
      _ownerid_value: "user-1",
      createdon: "2026-11-21T08:45:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-7",
      [col("name")]: "【案件振り返り】大阪湾南護岸耐震補強工事",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-09-30T15:30:00",
      [lookupKey(col("opportunityid"))]: "opp-8",
      [lookupKey(col("accountid"))]: "acct-6",
      [lookupKey(col("contactid"))]: "contact-6",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 潮位・漁港運用・台風時の退避を、施工手順の3D画面で一度に説明できた。発注者の安全審査前に代替手順を提示した。\n再現ポイント: 制約条件を3Dで可視化 / 主案と安全側代替案を同時提示 / 現場代理人を初回から同席\n発注者の言葉: 条件が変わっても戻れる施工計画だと説明できた点が強い\n次回へ: 港湾・河川では潮位条件を提案初期に図示する",
      _ownerid_value: "user-1",
      createdon: "2026-10-01T09:10:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-8",
      [col("name")]: "【案件振り返り】長野水処理センター設備更新",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-08-20T14:00:00",
      [lookupKey(col("opportunityid"))]: "opp-9",
      [lookupKey(col("accountid"))]: "acct-6",
      [lookupKey(col("contactid"))]: "contact-6",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 受注\n理由: 運転部門の停止許容時間を先に確認し、切替・仮設・試運転のゲートを段階別に示した。夜間停止を8時間から5.5時間に短縮できた。\n再現ポイント: 既設停止時間をヒアリング / 運転責任者を見積前レビューへ参加させる / 仮設バイパス案を標準案と比較\n発注者の言葉: 設備だけでなく稼働継続まで考えた提案だった\n次回へ: プラント更新では初回30分を停止条件の棚卸しに使う",
      _ownerid_value: "user-1",
      createdon: "2026-08-21T08:30:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-9",
      [col("name")]: "【案件振り返り】宇都宮トンネル点検更新",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-10-31T17:00:00",
      [lookupKey(col("opportunityid"))]: "opp-6",
      [lookupKey(col("accountid"))]: "acct-4",
      [lookupKey(col("contactid"))]: "contact-4",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 点検・補修・進捗報告を一つにせず、個別見積を順番に出した。競合の一括点検提案の方が管理負担が少ないと評価された。\n失注要因: 価値の全体像が遅かった / 点検後の補修判断フロー未提示 / 顧客側作業負担を定量化しなかった\n次回へ: 点検案件は検知から補修判断までを一つの運用フローとして提案する",
      _ownerid_value: "user-3",
      createdon: "2026-11-01T09:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-10",
      [col("name")]: "【案件振り返り】静岡臨海バース改良工事",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-10-15T17:00:00",
      [lookupKey(col("opportunityid"))]: "opp-10",
      [lookupKey(col("accountid"))]: "acct-3",
      [lookupKey(col("contactid"))]: "contact-3",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 基礎杭の施工可否レビューを価格案の後に回したため、工程の確実性を示せなかった。\n失注要因: 構造・施工可否の確認が遅い / 予備工法を持ち込まなかった / 海象条件の代替案が不明\n次回へ: 港湾案件は土質・潮位・船舶運用のリスクレビューを価格案より先に設定する",
      _ownerid_value: "user-2",
      createdon: "2026-10-16T10:00:00Z",
    },
    {
      [ENTITIES.activity.idField]: "activity-11",
      [col("name")]: "【案件振り返り】横須賀化学基地 配管更新",
      [col("type")]: ActivityType.Meeting,
      [col("status")]: ActivityStatus.Completed,
      [col("priority")]: 100000001,
      [col("duedate")]: "2026-07-31T15:00:00",
      [lookupKey(col("opportunityid"))]: "opp-11",
      [lookupKey(col("accountid"))]: "acct-5",
      [lookupKey(col("contactid"))]: "contact-5",
      [col("description")]: "【Cowork案件振り返り】\n出典: Teams会議トランスクリプト\n結果: 失注\n理由: 定修停止時間の数値だけを提示し、仮設バイパスの容量、切替後の品質試験、復旧判定者を確認していなかった。\n失注要因: 仮設配管の可否が未検証 / 停止短縮の根拠資料不足 / 試運転判定者が未設定\n次回へ: 定修案件は停止条件、仮設、試運転判定を1つの工程表にまとめる",
      _ownerid_value: "user-1",
      createdon: "2026-08-01T08:20:00Z",
    },
  ],
}

const toOpportunity = (r: DataverseRow): Opportunity => ({
  id: String(r[ENTITIES.opportunity.idField]), name: str(r[col("name")]) ?? "(無題)",
  accountId: str(r[lookupKey(col("accountid"))]), contactId: str(r[lookupKey(col("contactid"))]),
  stage: num(r[col("stage")]), amount: num(r[col("amount")]) ?? 0, probability: num(r[col("probability")]) ?? 0,
  closeDate: str(r[col("estimatedclosedate")]), actualCloseDate: str(r[col("actualclosedate")]),
  nextStep: str(r[col("nextstep")]), description: str(r[col("description")]),
  ownerId: str(r._ownerid_value), modifiedOn: str(r.modifiedon),
})

const toActivity = (r: DataverseRow): Activity => ({
  id: String(r[ENTITIES.activity.idField]), name: str(r[col("name")]) ?? "(無題)",
  type: num(r[col("type")]), status: num(r[col("status")]), dueDate: str(r[col("duedate")]),
  opportunityId: str(r[lookupKey(col("opportunityid"))]), accountId: str(r[lookupKey(col("accountid"))]),
  contactId: str(r[lookupKey(col("contactid"))]), description: str(r[col("description")]),
  ownerId: str(r._ownerid_value), createdOn: str(r.createdon), modifiedOn: str(r.modifiedon),
})

export const loadOpportunities = async () => (await listEntity(ENTITIES.opportunity)).map(toOpportunity)
export const loadOpportunity = async (id: string) => toOpportunity(await getEntity(ENTITIES.opportunity, id))
export const loadActivities = async () => (await listEntity(ENTITIES.activity)).map(toActivity)

export async function loadTargets(): Promise<Target[]> {
  return (await listEntity(ENTITIES.target)).map((r) => ({
    id: String(r[ENTITIES.target.idField]), name: str(r[col("name")]) ?? "",
    amount: num(r[col("targetamount")]) ?? 0, fiscalYear: num(r[col("fiscalyear")]) ?? 0, quarter: num(r[col("quarter")]) ?? 0,
    type: num(r[col("targettype")]), periodId: str(r[lookupKey(col("fiscalperiodid"))]), ownerId: str(r._ownerid_value),
  }))
}

export async function loadPeriods(): Promise<Period[]> {
  return (await listEntity(ENTITIES.period)).map((r) => ({
    id: String(r[ENTITIES.period.idField]), name: str(r[col("name")]) ?? "",
    start: String(r[col("startdate")] ?? "").slice(0, 10), end: String(r[col("enddate")] ?? "").slice(0, 10),
    fiscalYear: num(r[col("fiscalyear")]) ?? 0, quarter: num(r[col("quarter")]) ?? 0,
  }))
}

export async function loadAccounts(): Promise<Party[]> {
  if (isDemoMode) {
    return (DEMO_ROWS.account ?? []).map((r) => ({
      id: String(r.accountid),
      name: str(r.name) ?? "",
      email: str(r.emailaddress1),
    }))
  }
  const rows = await listRecords("accounts", { select: ["accountid", "name", "emailaddress1"], orderby: "name asc" })
  return rows.map((r) => ({ id: String(r.accountid), name: str(r.name) ?? "", email: str(r.emailaddress1) }))
}

export async function loadContacts(): Promise<Party[]> {
  if (isDemoMode) {
    return (DEMO_ROWS.contact ?? []).map((r) => ({
      id: String(r.contactid),
      name: str(r.fullname) ?? "",
      email: str(r.emailaddress1),
      accountId: str(r._parentcustomerid_value),
    }))
  }
  const rows = await listRecords("contacts", { select: ["contactid", "fullname", "emailaddress1", "_parentcustomerid_value"], orderby: "fullname asc" })
  return rows.map((r) => ({ id: String(r.contactid), name: str(r.fullname) ?? "", email: str(r.emailaddress1), accountId: str(r._parentcustomerid_value) }))
}

export async function loadUsers(): Promise<User[]> {
  if (isDemoMode) {
    return [
      { id: "user-1", name: "山田 太郎", email: "yamada@example.com", entraId: "demo-user" },
      { id: "user-2", name: "佐藤 花子", email: "sato@example.com", managerId: "user-1", entraId: "demo-user-2" },
      { id: "user-3", name: "鈴木 健一", email: "suzuki@example.com", managerId: "user-1", entraId: "demo-user-3" },
    ]
  }
  const rows = await listRecords("systemusers", {
    select: ["systemuserid", "fullname", "internalemailaddress", "_parentsystemuserid_value", "azureactivedirectoryobjectid"],
  })
  return rows.map((r) => ({
    id: String(r.systemuserid), name: str(r.fullname) ?? "", email: str(r.internalemailaddress),
    managerId: str(r._parentsystemuserid_value), entraId: str(r.azureactivedirectoryobjectid),
  }))
}

export async function updateOpportunity(id: string, body: DataverseRow): Promise<void> {
  if (isDemoMode) {
    const row = DEMO_ROWS.opportunity.find((item) => String(item[ENTITIES.opportunity.idField]) === id)
    if (!row) throw new Error("更新対象の案件が見つかりません")
    Object.assign(row, body)
    row.modifiedon = new Date().toISOString()
    return
  }
  await updateRecord(ENTITIES.opportunity.entitySet, id, body)
}

export async function updateActivity(id: string, body: DataverseRow): Promise<void> {
  if (isDemoMode) {
    const row = DEMO_ROWS.activity.find((item) => String(item[ENTITIES.activity.idField]) === id)
    if (!row) throw new Error("更新対象の活動が見つかりません")
    Object.assign(row, body)
    row.modifiedon = new Date().toISOString()
    return
  }
  await updateRecord(ENTITIES.activity.entitySet, id, body)
}
