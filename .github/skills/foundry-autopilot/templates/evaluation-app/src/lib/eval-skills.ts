import { DataverseService, type DataverseRow } from "@/lib/dataverse-client"
import { PUBLISHER_PREFIX } from "@/config"
import { str, bool } from "@/lib/dataverse-fields"

const p = PUBLISHER_PREFIX || "geek"

export const SKILL_ENTITY_SET = `${p}_skills`

export const SKILLS_KEY = ["skills"]

export const SF = {
  id: `${p}_skillid`,
  name: `${p}_name`,
  agentKey: `${p}_agentkey`,
  skillKey: `${p}_skillkey`,
  title: `${p}_title`,
  summary: `${p}_summary`,
  body: `${p}_body`,
  builtIn: `${p}_builtin`,
  syncedOn: `${p}_syncedon`,
} as const

export type Skill = {
  id: string
  name: string
  agentKey: string
  skillKey: string
  title: string
  summary: string
  body: string
  builtIn: boolean
  syncedOn: string
}

function displaySummary(summary: string, body: string): string {
  const normalized = summary.trim()
  if (normalized && normalized !== "|" && normalized !== ">") return normalized
  const withoutFrontMatter = body.replace(/^---\s*\n[\s\S]*?\n---\s*\n/, "").trim()
  for (const paragraph of withoutFrontMatter.split(/\n\s*\n/)) {
    const value = paragraph
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith("#"))
      .join(" ")
      .trim()
    if (value) return value
  }
  return "説明はまだ同期されていません。"
}

function toSkill(row: DataverseRow): Skill {
  const body = str(row, SF.body)
  return {
    id: str(row, SF.id),
    name: str(row, SF.name),
    agentKey: str(row, SF.agentKey),
    skillKey: str(row, SF.skillKey),
    title: str(row, SF.title),
    summary: displaySummary(str(row, SF.summary), body),
    body,
    builtIn: bool(row, SF.builtIn),
    syncedOn: str(row, SF.syncedOn),
  }
}

export async function listSkills(): Promise<Skill[]> {
  const rows = await DataverseService.ListRecords(SKILL_ENTITY_SET, {
    select: Object.values(SF),
    orderBy: `${SF.name} asc`,
    top: 500,
  })
  return rows.map(toSkill)
}
