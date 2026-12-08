import { useMemo, useState } from "react"
import { useSearchParams } from "react-router-dom"
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { MessageSquareHeart, Search, ExternalLink } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { LoadingSkeletonList } from "@/components/loading-skeleton"
import { UpdateNote } from "@/components/update-note"
import { formatDateTime } from "@/lib/date-format"
import {
  FEEDBACK_KEY,
  FEEDBACK_DASHBOARD_KEY,
  listAllFeedback,
  PROPOSAL_STATUS_OPTIONS,
  STATUS_OPTIONS,
  updateFeedbackGithubIssueUrl,
  updateFeedbackProposalStatus,
  updateFeedbackStatus,
  type Feedback,
} from "@/lib/eval-feedback"

const STATUS_BADGE_VARIANT: Record<number, "default" | "secondary" | "outline" | "destructive"> = {
  1: "outline",
  2: "secondary",
  3: "secondary",
  4: "default",
  5: "default",
  6: "destructive",
}

export default function FeedbackPage() {
  const [search, setSearch] = useState("")
  // スキル画面と同じく、選択は URL に置く（?id=）。
  const [searchParams, setSearchParams] = useSearchParams()
  const openId = searchParams.get("id")
  const statusView = searchParams.get("status") ?? ""

  const { data, isLoading, isError, error } = useQuery({
    queryKey: FEEDBACK_KEY,
    queryFn: listAllFeedback,
    staleTime: 60 * 1000,
  })

  const items = useMemo(() => data ?? [], [data])
  const visible = useMemo(() => {
    const term = search.trim().toLowerCase()
    return items.filter((item) => {
      if (statusView === "open" && ![1, 2].includes(item.status ?? 0)) return false
      if (statusView === "active" && ![3, 4].includes(item.status ?? 0)) return false
      if (statusView === "done" && item.status !== 5) return false
      if (statusView === "rejected" && item.status !== 6) return false
      if (statusView === "ai" && item.source !== "evaluation-agent") return false
      if (!term) return true
      return [
        item.title, item.summary, item.requirements, item.requesterName,
        item.requesterEmail, item.sourceLabel, item.analysisRunId,
      ].some((field) => field.toLowerCase().includes(term))
    })
  }, [items, search, statusView])

  // 選んだフィードバックが絞り込みで消えたら、先頭に落とす。
  const current: Feedback | undefined =
    visible.find((item) => item.id === openId) ?? visible[0]

  return (
    <div className="space-y-4">
      <div>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-xl font-semibold">AI チームメイト フィードバック</h2>
          {statusView && (
            <Badge variant="secondary">
              {statusView === "open" ? "未対応" : statusView === "active" ? "対応中"
                : statusView === "done" ? "対応済み" : statusView === "rejected" ? "却下" : "AI提案"}
            </Badge>
          )}
          {statusView && (
            <Button size="sm" variant="ghost"
              onClick={() => setSearchParams(openId ? { id: openId } : {}, { replace: true })}>
              フィルター解除
            </Button>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          このエージェントが Teams で受け取った改善要望・不具合報告を、Dataverse MCP 経由で登録した一覧です。
        </p>
      </div>

      <UpdateNote>
        <p>
          このエージェントに「こうしてほしい」と伝えると、ここへ 1 件ずつ記録されます。依頼者は
          <code className="mx-1 font-mono">systemuser</code>
          の Lookup で解決され、解決できない場合は依頼者名・メールのテキストが代わりに表示されます。
        </p>
      </UpdateNote>

      {isError ? (
        <p className="text-sm text-destructive">
          フィードバックを取得できませんでした: {(error as Error)?.message}
        </p>
      ) : isLoading ? (
        <LoadingSkeletonList count={3} />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          まだフィードバックは登録されていません。
        </p>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[300px_minmax(0,1fr)]">
          <aside className="flex h-[calc(100dvh-13rem)] min-w-0 flex-col overflow-hidden rounded-lg border bg-card lg:sticky lg:top-[5.5rem] lg:self-start">
            <div className="flex items-center gap-2 border-b px-3 py-2">
              <MessageSquareHeart className="size-4 shrink-0 text-muted-foreground" />
              <span className="text-sm font-medium">一覧</span>
              <span className="ml-auto text-xs text-muted-foreground">{visible.length}</span>
            </div>
            <div className="relative border-b p-2">
              <Search className="absolute left-4 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" />
              <Input
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="タイトル・依頼者で検索"
                className="h-8 pl-7 text-xs"
              />
            </div>
            <ul className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden p-1">
              {visible.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => setSearchParams(
                      { ...(statusView ? { status: statusView } : {}), id: item.id },
                      { replace: true },
                    )}
                    className={`block w-full rounded-md px-2 py-2 text-left text-xs ${
                      item.id === current?.id ? "bg-primary/10 font-medium" : "hover:bg-muted"
                    }`}
                  >
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className="min-w-0 flex-1 truncate">{item.title}</span>
                      <Badge
                        variant={STATUS_BADGE_VARIANT[item.status ?? 0] ?? "outline"}
                        className="shrink-0 px-1.5 py-0 text-[10px] font-normal"
                      >
                        {item.statusLabel}
                      </Badge>
                    </div>
                    <p className="mt-0.5 line-clamp-2 break-words text-muted-foreground">
                      {item.summary}
                    </p>
                    <p className="mt-1 text-[10px] text-muted-foreground">
                      {item.sourceLabel}
                      {item.evidenceCount ? ` · 根拠 ${item.evidenceCount} 件` : ""}
                    </p>
                  </button>
                </li>
              ))}
              {visible.length === 0 && (
                <li className="px-3 py-4 text-xs text-muted-foreground">該当するフィードバックがありません</li>
              )}
            </ul>
          </aside>

          {current && <FeedbackDetail key={current.id} item={current} />}
        </div>
      )}
    </div>
  )
}

