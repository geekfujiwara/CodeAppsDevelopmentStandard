import { useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { ArrowRight, CalendarClock, Check, CircleAlert, Clock3, FilePenLine, ListChecks, ShieldCheck, TimerReset } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { CoworkButton } from "@/components/crm/cowork-button"
import { DataState } from "@/components/crm/data-state"
import { KpiCard } from "@/components/crm/kpi-card"
import { PageHeader } from "@/components/crm/page-header"
import { RecordDialog } from "@/components/crm/record-dialog"
import type { FormValues } from "@/crm/api"
import { buildBidReadiness, deadlineLabel, type BidReadiness } from "@/crm/command-center"
import { kpiTargetFromRow } from "@/crm/construction-kpi"
import { formatDate, formatMoney } from "@/crm/format"
import { coworkPrompts } from "@/crm/prompts"
import { col } from "@/crm/schema"
import { useAccounts, useDailyReports, useKpiTargets, useOpportunities, useUserMap } from "@/hooks/use-crm"
import { cn } from "@/lib/utils"

type BidView = "risk" | "timeline" | "gates"

export default function BidControl() {
  const navigate = useNavigate()
  const opportunities = useOpportunities()
  const dailyReports = useDailyReports()
  const kpiTargets = useKpiTargets()
  const accounts = useAccounts()
  const users = useUserMap()
  const [view, setView] = useState<BidView>("risk")
  const [newReport, setNewReport] = useState<FormValues>()

  const target = useMemo(() => kpiTargetFromRow(kpiTargets.data?.[0]), [kpiTargets.data])
  const items = useMemo(
    () => buildBidReadiness(opportunities.data ?? [], dailyReports.data ?? [], target.costVarianceRate),
    [opportunities.data, dailyReports.data, target.costVarianceRate],
  )
  const accountMap = useMemo(() => new Map((accounts.data ?? []).map((account) => [account.id, account])), [accounts.data])
  const averageReadiness = items.length > 0 ? items.reduce((sum, item) => sum + item.score, 0) / items.length : 0
  const dueSevenDays = items.filter((item) => item.daysToClose !== undefined && item.daysToClose <= 7 && item.daysToClose >= 0).length
  const overdue = items.filter((item) => (item.daysToClose ?? 0) < 0).length
  const highRisk = items.filter((item) => item.risk === "critical" || item.risk === "high").length
  const missingReports = items.filter((item) => !item.latestReportDate).length

  const isLoading = opportunities.isLoading || dailyReports.isLoading || kpiTargets.isLoading || accounts.isLoading
  const error = opportunities.error ?? dailyReports.error ?? kpiTargets.error ?? accounts.error

  const openDailyReport = (item: BidReadiness) => setNewReport({
    [col("name")]: `${item.opportunity.name} 入札準備日報`,
    [col("reportdate")]: new Date().toISOString().slice(0, 10),
    [col("opportunityid")]: item.opportunity.id,
    [col("accountid")]: item.opportunity.accountId ?? null,
  })

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="CONTROL / BID"
        title="入札管制"
        description="提出期限ではなく、準備漏れのリスク順に入札・提案案件を制御します。"
        actions={
          <div className="flex flex-wrap gap-2">
            <CoworkButton prompt={coworkPrompts.bidReview} label="Coworkで入札レビュー" />
          </div>
        }
      />

      <DataState isLoading={isLoading} error={error}>
        <section data-tour="bid-control-signals" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <KpiCard label="7日以内" value={`${dueSevenDays}件`} hint="入札・提案の締切" icon={CalendarClock} tone="warn" />
          <KpiCard label="期限超過" value={`${overdue}件`} hint="予定日の見直しが必要" icon={TimerReset} tone={overdue > 0 ? "bad" : "good"} />
          <KpiCard label="平均準備度" value={`${averageReadiness.toFixed(0)}%`} hint="営業日報ベース" icon={ShieldCheck} tone={averageReadiness >= 75 ? "good" : "warn"} />
          <KpiCard label="高リスク" value={`${highRisk}件`} hint="期限と準備の不足" icon={CircleAlert} tone={highRisk > 0 ? "bad" : "good"} />
          <KpiCard label="日報未登録" value={`${missingReports}件`} hint="準備根拠が未確認" icon={FilePenLine} tone={missingReports > 0 ? "warn" : "good"} />
        </section>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-1 rounded-xl border bg-card p-1 shadow-sm">
            {([
              ["risk", "リスク順"],
              ["timeline", "期限タイムライン"],
              ["gates", "ゲート確認"],
            ] as const).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setView(key)}
                aria-pressed={view === key}
                className={cn(
                  "rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                  view === key ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-accent hover:text-accent-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">準備度 = 提案提出・期限遵守・入札準備・見積原価差異の4ゲート</p>
        </div>

        {items.length > 0 ? (
          <>
            {view === "risk" && (
              <div className="grid gap-4 xl:grid-cols-2">
                {items.map((item) => (
                  <BidRiskCard
                    key={item.opportunity.id}
                    item={item}
                    accountName={accountMap.get(item.opportunity.accountId ?? "")?.name}
                    ownerName={users.get(item.opportunity.ownerId ?? "")?.name}
                    onOpen={() => navigate(`/opportunities/${item.opportunity.id}`)}
                    onReport={() => openDailyReport(item)}
                  />
                ))}
              </div>
            )}

            {view === "timeline" && (
              <Card className="overflow-hidden py-0">
                <CardHeader className="px-5 py-5">
                  <CardTitle>期限タイムライン</CardTitle>
                  <CardDescription>期限までの日数と準備度を一本の管理線で比較します。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-0 overflow-x-auto px-5 pb-6">
                  {[...items].sort((a, b) => (a.daysToClose ?? 999) - (b.daysToClose ?? 999)).map((item) => {
                    const position = Math.max(4, Math.min(96, 80 - (item.daysToClose ?? 90)))
                    return (
                      <div key={item.opportunity.id} className="grid min-w-[720px] grid-cols-[240px_minmax(0,1fr)_100px] items-center gap-4 border-b py-4 last:border-b-0">
                        <button type="button" className="min-w-0 text-left" onClick={() => navigate(`/opportunities/${item.opportunity.id}`)}>
                          <p className="truncate text-sm font-semibold">{item.opportunity.name}</p>
                          <p className="mt-1 text-xs text-muted-foreground">{accountMap.get(item.opportunity.accountId ?? "")?.name ?? "発注者未設定"}</p>
                        </button>
                        <div className="relative h-8">
                          <div className="absolute inset-x-0 top-3 h-px bg-border" />
                          <div className="absolute left-[15%] top-1 h-5 w-px bg-rose-300" />
                          <div className="absolute left-[50%] top-1 h-5 w-px bg-amber-300" />
                          <div className="absolute left-[80%] top-1 h-5 w-px bg-emerald-300" />
                          <div
                            className={cn(
                              "absolute top-1 grid h-6 w-6 -translate-x-1/2 place-items-center rounded-full border-2 border-card text-[9px] font-bold text-white shadow-sm",
                              item.risk === "critical" || item.risk === "high" ? "bg-rose-700" : item.risk === "medium" ? "bg-amber-800" : "bg-emerald-700",
                            )}
                            style={{ left: `${position}%` }}
                          >
                            {item.score}
                          </div>
                        </div>
                        <div className="text-right">
                          <p className="font-mono text-sm font-bold">{deadlineLabel(item.daysToClose)}</p>
                          <p className="text-xs text-muted-foreground">{formatMoney(item.opportunity.amount)}</p>
                        </div>
                      </div>
                    )
                  })}
                </CardContent>
              </Card>
            )}

            {view === "gates" && (
              <div className="space-y-4">
                {items.map((item) => (
                  <Card key={item.opportunity.id} className="py-0">
                    <CardContent className="grid gap-5 p-5 lg:grid-cols-[240px_minmax(0,1fr)_auto] lg:items-center">
                      <div className="min-w-0">
                        <button type="button" className="text-left" onClick={() => navigate(`/opportunities/${item.opportunity.id}`)}>
                          <p className="font-semibold [overflow-wrap:anywhere]">{item.opportunity.name}</p>
                          <p className="mt-1 text-xs text-muted-foreground">{deadlineLabel(item.daysToClose)} / {formatDate(item.opportunity.closeDate)}</p>
                        </button>
                      </div>
                      <div className="grid gap-2 sm:grid-cols-4">
                        {item.gates.map((gate) => (
                          <div key={gate.id} className={cn(
                            "rounded-lg border p-3",
                            gate.complete ? "border-emerald-200 bg-emerald-50/60 dark:border-emerald-900 dark:bg-emerald-950/20" : "border-amber-200 bg-amber-50/60 dark:border-amber-900 dark:bg-amber-950/20",
                          )}>
                            <div className="flex items-center gap-2">
                              {gate.complete ? <Check className="h-4 w-4 text-emerald-600" /> : <Clock3 className="h-4 w-4 text-amber-600" />}
                              <span className="text-xs font-semibold">{gate.label}</span>
                            </div>
                            <p className="mt-1 line-clamp-2 text-[11px] text-muted-foreground">{gate.note}</p>
                          </div>
                        ))}
                      </div>
                      <div className="flex justify-end">
                        <Button variant="outline" size="sm" onClick={() => openDailyReport(item)}><FilePenLine className="h-4 w-4" />日報更新</Button>
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
          </>
        ) : (
          <Card className="py-0">
            <CardContent className="py-14 text-center">
              <ListChecks className="mx-auto h-8 w-8 text-emerald-500" />
              <p className="mt-3 font-semibold">入札・提案中の案件はありません</p>
              <p className="mt-1 text-sm text-muted-foreground">案件を提案準備または入札・交渉へ進めると、この画面へ表示されます。</p>
            </CardContent>
          </Card>
        )}
      </DataState>

      <RecordDialog
        entity="dailyReport"
        open={!!newReport}
        onOpenChange={(open) => !open && setNewReport(undefined)}
        initial={newReport}
        title="入札準備日報を追加"
      />
    </div>
  )
}

function BidRiskCard({ item, accountName, ownerName, onOpen, onReport }: {
  item: BidReadiness
  accountName?: string
  ownerName?: string
  onOpen: () => void
  onReport: () => void
}) {
  const riskStyle = {
    critical: "border-destructive/25 bg-destructive/10 text-destructive",
    high: "border-warning/25 bg-warning/10 text-warning",
    medium: "border-primary/25 bg-accent text-accent-foreground",
    low: "border-success/25 bg-success/10 text-success",
  }
  return (
    <Card className="py-0">
      <CardContent className="space-y-4 p-5">
        <div className="flex items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Badge variant="outline" className={riskStyle[item.risk]}>{item.risk === "critical" ? "期限超過" : item.risk === "high" ? "高リスク" : item.risk === "medium" ? "要確認" : "順調"}</Badge>
              <span className="text-xs text-muted-foreground">{accountName ?? "発注者未設定"} / {ownerName ?? "担当未設定"}</span>
            </div>
            <button type="button" onClick={onOpen} className="text-left text-lg font-bold tracking-tight hover:text-primary [overflow-wrap:anywhere]">
              {item.opportunity.name}
            </button>
          </div>
          <div className="shrink-0 text-right">
            <p className="font-mono text-3xl font-bold tabular-nums">{item.score}%</p>
            <p className="text-xs text-muted-foreground">準備完了</p>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-2 text-center">
          <MiniStat label="期限" value={deadlineLabel(item.daysToClose)} />
          <MiniStat label="想定受注" value={formatMoney(item.opportunity.amount)} />
          <MiniStat label="確度" value={`${item.opportunity.probability}%`} />
        </div>

        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {item.gates.map((gate) => (
            <div key={gate.id} className={cn(
              "flex items-center gap-2 rounded-lg border px-3 py-2 text-xs",
              gate.complete ? "border-emerald-200 bg-white/70 text-emerald-800 dark:border-emerald-900 dark:bg-slate-950/30 dark:text-emerald-200" : "border-amber-200 bg-white/70 text-amber-800 dark:border-amber-900 dark:bg-slate-950/30 dark:text-amber-200",
            )}>
              {gate.complete ? <Check className="h-3.5 w-3.5" /> : <Clock3 className="h-3.5 w-3.5" />}
              {gate.label}
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
          <p className="min-w-0 flex-1 text-sm text-muted-foreground [overflow-wrap:anywhere]">
            <span className="mr-1 font-semibold text-foreground">NEXT</span>{item.nextAction}
          </p>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={onReport}><FilePenLine className="h-4 w-4" />日報</Button>
            <Button size="sm" onClick={onOpen}>案件へ<ArrowRight className="h-4 w-4" /></Button>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

function MiniStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-lg border bg-muted/50 px-3 py-2">
      <p className="font-mono text-[9px] uppercase tracking-widest text-muted-foreground">{label}</p>
      <p className="mt-1 text-sm font-bold tabular-nums [overflow-wrap:anywhere]">{value}</p>
    </div>
  )
}
