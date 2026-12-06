import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

const css = readFileSync(new URL("../styles/index.pcss", import.meta.url), "utf8");

function tokens(selector) {
  const start = css.indexOf(`${selector} {`);
  assert.notEqual(start, -1, `Missing theme: ${selector}`);
  const declarations = css.slice(start, css.indexOf("}", start));
  return Object.fromEntries([...declarations.matchAll(/--([\w-]+):\s*([^;]+);/g)].map(([, name, value]) => [name, value]));
}

function color(theme, token) {
  const value = theme[token];
  const reference = /^var\(--([\w-]+)\)$/.exec(value ?? "");
  if (reference) return color(theme, reference[1]);
  assert.match(value ?? "", /^#[\da-f]{6}$/i, `Expected a solid color for --${token}`);
  return value;
}

function luminance(hex) {
  const values = [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16) / 255)
    .map((channel) => channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
  return 0.2126 * values[0] + 0.7152 * values[1] + 0.0722 * values[2];
}

function contrast(theme, foreground, background) {
  const a = luminance(color(theme, foreground));
  const b = luminance(color(theme, background));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

test("light, dark and spotlight keep text and actions at WCAG AA contrast", () => {
  const light = tokens(":root");
  const themes = {
    light,
    dark: { ...light, ...tokens(".dark") },
    spotlight: { ...light, ...tokens(".cockpit-chrome, .cockpit-feature") },
  };
  for (const [mode, theme] of Object.entries(themes)) {
    const surface = mode === "spotlight" ? "spotlight-glow" : "heading-glow";
    for (const [fg, bg] of [
      ["foreground", surface], ["muted-foreground", surface], ["primary", surface],
      ["card-foreground", "card"], ["muted-foreground", "card"], ["popover-foreground", "popover"],
      ["primary-foreground", "primary"], ["primary-foreground", "primary-hover"],
      ["secondary-foreground", "secondary"], ["accent-foreground", "accent"],
      ["accent-foreground", "accent-hover"], ["destructive-foreground", "destructive"],
      ["success", "card"], ["warning", "card"], ["destructive", "card"],
    ]) {
      const ratio = contrast(theme, fg, bg);
      assert.ok(ratio >= 4.5, `${mode} --${fg} on --${bg}: ${ratio.toFixed(2)}:1`);
    }
    for (const token of ["input", "ring", "chart-1", "chart-2", "chart-3"]) {
      if (mode === "spotlight" && token.startsWith("chart-")) continue;
      const ratio = contrast(theme, token, "card");
      assert.ok(ratio >= 3, `${mode} --${token} on card: ${ratio.toFixed(2)}:1`);
    }
  }
});

test("route and data loading announce a status without animated placeholders or hiding failures", async () => {
  const server = await createServer({
    root: fileURLToPath(new URL("..", import.meta.url)),
    configFile: false,
    appType: "custom",
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    esbuild: { jsx: "automatic" },
    optimizeDeps: { noDiscovery: true, include: [] },
    server: { middlewareMode: true, ws: false, watch: null },
  });
  try {
    const { PageLoading } = await server.ssrLoadModule("/src/components/page-loading.tsx");
    const { DataState } = await server.ssrLoadModule("/src/components/crm/data-state.tsx");
    const { DataSourceMissingError } = await server.ssrLoadModule("/src/lib/dataverse-client.ts");
    const route = renderToStaticMarkup(createElement(PageLoading));
    const loading = renderToStaticMarkup(createElement(DataState, { isLoading: true }, "案件一覧"));
    const failure = renderToStaticMarkup(createElement(DataState, { isLoading: false, error: new Error("テストエラー") }, "案件一覧"));
    const unconnected = renderToStaticMarkup(createElement(DataState, { isLoading: false, error: new DataSourceMissingError() }, "案件一覧"));
    for (const html of [route, loading]) {
      assert.match(html, /role="status"[^>]*>[\s\S]+読み込んでいます/);
      assert.doesNotMatch(html, /\banimate-\w+/);
    }
    assert.match(loading, /data-slot="skeleton"[^>]*aria-hidden="true"/);
    assert.doesNotMatch(loading, /案件一覧/);
    assert.match(failure, /role="alert"[^>]*>[\s\S]+テストエラー/);
    assert.match(unconnected, /Dataverse がまだ接続されていません/);
    assert.equal(renderToStaticMarkup(createElement(DataState, { isLoading: false }, "案件一覧")), "案件一覧");
  } finally {
    await server.close();
  }
});
