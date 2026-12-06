import { useMemo, useState } from "react"
import { Link, useNavigate } from "react-router-dom"
import {
  ArrowRight,
  Bot,
  CalendarClock,
  CheckCircle2,
  CircleAlert,
  FilePenLine,
  Mail,
  MapPinned,
  Sparkles,
  Target,
  Timer,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { CoworkButton } from "@/components/crm/cowork-button"
import { DataState } from "@/components/crm/data-state"
import { KpiCard } from "@/components/crm/kpi-card"
import { PageHeader } from "@/components/crm/page-header"
import { RecordDialog } from "@/components/crm/record-dialog"
import type { FormValues } from "@/crm/api"
import { calculateConstructionKpis, kpiTargetFromRow } from "@/crm/construction-kpi"
import {
  buildBidReadiness,
  deadlineLabel,
  rankedPriorityActions,
  recentDealEvents,
} from "@/crm/command-center"
import { formatDate, formatMoney, formatPercent, optionLabel } from "@/crm/format"
import { nextBusinessSlot, openExternal, outlookMailUrl, outlookMeetingUrl } from "@/crm/links"
import { detectBlockers, individualTarget, isOpen, resolveCurrentPeriod, summarize } from "@/crm/metrics"
import { coworkPrompts } from "@/crm/prompts"
import { STAGE_OPTIONS, col } from "@/crm/schema"
import {
  useAccounts,
  useActivities,
  useContacts,
  useCurrentUser,
  useDailyReports,
  useKpiTargets,
  useOpportunities,
  usePeriods,
  useTargets,
  useUserMap,
} from "@/hooks/use-crm"
import { cn } from "@/lib/utils"

const priorityStyle = {
  critical: "border-rose-300 bg-rose-50/80 text-rose-700 dark:border-rose-900 dark:bg-rose-950/20 dark:text-rose-200",
  high: "border-amber-300 bg-amber-50/80 text-amber-700 dark:border-amber-900 dark:bg-amber-950/20 dark:text-amber-200",
  normal: "border-primary/25 bg-accent text-accent-foreground",
} as const

export default function Today() {
  const navigate = useNavigate()
  const opportunities = useOpportunities()
  const activities = useActivities()
  const contacts = useContacts()
  const accounts = useAccounts()
  const targets = useTargets()
  const periods = usePeriods()
  const dailyReports = useDailyReports()
  const kpiTargets = useKpiTargets()
  const { me } = useCurrentUser()
  const users = useUserMap()
  const [report, setReport] = useState<FormValues>()

  const period = useMemo(() => resolveCurrentPeriod(periods.data ?? []), [periods.data])
  const ownerId = me?.id ?? (targets.data ?? []).find((target) => !!target.ownerId)?.ownerId
  const mine = useMemo(
    () => (opportunities.data ?? []).filter((opportunity) => !ownerId || opportunity.ownerId === ownerId),
    [opportunities.data, ownerId],
  )
  const myActivities = useMemo(
    () => (activities.data ?? []).filter((activity) => !ownerId || activity.ownerId === ownerId),
    [activities.data, ownerId],
  )
  const summary = useMemo(() => {
    if (!period) return undefined
    return summarize({
      period,
      target: individualTarget(targets.data ?? [], period, ownerId ?? ""),
      opportunities: mine,
      activities: myActivities,
    })
  }, [period, targets.data, ownerId, mine, myActivities])
  const actions = useMemo(
    () => {
      const personal = rankedPriorityActions(mine, myActivities, period)
      const personalIds = new Set(personal.map((action) => action.opportunity.id))
      const additional = rankedPriorityActions(opportunities.data ?? [], activities.data ?? [], period)
        .filter((action) => !personalIds.has(action.opportunity.id))
      return [...personal, ...additional].slice(0, 3)
    },
    [mine, myActivities, opportunities.data, activities.data, period],
  )
  const commandBlockers = useMemo(
    () => detectBlockers(opportunities.data ?? [], activities.data ?? []).length,
    [opportunities.data, activities.data],
  )
  const kpiActual = useMemo(
    () => calculateConstructionKpis(dailyReports.data ?? []),
    [dailyReports.data],
  )
  const kpiTarget = useMemo(
    () => kpiTargetFromRow(kpiTargets.data?.[0]),
    [kpiTargets.data],
  )
  const bidReadiness = useMemo(
    () => buildBidReadiness(mine, dailyReports.data ?? []).slice(0, 3),
    [mine, dailyReports.data],
  )
  const pulse = useMemo(
    () => recentDealEvents(opportunities.data ?? [], activities.data ?? [], dailyReports.data ?? [], 6),
    [opportunities.data, activities.data, dailyReports.data],
  )
  const accountMap = useMemo(
    () => new Map((accounts.data ?? []).map((account) => [account.id, account])),
    [accounts.data],
  )
  const contactMap = useMemo(
    () => new Map((contacts.data ?? []).map((contact) => [contact.id, contact])),
    [contacts.data],
  )

  const isLoading =
    opportunities.isLoading ||
    activities.isLoading ||
    targets.isLoading ||
    periods.isLoading ||
    dailyReports.isLoading ||
    kpiTargets.isLoading ||
    accounts.isLoading ||
    contacts.isLoading
  const error =
    opportunities.error ??
    activities.error ??
    targets.error ??
    periods.error ??
    dailyReports.error ??
    kpiTargets.error ??
    accounts.error ??
    contacts.error
  const userName = (me ?? users.get(ownerId ?? ""))?.name?.split(" ")[0] ?? "営業担当"
  const dateLabel = new Intl.DateTimeFormat("ja-JP", { month: "long", day: "numeric", weekday: "long" }).format(new Date())

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={`TODAY / ${dateLabel}`}
        title={`${userName}さんの営業指揮席`}
        description="期限・接点・Coworkの成果物をまとめ、次の3アクションから始めます。"
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              onClick={() => setReport({
                [col("name")]: `${dateLabel} 営業日報`,
                [col("reportdate")]: new Date().toISOString().slice(0, 10),
              })}
            >
              <FilePenLine className="h-4 w-4" />営業日報を作成
            </Button>
            <CoworkButton prompt={coworkPrompts.dailyReportInput} label="Coworkで日報案" />
          </div>
        }
      />

      <DataState isLoading={isLoading} error={error}>
        {summary && period ? (
          <>
            <section data-tour="today-signal-strip" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <KpiCard
                label="受注目標まで"
                value={formatMoney(summary.gap)}
                hint={`達成率 ${formatPercent(summary.attainment)}`}
                tone={summary.gap === 0 ? "good" : "warn"}
                icon={Target}
              />
              <KpiCard
                label="7日以内の案件"
                value={`${(opportunities.data ?? []).filter((deal) => {
                  const days = deal.closeDate ? Math.ceil((new Date(deal.closeDate).getTime() - Date.now()) / 86_400_000) : 999
                  return isOpen(deal) && days >= 0 && days <= 7
                }).length}件`}
                hint="入札・受注予定"
                tone="warn"
                icon={CalendarClock}
              />
              <KpiCard
                label="要支援案件"
                value={`${commandBlockers}件`}
                hint="期限・停滞・次アクション"
                tone={commandBlockers > 0 ? "bad" : "good"}
                icon={CircleAlert}
              />
              <KpiCard
                label="提案期限遵守"
                value={`${kpiActual.proposalOnTimeRate.toFixed(0)}%`}
                hint={`目標 ${kpiTarget.proposalOnTimeRate}%`}
                tone={kpiActual.proposalOnTimeRate >= kpiTarget.proposalOnTimeRate ? "good" : "warn"}
                icon={CheckCircle2}
              />
            </section>

            <div className="grid gap-6 xl:grid-cols-[minmax(0,1.55fr)_minmax(340px,0.75fr)]">
              <section data-tour="today-next-actions" className="min-w-0 space-y-3">
                <div className="flex items-end justify-between gap-3">
                  <div>
                    <p className="font-mono text-xs font-semibold uppercase tracking-widest text-primary">Priority queue</p>
                    <h2 className="text-xl font-bold tracking-tight">今日の3アクション</h2>
                    <p className="text-sm text-muted-foreground">期限、滞留日数、確度加重額から優先順に並べています。</p>
                  </div>
                  <Button variant="ghost" size="sm" asChild>
                    <Link to="/opportunities">全案件<ArrowRight className="h-4 w-4" /></Link>
                  </Button>
                </div>

                <div className="space-y-3">
                  {actions.map((action, index) => {
                    const account = accountMap.get(action.opportunity.accountId ?? "")
                    const contact = contactMap.get(action.opportunity.contactId ?? "")
                    const subject = `${account?.name ?? ""} ${action.opportunity.name}`.trim()
                    return (
                      <article
                        key={action.opportunity.id}
                        className="group relative overflow-hidden rounded-2xl border bg-card p-5 shadow-sm transition-colors hover:border-primary/40"
                      >
                        <div aria-hidden="true" className="absolute inset-y-0 left-0 w-1 bg-linear-to-b from-chart-2 to-chart-1" />
                        <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_auto] md:items-center">
                          <div className="min-w-0">
                            <div className="mb-2 flex flex-wrap items-center gap-2">
                              <span className="grid size-8 place-items-center rounded-lg bg-accent font-mono text-xs font-bold text-accent-foreground">0{index + 1}</span>
                              <Badge variant="outline" className={cn("border font-medium", priorityStyle[action.priority])}>{action.deadlineLabel}</Badge>
                              <Badge variant="outline">{optionLabel(STAGE_OPTIONS, action.opportunity.stage)}</Badge>
                              <span className="text-xs text-muted-foreground">{account?.name ?? "発注者未設定"}</span>
                            </div>
                            <button
                              type="button"
                              onClick={() => navigate(`/opportunities/${action.opportunity.id}`)}
                              className="text-left text-lg font-bold tracking-tight [overflow-wrap:anywhere] hover:text-primary"
                            >
                              {action.opportunity.name}
                            </button>
                            <p className="mt-2 text-sm leading-6 text-muted-foreground">{action.reason}</p>
                            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
                              <span className="flex items-center gap-1.5"><Timer className="h-3.5 w-3.5" />{formatMoney(action.opportunity.amount)} × {action.opportunity.probability}%</span>
                              <span className="flex items-center gap-1.5"><MapPinned className="h-3.5 w-3.5" />{action.opportunity.nextStep || "次アクション未設定"}</span>
                              {action.blockers.length > 0 && <span className="flex items-center gap-1.5 text-amber-700 dark:text-amber-300"><CircleAlert className="h-3.5 w-3.5" />障害 {action.blockers.length}件</span>}
                            </div>
                          </div>
                          <div className="flex flex-wrap justify-start gap-2 md:max-w-52 md:justify-end">
                            <Button
                              size="sm"
                              onClick={() => openExternal(outlookMeetingUrl({
                                to: [contact?.email],
                                subject: `【打合せ】${subject}`,
                                body: action.opportunity.nextStep ?? "",
                                start: nextBusinessSlot(),
                              }))}
                              disabled={!contact?.email}
                            >
                              <CalendarClock className="h-4 w-4" />日程を押さえる
                            </Button>
                            <Button
                              size="sm"
                              variant="outline"
                              onClick={() => openExternal(outlookMailUrl({
                                to: [contact?.email],
                                subject: `【ご連絡】${subject}`,
                                body: action.opportunity.nextStep ?? "",
                              }))}
                              disabled={!contact?.email}
                            >
                              <Mail className="h-4 w-4" />下書き
                            </Button>
                            <CoworkButton size="sm" variant="ghost" prompt={coworkPrompts.dealPlan(action.opportunity)} label="Coworkに依頼" />
                          </div>
                        </div>
                      </article>
                    )
                  })}
                  {actions.length === 0 && (
                    <Card className="border-dashed py-0">
                      <CardContent className="py-10 text-center">
                        <CheckCircle2 className="mx-auto h-7 w-7 text-emerald-500" />
                        <p className="mt-3 font-medium">今日の優先アクションはありません</p>
                        <p className="mt-1 text-sm text-muted-foreground">新規案件の作成かCoworkの商談準備から始められます。</p>
                      </CardContent>
                    </Card>
                  )}
                </div>
              </section>

              <aside className="min-w-0 space-y-4">
                <Card className="cockpit-feature overflow-hidden py-0 shadow-md">
                  <CardHeader className="border-b px-5 py-5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <CardTitle className="flex items-center gap-2"><Bot className="h-5 w-5 text-primary" />Cowork inbox</CardTitle>
                        <CardDescription className="mt-1">結果は承認前にCRMへ反映しません。</CardDescription>
                      </div>
                      <Badge variant="secondary">準備できます</Badge>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3 px-5 py-5">
                    <MissionRow
                      title="朝の案件ブリーフ"
                      detail={`${mine.length}件の案件から今日の背景と質問を整理`}
                      prompt={coworkPrompts.salesPrep}
                    />
                    <MissionRow
                      title="営業日報ドラフト"
                      detail="予定・メール・TeamsからKPI項目を確認"
                      prompt={coworkPrompts.dailyReportInput}
                    />
                    <MissionRow
                      title="障害レビュー"
                      detail={`${commandBlockers}件の障害を支援アジェンダへ`}
                      prompt={coworkPrompts.managerReview(`${period.name}の担当案件`)}
                    />
                    <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-3 text-xs text-muted-foreground">
                      <span>最終同期: {new Date().toLocaleTimeString("ja-JP", { hour: "2-digit", minute: "2-digit" })}</span>
                      <Link to="/cowork" className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
                        Mission Center<ArrowRight className="h-3.5 w-3.5" />
                      </Link>
                    </div>
                  </CardContent>
                </Card>

                <Card className="py-0">
                  <CardHeader className="px-5 py-5">
                    <CardTitle>入札の脈拍</CardTitle>
                    <CardDescription>営業日報から見える準備状況</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4 px-5 pb-5">
                    {bidReadiness.map((item) => (
                      <button
                        key={item.opportunity.id}
                        type="button"
                        className="block w-full rounded-xl border p-3 text-left transition-colors hover:border-primary/50 hover:bg-accent/60"
                        onClick={() => navigate(`/opportunities/${item.opportunity.id}`)}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-semibold">{item.opportunity.name}</p>
                            <p className="mt-1 text-xs text-muted-foreground">{item.latestReportDate ? `${formatDate(item.latestReportDate)} 日報` : "営業日報未登録"}</p>
                          </div>
                          <span className={cn(
                            "font-mono text-lg font-bold",
                            item.score >= 75 ? "text-emerald-600" : item.score >= 50 ? "text-amber-600" : "text-rose-600",
                          )}>{item.score}%</span>
                        </div>
                        <div className="mt-2 flex items-center justify-between text-xs">
                          <span className="text-muted-foreground">{deadlineLabel(item.daysToClose)}</span>
                          <span className="min-w-0 text-right font-medium [overflow-wrap:anywhere]">{item.nextAction}</span>
                        </div>
                      </button>
                    ))}
                    {bidReadiness.length === 0 && <p className="py-4 text-center text-sm text-muted-foreground">入札・提案中の案件はありません。</p>}
                  </CardContent>
                </Card>
              </aside>
            </div>

            <div className="grid gap-6 xl:grid-cols-[minmax(0,1.1fr)_minmax(0,0.9fr)]">
              <Card className="min-w-0 overflow-hidden py-0">
                <CardHeader className="px-5 py-5">
                  <CardTitle>Morning Pulse</CardTitle>
                  <CardDescription>案件・日報・活動の新しい事実を一本の時系列で確認します。</CardDescription>
                </CardHeader>
                <CardContent className="px-5 pb-5">
                  <div className="relative space-y-0 before:absolute before:inset-y-3 before:left-3.5 before:w-px before:bg-border">
                    {pulse.map((event) => (
                      <div key={event.id} className="relative flex gap-4 py-2.5">
                        <span className="z-10 mt-1 grid h-7 w-7 shrink-0 place-items-center rounded-full border bg-accent text-accent-foreground">
                          {event.kind === "営業日報" ? <FilePenLine className="h-3.5 w-3.5" /> : event.kind === "営業活動" ? <CalendarClock className="h-3.5 w-3.5" /> : <Sparkles className="h-3.5 w-3.5" />}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-[10px] uppercase tracking-widest text-primary">{event.kind}</span>
                            <span className="text-xs text-muted-foreground">{formatDate(event.occurredAt)}</span>
                          </div>
                          <p className="mt-0.5 text-sm font-medium [overflow-wrap:anywhere]">{event.title}</p>
                        </div>
                      </div>
                    ))}
                    {pulse.length === 0 && <p className="py-5 text-center text-sm text-muted-foreground">新しい接点はまだありません。</p>}
                  </div>
                </CardContent>
              </Card>

              <Card className="relative min-w-0 overflow-hidden py-0">
                <CardHeader className="relative px-5 py-5">
                  <CardTitle>KPI → 次の行動</CardTitle>
                  <CardDescription>結果数字を、そのまま改善アクションへ戻します。</CardDescription>
                </CardHeader>
                <CardContent className="relative grid gap-3 px-5 pb-5 sm:grid-cols-2">
                  <KpiAction
                    label="入札準備完了"
                    value={`${kpiActual.preparationCompletionRate.toFixed(0)}%`}
                    target={kpiTarget.preparationCompletionRate}
                    action={kpiActual.preparationCompletionRate < kpiTarget.preparationCompletionRate ? "未完了案件を入札管制で確認" : "準備完了を維持"}
                  />
                  <KpiAction
                    label="提案リードタイム"
                    value={`${kpiActual.leadTimeDays.toFixed(1)}日`}
                    target={kpiTarget.leadTimeDays}
                    inverse
                    action={kpiActual.leadTimeDays > kpiTarget.leadTimeDays ? "協力会社見積の開始日を前倒し" : "社内レビュー日を維持"}
                  />
                </CardContent>
              </Card>
            </div>
          </>
        ) : (
          <Card><CardContent className="py-10 text-center text-sm text-muted-foreground">対象期間または受注目標がまだ設定されていません。</CardContent></Card>
        )}
      </DataState>

      <RecordDialog
        entity="dailyReport"
        open={!!report}
        onOpenChange={(open) => !open && setReport(undefined)}
        initial={report}
        title="営業日報を作成"
      />
    </div>
  )
}

function MissionRow({ title, detail, prompt }: { title: string; detail: string; prompt: string }) {
  return (
    <div className="rounded-xl border bg-card p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-semibold">{title}</p>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">{detail}</p>
        </div>
        <CoworkButton prompt={prompt} label="依頼" size="sm" variant="outline" />
      </div>
    </div>
  )
}

function KpiAction({ label, value, target, action, inverse = false }: {
  label: string
  value: string
  target: number
  action: string
  inverse?: boolean
}) {
  return (
    <div className="rounded-xl border bg-muted/50 p-4">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-bold tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">目標 {inverse ? `${target}以下` : `${target}%`}</p>
      <p className="mt-3 border-t pt-3 text-xs font-medium leading-5">{action}</p>
    </div>
  )
}
