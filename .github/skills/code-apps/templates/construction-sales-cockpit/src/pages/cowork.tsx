import { useMemo, useState } from "react"
import {
  CalendarSync,
  Check,
  CheckCircle2,
  ChevronRight,
  ClipboardCheck,
  ExternalLink,
  FileSearch,
  FileText,
  LockKeyhole,
  Send,
  ShieldCheck,
  Sparkles,
  Users,
} from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Textarea } from "@/components/ui/textarea"
import { CoworkButton } from "@/components/crm/cowork-button"
import { DataState } from "@/components/crm/data-state"
import { PageHeader } from "@/components/crm/page-header"
import { formatDate, formatMoney } from "@/crm/format"
import { COPILOT_COWORK_URL } from "@/crm/links"
import { coworkPrompts } from "@/crm/prompts"
import { useOpportunities, usePeriods } from "@/hooks/use-crm"
import { resolveCurrentPeriod } from "@/crm/metrics"
import { cn } from "@/lib/utils"

type MissionKey = "brief" | "daily-report" | "bid-review" | "blocker-review"

const missions = [
  {
    key: "brief" as const,
    icon: FileSearch,
    title: "案件ブリーフ",
    short: "商談前の事実と次の質問",
    deliverable: "案件準備ブリーフ",
    duration: "10–20分",
    sources: ["予定表", "メール", "Teams", "Dataverse", "公開情報"],
    prompt: () => coworkPrompts.salesPrep,
  },
  {
    key: "daily-report" as const,
    icon: CalendarSync,
    title: "営業日報",
    short: "接点からKPI日報を作成",
    deliverable: "営業日報登録案",
    duration: "5–10分",
    sources: ["予定表", "メール", "Teams", "案件"],
    prompt: () => coworkPrompts.dailyReportInput,
  },
  {
    key: "bid-review" as const,
    icon: ShieldCheck,
    title: "入札準備レビュー",
    short: "仕様・期限・見積・協力会社",
    deliverable: "入札チェックリスト",
    duration: "15–30分",
    sources: ["案件資料", "Dataverse", "メール", "ファイル"],
    prompt: () => coworkPrompts.bidReview,
  },
  {
    key: "blocker-review" as const,
    icon: Users,
    title: "障害レビュー",
    short: "担当者別の支援と1on1",
    deliverable: "1on1アジェンダ",
    duration: "10–15分",
    sources: ["案件", "受注目標", "営業活動", "Teams"],
    prompt: (period: string) => coworkPrompts.managerReview(`${period}の案件`),
  },
]

