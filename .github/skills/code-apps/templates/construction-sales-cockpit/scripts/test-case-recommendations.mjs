import assert from "node:assert/strict"
import { fileURLToPath } from "node:url"
import test, { after } from "node:test"
import { focusManager, onlineManager, QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { MemoryRouter } from "react-router-dom"
import { createServer } from "vite"

process.env.VITE_DEMO_MODE = "false"
process.env.VITE_FEATURE_FOUNDRY_AGENT = "true"
const server = await createServer({
  root: fileURLToPath(new URL("..", import.meta.url)),
  configFile: false,
  appType: "custom",
  resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
  esbuild: { jsx: "automatic" },
  optimizeDeps: { noDiscovery: true, include: [] },
  server: { middlewareMode: true, ws: false, watch: null },
})
after(() => server.close())
const {
  caseRecommendationOptions, recommendationStorageKey, regenerateCaseRecommendation,
} = await server.ssrLoadModule("/src/crm/agent-recommendations.ts")
const { buildAgentRequest } = await server.ssrLoadModule("/src/crm/agent-client.ts")
const { CaseIntelligencePanel } = await server.ssrLoadModule("/src/components/crm/case-intelligence-panel.tsx")
const { CASE_REVIEW_MARKER } = await server.ssrLoadModule("/src/crm/case-intelligence.ts")
const { OpportunityStage } = await server.ssrLoadModule("/src/crm/schema.ts")

const opportunity = { id: "current", name: "架空港湾改修", amount: 800, probability: 60, accountId: "account" }
const history = { id: "past", name: "架空護岸補修", amount: 600, probability: 100, stage: OpportunityStage.Won }
const accounts = [{ id: "account", name: "架空発注者" }]
const review = { id: "review", opportunityId: history.id, opportunityName: history.name, outcome: "受注",
  reason: "夜間施工の立ち会いを合意した。", nextLesson: "確認事項を事前共有する。", similarity: 92 }
const activity = { id: review.id, name: "案件振り返り", opportunityId: history.id,
  description: CASE_REVIEW_MARKER + `\n結果: 受注\n理由: ${review.reason}\n次回へ: ${review.nextLesson}` }
const input = { opportunity, accountName: accounts[0].name, reviews: [review] }
const scope = "environment1:player1"

function response(run) {
  return {
    runId: run, model: "approved-model", summary: `${run} の要約`, recommendations: [{
      title: `${run} 搬入経路を確認`, reason: "夜間作業の条件を確定する。", sourceOpportunityId: history.id,
      activity: { type: "task", name: "夜間施工の条件確認", description: "立ち会い条件を発注者と合意する。" },
    }],
  }
}

function browserStorage(t) {
  const entries = new Map()
  const descriptor = Object.getOwnPropertyDescriptor(globalThis, "localStorage")
  const storage = {
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, value),
  }
  Object.defineProperty(globalThis, "localStorage", { value: storage, configurable: true })
  t.after(() => {
    if (descriptor) Object.defineProperty(globalThis, "localStorage", descriptor)
    else delete globalThis.localStorage
  })
  return storage
}

function clientFor(t) {
  const client = new QueryClient()
  client.mount()
  t.after(() => {
    client.unmount()
    client.clear()
  })
  return client
}

function observe(t, client, options) {
  const observer = new QueryObserver(client, options)
  t.after(observer.subscribe(() => {}))
  return observer
}

function panel(client, props = {}) {
  client.setQueryData(["case-intelligence-user-scope"], scope)
  return renderToStaticMarkup(createElement(QueryClientProvider, { client },
    createElement(MemoryRouter, null, createElement(CaseIntelligencePanel, {
      opportunity, accounts, opportunities: [opportunity, history], activities: [activity], onStartAction: () => {}, ...props,
    })),
  ))
}

test("generates once and restores the same recommendation after reload, CRM edits, focus and reconnect", async (t) => {
  browserStorage(t)
  const key = recommendationStorageKey(scope, opportunity.id)
  let calls = 0
  const generate = async () => response(`run-${++calls}`)
  const initial = await clientFor(t).fetchQuery(caseRecommendationOptions(key, input, generate))
  assert.equal(calls, 1)

  const reopened = clientFor(t)
  const options = caseRecommendationOptions(key, input, generate)
  const observer = observe(t, reopened, options)
  const restored = await reopened.fetchQuery(options)
  assert.deepEqual(restored, initial)
  reopened.setQueryData(options.queryKey, restored, { updatedAt: Date.now() - 24 * 60 * 60_000 })
  observer.setOptions(caseRecommendationOptions(key, {
    opportunity: { ...opportunity, description: "仕様変更", probability: 80 }, reviews: [],
  }, generate))
  t.after(() => { focusManager.setFocused(undefined); onlineManager.setOnline(true) })
  focusManager.setFocused(false)
  focusManager.setFocused(true)
  onlineManager.setOnline(false)
  onlineManager.setOnline(true)
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(calls, 1)
  assert.equal(observer.getCurrentResult().data.response.runId, "run-1")

  const html = panel(reopened)
  assert.match(html, /run-1 搬入経路を確認/)
  assert.match(html, /保存済み · 生成日時/)
  assert.match(html, /推奨を再生成/)
  assert.doesNotMatch(html, /提案を準備しています/)
  const noHistory = panel(reopened, { activities: [] })
  assert.doesNotMatch(noHistory, /run-1 搬入経路を確認/)
  assert.match(noHistory, /前回の提案で使った情報を確認できない/)
})

