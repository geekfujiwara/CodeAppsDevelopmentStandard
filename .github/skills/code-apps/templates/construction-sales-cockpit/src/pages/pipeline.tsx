import { useMemo, useState } from "react"
import {
  ArrowRight,
  CalendarPlus,
  CircleAlert,
  Gauge,
  MessageSquare,
  Pencil,
  Target,
  TrendingUp,
} from "lucide-react"
import { Bar, BarChart, CartesianGrid, Cell, Legend, ReferenceLine, ResponsiveContainer, Scatter, ScatterChart, Tooltip, XAxis, YAxis, ZAxis } from "recharts"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { CoworkButton } from "@/components/crm/cowork-button"
import { DataState } from "@/components/crm/data-state"
import { KpiCard } from "@/components/crm/kpi-card"
import { PageHeader } from "@/components/crm/page-header"
import { FormModal } from "@/components/form-modal"
import { saveEntity } from "@/crm/api"
import {
  calculateConstructionKpis,
  defaultKpiTarget,
  kpiTargetFromRow,
  weeklyConstructionKpiTrend,
  type ConstructionKpiTarget,
} from "@/crm/construction-kpi"
import { dealGravityMap, deadlineLabel } from "@/crm/command-center"
import { formatCoverage, formatMoney, formatPercent } from "@/crm/format"
import { nextBusinessSlot, openExternal, teamsChatUrl, teamsMeetingUrl } from "@/crm/links"
import {
  forecastCategory,
  individualTarget,
  organizationTarget,
  resolveCurrentPeriod,
  summarize,
  targetsFor,
  weightedAmount,
  type Health,
} from "@/crm/metrics"
import { coworkPrompts } from "@/crm/prompts"
import { ENTITIES, TargetType, col } from "@/crm/schema"
import {
  useActivities,
  useCurrentUser,
  useDailyReports,
  useKpiTargets,
  useOpportunities,
  usePeriods,
  useTargets,
  useUserMap,
} from "@/hooks/use-crm"
import { cn } from "@/lib/utils"

const selectClass = "h-9 rounded-md border border-input bg-background px-3 text-sm"
const chartTick = { fontSize: 11, fill: "var(--muted-foreground)" }

type Scope = "org" | "team"

