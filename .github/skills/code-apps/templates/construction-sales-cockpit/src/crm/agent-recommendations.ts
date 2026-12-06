import { queryOptions, type QueryClient } from "@tanstack/react-query"
import type { Activity, Opportunity, Party } from "@/crm/api"
import {
  buildAgentRequest,
  isRecommendationResponse,
  requestAgentRecommendations,
  type AgentEvidence,
  type AgentRecommendationInput,
  type RecommendationResponse,
} from "@/crm/agent-client"
import { CASE_REVIEW_MARKER } from "@/crm/case-intelligence"

interface SavedRecommendation {
  generatedAt: string
  response: RecommendationResponse
  evidence: AgentEvidence[]
  accountId?: string
}

export class RecommendationStorageError extends Error {
  readonly operation: "read" | "save"

  constructor(operation: "read" | "save", cause: unknown) {
    super(operation === "read"
      ? "ブラウザーから前回の提案を読み込めませんでした。"
      : "新しい提案をブラウザーに保存できませんでした。", { cause })
    this.operation = operation
  }
}

export function recommendationStorageKey(scope: string, opportunityId: string): string {
  return `construction-sales:case-recommendation:v1:${JSON.stringify([scope, opportunityId])}`
}

function isEvidence(value: unknown): value is AgentEvidence {
  return typeof value === "object" && value !== null
    && "activityId" in value && typeof value.activityId === "string" && value.activityId.length > 0
    && "opportunityId" in value && typeof value.opportunityId === "string" && value.opportunityId.length > 0
}

function usesKnownSources(response: RecommendationResponse, evidence: AgentEvidence[]): boolean {
  const sources = new Set(evidence.map((item) => item.opportunityId))
  return response.recommendations.every((item) => !item.sourceOpportunityId || sources.has(item.sourceOpportunityId))
}

function readSavedRecommendation(key: string): SavedRecommendation | null {
  try {
    const stored = localStorage.getItem(key)
    if (stored === null) return null
    const snapshot: unknown = JSON.parse(stored)
    if (typeof snapshot !== "object" || snapshot === null
      || !("generatedAt" in snapshot) || typeof snapshot.generatedAt !== "string"
      || !Number.isFinite(Date.parse(snapshot.generatedAt))
      || !("response" in snapshot) || !isRecommendationResponse(snapshot.response)
      || !("evidence" in snapshot) || !Array.isArray(snapshot.evidence) || !snapshot.evidence.every(isEvidence)
      || !usesKnownSources(snapshot.response, snapshot.evidence)) {
      throw new Error("Invalid saved recommendation")
    }
    const accountId = "accountId" in snapshot ? snapshot.accountId : undefined
    if (accountId !== undefined && typeof accountId !== "string") {
      throw new Error("Invalid saved recommendation")
    }
    return {
      generatedAt: snapshot.generatedAt,
      response: snapshot.response,
      evidence: snapshot.evidence,
      accountId,
    }
  } catch (error) {
    throw new RecommendationStorageError("read", error)
  }
}

async function generateAndSave(
  key: string,
  input: AgentRecommendationInput,
  generate: typeof requestAgentRecommendations,
): Promise<SavedRecommendation> {
  const { request, evidence } = buildAgentRequest(input)
  const response = await generate(request)
  if (!isRecommendationResponse(response) || !usesKnownSources(response, evidence)) {
    throw new Error("Foundry推奨の応答形式または根拠案件が正しくありません。")
  }
  const snapshot = {
    generatedAt: new Date().toISOString(),
    response,
    evidence,
    accountId: input.opportunity.accountId,
  }
  try {
    localStorage.setItem(key, JSON.stringify(snapshot))
  } catch (error) {
    throw new RecommendationStorageError("save", error)
  }
  return snapshot
}

const queryKey = (key?: string) => ["case-intelligence", key] as const

export function caseRecommendationOptions(
  key: string | undefined,
  input: AgentRecommendationInput,
  generate = requestAgentRecommendations,
) {
  return queryOptions({
    queryKey: queryKey(key),
    queryFn: async () => {
      if (!key) throw new Error("提案の保存先を確認できませんでした。")
      return readSavedRecommendation(key) ?? generateAndSave(key, input, generate)
    },
    enabled: !!key,
    staleTime: Infinity,
    retry: false,
    retryOnMount: false,
    refetchOnMount: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  })
}

export function regenerateCaseRecommendation(
  client: QueryClient,
  key: string,
  input: AgentRecommendationInput,
  generate = requestAgentRecommendations,
) {
  // The mounted query exposes errors without replacing its last successful data.
  return client.prefetchQuery({
    queryKey: queryKey(key),
    queryFn: () => generateAndSave(key, input, generate),
    staleTime: 0,
    retry: false,
  })
}

export function recommendationEvidenceAvailable(
  snapshot: SavedRecommendation,
  opportunities: Opportunity[],
  activities: Activity[],
  accounts: Party[],
): boolean {
  if (snapshot.accountId && !accounts.some((account) => account.id === snapshot.accountId)) return false
  return snapshot.evidence.every(({ activityId, opportunityId }) =>
    opportunities.some((opportunity) => opportunity.id === opportunityId)
    && activities.some((activity) => activity.id === activityId && activity.opportunityId === opportunityId
      && activity.description?.includes(CASE_REVIEW_MARKER)),
  )
}
