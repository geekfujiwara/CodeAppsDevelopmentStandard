import { PUBLISHER_PREFIX } from "@/config"
import { DataverseService, type DataverseRow } from "@/lib/dataverse-client"
import { num, str } from "@/lib/dataverse-fields"

const p = PUBLISHER_PREFIX || "geek"
export const EVAL_TOOL_EVENT_ENTITY_SET = `${p}_evaltoolevents`
export const EVAL_TOOL_EVENTS_KEY = ["eval-tool-events"]
const F = {
  id: `${p}_evaltooleventid`, agentKey: `${p}_agentkey`, turnName: `${p}_turnname`,
  toolCallId: `${p}_toolcallid`, ordinal: `${p}_ordinal`, server: `${p}_server`,
  toolName: `${p}_toolname`, startedOn: `${p}_startedon`, completedOn: `${p}_completedon`,
  durationMs: `${p}_durationms`, status: `${p}_status`, errorClass: `${p}_errorclass`,
  retryOf: `${p}_retryof`, attempt: `${p}_attempt`, argumentHash: `${p}_argumenthash`,
  argumentPreview: `${p}_argumentpreview`, resultSummary: `${p}_resultsummary`,
  fallbackFrom: `${p}_fallbackfrom`, fallbackTo: `${p}_fallbackto`,
  wasNecessary: `${p}_wasnecessary`, wasteCategory: `${p}_wastecategory`,
  wasteReason: `${p}_wastereason`,
} as const

export type EvalToolEvent = {
  id: string; agentKey: string; turnName: string; toolCallId: string; ordinal: number | null;
  server: string; toolName: string; startedOn: string; completedOn: string;
  durationMs: number | null; status: number | null; errorClass: string; retryOf: string;
  attempt: number | null; argumentHash: string; argumentPreview: string;
  resultSummary: string; fallbackFrom: string; fallbackTo: string;
  wasNecessary: number | null; wasteCategory: number | null; wasteReason: string;
}
export const toolStatusLabel = (value: number | null) =>
  ({1:"待機",2:"成功",3:"失敗",4:"取消",5:"拒否"} as Record<number,string>)[value ?? 0] ?? "不明"
export const wasteLabel = (value: number | null) =>
  ({1:"なし",2:"重複",3:"不適切なツール",4:"再試行",5:"事前条件不足",6:"ポリシー拒否",7:"不明"} as Record<number,string>)[value ?? 0] ?? "未分析"
function toToolEvent(row: DataverseRow): EvalToolEvent {
  return {
    id: str(row,F.id), agentKey:str(row,F.agentKey), turnName:str(row,F.turnName),
    toolCallId:str(row,F.toolCallId), ordinal:num(row,F.ordinal), server:str(row,F.server),
    toolName:str(row,F.toolName), startedOn:str(row,F.startedOn), completedOn:str(row,F.completedOn),
    durationMs:num(row,F.durationMs), status:num(row,F.status), errorClass:str(row,F.errorClass),
    retryOf:str(row,F.retryOf), attempt:num(row,F.attempt), argumentHash:str(row,F.argumentHash),
    argumentPreview:str(row,F.argumentPreview), resultSummary:str(row,F.resultSummary),
    fallbackFrom:str(row,F.fallbackFrom), fallbackTo:str(row,F.fallbackTo),
    wasNecessary:num(row,F.wasNecessary), wasteCategory:num(row,F.wasteCategory),
    wasteReason:str(row,F.wasteReason),
  }
}
export async function listEvalToolEvents(): Promise<EvalToolEvent[]> {
  const rows = await DataverseService.ListRecords(EVAL_TOOL_EVENT_ENTITY_SET, {
    select: Object.values(F), orderBy: `${F.startedOn} desc`, top: 1_000,
  })
  return rows.map(toToolEvent)
}
