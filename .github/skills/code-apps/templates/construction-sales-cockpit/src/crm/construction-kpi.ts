import type { DataverseRow } from "@/lib/dataverse-client"
import { col } from "@/crm/schema"

export interface ConstructionKpiTarget {
  bidWinRate: number
  proposalOnTimeRate: number
  preparationCompletionRate: number
  leadTimeDays: number
  costVarianceRate: number
  clientVisitCount: number
}

export interface ConstructionKpiActual {
  bidWinRate: number
  proposalOnTimeRate: number
  preparationCompletionRate: number
  leadTimeDays: number
  costVarianceRate: number
  clientVisitCount: number
  bidParticipations: number
  bidWins: number
  proposalsSubmitted: number
  proposalsOnTime: number
  preparationsCompleted: number
  preparationsTotal: number
}

export interface ConstructionKpiTrendPoint {
  label: string
  bidWinRate: number
  proposalOnTimeRate: number
  preparationCompletionRate: number
  clientVisitCount: number
}

const number = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : 0

export function defaultKpiTarget(): ConstructionKpiTarget {
  return {
    bidWinRate: 35,
    proposalOnTimeRate: 95,
    preparationCompletionRate: 90,
    leadTimeDays: 14,
    costVarianceRate: 3,
    clientVisitCount: 12,
  }
}

export function kpiTargetFromRow(row: DataverseRow | undefined): ConstructionKpiTarget {
  if (!row) return defaultKpiTarget()
  return {
    bidWinRate: number(row[col("bidwinrate")]),
    proposalOnTimeRate: number(row[col("proposalontimerate")]),
    preparationCompletionRate: number(row[col("preparationcompletionrate")]),
    leadTimeDays: number(row[col("leadtimedays")]),
    costVarianceRate: number(row[col("costvariancerate")]),
    clientVisitCount: number(row[col("clientvisitcount")]),
  }
}

export function calculateConstructionKpis(rows: DataverseRow[]): ConstructionKpiActual {
  const bidParticipations = rows.filter((row) => row[col("bidparticipated")] === true).length
  const bidWins = rows.filter((row) => row[col("bidwon")] === true).length
  const proposalsSubmitted = rows.filter((row) => row[col("proposalsubmitted")] === true).length
  const proposalsOnTime = rows.filter((row) => row[col("proposalontime")] === true).length
  const preparationsCompleted = rows.filter((row) => row[col("preparationcompleted")] === true).length
  const preparationsTotal = rows.filter((row) => row[col("preparationcompleted")] != null).length
  const leadTimes = rows.map((row) => number(row[col("leadtimedays")])).filter((value) => value > 0)
  const costVariances = rows.map((row) => number(row[col("costvariancerate")])).filter((value) => value >= 0)
  const clientVisitCount = rows.reduce((sum, row) => sum + number(row[col("clientvisitcount")]), 0)

  return {
    bidWinRate: bidParticipations > 0 ? (bidWins / bidParticipations) * 100 : 0,
    proposalOnTimeRate: proposalsSubmitted > 0 ? (proposalsOnTime / proposalsSubmitted) * 100 : 0,
    preparationCompletionRate: preparationsTotal > 0 ? (preparationsCompleted / preparationsTotal) * 100 : 0,
    leadTimeDays: leadTimes.length > 0 ? leadTimes.reduce((sum, value) => sum + value, 0) / leadTimes.length : 0,
    costVarianceRate: costVariances.length > 0 ? costVariances.reduce((sum, value) => sum + value, 0) / costVariances.length : 0,
    clientVisitCount,
    bidParticipations,
    bidWins,
    proposalsSubmitted,
    proposalsOnTime,
    preparationsCompleted,
    preparationsTotal,
  }
}

export function weeklyConstructionKpiTrend(rows: DataverseRow[], now = new Date()): ConstructionKpiTrendPoint[] {
  const points: ConstructionKpiTrendPoint[] = []
  for (let offset = 5; offset >= 0; offset--) {
    const end = new Date(now)
    end.setHours(23, 59, 59, 999)
    end.setDate(end.getDate() - offset * 7)
    const start = new Date(end)
    start.setDate(start.getDate() - 6)
    start.setHours(0, 0, 0, 0)

    const startKey = `${start.getFullYear()}-${String(start.getMonth() + 1).padStart(2, "0")}-${String(start.getDate()).padStart(2, "0")}`
    const endKey = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}-${String(end.getDate()).padStart(2, "0")}`
    const filtered = rows.filter((row) => {
      const reportDate = String(row[col("reportdate")] ?? "").slice(0, 10)
      return reportDate >= startKey && reportDate <= endKey
    })
    const actual = calculateConstructionKpis(filtered)
    points.push({
      label: `${String(start.getMonth() + 1).padStart(2, "0")}/${String(start.getDate()).padStart(2, "0")}`,
      bidWinRate: actual.bidWinRate,
      proposalOnTimeRate: actual.proposalOnTimeRate,
      preparationCompletionRate: actual.preparationCompletionRate,
      clientVisitCount: actual.clientVisitCount,
    })
  }
  return points
}
