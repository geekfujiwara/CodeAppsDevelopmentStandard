import assert from "node:assert/strict"
import test from "node:test"
import { FoundryRejection, invokeHarness } from "../src/foundry.js"

const endpoint = "https://example.services.ai.azure.com/api/projects/test-project"
const agent = "prompt-harness"
const base = `${endpoint}/agents/${agent}/endpoint/protocols/openai`
const signal = new AbortController().signal
const correlation = `${"a".repeat(8)}-${"b".repeat(4)}-${"c".repeat(4)}-${"d".repeat(4)}-${"e".repeat(12)}`

test("binds the Responses request to a new conversation on the agent endpoint", async () => {
  const calls: { url: string; body: unknown; traceparent: string | null }[] = []
  const send: typeof fetch = async (target, options) => {
    assert.equal(options?.signal, signal)
    const headers = new Headers(options.headers)
    assert.equal(headers.get("x-ms-client-request-id"), correlation)
    calls.push({ url: String(target), body: JSON.parse(String(options.body)), traceparent: headers.get("traceparent") })
    return calls.length === 1
      ? Response.json({ id: "conv_fixture" })
      : Response.json({
        id: "caresp_fixture",
        model: "model",
        status: "completed",
        output: [
          { type: "reasoning", summary: [] },
          { type: "message", role: "assistant", content: [{ type: "output_text", text: "response details" }] },
        ],
      })
  }

  const result = await invokeHarness(endpoint, agent, "fixture", "synthetic input", correlation, signal, send)
  assert.deepEqual(calls.map(({ url, body }) => ({ url, body })), [
    { url: `${base}/conversations?api-version=v1`, body: {} },
    { url: `${base}/responses?api-version=v1`, body: { conversation: "conv_fixture", input: "synthetic input" } },
  ])
  for (const call of calls) assert.match(call.traceparent ?? "", /^00-aaaaaaaabbbbccccddddeeeeeeeeeeee-[a-f0-9]{16}-01$/)
  assert.deepEqual(result, { responseId: "caresp_fixture", model: "model", text: "response details" })
})

test("rejects a failed Harness run even when transport reports HTTP 200", async () => {
  const responses = [
    Response.json({ id: "conv_fixture" }),
    Response.json({
      id: "caresp_blocked",
      status: "failed",
      error: { code: "dependency_request_failed", message: "Unsupported parameter: 'reasoning.effort' is not supported with this model." },
    }),
  ]
  const send: typeof fetch = async () => {
    const response = responses.shift()
    assert.ok(response)
    return response
  }
  await assert.rejects(invokeHarness(endpoint, agent, "fixture", "synthetic input", correlation, signal, send), (error) => {
    assert.ok(error instanceof FoundryRejection)
    assert.equal(error.phase, "response")
    assert.equal(error.upstreamStatus, 200)
    assert.equal(error.reason, "model_reasoning_effort_unsupported")
    assert.equal(error.responseId, "caresp_blocked")
    return true
  })
})

test("does not invoke Responses when conversation creation returned no conversation ID", async () => {
  let attempts = 0
  const send: typeof fetch = async () => {
    attempts++
    return Response.json({ id: "fixture" })
  }
  await assert.rejects(invokeHarness(endpoint, agent, "fixture", "synthetic input", correlation, signal, send), /invalid_conversation_id/)
  assert.equal(attempts, 1)
})
