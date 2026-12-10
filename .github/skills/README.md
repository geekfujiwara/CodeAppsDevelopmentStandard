# AI ファースト開発標準 Skills カタログ

AI ファースト開発標準（Power Platform / Azure）で使用するスキル群。

## スキル構成規約

### フォルダ構成（Progressive Disclosure モデル）

各スキルは以下の 3 層構造に従う:

```
skill-name/
  SKILL.md              # Level 1-2: フロントマター（常時読込）+ 本体（トリガー時読込）
  scripts/              # Level 3: デプロイ・ユーティリティスクリプト（オンデマンド読込）
    deploy_xxx.py
    check_xxx.py
  references/           # Level 3: 補足ドキュメント（オンデマンド読込）
    build-reference.md
    troubleshooting.md
```

### 統合方針

関連するスキルは **製品単位** で 1 つのスキルに統合する。
統合前に独立スキルだった内容は `references/` に配置し、メインの `SKILL.md` からリンクする。

```
例: code-apps/
  SKILL.md                          # 開発・デプロイの本体（旧 code-apps-dev）
  references/
    design-pattern.md                # UI 設計パターン（旧 code-apps-design）
    csp.md                          # CSP 構成（旧 code-apps-csp）
    mail-pdf.md                     # PDF メール送信（旧 code-apps-mail）
    component-catalog.md            # コンポーネントカタログ
    build-reference.md              # ビルドリファレンス
  scripts/
    add_app_to_solution.py
  samples/
    geek-sales/                     # リファレンス実装（テーマへの同期対象外）
```

> `samples/` には過去テーマの完全実装をリファレンスとして置く。
> テーマプロジェクトへの標準同期（sync-standards）では `samples/` は配布されない。

### サンプル実装一覧

各スキルの `samples/` にある参考実装。**読むためのリファレンス**であり、そのままコピーして新規テーマの雛形には使わない
（新規テーマは `.github/` を取得後、**@GeekPowerCode** がサンプルを参照して scaffold する）。

