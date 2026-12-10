# Azure Apps のテンプレート選定

`azure-apps` はAzure上の完成アプリを扱う製品Skillであり、用途別テンプレートを `templates/` に集約する。
テンプレートが増えてもSkillは増やさない。

## 所有境界

| 対象 | 所有者 |
|---|---|
| Azure Policy / Private Link / Managed Identity / RBAC / VNet / 診断 | `azure-infra` |
| Azure完成アプリのScaffold、UI、API、テスト、容量、配備後検証 | `azure-apps` |
| ライブクイズ固有の採点、チーム戦、SignalR、問題秘匿 | `azure-apps/templates/live-quiz/` |

## 選定

1. 依頼が「ライブで、多人数、管理者進行、同時接続、SignalR」を含むなら `live-quiz`。
2. 既存テンプレートが直接一致しない場合は、類似テンプレートとの差分と新規テンプレート追加の判断を記録する。
3. Code Apps、Power Pages、Managed RuntimeはAzureテンプレートへ無理に寄せず、各製品Skillを選ぶ。

## 新規テンプレートの契約

- `templates/<name>/scaffold.json`
- `templates/<name>/README.md`
- `templates/<name>/references/`
- 実行可能なローカル品質・E2E・公開境界テスト
- 必須環境値は `references/.env.example`
- `.env`、token、実tenant / subscription / UPN、顧客資料をテンプレートへ含めない
