---
name: azure-infra
description: "Azure の基盤（ネットワーク・ID・ストレージ・コンピュート・デプロイ）をリファレンスアーキテクチャから選定し、テナントのセキュリティガバナンスに準拠した構成で構築・デプロイ・検証する。Azure Web アプリ / SPA の Microsoft Entra ID ログインは同一タブの redirect を標準にする。組織ポリシー（公衆ネットワークアクセス禁止・共有キー禁止・MFA 必須等）の下でも動作する構成を、Private Link / Managed Identity / VNet 統合を用いて実装する。"
category: architecture
triggers:
  - "Azure 構築"
  - "Azure リファレンスアーキテクチャ"
  - "Private Endpoint"
  - "publicNetworkAccess"
  - "共有キー禁止"
  - "Managed Identity でストレージ"
  - "VNet 統合 Functions"
  - "テナント準拠 Azure"
  - "ストレージを Web で使う"
  - "セキュアな Web サイト"
  - "linked backend"
  - "Azure ガバナンス準拠"
  - "Azure Web ログイン"
  - "Entra SPA 認証"
  - "MSAL redirect"
---

# Azure 基盤（azure-infra）スキル

Azure 開発を、**テナントのセキュリティガバナンスに準拠**したまま進めるためのスキル。
要件から適切なリファレンスアーキテクチャを選定し、構築・デプロイ・検証・クリーンアップまでを一貫して行う。

> **原則**: 組織ポリシー（Azure Policy / Conditional Access）と戦わず、**準拠する構成**を採る。
>
> **担当範囲**: 基盤（VNet / Private Endpoint / Managed Identity / RBAC / デプロイ経路）を扱う。
> Azure の個別サービスを使うアプリ側の実装（MCP Server、データ基盤、音声認識など）は各専門スキルが持ち、基盤部分だけをこのスキルに委譲する。
> 完成アプリのUI / API / tests / templateは [azure-apps](../azure-apps/SKILL.md) が所有する。
> ライブクイズなどの用途別実装をこのスキルへ直接追加せず、`azure-apps/templates/` に置く。
> `publicNetworkAccess=Disabled` のリソースへは、承認された Private Link 経路の DNS・到達性とアクセス権を確認する。

## Step 0: 実装先と承認境界を確定する