| サンプル | 場所 | 題材 |
|---|---|---|
| Geek Sales | `code-apps/samples/geek-sales/` | 営業支援（顧客・商談・パイプライン・テリトリー・Copilot 分析） |
| Geek Expense | `code-apps/samples/geek-expense/` | 経費精算（経費申請・承認・分析・Power Automate/Copilot 連携） |
| Geek Kaizen | `code-apps/samples/geek-kaizen/` | 改善提案（カンバン D&D・ウィザードフォーム・いいね投票） |
| Geek Event | `code-apps/samples/geek-event/` | イベント管理（月間カレンダー・参加登録・出席率・参加者 CSV 出力） |
| Geek HR | `code-apps/samples/geek-hr/` | 人事管理（社員台帳・組織図・採用・評価） |
| Geek Helpdesk | `code-apps/samples/geek-helpdesk/` | ヘルプデスク（チケット・ナレッジベース・レポート） |
| Geek Inventory | `code-apps/samples/geek-inventory/` | 在庫管理（商品マスタ・入出庫・発注・レポート） |
| Geek Asset | `code-apps/samples/geek-asset/` | 資産管理（台帳・貸出・廃棄申請・棚卸） |
| Geek Contract | `code-apps/samples/geek-contract/` | 契約台帳（契約管理・期限アラート・取引先） |
| Geek PM | `code-apps/samples/geek-pm/` | プロジェクト管理（プロジェクト・タスク・メンバー・レポート） |
| Geek Maintenance | `code-apps/samples/geek-maintenance/` | 設備保全（設備マスタ・作業指示・点検スケジュール） |
| Geek Procurement | `code-apps/samples/geek-procurement/` | 購買依頼（申請・承認・発注追跡・仕入先） |
| Geek Approval | `code-apps/samples/geek-approval/` | 稟議申請（2 段階承認ワークフロー・承認ステージ矢羽・承認箱・承認履歴） |
| Geek Quote | `code-apps/samples/geek-quote/` | 見積・請求（明細行の金額自動計算・見積書プレビュー・受注→請求作成） |
| Geek Safety | `code-apps/samples/geek-safety/` | 安全衛生（ヒヤリハット報告・是正措置追跡・重大度/拠点別集計） |
| Geek Training | `code-apps/samples/geek-training/` | 研修管理（研修カタログ・受講申込・修了率/満足度集計） |
| Geek Quality | `code-apps/samples/geek-quality/` | 製造業・品質検査（生産ライン検査・歩留まり自動計算・不良分類パレート図） |
| Geek Store | `code-apps/samples/geek-store/` | 小売業・店舗運営（臨店チェック・チェックリスト採点・店舗別スコア集計） |
| Geek Punchlist | `code-apps/samples/geek-punchlist/` | 建設業・竣工検査（指摘事項・是正ワンクリック送り・場所×分類マトリクス） |
| Geek Delivery | `code-apps/samples/geek-delivery/` | 物流・配送管理（配送便・車両・配達トラッキング・縦タイムライン） |
| Power Pages ポータル | `power-pages/samples/portal/` | Power Pages サイト実体（web-templates / page-templates） |
| Power Pages テンプレート | `power-pages/templates/` | `corporate-lp`（React 雛形）/ `minimal-code-site`（素の HTML 雛形）/ `access-scope`（部分テンプレート） |
| Code Apps テンプレート | `code-apps/templates/` | `generic-base`（scaffold 元）/ [sales-crm](code-apps/templates/sales-crm/README.md)（営業支援 CRM。generic-base を継承し、空のディレクトリから生成・デプロイできる）/ [field-service](code-apps/templates/field-service/README.md)（フィールドサービス管理。作業予定・署名付き日報・React Flow・右上の使い方ガイド・デモ予定補充フロー）/ `account-link-admin`（contact ↔ 取引先企業 紐づけ管理画面のアドオン）/ [modular-plant](code-apps/templates/modular-plant/README.md)（JSON 設計・3D 接続・共有改訂・Python 候補生成のアドオン）/ [store-ordering](code-apps/templates/store-ordering/README.md)（店舗発注システム。業務端末風 UI・Dataverse 8 テーブル・合成デモデータ） |
| Azure Apps テンプレート | `azure-apps/templates/` | [live-quiz](azure-apps/templates/live-quiz/README.md)（Azure Functions / SignalR / Private Storage、多人数同時接続、チーム戦、暗号化ローカルキャッシュ） |
| Cowork テンプレート | `cowork/templates/` | [sales-crm-plugin](cowork/templates/sales-crm-plugin/README.md)（予定表・メール・チャットからの営業報告 / 目標達成プラン / マネージャーの障害レビュー。sales-crm と同じ Dataverse を共有）/ [store-assist-plugin](cowork/templates/store-assist-plugin/README.md)（店長アシスト: 発注案・承認後の発注登録・本部通達・週次レポート。Render UI のグラフ。store-ordering と同じ Dataverse を共有） |

**サンプルに含まれない SDK 生成物**（手で作らず各テーマで生成させる）:

| パス | 生成コマンド |
|------|------|
| `.power/` | `pac code init` |
| `src/generated/` | `pac code add-data-source` |
| `power.config.json` | `pac code init` |

サンプルの読み方（ドメイン依存は 4 層のみ。`_layout.tsx` / `components/` / `providers/` / `styles/` は雛形のまま使う）:
`src/types/{domain}.ts` / `src/services/{domain}-service.ts` / `src/hooks/use-{domain}.ts` / `src/pages/*.tsx`。
新規テーマ開始時のクリーン確認は [新規テーマ開始チェックリスト](code-apps/references/new-theme-checklist.md) を参照。

### YAML フロントマター規約

```yaml
---
name: skill-name              # kebab-case 識別子（必須）
description: "短い説明文"      # スキルの目的を簡潔に（必須）。トリガーキーワードは含めない
category: カテゴリ名           # 分類タグ（必須）: architecture / data / ui / automation / ai
argument-hint: "引数の説明"    # ユーザー入力を受け付ける場合のみ（任意）
user-invocable: true           # ユーザーが直接呼び出せる場合のみ（任意）
triggers:                      # スキル発動条件キーワード（必須）
  - "キーワード1"
  - "キーワード2"
---
```

### 命名規則

| 対象 | 規則 | 例 |
|------|------|-----|
| スキルディレクトリ名 | kebab-case | `copilot-studio` |
| YAML `name` フィールド | kebab-case（ディレクトリ名と一致） | `copilot-studio` |
| Python スクリプト | snake_case | `deploy_agent.py` |
| リファレンスドキュメント | kebab-case | `build-reference.md` |
| カテゴリ名 | 英小文字 | `architecture`, `data`, `ui`, `automation`, `ai` |

