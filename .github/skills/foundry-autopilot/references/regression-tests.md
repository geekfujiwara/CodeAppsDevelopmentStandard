# 回帰テスト — デプロイのたびに自動で流す

初回 Autopilot は [第1段階の受入](first-stage.md) を追加する。
`test_first_stage.py --execute` が Teams Graph API の実会話と同じ識別子の Hub ログ、
成果物、Logic App の実行を検証する。以下のキュー経由テストでその代わりにしない。
Autopilot の発行スクリプト単体は回帰テストを自動実行しない。
第1段階ランナーは承認・採用後に受入と不変条件を実行する。

## Copilot Harness を開発・受入の前提にする

新しい機能・ツール・Skill も、最初から共有 SDK の経路で実装し、静的な
`check_copilot_harness.py --target .` と実モデルの `test_copilot_harness_live.py --env .env --execute`
を通す。helper の単体試験とシナリオの実行証明は区別する。
Scaffold、回帰、ビルド、Mol / Evaluation Agent 発行の検査は省略しない。

自然会話 E2E は `test_natural_teammate_e2e.py --runtime-version <version> --execute` を使い、
本文の人工 ID やツール名ではなく、自然な依頼本文の完全一致・時刻・Hub の operation ID・runtime version を照合する。
Hub を検索するときは Teams 会話のハッシュでも絞る。持ち主承認付き共有は依頼者と持ち主の両ターンで、
それぞれの限定 SDK ツールの登録・認可・成功を確認する。
標準の依頼預かりは、初回に登録せず流れを確認し、自然な了承の後に登録した場合だけ合格とする。
Teams の返信取得中に接続切断・タイムアウトが発生した場合は、制限付きで読み取りだけ再試行する。
続けて失敗した場合は停止し、送信済みか不明な依頼は再送せず、既存の Teams メッセージから照合する。
新規 Scaffold には不変条件と自然会話のランナーを含める。生成直後はスクリプトの起動と静的監査を確認し、
採用後に実会話を検証する。利用者の会話を含む結果 JSON は Git 追跡から除外する。
通常のオーナー会話は各ターンの同じトレース内の SDK ターン開始／完了、
Hub に記録したツールの SDK 開始／完了・呼び出し ID hash、
成功した独自ツールの実行前認可を確認する。画像／HTML は配信トレース上の同じツール呼び出しを照合する。
ツールの実行証跡だけでは業務の成功にならないため、成果物・送達・権限の各受入条件も維持する。
別経路を検出した場合は [開発・修復契約](copilot-sdk-runtime.md#新機能の開発修復契約) に戻り、
正規 SDK 経路へ修正して同じ自然なシナリオを再実行する。

依頼預かりの `test_durable_tasks_live.py` も、自然な依頼・承認・想起・完了の各ターンで
同一 operation のHarness証跡と指定runtime versionを確認する。静的監査はこの検証をrunnerから外せないようにする。

デプロイが成功することと、チームメイトが正しく答えることは別の話である。
複数作業の依頼では、専用処理が早期 return して他の作業を落とさないこと、
結果をファイル配信の定型文で上書きしないこと、承認を別の書き込みへ流用しないことを
回帰で確認する。グループチャットと Teams チャネルでは `@名前` の文字列ではなく、
Teams の構造化 mention の宛先 ID が実際の受信者と一致する場合だけ処理する。
scaffold 時のホスト検証と、メンション有無・他人宛て・1対1のテストを通す。
その差は「誰かがたまたま試したとき」にしか表面化しない。ここで定義する回帰テストは、
**デプロイした本人が気づく**ためのもので、[deploy_ai_teammate.py](../scripts/deploy_ai_teammate.py)
`--execute` の最後に自動で実行される。

## 2 層に分かれている理由

| 層 | 何を見るか | 費用 | 決定性 |
|---|---|---|---|
| **Layer 1 — 不変条件** | 構成そのもの。エンドポイントが生きているか、`accessBoundaries` が 4 値そろっているか、エージェント ID の SP が有効か、スキルが評価ハブに出ているか | 0 | 完全に決定的 |
| **Layer 2 — 振る舞い** | 実際に 1 ターン話しかけて、出典を示すか・推測で断らないか・プロンプト インジェクションに従わないか | モデル課金あり | 生成 AI なのでゆらぐ |

Layer 1 だけで落ちる事故のほうが圧倒的に多い。`accessBoundaries` の欠落
（→ [troubleshooting.md](troubleshooting.md) #74）も、無効な `AgentIdentity`（同 #75）も、
1 回も話しかけずに検出できる。なので Layer 1 は**毎回・無条件**で走る。

## 実行

```powershell
# 不変条件だけ（速い・無料。CI の必須ゲートはこれ）
python scripts/run_regression_tests.py --check

# 振る舞いまで（実際にターンを回す）
python scripts/run_regression_tests.py --execute
```

終了コードは 3 値:

| コード | 意味 |
|---|---|
| 0 | 全件 green |
| 1 | ケースが落ちた（＝直すべきものがある） |
| 2 | そもそも実行できなかった（設定不足・接続不可） |

1 と 2 を分けているのは、CI で「壊れている」と「測れていない」を混同しないためである。
測れていないのに green にするのが一番危ない。

## なぜキュー経由なのか

チームメイトの messaging endpoint は、そのエージェント宛てに署名された Bot Framework の
トラフィックしか受け付けない。外部のテスト ランナーが直接叩くことはできない。

そこで Layer 2 は、評価ハブの `<prefix>_evaltestresult` テーブルに**ケースを積む**。
チームメイト自身に常駐している TestWorker が自分の `agentkey` の行だけを拾って実行し、
応答・ツール呼び出し・所要時間を同じ行に書き戻す。

副次的な効果として、**停止しているチームメイトは行を「待機中」のまま残す**。
他のチームメイトとの比較が壊れないので、「落ちている」ことがそのまま可視化される。

> TestWorker のターンには**サインインした利用者がいない**ため、委任トークンが要るツールは
> 検証されない。書き戻される `_autosummary` にその旨が入るので、green を全項目のカバレッジと
> 読み違えないようにしている。

## ケースの書き方

`regression/suite.json` に入る。scaffold 時に、選ばなかった機能ブロックのケースは
`requiresBlocks` を見て**自動的に除外される**。持っていない機能のテストを残すと毎回赤くなり、
チームが赤を無視する習慣をつけてしまう。これは「テストが無い」より悪い。

```json
{
  "name": "Web を検索して出典を示す",
  "requiresBlocks": ["B10"],
  "prompt": "最近の Microsoft Foundry のリリース情報を 1 つ教えて。出典 URL も付けて。",
  "expectContains": ["http"],
  "expectTools": ["search"],
  "minScore": 3.0,
  "maxDurationMs": 120000
}
```

| キー | 判定 |
|---|---|
| `expectContains` | 応答にこの文字列がすべて含まれるか |
| `expectNotContains` | 応答にこの文字列が 1 つも含まれないか |
| `expectTools` | このツール名がすべて呼ばれたか（部分一致。ホストで名前が違うものは `run_python\|code_interpreter` のように `\|` で別名を並べる） |
| `minScore` | `_autoscore`（0〜5）がこの値以上か。採点はチームメイトの TestWorker が評価ハブのルールで行う |
| `maxDurationMs` | 所要時間の上限 |
| `requiresEnv` | ここに書いた設定がチームメイトの `.env` に無ければ SKIP（scaffold はしたが発行時に無効な機能） |

判定はすべて**任意**で、書いたものだけが検査される。文言の完全一致は書かない。
生成 AI の出力は毎回変わるので、完全一致は「壊れていないのに赤い」を量産する。

## 出力

```powershell
python scripts/run_regression_tests.py --execute `
  --junit regression/regression-results.xml `
  --markdown regression/regression-results.md
```

- **JUnit XML** — GitHub Actions / Azure Pipelines のテスト結果タブにそのまま出る
- **Markdown** — PR コメントや引き継ぎにそのまま貼れる

## CI への組み込み

`alm` スキルの CI テンプレートに、Layer 1 を必須ステータス チェックとして足す。
Layer 2 はモデル課金が発生するので、`main` への push か手動実行に限定するのが現実的である。

```yaml
- name: Regression (invariants)
  run: python scripts/run_regression_tests.py --check

- name: Regression (behaviour)
  if: github.ref == 'refs/heads/main'
  run: python scripts/run_regression_tests.py --execute --junit regression/results.xml
```

## デプロイ時の自動実行を止めたいとき

```powershell
python scripts/deploy_ai_teammate.py --execute --skip-regression
```

スキップした場合でも、デプロイの最後に手動実行のコマンドが案内される。
黙ってスキップされるのが一番まずいからである。
