import assert from "node:assert/strict"
import test from "node:test"
import { parseAgentResult, sanitizeRecommendationRequest } from "../src/domain.js"

test("sanitizes and bounds agent input", () => {
  const request = sanitizeRecommendationRequest({
    opportunity: { id: "opp-1", name: "川崎設備更新", amount: -10, probability: 140 },
    similarCases: Array.from({ length: 10 }, (_, index) => ({
      id: `case-${index}`,
      name: `過去案件${index}`,
      outcome: "受注",
      reason: "稼働停止条件を早期確認",
    })),
  })
  assert.equal(request.opportunity.amount, 0)
  assert.equal(request.opportunity.probability, 100)
  assert.equal(request.similarCases.length, 6)
})

const proposal = JSON.stringify({
  summary: "停止条件の確認が先",
  recommendations: [{
    title: "停止条件レビュー",
    reason: "類似受注案件で有効",
    sourceOpportunityId: "opp-old",
    activity: {
      type: "meeting",
      name: "停止条件レビュー",
      description: "運転責任者と停止時間・仮設・復旧判定を確認する。",
    },
  }],
})

test("parses only structured executable recommendations", () => {
  const result = parseAgentResult(proposal, "model", "run-1", new Set(["opp-old"]))
  assert.equal(result.runId, "run-1")
  assert.equal(result.recommendations[0]?.activity.type, "meeting")
})

test("rejects an agent response without valid actions", () => {
  assert.throws(() => parseAgentResult('{"summary":"案内のみ","recommendations":[]}', "model", "run", new Set()), /no executable/)
})

test("does not attribute recommendations to cases outside the request", () => {
  assert.throws(() => parseAgentResult(proposal, "model", "run", new Set(["different-opp"])), /unknown case/)
})
