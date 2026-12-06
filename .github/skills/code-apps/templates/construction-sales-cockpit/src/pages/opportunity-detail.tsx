import { lazy, Suspense, useMemo, useState } from "react"
import { Link, useNavigate, useParams } from "react-router-dom"
import {
  ArrowLeft,
  Bot,
  CalendarPlus,
  Check,
  CircleAlert,
  FileClock,
  FilePenLine,
  Mail,
  MessageSquare,
  Pencil,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  UserRound,
  X,
} from "lucide-react"
import { toast } from "sonner"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { ConfirmDialog } from "@/components/ui/confirm-dialog"
import { Progress } from "@/components/ui/progress"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { CoworkButton } from "@/components/crm/cowork-button"
import { CaseIntelligencePanel } from "@/components/crm/case-intelligence-panel"
import { DataState } from "@/components/crm/data-state"
import { EntityForm } from "@/components/crm/entity-form"
import { RecordDialog } from "@/components/crm/record-dialog"
import { StagePath } from "@/components/stage-path"
import { LoadingStatus } from "@/components/page-loading"
import { displayValue, missingRequired, toFormValues, type FormValues } from "@/crm/api"
import { bidReadinessForOpportunity, deadlineLabel, touchAgeLabel } from "@/crm/command-center"
import { formatDate, formatDateTime, formatMoney, optionLabel } from "@/crm/format"
import { nextBusinessSlot, openExternal, outlookMailUrl, outlookMeetingUrl, teamsChatUrl } from "@/crm/links"
import { detectBlockers, todayIso } from "@/crm/metrics"
import { coworkPrompts } from "@/crm/prompts"
import {
  ACTIVITY_STATUS_OPTIONS,
  ACTIVITY_TYPE_OPTIONS,
  ActivityStatus,
  ActivityType,
  ENTITIES,
  OpportunityStage,
  STAGE_OPTIONS,
  col,
} from "@/crm/schema"
import {
  useAccounts,
  useActivities,
  useContacts,
  useDailyReports,
  useDeleteEntity,
  useEntityRow,
  useKpiTargets,
  useLookupChoices,
  useOpportunities,
  usePatchOpportunity,
  useSaveEntity,
  useUserMap,
} from "@/hooks/use-crm"
import { kpiTargetFromRow } from "@/crm/construction-kpi"
import { cn } from "@/lib/utils"
import type { RecommendedAction } from "@/crm/case-intelligence"

const def = ENTITIES.opportunity
const PlantModelViewer = lazy(() => import("@/components/plant-model-viewer"))