本スキルの利用が確定したら、[standard の共通契約](../standard/SKILL.md#共通の事前確認契約会話の最初に-1-回だけ)に加え、
[開発デプロイと費用の共通契約](../standard/SKILL.md#開発デプロイと費用の共通契約)を適用する。
**月額上限の確定を開始条件にしない。** 開発依頼の範囲に必要な Azure リソース作成・モデルのデプロイ・
従量課金の動作検証は、予算額や課金可否の追加質問を挟まず進める。費用の見込みと停止方法は説明・記録する。
依頼文・既存設定・認証済み API から次を先に調べ、既知事項は聞き直さない。
本人の決定が不可欠な実装先・承認境界だけが残る場合に、AskUserQuestion でまとめて確認する。

| # | 確認対象 | 構築に必要な条件 |
|---|---|---|
| 1 | Azure と Power Platform の tenant 一致 | `TENANT_ID` と Azure subscription の `tenantId` が一致し、同じ tenant 内の subscription を ID で一意に選択した。cross-tenant は別設計として明示承認した場合だけ |
| 2 | 対象 subscription、resource group、region | 実装先と作成 / 削除の承認範囲が確定している。予算未確定は停止理由にしない |
| 3 | リソース作成と RBAC 割り当ての担当者は誰か | リソース作成は対象 scope の `Contributor` 相当、role assignment は `Role Based Access Control Administrator` / `User Access Administrator` / `Owner` の担当者を記録している |
| 4 | 適用される Azure Policy と Conditional Access は何か | public network、shared key、allowed regions / SKUs、private endpoint、MFA の制約を確認している |
| 5 | ネットワーク変更の担当者は誰か | VNet、subnet、Private DNS、private endpoint に必要な権限と既存ネットワーク所有者の承認がある |
| 6 | デプロイ経路とシークレット管理は何か | Managed Identity / workload identity、Key Vault、CI runner のネットワーク到達性を確定している |
| 7 | 検証とクリーンアップは誰が行うか | security test、cost確認、削除期限、保持対象を記録している |

広い `Owner` を既定にせず、リソース作成と role assignment を分離する。
明示された予算上限・課金禁止、組織の支出制限・ライセンス条件は遵守し、超過する操作だけを止める。
適用される Policy・MFA の要件は構築前に確認する。Private DNS の確認は Private Link を使う経路で行う。

## リファレンスアーキテクチャ一覧（メニュー）

| リファレンス | 用途 | ドキュメント |
|---|---|---|
| セキュアな Web × ストレージ | 公衆アクセス禁止ストレージのコンテンツを Web で安全配信 | [references/secure-website.md](references/secure-website.md) |
| Web / SPA の Entra ID ログイン | 同一タブ redirect、API access token、認証後の実機検証 | [references/browser-auth.md](references/browser-auth.md) |
| Microsoft Foundry エージェント | Web 組み込みエージェント / 知識グラウンディング(Work IQ・Foundry IQ・Fabric IQ) / AI Gateway ガバナンス | [references/foundry-agent.md](references/foundry-agent.md) |
| Code Apps × Foundry Prompt Agent | API の Public 公開が禁止されていなければ、Entra ID 認証で保護した Public API を既定とする。追加のセキュリティ制御は要件に応じて選択可能 | [references/foundry-agent-code-apps.md](references/foundry-agent-code-apps.md) |
| MCP Server（Azure Functions） | 社内データを Copilot Studio エージェントへ公開する自前 MCP Server | [mcp-server スキル](../mcp-server/SKILL.md) |
| 短期トークン発行（トークン ブローカー） | ブラウザから Azure サービスへ直結する（WebSocket 等）ための短期トークンを、Managed Identity で発行してカスタム コネクタ経由で渡す | [references/token-broker.md](references/token-broker.md) |
| Azure target / App Service 配備 | 同一 tenant の subscription 解決、既定 Edge ログイン、plan→apply→resume、安全な ZIP 配備 | [references/azure-target-and-deploy.md](references/azure-target-and-deploy.md) |
| Azure完成アプリテンプレート | Functions / React などの完成アプリをScaffoldし、基盤へ接続してE2E・deployまで進める | [azure-apps スキル](../azure-apps/SKILL.md) |

> 新しいリファレンスは `references/<topic>.md` として追加し、この表と参考リンクに1行足す。

---

## Web サイトの UI / デザインの参照方針

Azure 上で Web サイト/フロントを作る際、UI は**新規に定義せず、この開発標準の共通デザイン言語と既存実装を参照**する。

| 対象 | 参照先 |
|---|---|
| **デザイン言語（トークン/配色/UX選定）** = 単一ソース | [standard: デザイン言語](../standard/references/design-language.md) |
| **内部向け業務システム**の実装（React / shadcn/ui + Tailwind v4） | [code-apps デザインパターン](../code-apps/references/design-pattern.md) / [テンプレート](../code-apps/references/design-templates.md) |
| **外部向けポータル / 公開サイト**の実装 | [power-pages デザインパターン](../power-pages/references/design-pattern.md) / [テンプレート](../power-pages/references/design-templates.md) |

> 配色/トークンは **standard のデザイン言語**を単一ソースとする。用途（内部業務 or 外部公開）で参照する実装を切り替える。
> Web 配信のセキュア構成は [references/secure-website.md](references/secure-website.md) を併用する。

### Azure 固有の UI 適応メモ（独自パレットは持たない）
- **フォント/CSP**: Azure(SWA/App Service) は Code Apps の「Google Fonts 禁止/フォント固定」制約が**無い**。カスタム Web フォント/可変フォントを使用可。
- **モーション/SEO/パフォーマンス**: 公開サイトではアニメーション・メタ/OGP・Core Web Vitals 最適化等、内部業務基準を超えた要素を採り入れてよい。
- **公開マーケ/LP 系**: デザインはホスティング非依存のため [power-pages](../power-pages/references/design-pattern.md) のパターンを流用する。

---

## ワークフロー（正常系）

### Step 1: リファレンスアーキテクチャを選定する
1. ユーザー要件を確認し、上のメニューから該当リファレンスを選ぶ。
2. 該当が無ければ、要件に近い構成を `references/` から選び、差分を明示する。

### Step 2: 事前確認で「Sure」にする
1. [references/preflight-checklist.md](references/preflight-checklist.md) を上から確認する。
2. `TENANT_ID` / `AZURE_TENANT_ID` に対する Azure subscription を
   [target 解決](references/azure-target-and-deploy.md)で一意に決める。`az account list --all` に
   既存 cache があれば `--select` だけを使い、無い場合だけ `--authenticate` で既定 Edge を開く。
   別 tenant の active subscription をそのまま使わず、複数 candidate は subscription ID を明示する。
3. 特に **強制ポリシーの対象リソース型**（ストレージのみか、コンピュートも含むか）を確定する。API の Public 公開が禁止されていなければ、Entra ID 認証・認可で保護した Public API を既定とし、追加のセキュリティ制御は要件に応じて提案する。
4. **公式仕様は Microsoft Learn MCP**（`microsoft_docs_search` / `microsoft_docs_fetch`）で裏取りし、推測を残さない。

### Step 3: MFA 認証済みセッションを確保する
1. 組織が ARM 書込に MFA を要求する場合、`scripts/ensure_az_mfa.ps1` で MFA 済みトークンを確保する。
2. トークンの `amr` に `mfa`/`rsa` が含まれることを確認（`amr=pwd` は未 MFA で書込不可）。

### Step 4: インフラを段階構築する
1. Private Link 構成では `scripts/setup_private_endpoint.ps1` を **段階（Stage）実行**する（ポリシーでの失敗を切り分けるため）。
2. 同構成では VNet/サブネット → Private DNS → Private Endpoint → バックエンドストレージ → コンピュート（VNet 統合・**MI デプロイ認証を作成時に指定**）→ RBAC → アプリ設定 → フロント連携 の順。別の構成は選定したリファレンスに従う。
3. パラメータは引数か `.env`（[references/.env.example](references/.env.example)）から取得する。
4. Azure 上のトップレベル Web / SPA が自前で Entra 認証する場合は、[ブラウザ認証標準](references/browser-auth.md)と同梱テンプレートを使う。対話認証は **同一タブの `loginRedirect`** を既定とし、起動時に `initialize` → `handleRedirectPromise` の完了を待ってから保護 API / ルーターを開始する。API スコープの access token とサーバー側認可を維持する。ホスト認証を使う Code Apps、Easy Auth / BFF、埋め込みは同資料の適用範囲に従う。

### Step 5: アプリをデプロイする
1. Functions の大容量デプロイは企業ネットワークでリセットされるため、CI からデプロイする（`scripts/deploy_functionapp.yml`）。
   App Service ZIP は build / dependency install を事前に済ませ、[安全な App Service 配備](references/azure-target-and-deploy.md)
   の `plan → apply → resume` と `deploy_app_service_zip.py` を使う。
2. `az webapp deploy` の `502` / timeout は状態不明として扱い、同じ ZIP を自動再送しない。
   deployment history から新しい ID を read-back してそのまま resume し、見つからなければ停止する。
3. 非公開ストレージのコンテンツ配信は、ブラウザ直アクセスではなく **API プロキシ（HTTP Range 対応）**を使う（詳細は各リファレンス）。
4. 自前 MSAL SPA はデプロイ前に `node .github/skills/azure-infra/scripts/check_browser_auth.mjs --project <APP_DIR> --auth-file src/auth.ts --callback-file public/auth-callback.html` を実行する（既存アプリは入口ファイルを指定）。静的チェックの合格と実際のログイン成功は分けて記録する。

### Step 6: 検証する
1. 未認証で保護エンドポイントが `401` を返す（配信・認証保護の確認）。
2. 認証後に対象の操作が成功する。Private Link 構成では **Private Endpoint 経由**で到達したことも確認する。
3. HTTP Range を提供する構成では、Range 要求に `206` + `Content-Range` を返す。
4. [ブラウザ自動化方針](../standard/references/browser-automation.md)に従い、起動前に
  `AskUserQuestion` で Edge プロファイルを確認してから、ブラウザ E2E を
  **VS Code 統合ブラウザ**で自動化する（Playwright 単体・MCP は使わない）。
5. 自前 MSAL SPA は本人がサインイン / MFA を操作し、**同一タブで復帰 → 保護 API が `200` → 許可された役割の画面表示**まで確認する。未認証の `401`、モックや CLI トークンによる `200` だけで対話認証を完了扱いにしない。未確認なら未検証と明示する。

### Step 7: クリーンアップとセキュリティ
1. 旧「公開切替」自動化（Automation runbook / スケジュール / CI）は不要かつ無効のため削除する。
2. シークレットは env / Key Vault 参照で管理し、コミットしない。一時ファイル・認証キャッシュは `.gitignore`。
3. 露出したシークレットはローテーションする。

---

## 参考リンク
- [セキュアな Web × ストレージ構成](references/secure-website.md)
- [Web / SPA のブラウザ認証標準](references/browser-auth.md)
- [Microsoft Foundry エージェント開発](references/foundry-agent.md)
- [事前確認チェックリスト](references/preflight-checklist.md)
- [同一テナント Azure target と App Service 配備](references/azure-target-and-deploy.md)
- [異常系・トラブルシュート](references/troubleshooting.md)
- [パラメータ定義（.env.example）](references/.env.example)