---

## スキル一覧（29 スキル）

### architecture — アーキテクチャ・基盤

| スキル | 説明 |
|--------|------|
| [architecture](architecture/SKILL.md) | Power Platform 全体の構成方針を設計し、最適なコンポーネント構成を決定する。社内向け画面は使う人のライセンス（Power Apps Premium か Copilot Credits の従量課金か）で Code Apps と Copilot Managed Runtime を使い分ける。Agent 365 採用時はライト実装 / 本格実装と Git ホスティングを確定する。 |
| [standard](standard/SKILL.md) | 共通認証・環境変数・ソリューション運用を提供する。クイックスタートは明示済み要件を質問で止めず、仕様・architecture・テンプレート選定からフル構成の開発デプロイ・実動作検証・URL共有まで進む。本人しか決められない事項だけを確認し、独立作業は継続する。 |
| [admin](admin/SKILL.md) | 明示的な環境チェック・管理依頼時、または開発・デプロイ障害時に使う。現在の委任権限を確認し、最小診断・承認済み修復・限定リトライ、権限不足なら管理者への依頼へ分岐する。通常開発の事前ゲートにはしない。 |
| [update-skills](update-skills/SKILL.md) | スキル（SKILL.md/references/scripts）を作成・更新し、汎用化・秘匿化した上でリモートへ PR を作成・更新する。 |
| [azure-infra](azure-infra/SKILL.md) | Azure のリファレンスアーキテクチャを選定し、テナントのセキュリティガバナンス（公衆アクセス禁止・共有キー禁止・MFA 必須等）に準拠した構成で構築・デプロイ・検証する。 |
| [azure-apps](azure-apps/SKILL.md) | Azure上の完成アプリを用途別テンプレートからScaffoldし、品質検証・Azure展開・実動作確認まで進める。`live-quiz` などのアプリ用途を同じSkillで所有する。 |
| [mcp-server](mcp-server/SKILL.md) | Copilot Studio から利用する自前 MCP Server を Azure Functions 上に構築する。JSON-RPC 最小実装・キーレス認証（受信 Entra JWT / 送信 Managed Identity）・Private Endpoint 下でのデータ投入・デプロイの実測検証までを非対話スクリプトで完結する。 |
| [alm](alm/SKILL.md) | コードファースト資産を秘匿化・汎用化したテンプレートとして Git 管理し、pre-commit ゲート → 自律レビューゲート → 承認・デプロイ → リリース記録までを CI/CD で回す共通基盤。foundry-autopilot / code-apps などの各プロダクトスキルから利用する。 |
| [sharepoint](sharepoint/SKILL.md) | AAD アプリ登録を行わずに、Microsoft Graph API 経由で SharePoint を包括的に操作する（リスト・列・リスト項目の作成、ファイルアップロード、ページ作成、M365 グループ経由のサイト作成）。 |

### data — データ層

| スキル | 説明 |
|--------|------|
| [dataverse](dataverse/SKILL.md) | Dataverse のテーブル設計・構築・デモデータ投入・権限設定を一括で実施する。 |
| [data-platform](data-platform/SKILL.md) | architecture で選定した Microsoft Fabric / Azure Databricks / Foundry IQ の共通選定・capacity / workspace・plan / apply / verify・runtime 引き渡しを API で行う。Fabric 固有の item / ERP 実装は [fabric](fabric/SKILL.md) へ委譲する。 |
| [fabric](fabric/SKILL.md) | AdventureWorksLT を日本風 ERP データへ再現可能に変換し、Fabric SQL Database・共有 semantic model・Ontology・Power BI・Copilot Cowork の読み取り専用デモを F0 On-demand Billing で構築する。 |
| [data-migration](data-migration/SKILL.md) | CSV / JSON を Dataverse / Databricks / Fabric Lakehouse へ移行する。プロファイル → マッピング契約 → 検証と hash 承認 → 冪等な投入 → 件数・キー・列値の照合を行う。 |

### ui — UI / フロントエンド

