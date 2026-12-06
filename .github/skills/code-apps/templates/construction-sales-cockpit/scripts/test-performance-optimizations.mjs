import assert from "node:assert/strict"
import { fileURLToPath } from "node:url"
import test from "node:test"
import { createServer } from "vite"

const server = await createServer({
  root: fileURLToPath(new URL("..", import.meta.url)),
  configFile: false,
  appType: "custom",
  resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
  esbuild: { jsx: "automatic" },
  optimizeDeps: { noDiscovery: true, include: [] },
  server: { middlewareMode: true, ws: false, watch: null },
})
test.after(() => server.close())

test("coalesces viewer render work and can schedule one damping follow-up", async () => {
  const { createRenderScheduler } = await server.ssrLoadModule("/src/lib/render-scheduler.ts")
  const callbacks = new Map()
  const cancelled = []
  let serial = 0
  let draws = 0
  let scheduler
  scheduler = createRenderScheduler(() => {
    draws++
    if (draws === 1) scheduler.schedule()
  }, {
    request: (callback) => {
      const id = ++serial
      callbacks.set(id, callback)
      return id
    },
    cancel: (id) => cancelled.push(id),
  })
  scheduler.schedule()
  scheduler.schedule()
  scheduler.schedule()
  assert.equal(callbacks.size, 1)
  callbacks.get(1)?.(0)
  assert.equal(draws, 1)
  assert.equal(callbacks.size, 2)
  callbacks.get(2)?.(16)
  assert.equal(draws, 2)
  assert.equal(callbacks.size, 2)

  scheduler.schedule()
  assert.equal(callbacks.size, 3)
  scheduler.dispose()
  assert.deepEqual(cancelled, [3])
  scheduler.schedule()
  callbacks.get(3)?.(32)
  assert.equal(draws, 2)
})

test("Lookup queries stay disabled until editing and target only referenced entities", async () => {
  const { lookupQueryEnabled } = await server.ssrLoadModule("/src/hooks/use-crm.ts")
  const { ENTITIES } = await server.ssrLoadModule("/src/crm/schema.ts")
  assert.equal(lookupQueryEnabled(ENTITIES.opportunity, "account", false), false)
  assert.equal(lookupQueryEnabled(ENTITIES.opportunity, "account", true), true)
  assert.equal(lookupQueryEnabled(ENTITIES.opportunity, "contact", true), true)
  assert.equal(lookupQueryEnabled(ENTITIES.opportunity, "opportunity", true), false)
  assert.equal(lookupQueryEnabled(ENTITIES.dailyReport, "period", true), false)
  assert.equal(lookupQueryEnabled(ENTITIES.dailyReport, "opportunity", true), true)
  assert.equal(lookupQueryEnabled(ENTITIES.account, "account", true), false)
})
