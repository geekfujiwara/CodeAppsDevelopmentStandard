# 建設営業 Cowork プラグイン

建設営業コックピットからコピーした依頼文をそのまま使えます。スキルが CRM の対象テーブル・列・参照先を補います。
接続と権限は **標準 Microsoft Dataverse プラグイン**の利用者本人の設定に従います。
この ZIP にカスタム MCP、コネクタ、OAuth 登録、環境 URL、資格情報、業務レコードは含めません。

| CRM の依頼 | 使用するスキル | できること |
|---|---|---|
| 案件ブリーフ・案件の打ち手 | [`construction-deal-prep`](skills/construction-deal-prep/SKILL.md) | 案件・発注者と接点を照合。明示承認後は次アクションだけ更新 |
| 営業日報・今週の活動 | [`sales-activity-sync`](skills/sales-activity-sync/SKILL.md) | 日報 KPI または未登録活動を分けて確認し、承認行だけ登録 |
| 入札準備レビュー | [`construction-bid-review`](skills/construction-bid-review/SKILL.md) | 対象案件の日報・資料から仕様、提出期限、見積などの不足を提示 |
| Teams 会議から案件振り返り | [`construction-case-review`](skills/construction-case-review/SKILL.md) | 受注・失注の要点を、CRM の履歴に表示できる形式で承認後に登録 |
| 受注目標までの打ち手 | [`target-gap-planner`](skills/target-gap-planner/SKILL.md) | 目標・受注・加重見込みを照合し、案件別の行動候補を提示 |
| 予測・障害レビュー、1on1 | [`manager-blocker-review`](skills/manager-blocker-review/SKILL.md) | 本人・直属チーム・組織の依頼範囲内で障害と支援案を提示 |

送信・投稿・予定作成・入札提出・ステージ変更・削除はこのプラグインの対象外です。

## ビルド

CRM のプロジェクトルートから、既存の Node.js/Vite と Python（PyYAML）を使います。

```powershell
python -B .\scripts\build_cowork_plugin.py
python -B -m unittest discover -s .\scripts -p test_cowork_plugin.py
```

`dist/construction-sales-cowork.zip` が生成されます。各スキルに同梱する
`references/crm-schema.md` は [Code Apps のスキーマ](../../src/crm/schema.ts) とビルド対象の
`VITE_PUBLISHER_PREFIX` から生成します。同じソリューションでも環境の変更時は、
メタデータとの照合・ビルド・受け入れをやり直してください。

## 配布と受け入れ

1. 最初は本人のみに
   [Microsoft 365 アプリパッケージとしてインストール](https://learn.microsoft.com/en-us/copilot/cowork/cowork-plugin-development#step-7-test)
   します。組織への配布は、対象ユーザーまたはグループを確定してから Microsoft 365 管理センターの **エージェント → ツール → プラグイン** で行います。
2. Cowork のプラグイン詳細に **建設営業 Cowork** と 6 スキルが表示され、プラグイン自身にはコネクタが無いことを確認します。
   管理者による割り当て済みの[標準 Microsoft Dataverse プラグイン](https://learn.microsoft.com/en-us/copilot/cowork/dataverse-plugin)を有効にし、
   Power Apps のセッション詳細に出る **Instance URL** と同じ環境に本人が接続します。このパッケージ側で新しい接続同意は不要です。
3. Cowork の**新しいタスク**に CRM の入札レビューの依頼文を貼り付け、対象の架空案件を指定します。
   `construction-bid-review` が選ばれ、標準 Dataverse のスキーマ確認と対象案件・日報の読み取りが行われることを確認します。
4. 日報案は同意前に CRM へ保存されないことを確認します。書き込みまでの受け入れは、承認されたテスト用レコードだけで行い、
   本人の承認カード、登録件数、CRM 画面での日報・KPI の読み戻しを確認します。
   プラグインのインストールや表示だけでは、自然なスキル選択や本番の権限を確認したことにはなりません。