| スキル | 説明 |
|--------|------|
| [code-apps](code-apps/SKILL.md) | Code Apps を TypeScript/React ベースで開発し、UI 設計からデプロイまで対応する。 |
| [video-creator](video-creator/SKILL.md) | 実録画・VS Code統合ブラウザーから、5秒タイトル・工程図・2役割・32px余白付きズーム・原本/完成結果検証を備えた動画を制作する。既定は無音・字幕なし。共通Scaffolderと3雛形で開始する。 |
| [mobile-apps](mobile-apps/SKILL.md) | Native Mobile Code Apps（Private Preview）を Expo/React Native で開発し、端末機能、実機 preview、Wrap まで対応する。本番利用は禁止。 |
| [managed-runtime](managed-runtime/SKILL.md) | Copilot Managed Runtime（Public Preview）のアプリを ms CLI と @microsoft/managed-apps SDK で作成する。使う人は Power Apps Premium か Copilot Credits の従量課金で利用できる。リポジトリ方式を作成前に確定し、ローカル開発・コネクタ・preview・live・共有・CI まで対応する。 |
| [power-pages](power-pages/SKILL.md) | Power Pages コードサイトを pac pages CLI で開発・ビルド・デプロイし、参照可能範囲（Self / Account）に応じたテーブル権限まで構成する。 |
| [generative-page](generative-page/SKILL.md) | Generative Pages（genux）を開発・デバッグし、モデル駆動型アプリへデプロイする。 |
| [model-driven-app](model-driven-app/SKILL.md) | モデル駆動型アプリを作成・構成し、公開まで実行する。 |

#### 社内向けアプリの基盤をライセンスで選ぶ

社内向けの新規画面は `code-apps` を既定とし、使う人のライセンスと利用頻度で `managed-runtime` も選択肢に入れる。
判断は [architecture スキル](architecture/SKILL.md) のヒアリングで行う。

| 使う人の状況 | 選ぶスキル | 支払い方法 |
|---|---|---|
| ほとんどが Power Apps Premium を持っている | [code-apps](code-apps/SKILL.md) | Power Apps Premium / Power Apps の従量課金 / App Pass（追加費用なし） |
| Premium を持たない人が中心で、使うのは不定期 | [managed-runtime](managed-runtime/SKILL.md)（Public Preview） | Copilot Credits の従量課金（起動ごと・API 呼び出しごと）。Premium を持つ人はクレジットを消費しない |
| Premium を持たない人が毎日使う | 両方を見積もって比較 | クレジットは回数に比例するため、Premium や Power Apps の従量課金が安い場合がある |
| ゲストが使う、または GA が必須 | [code-apps](code-apps/SKILL.md) | — |

