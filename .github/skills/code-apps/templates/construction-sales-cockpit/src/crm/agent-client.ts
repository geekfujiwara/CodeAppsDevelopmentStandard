import type { Opportunity } from "@/crm/api"
import type { CaseReview, RecommendedAction } from "@/crm/case-intelligence"

export interface RecommendationRequest {
  opportunity: {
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
  similarCases: {
    id: string
    name: string
    outcome: "受注" | "失注"
    reason: string
    nextLesson?: string
    similarity?: number
  }[]
  question?: string
}

export interface RecommendationResponse {
  summary: string
  model: string
  runId: string
  recommendations: {
    title: string
    reason: string
    sourceOpportunityId?: string
    activity: {
      type: "meeting" | "task"
      name: string
      description: string
    }
  }[]
}

interface GeneratedAgentService {
  CreateRecommendations(request: RecommendationRequest): Promise<{
    success?: boolean
    data?: unknown
    error?: { message?: string }
  }>
}

const generatedAgentServices = import.meta.glob(
  "../generated/services/ConstructionSalesAgentService.ts",
)

export interface AgentRecommendationInput {
  opportunity: Opportunity
  accountName?: string
  stageLabel?: string
  reviews: CaseReview[]
}

export interface AgentEvidence {
  activityId: string
  opportunityId: string
}

function isText(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

export function isRecommendationResponse(value: unknown): value is RecommendationResponse {
  if (!isRecord(value)) return false
  if (!isText(value.summary) || !isText(value.model) || !isText(value.runId)) {
    return false
  }
  if (!Array.isArray(value.recommendations) || value.recommendations.length > 3) return false
  return value.recommendations.every((item) => {
    if (!isRecord(item) || !isText(item.title) || !isText(item.reason)) return false
    if (item.sourceOpportunityId !== undefined && !isText(item.sourceOpportunityId)) return false
    if (!isRecord(item.activity)) return false
    return (
      (item.activity.type === "meeting" || item.activity.type === "task")
      && isText(item.activity.name)
      && isText(item.activity.description)
    )
  })
}

function brief(value: string | undefined, limit: number): string | undefined {
  const text = value?.trim()
  if (!text || text.length <= limit) return text || undefined
  return `${text.slice(0, limit - 1).replace(/[\uD800-\uDBFF]$/, "")}…`
}

export function buildAgentRequest({
  opportunity,
  accountName,
  stageLabel,
  reviews,
}: AgentRecommendationInput): { request: RecommendationRequest; evidence: AgentEvidence[] } {
  const similarCases: RecommendationRequest["similarCases"] = []
  const evidence: AgentEvidence[] = []
  const included = new Set<string>()
  for (const review of reviews) {
    const reason = brief(review.reason, 360)
    if (!reason || included.has(review.opportunityId)) continue
    included.add(review.opportunityId)
    evidence.push({ activityId: review.id, opportunityId: review.opportunityId })
    similarCases.push({
      id: review.opportunityId,
      name: review.opportunityName,
      outcome: review.outcome,
      reason,
      nextLesson: brief(review.nextLesson, 240),
      similarity: review.similarity,
    })
    if (similarCases.length === 4) break
  }

  return {
    evidence,
    request: {
      opportunity: {
        id: opportunity.id,
        name: opportunity.name,
        accountName,
        description: brief(opportunity.description, 1000),
        stage: stageLabel,
        amount: opportunity.amount,
        probability: opportunity.probability,
        closeDate: opportunity.closeDate,
        nextStep: brief(opportunity.nextStep, 500),
      },
      similarCases,
      question: "現在案件で最初に確認すべき営業活動を最大3件提案してください。要約と理由は各1文、活動の説明は確認事項と完了条件だけを簡潔に。CRM更新は行わないでください。",
    },
  }
}

export async function requestAgentRecommendations(
  request: RecommendationRequest,
): Promise<RecommendationResponse> {
  const loader = Object.values(generatedAgentServices)[0]
  if (!loader) {
    throw new Error("Foundry コネクタの生成サービスが未追加です。Code Apps へ推奨コネクタを追加して再デプロイしてください。")
  }
  const module = await loader()
  const service = (module as {
    ConstructionSalesAgentService: GeneratedAgentService
  }).ConstructionSalesAgentService
  const result = await service.CreateRecommendations(request)
  if (!result.success) {
    throw new Error(result.error?.message ?? "Foundry推奨の取得に失敗しました")
  }
  if (!isRecommendationResponse(result.data)) {
    throw new Error("Foundry推奨の応答形式が正しくありません")
  }
  return result.data
}

export function agentActionsFromResponse(
  response: RecommendationResponse,
  reviews: CaseReview[],
  opportunities: Opportunity[],
): RecommendedAction[] {
  const sourceNames = new Map(opportunities.map((opportunity) => [opportunity.id, opportunity.name]))
  const similarities = new Map(reviews.map((review) => [review.opportunityId, review.similarity]))

  return response.recommendations.slice(0, 3).map((recommendation, index) => ({
    id: `foundry-${response.runId}-${index + 1}`,
    title: recommendation.title,
    detail: recommendation.reason,
    rationale: recommendation.sourceOpportunityId
      ? `${sourceNames.get(recommendation.sourceOpportunityId) ?? "過去事例"}を根拠にFoundryが生成`
      : `Foundry ${response.model} が現在案件から生成`,
    sourceOpportunityId: recommendation.sourceOpportunityId,
    sourceOpportunityName: recommendation.sourceOpportunityId
      ? sourceNames.get(recommendation.sourceOpportunityId)
      : undefined,
    confidence: recommendation.sourceOpportunityId
      ? similarities.get(recommendation.sourceOpportunityId) ?? 80
      : 80,
    kind: recommendation.activity.type,
    activityName: recommendation.activity.name,
    activityDescription: recommendation.activity.description,
  }))
}
