# 公開境界と秘匿

## 公開できるもの

- プレースホルダー付きのSkill、prompt、Bicep、PowerShell、TypeScript
- 完全に架空の問題、画像、参加者、結果
- `.env.example` の非実値
- 対話認証・Azure CLI・DPAPI・Managed Identityの一般化した手順

## 公開しないもの

- access / refresh token、client secret、cookie、認証キャッシュ
- 実UPN、Tenant / Subscription / Object / Client ID
- 実Resource Group、Function、Storage、SignalR、Front Door、Log Analyticsの名前 / URL
- 顧客資料、社内資料、実問題・正解・参加者・回答・結果・写真
- 実運用のログ、BLOB、CSV、ブラウザストレージ

## 境界の実装

1. 生成先の `.env` と認証キャッシュはGitで追跡しない。
2. `PRIMARY_ADMIN_UPN` とTenant / Domain mapは実行時設定としてFunctionsへ渡す。
3. 表示名・短縮名・イベント名はScaffold変数でソース生成する。
4. Azure CLIはアプリ名ごとの隔離profileを使い、選択情報をWindows DPAPIで保護する。
5. `validate_public_boundary.py` を公開Skillと生成先の両方で実行する。
6. 既存のPrivate fileをpublic branchへコピーしない。公開前に`git diff --cached`と`git ls-files`を確認する。

## キャッシュ境界

Service Workerに保存できるのはHTML shell、ハッシュ付きJS / CSS、安全な選択肢素材だけ。
`/api/*`、Bearer token、本人情報、回答受領、管理状態、正解、解説、発表画像はキャッシュしない。
IndexedDBは暗号化問題パックと期限だけを保持し、復号済み問題はメモリ内だけに置く。