詳細な比較と見積もり方は [Code Apps と Copilot Managed Runtime の比較](architecture/references/managed-runtime-vs-code-apps.md#6-ライセンスで使い分ける)。

### automation — 自動化

| スキル | 説明 |
|--------|------|
| [copilot-studio](copilot-studio/SKILL.md) | Copilot Studio エージェントを生成オーケストレーション前提で構築・運用する。 |
| [copilot-studio-v2](copilot-studio-v2/SKILL.md) | Copilot Studio の新アーキテクチャ（cliagent）エージェントを Dataverse API だけで UI 操作なし完全自動構築する。フラット Python スキル添付まで対応。MCP サーバー等のツール追加は Copilot Studio UI での手動作業。 |
| [agent-flows](agent-flows/SKILL.md) | Copilot Studio 新 UI の Agent flows / Workflows を API で別名作成・公開・実行する。手動 Start + inline Agent、接続参照、承認付き dry-run と出力検証を扱う。既存 v2 bot 呼び出しは別途検証する。 |
| [power-automate](power-automate/SKILL.md) | Power Automate クラウドフローをソリューション対応で作成・デプロイする。 |
| [cowork](cowork/SKILL.md) | Fabric IQ では Power BI report を標準経路にし、Dataverse は標準プラグインで業務 read/write を扱う。独自 Agent Skills とカスタム MCP は要件に合わせて M365 管理センターから公開する。 |
| [custom-connector](custom-connector/SKILL.md) | Entra ID で保護された自前の API をカスタム コネクタにし、接続の作成（公開 API の無い部分は観測した非公開 API で plan → 承認 → apply → 読み戻し、または利用者の手動作成を API で確認）・接続参照のバインド・Code Apps へのデータソース追加まで進める。 |
| [foundry-autopilot](foundry-autopilot/SKILL.md) | Foundry hosted agent を Agent 365 Autopilot として Teams / Microsoft 365 Copilot に公開する。`scaffold_ai_teammate.py` が Autopilot、AI チームメイト評価Hub（Code Apps）、通常会話を採点する別Hosted Evaluation Agentを同時生成し、`publish_foundry_autopilot.py` が Foundry Monitor/Evaluations の日次評価も自動構成する。Mol container内に旧評価workerは置かない。複数 Autopilot は共通 Hub を `agentkey` で安全に共有できる。自己ホスト経路も互換用途として扱い、CI/CD は `alm` スキルに委譲する。 |

### ai — AI / プロンプト

| スキル | 説明 |
|--------|------|
| [ai-builder](ai-builder/SKILL.md) | AI Builder の AI プロンプトを作成し、エージェントのツールとして組み込む。 |
| [spec-builder](spec-builder/SKILL.md) | PDF・PowerPoint・Excel・画像等の一次情報から、Power Platform 開発向けの要件定義書（仕様書）一式を作成する。 |
| [realtime-speech](realtime-speech/SKILL.md) | Code Apps などのブラウザ アプリで、Azure AI Speech のストリーミング文字起こしと録音を実装する。短期トークンは Managed Identity の Function からカスタム コネクタ経由で受け取り、CSP・iframe・メインスレッドの制約に合わせた音声経路と 3 段階の検証を提供する。 |

## 推奨開発フロー

**SharePoint URL は明示的な直接接続・継続利用の指定がなければ移行元**とし、
Dataverse に移行して Code Apps を開発する。通常は環境・DLP / ACP・Code Apps 許可を先に診断せず、
開発と対象環境への初回 push を優先する。初回 push はデータ移行・全テーブル構築・ローカライズの完了を待たない。
問題発生時だけ [admin の権限確認付き復旧](admin/references/development-recovery.md) を使う。

Phase 1（設計）承認後は、Dataverse 構築と同時に Code Apps・Copilot Studio の開発も並行して着手する。
VS Code では 3 トラックをサブエージェントに割り当てて並行実行する（同期点・オーケストレーションは
[standard §8「開発フロー全体図」](standard/references/power-platform-development-standard.md#8-開発フロー全体図) を参照）。

```
0. spec-builder   → 既存資料から要件定義書（仕様書）を作成（必要時）
1. architecture       → 全体設計・コンポーネント選定
2. standard           → 共通基盤の確認（.env・認証）
   admin（分岐のみ）   → 明示的なチェック依頼時・障害時だけ。委任権限を確認し最小診断・復旧
── ここで設計承認 → 以下 3 トラックを並行実行（VS Code サブエージェント）──
Track A（データ基盤オーナー）:
  3. dataverse          → テーブル設計・構築・セキュリティロール設定
  3a. data-platform     → Fabric / Databricks / Foundry IQ の構築・検証（architecture §6.6 で選定した場合）
  3b. data-migration    → 既存データのスキーマ変換・投入・照合
  5. power-automate     → フロー作成
  7. ai-builder         → AI プロンプト追加（Power Automate から呼ぶ場合）
Track B（設計承認と同時に着手）:
  4. code-apps          → Code Apps UI 設計・開発・デプロイ
      OR mobile-apps     → Native Mobile Code Apps 開発（Private Preview 承認済みの場合のみ）
     OR managed-runtime → Copilot Managed Runtime アプリ開発（Public Preview 承認済みの場合のみ）
     OR power-pages     → Power Pages コードサイト開発・デプロイ（Step 4 で参照可能範囲を確定）
     OR generative-page → Generative Pages 開発
     OR model-driven-app → モデル駆動型アプリ構築
     ※ add-data-source は Track A のテーブル作成完了後（★同期①）、add-flow はフロー作成完了後（★同期②）
Track C（設計承認と同時に着手）:
  6. copilot-studio     → エージェント構築・トリガー追加
     ※ ナレッジ/MCP/ツールは Track A のテーブル/フロー完了後（★同期①/②）
── 全トラック完了後 ──
  8. cowork             → Cowork プラグイン化（Agent Skills + Dataverse MCP）・公開・更新
                           ※ 会社環境で Cowork の利用が許可されている場合のみ推奨
  9. foundry-autopilot        → Foundry エージェントを Agent 365 経由で Teams / M365 Copilot に公開
                           ※ Foundry プロジェクトと Agent 365 ライセンスがある場合
```
