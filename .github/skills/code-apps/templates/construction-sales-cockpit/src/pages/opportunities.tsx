import { useMemo, useState } from "react"
import { useNavigate } from "react-router-dom"
import { ArrowRight, CalendarClock, LayoutGrid, List, Plus, Search, Sparkles, Target } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/progress"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { DataState } from "@/components/crm/data-state"
import { KpiCard } from "@/components/crm/kpi-card"
import { PageHeader } from "@/components/crm/page-header"
import { RecordDialog } from "@/components/crm/record-dialog"
import { bidReadinessForOpportunity, deadlineLabel } from "@/crm/command-center"
import { formatDate, formatMoney, optionLabel } from "@/crm/format"
import { isOpen } from "@/crm/metrics"
import { STAGE_OPTIONS } from "@/crm/schema"
import { useAccounts, useDailyReports, useKpiTargets, useOpportunities, useUserMap } from "@/hooks/use-crm"
import { kpiTargetFromRow } from "@/crm/construction-kpi"
import { cn } from "@/lib/utils"

const selectClass = "h-10 rounded-lg border border-input bg-background px-3 text-sm shadow-sm"

export default function Opportunities() {
  const navigate = useNavigate()
  const opportunities = useOpportunities()
  const accounts = useAccounts()
  const dailyReports = useDailyReports()
  const kpiTargets = useKpiTargets()
  const users = useUserMap()
  const [query, setQuery] = useState("")
  const [stage, setStage] = useState("open")
  const [owner, setOwner] = useState("all")
  const [layout, setLayout] = useState<"grid" | "list">("grid")
  const [creating, setCreating] = useState(false)

  const target = useMemo(() => kpiTargetFromRow(kpiTargets.data?.[0]), [kpiTargets.data])
  const accountName = useMemo(
    () => new Map((accounts.data ?? []).map((account) => [account.id, account.name])),
    [accounts.data],
  )
  const owners = useMemo(
    () => [...new Set((opportunities.data ?? []).map((opportunity) => opportunity.ownerId).filter((id): id is string => !!id))],
    [opportunities.data],
  )
  const rows = useMemo(() => {
    const term = query.trim().toLowerCase()
    return (opportunities.data ?? []).filter((opportunity) =>
      (stage === "all" || (stage === "open" ? isOpen(opportunity) : opportunity.stage === Number(stage))) &&
      (owner === "all" || opportunity.ownerId === owner) &&
      (!term || opportunity.name.toLowerCase().includes(term) || (accountName.get(opportunity.accountId ?? "") ?? "").toLowerCase().includes(term)),
    )
  }, [opportunities.data, query, stage, owner, accountName])
  const readinessMap = useMemo(
    () => new Map(rows.map((opportunity) => [
      opportunity.id,
      bidReadinessForOpportunity(opportunity, dailyReports.data ?? [], target.costVarianceRate),
    ])),
    [rows, dailyReports.data, target.costVarianceRate],
  )
  const total = rows.reduce((sum, opportunity) => sum + opportunity.amount, 0)
  const stageCounts = STAGE_OPTIONS.filter((item) => item.label !== "失注").map((item) => ({
    ...item,
    count: rows.filter((opportunity) => opportunity.stage === item.value).length,
  }))

  const isLoading = opportunities.isLoading || accounts.isLoading || dailyReports.isLoading || kpiTargets.isLoading
  const error = opportunities.error ?? accounts.error ?? dailyReports.error ?? kpiTargets.error

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="WORKSPACE / DEAL ROOM"
        title="案件ルーム"
        description="案件を検索し、期限・確度・準備度が分かる状態でDeal Roomへ入ります。"
        actions={<Button size="sm" onClick={() => setCreating(true)}><Plus className="h-4 w-4" />案件を追加</Button>}
      />

      <DataState isLoading={isLoading} error={error}>
        <section data-tour="opportunities-toolbar" className="grid gap-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard label="表示案件" value={`${rows.length}件`} hint={formatMoney(total)} icon={CalendarClock} />
            <KpiCard label="入札・交渉" value={`${stageCounts.find((item) => item.label === "入札・交渉")?.count ?? 0}件`} hint="次の受注候補" icon={Target} />
            <KpiCard label="平均確度" value={`${rows.length > 0 ? Math.round(rows.reduce((sum, item) => sum + item.probability, 0) / rows.length) : 0}%`} hint="表示範囲" icon={Sparkles} />
            <KpiCard label="準備未完了" value={`${[...readinessMap.values()].filter((item) => item.score < 75 && isOpen(item.opportunity)).length}件`} hint="営業日報ベース" />
          </div>

          <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3 shadow-sm">
            <div className="relative min-w-0 flex-1 sm:max-w-md">
              <Search className="absolute left-3 top-3 h-4 w-4 text-muted-foreground" />
              <Input className="h-10 pl-9" placeholder="案件名・発注者で検索" value={query} onChange={(event) => setQuery(event.target.value)} />
            </div>
            <select className={selectClass} value={stage} onChange={(event) => setStage(event.target.value)} aria-label="案件ステージ">
              <option value="open">進行中</option>
              <option value="all">すべて</option>
              {STAGE_OPTIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
            <select className={selectClass} value={owner} onChange={(event) => setOwner(event.target.value)} aria-label="担当者">
              <option value="all">全担当者</option>
              {owners.map((id) => <option key={id} value={id}>{users.get(id)?.name ?? id}</option>)}
            </select>
            <div className="ml-auto flex rounded-lg border bg-muted/30 p-1">
              <Button variant={layout === "grid" ? "default" : "ghost"} size="icon-sm" onClick={() => setLayout("grid")} aria-label="カード表示"><LayoutGrid className="h-4 w-4" /></Button>
              <Button variant={layout === "list" ? "default" : "ghost"} size="icon-sm" onClick={() => setLayout("list")} aria-label="一覧表示"><List className="h-4 w-4" /></Button>
            </div>
          </div>
        </section>

        {rows.length > 0 && layout === "grid" && (
          <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
            {rows.map((opportunity) => {
              const readiness = readinessMap.get(opportunity.id)
              const score = readiness?.score ?? 0
              return (
                <Card
                  key={opportunity.id}
                  className="group min-w-0 cursor-pointer overflow-hidden py-0 transition-colors hover:border-primary/45"
                  onClick={() => navigate(`/opportunities/${opportunity.id}`)}
                >
                  <div className={cn("h-1.5 w-full", score >= 75 ? "bg-emerald-500" : score >= 50 ? "bg-amber-500" : "bg-rose-500")} />
                  <CardHeader className="px-5 py-5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Badge variant="outline">{optionLabel(STAGE_OPTIONS, opportunity.stage)}</Badge>
                      <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{deadlineLabel(readiness?.daysToClose)}</span>
                    </div>
                    <CardTitle className="mt-2 text-lg leading-7 [overflow-wrap:anywhere]">{opportunity.name}</CardTitle>
                    <CardDescription>{accountName.get(opportunity.accountId ?? "") ?? "発注者未設定"}</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4 px-5 pb-5">
                    <div className="grid grid-cols-2 gap-3">
                      <DealMetric label="想定受注" value={formatMoney(opportunity.amount)} icon={Target} />
                      <DealMetric label="確度" value={`${opportunity.probability}%`} icon={Sparkles} />
                    </div>
                    <div>
                      <div className="mb-2 flex items-center justify-between text-xs">
                        <span className="text-muted-foreground">入札準備度</span>
                        <span className="font-mono font-bold">{score}%</span>
                      </div>
                      <Progress value={score} />
                    </div>
                    <div className="rounded-lg bg-muted/60 p-3">
                      <p className="font-mono text-[9px] uppercase tracking-widest text-muted-foreground">Next</p>
                      <p className="mt-1 line-clamp-2 text-sm font-medium leading-5">{opportunity.nextStep || readiness?.nextAction || "次アクション未設定"}</p>
                    </div>
                    <div className="flex items-center justify-between border-t pt-3 text-xs text-muted-foreground">
                      <span>{users.get(opportunity.ownerId ?? "")?.name ?? "担当未設定"} / {formatDate(opportunity.closeDate)}</span>
                      <span className="inline-flex items-center gap-1 font-semibold text-primary">Deal Room<ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" /></span>
                    </div>
                  </CardContent>
                </Card>
              )
            })}
          </div>
        )}

        {rows.length > 0 && layout === "list" && (
          <Card className="min-w-0 py-0">
            <CardContent className="overflow-x-auto p-0">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>案件名</TableHead>
                    <TableHead>発注者</TableHead>
                    <TableHead>ステージ</TableHead>
                    <TableHead className="text-right">金額</TableHead>
                    <TableHead className="text-right">確度</TableHead>
                    <TableHead className="text-right">準備度</TableHead>
                    <TableHead>期限</TableHead>
                    <TableHead>担当者</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((opportunity) => {
                    const readiness = readinessMap.get(opportunity.id)
                    return (
                      <TableRow key={opportunity.id} className="cursor-pointer" onClick={() => navigate(`/opportunities/${opportunity.id}`)}>
                        <TableCell className="font-semibold">{opportunity.name}</TableCell>
                        <TableCell>{accountName.get(opportunity.accountId ?? "") ?? "—"}</TableCell>
                        <TableCell><Badge variant="outline">{optionLabel(STAGE_OPTIONS, opportunity.stage)}</Badge></TableCell>
                        <TableCell className="text-right tabular-nums">{formatMoney(opportunity.amount)}</TableCell>
                        <TableCell className="text-right tabular-nums">{opportunity.probability}%</TableCell>
                        <TableCell className="text-right tabular-nums">{readiness?.score ?? 0}%</TableCell>
                        <TableCell>{deadlineLabel(readiness?.daysToClose)}</TableCell>
                        <TableCell>{users.get(opportunity.ownerId ?? "")?.name ?? "—"}</TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        )}

        {rows.length === 0 && (
          <Card className="border-dashed py-0">
            <CardContent className="py-14 text-center">
              <CalendarClock className="mx-auto h-8 w-8 text-muted-foreground" />
              <p className="mt-3 font-semibold">該当する案件がありません</p>
              <p className="mt-1 text-sm text-muted-foreground">検索条件を変えるか、新しい案件を作成してください。</p>
              <Button className="mt-4" variant="outline" onClick={() => setCreating(true)}><Plus className="h-4 w-4" />案件を追加</Button>
            </CardContent>
          </Card>
        )}
      </DataState>

      <RecordDialog entity="opportunity" open={creating} onOpenChange={setCreating} />
    </div>
  )
}

function DealMetric({ label, value, icon: Icon }: { label: string; value: string; icon: typeof Target }) {
  return (
    <div className="min-w-0 rounded-lg border bg-muted/50 p-3">
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground"><Icon className="h-3.5 w-3.5" />{label}</div>
      <p className="mt-1 font-bold tabular-nums [overflow-wrap:anywhere]">{value}</p>
    </div>
  )
}
