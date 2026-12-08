import { getContext } from "@microsoft/power-apps/app"
import { MicrosoftDataverseService } from "@/generated/services/MicrosoftDataverseService"

// add-data-source で生成される単一・非型付けサービスの薄いラッパー。
// organization を省略すると Invalid organization URL 'null' provided で失敗するため、
// 常に *WithOrganization 系を使う。

const PREFER = "return=representation"
const READ_PREFER = 'odata.include-annotations="*"'
const ACCEPT = "application/json"

export type DataverseRow = Record<string, unknown>

let cachedOrgUrl: string | undefined

async function getOrgUrl(): Promise<string> {
  if (cachedOrgUrl) return cachedOrgUrl
  const ctx = await getContext()
  const orgUrl = ctx.app.dataverseOrgUrl
  if (!orgUrl) throw new Error("Dataverse org URL を取得できません。")
  cachedOrgUrl = orgUrl
  return orgUrl
}

function unwrap<T>(result: { success?: boolean; data?: T; error?: { message?: string } }): T {
  if (result.success === false) {
    throw new Error(result.error?.message ?? "Unknown Dataverse connector error")
  }
  return result.data as T
}

export type ListOptions = {
  select?: string[]
  filter?: string
  orderBy?: string
  top?: number
  skipToken?: string
}

export type ListPage = {
  value: DataverseRow[]
  nextToken?: string
  count?: number
}

function skipTokenOf(nextLink: string | undefined): string | undefined {
  if (!nextLink) return undefined
  try {
    return new URL(nextLink).searchParams.get("$skiptoken") ?? undefined
  } catch {
    return undefined
  }
}

export const DataverseService = {
  async ListRecordsPage(entityName: string, options: ListOptions = {}): Promise<ListPage> {
    const org = await getOrgUrl()
    const result = await MicrosoftDataverseService.ListRecordsWithOrganization(
      org,
      entityName,
      READ_PREFER,
      ACCEPT,
      undefined,
      undefined,
      options.select?.join(","),
      options.filter,
      options.orderBy,
      undefined,
      undefined,
      options.top,
      options.skipToken,
    )
    const data = unwrap<{ value?: DataverseRow[]; "@odata.nextLink"?: string; "@odata.count"?: number }>(
      result,
    )
    return {
      value: data.value ?? [],
      nextToken: skipTokenOf(data["@odata.nextLink"]),
      count: data["@odata.count"],
    }
  },
  async ListRecords(entityName: string, options: ListOptions = {}) {
    const page = await this.ListRecordsPage(entityName, options)
    return page.value
  },
  async ListAllRecords(entityName: string, options: ListOptions = {}, maxRows = 50_000) {
    const rows: DataverseRow[] = []
    let skipToken = options.skipToken
    while (rows.length < maxRows) {
      const page = await this.ListRecordsPage(entityName, {
        ...options,
        top: Math.min(options.top ?? 1_000, maxRows - rows.length),
        skipToken,
      })
      rows.push(...page.value)
      if (!page.nextToken || page.value.length === 0) break
      if (skipToken === page.nextToken) throw new Error("Dataverse paging returned the same skip token.")
      skipToken = page.nextToken
    }
    return rows
  },
  async GetItem(entityName: string, recordId: string, select?: string[]) {
    const org = await getOrgUrl()
    const result = await MicrosoftDataverseService.GetItemWithOrganization(
      READ_PREFER,
      ACCEPT,
      org,
      entityName,
      recordId,
      undefined,
      undefined,
      select?.join(","),
    )
    return unwrap<DataverseRow>(result)
  },
  async CreateRecord(entityName: string, body: DataverseRow) {
    const org = await getOrgUrl()
    const result = await MicrosoftDataverseService.CreateRecordWithOrganization(
      PREFER,
      ACCEPT,
      org,
      entityName,
      body,
    )
    return unwrap<void>(result)
  },
  async UpdateRecord(entityName: string, recordId: string, body: DataverseRow) {
    const org = await getOrgUrl()
    const result = await MicrosoftDataverseService.UpdateRecordWithOrganization(
      PREFER,
      ACCEPT,
      org,
      entityName,
      recordId,
      body,
    )
    return unwrap<DataverseRow>(result)
  },
  async DeleteRecord(entityName: string, recordId: string) {
    const org = await getOrgUrl()
    const result = await MicrosoftDataverseService.DeleteRecordWithOrganization(org, entityName, recordId)
    return unwrap<void>(result)
  },
}
