"""Self-contained interactive graph of observable Work IQ conversation evidence."""

from __future__ import annotations

import json
import re
from collections import Counter

from .work_identity_visualization import Snapshot


_LABEL_LIMIT = 22
_URL = re.compile(r"https?://[^\s<>「」『』。，！？]+", re.I)
_NON_LABELS = frozenset({
    "お疲れさまです", "お疲れ様です", "こんにちは", "ありがとうございます", "承知しました",
    "了解しました", "確認しました", "確認", "回答", "補足", "日報", "thanks", "thank you", "ok",
})


def _knowledge_label(excerpt: str, categories: tuple[str, ...]) -> str:
    for fragment in re.split(r"[。！？!?：:;\r\n]|\.(?=\s|$)", _URL.sub("。", excerpt)):
        text = re.sub(r"^(?:(?:\d+[.)、]|[#>*•-]+)\s*)+", "", fragment.strip())
        text = re.sub(r"^[^\s、,]{1,24}さん[、,]\s*", "", text)
        phrase = re.split(r"について|を|[、,]", text, maxsplit=1)[0].strip(" \t　「」『』\"`-*_#")
        if phrase.casefold() in _NON_LABELS or not any(char.isalpha() for char in phrase):
            continue
        return phrase if len(phrase) <= _LABEL_LIMIT else phrase[:_LABEL_LIMIT - 1].rstrip() + "…"
    return categories[0] if categories else "発言"


def render_knowledge_html(snapshot: Snapshot, *, team: bool) -> bytes:
    references, person_refs, _ = snapshot.citations()
    people = [
        {"id": identifier, "name": person.name, "count": sum(o.author == identifier for o in snapshot.observations)}
        for identifier, person in snapshot.people.items()
        if identifier in person_refs and (not team or identifier in snapshot.team_ids)
    ]
    eligible = {person["id"] for person in people}
    manager_id = snapshot.team_manager_id if team and snapshot.team_manager and snapshot.team_manager_id in snapshot.team_ids else ""
    if manager_id and manager_id not in eligible:
        people.append({"id": manager_id, "name": snapshot.team_manager, "count": 0})
    topics = Counter(topic for item in snapshot.observations if item.author in eligible for topic in item.topics)
    work_items = [
        item for item in snapshot.observations
        if item.author in eligible and item.excerpt and (item.topics or item.practices)
    ]
    displayed = work_items[:40]
    for item in displayed:
        if item not in references:
            references.append(item)
    links = []
    for person in people:
        for topic in topics:
            matches = [
                i for i, item in enumerate(references, 1)
                if item.author == person["id"] and topic in item.topics
            ]
            if matches:
                links.append({"person": person["id"], "topic": topic, "references": matches})
    data = {
        "title": f"{snapshot.team_manager} さんのチーム・ナレッジグラフ" if team else "仕事のナレッジグラフ",
        "people": people,
        "topics": [{"name": topic, "count": count} for topic, count in topics.most_common()],
        "links": links,
        "manager": manager_id,
        "reports": [
            person["id"] for person in people
            if manager_id and person["id"] != manager_id and person["id"] in snapshot.team_ids
        ],
        "statements": [
            {"person": item.author, "reference": references.index(item) + 1,
             "topics": list(item.topics), "date": item.date.isoformat()}
            for item in displayed
        ],
        "references": [
            {"number": index, "url": item.link, "excerpt": item.excerpt,
             "label": _knowledge_label(item.excerpt, item.topics + item.practices)}
            for index, item in enumerate(references, 1)
        ],
        "scope": f"{snapshot.start:%Y/%m/%d} – {snapshot.end:%Y/%m/%d} / {snapshot.reviewed_sources} チャット / {len(snapshot.observations)} 発言",
        "gaps": " / ".join(f"{key} {count}" for key, count in sorted(snapshot.incomplete.items())) or "確認済みの範囲",
        "omittedStatements": max(0, len(work_items) - len(displayed)),
    }
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    encoded = encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return _DOCUMENT.replace("__GRAPH_DATA__", encoded).encode("utf-8")


