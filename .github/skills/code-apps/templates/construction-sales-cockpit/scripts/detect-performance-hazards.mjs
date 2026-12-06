import fs from "node:fs"
import path from "node:path"
import { gzipSync } from "node:zlib"

function walk(root, predicate) {
  const files = []
  const pending = fs.existsSync(root) ? [root] : []
  while (pending.length > 0) {
    const current = pending.pop()
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      if (["node_modules", ".git", "generated"].includes(entry.name)) continue
      const target = path.join(current, entry.name)
      if (entry.isDirectory()) pending.push(target)
      else if (entry.isFile() && predicate(target)) files.push(target)
    }
  }
  return files
}

function lineAt(text, index) {
  return text.slice(0, index).split(/\r?\n/).length
}

function closingBrace(text, open) {
  let depth = 0
  for (let index = open; index < text.length; index++) {
    if (text[index] === "{") depth++
    if (text[index] === "}" && --depth === 0) return index
  }
  return -1
}

function broadVendorFindings(root) {
  const vitePath = path.join(root, "vite.config.ts")
  if (!fs.existsSync(vitePath)) return []
  const text = fs.readFileSync(vitePath, "utf8")
  const findings = []
  for (const match of text.matchAll(/id\s*\.\s*includes\(\s*["']([^"']+)["']\s*\)/g)) {
    if (!/^(?:node_modules|\/node_modules\/)$/.test(match[1])) continue
    const open = text.indexOf("{", match.index)
    const end = open < 0 ? text.length : closingBrace(text, open)
    const block = text.slice(match.index, end < 0 ? text.length : end)
    if (!/\breturn\s+["']vendor["']/.test(block)) continue
    findings.push({
      file: "vite.config.ts",
      line: lineAt(text, match.index),
      message: "node_modules 全体を vendor へ集約すると、ルートを遅延しても初期画面へ大きな依存が入ります。",
    })
  }
  return findings
}

function tailwindSourceWarnings(root) {
  const warnings = []
  for (const file of walk(root, (name) => /\.(?:css|pcss)$/.test(name))) {
    const text = fs.readFileSync(file, "utf8")
    if (!/@import\s+["']tailwindcss(?:["']|\/[^"']+["'])/.test(text)) continue
    if (!/source\s*\(\s*none\s*\)/.test(text) || !/@source\s+["'][^"']+["']/.test(text)) {
      warnings.push({
        file: path.relative(root, file).replaceAll(path.sep, "/"),
        line: Math.max(1, lineAt(text, text.indexOf("@import"))),
        message: 'Tailwind の探索範囲を source(none) と @source "./src" 等へ限定してください。',
      })
    }
  }
  return warnings
}

function staticImports(text) {
  return [...text.matchAll(/(?:from|import)\s*["']\.\/([^"']+)["']/g)].map((match) => match[1])
}

export function measureInitialJavaScript(root) {
  const indexPath = path.join(root, "dist", "index.html")
  if (!fs.existsSync(indexPath)) return undefined
  const entryMatch = fs.readFileSync(indexPath, "utf8").match(/(?:src=)["'][^"']*\/assets\/(index-[^"']+\.js)["']/)
  if (!entryMatch) return undefined
  const assets = path.join(root, "dist", "assets")
  const visited = new Set()
  const files = []
  const visit = (name) => {
    if (visited.has(name)) return
    const target = path.join(assets, name)
    if (!target.startsWith(assets) || !fs.existsSync(target) || path.extname(target) !== ".js") return
    visited.add(name)
    const body = fs.readFileSync(target)
    files.push({ name, gzipBytes: gzipSync(body).byteLength })
    for (const dependency of staticImports(body.toString("utf8"))) visit(dependency)
  }
  visit(entryMatch[1])
  return {
    entry: entryMatch[1],
    files,
    gzipBytes: files.reduce((total, file) => total + file.gzipBytes, 0),
  }
}

export function findPerformanceHazards(root) {
  return {
    errors: broadVendorFindings(root),
    warnings: tailwindSourceWarnings(root),
    initialJavaScript: measureInitialJavaScript(root),
  }
}