test("manual regeneration uses the current input and keeps the saved result until a validated replacement is stored", async (t) => {
  const storage = browserStorage(t)
  const key = recommendationStorageKey(scope, opportunity.id)
  const client = clientFor(t)
  const options = caseRecommendationOptions(key, input, async () => response("previous"))
  await client.fetchQuery(options)
  const observer = observe(t, client, options)

  const changed = { ...input, opportunity: { ...opportunity, nextStep: "見積更新" } }
  const next = Promise.withResolvers()
  let regenerations = 0
  const generate = (request) => {
    regenerations++
    assert.equal(request.opportunity.nextStep, "見積更新")
    return next.promise
  }
  const first = regenerateCaseRecommendation(client, key, changed, generate)
  const duplicate = regenerateCaseRecommendation(client, key, changed, generate)
  assert.equal(regenerations, 1)
  assert.equal(observer.getCurrentResult().isFetching, true)
  const refreshing = panel(client)
  assert.match(refreshing, /previous 搬入経路を確認/)
  assert.match(refreshing, /生成が完了するまで前回の提案を表示します/)
  next.resolve(response("updated"))
  await Promise.all([first, duplicate])
  assert.equal(observer.getCurrentResult().data.response.runId, "updated")
  const persisted = storage.getItem(key)

  await regenerateCaseRecommendation(client, key, changed, async () => { throw new Error("Foundry timeout") })
  assert.match(observer.getCurrentResult().error.message, /Foundry timeout/)
  assert.match(panel(client), /前回保存した提案はそのまま表示しています/)
  assert.equal(storage.getItem(key), persisted)
  assert.equal(observer.getCurrentResult().data.response.runId, "updated")

  const invalid = response("bad")
  invalid.recommendations[0].sourceOpportunityId = "not-in-request"
  await regenerateCaseRecommendation(client, key, changed, async () => invalid)
  assert.match(observer.getCurrentResult().error.message, /根拠案件/)
  assert.equal(storage.getItem(key), persisted)
  storage.setItem = () => { throw new DOMException("full", "QuotaExceededError") }
  await regenerateCaseRecommendation(client, key, changed, async () => response("not-stored"))
  assert.equal(observer.getCurrentResult().error.operation, "save")
  assert.equal(observer.getCurrentResult().data.response.runId, "updated")
  assert.equal(storage.getItem(key), persisted)
})

test("does not share recommendations across users or cases, or regenerate on a storage read error", async (t) => {
  const storage = browserStorage(t)
  const key = recommendationStorageKey(scope, opportunity.id)
  const otherUser = recommendationStorageKey("environment1:player2", opportunity.id)
  const otherCase = recommendationStorageKey(scope, "another")
  const client = clientFor(t)
  const existing = await client.fetchQuery(caseRecommendationOptions(key, input, async () => response("existing")))
  assert.equal(storage.getItem(otherUser), null)
  assert.equal(storage.getItem(otherCase), null)
  const corrupt = { ...existing, evidence: [] }
  storage.setItem(key, JSON.stringify(corrupt))
  let calls = 0
  await assert.rejects(clientFor(t).fetchQuery(caseRecommendationOptions(key, input, async () => response(`run-${++calls}`))),
    (error) => error.operation === "read")
  assert.equal(calls, 0)
})

test("limits the Foundry request while retaining distinct evidence and deal inputs", () => {
  const long = "夜間施工の確認事項。".repeat(450)
  const reviews = [review, { ...review, id: "duplicate", nextLesson: "古い事例" },
    { ...review, id: "unusable", opportunityId: "blank", reason: "  " },
    ...["past2", "past3", "past4", "past5"].map((id) => ({
      ...review, id: `${id}-review`, opportunityId: id, reason: long, nextLesson: long,
    })),
  ]
  const { request, evidence } = buildAgentRequest({
    opportunity: { ...opportunity, description: long, nextStep: long }, reviews,
  })
  assert.deepEqual(request.similarCases.map((source) => source.id), ["past", "past2", "past3", "past4"])
  assert.deepEqual(evidence.map((source) => source.activityId), ["review", "past2-review", "past3-review", "past4-review"])
  assert.deepEqual([request.opportunity.amount, request.opportunity.probability], [800, 60])
  assert.equal(request.opportunity.description.length, 1000)
  assert.equal(request.opportunity.nextStep.length, 500)
  assert.equal(request.similarCases[1].reason.length, 360)
  assert.equal(request.similarCases[1].nextLesson.length, 240)
  assert.equal(request.similarCases[0].reason, review.reason)
  assert.ok(JSON.stringify(request).length < 4000)
})
