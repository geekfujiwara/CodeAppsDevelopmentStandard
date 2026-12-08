import { DataverseService, type DataverseRow } from "@/lib/dataverse-client"
import { PUBLISHER_PREFIX } from "@/config"
import { str, num } from "@/lib/dataverse-fields"

const p = PUBLISHER_PREFIX || "geek"

export const EVAL_JOB_ENTITY_SET = `${p}_evaljobs`

export const EVAL_JOBS_KEY = ["eval-jobs"]

export const JF = {
  id: `${p}_evaljobid`,
  name: `${p}_name`,
  status: `${p}_status`,
  scope: `${p}_scope`,
  agentKeys: `${p}_agentkeys`,
  ruleKeys: `${p}_rulekeys`,
  fromDate: `${p}_fromdate`,
  toDate: `${p}_todate`,
  requestedBy: `${p}_requestedby`,
  requestedOn: `${p}_requestedon`,
  startedOn: `${p}_startedon`,
  completedOn: `${p}_completedon`,
  targetCount: `${p}_targetcount`,
  doneCount: `${p}_donecount`,
  message: `${p}_message`,
  jobType: `${p}_jobtype`,
  processor: `${p}_processor`,
  sourceKind: `${p}_sourcekind`,
  idempotencyKey: `${p}_idempotencykey`,
  scopeIds: `${p}_scopeids`,
  attemptCount: `${p}_attemptcount`,
  maxAttempts: `${p}_maxattempts`,
  nextRetryOn: `${p}_nextretryon`,
  claimedBy: `${p}_claimedby`,
  heartbeatOn: `${p}_heartbeaton`,
  foundrySessionId: `${p}_foundrysessionid`,
  operationId: `${p}_operationid`,
  evaluatorAgentVersion: `${p}_evaluatoragentversion`,
  modelDeployment: `${p}_modeldeployment`,
  promptVersion: `${p}_promptversion`,
  errorClass: `${p}_errorclass`,
  errorSummary: `${p}_errorsummary`,
} as const

export const STATUS_PENDING = 1
export const STATUS_RUNNING = 2
export const STATUS_DONE = 3
export const STATUS_FAILED = 4
export const STATUS_CANCELLED = 5

const STATUS_LABELS: Record<number, string> = {
  [STATUS_PENDING]: "待機中",
  [STATUS_RUNNING]: "実行中",
  [STATUS_DONE]: "完了",
  [STATUS_FAILED]: "失敗",
  [STATUS_CANCELLED]: "キャンセル",
}

export const SCOPE_UNEVALUATED = 1
export const SCOPE_ALL = 2
export const SCOPE_PERIOD = 3

export const SCOPE_OPTIONS = [
  { value: SCOPE_UNEVALUATED, label: "未評価のみ", hint: "まだ結果が無い組み合わせだけを評価します。" },
  { value: SCOPE_ALL, label: "全件", hint: "既存の結果も上書きして、すべて評価し直します。" },
  { value: SCOPE_PERIOD, label: "期間指定", hint: "指定した会話日時の範囲だけを評価します。" },
] as const

export function statusLabel(value: number | null): string {
  return value === null ? "不明" : (STATUS_LABELS[value] ?? "不明")
}

export function scopeLabel(value: number | null): string {
  return SCOPE_OPTIONS.find((option) => option.value === value)?.label ?? "不明"
}

export type EvalJob = {
  id: string
  name: string
  status: number | null
  scope: number | null
  agentKeys: string
  ruleKeys: string
  fromDate: string
  toDate: string
  requestedBy: string
  requestedOn: string
  startedOn: string
  completedOn: string
  targetCount: number | null
  doneCount: number | null
  message: string
  jobType: number | null
  processor: string
  sourceKind: string
  idempotencyKey: string
  scopeIds: string
  attemptCount: number | null
  maxAttempts: number | null
  nextRetryOn: string
  claimedBy: string
  heartbeatOn: string
  foundrySessionId: string
  operationId: string
  evaluatorAgentVersion: string
  modelDeployment: string
  promptVersion: string
  errorClass: string
  errorSummary: string
  statusLabel: string
  scopeLabel: string
}