_DOCUMENT = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<script>
  (() => {
    const param = new URLSearchParams(window.location.search).get("scoutTheme");
    const theme =
      param || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.setAttribute("data-theme", theme);
  })();
</script>
<style>
:root {
  color-scheme: light;
  --cp-bg: #f7f4ef;
  --cp-bg-elevated: #fcfbf8;
  --cp-surface: #ffffff;
  --cp-surface-soft: #f5f5f5;
  --cp-border: #dedede;
  --cp-border-strong: #919191;
  --cp-text: #242424;
  --cp-text-muted: #5c5c5c;
  --cp-text-soft: #6f6f6f;
  --cp-accent: #b11f4b;
  --cp-accent-hover: #9a1a41;
  --cp-accent-soft: rgba(177, 31, 75, 0.08);
  --cp-accent-fg: #ffffff;
  --cp-success: #16a34a;
  --cp-danger: #dc2626;
  --cp-warning: #f59e0b;
  --cp-link: #0078d4;
  --cp-shadow: 0 18px 48px rgba(0, 0, 0, 0.12);
  --cp-overlay: rgba(255, 255, 255, 0.8);
  --cp-panel: rgba(255, 255, 255, 0.86);
  --cp-panel-strong: rgba(255, 255, 255, 0.96);
  --cp-sheen: rgba(255, 255, 255, 0.55);
  --cp-highlight: rgba(177, 31, 75, 0.12);
}
html[data-theme="dark"] {
  color-scheme: dark;
  --cp-bg: #3d3b3a;
  --cp-bg-elevated: #343231;
  --cp-surface: #292929;
  --cp-surface-soft: #2e2e2e;
  --cp-border: #474747;
  --cp-border-strong: #5f5f5f;
  --cp-text: #dedede;
  --cp-text-muted: #919191;
  --cp-text-soft: #b0b0b0;
  --cp-accent: #fd8ea1;
  --cp-accent-hover: #fb7b91;
  --cp-accent-soft: rgba(253, 142, 161, 0.14);
  --cp-accent-fg: #1a1a1a;
  --cp-success: #4ade80;
  --cp-danger: #f87171;
  --cp-warning: #fbbf24;
  --cp-link: #4da6ff;
  --cp-shadow: 0 18px 48px rgba(0, 0, 0, 0.32);
  --cp-overlay: rgba(41, 41, 41, 0.88);
  --cp-panel: rgba(41, 41, 41, 0.72);
  --cp-panel-strong: rgba(41, 41, 41, 0.96);
  --cp-sheen: rgba(255, 255, 255, 0.04);
  --cp-highlight: rgba(253, 142, 161, 0.12);
}
* { box-sizing: border-box; }
body {
  --cp-graph-bg: color-mix(in srgb, var(--cp-bg-elevated) 90%, var(--cp-link));
  --cp-graph-soft: color-mix(in srgb, var(--cp-surface) 93%, var(--cp-link));
  --cp-graph-active: color-mix(in srgb, var(--cp-surface) 76%, var(--cp-link));
  --cp-graph-border: color-mix(in srgb, var(--cp-border) 85%, var(--cp-link));
  --cp-graph-line: color-mix(in srgb, var(--cp-border-strong) 66%, var(--cp-link));
  --cp-graph-ink: color-mix(in srgb, var(--cp-text) 80%, var(--cp-link));
  margin: 0; background: var(--cp-graph-bg); color: var(--cp-text);
  font-family: "Segoe UI", Aptos, Calibri, -apple-system, BlinkMacSystemFont, sans-serif;
}
header { padding: 16px 24px 12px; background: var(--cp-surface); border-top: 3px solid var(--cp-link); border-bottom: 1px solid var(--cp-graph-border); }
h1 { margin: 4px 0; font-size: clamp(22px, 2.2vw, 30px); color: var(--cp-graph-ink); }
.eyebrow { color: var(--cp-link); font-size: 12px; font-weight: 700; letter-spacing: .08em; }
.muted { color: var(--cp-text-muted); line-height: 1.55; font-size: 13px; }
.metrics { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.metric { min-width: 110px; background: var(--cp-graph-soft); border: 1px solid var(--cp-graph-border); border-radius: .625rem; padding: 8px 12px; font-size: 12px; color: var(--cp-text-muted); }
.metric strong { display: block; color: var(--cp-link); font-size: 20px; }
.layout { display: grid; grid-template-columns: 240px minmax(0, 1fr) 330px; min-height: 620px; height: calc(100vh - 160px); }
aside { background: var(--cp-surface); padding: 20px; overflow: auto; }
.left { border-right: 1px solid var(--cp-graph-border); }
.right { border-left: 1px solid var(--cp-graph-border); }
h2 { font-size: 15px; margin: 20px 0 10px; }
input[type=search], button { font: inherit; border: 1px solid var(--cp-graph-line); border-radius: .625rem; padding: 9px 10px; background: var(--cp-graph-soft); color: var(--cp-text); }
input[type=search] { width: 100%; }
button { cursor: pointer; }
button:hover { border-color: var(--cp-link); }
button:focus-visible, input:focus-visible { outline: 2px solid var(--cp-link); outline-offset: 2px; }
label.filter { display: flex; align-items: center; gap: 8px; padding: 6px 0; font-size: 13px; }
input[type=checkbox] { accent-color: var(--cp-link); }
.legend { display: inline-block; width: 12px; height: 12px; border: 2px solid var(--cp-link); border-radius: 50%; background: var(--cp-link); }
.legend.topic { transform: rotate(45deg); border-radius: 2px; background: var(--cp-graph-active); }
.legend.statement { border-radius: 2px; border-color: var(--cp-graph-line); background: var(--cp-graph-soft); }
.canvas { overflow: hidden; position: relative; background: var(--cp-graph-bg); min-height: 500px; }
svg { width: 100%; height: 100%; display: block; touch-action: none; }
svg line { stroke: var(--cp-graph-line); stroke-width: 1.5; }
svg line.directory { stroke: var(--cp-link); stroke-dasharray: 6 5; }
svg .node { cursor: grab; }
svg .node:focus { outline: none; }
svg .node:focus > :is(circle, rect, polygon),
svg .node[aria-current=true] > :is(circle, rect, polygon) { stroke: var(--cp-graph-ink); stroke-width: 4; }
svg circle { fill: var(--cp-link); stroke: var(--cp-link); stroke-width: 2; }
svg polygon { fill: var(--cp-graph-active); stroke: var(--cp-link); stroke-width: 2; }
svg rect { fill: var(--cp-graph-soft); stroke: var(--cp-graph-line); stroke-width: 2; }
svg text { fill: var(--cp-graph-ink); font-size: 15px; pointer-events: none; paint-order: stroke; stroke: var(--cp-graph-bg); stroke-width: 4px; stroke-linejoin: round; }
svg .person text { font-weight: 700; }
.card { background: var(--cp-graph-soft); border: 1px solid var(--cp-graph-border); border-radius: 16px; padding: 16px; overflow-wrap: anywhere; }
.tag { display: inline-block; padding: 4px 8px; border-radius: .625rem; background: var(--cp-graph-active); color: var(--cp-graph-ink); font-size: 12px; font-weight: 700; }
.relation { border-top: 1px solid var(--cp-border); padding: 12px 0; }
a { color: var(--cp-link); overflow-wrap: anywhere; }
li { margin: 12px 0; }
#evidence li + li { border-top: 1px dashed var(--cp-graph-border); padding-top: 8px; }
.toolbar { position: absolute; right: 12px; bottom: 12px; display: flex; gap: 6px; }
.questions { display: grid; gap: 6px; }
.questions button { text-align: start; }
.questions button[aria-pressed=true] { background: var(--cp-graph-active); border-color: var(--cp-link); }
.empty { position: absolute; inset: 20px auto auto 20px; }
@media (max-width: 900px) { .layout { grid-template-columns: 1fr; height: auto; } .left, .right { border: 0; } .canvas { height: 620px; } }
</style></head>
<body><header><div class="eyebrow">WORK IQ / KNOWLEDGE</div><h1 id="title"></h1>
<div class="muted" id="scope"></div><div class="metrics" id="metrics"></div></header>
<div class="layout"><aside class="left"><h2>検索</h2><label for="search" class="muted">人物・話題・発言</label>
<input id="search" type="search" placeholder="キーワードを入力">
<h2>表示するノード</h2><div id="filters"></div><button id="reset" type="button">全体表示に戻す</button>
<h2>問いから探す</h2><div class="questions" id="questions"></div>
<p class="muted">発言ノードは内容のキーワードで表示します。ノードを選ぶと関連する発言と元の根拠を確認できます。ドラッグで移動、ホイールまたはボタンで拡大縮小できます。</p>
<h2>調査範囲</h2><p class="muted" id="limits"></p><p class="muted" id="omitted"></p></aside>
<main class="canvas" aria-label="人物と話題のナレッジグラフ"><svg id="graph" role="group" aria-label="人物・話題・発言の関係"></svg>
<p id="empty" class="muted empty" role="status" hidden>条件に合う根拠はありません。検索や表示条件を変更してください。</p>
<div class="toolbar"><button id="zoom-in" type="button" aria-label="拡大">＋</button><button id="zoom-out" type="button" aria-label="縮小">−</button></div></main>
<aside class="right" aria-live="polite"><div class="card"><span class="tag" id="detail-type">詳細</span>
<h2 id="detail-title">ノードを選択</h2><p class="muted" id="detail">人物・話題・発言を選ぶと関連情報を確認できます。</p></div>
<h2>つながりと根拠</h2><ul id="evidence"></ul>
<p class="muted">点線は組織情報で確認した直属関係、その他の線は発言や語句の一致です。協業の強さや関係の意味は示しません。発言の閲覧には元の権限が必要です。</p></aside></div>
<script id="graph-data" type="application/json">__GRAPH_DATA__</script>
<script>
(() => {
  const data = JSON.parse(document.getElementById("graph-data").textContent);
  const svg = document.getElementById("graph"), ns = "http://www.w3.org/2000/svg";
  const search = document.getElementById("search"), evidence = document.getElementById("evidence");
  document.getElementById("title").textContent = data.title;
  document.getElementById("scope").textContent = data.scope;
  document.getElementById("limits").textContent = "取得上の制約: " + data.gaps;
  document.getElementById("omitted").textContent = data.omittedStatements ? "表示上限により発言 " + data.omittedStatements + " 件を省略しています。" : "";
  const metrics = [["人物", data.people.length], ["話題", data.topics.length],
    ["根拠となる発言", data.statements.length], ["人物と話題の一致", data.links.length]];
  for (const [label, count] of metrics) {
    const box = document.createElement("div"), value = document.createElement("strong");
    box.className = "metric"; value.textContent = String(count);
    box.append(value, document.createTextNode(label)); document.getElementById("metrics").appendChild(box);
  }
  const names = {person: "人物", topic: "話題", statement: "発言"};
  const active = new Set(Object.keys(names)), positions = new Map(), checkboxes = [];
  for (const [kind, label] of Object.entries(names)) {
    const row = document.createElement("label"), checkbox = document.createElement("input"), dot = document.createElement("span");
    row.className = "filter"; checkbox.type = "checkbox"; checkbox.checked = true;
    checkboxes.push([kind, checkbox]);
    dot.className = "legend " + kind;
    checkbox.addEventListener("change", () => { checkbox.checked ? active.add(kind) : active.delete(kind); draw(); });
    row.append(checkbox, dot, document.createTextNode(label)); document.getElementById("filters").appendChild(row);
  }
  const refs = new Map(data.references.map(ref => [ref.number, ref]));
  const nodes = [
    ...data.people.map(person => ({id: "p:" + person.id, kind: "person", name: person.name, value: person})),
    ...data.topics.map(topic => ({id: "t:" + topic.name, kind: "topic", name: topic.name, value: topic})),
    ...data.statements.map(statement => {
      const ref = refs.get(statement.reference);
      return {id: "s:" + statement.reference, kind: "statement",
        name: ref?.label || "発言", excerpt: ref?.excerpt || "", value: statement};
    })
  ];
  const edges = [
    ...data.reports.map(person => ({from: "p:" + data.manager, to: "p:" + person, refs: [], directory: true})),
    ...data.links.map(link => ({from: "p:" + link.person, to: "t:" + link.topic, refs: link.references})),
    ...data.statements.flatMap(statement => [
      {from: "p:" + statement.person, to: "s:" + statement.reference, refs: [statement.reference]},
      ...statement.topics.map(topic => ({from: "s:" + statement.reference, to: "t:" + topic, refs: [statement.reference]}))
    ])
  ];
  const questions = [
    ["team", "確認できた直属メンバーは誰？", nodes.filter(node => node.id === "p:" + data.manager ||
      (node.kind === "person" && data.reports.includes(node.value.id)))],
    ["shared", "同じ話題に登場する人は？", nodes.filter(node => node.kind === "topic" &&
      new Set(data.links.filter(link => link.topic === node.name).map(link => link.person)).size > 1)],
    ["recent", "最近どんな発言があった？", nodes.filter(node => node.kind === "statement")
      .sort((a, b) => b.value.date.localeCompare(a.value.date)).slice(0, 5)]
  ].filter(([id]) => id !== "team" || data.manager);
  const questionButtons = new Map(), sources = new Map(questions.map(([id, , items]) => [id, items]));
  for (const [id, label] of questions) {
    const button = document.createElement("button");
    button.type = "button"; button.textContent = label; button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => {
      question = question === id ? "" : id; search.value = "";
      resetFilters(); clearSelection(); draw();
    });
    questionButtons.set(id, button);
    document.getElementById("questions").appendChild(button);
  }
  for (const kind of Object.keys(names)) {
    const items = nodes.filter(node => node.kind === kind);
    items.forEach((node, i) => {
      const angle = 2 * Math.PI * i / Math.max(1, items.length);
      const radius = node.id === "p:" + data.manager ? 0 : kind === "statement" ? 280 + (i % 3) * 55 : kind === "person" ? 195 : 420;
      positions.set(node.id, {x: 640 + radius * Math.cos(angle), y: 440 + radius * .68 * Math.sin(angle)});
    });
  }
  let selected = "", scale = 1, question = "";
  function resetFilters() {
    for (const [kind, checkbox] of checkboxes) { checkbox.checked = true; active.add(kind); }
  }
  function clearSelection() {
    selected = "";
    document.getElementById("detail-type").textContent = "詳細";
    document.getElementById("detail-title").textContent = "ノードを選択";
    document.getElementById("detail").textContent = "人物・話題・発言を選ぶと関連情報を確認できます。";
    evidence.replaceChildren();
  }
  function element(tag, attrs, parent) {
    const el = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    parent.appendChild(el); return el;
  }
  function select(node) {
    selected = node.id;
    const related = edges.filter(link => link.from === node.id || link.to === node.id);
    document.getElementById("detail-type").textContent = names[node.kind];
    document.getElementById("detail-title").textContent = node.name;
    document.getElementById("detail").textContent = related.length ? "確認できたつながり " + related.length + " 件" : "関連する発言は確認できませんでした。";
    evidence.replaceChildren();
    for (const edge of related.filter(link => link.directory)) {
      const other = nodes.find(item => item.id === (edge.from === node.id ? edge.to : edge.from));
      const li = document.createElement("li");
      li.textContent = "組織情報の直属関係: " + (other ? other.name : "") + "（会話の根拠ではありません）";
      evidence.appendChild(li);
    }
    for (const number of [...new Set(related.flatMap(link => link.refs))]) {
      const ref = refs.get(number);
      if (!ref) continue;
      const li = document.createElement("li"), a = document.createElement("a");
      a.href = ref.url; a.target = "_blank"; a.rel = "noopener noreferrer";
      a.textContent = ref.label;
      li.append(a, document.createTextNode(ref.excerpt ? " — " + ref.excerpt : ""));
      evidence.appendChild(li);
    }
    draw();
  }
  function draw() {
    const query = search.value.trim().toLocaleLowerCase();
    const candidates = sources.get(question) ?? nodes;
    const matched = new Set(candidates.filter(node => !query ||
      node.name.toLocaleLowerCase().includes(query) || node.excerpt?.toLocaleLowerCase().includes(query)).map(node => node.id));
    for (const [id, button] of questionButtons) button.setAttribute("aria-pressed", String(id === question));
    const neighbors = new Set(selected ? [selected] : []);
    if (selected) for (const edge of edges) {
      if (edge.from === selected) neighbors.add(edge.to);
      if (edge.to === selected) neighbors.add(edge.from);
    }
    const directlyMatched = new Set(matched);
    if (question !== "team" && (query || question)) for (const edge of edges) {
      if (directlyMatched.has(edge.from)) matched.add(edge.to);
      if (directlyMatched.has(edge.to)) matched.add(edge.from);
    }
    const visible = nodes.filter(node => active.has(node.kind) && matched.has(node.id));
    const visibleIds = new Set(visible.map(node => node.id));
    document.getElementById("empty").hidden = visible.length > 0;
    if (selected && !visibleIds.has(selected)) clearSelection();
    svg.replaceChildren();
    svg.setAttribute("viewBox", "0 0 1280 880");
    const layer = element("g", {transform: `translate(${640 * (1-scale)},${440 * (1-scale)}) scale(${scale})`}, svg);
    for (const edge of edges) {
      if (!visibleIds.has(edge.from) || !visibleIds.has(edge.to)) continue;
      const a = positions.get(edge.from), b = positions.get(edge.to);
      element("line", {x1:a.x, y1:a.y, x2:b.x, y2:b.y,
        class: edge.directory ? "directory" : "",
        opacity: selected && !(neighbors.has(edge.from) && neighbors.has(edge.to)) ? .12 : .7}, layer);
    }
    for (const node of visible) {
      const point = positions.get(node.id), group = element("g", {
        class: "node " + node.kind, tabindex: "0", role: "button", "aria-label": names[node.kind] + " " + node.name,
        "aria-current": String(selected === node.id),
        transform: `translate(${point.x},${point.y})`, opacity: selected && !neighbors.has(node.id) ? .18 : 1
      }, layer);
      if (node.kind === "person") element("circle", {r: 17}, group);
      else if (node.kind === "topic") element("polygon", {points:"0,-16 16,0 0,16 -16,0"}, group);
      else element("rect", {x:-9, y:-9, width:18, height:18, rx:3}, group);
      element("title", {}, group).textContent = node.name;
      const statement = node.kind === "statement";
      const left = statement && (point.x > 1040 || (point.x >= 240 && point.x < 640));
      const label = element("text", {x: left ? -14 : statement ? 14 : 22, y: 5, "text-anchor": left ? "end" : "start"}, group);
      const limit = statement ? 15 : 22, characters = Array.from(node.name);
      label.textContent = characters.length > limit ? characters.slice(0, limit - 1).join("") + "…" : node.name;
      group.addEventListener("click", () => select(node));
      group.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(node); } });
      group.addEventListener("pointerdown", event => {
        if (typeof svg.getBoundingClientRect !== "function") return;
        const bounds = svg.getBoundingClientRect(), start = {x:event.clientX, y:event.clientY, px:point.x, py:point.y};
        const move = next => {
          point.x = Math.max(20, Math.min(1260, start.px + (next.clientX-start.x)*1280/bounds.width/scale));
          point.y = Math.max(20, Math.min(860, start.py + (next.clientY-start.y)*880/bounds.height/scale));
          draw();
        };
        const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
        window.addEventListener("pointermove", move); window.addEventListener("pointerup", up, {once:true});
      });
    }
  }
  search.addEventListener("input", () => { question = ""; draw(); });
  document.getElementById("reset").addEventListener("click", () => {
    search.value = ""; question = ""; scale = 1;
    resetFilters(); clearSelection();
    draw();
  });
  function zoom(factor) { scale = Math.max(.5, Math.min(3, scale * factor)); draw(); }
  document.getElementById("zoom-in").addEventListener("click", () => zoom(1.2));
  document.getElementById("zoom-out").addEventListener("click", () => zoom(1/1.2));
  svg.addEventListener("wheel", event => { event.preventDefault(); zoom(event.deltaY < 0 ? 1.1 : 1/1.1); }, {passive:false});
  draw();
})();
</script></body></html>"""
