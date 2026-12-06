import { useMemo } from "react"
import { useQuery, useQueryClient } from "@tanstack/react-query"
import { ArrowRight, Bot, CheckCircle2, CircleAlert, FileClock, RefreshCw, Sparkles, WifiOff, XCircle } from "lucide-react"
import { Link } from "react-router-dom"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { LoadingStatus } from "@/components/page-loading"
import type { Activity, Opportunity, Party } from "@/crm/api"
import { agentActionsFromResponse } from "@/crm/agent-client"
import {
  caseRecommendationOptions,
  recommendationEvidenceAvailable,
  recommendationStorageKey,
  regenerateCaseRecommendation,
  RecommendationStorageError,
} from "@/crm/agent-recommendations"
import { recommendationsForOpportunity, type RecommendedAction } from "@/crm/case-intelligence"
import { formatDate, formatDateTime, optionLabel } from "@/crm/format"
import { coworkPrompts } from "@/crm/prompts"
import { STAGE_OPTIONS } from "@/crm/schema"
import { FEATURE_FOUNDRY_AGENT } from "@/config"
import { CoworkButton } from "@/components/crm/cowork-button"
import { currentDataverseUserScope, isDemoMode } from "@/lib/dataverse-client"

interface CaseIntelligencePanelProps {
  opportunity: Opportunity
  accounts: Party[]
  opportunities: Opportunity[]
  activities: Activity[]
  onStartAction: (action: RecommendedAction) => void
}

