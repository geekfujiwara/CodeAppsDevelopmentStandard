import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import test from "node:test"
import { findPerformanceHazards, measureInitialJavaScript } from "./detect-performance-hazards.mjs"

function fixture() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "code-app-performance-"))
}

test("rejects a catch-all vendor chunk but allows a route-safe library chunk", (t) => {
  const root = fixture()
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  fs.writeFileSync(path.join(root, "vite.config.ts"), `
    export default { build: { rollupOptions: { output: { manualChunks: (id) => {
      if (id.includes('node_modules')) return 'vendor'
    } } } } }
  `)
  assert.equal(findPerformanceHazards(root).errors.length, 1)
  fs.writeFileSync(path.join(root, "vite.config.ts"), `
    export default { build: { rollupOptions: { output: { manualChunks: (id) => {
      if (id.includes('/node_modules/three/')) return 'three-vendor'
    } } } } }
  `)
  assert.equal(findPerformanceHazards(root).errors.length, 0)
})

test("requires Tailwind discovery to stay inside application source", (t) => {
  const root = fixture()
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const styles = path.join(root, "styles")
  fs.mkdirSync(styles)
  fs.writeFileSync(path.join(styles, "index.pcss"), '@import "tailwindcss";')
  assert.equal(findPerformanceHazards(root).warnings.length, 1)
  fs.writeFileSync(path.join(styles, "index.pcss"), '@import "tailwindcss" source(none);\\n@source "../src";')
  assert.equal(findPerformanceHazards(root).warnings.length, 0)
})

test("measures only the entry's static JavaScript closure and excludes lazy routes", (t) => {
  const root = fixture()
  t.after(() => fs.rmSync(root, { recursive: true, force: true }))
  const dist = path.join(root, "dist")
  const assets = path.join(dist, "assets")
  fs.mkdirSync(assets, { recursive: true })
  fs.writeFileSync(path.join(dist, "index.html"), '<script type="module" src="./assets/index-entry.js"></script>')
  fs.writeFileSync(path.join(assets, "index-entry.js"), 'import "./react-vendor.js"; import("./pipeline.js"); console.log("app")')
  fs.writeFileSync(path.join(assets, "react-vendor.js"), "console.log('react')")
  fs.writeFileSync(path.join(assets, "pipeline.js"), "console.log('pipeline')")
  const result = measureInitialJavaScript(root)
  assert.equal(result.entry, "index-entry.js")
  assert.deepEqual(result.files.map((file) => file.name).sort(), ["index-entry.js", "react-vendor.js"])
  assert.equal(result.files.length, 2)
  assert.ok(result.gzipBytes > 0)
})
