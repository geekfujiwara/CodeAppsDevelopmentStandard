import type { Activity, Opportunity, Period } from "@/crm/api"
import { detectBlockers, inPeriod, isOpen, lastTouch, todayIso, weightedAmount, type Blocker, type NextAction, nextBestActions } from "@/crm/metrics"
import { col, ENTITIES, OpportunityStage } from "@/crm/schema"
import type { DataverseRow } from "@/lib/dataverse-client"
import { lookupKey } from "@/crm/api"

const DAY_MS = 86_400_000

export type CommandPriority = "critical" | "high" | "normal"

export interface PriorityAction extends NextAction {
  score: number
  priority: CommandPriority
  deadlineLabel: string
  daysToClose?: number
  blockers: Blocker[]
}

export interface BidGate {
  id: string
  label: string
  complete: boolean
  note: string
}

export interface BidReadiness {
  opportunity: Opportunity
  daysToClose?: number
  score: number
  risk: "critical" | "high" | "medium" | "low"
  gates: BidGate[]
  nextAction: string
  latestReportId?: string
  latestReportDate?: string
}

export interface DealGravityPoint {
  id: string
  name: string
  days: number
  probability: number
  amount: number
  weighted: number
  readiness: number
  ownerId?: string
}

export function daysFromToday(value?: string, today = new Date()): number | undefined {
  if (!value) return undefined
  const target = new Date(`${value.slice(0, 10)}T00:00:00`)
  if (Number.isNaN(target.getTime())) return undefined
  const base = new Date(today)
  base.setHours(0, 0, 0, 0)
  return Math.ceil((target.getTime() - base.getTime()) / DAY_MS)
}

export function deadlineLabel(days?: number): string {
  if (days === undefined) return "期限未設定"
  if (days < 0) return `${Math.abs(days)}日超過`
  if (days === 0) return "本日期限"
  if (days === 1) return "明日期限"
  return `あと${days}日`
}

export function priorityForDays(days?: number, blockers = 0): CommandPriority {
  if ((days !== undefined && days < 0) || blockers >= 3) return "critical"
  if ((days !== undefined && days <= 7) || blockers > 0) return "high"
  return "normal"
}

export function rankedPriorityActions(
  opportunities: Opportunity[],
  activities: Activity[],
  period: Period | undefined,
  today = new Date(),
): PriorityAction[] {
  const blockers = detectBlockers(opportunities, activities, today)
  const periodForAction = period ?? {
    id: "all",
    name: "全期間",
    start: "0000-01-01",
    end: "9999-12-31",
    fiscalYear: today.getFullYear(),
    quarter: Math.floor(today.getMonth() / 3) + 1,
  }
  const actions = nextBestActions(opportunities, blockers, periodForAction)
  const blockerMap = new Map<string, Blocker[]>()
  for (const blocker of blockers) {
    if (!blocker.opportunity) continue
    blockerMap.set(blocker.opportunity.id, [...(blockerMap.get(blocker.opportunity.id) ?? []), blocker])
  }

  return actions.map((action) => {
    const days = daysFromToday(action.opportunity.closeDate, today)
    const ownBlockers = blockerMap.get(action.opportunity.id) ?? []
    const urgency =
      (days !== undefined && days < 0 ? 120 : 0) +
      (days !== undefined && days >= 0 && days <= 7 ? 80 - days * 4 : 0) +
      ownBlockers.reduce((sum, blocker) => sum + blocker.severity * 16, 0) +
      Math.min(weightedAmount(action.opportunity) / 10_000_000, 30) +
      (period && inPeriod(action.opportunity.closeDate, period) ? 20 : 0)
    return {
      ...action,
      score: urgency,
      priority: priorityForDays(days, ownBlockers.length),
      deadlineLabel: deadlineLabel(days),
      daysToClose: days,
      blockers: ownBlockers,
    }
  }).sort((a, b) => b.score - a.score)
}

export function latestReportForOpportunity(rows: DataverseRow[], opportunityId: string): DataverseRow | undefined {
  const key = lookupKey(col("opportunityid"))
  return rows
    .filter((row) => String(row[key] ?? "") === opportunityId)
    .sort((a, b) => String(b[col("reportdate")] ?? "").localeCompare(String(a[col("reportdate")] ?? "")))[0]
}