export default function OpportunityDetail() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const row = useEntityRow("opportunity", id)
  const opportunities = useOpportunities()
  const activities = useActivities()
  const accounts = useAccounts()
  const contacts = useContacts()
  const dailyReports = useDailyReports()
  const kpiTargets = useKpiTargets()
  const users = useUserMap()
  const save = useSaveEntity("opportunity")
  const remove = useDeleteEntity("opportunity")
  const patch = usePatchOpportunity()
  const [editing, setEditing] = useState(false)
  const choices = useLookupChoices(def, editing)
  const [values, setValues] = useState<FormValues>({})
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [newActivity, setNewActivity] = useState<FormValues>()
  const [newReport, setNewReport] = useState<FormValues>()

  const opportunity = opportunities.data?.find((item) => item.id === id)
  const contact = contacts.data?.find((item) => item.id === opportunity?.contactId)
  const account = accounts.data?.find((item) => item.id === opportunity?.accountId)
  const owner = users.get(opportunity?.ownerId ?? "")
  const relatedActivities = useMemo(
    () => (activities.data ?? [])
      .filter((activity) => activity.opportunityId === id)
      .sort((a, b) => (b.dueDate ?? "").localeCompare(a.dueDate ?? "")),
    [activities.data, id],
  )
  const relatedReports = useMemo(
    () => (dailyReports.data ?? [])
      .filter((report) => String(report[`_${col("opportunityid")}_value`] ?? "") === id)
      .sort((a, b) => String(b[col("reportdate")] ?? "").localeCompare(String(a[col("reportdate")] ?? ""))),
    [dailyReports.data, id],
  )
  const target = useMemo(() => kpiTargetFromRow(kpiTargets.data?.[0]), [kpiTargets.data])
  const readiness = useMemo(
    () => opportunity ? bidReadinessForOpportunity(opportunity, dailyReports.data ?? [], target.costVarianceRate) : undefined,
    [opportunity, dailyReports.data, target.costVarianceRate],
  )
  const blockers = useMemo(
    () => opportunity ? detectBlockers([opportunity], relatedActivities) : [],
    [opportunity, relatedActivities],
  )

  const changeStage = async (stage: number) => {
    if (!id) return
    const body: Record<string, unknown> = { [col("stage")]: stage }
    if (stage === OpportunityStage.Won) {
      Object.assign(body, { [col("probability")]: 100, [col("actualclosedate")]: todayIso() })
    }
    if (stage === OpportunityStage.Lost) {
      Object.assign(body, { [col("probability")]: 0, [col("actualclosedate")]: todayIso() })
    }
    try {
      await patch.mutateAsync({ id, body })
      toast.success(`ステージを「${STAGE_OPTIONS.find((item) => item.value === stage)?.label}」へ更新しました`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "ステージ更新に失敗しました")
    }
  }

  const startEdit = () => {
    setValues(toFormValues(def, row.data))
    setEditing(true)
  }

  const saveEdit = async () => {
    const missing = missingRequired(def, values)
    if (missing.length > 0) {
      toast.error(`必須項目を入力してください: ${missing.join("、")}`)
      return
    }
    try {
      await save.mutateAsync({ values, id })
      toast.success("案件情報を更新しました")
      setEditing(false)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "案件情報の更新に失敗しました")
    }
  }

  const deleteOpportunity = async () => {
    if (!id) return
    try {
      await remove.mutateAsync(id)
      toast.success("案件を削除しました")
      navigate("/opportunities")
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "削除に失敗しました")
    }
  }

  const isLoading =
    row.isLoading ||
    opportunities.isLoading ||
    activities.isLoading ||
    accounts.isLoading ||
    contacts.isLoading ||
    dailyReports.isLoading
  const error =
    row.error ??
    opportunities.error ??
    activities.error ??
    accounts.error ??
    contacts.error ??
    dailyReports.error

  const startRecommendedAction = (action: RecommendedAction) => {
    if (!opportunity) return
    const dueDate = nextBusinessSlot()
    const localDueDate = new Date(dueDate.getTime() - dueDate.getTimezoneOffset() * 60_000)
      .toISOString()
      .slice(0, 16)
    setNewActivity({
      [col("name")]: action.activityName,
      [col("type")]: action.kind === "meeting" ? ActivityType.Meeting : ActivityType.Task,
      [col("status")]: ActivityStatus.NotStarted,
      [col("priority")]: 100000000,
      [col("duedate")]: localDueDate,
      [col("opportunityid")]: opportunity.id,
      [col("accountid")]: opportunity.accountId ?? null,
      [col("contactid")]: opportunity.contactId ?? null,
      [col("description")]: action.activityDescription,
    })
  }

  return (
    <div className="space-y-5">
      <Button variant="ghost" size="sm" asChild>
        <Link to="/opportunities"><ArrowLeft className="h-4 w-4" />案件ルーム一覧</Link>
      </Button>

      <DataState isLoading={isLoading} error={error}>
        {row.data && opportunity ? (
          <>
            <section className="cockpit-feature cockpit-hero overflow-hidden rounded-2xl border shadow-md">
              <div className="grid gap-6 p-5 sm:p-6 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-end lg:p-8">
                <div className="min-w-0">
                  <div className="mb-3 flex flex-wrap items-center gap-2">
                    <Badge variant="secondary">DEAL ROOM</Badge>
                    <Badge variant="outline">{optionLabel(STAGE_OPTIONS, opportunity.stage)}</Badge>
                    <span className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{touchAgeLabel(opportunity, relatedActivities)}</span>
                  </div>
                  <h1 className="max-w-4xl text-2xl font-bold tracking-tight [overflow-wrap:anywhere] sm:text-3xl">{opportunity.name}</h1>
                  <p className="mt-2 text-sm text-muted-foreground">{account?.name ?? "発注者未設定"} / 担当 {owner?.name ?? "未設定"} / {formatDate(opportunity.closeDate)}</p>
                  <div className="mt-5 flex flex-wrap gap-3">
                    <HeroStat label="想定受注額" value={formatMoney(opportunity.amount)} />
                    <HeroStat label="確度" value={`${opportunity.probability}%`} />
                    <HeroStat label="期限" value={deadlineLabel(readiness?.daysToClose)} accent={(readiness?.daysToClose ?? 999) <= 7} />
                    <HeroStat label="準備度" value={`${readiness?.score ?? 0}%`} accent={(readiness?.score ?? 0) < 75} />
                  </div>
                </div>
                <div className="flex flex-wrap gap-2 lg:max-w-md lg:justify-end">
                  <Button
                    onClick={() => openExternal(outlookMeetingUrl({
                      to: [contact?.email],
                      subject: `【案件打合せ】${opportunity.name}`,
                      body: opportunity.nextStep ?? "",
                      start: nextBusinessSlot(),
                    }))}
                    disabled={!contact?.email}
                  >
                    <CalendarPlus className="h-4 w-4" />次の接点を押さえる
                  </Button>
                  <CoworkButton prompt={coworkPrompts.dealPlan(opportunity)} label="Coworkで打ち手" variant="outline" />
                </div>
              </div>
            </section>

            <section className="rounded-2xl border bg-card p-4 shadow-sm">
              <StagePath
                stages={STAGE_OPTIONS}
                current={opportunity.stage}
                negativeValue={OpportunityStage.Lost}
                onSelect={(stage) => void changeStage(stage)}
              />
            </section>

            <CaseIntelligencePanel
              opportunity={opportunity}
              accounts={accounts.data ?? []}
              opportunities={opportunities.data ?? []}
              activities={activities.data ?? []}
              onStartAction={startRecommendedAction}
            />

            <div className="grid min-w-0 gap-5 xl:grid-cols-[280px_minmax(0,1fr)_340px]">
              <aside className="min-w-0 space-y-4">
                <Card className="py-0">
                  <CardHeader className="px-5 py-5">
                    <CardTitle>案件コンテキスト</CardTitle>
                    <CardDescription>判断に使う基本情報</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-4 px-5 pb-5">
                    <ContextRow label="発注者" value={account?.name ?? "未設定"} />
                    <ContextRow label="発注者担当者" value={contact?.name ?? "未設定"} />
                    <ContextRow label="案件担当" value={owner?.name ?? "未設定"} />
                    <ContextRow label="入札・受注日" value={formatDate(opportunity.closeDate)} />
                    <ContextRow label="次のアクション" value={opportunity.nextStep || "未設定"} emphasis={!opportunity.nextStep} />
                    <ContextRow label="最終更新" value={formatDateTime(opportunity.modifiedOn)} />
                  </CardContent>
                </Card>

                <Card className="border-amber-200 bg-amber-50/60 py-0 dark:border-amber-900 dark:bg-amber-950/20">
                  <CardHeader className="px-5 py-5">
                    <CardTitle className="flex items-center gap-2 text-amber-900 dark:text-amber-100"><CircleAlert className="h-4 w-4" />判断リスク</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 px-5 pb-5">
                    {blockers.length > 0 ? blockers.map((blocker) => (
                      <div key={blocker.key} className="rounded-lg border border-amber-200 bg-white/70 p-3 text-xs leading-5 text-amber-900 dark:border-amber-900 dark:bg-slate-950/30 dark:text-amber-100">
                        {blocker.label}
                      </div>
                    )) : <p className="text-sm text-emerald-700 dark:text-emerald-300">重大な障害は検出されていません。</p>}
                  </CardContent>
                </Card>
              </aside>

              <main className="min-w-0 space-y-4">
                <Tabs defaultValue="sales" className="min-w-0">
                  <div className="rounded-xl border bg-card p-1.5 shadow-sm">
                    <TabsList className="grid h-auto w-full grid-cols-3 gap-1 bg-transparent p-0 sm:grid-cols-6">
                      <TabsTrigger value="sales">Sales</TabsTrigger>
                      <TabsTrigger value="bid">Bid</TabsTrigger>
                      <TabsTrigger value="relationship">関係</TabsTrigger>
                      <TabsTrigger value="evidence">根拠</TabsTrigger>
                      <TabsTrigger value="risk">Risk</TabsTrigger>
                      <TabsTrigger value="plant">3D</TabsTrigger>
                    </TabsList>
                  </div>

                  <TabsContent value="sales" className="mt-4">
                    <Card className="py-0">
                      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3 px-5 py-5">
                        <div>
                          <CardTitle>案件判断</CardTitle>
                          <CardDescription>事実と確定値を編集し、ステージ・次アクションを更新します。</CardDescription>
                        </div>
                        {!editing && (
                          <div className="flex gap-2">
                            <Button variant="outline" size="sm" onClick={startEdit}><Pencil className="h-4 w-4" />編集</Button>
                            <Button variant="ghost" size="icon" onClick={() => setConfirmDelete(true)} aria-label="案件を削除"><Trash2 className="h-4 w-4 text-destructive" /></Button>
                          </div>
                        )}
                        {editing && (
                          <div className="flex gap-2">
                            <Button variant="ghost" size="sm" onClick={() => setEditing(false)} disabled={save.isPending}><X className="h-4 w-4" />キャンセル</Button>
                            <Button size="sm" onClick={() => void saveEdit()} disabled={save.isPending}><Save className="h-4 w-4" />保存</Button>
                          </div>
                        )}
                      </CardHeader>
                      <CardContent className="px-5 pb-5">
                        {editing ? (
                          <EntityForm def={def} values={values} onChange={setValues} choices={choices} disabled={save.isPending} />
                        ) : (
                          <dl className="grid gap-x-6 gap-y-5 md:grid-cols-2">
                            {def.fields.map((field) => (
                              <div key={field.name} className={field.type === "memo" ? "min-w-0 md:col-span-2" : "min-w-0"}>
                                <dt className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{field.label}</dt>
                                <dd className="mt-1 text-sm font-medium leading-6 whitespace-pre-wrap [overflow-wrap:anywhere]">{displayValue(row.data!, field) || "—"}</dd>
                              </div>
                            ))}
                          </dl>
                        )}
                      </CardContent>
                    </Card>
                  </TabsContent>

                  <TabsContent value="bid" className="mt-4 space-y-4">
                    <Card className="overflow-hidden py-0">
                      <div className="grid md:grid-cols-[180px_minmax(0,1fr)]">
                        <div className="cockpit-feature grid min-w-0 place-items-center border-b p-6 md:border-b-0 md:border-r">
                          <ReadinessRing value={readiness?.score ?? 0} />
                        </div>
                        <CardContent className="min-w-0 space-y-4 p-6">
                          <div>
                            <CardTitle>入札準備ゲート</CardTitle>
                            <CardDescription>最新の営業日報から確認できる事実だけを集計します。</CardDescription>
                          </div>
                          <Progress value={readiness?.score ?? 0} />
                          <div className="grid gap-3 sm:grid-cols-2">
                            {(readiness?.gates ?? []).map((gate) => (
                              <div key={gate.id} className={cn(
                                "rounded-lg border p-3",
                                gate.complete ? "border-emerald-200 bg-emerald-50/60 dark:border-emerald-900 dark:bg-emerald-950/20" : "border-amber-200 bg-amber-50/60 dark:border-amber-900 dark:bg-amber-950/20",
                              )}>
                                <div className="flex items-center gap-2">
                                  {gate.complete ? <Check className="h-4 w-4 text-emerald-600" /> : <CircleAlert className="h-4 w-4 text-amber-600" />}
                                  <span className="text-sm font-semibold">{gate.label}</span>
                                </div>
                                <p className="mt-1 text-xs text-muted-foreground">{gate.note}</p>
                              </div>
                            ))}
                          </div>
                          <Button variant="outline" onClick={() => setNewReport({
                            [col("name")]: `${opportunity.name} 入札準備日報`,
                            [col("reportdate")]: todayIso(),
                            [col("opportunityid")]: opportunity.id,
                            [col("accountid")]: opportunity.accountId ?? null,
                          })}>
                            <FilePenLine className="h-4 w-4" />入札準備日報を追加
                          </Button>
                        </CardContent>
                      </div>
                    </Card>
                  </TabsContent>

                  <TabsContent value="relationship" className="mt-4">
                    <Card className="py-0">
                      <CardHeader className="px-5 py-5">
                        <CardTitle>発注者・案件の関係</CardTitle>
                        <CardDescription>誰に、どの経路で、次の一手を渡すかを明確にします。</CardDescription>
                      </CardHeader>
                      <CardContent className="px-5 pb-8">
                        <div className="relative mx-auto flex max-w-3xl flex-col items-center gap-4">
                          <RelationNode title="発注者" value={account?.name ?? "未設定"} icon={FileClock} active />
                          <div className="h-8 w-px bg-border" />
                          <div className="grid w-full gap-4 sm:grid-cols-3">
                            <RelationNode title="決裁・窓口" value={contact?.name ?? "未設定"} icon={UserRound} />
                            <RelationNode title="案件担当" value={owner?.name ?? "未設定"} icon={ShieldCheck} />
                            <RelationNode title="案件" value={opportunity.name} icon={Sparkles} />
                          </div>
                        </div>
                      </CardContent>
                    </Card>
                  </TabsContent>

                  <TabsContent value="evidence" className="mt-4">
                    <Card className="py-0">
                      <CardHeader className="px-5 py-5">
                        <CardTitle>案件ストーリー</CardTitle>
                        <CardDescription>活動と営業日報を、判断に使った事実の時系列として表示します。</CardDescription>
                      </CardHeader>
                      <CardContent className="space-y-0 px-5 pb-5">
                        {relatedReports.map((report) => (
                          <EvidenceItem
                            key={String(report[col("crmsalesreportid")])}
                            kind="営業日報"
                            date={String(report[col("reportdate")] ?? "")}
                            title={String(report[col("name")] ?? "営業日報")}
                            detail={String(report[col("description")] ?? "詳細メモなし")}
                          />
                        ))}
                        {relatedActivities.map((activity) => (
                          <EvidenceItem
                            key={activity.id}
                            kind={optionLabel(ACTIVITY_TYPE_OPTIONS, activity.type)}
                            date={activity.dueDate}
                            title={activity.name}
                            detail={optionLabel(ACTIVITY_STATUS_OPTIONS, activity.status)}
                            href={`/activities/${activity.id}`}
                          />
                        ))}
                        {relatedReports.length === 0 && relatedActivities.length === 0 && (
                          <p className="py-8 text-center text-sm text-muted-foreground">まだ案件の根拠記録がありません。</p>
                        )}
                      </CardContent>
                    </Card>
                  </TabsContent>

                  <TabsContent value="risk" className="mt-4">
                    <Card className="py-0">
                      <CardHeader className="px-5 py-5">
                        <CardTitle>リスクと支援要求</CardTitle>
                        <CardDescription>期限・準備・接点の不足を、実行可能な次アクションへ変換します。</CardDescription>
                      </CardHeader>
                      <CardContent className="space-y-3 px-5 pb-5">
                        {(readiness?.gates ?? []).filter((gate) => !gate.complete).map((gate) => (
                          <div key={gate.id} className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 dark:border-amber-900 dark:bg-amber-950/20">
                            <p className="text-sm font-semibold">{gate.label}が未確認</p>
                            <p className="mt-1 text-xs text-muted-foreground">{gate.note}</p>
                          </div>
                        ))}
                        {blockers.map((blocker) => (
                          <div key={blocker.key} className="rounded-xl border border-rose-200 bg-rose-50/60 p-4 dark:border-rose-900 dark:bg-rose-950/20">
                            <p className="text-sm font-semibold">{blocker.label}</p>
                            <p className="mt-1 text-xs text-muted-foreground">担当者と次の接点、または入札スケジュールを確認してください。</p>
                          </div>
                        ))}
                        {blockers.length === 0 && (readiness?.gates ?? []).every((gate) => gate.complete) && (
                          <p className="py-8 text-center text-sm text-emerald-700 dark:text-emerald-300">確認すべきリスクはありません。</p>
                        )}
                      </CardContent>
                    </Card>
                  </TabsContent>

                  <TabsContent value="plant" className="mt-4">
                    <Suspense fallback={<div className="grid min-h-80 place-items-center rounded-2xl border bg-card p-5"><LoadingStatus label="3Dビューアを読み込んでいます" /></div>}>
                      <PlantModelViewer />
                    </Suspense>
                  </TabsContent>
                </Tabs>
              </main>

              <aside className="min-w-0 space-y-4">
                <Card className="cockpit-feature overflow-hidden py-0 shadow-md">
                  <CardHeader className="border-b px-5 py-5">
                    <CardTitle className="flex items-center gap-2"><Bot className="h-5 w-5 text-primary" />Cowork operator</CardTitle>
                    <CardDescription>案件文脈を固定して、成果物と更新候補を準備します。</CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-3 px-5 py-5">
                    <CoworkMission
                      icon={Sparkles}
                      title="商談準備ブリーフ"
                      detail="課題・決裁者・入札条件・競合・質問を整理"
                      prompt={coworkPrompts.dealPlan(opportunity)}
                    />
                    <CoworkMission
                      icon={ShieldCheck}
                      title="入札準備レビュー"
                      detail="仕様・見積・協力会社・提出期限を確認"
                      prompt={coworkPrompts.bidReview}
                    />
                    <CoworkMission
                      icon={FilePenLine}
                      title="営業日報候補"
                      detail="日報項目とKPI入力候補を確認表にする"
                      prompt={coworkPrompts.dailyReportInput}
                    />
                    <CoworkMission
                      icon={FileClock}
                      title="案件振り返り"
                      detail="Teamsトランスクリプトから受注・失注理由を確認"
                      prompt={coworkPrompts.caseReview(opportunity)}
                    />
                    <p className="border-t pt-3 text-xs leading-5 text-muted-foreground">
                      Coworkの更新候補は利用者の確認前にCRMへ反映しません。メール・予定・投稿も対象外です。
                    </p>
                  </CardContent>
                </Card>

                <Card className="py-0">
                  <CardHeader className="px-5 py-5">
                    <CardTitle>クイック接点</CardTitle>
                    <CardDescription>発注者・担当者・関連先へ移動します。</CardDescription>
                  </CardHeader>
                  <CardContent className="grid gap-2 px-5 pb-5">
                    <Button
                      variant="outline"
                      disabled={!contact?.email}
                      onClick={() => openExternal(outlookMailUrl({ to: [contact?.email], subject: `【ご連絡】${opportunity.name}` }))}
                    >
                      <Mail className="h-4 w-4" />メール下書き
                    </Button>
                    <Button
                      variant="outline"
                      disabled={!owner?.email}
                      onClick={() => openExternal(teamsChatUrl([owner?.email], `案件「${opportunity.name}」について相談させてください`))}
                    >
                      <MessageSquare className="h-4 w-4" />Teamsで相談
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => setNewActivity({
                        [col("type")]: ActivityType.Meeting,
                        [col("status")]: ActivityStatus.Completed,
                        [col("opportunityid")]: opportunity.id,
                        [col("accountid")]: opportunity.accountId ?? null,
                        [col("contactid")]: opportunity.contactId ?? null,
                      })}
                    >
                      <FilePenLine className="h-4 w-4" />営業活動を記録
                    </Button>
                  </CardContent>
                </Card>
              </aside>
            </div>
          </>
        ) : (
          <Card><CardContent className="py-12 text-center text-sm text-muted-foreground">案件が見つかりません。案件一覧へ戻って選択してください。</CardContent></Card>
        )}
      </DataState>

      {opportunity && (
        <>
          <RecordDialog entity="activity" open={!!newActivity} onOpenChange={(open) => !open && setNewActivity(undefined)} initial={newActivity} title="営業活動を記録" />
          <RecordDialog entity="dailyReport" open={!!newReport} onOpenChange={(open) => !open && setNewReport(undefined)} initial={newReport} title="入札準備日報を追加" />
        </>
      )}
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="案件を削除しますか？"
        description="この操作は取り消せません。関連する活動の案件参照も解除されます。"
        confirmLabel="削除"
        variant="destructive"
        onConfirm={() => void deleteOpportunity()}
      />
    </div>
  )
}

