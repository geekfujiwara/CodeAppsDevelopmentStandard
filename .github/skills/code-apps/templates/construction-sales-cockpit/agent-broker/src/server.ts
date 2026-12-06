import { randomUUID } from "node:crypto"
import express, { type NextFunction, type Request, type Response } from "express"
import { authenticate, AuthenticationRejection } from "./auth.js"
import { sanitizeRecommendationRequest } from "./domain.js"
import { FoundryRejection, recommend } from "./foundry.js"

const app = express()
const port = Number(process.env.PORT ?? process.env.WEBSITES_PORT ?? 8080)

app.disable("x-powered-by")
app.set("trust proxy", 1)
app.use(express.json({ limit: "128kb", strict: true }))

app.get("/healthz", (_request, response) => {
  response.status(200).json({
    status: "ok",
    model: process.env.FOUNDRY_HARNESS_MODEL_DEPLOYMENT ?? "unconfigured",
    runtime: "copilot-harness",
  })
})

app.post("/api/agent/recommendations", async (request, response) => {
  const correlationId = randomUUID()
  const started = Date.now()
  response.set("Cache-Control", "no-store").set("X-Request-ID", correlationId)
  const reportFailure = (stage: string, reason: string, details?: object) => {
    console.warn(JSON.stringify({ event: "recommendation_failed", correlationId, stage, reason, ...details }))
  }

  try {
    await authenticate(request.get("authorization") ?? null)
  } catch (error) {
    if (error instanceof AuthenticationRejection) {
      reportFailure("authentication", error.message)
      response.status(401).json({ error: "unauthorized" })
    } else {
      reportFailure("authentication", "authentication_service_error")
      response.status(503).json({ error: "authentication service unavailable" })
    }
    return
  }
  let body: ReturnType<typeof sanitizeRecommendationRequest>
  try {
    body = sanitizeRecommendationRequest(request.body)
  } catch {
    reportFailure("validation", "invalid_recommendation_request")
    response.status(400).json({ error: "invalid recommendation request" })
    return
  }
  try {
    const result = await recommend(body, correlationId)
    console.info(JSON.stringify({
      event: "recommendation_completed",
      correlationId,
      responseId: result.runId,
      model: result.model,
      durationMs: Date.now() - started,
    }))
    response.status(200).json(result)
  } catch (error) {
    if (error instanceof FoundryRejection) {
      reportFailure(error.phase, error.reason, { upstreamStatus: error.upstreamStatus, responseId: error.responseId })
    } else if (error instanceof DOMException && error.name === "TimeoutError") {
      reportFailure("foundry", "request_timed_out")
      response.status(504).json({ error: "agent service timed out" })
      return
    } else {
      reportFailure("foundry", "agent_service_error")
    }
    response.status(502).json({ error: "agent service unavailable" })
  }
})

app.use((error: unknown, _request: Request, response: Response, _next: NextFunction) => {
  if (error instanceof SyntaxError) {
    response.status(400).json({ error: "invalid JSON body" })
    return
  }
  console.error(JSON.stringify({ event: "broker_request_failed", reason: "unhandled_error" }))
  response.status(500).json({ error: "agent request failed" })
})

app.listen(port, () => {
  console.log(`Construction sales broker listening on ${port}`)
})
