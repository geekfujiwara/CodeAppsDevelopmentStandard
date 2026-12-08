import { PUBLISHER_PREFIX } from "@/config"
import { DataverseService, type DataverseRow } from "@/lib/dataverse-client"
import { num, str } from "@/lib/dataverse-fields"

const p = PUBLISHER_PREFIX || "geek"
export const EVAL_CONVERSATION_ENTITY_SET = `${p}_evalconversations`
export const EVAL_CONVERSATIONS_KEY = ["eval-conversations"]
const F = {
  id: `${p}_evalconversationid`, name: `${p}_name`, agentKey: `${p}_agentkey`,
  conversationId: `${p}_conversationid`, title: `${p}_title`, intent: `${p}_intent`,
  actor: `${p}_actor`, source: `${p}_sourcekind`, startedOn: `${p}_startedon`,
  completedOn: `${p}_completedon`, turnCount: `${p}_turncount`, turnIds: `${p}_turnids`,
  stitchMethod: `${p}_stitchmethod`, stitchConfidence: `${p}_stitchconfidence`,
  stitchStatus: `${p}_stitchstatus`, stitchReason: `${p}_stitchreason`,
  summary: `${p}_summary`, outcome: `${p}_outcome`, totalTokens: `${p}_totaltokens`,
  costUsd: `${p}_costusd`, durationMs: `${p}_durationms`, artifactCount: `${p}_artifactcount`,
  reviewStatus: `${p}_reviewstatus`,
} as const

export type EvalConversation = {
  id: string; name: string; agentKey: string; conversationId: string; title: string;
  intent: string; actor: string; source: string; startedOn: string; completedOn: string;
  turnCount: number | null; turnNames: string[]; stitchMethod: string;
  stitchConfidence: number | null; stitchStatus: number | null; stitchReason: string;
  summary: string; outcome: string; totalTokens: number | null; costUsd: number | null;
  durationMs: number | null; artifactCount: number | null; reviewStatus: number | null;
}

function toConversation(row: DataverseRow): EvalConversation {
  let turnNames: string[] = []
  try {
    const parsed = JSON.parse(str(row, F.turnIds) || "[]")
    if (Array.isArray(parsed)) turnNames = parsed.map(String)
  } catch { turnNames = [] }
  return {
    id: str(row, F.id), name: str(row, F.name), agentKey: str(row, F.agentKey),
    conversationId: str(row, F.conversationId), title: str(row, F.title),
    intent: str(row, F.intent), actor: str(row, F.actor), source: str(row, F.source),
    startedOn: str(row, F.startedOn), completedOn: str(row, F.completedOn),
    turnCount: num(row, F.turnCount), turnNames, stitchMethod: str(row, F.stitchMethod),
    stitchConfidence: num(row, F.stitchConfidence), stitchStatus: num(row, F.stitchStatus),
    stitchReason: str(row, F.stitchReason), summary: str(row, F.summary),
    outcome: str(row, F.outcome), totalTokens: num(row, F.totalTokens),
    costUsd: num(row, F.costUsd), durationMs: num(row, F.durationMs),
    artifactCount: num(row, F.artifactCount), reviewStatus: num(row, F.reviewStatus),
  }
}

export async function listEvalConversations(): Promise<EvalConversation[]> {
  const rows = await DataverseService.ListRecords(EVAL_CONVERSATION_ENTITY_SET, {
    select: Object.values(F), orderBy: `${F.startedOn} desc`, top: 500,
  })
  return rows.map(toConversation)
}

export async function reviewConversation(id: string, accepted: boolean): Promise<void> {
  await DataverseService.UpdateRecord(EVAL_CONVERSATION_ENTITY_SET, id, {
    [F.stitchStatus]: accepted ? 2 : 3,
    [F.reviewStatus]: 2,
  })
}
