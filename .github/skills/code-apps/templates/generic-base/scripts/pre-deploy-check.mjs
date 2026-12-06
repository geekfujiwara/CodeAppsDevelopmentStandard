/**
 * pre-deploy-check.mjs — テンプレートそのままのデプロイを防止する
 *
 * npx pa app push の前に実行し、
 * テーマ固有のカスタマイズが行われていることを確認する。
 *
 * このファイルはプロジェクト直下の scripts/ にコピーして使う。
 * Usage: node scripts/pre-deploy-check.mjs
 * npm script: "predeploy": "node scripts/pre-deploy-check.mjs"
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { findDirectMcpDataSources } from "./detect-direct-mcp-data-sources.mjs";
import { findCspHazards, cspAllowFromEnv } from "./detect-csp-hazards.mjs";
import { findTutorialHazards } from "./detect-tutorial-hazards.mjs";
import { findPerformanceHazards } from "./detect-performance-hazards.mjs";

const __filename = fileURLToPath(import.meta.url);
// scripts/ の一つ上がプロジェクトルート
const root = path.resolve(path.dirname(__filename), "..");

const errors = [];
errors.push(...findTutorialHazards(root));
const performance = findPerformanceHazards(root);
errors.push(...performance.errors.map((item) => `${item.file}:${item.line} ${item.message}`));
for (const item of performance.warnings) {
  console.warn(`⚠ ${item.file}:${item.line} ${item.message}`);
}
// config.ts は "/dashboard"、router.tsx の子ルートは "dashboard" と書くため先頭スラッシュを揃える
const norm = (p) => p.replace(/^\//, "");

// 1. .env が存在するか
const envPath = path.join(root, ".env");
if (!fs.existsSync(envPath)) {
  errors.push(".env ファイルが存在しません。.env.example をコピーして設定してください。");
} else {
  const envContent = fs.readFileSync(envPath, "utf-8");

  // 必須項目のチェック
  const required = ["DATAVERSE_URL", "TENANT_ID", "ENV_ID", "SOLUTION_NAME", "PUBLISHER_PREFIX"];
  for (const key of required) {
    const match = envContent.match(new RegExp(`^${key}=(.+)$`, "m"));
    if (!match || match[1].includes("{") || match[1].trim() === "") {
      errors.push(`.env の ${key} が未設定またはプレースホルダーのままです。`);
    }
  }

  // 1a. 実測した初期 JavaScript が、テンプレートで設定した上限を超えないか
  const bundleMatch = envContent.match(/^CODE_APP_INITIAL_JS_GZIP_LIMIT_KIB=(.+)$/m);
  const bundleLimit = Number(bundleMatch?.[1].trim());
  if (performance.initialJavaScript && Number.isFinite(bundleLimit) && bundleLimit > 0) {
    const actual = performance.initialJavaScript.gzipBytes / 1024;
    if (actual > bundleLimit) {
      errors.push(
        `初期 JavaScript は ${actual.toFixed(1)} KiB gzip で、CODE_APP_INITIAL_JS_GZIP_LIMIT_KIB=${bundleLimit} を超えています。` +
        `静的 import: ${performance.initialJavaScript.files.map((file) => file.name).join(", ")}`
      );
    } else {
      console.log(`✅ 初期 JavaScript: ${actual.toFixed(1)} KiB gzip（上限 ${bundleLimit} KiB）`);
    }
  }
}

// 2. power.config.json が存在するか
const configPath = path.join(root, "power.config.json");
if (!fs.existsSync(configPath)) {
  errors.push("power.config.json が存在しません。npx pa app init を先に実行してください。");
}

// 2a. MCP Server は Copilot Studio のツールとして接続し、Code App へ直接追加しない
const directMcpFiles = findDirectMcpDataSources(root);
if (directMcpFiles.length > 0) {
  errors.push(
    `Code App に MCP Server の直接データソースが含まれています: ${directMcpFiles.join(", ")}\n` +
    `     → MCP は Copilot Studio のツールとして接続してください。Code App は Copilot Studio と Dataverse のみを使い、` +
    `"npx pa app remove data-source --connector <shared_xxx> --force --non-interactive" で直接接続を削除してください。`
  );
}

// 3. config.ts のアプリ名がデフォルトのままでないか
const configTs = path.join(root, "src", "config.ts");
if (fs.existsSync(configTs)) {
  const content = fs.readFileSync(configTs, "utf-8");
  if (content.includes('"Code Apps"') && !content.includes("VITE_CODEAPPS_APP_NAME")) {
    // env で上書きされるので OK — ただし .env にも設定されていなければ警告
    const envContent = fs.existsSync(envPath) ? fs.readFileSync(envPath, "utf-8") : "";
    if (!envContent.includes("VITE_CODEAPPS_APP_NAME=") || envContent.match(/VITE_CODEAPPS_APP_NAME=\{/)) {
      errors.push("アプリ名がデフォルト (Code Apps) のままです。.env の VITE_CODEAPPS_APP_NAME を設定してください。");
    }
  }
}

// 4. ナビ ↔ ルーター整合性チェック（テンプレート残骸防止）
const routerPath = path.join(root, "src", "router.tsx");
if (fs.existsSync(configTs) && fs.existsSync(routerPath)) {
  const configContent = fs.readFileSync(configTs, "utf-8");
  const routerContent = fs.readFileSync(routerPath, "utf-8");

  // 4a. template: true が残っていないか
  const templateMatches = configContent.match(/template:\s*true/g);
  if (templateMatches) {
    errors.push(
      `config.ts に template: true のデモメニューが ${templateMatches.length} 件残っています。\n` +
      `     → テーマに無関係なナビは削除するか、template フラグを外してください。`
    );
  }

  // 4b. config.ts からナビパスを抽出: path: "xxx"
  const navPaths = [...configContent.matchAll(/path:\s*["']([^"']+)["']/g)].map(m => norm(m[1]));

  // router.tsx からルートパスを抽出: path: "xxx"（コメント行を除外）
  const routerLines = routerContent.split("\n").filter(l => !l.trim().startsWith("//"));
  const routePaths = [...routerLines.join("\n").matchAll(/path:\s*["']([^"']+)["']/g)].map(m => norm(m[1]));

  // ナビにあるがルーターに無いパス → 孤立メニュー
  const orphanedNav = navPaths.filter(p => !routePaths.includes(p));
  if (orphanedNav.length > 0) {
    errors.push(
      `ナビゲーション (config.ts) にルートが存在しないパスがあります: ${orphanedNav.join(", ")}\n` +
      `     → router.tsx にルートを追加するか、config.ts からナビを削除してください。`
    );
  }

  // ルーターにあるがナビに無いパス → 隠しページ（warning のみ）
  // 親パスがナビにある詳細ルート（opportunities/:id 等）と新規登録ルート（opportunities/new）は一覧から到達できるため除外する
  const parentOf = (p) => (p.includes("/:") ? p.split("/:")[0] : p.endsWith("/new") ? p.slice(0, -"/new".length) : "")
  const isDetailOfNav = (p) => { const parent = parentOf(p); return Boolean(parent) && navPaths.includes(parent) };
  const hiddenRoutes = routePaths.filter(p => !navPaths.includes(p) && !isDetailOfNav(p) && p !== "*" && p !== "");
  if (hiddenRoutes.length > 0) {
    console.warn(`⚠ ルーター (router.tsx) にナビから到達できないページがあります: ${hiddenRoutes.join(", ")}`);
    console.warn(`  → 意図的な隠しページでなければ config.ts にナビを追加してください。`);
  }
}

// 5. モック実行基盤が開発限定の動的 import になっているか
const srcPath = path.join(root, "src");
if (fs.existsSync(srcPath)) {
  const pending = [srcPath];

  while (pending.length > 0) {
    const currentPath = pending.pop();
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        pending.push(entryPath);
        continue;
      }
      if (!entry.isFile() || !/\.[cm]?[jt]sx?$/.test(entry.name)) continue;

      const content = fs.readFileSync(entryPath, "utf-8");
      if (!content.includes("createMockDataExecutor") && !content.includes("setDataOperationExecutor")) continue;

      const hasDevelopmentGuards = content.includes("import.meta.env.DEV") && content.includes("VITE_USE_MOCK");
      const hasDynamicImports = /import\(\s*["']@microsoft\/power-apps\/data\/executors["']\s*\)/.test(content)
        && /import\(\s*["']@microsoft\/power-apps\/internal\/data["']\s*\)/.test(content);
      if (!hasDevelopmentGuards || !hasDynamicImports) {
        errors.push(
          `${path.relative(root, entryPath)} のモックデータ実行基盤が開発限定の動的 import になっていません。\n` +
          `     → import.meta.env.DEV && VITE_USE_MOCK === "1" で制限し、SDK の 2 モジュールを動的 import してください。`
        );
      }
    }
  }
}

// 6. 本番成果物にモック実行基盤が混入していないか
const distPath = path.join(root, "dist");
if (fs.existsSync(distPath)) {
  const mockMarkers = ["createMockDataExecutor", "setDataOperationExecutor", "@microsoft/power-apps/data/executors"];
  const pending = [distPath];

  while (pending.length > 0) {
    const currentPath = pending.pop();
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        pending.push(entryPath);
        continue;
      }
      if (!entry.isFile() || entry.name.endsWith(".map")) continue;

      const content = fs.readFileSync(entryPath, "utf-8");
      if (mockMarkers.some(marker => content.includes(marker))) {
        errors.push(
          `本番成果物 ${path.relative(root, entryPath)} にモックデータ実行基盤が含まれています。\n` +
          `     → import.meta.env.DEV && VITE_USE_MOCK === "1" の動的 import に限定してください。`
        );
      }
    }
  }
}

// 7. レイアウト崩れ（横スクロール）を招く書き方が無いか
if (fs.existsSync(srcPath)) {
  const layoutWarnings = [];
  const pending = [srcPath];

  while (pending.length > 0) {
    const currentPath = pending.pop();
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        pending.push(entryPath);
        continue;
      }
      if (!entry.isFile() || !entry.name.endsWith(".tsx")) continue;

      const content = fs.readFileSync(entryPath, "utf-8");
      const rel = path.relative(root, entryPath);
      const lines = content.split("\n");

      lines.forEach((line, i) => {
        const at = `${rel}:${i + 1}`;

        // 7a. grid-cols に素の 1fr（min-content 以下に縮まないため長文で溢れる）
        const cols = line.match(/grid-cols-\[[^\]]*\]/g) ?? [];
        for (const col of cols) {
          if (/(^|[[_])\d*fr/.test(col.replace(/minmax\([^)]*\)/g, ""))) {
            layoutWarnings.push(`${at} ${col} に素の fr があります → minmax(0,1fr) にしてください。`);
          }
        }

        // 7b. 明示トラックのグリッド直下の子要素に min-w-0 が無い（トラックを突き破って横スクロールになる）
        if (cols.length > 0) {
          const child = lines[i + 1] ?? "";
          const isElement = /^\s*<[A-Za-z]/.test(child);
          const hasSizing = /min-w-0|w-\d|w-\[/.test(child);
          if (isElement && !hasSizing) {
            layoutWarnings.push(`${at} のグリッド直下の子要素に min-w-0 がありません。`);
          }
        }

        // 7c. ScrollArea と truncate の併用（Viewport が横に膨らみ省略が効かない）
        if (line.includes("<ScrollArea") && /truncate|line-clamp/.test(content)) {
          layoutWarnings.push(`${at} ScrollArea と truncate/line-clamp が同居しています → div + overflow-y-auto overflow-x-hidden に置き換えてください。`);
        }
      });

      // 7d. Badge に動的な値を複数連結して表示している（長文でカードからはみ出す）
      for (const bm of content.matchAll(/<Badge\b([^>]*)>([\s\S]*?)<\/Badge>/g)) {
        const [, attrs, inner] = bm;
        const exprCount = (inner.match(/\{[^}]*\}/g) ?? []).length;
        if (exprCount < 2) continue;
        if (/max-w-full|truncate|break-words|whitespace-normal|line-clamp/.test(attrs)) continue;
        const atBadge = `${rel}:${content.slice(0, bm.index).split("\n").length}`;
        layoutWarnings.push(`${atBadge} <Badge> に動的な値が複数連結されていますが折り返し指定 (max-w-full/break-words 等) がありません → 長い文字列でカードからはみ出します。`);
      }
    }
  }

  if (layoutWarnings.length > 0) {
    console.warn(`⚠ レスポンシブが崩れる可能性のある箇所が ${layoutWarnings.length} 件あります:`);
    for (const w of layoutWarnings.slice(0, 20)) console.warn(`  ${w}`);
    if (layoutWarnings.length > 20) console.warn(`  ... 他 ${layoutWarnings.length - 20} 件`);
    console.warn("  → references/design-pattern.md「レスポンシブファースト設計原則」を参照。");
  }
}

// 8. 表示名が 3 箇所で食い違っていないか（改名時の取り残し）
if (fs.existsSync(envPath) && fs.existsSync(configPath)) {
  const envContent = fs.readFileSync(envPath, "utf-8");
  const readEnv = (key) => envContent.match(new RegExp(`^${key}=(.+)$`, "m"))?.[1].trim();
  const appName = readEnv("VITE_CODEAPPS_APP_NAME");
  const docTitle = readEnv("VITE_CODEAPPS_DOCUMENT_TITLE");
  let displayName;
  try {
    displayName = JSON.parse(fs.readFileSync(configPath, "utf-8")).appDisplayName;
  } catch {
    displayName = undefined;
  }

  const names = [appName, docTitle, displayName].filter(Boolean);
  if (names.length > 1 && new Set(names).size > 1) {
    console.warn("⚠ アプリ表示名が箇所によって違います:");
    console.warn(`  .env VITE_CODEAPPS_APP_NAME       : ${appName ?? "(未設定)"}`);
    console.warn(`  .env VITE_CODEAPPS_DOCUMENT_TITLE : ${docTitle ?? "(未設定)"}`);
    console.warn(`  power.config.json appDisplayName  : ${displayName ?? "(未設定)"}`);
    console.warn("  → 意図的な使い分けでなければ揃えてください（改名時の直し忘れ）。");
  }
}

// 9. 遷移リンクのクエリを受け取る画面が無い（KPI カードを押しても何も起きない事故）
if (fs.existsSync(srcPath)) {
  const linked = new Map(); // key -> 最初に見つけた場所
  const read = new Set();
  const pending = [srcPath];

  while (pending.length > 0) {
    const currentPath = pending.pop();
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        pending.push(entryPath);
        continue;
      }
      if (!entry.isFile() || !/\.tsx?$/.test(entry.name)) continue;

      const content = fs.readFileSync(entryPath, "utf-8");
      const rel = path.relative(root, entryPath);

      for (const m of content.matchAll(/\.get\(\s*["']([\w-]+)["']/g)) read.add(m[1]);
      for (const m of content.matchAll(/(?:to=|navigate\()\s*["'`]\/[^"'`?]*\?([^"'`]+)["'`]/g)) {
        const line = content.slice(0, m.index).split("\n").length;
        for (const pair of m[1].split("&")) {
          const key = pair.split("=")[0].trim();
          if (key && !linked.has(key)) linked.set(key, `${rel}:${line}`);
        }
      }
    }
  }

  const orphans = [...linked].filter(([key]) => !read.has(key));
  if (orphans.length > 0) {
    console.warn(`⚠ 遷移先で読まれていないクエリパラメータが ${orphans.length} 件あります:`);
    for (const [key, at] of orphans) console.warn(`  ${at} ?${key}=... を useSearchParams で受け取る画面がありません。`);
    console.warn("  → 押しても何も起きないボタンになります。遷移先でタブ/フィルターに反映してください。");
  }
}

// 10. Dataverse ルックアップ列を _value 注釈なしで $filter に使っている（400 エラーが空リストとして握りつぶされる）
if (fs.existsSync(srcPath)) {
  const lookupFilterErrors = [];
  const pending = [srcPath];

  while (pending.length > 0) {
    const currentPath = pending.pop();
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name);
      if (entry.isDirectory()) {
        pending.push(entryPath);
        continue;
      }
      if (!entry.isFile() || !/\.tsx?$/.test(entry.name)) continue;

      const content = fs.readFileSync(entryPath, "utf-8");
      const rel = path.relative(root, entryPath);

      for (const fm of content.matchAll(/filter:\s*`([^`]*)`/g)) {
        const filterExpr = fm[1];
        for (const lm of filterExpr.matchAll(/\$\{([\w.]*[Ii]d)\}\s+eq\s+/g)) {
          const expr = lm[1];
          // 既に _value 注釈済み、または LOOKUP_VALUE 経由（正しい書き方）ならスキップ
          if (/_value$/i.test(expr) || expr.startsWith("_") || /LOOKUP_VALUE/i.test(expr)) continue;
          const line = content.slice(0, fm.index).split("\n").length;
          lookupFilterErrors.push(
            `${rel}:${line} ルックアップ列 (${expr}) を _value 注釈なしで $filter に使っています → ` +
            `LOOKUP_VALUE 相当（_${expr.replace(/^.*\./, "")}_value）を使ってください。`
          );
        }
      }
    }
  }

  if (lookupFilterErrors.length > 0) {
    errors.push(
      `Dataverse ルックアップ列の $filter 構文が誤っています（${lookupFilterErrors.length} 件）。` +
      `この形式は 400 エラーになり、UI 側では「データ0件」として握りつぶされるため気づきにくいです:\n` +
      lookupFilterErrors.map((e) => `      - ${e}`).join("\n")
    );
  }
}

// 11. package.json のデプロイコマンドが、インストール済み CLI の bin 名と一致しているか
//     @microsoft/power-apps-cli は v1.0.0 で bin が power-apps → pa にリネームされ、
//     コマンドも group 化された (init → app init / push → app push)。
//     旧名のままだと npm error "could not determine executable to run" になり、
//     原因がテンプレート側にあることに気づきにくいので恆久チェックする。
const pkgPath = path.join(root, "package.json");
const cliPkgPath = path.join(root, "node_modules", "@microsoft", "power-apps-cli", "package.json");
if (fs.existsSync(pkgPath) && fs.existsSync(cliPkgPath)) {
  let scripts = {};
  let binNames = [];
  try {
    scripts = JSON.parse(fs.readFileSync(pkgPath, "utf-8")).scripts ?? {};
    const bin = JSON.parse(fs.readFileSync(cliPkgPath, "utf-8")).bin ?? {};
    binNames = typeof bin === "string" ? ["power-apps-cli"] : Object.keys(bin);
  } catch {
    binNames = [];
  }

  if (binNames.length > 0) {
    // CLI が提供していない実行ファイル名を npm script が呼んでいないか
    for (const [name, body] of Object.entries(scripts)) {
      for (const m of String(body).matchAll(/npx\s+(?:-y\s+)?([\w@/.-]+)/g)) {
        const invoked = m[1];
        if (!/^power-apps$|^pa$|power-apps-cli/.test(invoked)) continue;
        if (invoked.includes("/")) continue; // npx @microsoft/power-apps-cli 形式は常に有効
        if (binNames.includes(invoked)) continue;
        errors.push(
          `package.json の scripts.${name} が "npx ${invoked}" を呼んでいますが、` +
          `インストール済みの @microsoft/power-apps-cli が提供する実行ファイルは ${binNames.join(" / ")} です。\n` +
          `     → "npx ${binNames[0]} app push" のように bin 名とサブコマンド group を修正してください。`
        );
      }
    }

    // 新 CLI では push / init が group 配下 (app push / app init) に移動している
    if (binNames.includes("pa")) {
      for (const [name, body] of Object.entries(scripts)) {
        const text = String(body);
        for (const sub of ["push", "init", "share", "run"]) {
          if (new RegExp(`npx\\s+pa\\s+${sub}\\b`).test(text)) {
            errors.push(
              `package.json の scripts.${name} の "pa ${sub}" は group 名が抜けています。` +
              `→ "pa app ${sub}" に修正してください。`
            );
          }
        }
      }
    }
  }
}

// 12. npx pa はローカルに pa が無いと npm 上の無関係なパッケージ "pa" を取得して実行する
if (fs.existsSync(pkgPath)) {
  let scripts = {};
  try {
    scripts = JSON.parse(fs.readFileSync(pkgPath, "utf-8")).scripts ?? {};
  } catch {
    scripts = {};
  }
  const localPa = fs.existsSync(path.join(root, "node_modules", ".bin", process.platform === "win32" ? "pa.cmd" : "pa"));
  for (const [name, body] of Object.entries(scripts)) {
    if (/\bnpx\s+(?:-y\s+|--yes\s+)?pa\b/.test(String(body)) && !localPa) {
      errors.push(
        `package.json の scripts.${name} が "npx pa" を呼びますが、ローカルに pa がありません（npm 上の別パッケージ "pa" が実行されます）。\n` +
        `     → npm install -D @microsoft/power-apps-cli@latest を実行し、scripts では "pa app push" を直接呼んでください。`
      );
    }
  }
}

// 13. Code Apps の既定 CSP で黙って動かない書き方（fetch / three.js の FileLoader 系 / Worker / blob: URL）
//     既定 CSP は connect-src 'none'。エラー画面にはならず、コンソールに CSP 違反が出てデータが来ないだけになる。
//     環境に CSP を追加した場合は .env の CODE_APP_CSP_ALLOW（ルール ID か directive 名）で検出から外す
{
  const envForCsp = fs.existsSync(envPath) ? fs.readFileSync(envPath, "utf-8") : ""
  const hazards = findCspHazards(root, { allow: cspAllowFromEnv(envForCsp) })
  if (hazards.length > 0) {
    errors.push(
      `Code Apps の既定 CSP でブロックされる書き方が ${hazards.length} 件あります（エラーにならず動かないだけになる）:\n` +
      hazards.slice(0, 10).map(h => `     ${h.file}:${h.line} [${h.directive}] ${h.text}\n       → ${h.hint}`).join("\n") +
      `\n     → 環境に CSP を追加した場合は .env に CODE_APP_CSP_ALLOW=${[...new Set(hazards.map(h => h.directive))].join(",")} を書く（references/csp.md）`
    )
  }
}

// 14. 3D 表示の残骸・不安定な書き方（13 の CSP 検出を補う）
//     - 本番成果物に drei の HDR 取得先が残っている = <Environment preset> が使われている（CSP で失敗するとアプリ全体が落ちる。troubleshooting #77）
//     - drei の <Html> はラベルごとに別の React root を作り、再描画で "synchronously unmount a root" を出す（警告。troubleshooting #78）
{
  const htmlWarnings = []
  const pending = fs.existsSync(srcPath) ? [srcPath] : []
  while (pending.length > 0) {
    const currentPath = pending.pop()
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name)
      if (entry.isDirectory()) {
        if (entry.name !== "generated") pending.push(entryPath)
        continue
      }
      if (!entry.isFile() || !/\.[jt]sx$/.test(entry.name)) continue
      const content = fs.readFileSync(entryPath, "utf-8")
      if (/<Html\b/.test(content) && /from\s+["']@react-three\/drei["']/.test(content)) htmlWarnings.push(path.relative(root, entryPath))
    }
  }
  if (htmlWarnings.length > 0) {
    console.warn(`\n⚠ drei の <Html> を使っている箇所が ${htmlWarnings.length} 件あります → ラベルは Canvas の外の DOM に置き、useFrame で座標を投影してください（troubleshooting #78）:`)
    for (const file of htmlWarnings) console.warn(`  ${file}`)
  }
  const distFiles = fs.existsSync(distPath) ? [distPath] : []
  while (distFiles.length > 0) {
    const currentPath = distFiles.pop()
    for (const entry of fs.readdirSync(currentPath, { withFileTypes: true })) {
      const entryPath = path.join(currentPath, entry.name)
      if (entry.isDirectory()) { distFiles.push(entryPath); continue }
      if (entry.isFile() && entry.name.endsWith(".js") && fs.readFileSync(entryPath, "utf-8").includes("pmndrs/drei-assets")) {
        errors.push(`本番成果物 ${path.relative(root, entryPath)} に drei の HDR 取得先（pmndrs/drei-assets）が含まれています → <Environment preset> を外してください（troubleshooting #77）。`)
      }
    }
  }
}

// 15. JSON を返さないコネクタ操作（text/html 等）に状態コードの応答情報がある
//     SDK は responseInfo["200"] があると（type "void" でも）本文を JSON.parse し、必ず InvalidResponse で失敗する。
//     画面でだけ全件失敗し、コネクタを直接呼ぶ確認では見えない。応答は "default" だけで宣言する
{
  const schemasDir = path.join(root, ".power", "schemas");
  const infoPath = path.join(schemasDir, "appschemas", "dataSourcesInfo.ts");
  if (fs.existsSync(schemasDir) && fs.existsSync(infoPath)) {
    const infoText = fs.readFileSync(infoPath, "utf-8");
    for (const dir of fs.readdirSync(schemasDir, { withFileTypes: true })) {
      if (!dir.isDirectory() || dir.name === "appschemas") continue;
      for (const file of fs.readdirSync(path.join(schemasDir, dir.name)).filter((f) => f.endsWith(".Schema.json"))) {
        let swagger;
        try {
          swagger = JSON.parse(fs.readFileSync(path.join(schemasDir, dir.name, file), "utf-8").replace(/^\uFEFF/, ""))?.properties?.swagger;
        } catch {
          continue;
        }
        if (!swagger?.paths) continue;
        for (const ops of Object.values(swagger.paths)) {
          for (const op of Object.values(ops ?? {})) {
            if (!op?.operationId) continue;
            const types = op.produces ?? swagger.produces ?? [];
            // SDK が専用に扱う種類（JSON・画像・ファイル・Dataverse の一括）は対象外。text/html などだけが JSON.parse の分岐に入る
            if (!types.length || types.some((t) => /json|^image\/|octet-stream|^multipart\//.test(t))) continue;
            const coded = Object.keys(op.responses ?? {}).filter((s) => s !== "default");
            // dataSourcesInfo の生成結果でも確かめる（操作のブロックの中に "responseInfo": { "200": … があるか）
            const at = infoText.indexOf(`"${op.operationId}": {`);
            // アプリのデータソースとして生成されていない操作は呼ばれない
            if (at < 0) continue;
            const end = at < 0 ? -1 : infoText.indexOf("\n      }", at);
            const block = at < 0 ? "" : infoText.slice(at, end < 0 ? undefined : end);
            const generated = block.match(/"responseInfo"\s*:\s*\{\s*"(\d{3})"/)?.[1];
            if (coded.length || generated) {
              errors.push(
                `コネクタ ${dir.name} の操作 ${op.operationId} は ${types.join(", ")} を返すのに、応答が状態コード（${coded.join(", ") || generated}）で宣言されています。` +
                  `Code Apps の SDK が本文を JSON として読み、画面では必ず失敗します。swagger の応答を "default" だけにして、データソースを追加し直してください。`
              );
            }
          }
        }
      }
    }
  }
}

// 結果出力
if (errors.length > 0) {
  console.error("\n❌ デプロイ前チェック失敗:\n");
  for (const e of errors) {
    console.error(`  • ${e}`);
  }
  console.error("\nテンプレートをそのままデプロイすることはできません。");
  console.error("テーマ固有のカスタマイズを行ってからデプロイしてください。\n");
  process.exit(1);
} else {
  console.log("✅ デプロイ前チェック OK");
}
