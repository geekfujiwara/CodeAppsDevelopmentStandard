# {業務 / 機能名}

- Status: `PREVIEW - USER APPROVAL REQUIRED` / `APPROVED`
- Owner: {担当}
- Source: {一次資料、Evidence、依頼}
- Working files: 承認後に `TEST-PLAN.md` / `BUILD-BACKLOG.md`

## 1. 30秒で分かる全体像

```mermaid
flowchart LR
    subgraph INPUT["入力<br/>社内・社外"]
        I1["メール・FAX<br/>文書・業務データ"]
    end
    subgraph WORK["人とAIの仕事<br/>候補を作る"]
        CW["Cowork<br/>登録・レビュー<br/>分析・レポート"]
        APP["Code Apps<br/>ダッシュボード<br/>Action Center"]
        AGENT["アプリ内 Foundry<br/>次の行動を<br/>自動提案"]
    end
    subgraph STATE["共有する状態"]
        DV["Dataverse<br/>candidate・final<br/>approval・audit"]
        RESULT["単一の結果データ<br/>KPI・優先度<br/>傾向・表・HTML"]
    end
    subgraph EXEC["人が確認してから"]
        HUMAN["担当者 / 管理者<br/>承認・差戻し"]
        ADAPTER["確定的 adapter<br/>許可済み操作のみ"]
        EXT["社内・社外<br/>システム"]
    end

    I1 --> CW
    I1 --> APP
    CW <--> DV
    APP <--> DV
    APP --> AGENT --> APP
    DV --> RESULT --> CW
    RESULT --> APP
    APP --> HUMAN
    HUMAN -->|承認| ADAPTER --> EXT
    HUMAN -->|候補へ戻す| CW
    ADAPTER --> DV
```

日本語カードは `<br/>` で折り返し、図だけで利用者・責務・状態・承認位置を読めるようにする。
固有のシステム名・役割・例外だけを図へ差し替える。詳細なテーブルやAPIは載せない。

## 2. Customer journey

1. **登録**: {担当者}がCoworkの `{skill}` で{データ / 文書}の候補を登録する
2. **確認**: {管理者}がCode AppsでKPI・優先度・傾向を見て、対応順を決める
3. **分析**: {担当者}がCoworkの `{analysis-skill}` で表・Render UI・HTMLレポートを作る
   例: [HTMLレポート例](output/reports/{scenario}-report.html)
4. **提案**: Code Apps内のFoundry Agentが過去事例・登録データ・期限から次の行動を提案する
5. **判断**: 利用者が採用・修正・保留し、外部actionが必要なら別の承認を経て確定処理へ進む

この物語を読んだ利用者が、最初のデプロイで何をどこから操作できるかを想像できる長さにする。

## 3. 最初に動かす一つの経路

- **現在**: {1〜2文}
- **初回デプロイ**: {入力 → candidate → レビュー → KPI / report → 人手判断}
- **完了時**: {利用者が得る状態・判断}
- **対象**: {初回に含む業務・利用者}
- **対象外**: {実データ移行・本番公開・外部送信・金銭処理など}

細かな仕様は先に固定せず、実装後に変更した場合は `BUILD-BACKLOG.md` へ理由と差分を記録する。

## 4. 変えない境界

- AI / Cowork / Foundryの出力は候補であり、根拠のない値を補完しない
- candidate / final / approval / auditを分ける
- 外部送信・金銭・権限変更は別承認と確定的adapterを経る
- KPI・バブル・傾向・表・HTMLは同じresults setから作る

## 5. Preview decision

- [ ] 全体図で役割・流れ・承認位置を理解できる
- [ ] customer journeyが実際の利用者体験を表す
- [ ] 最初に動かす1経路が小さく、価値がある
- [ ] detailを作ってから変える方針と、分離先を理解できる
- [ ] 人手承認と禁止副作用が妥当である

`OK / 承認` 後に次を作る。

- [`TEST-PLAN.md`](TEST-PLAN.md): AC / T / E2E、fixture、command、PASS / FAIL / UNVERIFIED
- [`BUILD-BACKLOG.md`](BUILD-BACKLOG.md): 実装で判明したフィールド、API、状態、接続、UI、未決事項、変更履歴

SPEC へテスト一覧や設計詳細を後から追記しない。
