import { useMemo, useState } from "react"
import { useQuery } from "@tanstack/react-query"
import { ArrowDown, ArrowRight, GitBranch, Radio, Server } from "lucide-react"
import { Link } from "react-router-dom"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { LoadingSkeletonList } from "@/components/loading-skeleton"
import { formatDateTime } from "@/lib/date-format"
import { EVAL_AGENTS_KEY, listEvalAgents, STATUS_ACTIVE } from "@/lib/eval-agents"
import { FEEDBACK_DASHBOARD_KEY, listAllFeedback } from "@/lib/eval-feedback"
import { EVAL_JOBS_KEY, listEvalJobs, STATUS_FAILED, STATUS_RUNNING } from "@/lib/eval-jobs"
import { EMPTY_TURN_FILTER, listEvalTurns, turnsQueryKey } from "@/lib/eval-turns"

type Health = "healthy" | "warning" | "unknown"
type ArchitectureNode = {
  id: string
  label: string
  subtitle: string
  layer: string
  metric: string
  detail: string
  health: Health
  dependsOn?: string
  route?: string
}

const HEALTH: Record<Health, { label: string; className: string }> = {
  healthy: { label: "稼働確認", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300" },
  warning: { label: "要確認", className: "bg-destructive/10 text-destructive" },
  unknown: { label: "未測定", className: "bg-muted text-muted-foreground" },
}

function NodeCard({ node, selected, onSelect }: {
  node: ArchitectureNode
  selected: boolean
  onSelect: () => void
}) {
  const health = HEALTH[node.health]
  return (
    <button type="button" onClick={onSelect}
      className={`group relative min-w-0 rounded-xl border bg-card p-4 text-left shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/50 hover:shadow-md ${selected ? "ring-2 ring-primary" : ""}`}>
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-primary/10 p-2 text-primary"><Server className="size-4" /></div>
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="truncate font-semibold">{node.label}</span>
            <Badge className={`border-0 ${health.className}`}>{health.label}</Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{node.subtitle}</p>
          <p className="mt-3 text-sm font-medium">{node.metric}</p>
        </div>
      </div>
      <div className="mt-3 flex items-center gap-1 text-[10px] uppercase tracking-wider text-muted-foreground">
        <GitBranch className="size-3" />{node.layer}
      </div>
    </button>
  )
}

function FlowArrow({ label }: { label: string }) {
  return <div className="flex items-center justify-center gap-2 py-1 text-[11px] text-muted-foreground">
    <ArrowDown className="size-3.5" /><span>{label}</span>
  </div>
}

export default function Architecture() {
  const [selectedId, setSelectedId] = useState("evaluation-agent")
  const turns = useQuery({ queryKey: turnsQueryKey(EMPTY_TURN_FILTER), queryFn: () => listEvalTurns(), refetchInterval: 60_000 })
  const jobs = useQuery({ queryKey: EVAL_JOBS_KEY, queryFn: () => listEvalJobs(200), refetchInterval: 15_000 })
  const agents = useQuery({ queryKey: EVAL_AGENTS_KEY, queryFn: listEvalAgents, staleTime: 60_000 })
  const feedback = useQuery({ queryKey: FEEDBACK_DASHBOARD_KEY, queryFn: listAllFeedback, staleTime: 60_000 })
  const now = Date.now()
  const recentTurns = useMemo(() => (turns.data ?? []).filter(
    (item) => now - new Date(item.occurredOn).getTime() <= 24 * 60 * 60 * 1000,
  ), [turns.data, now])
  const v2Jobs = (jobs.data ?? []).filter((item) => item.processor === "evaluation-agent-v2")
  const recentJobs = v2Jobs.slice(0, 20)
  const failedJobs = recentJobs.filter((item) => item.status === STATUS_FAILED).length
  const runningJobs = recentJobs.filter((item) => item.status === STATUS_RUNNING).length
  const operationJobs = recentJobs.filter((item) => item.operationId).length
  const scheduledJobs = recentJobs.filter((item) => item.sourceKind === "scheduled").length
  const activeAgents = (agents.data ?? []).filter((item) => item.status === STATUS_ACTIVE)
  const aiFeedback = (feedback.data ?? []).filter((item) => item.source === "evaluation-agent")
  const lastJob = recentJobs[0]
  const nodes: ArchitectureNode[] = [
    { id: "teams", label: "Teams / M365 Copilot", subtitle: "利用者とMolが会話する入口", layer: "Experience", metric: `${recentTurns.length} Turn / 24h`, detail: "Molへの通常会話と評価対象Turnの入口です。評価Agent自体はTeamsへ公開しません。", health: turns.isError ? "warning" : turns.data ? "healthy" : "unknown", route: "/turns" },
    { id: "hub", label: "評価Hub Code App", subtitle: "会話・品質・改善を一つの画面で確認", layer: "Experience", metric: `${feedback.data?.length ?? 0} 改善リクエスト`, detail: "Dataverseの既存接続だけで、改善リクエスト、会話、評価run、KPIを参照・操作します。", health: feedback.isError ? "warning" : feedback.data ? "healthy" : "unknown", route: "/dashboard" },
    { id: "mol", label: "Mol Foundry Autopilot", subtitle: "Copilot SDKとM365/Foundryツールを使う本体", layer: "Runtime", metric: `${activeAgents.length} Active / ${recentTurns.length} Turn`, detail: "通常会話を処理し、Turn/ToolEventをDataverseへミラーします。評価jobは処理しません。", health: agents.isError ? "warning" : activeAgents.length > 0 ? "healthy" : "warning", route: "/org-chart" },
    { id: "workiq", label: "Work IQ / Foundry Toolbox", subtitle: "M365データ・Web・Code Interpreter", layer: "Tools", metric: `${recentTurns.reduce((sum, turn) => sum + (turn.toolCount ?? 0), 0)} Tool call / 24h`, detail: "各ツール開始・完了・失敗・retryがTool Eventとして評価Hubへ残ります。", health: recentTurns.length > 0 ? "healthy" : "unknown", route: "/turns" },
    { id: "schedule", label: "標準定期トリガー", subtitle: "Managed IdentityでFoundry Invocationsへtick", layer: "Scheduling", metric: `${scheduledJobs} scheduled job`, detail: "Container常駐cronやPower Platformコネクタを持たず、標準recurrenceからEvaluation Agentを起動します。", health: scheduledJobs > 0 ? "healthy" : "unknown", route: "/command-center" },
    { id: "invocations", label: "Foundry Invocations + Harness", subtitle: "Microsoft Agents SDKの標準Hosted Agent入口", layer: "Scheduling", metric: runningJobs > 0 ? `${runningJobs} run中` : `${recentJobs.length} run記録`, detail: "Entra認証されたinvocations endpointをHarnessが受け、accept/busy/session stopを管理します。", health: failedJobs > 0 ? "warning" : v2Jobs.length > 0 ? "healthy" : "unknown", route: "/command-center" },
    { id: "evaluation-agent", label: "Evaluation Agent v2", subtitle: "唯一の評価job processor", layer: "Evaluation", metric: `${failedJobs} Failed / ${recentJobs.length} Run`, detail: "Dataverseのprocessor=evaluation-agent-v2だけをclaimし、Turn評価、会話相関、Tool分析、改善候補を作成します。", health: failedJobs > 0 ? "warning" : v2Jobs.length > 0 ? "healthy" : "unknown", dependsOn: "Foundry Invocations", route: "/command-center" },
    { id: "model", label: "軽量評価モデル", subtitle: "構造化JSON・会話相関・改善提案", layer: "Evaluation", metric: lastJob?.modelDeployment || "deployment未測定", detail: "Mol本体とは別の低コストdeploymentを使い、score/confidence/evidence/feedback proposalを返します。", health: lastJob?.modelDeployment ? "healthy" : "unknown" },
    { id: "dataverse", label: "Dataverse Evaluation Hub", subtitle: "Turn・Job・Conversation・Tool・Feedbackの正本", layer: "Data", metric: `${(turns.data ?? []).length} Turn / ${(feedback.data ?? []).length} Feedback`, detail: "Code Apps、Mol、Evaluation Agentが共有する13テーブルです。", health: turns.isError || feedback.isError ? "warning" : "healthy", route: "/turns" },
    { id: "insights", label: "Application Insights", subtitle: "実行trace・exception・operation相関", layer: "Observability", metric: `${operationJobs}/${recentJobs.length} Jobにoperation ID`, detail: "jobId、session、model、token/cost、retry、error classを構造化traceへ保存し、raw会話本文は記録しません。", health: recentJobs.length === 0 ? "unknown" : operationJobs === recentJobs.length ? "healthy" : "warning", route: "/command-center" },
    { id: "feedback", label: "改善リクエスト", subtitle: "利用者要望・AI提案・障害から改善を開始", layer: "Improvement", metric: `${aiFeedback.length} AI提案 / ${(feedback.data ?? []).length} 総数`, detail: "評価Agentの候補は新規受付・未承認から始まり、人が確認して採用します。", health: feedback.data ? "healthy" : "unknown", route: "/feedback" },
  ]
  const selected = nodes.find((node) => node.id === selectedId) ?? nodes[0]
  const loading = turns.isLoading || jobs.isLoading || agents.isLoading || feedback.isLoading
  if (loading) return <LoadingSkeletonList count={5} />
  const layer = (ids: string[]) => (
    <div className="grid min-w-0 gap-3 md:grid-cols-2 xl:grid-cols-4">
      {ids.map((id) => {
        const node = nodes.find((item) => item.id === id)
        return node ? <NodeCard key={node.id} node={node} selected={selected.id === node.id} onSelect={() => setSelectedId(node.id)} /> : null
      })}
    </div>
  )
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h1 className="text-2xl font-bold tracking-tight">Molアーキテクチャ</h1><p className="text-muted-foreground">会話・評価・改善を、実データで更新される構成図として表示</p></div>
        <Badge variant="outline" className="gap-1"><Radio className="size-3" />15秒〜60秒で更新</Badge>
      </div>
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.55fr)_minmax(300px,0.75fr)]">
        <div className="min-w-0 space-y-2 rounded-2xl border bg-gradient-to-b from-primary/5 via-background to-muted/20 p-4">
          <div className="rounded-xl border bg-background/70 p-3"><p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">利用者と管理画面</p>{layer(["teams", "hub"])}</div>
          <FlowArrow label="会話 / Turn / Tool Event" />
          <div className="rounded-xl border bg-background/70 p-3"><p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">Mol 実行基盤</p>{layer(["mol", "workiq"])}</div>
          <FlowArrow label="定期tick / Dataverse評価job" />
          <div className="rounded-xl border bg-background/70 p-3"><p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">評価基盤</p>{layer(["schedule", "invocations", "evaluation-agent", "model"])}</div>
          <FlowArrow label="結果 / trace / 改善候補" />
          <div className="rounded-xl border bg-background/70 p-3"><p className="mb-2 text-xs font-medium uppercase tracking-wider text-muted-foreground">データと改善</p>{layer(["dataverse", "insights", "feedback"])}</div>
        </div>
        <Card className="h-fit min-w-0 xl:sticky xl:top-6">
          <CardHeader><div className="flex items-center gap-2"><Server className="size-4 text-primary" /><CardTitle className="text-base">{selected.label}</CardTitle></div><CardDescription>{selected.subtitle}</CardDescription></CardHeader>
          <CardContent className="space-y-4">
            <Badge className={`border-0 ${HEALTH[selected.health].className}`}>{HEALTH[selected.health].label}</Badge>
            <div className="rounded-lg border bg-muted/30 p-3"><div className="text-xs text-muted-foreground">現在値</div><p className="mt-1 font-medium">{selected.metric}</p></div>
            <p className="text-sm leading-6 text-muted-foreground">{selected.detail}</p>
            {selected.dependsOn && <p className="text-xs text-muted-foreground">依存: {selected.dependsOn}</p>}
            {lastJob && selected.id === "evaluation-agent" && <div className="rounded-lg border p-3 text-xs"><p className="text-muted-foreground">直近run</p><p className="mt-1 break-all font-mono">{lastJob.id}</p><p className="mt-1 text-muted-foreground">{lastJob.startedOn ? formatDateTime(lastJob.startedOn) : "未開始"} / {lastJob.statusLabel}</p></div>}
            {selected.route && <Button asChild className="w-full" variant="outline"><Link to={selected.route}>詳細を開く<ArrowRight className="ml-2 size-4" /></Link></Button>}
          </CardContent>
        </Card>
      </div>
      <Card>
        <CardHeader><CardTitle className="text-base">設計境界</CardTitle><CardDescription>安全な情報境界と実行境界</CardDescription></CardHeader>
        <CardContent className="grid gap-3 text-sm md:grid-cols-3">
          <div className="rounded-lg border p-3"><p className="font-medium">Code App</p><p className="mt-1 text-muted-foreground">Dataverseだけへ接続。Foundry endpointやtokenを保持しません。</p></div>
          <div className="rounded-lg border p-3"><p className="font-medium">Evaluation Agent</p><p className="mt-1 text-muted-foreground">Teams/M365へpublishせず、InvocationsとDataverseだけを使います。</p></div>
          <div className="rounded-lg border p-3"><p className="font-medium">Application Insights</p><p className="mt-1 text-muted-foreground">operation IDとsanitized error。本文やsecretは出しません。</p></div>
        </CardContent>
      </Card>
    </div>
  )
}