export function bidReadinessForOpportunity(
  opportunity: Opportunity,
  reports: DataverseRow[],
  costVarianceLimit = 3,
  today = new Date(),
): BidReadiness {
  const latest = latestReportForOpportunity(reports, opportunity.id)
  const hasReport = !!latest
  const variance = Number(latest?.[col("costvariancerate")])
  const gates: BidGate[] = [
    {
      id: "proposal",
      label: "提案提出",
      complete: latest?.[col("proposalsubmitted")] === true,
      note: hasReport ? "営業日報の提案提出" : "営業日報未登録",
    },
    {
      id: "on-time",
      label: "期限遵守",
      complete: latest?.[col("proposalontime")] === true,
      note: hasReport ? "提案期限の確認" : "期限遵守を確認できません",
    },
    {
      id: "preparation",
      label: "入札準備完了",
      complete: latest?.[col("preparationcompleted")] === true,
      note: hasReport ? "仕様・見積・協力会社を含む準備" : "入札準備の根拠がありません",
    },
    {
      id: "variance",
      label: "見積原価差異",
      complete: Number.isFinite(variance) && Math.abs(variance) <= costVarianceLimit,
      note: Number.isFinite(variance) ? `${variance.toFixed(1)}% / 許容±${costVarianceLimit}%` : "見積原価差異が未入力",
    },
  ]
  const score = Math.round((gates.filter((gate) => gate.complete).length / gates.length) * 100)
  const days = daysFromToday(opportunity.closeDate, today)
  const risk: BidReadiness["risk"] =
    days !== undefined && days < 0 ? "critical" :
    score < 50 && days !== undefined && days <= 14 ? "high" :
    score < 75 ? "medium" :
    "low"
  const firstIncomplete = gates.find((gate) => !gate.complete)
  return {
    opportunity,
    daysToClose: days,
    score,
    risk,
    gates,
    nextAction: firstIncomplete ? `${firstIncomplete.label}を営業日報または案件メモで確認する` : "提出前の最終レビューへ進む",
    latestReportId: latest?.[ENTITIES.dailyReport.idField] == null ? undefined : String(latest[ENTITIES.dailyReport.idField]),
    latestReportDate: latest ? String(latest[col("reportdate")] ?? "") || undefined : undefined,
  }
}

export function buildBidReadiness(
  opportunities: Opportunity[],
  reports: DataverseRow[],
  costVarianceLimit = 3,
  today = new Date(),
): BidReadiness[] {
  return opportunities
    .filter((opportunity) =>
      isOpen(opportunity) &&
      (opportunity.stage === OpportunityStage.Proposal || opportunity.stage === OpportunityStage.Negotiation),
    )
    .map((opportunity) => bidReadinessForOpportunity(opportunity, reports, costVarianceLimit, today))
    .sort((a, b) => {
      const riskOrder = { critical: 0, high: 1, medium: 2, low: 3 }
      return riskOrder[a.risk] - riskOrder[b.risk] ||
        (a.daysToClose ?? 9999) - (b.daysToClose ?? 9999) ||
        b.opportunity.amount - a.opportunity.amount
    })
}

export function dealGravityMap(
  opportunities: Opportunity[],
  reports: DataverseRow[],
  today = new Date(),
): DealGravityPoint[] {
  return opportunities
    .filter(isOpen)
    .map((opportunity) => {
      const readiness = bidReadinessForOpportunity(opportunity, reports, 3, today)
      return {
        id: opportunity.id,
        name: opportunity.name,
        days: daysFromToday(opportunity.closeDate, today) ?? 120,
        probability: opportunity.probability,
        amount: opportunity.amount,
        weighted: weightedAmount(opportunity),
        readiness: readiness.score,
        ownerId: opportunity.ownerId,
      }
    })
    .sort((a, b) => b.amount - a.amount)
}

export function recentDealEvents(opportunities: Opportunity[], activities: Activity[], reports: DataverseRow[], limit = 5) {
  const events = [
    ...activities.map((activity) => ({
      id: `activity:${activity.id}`,
      kind: "営業活動" as const,
      title: activity.name,
      occurredAt: activity.dueDate ?? activity.createdOn ?? "",
      opportunityId: activity.opportunityId,
    })),
    ...reports.map((report) => ({
      id: `report:${String(report[col("crmsalesreportid")])}`,
      kind: "営業日報" as const,
      title: String(report[col("name")] ?? "営業日報"),
      occurredAt: String(report[col("reportdate")] ?? ""),
      opportunityId: String(report[lookupKey(col("opportunityid"))] ?? ""),
    })),
    ...opportunities.map((opportunity) => ({
      id: `deal:${opportunity.id}`,
      kind: "案件更新" as const,
      title: opportunity.name,
      occurredAt: opportunity.modifiedOn ?? "",
      opportunityId: opportunity.id,
    })),
  ]
  return events.filter((event) => event.occurredAt).sort((a, b) => b.occurredAt.localeCompare(a.occurredAt)).slice(0, limit)
}

export function touchAgeLabel(opportunity: Opportunity, activities: Activity[], today = new Date()): string {
  const touched = lastTouch(opportunity, activities, todayIso(today))
  if (!touched) return "接点未登録"
  const days = Math.max(0, Math.floor((new Date(todayIso(today)).getTime() - new Date(touched).getTime()) / DAY_MS))
  return days === 0 ? "本日接点" : `${days}日前に接点`
}
