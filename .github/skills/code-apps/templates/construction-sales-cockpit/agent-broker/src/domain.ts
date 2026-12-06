export interface OpportunityContext {
  id: string
  name: string
  accountName?: string
  description?: string
  stage?: string
  amount?: number
  probability?: number
  closeDate?: string
  nextStep?: string
}

export interface SimilarCaseContext {
  id: string
  name: string
  outcome: "受注" | "失注"
  reason: string
  nextLesson?: string
  similarity?: number
}

export interface RecommendationRequest {
  opportunity: OpportunityContext
  similarCases: SimilarCaseContext[]
  question?: string
}

export interface AgentRecommendation {
  title: string
  reason: string
  sourceOpportunityId?: string
  activity: {
    type: "meeting" | "task"
    name: string
    description: string
  }
}

export interface AgentRecommendationResponse {
  summary: string
  recommendations: AgentRecommendation[]
  model: string
  runId: string
}

const stringValue = (value: unknown, max = 4000) =>
  typeof value === "string" ? value.trim().slice(0, max) : undefined

export function sanitizeRecommendationRequest(value: unknown): RecommendationRequest {
  if (!value || typeof value !== "object") throw new Error("request body must be a JSON object")
  const body = value as Record<string, unknown>
  const opportunityRaw = body.opportunity
  if (!opportunityRaw || typeof opportunityRaw !== "object") throw new Error("opportunity is required")
  const opportunity = opportunityRaw as Record<string, unknown>
  const id = stringValue(opportunity.id, 80)
  const name = stringValue(opportunity.name, 300)
  if (!id || !name) throw new Error("opportunity.id and opportunity.name are required")

  const similarCasesRaw = Array.isArray(body.similarCases) ? body.similarCases.slice(0, 6) : []
  const similarCases = similarCasesRaw.flatMap((item): SimilarCaseContext[] => {
    if (!item || typeof item !== "object") return []
    const row = item as Record<string, unknown>
    const caseId = stringValue(row.id, 80)
    const caseName = stringValue(row.name, 300)
    const reason = stringValue(row.reason, 2000)
    const outcome = row.outcome === "失注" ? "失注" : row.outcome === "受注" ? "受注" : undefined
    if (!caseId || !caseName || !reason || !outcome) return []
    return [{
      id: caseId,
      name: caseName,
      outcome,
      reason,
      nextLesson: stringValue(row.nextLesson, 1200),
      similarity: typeof row.similarity === "number" && Number.isFinite(row.similarity)
        ? Math.max(0, Math.min(100, row.similarity))
        : undefined,
    }]
  })

  return {
    opportunity: {
      id,
      name,
      accountName: stringValue(opportunity.accountName, 300),
      description: stringValue(opportunity.description),
      stage: stringValue(opportunity.stage, 100),
      amount: typeof opportunity.amount === "number" && Number.isFinite(opportunity.amount)
        ? Math.max(0, opportunity.amount)
        : undefined,
      probability: typeof opportunity.probability === "number" && Number.isFinite(opportunity.probability)
        ? Math.max(0, Math.min(100, opportunity.probability))
        : undefined,
      closeDate: stringValue(opportunity.closeDate, 20),
      nextStep: stringValue(opportunity.nextStep, 1000),
    },
    similarCases,
    question: stringValue(body.question, 1500),
  }
}

export function parseAgentResult(raw: string, model: string, runId: string, sourceIds: ReadonlySet<string>): AgentRecommendationResponse {
  const cleaned = raw.trim().replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/i, "")
  const parsed: unknown = JSON.parse(cleaned)
  if (!parsed || typeof parsed !== "object") throw new Error("agent response was not a JSON object")
  const result = parsed as Record<string, unknown>
  const summary = stringValue(result.summary, 1200)
  if (!summary || !Array.isArray(result.recommendations)) throw new Error("agent response is missing summary or recommendations")
  const recommendations = result.recommendations.slice(0, 3).flatMap((item): AgentRecommendation[] => {
    if (!item || typeof item !== "object") return []
    const row = item as Record<string, unknown>
    const title = stringValue(row.title, 300)
    const reason = stringValue(row.reason, 1500)
    const activityRaw = row.activity
    if (!title || !reason || !activityRaw || typeof activityRaw !== "object") return []
    const activity = activityRaw as Record<string, unknown>
    const type = activity.type === "meeting" ? "meeting" : activity.type === "task" ? "task" : undefined
    const activityName = stringValue(activity.name, 300)
    const description = stringValue(activity.description, 4000)
    if (!type || !activityName || !description) return []
    const sourceOpportunityId = stringValue(row.sourceOpportunityId, 80) || undefined
    if (sourceOpportunityId && !sourceIds.has(sourceOpportunityId)) throw new Error("agent response references an unknown case")
    return [{
      title,
      reason,
      sourceOpportunityId,
      activity: { type, name: activityName, description },
    }]
  })
  if (recommendations.length === 0) throw new Error("agent returned no executable recommendations")
  return { summary, recommendations, model, runId }
}