function toEvalJob(row: DataverseRow): EvalJob {
  const status = num(row, JF.status)
  const scope = num(row, JF.scope)
  return {
    id: str(row, JF.id),
    name: str(row, JF.name),
    status,
    scope,
    agentKeys: str(row, JF.agentKeys),
    ruleKeys: str(row, JF.ruleKeys),
    fromDate: str(row, JF.fromDate),
    toDate: str(row, JF.toDate),
    requestedBy: str(row, JF.requestedBy),
    requestedOn: str(row, JF.requestedOn),
    startedOn: str(row, JF.startedOn),
    completedOn: str(row, JF.completedOn),
    targetCount: num(row, JF.targetCount),
    doneCount: num(row, JF.doneCount),
    message: str(row, JF.message),
    jobType: num(row, JF.jobType),
    processor: str(row, JF.processor),
    sourceKind: str(row, JF.sourceKind),
    idempotencyKey: str(row, JF.idempotencyKey),
    scopeIds: str(row, JF.scopeIds),
    attemptCount: num(row, JF.attemptCount),
    maxAttempts: num(row, JF.maxAttempts),
    nextRetryOn: str(row, JF.nextRetryOn),
    claimedBy: str(row, JF.claimedBy),
    heartbeatOn: str(row, JF.heartbeatOn),
    foundrySessionId: str(row, JF.foundrySessionId),
    operationId: str(row, JF.operationId),
    evaluatorAgentVersion: str(row, JF.evaluatorAgentVersion),
    modelDeployment: str(row, JF.modelDeployment),
    promptVersion: str(row, JF.promptVersion),
    errorClass: str(row, JF.errorClass),
    errorSummary: str(row, JF.errorSummary),
    statusLabel: statusLabel(status),
    scopeLabel: scopeLabel(scope),
  }
}

export async function listEvalJobs(top = 100): Promise<EvalJob[]> {
  const rows = await DataverseService.ListRecords(EVAL_JOB_ENTITY_SET, {
    select: Object.values(JF),
    orderBy: `${JF.requestedOn} desc`,
    top,
  })
  return rows.map(toEvalJob)
}

export type EvalJobInput = {
  agentKeys: string[]
  scope: number
  ruleKeys: string[]
  fromDate?: string
  toDate?: string
}

/**
 * アプリからパイプラインは起動できないので、行を書いて次の実行に拾わせる。
 * 状態はパイプライン側だけが進めるので、ここでは必ず待機中で作る。
 */
export async function queueEvalJob(input: EvalJobInput): Promise<void> {
  const agentKeys = [...new Set(input.agentKeys.map((key) => key.trim()).filter(Boolean))]
  if (agentKeys.length === 0) throw new Error("対象 Autopilot を 1 件以上選んでください。")
  const requestedOn = new Date().toISOString()
  const scopeIds: string[] = []
  await Promise.all(
    agentKeys.map((agentKey) => {
      const requestIdentity = [
        agentKey, input.scope, input.ruleKeys.slice().sort().join(","),
        input.fromDate ?? "", input.toDate ?? "", requestedOn,
      ].join("|")
      let hash = 5381
      for (const character of requestIdentity) hash = ((hash << 5) + hash) ^ character.charCodeAt(0)
      const body: DataverseRow = {
        [JF.name]: `job-${agentKey}-${requestedOn}`,
        [JF.status]: STATUS_PENDING,
        [JF.scope]: input.scope,
        [JF.agentKeys]: agentKey,
        [JF.ruleKeys]: input.ruleKeys.join(","),
        [JF.requestedOn]: requestedOn,
        [JF.jobType]: input.scope === SCOPE_PERIOD ? 3 : 1,
        [JF.processor]: "evaluation-agent-v2",
        [JF.sourceKind]: "manual",
        [JF.idempotencyKey]: `manual:${agentKey}:${(hash >>> 0).toString(16)}`,
        [JF.scopeIds]: JSON.stringify(scopeIds),
        [JF.attemptCount]: 0,
        [JF.maxAttempts]: 3,
        [JF.requestedBy]: "evaluation-hub",
        [JF.message]: "Code Appから評価Agent v2へ依頼しました",
      }
      if (input.scope === SCOPE_PERIOD) {
        if (input.fromDate) body[JF.fromDate] = new Date(input.fromDate).toISOString()
        if (input.toDate) body[JF.toDate] = new Date(input.toDate).toISOString()
      }
      return DataverseService.CreateRecord(EVAL_JOB_ENTITY_SET, body)
    }),
  )
}

/** 統合するたびに積むと待ち行列が膨れるので、待機中のジョブが無いときだけ積む。 */
export async function queueUnlessPending(agentKey: string): Promise<boolean> {
  if (!agentKey.trim()) throw new Error("統合した会話の Autopilot を特定できません。")
  const jobs = await listEvalJobs(20)
  if (jobs.some((job) =>
    job.status === STATUS_PENDING
    && job.processor === "evaluation-agent-v2"
    && job.agentKeys === agentKey
  )) return false
  await queueEvalJob({ agentKeys: [agentKey], scope: SCOPE_UNEVALUATED, ruleKeys: [] })
  return true
}

/** 実行前なら取り消せる。実行中のものはパイプライン側が終端まで持っていく。 */
export async function cancelEvalJob(id: string): Promise<void> {
  await DataverseService.UpdateRecord(EVAL_JOB_ENTITY_SET, id, {
    [JF.status]: STATUS_CANCELLED,
    [JF.completedOn]: new Date().toISOString(),
    [JF.message]: "アプリから取り消されました",
  })
}