function FeedbackDetail({ item }: { item: Feedback }) {
  const queryClient = useQueryClient()
  const [status, setStatus] = useState(String(item.status ?? ""))
  const [githubIssueUrl, setGithubIssueUrl] = useState(item.githubIssueUrl)
  const [proposalStatus, setProposalStatus] = useState(String(item.proposalStatus ?? ""))

  const mutation = useMutation({
    mutationFn: (next: number) => updateFeedbackStatus(item.id, next),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: FEEDBACK_KEY })
      queryClient.invalidateQueries({ queryKey: FEEDBACK_DASHBOARD_KEY })
    },
  })

  const issueMutation = useMutation({
    mutationFn: (next: string) => updateFeedbackGithubIssueUrl(item.id, next),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: FEEDBACK_KEY })
      queryClient.invalidateQueries({ queryKey: FEEDBACK_DASHBOARD_KEY })
    },
  })

  const proposalMutation = useMutation({
    mutationFn: (next: number) => updateFeedbackProposalStatus(item.id, next),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: FEEDBACK_KEY })
      queryClient.invalidateQueries({ queryKey: FEEDBACK_DASHBOARD_KEY })
    },
  })

  return (
    <div className="min-w-0 rounded-lg border bg-card p-5">
      <div className="flex min-w-0 flex-wrap items-center gap-2">
        <h3 className="min-w-0 text-lg font-semibold">{item.title}</h3>
        <Badge variant={STATUS_BADGE_VARIANT[item.status ?? 0] ?? "outline"}>
          {item.statusLabel}
        </Badge>
        {item.createdOn && (
          <span className="ml-auto text-xs text-muted-foreground">
            受付 {formatDateTime(item.createdOn)}
          </span>
        )}
      </div>
      <p className="mt-1 text-sm text-muted-foreground">{item.summary}</p>

      <div className="mt-4 grid grid-cols-2 gap-4 text-sm sm:grid-cols-4 lg:grid-cols-5">
        <div>
          <div className="text-xs text-muted-foreground">依頼者</div>
          <div className="truncate">{item.requesterName || "不明"}</div>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">目的</div>
          <div>{item.purposeLabel}</div>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">カテゴリ</div>
          <div>{item.categoryLabel}</div>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">出所</div>
          <div>{item.sourceLabel}</div>
        </div>
        <div className="flex items-end gap-2">
          <Select value={status} onValueChange={setStatus}>
            <SelectTrigger className="h-8 w-full text-xs">
              <SelectValue placeholder="ステータス" />
            </SelectTrigger>
            <SelectContent>
              {STATUS_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={String(option.value)}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            size="sm"
            disabled={!status || Number(status) === item.status || mutation.isPending}
            onClick={() => mutation.mutate(Number(status))}
          >
            更新
          </Button>
        </div>
      </div>

      <div className="mt-4 grid gap-3 rounded-md border bg-muted/20 p-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <div className="text-xs text-muted-foreground">評価run</div>
          <code className="break-all text-xs">{item.analysisRunId || "—"}</code>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">インサイト</div>
          <code className="break-all text-xs">{item.insightId || "—"}</code>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">根拠件数</div>
          <div>{item.evidenceCount ?? 0} 件</div>
        </div>
        <div>
          <div className="text-xs text-muted-foreground">AI確信度</div>
          <div>{item.confidence === null ? "—" : `${Math.round(item.confidence * 100)}%`}</div>
        </div>
      </div>

      {item.source === "evaluation-agent" && (
        <div className="mt-4 flex flex-wrap items-center gap-2 rounded-md border border-primary/30 bg-primary/5 p-3">
          <span className="text-xs text-muted-foreground">AI提案のレビュー</span>
          <Select value={proposalStatus} onValueChange={setProposalStatus}>
            <SelectTrigger className="h-8 w-36 text-xs">
              <SelectValue placeholder="未レビュー" />
            </SelectTrigger>
            <SelectContent>
              {PROPOSAL_STATUS_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={String(option.value)}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            size="sm"
            variant="outline"
            disabled={!proposalStatus || Number(proposalStatus) === item.proposalStatus || proposalMutation.isPending}
            onClick={() => proposalMutation.mutate(Number(proposalStatus))}
          >
            レビューを保存
          </Button>
        </div>
      )}

      <div className="mt-4 text-sm [overflow-wrap:anywhere]">
        <div className="mb-1 text-xs text-muted-foreground">要件</div>
        <p className="whitespace-pre-wrap rounded-md border bg-muted/30 p-3">
          {item.requirements || "（記載なし）"}
        </p>
      </div>

      <div className="mt-4 text-sm">
        <div className="mb-1 text-xs text-muted-foreground">GitHub Issue</div>
        <div className="flex items-center gap-2">
          <Input
            value={githubIssueUrl}
            onChange={(event) => setGithubIssueUrl(event.target.value)}
            placeholder="https://github.com/{owner}/{repo}/issues/{番号}"
            className="h-8 text-xs"
          />
          <Button
            size="sm"
            variant="outline"
            disabled={githubIssueUrl.trim() === item.githubIssueUrl || issueMutation.isPending}
            onClick={() => issueMutation.mutate(githubIssueUrl.trim())}
          >
            保存
          </Button>
          {item.githubIssueUrl && (
            <Button size="sm" variant="ghost" asChild>
              <a href={item.githubIssueUrl} target="_blank" rel="noreferrer">
                <ExternalLink className="mr-1.5 size-3.5" />
                開く
              </a>
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