function HeroStat({ label, value, accent = false }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="min-w-24 rounded-xl border bg-card/80 px-3 py-2.5 sm:min-w-28 sm:px-4">
      <p className="text-xs font-medium text-muted-foreground">{label}</p>
      <p className={cn("mt-1 text-lg font-bold tabular-nums", accent && "text-warning")}>{value}</p>
    </div>
  )
}

function ContextRow({ label, value, emphasis = false }: { label: string; value: string; emphasis?: boolean }) {
  return (
    <div>
      <p className="font-mono text-[10px] uppercase tracking-widest text-muted-foreground">{label}</p>
      <p className={cn("mt-1 text-sm leading-6 [overflow-wrap:anywhere]", emphasis ? "font-semibold text-amber-700 dark:text-amber-300" : "font-medium")}>{value}</p>
    </div>
  )
}

function ReadinessRing({ value }: { value: number }) {
  return (
    <div className="text-center">
      <div
        className="grid h-28 w-28 place-items-center rounded-full"
        style={{ background: `conic-gradient(var(--primary) ${value * 3.6}deg, var(--border) 0deg)` }}
      >
        <div className="grid h-20 w-20 place-items-center rounded-full bg-card">
          <div>
            <p className="text-2xl font-bold tabular-nums">{value}%</p>
            <p className="font-mono text-[9px] uppercase tracking-widest text-muted-foreground">Ready</p>
          </div>
        </div>
      </div>
    </div>
  )
}

