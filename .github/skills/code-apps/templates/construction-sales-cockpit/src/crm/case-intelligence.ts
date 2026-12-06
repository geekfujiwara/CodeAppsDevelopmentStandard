import type { Activity, Opportunity } from "@/crm/api"
import { OpportunityStage } from "@/crm/schema"

export const CASE_REVIEW_MARKER = "【Cowork案件振り返り】"

type CaseCategory = "plant" | "port" | "road" | "building" | "other"

export interface CaseReview {
  id: string
  opportunityId: string
  opportunityName: string
  occurredAt?: string
  outcome: "受注" | "失注"
  reason: string
  source: string
  winFactors: string[]
  lossFactors: string[]
  quote?: string
  nextLesson: string
  category: CaseCategory
  categoryLabel: string
  similarity: number
}

export interface RecommendedAction {
  id: string
  title: string
  detail: string
  rationale: string
  sourceOpportunityId?: string
  sourceOpportunityName?: string
  confidence: number
  kind: "task" | "meeting"
  activityName: string
  activityDescription: string
}

const CATEGORY_RULES: { id: CaseCategory; label: string; keywords: string[] }[] = [
  { id: "plant", label: "設備・プラント", keywords: ["プラント", "化学", "蒸留", "設備", "水処理", "配管", "ポンプ", "浄水", "定修", "停止"] },
  { id: "port", label: "港湾・河川", keywords: ["港", "港湾", "護岸", "バース", "岸壁", "臨海", "海岸", "河川", "潮位", "漁港"] },
  { id: "road", label: "道路・橋梁", keywords: ["道路", "トンネル", "橋", "補修", "規制", "舗装"] },
  { id: "building", label: "建築", keywords: ["新築", "物流", "躯体", "基礎", "センター", "建屋"] },
]

function categoryFor(opportunity: Opportunity) {
  const text = `${opportunity.name} ${opportunity.description ?? ""}`
  return CATEGORY_RULES
    .map((rule) => ({ ...rule, score: rule.keywords.filter((keyword) => text.includes(keyword)).length }))
    .sort((a, b) => b.score - a.score)[0]
    ?? { id: "other" as const, label: "その他", score: 0 }
}

function reviewLine(description: string, label: string): string {
  return description
    .split(/\r?\n/)
    .find((line) => line.startsWith(`${label}:`))
    ?.slice(label.length + 1)
    .trim() ?? ""
}

function splitFactors(value: string) {
  return value.split(/[／/]/).map((item) => item.trim()).filter(Boolean)
}

function similarityScore(current: Opportunity, previous: Opportunity) {
  const currentCategory = categoryFor(current)
  const previousCategory = categoryFor(previous)
  let score = currentCategory.id === previousCategory.id && currentCategory.score > 0 ? 72 : 34
  const currentText = `${current.name} ${current.description ?? ""}`
  const previousText = `${previous.name} ${previous.description ?? ""}`
  const shared = new Set(CATEGORY_RULES.flatMap((rule) => rule.keywords).filter((word) => currentText.includes(word) && previousText.includes(word)))
  score += Math.min(shared.size * 5, 20)
  if (previous.stage === OpportunityStage.Won) score += 4
  return Math.min(score, 98)
}

export function caseReviewsForOpportunity(current: Opportunity, opportunities: Opportunity[], activities: Activity[]): CaseReview[] {
  const closed = new Map(opportunities
    .filter((item) => item.id !== current.id && (item.stage === OpportunityStage.Won || item.stage === OpportunityStage.Lost))
    .map((item) => [item.id, item]))

  return activities.flatMap((activity) => {
    const description = activity.description ?? ""
    const opportunity = activity.opportunityId ? closed.get(activity.opportunityId) : undefined
    if (!opportunity || !description.includes(CASE_REVIEW_MARKER)) return []
    const outcomeText = reviewLine(description, "結果")
    const outcome: CaseReview["outcome"] = outcomeText === "失注" ? "失注" : "受注"
    const category = categoryFor(opportunity)
    return [{
      id: activity.id,
      opportunityId: opportunity.id,
      opportunityName: opportunity.name,
      occurredAt: activity.dueDate,
      outcome,
      reason: reviewLine(description, "理由"),
      source: reviewLine(description, "出典") || "営業活動",
      winFactors: splitFactors(reviewLine(description, "再現ポイント")),
      lossFactors: splitFactors(reviewLine(description, "失注要因")),
      quote: reviewLine(description, "発注者の言葉") || undefined,
      nextLesson: reviewLine(description, "次回へ"),
      category: category.id,
      categoryLabel: category.label,
      similarity: similarityScore(current, opportunity),
    }]
  }).sort((a, b) => b.similarity - a.similarity)
}

export function recommendationsForOpportunity(
  current: Opportunity,
  opportunities: Opportunity[],
  activities: Activity[],
): { reviews: CaseReview[]; actions: RecommendedAction[] } {
  const reviews = caseReviewsForOpportunity(current, opportunities, activities).slice(0, 4)
  const won = reviews.find((review) => review.outcome === "受注")
  const lost = reviews.find((review) => review.outcome === "失注")
  const actions: RecommendedAction[] = []

  if (won) {
    const factor = won.winFactors[0] ?? won.nextLesson
    actions.push({
      id: `win-${won.id}`,
      title: `再現ポイントを今日のレビューへ: ${factor}`,
      detail: `${won.opportunityName}では、${won.reason}`,
      rationale: `類似度 ${won.similarity}% の受注事例。発注者の評価点として使えます。`,
      sourceOpportunityId: won.opportunityId,
      sourceOpportunityName: won.opportunityName,
      confidence: won.similarity,
      kind: "meeting",
      activityName: `【過去事例レビュー】${current.name}`,
      activityDescription: `根拠案件: ${won.opportunityName}\n再現ポイント: ${factor}\n確認事項: 現案件の発注者・施工条件に当てはまるかを確認し、当てはまらない場合は採用しない。`,
    })
  }

  if (lost) {
    const factor = lost.lossFactors[0] ?? lost.nextLesson
    actions.push({
      id: `loss-${lost.id}`,
      title: `失注防止チェック: ${factor}`,
      detail: `${lost.opportunityName}では、${lost.reason}`,
      rationale: `類似度 ${lost.similarity}% の失注事例。提案前のゲートとして確認します。`,
      sourceOpportunityId: lost.opportunityId,
      sourceOpportunityName: lost.opportunityName,
      confidence: lost.similarity,
      kind: "task",
      activityName: `【失注防止】${current.name}`,
      activityDescription: `根拠案件: ${lost.opportunityName}\n失注要因: ${factor}\n完了条件: 発注者評価軸、施工可否、代替案のいずれかで先回り対策を決める。`,
    })
  }

  actions.push({
    id: "review-transcript",
    title: "Teams会議から案件振り返りを登録",
    detail: "発注者の評価、受注・失注理由、次回の再現ポイントを事実ベースで抽出します。",
    rationale: "Coworkが確認表を作成し、利用者承認後に営業活動へ登録する導線です。",
    confidence: 100,
    kind: "meeting",
    activityName: `【案件振り返り】${current.name}`,
    activityDescription: "Teams会議トランスクリプトからCoworkが要点を抽出。利用者確認前に登録しない。",
  })

  return { reviews, actions: actions.slice(0, 3) }
}