export default function Cowork() {
  const opportunities = useOpportunities()
  const periods = usePeriods()
  const [selected, setSelected] = useState<MissionKey>("brief")
  const [opportunityId, setOpportunityId] = useState("")
  const [outcome, setOutcome] = useState("")

  const period = useMemo(() => resolveCurrentPeriod(periods.data ?? []), [periods.data])
  const activeMission = missions.find((mission) => mission.key === selected) ?? missions[0]
  const opportunity = opportunities.data?.find((item) => item.id === opportunityId)
  const prompt = useMemo(() => {
    const context = opportunity
      ? `\n\n対象案件: ${opportunity.name}\n想定受注額: ${formatMoney(opportunity.amount)}\n入札・受注予定日: ${formatDate(opportunity.closeDate)}\n現在の次アクション: ${opportunity.nextStep || "未設定"}`
      : ""
    const requestedOutcome = outcome.trim() ? `\n\n今回の成果物の要望: ${outcome.trim()}` : ""
    const base = activeMission.prompt(period?.name ?? "今期")
    return `${base}${context}${requestedOutcome}\n\n登録、更新、送信、予定作成は必ず利用者の確認後に行ってください。`
  }, [activeMission, opportunity, outcome, period?.name])

  const isLoading = opportunities.isLoading || periods.isLoading
  const error = opportunities.error ?? periods.error

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="DELEGATE / COWORK"
        title="Mission Center"
        description="案件を選び、成果物を定義し、Coworkへ安全に委任します。"
        actions={
          <Button variant="outline" size="sm" asChild>
            <a href={COPILOT_COWORK_URL} target="_blank" rel="noopener noreferrer">
              <ExternalLink className="h-4 w-4" />Copilot Cowork を開く
            </a>
          </Button>
        }
      />

      <section data-tour="cowork-safety" className="cockpit-feature cockpit-hero overflow-hidden rounded-2xl border p-5 shadow-md sm:p-6">
        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
          <div className="min-w-0">
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <Badge variant="secondary"><Sparkles className="h-3 w-3" />確認付き委任</Badge>
              <Badge variant="outline">URLへ案件情報を載せない</Badge>
            </div>
            <h2 className="text-2xl font-bold tracking-tight">文章で依頼し、更新は承認する。</h2>
            <p className="mt-2 max-w-3xl text-sm leading-6 text-muted-foreground">
              Coworkは調査・分析・下書きを進めます。CRM登録、ステージ変更、メール送信、予定作成は、Mission Centerで内容を見た後に利用者が承認します。
            </p>
          </div>
          <div className="grid min-w-0 grid-cols-4 gap-1 rounded-xl border bg-card/80 p-2">
            {["下書き", "確認", "Cowork", "レビュー"].map((step, index) => (
              <div key={step} className="min-w-0 p-1 text-center sm:px-2">
                <span className={cn(
                  "mx-auto grid h-7 w-7 place-items-center rounded-full font-mono text-[10px] font-bold",
                  index === 0 ? "bg-primary text-primary-foreground" : "border bg-secondary text-secondary-foreground",
                )}>{index + 1}</span>
                <p className="mt-2 text-[10px] font-medium text-muted-foreground [overflow-wrap:anywhere]">{step}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <DataState isLoading={isLoading} error={error}>
        <div className="grid min-w-0 gap-6 xl:grid-cols-[250px_minmax(0,1fr)] 2xl:grid-cols-[260px_minmax(0,1fr)_290px]">
          <aside className="min-w-0 space-y-3">
            <div>
              <p className="font-mono text-xs font-semibold uppercase tracking-widest text-primary">Mission library</p>
              <h2 className="mt-1 text-xl font-bold">何を委任しますか</h2>
            </div>
            {missions.map((mission) => {
              const Icon = mission.icon
              const active = mission.key === selected
              return (
                <button
                  key={mission.key}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelected(mission.key)}
                  className={cn(
                    "w-full rounded-xl border p-4 text-left shadow-sm transition-colors hover:border-primary/40",
                    active ? "border-primary/50 bg-accent" : "bg-card",
                  )}
                >
                  <div className="flex items-start gap-3">
                    <span className={cn(
                      "grid h-10 w-10 shrink-0 place-items-center rounded-xl",
                      active ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
                    )}><Icon className="h-5 w-5" /></span>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <p className="font-semibold">{mission.title}</p>
                        <ChevronRight className="h-4 w-4 text-muted-foreground" />
                      </div>
                      <p className="mt-1 text-xs leading-5 text-muted-foreground">{mission.short}</p>
                      <div className="mt-3 flex flex-wrap gap-1.5">
                        <span className="rounded-full bg-muted px-2 py-1 font-mono text-[10px] text-muted-foreground">{mission.duration}</span>
                        <span className="rounded-full bg-muted px-2 py-1 text-[10px] text-muted-foreground">{mission.deliverable}</span>
                      </div>
                    </div>
                  </div>
                </button>
              )
            })}
          </aside>

          <section aria-label="依頼文の準備" className="min-w-0 space-y-4">
            <Card data-tour="cowork-processes" className="overflow-hidden py-0">
              <CardHeader className="cockpit-feature border-b px-5 py-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <CardTitle className="flex items-center gap-2"><activeMission.icon className="h-5 w-5 text-primary" />{activeMission.title}</CardTitle>
                    <CardDescription className="mt-1">成果物: {activeMission.deliverable}</CardDescription>
                  </div>
                  <Badge variant="secondary">準備中</Badge>
                </div>
              </CardHeader>
              <CardContent className="space-y-5 p-5">
                <div>
                  <label htmlFor="mission-opportunity" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">対象案件</label>
                  <select
                    id="mission-opportunity"
                    className="mt-2 h-10 w-full rounded-lg border border-input bg-background px-3 text-sm"
                    value={opportunityId}
                    onChange={(event) => setOpportunityId(event.target.value)}
                  >
                    <option value="">案件を指定しない（全体・期間を扱う）</option>
                    {(opportunities.data ?? []).map((item) => (
                      <option key={item.id} value={item.id}>{item.name} / {item.probability}% / {formatDate(item.closeDate)}</option>
                    ))}
                  </select>
                </div>

                <div>
                  <label htmlFor="mission-outcome" className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">今回ほしい成果</label>
                  <Textarea
                    id="mission-outcome"
                    rows={3}
                    className="mt-2"
                    placeholder="例: 明日の発注者打合せで使う、課題・決裁者・質問を1枚にまとめる"
                    value={outcome}
                    onChange={(event) => setOutcome(event.target.value)}
                  />
                </div>

                <div>
                  <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">参照ソース</p>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {activeMission.sources.map((source) => (
                      <span key={source} className="inline-flex items-center gap-1.5 rounded-full border bg-muted/50 px-3 py-1.5 text-xs text-muted-foreground">
                        <Check className="h-3 w-3 text-success" />{source}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl border bg-muted/45 p-4">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">依頼文プレビュー</p>
                    <span className="font-mono text-[10px] text-muted-foreground">{prompt.length} chars</span>
                  </div>
                  <p className="max-h-44 overflow-y-auto whitespace-pre-wrap text-sm leading-6 [overflow-wrap:anywhere]">{prompt}</p>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-4">
                  <p className="max-w-md text-xs leading-5 text-muted-foreground">
                    依頼文を確認後、公式Coworkで貼り付けます。案件情報をURLへ載せません。
                  </p>
                  <CoworkButton prompt={prompt} label="依頼文を確認" variant="default" />
                </div>
              </CardContent>
            </Card>
          </section>

          <aside className="min-w-0 space-y-4 xl:col-span-2 2xl:col-span-1">
            <Card className="py-0">
              <CardHeader className="border-b bg-muted/40 px-5 py-5">
                <CardTitle className="flex items-center gap-2"><LockKeyhole className="h-4 w-4 text-primary" />確認ガード</CardTitle>
                <CardDescription>ミッション前に表示される保護境界</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 px-5 py-5">
                {[
                  "CRM登録・更新は候補で停止",
                  "ステージ変更は利用者確認後",
                  "メール送信・予定作成は確認後",
                  "削除・外部投稿は実行しない",
                  "不明な値は要確認にする",
                ].map((rule) => (
                  <div key={rule} className="flex items-start gap-2 text-sm leading-5">
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-500" />
                    <span>{rule}</span>
                  </div>
                ))}
              </CardContent>
            </Card>

            <Card className="py-0">
              <CardHeader className="px-5 py-5">
                <CardTitle>委任ライフサイクル</CardTitle>
                <CardDescription>現在のアプリは準備段階までを管理します。</CardDescription>
              </CardHeader>
              <CardContent className="space-y-0 px-5 pb-5">
                <LifecycleStep icon={ClipboardCheck} title="依頼を確認" detail="この画面で案件・成果物・文面を確認" status="ここ" />
                <LifecycleStep icon={Send} title="公式Coworkで実行" detail="外部タブへ依頼文を貼り付ける" status="次" />
                <LifecycleStep icon={FileText} title="成果物をレビュー" detail="事実・推定・要確認を分けて確認" status="利用者" />
                <LifecycleStep icon={ShieldCheck} title="CRMへ選択反映" detail="承認した項目だけ登録・更新" status="承認後" last />
              </CardContent>
            </Card>

            <Card className="cockpit-heading py-0">
              <CardContent className="p-5">
                <p className="font-semibold">Coworkを新しいタブで開く</p>
                <p className="mt-1 text-xs leading-5 text-muted-foreground">依頼文をコピーしてから開きます。案件データはURLパラメーターへ付けません。</p>
                <Button className="mt-4 w-full" asChild>
                  <a href={COPILOT_COWORK_URL} target="_blank" rel="noopener noreferrer">
                    Copilot Cowork<ExternalLink className="h-4 w-4" />
                  </a>
                </Button>
              </CardContent>
            </Card>
          </aside>
        </div>
      </DataState>
    </div>
  )
}

function LifecycleStep({ icon: Icon, title, detail, status, last = false }: {
  icon: typeof ClipboardCheck
  title: string
  detail: string
  status: string
  last?: boolean
}) {
  return (
    <div className="relative flex gap-3 pb-4 last:pb-0">
      {!last && <span className="absolute left-4 top-8 h-full w-px bg-border" />}
      <span className="z-10 grid h-8 w-8 shrink-0 place-items-center rounded-full border bg-accent text-accent-foreground">
        <Icon className="h-4 w-4" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <p className="text-sm font-semibold">{title}</p>
          <span className="font-mono text-[9px] uppercase tracking-widest text-muted-foreground">{status}</span>
        </div>
        <p className="mt-1 text-xs leading-5 text-muted-foreground">{detail}</p>
      </div>
    </div>
  )
}
