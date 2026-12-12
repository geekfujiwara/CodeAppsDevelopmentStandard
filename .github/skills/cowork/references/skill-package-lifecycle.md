# Cowork 業務スキルパッケージのライフサイクル

Cowork の `agentSkills` パッケージと、標準の Dataverse / Fabric IQ プラグインは別物として扱う。
業務パッケージがインストールされただけでは、スキルが有効化・選択・実行されたことを示さない。
完了は次の 5 状態を別々に read-back して判断する。

## 1. 状態モデル

| 状態 | 確認すること | 受入証跡 |
|---|---|---|
| packaged | ZIP root、manifest、`agentSkills[].folder`、frontmatter、include、secret、connector 数 | ZIP SHA-256、manifest version、skill 数、connector 数 |
| installed | title service の launchInfo が対象パッケージを返す | title ID、scope、blockStatus、launchInfo summary |
| enabled | Cowork Customize → Plugins の対象パッケージがオン | 画面 read-back または利用者が選んだ設定証跡 |
| connected | 標準 Dataverse / Fabric IQ など、実行に使うプラグインが本人で接続済み | 接続済み表示と新しい task での実ツール利用 |
| executed | 新しい task でスキルが選択され、承認・write・read-back が期待どおり | task ID、使用ツール、承認前 write 0、承認後変更、exact read-back |

`installed` を `enabled` の証拠にせず、`enabled` を `connected` の証拠にしない。
直接 MCP の疎通、ZIP 検査、Connected 表示だけで完了にもせず、最後に新しい Cowork task を使う。

## 2. skill-only パッケージ

標準 Dataverse プラグインを使う業務パッケージは、`agentConnectors` を空にする。
`agentSkills[].folder` は `./skills/<skill-name>` を使い、folder 名と
frontmatter の `name` を一致させる。`id` だけでスキルを表さない。

```json
{
  "manifestVersion": "1.29",
  "agentSkills": [
    { "folder": "./skills/approval-assist" }
  ]
}
```

ZIP には `.env`、未展開 `<!-- include: -->`、OAuth placeholder、実テナント URL、実メール、
顧客データ、原文文書を含めない。業務参照は tenant で実行時にメタデータ取得した
論理名だけを sanitized reference として持つ。

```powershell
python .github/skills/cowork/scripts/build_skill_package.py `
  --plugin-root <plugin-root> --output dist/<package>.zip
```

## 3. 個人インストール

組織公開の前に、作成者本人へ先にインストールする。
ZIP の事前検証、plan hash、apply、poll、launchInfo read-back を 1 つの経路にする。

```powershell
python .github/skills/cowork/scripts/install_agent_package_personal.py `
  install --package dist/<package>.zip

python .github/skills/cowork/scripts/install_agent_package_personal.py `
  install --package dist/<package>.zip `
  --expected-hash <PLAN_HASH> --apply `
  --evidence-out spec/evidence/cowork-install.json

python .github/skills/cowork/scripts/install_agent_package_personal.py `
  status --title-id <TITLE_ID> `
  --evidence-out spec/evidence/cowork-install-status.json
```

`launchInfo` は name、version、developer、scope、blockStatus、skill 数、connector 数を
パッケージと照合する。インストール証跡に `enabled / connected / executed` がまだ空でも、
後工程として明示する。

Title API の追加認証が state mismatch またはタイムアウトしたときだけ、ログイン済み
Cowork → Plugins → Add → Upload → `Only you` をフォールバックにする。
ZIP の dry-run hash と検証結果は UI upload の前後で変えない。UI upload が同じmanifest IDでも
新しい title ID を作る場合があるため、version を read-back し、旧 title を無効化して
スキルの二重選択を防ぐ。削除はpublish先や既存利用者を確認してから行う。

## 4. 有効化・接続・実行

1. Cowork → Customize → Plugins で業務パッケージを追加し、対象スキルを有効化する。
2. Fabric 分析なら Fabric IQ の report、Dataverse write なら Microsoft Dataverse
   標準プラグインを本人で接続する。skill-only ZIP に connector を重複登録しない。
3. 新しい task を作り、スキルの trigger 語と合成 fixture を入力する。
4. 読み取り前に実 table metadata を確認する。write は preview と対象を提示し、
   承認後に 1 件だけ変更する。
5. version、before / after、audit、Code Apps への反映を read-back する。
6. external send、予算承認、会計登録はこの検証に含めない。

## 5. 証跡の最小スキーマ

```json
{
  "package": {
    "manifestId": "<manifest-id>",
    "version": "<semver>",
    "sha256": "<zip-sha256>",
    "agentSkills": 1,
    "agentConnectors": 0
  },
  "installation": {
    "titleId": "<title-id>",
    "scope": "Personal",
    "blockStatus": null
  },
  "lifecycle": {
    "packaged": true,
    "installed": true,
    "enabled": true,
    "connected": true,
    "executed": true
  },
  "task": {
    "id": "<cowork-task-id>",
    "skillSelected": true,
    "previewShown": true,
    "approvalShown": true,
    "writes": 1,
    "readBack": "match",
    "externalSends": 0
  }
}
```

title ID、task ID、package hash は案件の証跡としてローカルに保存できる。
公開 Standard の本文・template・sample・reference には実値をコピーしない。
