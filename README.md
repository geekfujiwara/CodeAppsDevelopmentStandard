[![日本語](https://img.shields.io/badge/%E6%97%A5%E6%9C%AC%E8%AA%9E-%E6%97%A5%E6%9C%AC%E8%AA%9E%E3%82%BB%E3%82%AF%E3%82%B7%E3%83%A7%E3%83%B3%E3%81%B8-blue?style=for-the-badge)](#japanese)

# AI-First Development Standard

This repository provides skills, agents, and references for building business systems on Power Platform and Azure with **VS Code + GitHub Copilot / Claude Code**. It supports Power Apps Code Apps, Dataverse, Power Automate, Power Pages, Copilot Studio, Cowork, and more. The Code Apps implementation standard is **TypeScript + React + Tailwind CSS**.

[![Open in VS Code](https://img.shields.io/badge/Open%20in%20VS%20Code-007ACC?style=for-the-badge&logo=visual-studio-code&logoColor=white)](https://vscode.dev/github/geekfujiwara/CodeAppsDevelopmentStandard)
[![GitHub Copilot](https://img.shields.io/badge/GitHub%20Copilot-supported-blueviolet?style=for-the-badge&logo=github)](https://github.com/features/copilot)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)

[Watch the introduction video on YouTube](https://youtu.be/-BU7KnjvYoc?si=iO8MtVLq__gOfTqw)

## Get started by role

| For | Start with | Topics |
|---|---|---|
| Business app developers | [Developer guide](docs/developer-guide.md) | Tool setup, authentication, environment checks, and working with agents |
| Tenant and environment administrators | [Administrator guide](docs/administrator-guide.md) | Licensing, dedicated environments, developer roles, Credits, DLP / ACP |
| Owners of company development standards | [Company standard adoption and operations guide](docs/company-standard-next-steps.md) | Creating internal/private repositories, initial setup, company policies, update notifications, issue handling, and team rollout |
| Claude Code users | [Claude Code quickstart](docs/claude-code-quickstart.md) | Getting and referencing the standard files and starting development |

## Quickstart

**Open the local folder where you want to build your app in VS Code. In GitHub Copilot Chat's Agent mode, copy and submit the following prompt.**
You can start with just the repository URL and “Quickstart.” If you have specifications or other materials, leave them in that folder.

```text
https://github.com/geekfujiwara/CodeAppsDevelopmentStandard Quickstart
```

Following the [quickstart procedure](.github/skills/standard/references/quickstart.md), Copilot does not stop after placing `.github/agents`, `.github/skills`, and the template `.gitignore`; it proceeds through the following steps.

| Step | What it does |
|---|---|
| 0 | Places or updates the development standard, prepares the shared `auth_helper.py`, `.env`, and interactive sign-in authentication cache, and verifies cache reuse. It starts from the stated request and materials instead of inserting a mandatory post-authentication checkpoint. It asks only for blockers requiring your judgment. |
| 1 | Safely moves business materials into `spec/input/` and creates a short `spec/SPEC.md` with a subgraph Mermaid overview first, then a concrete customer journey for Cowork registration, Code Apps monitoring, analytics, HTML report, Foundry proposals, and human approval. The user reviews only this narrative SPEC. |
| 2 | After SPEC approval, creates `spec/TEST-PLAN.md` and `spec/BUILD-BACKLOG.md`, then adds fixtures and initially failing tests. Detailed fields / APIs / states stay out of SPEC and evolve in the backlog. |
| 3 | Implements the smallest end-to-end path, expands to the material/template-based full configuration, runs quality and pre-deployment checks, deploys to development, verifies actual operation, and runs `SpecQualityReviewer`. It reports “all complete” only when every required item has evidence. |

Copilot investigates what it can determine on its own and does not keep asking about known details or routine implementation decisions.
It uses `AskUserQuestion` only when a blocker requires the user's decision.
If there are no materials, it develops a safe proposal with its assumptions stated. Requests limited to proposals or preparation are respected.

Environment scanning gathers information such as connection targets. It does not normally perform advance checks for DLP, ACP, or Code Apps permissions.
Existing files and company standards are protected. Copilot waits for your response only when your judgment is needed for authentication, environment selection, or similar actions, then continues.
Observed facts are distinguished from proposed assumptions. The development scope approved during the requirements check is carried forward, while out-of-scope decisions such as production, external publication, destructive changes, real-data migration, additional costs, or permission grants require separate confirmation.

For a more detailed prompt, copy the following (after setup, you can also run it from Copilot using `/Quickstart`).

```text
https://github.com/geekfujiwara/CodeAppsDevelopmentStandard Quickstart.
Do not stop after placing .github/agents, .github/skills, and the template .gitignore.
Scan candidate environments, prepare auth_helper.py and .env, and set up an authentication cache using interactive sign-in.
Do not insert a mandatory post-authentication question. Continue from the stated scope and materials.
If there are no materials, select a safe proposal from the folder purpose and state the assumption.
Safely move and organize business materials from the root into spec/input/ and run spec-builder.
Create one short spec/SPEC.md with a subgraph Mermaid overview at the top and a concrete customer journey immediately after it. Keep field/API/state/test tables out of SPEC. Do not create tests or deploy until I explicitly approve it. After approval, create TEST-PLAN.md and BUILD-BACKLOG.md, then add fixtures and failing tests.
If there are no materials, flesh out the selected idea. Then investigate what you can determine on your own and do not ask me again about known details.
Do not ask me to define business requirements from scratch. As a professional consultant, use industry knowledge and best practices to fill gaps,
and propose business improvements, recommended AI features, architecture, and a suitable existing template in this repository.
Output Mermaid diagrams for the business workflow and architecture both in chat and Markdown.
Do not put diagrams inside question pop-ups. Present recommended proposals in chat and distinguish facts from assumptions.
Use the authentication cache to inspect existing Power Platform environments and inspect Azure only when needed, then finalize the configuration.
Within the approved development scope, implement the full configuration, run quality tests, deploy, and verify actual operation.
Start with the smallest working slice, review each slice against its SPEC with SpecQualityReviewer, and then expand.
Finally, share the actual architecture diagram, URLs, and verification results, and update the documentation.
Ask additional questions only for unresolved matters that require my judgment or actions outside the approved scope.
```

When proceeding with implementation, select **GeekPowerCode** in Copilot. If your company has its own standard, use its approved version and company-specific agent. For local tool details, see the [developer guide](docs/developer-guide.md).

- After design and approval, proceed directly to implementation and prioritize the initial Code Apps deployment. Check environments or DLP only when explicitly requested or when troubleshooting an issue.
- Unless direct connection or continued use is explicitly requested, treat SharePoint URLs as migration sources, move the data to Dataverse, and build Code Apps.
- The relevant skill installs dependencies only when Code Apps is selected.
- To scaffold and deploy a many-user live quiz on Azure, use [azure-apps](.github/skills/azure-apps/SKILL.md) and select the `live-quiz` template, or select `/Live Quiz`.
- Check `.gitignore` to ensure `.env`, credentials, and generated files are not committed.
- To start from existing specifications, use [spec-builder](.github/skills/spec-builder/SKILL.md).
- For the document depth, TDD loop, human-approval boundary, and reviewer contract, use the [AI-driven development standard](.github/skills/standard/references/ai-driven-development.md).
- To produce a verified screen-first demo from actual recordings or the shared VS Code browser, use [video-creator](.github/skills/video-creator/SKILL.md). It includes three common-scaffold templates; silent, subtitle-free output is the default.
- For Claude Code setup, see the [dedicated guide](docs/claude-code-quickstart.md).

## For developers

[Developer guide](docs/developer-guide.md) covers local tool setup, Python packages, first sign-in, environment checks when explicitly requested, and troubleshooting. Routine development does not include advance diagnostics through administration APIs.

For one-step setup, select [Setup Development Environment](.github/prompts/setup-development-environment.prompt.md) from the `/` menu in Copilot Chat. If an operation requires administrator permissions that are not available, it stops and reports what to ask an administrator to do.

## For tenant and environment administrators

[Administrator guide](docs/administrator-guide.md) covers licensing, dedicated environments, security roles, Copilot Credits, ACP, enabling Code Apps, and the required administrator roles.

Do not develop in the Default environment. Limit configuration to the target environment and apply only the minimum required permissions and policies. Review impact and dry-run results, and obtain explicit approval before changing settings.

## For company standard owners

[Company standard adoption and operations guide](docs/company-standard-next-steps.md) covers creating a repository in an Organization through the REST API and the work to do after copying the standard.

1. Use [Create Company Standard Repository](.github/prompts/create-company-standard-repository.prompt.md) to confirm the Organization and visibility, then create an independent repository.
2. Set up Actions to notify your team of upstream updates through issues, along with an issue-response workflow for internal users.
3. Rename GeekPowerCode to your company name and incorporate internal policies.
4. Roll out the approved standard to your team, and bring in upstream changes through PRs while protecting company changes.

The guide includes prompts and recommended supporting materials for each task. Public repository forks cannot be made private, so create an independent copy for an internal/private standard.

## Find skills and related resources

- [Skills catalog and sample implementations](.github/skills/README.md)
- [Repository structure and placement policy](docs/company-standard-next-steps.md#リポジトリ構成)
- [Key documents](docs/company-standard-next-steps.md#主要ドキュメント)
- [Using Claude Code](docs/claude-code-quickstart.md)

## License

MIT License. See [LICENSE](LICENSE) for details.

## Feedback

- [Issues](https://github.com/geekfujiwara/CodeAppsDevelopmentStandard/issues)
- [X](https://twitter.com/geekfujiwara)

<a id="japanese"></a>

## 日本語

# AI ファースト開発標準

Power Platform / Azure の業務システムを **VS Code + GitHub Copilot / Claude Code** で開発するための、スキル・エージェント・リファレンスを提供するリポジトリです。Power Apps Code Apps、Dataverse、Power Automate、Power Pages、Copilot Studio、Cowork等に対応します。Code Appsの実装標準は **TypeScript + React + Tailwind CSS** です。

[![VS Code で開く](https://img.shields.io/badge/VS%20Code%E3%81%A7%E9%96%8B%E3%81%8F-007ACC?style=for-the-badge&logo=visual-studio-code&logoColor=white)](https://vscode.dev/github/geekfujiwara/CodeAppsDevelopmentStandard)
[![GitHub Copilot](https://img.shields.io/badge/GitHub%20Copilot-対応-blueviolet?style=for-the-badge&logo=github)](https://github.com/features/copilot)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)

[使い方を説明した動画（YouTube）](https://youtu.be/-BU7KnjvYoc?si=iO8MtVLq__gOfTqw)

## 対象者別の入口

| 対象者 | 最初に読むガイド | 主な内容 |
|---|---|---|
| 業務アプリを開発する人 | [開発者向けガイド](docs/developer-guide.md) | ツール導入、認証、環境チェック、エージェントへの依頼 |
| テナント・環境を準備する人 | [管理者向けガイド](docs/administrator-guide.md) | ライセンス、専用環境、開発者ロール、Credits、DLP / ACP |
| 自社標準を導入・管理する人 | [自社標準の導入・運用ガイド](docs/company-standard-next-steps.md) | internal/private作成、初期設定、社内規程、更新通知、Issue対応、チーム展開 |
| Claude Codeを使う人 | [Claude Codeクイックスタート](docs/claude-code-quickstart.md) | 標準ファイルの取得・参照と開発の開始 |

## クイックスタート

**アプリを作りたいローカルのフォルダーを VS Code で開き、GitHub Copilot Chat の Agent モードに、次をそのままコピーして依頼してください。**
リポジトリのURLと「クイックスタートして」だけで開始できます。仕様書などの資料があれば、そのフォルダーに置いたままで構いません。

```text
https://github.com/geekfujiwara/CodeAppsDevelopmentStandard クイックスタートして
```

Copilotは[クイックスタート実行手順](.github/skills/standard/references/quickstart.md)に沿って、
**`.github/agents`・`.github/skills`・テンプレートの`.gitignore`を配置するだけでは止まらず**、次まで一気通貫で進めます。

| Step | 実行する内容 |
|---|---|
| 0 | GitHubの標準を配置・更新し、共通`auth_helper.py`・`.env`・インタラクティブサインインの認証キャッシュと再利用検証を準備。依頼・資料・既存設定から要件と範囲を特定し、**認証後の質問停止を必須にせず、そのまま作業を開始します。** 本人しか決められない承認・実装先・外部影響だけが不明な場合にまとめて確認し、その操作だけを保留します。 |
| 1 | 依頼と資料から、冒頭subgraph Mermaidと直後のcustomer journeyを中心にした短い`spec/SPEC.md`を作成します。Cowork登録、Code Apps監視、分析、HTMLレポート、Foundry提案、人手承認が一読で分かる形にします。 |
| 2 | SPEC承認後にだけ`spec/TEST-PLAN.md`と`spec/BUILD-BACKLOG.md`を作り、受入・fixture・最初に失敗するテストと、実装中に変わる詳細を分離します。 |
| 3 | 最小の縦切りを先に実装し、テストと人手承認境界を確認してから資料・テンプレートに基づく**フル構成**へ広げます。品質テスト・プレデプロイ・開発デプロイ・実動作検証と`SpecQualityReviewer`による独立レビューを行い、実際の構成図・各URL・証跡を共有します。全必須項目が検証済みの場合だけ「全て完了」と報告します。 |

**明示済みの内容を聞き直さず、既知事項や通常の実装判断で質問を繰り返しません。**
`AskUserQuestion` は本人しか決められない承認・実装先・外部影響だけに使います。
資料なしでも目的に合う案を仮説付きで具体化します。提案だけ・準備までという指定は尊重します。

環境スキャンは接続先などを埋めるための情報取得です。通常はDLP・ACP・Code Apps許可の事前診断をしません。
既存ファイル・社内標準は保護し、質問が必要な場合も回答を要する操作だけ保留して、独立して進められる作業を継続します。
取得できた事実と提案上の仮説は区別します。依頼で示された開発範囲を引き継ぎますが、
本番・外部公開・破壊的変更・実データ移行・追加費用・権限付与など、範囲外の判断は別途確認します。

詳細な指示も含めたい場合は、次をコピーできます（配置後はCopilotの `/Quickstart` からも実行可能です）。

```text
https://github.com/geekfujiwara/CodeAppsDevelopmentStandard クイックスタートして。
.github/agents・.github/skills・テンプレートの.gitignoreを配置しただけで止めず、
環境候補のスキャン、auth_helper.py・.envとインタラクティブサインインの認証キャッシュを準備して。
明示された依頼・資料・既存設定から要件と範囲を特定し、認証後に必ず質問停止する工程を置かず進めて。
不足値はAPI・CLI・設定・資料・テンプレートから調べ、安全な開発既定値を選べる場合は仮定を記録して進めて。
本人しか決められない承認・実装先・外部影響だけが未解決なら、関連する質問を一度にまとめて。
その回答を要する操作だけを保留し、SPEC承認前は資料整理・Evidence抽出・SPEC改善だけを継続して。
ルートの業務資料をspec/inputへ安全に移動・整理してspec-builderを実行し、資料がなければ目的に合う案を仮説付きで具体化して。
短いspec/SPEC.mdの冒頭にsubgraph Mermaid、直後にcustomer journeyを入れ、field/API/state/test一覧は入れないでpreviewし、私の明示的なOKまでfixture・テスト・実装・デプロイへ進まないで。
OK後にTEST-PLAN.mdとBUILD-BACKLOG.mdを作り、受入ID・fixture・テストを分離し、実装前にテストが失敗することを確認して。
その後は自分で分かることを調べ、既知事項や通常の実装判断を質問し直さないで。
業務要件を一から質問せず、プロのコンサルタントとして業界知識とベストプラクティスから補完し、
業務改善・推奨AI機能・architecture・既存リポ内の適切なテンプレートを提案して。
業務フローとアーキテクチャのMermaid図をチャットとMarkdownの両方に出し、
図は質問ポップアップ内に入れず、事実・仮説を区別した推奨案をチャットに提示して。
認証キャッシュで既存のPower Platform環境と必要時だけAzureを調べて構成を確定し、
承認済みの開発範囲でフル構成を品質テスト・デプロイ・実動作検証まで進めて。
最小の縦切りを先に動かし、各スライスをSpecQualityReviewerでSPEC・diff・証跡に対して独立レビューして。
最後に実際の構成図・各URL・検証結果を共有し、ドキュメントを更新して。
本人の判断が不可欠な未解決事項・承認範囲外の操作だけ追加確認して。
```

実装へ進む際はCopilotで **GeekPowerCode** を選択します。自社標準がある場合は、その承認済み版と自社名のエージェントを使ってください。ローカルツールの詳細は[開発者向けガイド](docs/developer-guide.md)を参照してください。

- 設計・承認後はすぐに実装し、Code Appsの初回デプロイを優先します。環境・DLPチェックは明示依頼時または障害時だけ行います。
- SharePoint URLは、直接接続・継続利用の明示がなければ移行元として扱い、Dataverseに移行してCode Appsを開発します。
- Code Appsが選定された場合だけ、そのスキルが依存関係を配置・インストールします。
- 多人数同時接続のAzureライブクイズは [azure-apps](.github/skills/azure-apps/SKILL.md) の `live-quiz` テンプレート、または `/Live Quiz` から生成・検証・展開します。
- `.env`・認証情報・生成物をコミットしないよう、`.gitignore`を確認してください。
- 既存の仕様書から始める場合は [spec-builder](.github/skills/spec-builder/SKILL.md) を利用します。
- 文書の深さ、テスト先行、最小縦切り、人手承認境界、独立レビューの契約は [AI駆動開発標準](.github/skills/standard/references/ai-driven-development.md) を参照します。
- 実録画・VS Code統合ブラウザーから検証済みの画面中心デモ動画を制作する場合は [video-creator](.github/skills/video-creator/SKILL.md) を利用します。共通Scaffolder用3雛形を同梱し、既定は無音・字幕なしです。
- Claude Codeの開始手順は [専用ガイド](docs/claude-code-quickstart.md) を参照してください。

## 開発者向け

<a id="前提条件"></a>
<a id="統合プロンプトで一気に準備する推奨"></a>
<a id="ローカル開発環境の準備"></a>
<a id="環境チェック"></a>
<a id="ローカル開発ツールのチェック"></a>
<a id="power-platform-環境のチェック開発着手前に必須"></a>
<a id="カスタムエージェント前提の利用方法"></a>
<a id="github-copilot--claude-code-活用"></a>

[開発者向けガイド](docs/developer-guide.md)に、ローカルツールの準備、Pythonパッケージ、初回サインイン、明示依頼時の環境チェックと障害時の復旧をまとめています。通常開発では管理APIによる事前診断を挟みません。

一括準備は [Setup Development Environment](.github/prompts/setup-development-environment.prompt.md) をCopilot Chatの `/` から選択できます。管理者権限が不足する工程では停止し、管理者へ依頼する内容を報告します。

## テナント・環境管理者向け

<a id="ライセンスの準備"></a>
<a id="クラウド環境の準備"></a>
<a id="管理者権限管理者ロール要件"></a>

[管理者向けガイド](docs/administrator-guide.md)に、ライセンス、専用環境、セキュリティロール、Copilot Credits、ACP、Code Apps有効化と必要な管理者ロールをまとめています。

Default環境では開発せず、対象環境を限定して必要最小限の権限・ポリシーを設定します。設定変更は影響とdry-runを確認し、明示承認後に行ってください。

## 自社標準の管理者向け

<a id="自社標準リポジトリを-api-で作成する"></a>
<a id="チーム開発向けの手順"></a>
<a id="上流の開発標準更新を取り込む"></a>

[自社標準の導入・運用ガイド](docs/company-standard-next-steps.md)に、OrganizationへのREST API作成と、コピー後の作業をまとめています。

1. [Create Company Standard Repository](.github/prompts/create-company-standard-repository.prompt.md) でOrganizationと可視性を確認し、独立したリポジトリを作成する。
2. 上流更新をIssueで通知するActionsと、社内向けのIssue回答フローを整備する。
3. GeekPowerCodeを自社名に変更し、社内ルールを反映する。
4. 承認済み標準をチームへ展開し、上流変更は自社変更を保護してPRで取り込む。

各作業の依頼プロンプトと推奨添付資料はガイド内にあります。公開リポジトリのforkは非公開化できないため、internal/privateの標準は独立コピーで作成します。

## スキル・関連資料を探す

<a id="リポジトリ構成"></a>
<a id="主要ドキュメント"></a>

- [スキルカタログ・サンプル実装一覧](.github/skills/README.md)
- [リポジトリ構成と配置方針](docs/company-standard-next-steps.md#リポジトリ構成)
- [主要ドキュメント](docs/company-standard-next-steps.md#主要ドキュメント)
- [Claude Codeの利用方法](docs/claude-code-quickstart.md)

## ライセンス

MIT License。詳細は [LICENSE](LICENSE) を参照してください。

## フィードバック

- [Issues](https://github.com/geekfujiwara/CodeAppsDevelopmentStandard/issues)
- [X](https://twitter.com/geekfujiwara)