export default function Pipeline() {
  const opportunities = useOpportunities()
  const activities = useActivities()
  const targets = useTargets()
  const periods = usePeriods()
  const dailyReports = useDailyReports()
  const kpiTargets = useKpiTargets()
  const users = useUserMap()
  const { me } = useCurrentUser()
  const [periodId, setPeriodId] = useState<string>()
  const [scope, setScope] = useState<Scope>("org")
  const [editingKpi, setEditingKpi] = useState(false)
  const [draft, setDraft] = useState<ConstructionKpiTarget>(defaultKpiTarget())

  const period = useMemo(
    () => (periods.data ?? []).find((item) => item.id === periodId) ?? resolveCurrentPeriod(periods.data ?? []),
    [periods.data, periodId],
  )
  const target = useMemo(() => kpiTargetFromRow(kpiTargets.data?.[0]), [kpiTargets.data])
  const kpiActual = useMemo(() => calculateConstructionKpis(dailyReports.data ?? []), [dailyReports.data])
  const kpiTrend = useMemo(() => weeklyConstructionKpiTrend(dailyReports.data ?? []), [dailyReports.data])
  const scoped = useMemo(() => {
    if (!period) return undefined
    const team = me && scope === "team"
      ? new Set([me.id, ...[...users.values()].filter((user) => user.managerId === me.id).map((user) => user.id)])
      : undefined
    const visible = (ownerId?: string) => !team || (!!ownerId && team.has(ownerId))
    const scopedOpportunities = (opportunities.data ?? []).filter((opportunity) => visible(opportunity.ownerId))
    const scopedActivities = (activities.data ?? []).filter((activity) => visible(activity.ownerId))
    const memberIds = new Set<string>()
    for (const item of targetsFor(targets.data ?? [], period)) {
      if (item.type === TargetType.Individual && item.ownerId && visible(item.ownerId)) memberIds.add(item.ownerId)
    }
    for (const opportunity of scopedOpportunities) {
      if (opportunity.ownerId) memberIds.add(opportunity.ownerId)
    }
    const members = [...memberIds].map((id) => ({
      id,
      name: users.get(id)?.name ?? "未設定ユーザー",
      email: users.get(id)?.email,
      summary: summarize({
        period,
        target: individualTarget(targets.data ?? [], period, id),
        opportunities: scopedOpportunities.filter((opportunity) => opportunity.ownerId === id),
        activities: scopedActivities.filter((activity) => activity.ownerId === id),
      }),
    })).sort((a, b) => a.summary.forecastRate - b.summary.forecastRate)
    const summary = summarize({
      period,
      target: organizationTarget(targets.data ?? [], period, team),
      opportunities: scopedOpportunities,
      activities: scopedActivities,
    })
    return { opportunities: scopedOpportunities, members, summary }
  }, [period, me, scope, users, opportunities.data, activities.data, targets.data])
  const gravity = useMemo(
    () => dealGravityMap(scoped?.opportunities ?? [], dailyReports.data ?? []),
    [scoped?.opportunities, dailyReports.data],
  )
  const weightedBuckets = useMemo(() => {
    const result = { commit: 0, bestCase: 0, pipeline: 0 }
    for (const opportunity of scoped?.summary.openDeals ?? []) {
      if (!period) continue
      const close = opportunity.closeDate?.slice(0, 10)
      if (!close || close < period.start || close > period.end) continue
      result[forecastCategory(opportunity)] += weightedAmount(opportunity)
    }
    return result
  }, [scoped?.summary.openDeals, period])

  const isLoading =
    opportunities.isLoading ||
    activities.isLoading ||
    targets.isLoading ||
    periods.isLoading ||
    dailyReports.isLoading ||
    kpiTargets.isLoading
  const error =
    opportunities.error ??
    activities.error ??
    targets.error ??
    periods.error ??
    dailyReports.error ??
    kpiTargets.error

  const saveTarget = async () => {
    try {
      const existing = kpiTargets.data?.[0]
      await saveEntity(ENTITIES.kpiTarget, {
        [col("name")]: existing ? String(existing[col("name")] ?? "建設営業KPI目標") : "建設営業KPI目標",
        [col("bidwinrate")]: draft.bidWinRate,
        [col("proposalontimerate")]: draft.proposalOnTimeRate,
        [col("preparationcompletionrate")]: draft.preparationCompletionRate,
        [col("leadtimedays")]: draft.leadTimeDays,
        [col("costvariancerate")]: draft.costVarianceRate,
        [col("clientvisitcount")]: draft.clientVisitCount,
      }, existing ? String(existing[ENTITIES.kpiTarget.idField]) : undefined)
      await kpiTargets.refetch()
      setEditingKpi(false)
      toast.success("建設営業KPI目標を更新しました")
    } catch (saveError) {
      toast.error(saveError instanceof Error ? saveError.message : "KPI目標の更新に失敗しました")
    }
  }

  const openTargetEditor = () => {
    setDraft(target)
    setEditingKpi(true)
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="ANALYZE / PIPELINE"
        title="Pipeline command"
        description="受注見通し、案件の重力、KPIの因果、チーム支援を同じ判断面に置きます。"
        actions={
          <div className="flex flex-wrap gap-2">
            <select className={selectClass} value={period?.id ?? ""} onChange={(event) => setPeriodId(event.target.value)} aria-label="会計期間">
              {(periods.data ?? []).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
            <select className={selectClass} value={scope} onChange={(event) => setScope(event.target.value as Scope)} aria-label="分析範囲" disabled={!me}>
              <option value="org">組織全体</option>
              <option value="team">自分のチーム</option>
            </select>
            <Button variant="outline" size="sm" onClick={openTargetEditor}><Pencil className="h-4 w-4" />KPI目標</Button>
            <CoworkButton prompt={coworkPrompts.managerReview(`${period?.name ?? "今期"}の${scope === "team" ? "自チーム" : "組織"}`)} label="Coworkで予測レビュー" />
          </div>
        }
      />

      <DataState isLoading={isLoading} error={error}>
        {scoped && period ? (
          <>
            <section data-tour="pipeline-waterfall" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <KpiCard
                label="受注実績"
                value={formatMoney(scoped.summary.won)}
                hint={`目標 ${formatMoney(scoped.summary.target)} / ${formatPercent(scoped.summary.attainment)}`}
                icon={Target}
                tone={scoped.summary.attainment >= 1 ? "good" : "default"}
              />
              <KpiCard
                label="着地見込み"
                value={formatMoney(scoped.summary.forecast)}
                hint={`${formatPercent(scoped.summary.forecastRate)} / 不足 ${formatMoney(scoped.summary.gap)}`}
                icon={TrendingUp}
                tone={scoped.summary.health === "on-track" || scoped.summary.health === "achieved" ? "good" : "warn"}
              />
              <KpiCard
                label="カバレッジ"
                value={formatCoverage(scoped.summary.coverage)}
                hint={`今期候補 ${formatMoney(scoped.summary.openInPeriod)}`}
                icon={Gauge}
                tone={scoped.summary.coverage >= 3 ? "good" : scoped.summary.coverage >= 1 ? "warn" : "bad"}
              />
              <KpiCard
                label="要支援案件"
                value={`${scoped.summary.blockers.length}件`}
                hint={`${scoped.members.filter((member) => member.summary.health === "off-track" || member.summary.health === "at-risk").length}名に支援が必要`}
                icon={CircleAlert}
                tone={scoped.summary.blockers.length > 0 ? "warn" : "good"}
              />
            </section>

            <div className="grid gap-6 xl:grid-cols-[minmax(0,0.95fr)_minmax(0,1.35fr)]">
              <Card className="min-w-0 overflow-hidden py-0">
                <CardHeader className="border-b px-5 py-5">
                  <CardTitle>受注ウォーターフォール</CardTitle>
                  <CardDescription>確度加重で、目標から不足までを分解します。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-4 px-5 py-5">
                  {[
                    { label: "目標", value: scoped.summary.target, color: "var(--foreground)" },
                    { label: "受注", value: scoped.summary.won, color: "var(--success)" },
                    { label: "Commit", value: weightedBuckets.commit, color: "var(--chart-1)" },
                    { label: "Best Case", value: weightedBuckets.bestCase, color: "var(--chart-2)" },
                    { label: "Pipeline", value: weightedBuckets.pipeline, color: "var(--chart-3)" },
                    { label: "不足", value: Math.max(scoped.summary.target - scoped.summary.forecast, 0), color: "var(--warning)" },
                  ].map((item) => (
                    <div key={item.label} className="grid grid-cols-[68px_minmax(0,1fr)_minmax(75px,auto)] items-center gap-2">
                      <span className="min-w-0 text-xs font-medium">{item.label}</span>
                      <div className="h-2.5 min-w-0 overflow-hidden rounded-full bg-muted">
                        <div
                          className="h-full rounded-full transition-[width]"
                          style={{ width: `${Math.min(100, scoped.summary.target > 0 ? item.value / scoped.summary.target * 100 : 0)}%`, backgroundColor: item.color }}
                        />
                      </div>
                      <span className="min-w-0 text-right text-xs font-semibold tabular-nums [overflow-wrap:anywhere]">{formatMoney(item.value)}</span>
                    </div>
                  ))}
                  <div className="rounded-xl border bg-muted/50 p-3 text-sm">
                    <span className="font-semibold">読み方:</span> 着地 {formatMoney(scoped.summary.forecast)}、目標差 {formatMoney(Math.max(scoped.summary.target - scoped.summary.forecast, 0))}。
                    案件の確度と期限の変化が、そのまま不足へ反映されます。
                  </div>
                </CardContent>
              </Card>

              <Card className="min-w-0 overflow-hidden py-0">
                <CardHeader className="border-b px-5 py-5">
                  <CardTitle>案件重力マップ</CardTitle>
                  <CardDescription>X=期限、Y=確度。点の大きさは金額、色は準備度です。</CardDescription>
                </CardHeader>
                <CardContent className="h-[380px] min-w-0 px-2 py-4">
                  {gravity.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <ScatterChart margin={{ top: 20, right: 28, bottom: 28, left: 12 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                        <XAxis type="number" dataKey="days" name="期限まで" unit="日" domain={[-15, "dataMax + 15"]} tick={chartTick} />
                        <YAxis type="number" dataKey="probability" name="確度" unit="%" domain={[0, 100]} tick={chartTick} />
                        <ZAxis type="number" dataKey="amount" range={[80, 700]} name="想定受注額" />
                        <ReferenceLine x={0} stroke="var(--destructive)" strokeDasharray="4 4" />
                        <ReferenceLine y={70} stroke="var(--chart-2)" strokeDasharray="4 4" />
                        <Tooltip
                          cursor={{ strokeDasharray: "3 3" }}
                          content={({ active, payload }) => {
                            const point = payload?.[0]?.payload
                            if (!active || !point) return null
                            return (
                              <div className="max-w-xs rounded-lg border bg-background p-3 text-xs shadow-xl">
                                <p className="font-semibold [overflow-wrap:anywhere]">{point.name}</p>
                                <p className="mt-1 text-muted-foreground">{deadlineLabel(point.days)} / 確度 {point.probability}%</p>
                                <p className="text-muted-foreground">想定 {formatMoney(point.amount)} / 準備 {point.readiness}%</p>
                              </div>
                            )
                          }}
                        />
                        <Scatter data={gravity} name="案件" isAnimationActive={false}>
                          {gravity.map((point) => (
                            <Cell
                              key={point.id}
                              fill={point.readiness >= 75 ? "var(--success)" : point.readiness >= 50 ? "var(--warning)" : "var(--destructive)"}
                              fillOpacity={0.82}
                              stroke="var(--card)"
                              strokeWidth={2}
                            />
                          ))}
                        </Scatter>
                      </ScatterChart>
                    </ResponsiveContainer>
                  ) : <p className="grid h-full place-items-center text-sm text-muted-foreground">表示できる進行中案件がありません。</p>}
                </CardContent>
              </Card>
            </div>

            <Card data-tour="pipeline-kpi-causality" className="overflow-hidden py-0">
              <CardHeader className="border-b px-5 py-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <CardTitle>KPI因果フロー</CardTitle>
                    <CardDescription>発注者接点から入札受注率までを一本の因果として追います。</CardDescription>
                  </div>
                  <Badge variant="outline">{kpiTrend.length}週の推移</Badge>
                </div>
              </CardHeader>
              <CardContent className="p-5">
                <div className="grid gap-3 lg:grid-cols-5">
                  <CausalStep
                    label="発注者訪問"
                    value={`${kpiActual.clientVisitCount}件`}
                    target={`${target.clientVisitCount}件/月`}
                    status={kpiActual.clientVisitCount >= target.clientVisitCount}
                  />
                  <CausalStep
                    label="提案提出"
                    value={`${kpiActual.proposalsSubmitted}件`}
                    target="提出基盤"
                    status={kpiActual.proposalsSubmitted > 0}
                  />
                  <CausalStep
                    label="期限遵守"
                    value={`${kpiActual.proposalOnTimeRate.toFixed(0)}%`}
                    target={`目標 ${target.proposalOnTimeRate}%`}
                    status={kpiActual.proposalOnTimeRate >= target.proposalOnTimeRate}
                  />
                  <CausalStep
                    label="入札準備"
                    value={`${kpiActual.preparationCompletionRate.toFixed(0)}%`}
                    target={`目標 ${target.preparationCompletionRate}%`}
                    status={kpiActual.preparationCompletionRate >= target.preparationCompletionRate}
                  />
                  <CausalStep
                    label="入札受注率"
                    value={`${kpiActual.bidWinRate.toFixed(0)}%`}
                    target={`目標 ${target.bidWinRate}%`}
                    status={kpiActual.bidWinRate >= target.bidWinRate}
                    final
                  />
                </div>
              </CardContent>
            </Card>

            <div className="grid gap-6 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,0.75fr)]">
              <Card className="min-w-0 py-0">
                <CardHeader className="border-b px-5 py-5">
                  <CardTitle>チーム支援レーン</CardTitle>
                  <CardDescription>責めるためではなく、マネージャーが障害を除くための順序です。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-0 px-5 pb-5">
                  {scoped.members.map((member) => (
                    <div key={member.id} className="grid gap-4 border-b py-4 last:border-b-0 lg:grid-cols-[180px_minmax(0,1fr)_auto] lg:items-center">
                      <div className="min-w-0">
                        <p className="font-semibold">{member.name}</p>
                        <HealthLabel health={member.summary.health} />
                      </div>
                      <div className="grid gap-2 sm:grid-cols-3">
                        <SupportStat label="着地" value={formatPercent(member.summary.forecastRate)} />
                        <SupportStat label="カバレッジ" value={formatCoverage(member.summary.coverage)} />
                        <SupportStat label="障害" value={`${member.summary.blockers.length}件`} />
                      </div>
                      <div className="flex flex-wrap justify-end gap-2">
                        <Button
                          variant="outline"
                          size="sm"
                          disabled={!member.email}
                          onClick={() => openExternal(teamsMeetingUrl({
                            to: [member.email],
                            subject: `1on1: ${period.name} の受注支援`,
                            body: `着地見込み ${formatPercent(member.summary.forecastRate)}、障害 ${member.summary.blockers.length} 件`,
                            start: nextBusinessSlot(),
                          }))}
                        >
                          <CalendarPlus className="h-4 w-4" />1on1
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={!member.email}
                          onClick={() => openExternal(teamsChatUrl([member.email], "案件の障害を確認したいです。支援できることはありますか？"))}
                        >
                          <MessageSquare className="h-4 w-4" />声かけ
                        </Button>
                      </div>
                    </div>
                  ))}
                  {scoped.members.length === 0 && <p className="py-8 text-center text-sm text-muted-foreground">対象メンバーがいません。</p>}
                </CardContent>
              </Card>

              <Card className="min-w-0 overflow-hidden py-0">
                <CardHeader className="border-b px-5 py-5">
                  <CardTitle>建設営業KPIトレンド</CardTitle>
                  <CardDescription>直近6週の運用変化を確認します。</CardDescription>
                </CardHeader>
                <CardContent className="h-72 min-w-0 px-2 py-4">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={kpiTrend}>
                      <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                      <XAxis dataKey="label" tick={chartTick} />
                      <YAxis tick={chartTick} />
                      <Tooltip contentStyle={{ backgroundColor: "var(--popover)", borderColor: "var(--border)", color: "var(--popover-foreground)" }} />
                      <Legend />
                      <Bar dataKey="proposalOnTimeRate" name="期限遵守率" fill="var(--chart-1)" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                      <Bar dataKey="preparationCompletionRate" name="準備完了率" fill="var(--chart-2)" radius={[4, 4, 0, 0]} isAnimationActive={false} />
                    </BarChart>
                  </ResponsiveContainer>
                </CardContent>
              </Card>
            </div>
          </>
        ) : (
          <Card><CardContent className="py-12 text-center text-sm text-muted-foreground">分析する会計期間と受注目標を設定してください。</CardContent></Card>
        )}
      </DataState>

      <FormModal
        open={editingKpi}
        onOpenChange={setEditingKpi}
        title="建設営業KPI目標"
        description="ダッシュボード、Pipeline、入札管制で共有する目標値を更新します。"
        onSave={() => void saveTarget()}
        saveLabel="目標を保存"
        maxWidth="lg"
      >
        <div className="grid gap-4 sm:grid-cols-2">
          {([
            ["bidWinRate", "入札受注率目標（%）"],
            ["proposalOnTimeRate", "提案期限遵守率目標（%）"],
            ["preparationCompletionRate", "入札準備完了率目標（%）"],
            ["leadTimeDays", "提案リードタイム目標（日）"],
            ["costVarianceRate", "見積原価差異目標（±%）"],
            ["clientVisitCount", "発注者訪問目標（件/月）"],
          ] as const).map(([key, label]) => (
            <div key={key} className="min-w-0 space-y-1.5">
              <Label htmlFor={`pipeline-${key}`}>{label}</Label>
              <Input
                id={`pipeline-${key}`}
                type="number"
                value={draft[key]}
                onChange={(event) => setDraft((previous) => ({ ...previous, [key]: Number(event.target.value) || 0 }))}
              />
            </div>
          ))}
        </div>
      </FormModal>
    </div>
  )
}

function CausalStep({ label, value, target, status, final = false }: {
  label: string
  value: string
  target: string
  status: boolean
  final?: boolean
}) {
  return (
    <div className="relative min-w-0 rounded-xl border bg-muted/40 p-4">
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{label}</span>
        {!final && <ArrowRight className="hidden h-3.5 w-3.5 text-muted-foreground lg:block" />}
      </div>
      <p className="mt-2 text-2xl font-bold tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-muted-foreground">{target}</p>
      <p className={cn("mt-2 text-xs font-medium", status ? "text-success" : "text-warning")}>{status ? "達成" : "要確認"}</p>
      <div className={cn("mt-3 h-1 rounded-full", status ? "bg-success" : "bg-warning")} />
    </div>
  )
}

function SupportStat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-lg bg-muted/60 p-2">
      <p className="font-mono text-[9px] uppercase tracking-widest text-muted-foreground">{label}</p>
      <p className="mt-1 text-sm font-bold tabular-nums">{value}</p>
    </div>
  )
}

function HealthLabel({ health }: { health: Health }) {
  const config = {
    achieved: ["達成", "text-success"],
    "on-track": ["順調", "text-success"],
    "at-risk": ["要注意", "text-warning"],
    "off-track": ["要支援", "text-destructive"],
    "no-target": ["目標未設定", "text-muted-foreground"],
  }[health]
  return <span className={cn("text-xs font-medium", config[1])}>{config[0]}</span>
}
