---
name: Live Quiz
description: "テーマとAzure展開先を一度確認し、汎用ライブクイズのScaffold・検証・デプロイ・実動作確認まで進める"
agent: agent
---

このワークスペースで `.github/skills/azure-apps/SKILL.md` を読み、
`templates/live-quiz/` を選択して、管理者進行型のライブクイズをScaffoldして実運用可能な状態まで進めてください。

- 既存資料とAzure CLIで分かる値を先に調べ、クイズのテーマ、参加規模、Azure接続先、Resource Group、
  主管理者、許可Tenant / Domainだけをまとめて確認してください。
- 公開テンプレートから生成し、顧客資料・実UPN・Tenant / Subscription ID・トークン・既存問題・写真を
  公開標準リポジトリへコピーしないでください。実値は生成先のGit除外済み`.env`とOS保護認証キャッシュだけに置きます。
- 初回の計画承認後は通常判断で停止せず、Scaffold、問題下書き、公開境界検査、型チェック、
  単体・E2E・負荷試験、Azure `WhatIf`、展開、保護APIと実参加の検証まで進めてください。
- 対話サインイン、MFA、管理者同意、Tenant / Subscription / Resource Group、追加課金や削除など、
  本人しか決められない操作だけを保留し、未解決の部分だけを明示してください。
- 管理・発表・参加URL、Warm / Idle、再開方法、検証結果を返してください。