function RelationNode({ title, value, icon: Icon, active = false }: {
  title: string
  value: string
  icon: typeof FileClock
  active?: boolean
}) {
  return (
    <div className={cn(
      "min-w-0 rounded-xl border p-4 text-center shadow-sm",
      active ? "border-primary/35 bg-accent" : "bg-card",
    )}>
      <Icon className="mx-auto h-5 w-5 text-primary" />
      <p className="mt-2 font-mono text-[9px] uppercase tracking-widest text-muted-foreground">{title}</p>
      <p className="mt-1 text-sm font-semibold [overflow-wrap:anywhere]">{value}</p>
    </div>
  )
}

function EvidenceItem({ kind, date, title, detail, href }: {
  kind: string
  date?: string
  title: string
  detail: string
  href?: string
}) {
  return (
    <div className="flex gap-4 border-l py-3 pl-5">
      <span className="-ml-[27px] mt-1.5 size-3 shrink-0 rounded-full border-2 border-primary bg-card" />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className="font-mono uppercase tracking-widest text-primary">{kind}</span>
          <span>{formatDateTime(date)}</span>
        </div>
        {href ? <Link to={href} className="mt-1 block text-sm font-semibold hover:text-primary hover:underline [overflow-wrap:anywhere]">{title}</Link> : <p className="mt-1 text-sm font-semibold [overflow-wrap:anywhere]">{title}</p>}
        <p className="mt-1 text-xs leading-5 text-muted-foreground [overflow-wrap:anywhere]">{detail}</p>
      </div>
    </div>
  )
}

function CoworkMission({ icon: Icon, title, detail, prompt }: {
  icon: typeof Sparkles
  title: string
  detail: string
  prompt: string
}) {
  return (
    <div className="rounded-xl border bg-card p-3">
      <div className="flex items-start gap-3">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-accent text-accent-foreground">
          <Icon className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">{title}</p>
          <p className="mt-1 text-xs leading-5 text-muted-foreground">{detail}</p>
          <div className="mt-3">
            <CoworkButton prompt={prompt} label="依頼を準備" variant="outline" size="sm" />
          </div>
        </div>
      </div>
    </div>
  )
}
