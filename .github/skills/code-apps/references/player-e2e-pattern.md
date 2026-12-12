# Power Apps Player E2E

`npm run predeploy` と `pa app push` は bundle 構築・配備の証拠であって、
利用者の Player runtime とデータ接続の証拠ではない。

## 1. 配備と画面を相関させる

push 後に次を同じ evidence へ保存する。

- app ID、environment ID、solution component type
- push sourceTime、player hint
- `dist/index.html` から辿れる初期静的 JavaScript の gzip 合計
- dashboard / reviews / outputs chunk の SHA-256
- stable Player URL と sourceTime 付き URL

Player で「old version」通知が出た場合は Refresh し、最新 runtime を待ってから
iframe の app sentinel を確認する。

## 2. iframe 内の assertion

Power Apps の外枠ではなく `fullscreen-app-host` の iframe を対象にする。

- title / visible app sentinel
- active run ID と live / error 状態
- 主要 KPI の生の数値（丸め前の data attribute があれば優先）
- reset / approval / materialization boundary
- preview、file icon、online link、download link 数
- 重要 route への hash navigation

単に body text に存在するだけでなく、hidden / visible と相関する値を区別する。

## 3. レイアウト

desktop と local 390 / 768 / 1280 を確認する。Power Apps host 自体の iframe 幅が
固定の場合、iframe `clientWidth` と app width を記録し、想定される viewport と取り違えない。

```text
scrollWidth <= clientWidth
card.right <= viewport.right
sticky status column stays visible
long text uses overflow-wrap:anywhere
dialog, sidebar, main do not overlap
```

light / dark の 2 theme と onboarding dialog open / closed を同じ route で試す。

## 4. 証跡

`spec/evidence/player-e2e.json` に timestamp、URL、sourceTime、bundle hash、
viewport、route、assertions、screenshot path、console blockers を保存する。
screenshot だけを PASS にせず、DOM assertion と live state の expected values を合わせる。