export function CaseIntelligencePanel({
  opportunity,
  accounts,
  opportunities,
  activities,
  onStartAction,
}: CaseIntelligencePanelProps) {
  const usesFoundry = FEATURE_FOUNDRY_AGENT && !isDemoMode
  const demoResult = useMemo(
    () => recommendationsForOpportunity(opportunity, opportunities, activities),
    [opportunity, opportunities, activities],
  )
  const { reviews } = demoResult
  const visibleReviews = reviews.slice(0, 3)
  const input = {
    opportunity,
    accountName: accounts.find((account) => account.id === opportunity.accountId)?.name,
    stageLabel: optionLabel(STAGE_OPTIONS, opportunity.stage),
    reviews,
  }
  const queryClient = useQueryClient()
  const scopeQuery = useQuery({
    queryKey: ["case-intelligence-user-scope"],
    queryFn: currentDataverseUserScope,
    enabled: usesFoundry,
    staleTime: Infinity,
    retry: false,
  })
  const storageKey = scopeQuery.data ? recommendationStorageKey(scopeQuery.data, opportunity.id) : undefined
  const agentQuery = useQuery(caseRecommendationOptions(storageKey, input))
  const evidenceUnavailable = agentQuery.data
    ? !recommendationEvidenceAvailable(agentQuery.data, opportunities, activities, accounts)
    : false
  const saved = evidenceUnavailable ? undefined : agentQuery.data
  const actions = usesFoundry
    ? saved
      ? agentActionsFromResponse(saved.response, reviews, opportunities)
      : []
    : demoResult.actions
  const isPaused = usesFoundry && (scopeQuery.isPaused || agentQuery.isPaused)
  const isGenerating = usesFoundry && agentQuery.isFetching
  const checkingScope = usesFoundry && scopeQuery.isLoading
  const error = usesFoundry ? scopeQuery.error ?? agentQuery.error : null
  const errorTitle = scopeQuery.isError
    ? "利用者の接続を確認できませんでした"
    : error instanceof RecommendationStorageError
      ? error.operation === "read" ? "保存済みの提案を読み込めませんでした" : "新しい提案を保存できませんでした"
      : "Foundryで提案を生成できませんでした"
  const connectionStatus = !usesFoundry
    ? "ローカル事例"
    : saved ? `Foundry · ${saved.response.model}`
      : isPaused ? "オフライン"
        : error ? "確認が必要"
          : checkingScope ? "保存先を確認中"
            : isGenerating ? "提案を準備中" : "保存済みの提案なし"

  return (
    <Card className="overflow-hidden py-0">
      <CardHeader className="cockpit-feature border-b px-5 py-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <CardTitle className="flex items-center gap-2"><Bot className="h-5 w-5 text-primary" />過去事例エージェント</CardTitle>
            <CardDescription className="mt-1">
              受注・失注のTeams会議振り返りから、現在案件で確認する打ち手を組み立てます。
            </CardDescription>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="secondary">根拠 {visibleReviews.length}件</Badge>
            <Badge
              variant="outline"
              className={error && !saved ? "border-destructive/35 bg-destructive/10 text-destructive" : "text-muted-foreground"}
            >
              {connectionStatus}
            </Badge>
          </div>
        </div>
      </CardHeader>
      <CardContent className="relative grid min-w-0 gap-5 px-5 py-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(280px,0.75fr)]">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="font-mono text-xs font-semibold uppercase tracking-widest text-primary">Recommended next moves</p>
            <div className="flex items-center gap-2">
              {usesFoundry && (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!storageKey || isGenerating || isPaused}
                  onClick={() => {
                    if (storageKey) void regenerateCaseRecommendation(queryClient, storageKey, input)
                  }}
                  aria-busy={isGenerating}
                >
                  <RefreshCw className="h-3.5 w-3.5" />{agentQuery.data ? "推奨を再生成" : "推奨を生成"}
                </Button>
              )}
            </div>
          </div>
          {saved && (
            <p className="text-xs text-muted-foreground">
              保存済み · 生成日時 <time dateTime={saved.generatedAt}>{formatDateTime(saved.generatedAt)}</time>
            </p>
          )}
          {checkingScope && <LoadingStatus label="提案の保存先を確認しています" />}
          {isPaused && (
            <p role="status" className="rounded-xl border bg-muted/50 p-4 text-sm">
              {saved ? "オフラインです。保存済みの提案を表示しています。" : "オフラインです。接続を確認してください。"}
            </p>
          )}
          {isGenerating && (
            <div className="rounded-xl border bg-muted/50 p-4">
              <LoadingStatus
                label={agentQuery.data ? "新しい提案を生成しています" : "提案を準備しています"}
                detail={saved ? "生成が完了するまで前回の提案を表示します。" : "保存済みの提案がなければ Foundry で生成します。"}
              />
            </div>
          )}
          {error && !isGenerating && (
            <div role="alert" className="rounded-xl border border-destructive/25 bg-destructive/10 p-5">
              <div className="flex items-start gap-3">
                <WifiOff className="mt-0.5 h-5 w-5 shrink-0 text-destructive" />
                <div className="min-w-0">
                  <p className="text-sm font-semibold text-destructive">{errorTitle}</p>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">
                    {error instanceof Error ? error.message : "接続を確認して、もう一度お試しください。"}
                  </p>
                  {saved && <p className="mt-1 text-xs text-muted-foreground">前回保存した提案はそのまま表示しています。</p>}
                </div>
              </div>
            </div>
          )}
          {evidenceUnavailable && (
            <p role="status" className="rounded-xl border bg-muted/50 p-4 text-sm">
              前回の提案で使った情報を確認できないため表示していません。必要なら、現在参照できる情報で再生成してください。
            </p>
          )}
          {actions.map((action, index) => (
            <div key={action.id} className="rounded-xl border bg-muted/40 p-4">
              <div className="flex items-start gap-3">
                <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-accent font-mono text-xs font-bold text-accent-foreground">0{index + 1}</span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-semibold leading-6 [overflow-wrap:anywhere]">{action.title}</p>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{action.detail}</p>
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                    <span className="text-xs text-primary">{action.rationale}</span>
                    <Button
                      size="sm"
                      onClick={() => onStartAction(action)}
                    >
                      <FileClock className="h-4 w-4" />確認して実行
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          ))}
          {saved && actions.length === 0 && (
            <div className="rounded-xl border border-dashed p-6 text-center">
              <Bot className="mx-auto h-6 w-6 text-muted-foreground" />
              <p className="mt-2 text-sm font-medium">今回の案件に対する推奨はありません</p>
              <p className="mt-1 text-xs text-muted-foreground">案件情報または振り返り履歴を更新して再生成できます。</p>
            </div>
          )}
          {saved && usesFoundry && (
            <div className="rounded-xl border border-primary/20 bg-accent/65 p-4">
              <p className="font-mono text-xs uppercase tracking-widest text-primary">Agent summary</p>
              <p className="mt-2 text-xs leading-5 text-foreground [overflow-wrap:anywhere]">{saved.response.summary}</p>
              <p className="mt-2 font-mono text-[10px] text-muted-foreground">
                run {saved.response.runId.slice(-8)}
              </p>
            </div>
          )}
          <div className="rounded-xl border border-dashed bg-muted/40 p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="text-sm font-semibold">この案件のTeams会議を振り返る</p>
                <p className="mt-1 text-xs text-muted-foreground">Coworkが要約候補を作り、利用者確認後に営業活動へ登録します。</p>
              </div>
              <CoworkButton prompt={coworkPrompts.caseReview(opportunity)} label="振り返りを依頼" size="sm" />
            </div>
          </div>
        </div>

        <aside className="min-w-0">
          <p className="font-mono text-xs font-semibold uppercase tracking-widest text-primary">Similar won / lost cases</p>
          <div className="mt-3 space-y-3">
            {visibleReviews.map((review) => (
              <div key={review.id} className="rounded-xl border bg-card p-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <Badge className={review.outcome === "受注"
                        ? "max-w-full whitespace-normal border-success/25 bg-success/10 text-success [overflow-wrap:anywhere]"
                        : "max-w-full whitespace-normal border-destructive/25 bg-destructive/10 text-destructive [overflow-wrap:anywhere]"}>
                        {review.outcome === "受注" ? <CheckCircle2 className="h-3 w-3" /> : <XCircle className="h-3 w-3" />}{review.outcome}
                      </Badge>
                      <Badge variant="outline" className="text-muted-foreground">{review.categoryLabel}</Badge>
                    </div>
                    <Link to={`/opportunities/${review.opportunityId}`} className="block text-sm font-semibold hover:text-primary hover:underline [overflow-wrap:anywhere]">
                      {review.opportunityName}
                    </Link>
                  </div>
                  <span className="font-mono text-xs text-primary">{review.similarity}%</span>
                </div>
                <p className="mt-2 text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{review.reason}</p>
                {review.quote && (
                  <p className="mt-3 border-l-2 border-primary/60 pl-3 text-xs italic leading-5 text-accent-foreground">「{review.quote}」</p>
                )}
                <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
                  <span className="flex min-w-0 items-center gap-1.5 [overflow-wrap:anywhere]"><Sparkles className="h-3 w-3 shrink-0" />{review.nextLesson}</span>
                  <span>{formatDate(review.occurredAt)}</span>
                </div>
                <Link to={`/opportunities/${review.opportunityId}`} className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
                  根拠案件を開く<ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
            ))}
            {visibleReviews.length === 0 && (
              <div className="rounded-xl border border-dashed p-5 text-center">
                <CircleAlert className="mx-auto h-6 w-6 text-muted-foreground" />
                <p className="mt-2 text-sm text-muted-foreground">比較できる案件振り返りがありません</p>
              </div>
            )}
          </div>
        </aside>
      </CardContent>
    </Card>
  )
}
