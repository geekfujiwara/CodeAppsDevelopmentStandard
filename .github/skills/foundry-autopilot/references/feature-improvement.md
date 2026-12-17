# 既存 Foundry Autopilot の機能改善

機能追加・動作変更・不具合修正の標準手順。初回の Agent template 発行・採用は
[first-stage.md](first-stage.md) に従う。この手順は既存の採用済みインスタンスで行う。

1. **実 Teams で改修前を測る。** 合意済みの対象、本人の委任、テストデータ、成功条件を固定する。
   テストではツール名や内部 ID を文面に入れず、利用者の自然な会話・添付・追加依頼を再現する。
   既に記録があれば元の投稿を照合し、宛先への送信、文書作成・共有、招待などを再実行しない。
2. **原因を直し、回帰を追加する。** Teams → 評価Hub → Application Insights の同一操作を追う。
   仕事の意味・次の一手は生成AIと [Copilot SDK Harness](copilot-sdk-runtime.md) が扱い、
   コードは本人確認・認可・台帳・重複防止・結果の読み戻しを担当する。
   変更した権限境界と失敗時の挙動を回帰化し、静的不変条件と、合成データによる実 SDK の確認を通す。
3. **コードを配備する。** 一意なタグで [ACR ビルド](../scripts/build_autopilot_image.py) を実行し、成功した実 run の
   `outputImages` で対象リポジトリ・タグ・digest を照合する。生成済み `deploy.ps1` はその digest を指定して発行する。
   ビルドと発行を分ける場合は、そのタグを `AGENT_IMAGE_TAG`、`ACR_IMAGE_DIGEST` に出た値を `AGENT_IMAGE_DIGEST` に設定する。
   構成変更が不要な検証済み Agent template だけ、下のコード更新経路を使う。採用・アクセス境界・同意・既存ルーチンは変更しない。
4. **実 Teams で同じシナリオを検証する。** 新規のテスト依頼は、必要な副作用が承認済みで、重複しないことを確認してから送る。
   評価Hub の会話キー・元の依頼・実行版と、同じ操作の SDK 開始/完了・認可を照合する。
   依頼内容そのものは別に確認する。例えばファイルは形式・内容・同じ item と共有範囲、予定は予定表の同じイベント、
   チャット送信は対象会話への到達、預かり仕事は依頼元の台帳・進捗通知・完了根拠を読む。
   リンクの返信は受領の証跡であり、その人が開けた証跡とは別。
5. **確認結果を記録する。** 改修前の症状、ローカルと実 SDK の結果、active 版/digest、Teams が実行した版、
   実際に確認した結果を分けて記録する。不一致なら原因の修正から繰り返す。
   権限拒否・ポリシー拒否・送達不明を別経路や再送で回避しない。未確認の項目と必要な担当者を報告し、
   同じ許可範囲で並行して確認できる項目を進める。

```powershell
python <skill>\scripts\publish_foundry_autopilot.py --env .env --check
# --check 成功後。新規発行や構成変更には使わない。
python <skill>\scripts\publish_foundry_autopilot.py --env .env --execute --container-only --confirm-existing-template

# 自然な依頼は既存の Teams 1対1で送る。ここでは既に送られた投稿を読むだけ。
python scripts\verify_feature_improvement_live.py --env .env --execute `
  --message-id <original-message-id> --runtime-version <active-version> `
  --image-digest <digest> --require-bound-tool <tool-name> --exactly-once <tool-name> `
  --reply-contains <expected-text>
```

検証器は既存のオーナー専用委任と採用済み ID を読み戻し、チャットの作成・送信・再試行は行わない。
`--execute` を外すと計画だけ表示する。`--trace-evidence` は検証済み結果を示す定型ログにも使える。
終了コード `0` は **ターンの照合**、`1` は **不一致**、`2` は **未計測**。ターンの照合と業務成果の読み戻しが両方揃って初めて受入合格。
オーナー以外の挙動は同意済み本人のテストで確認し、別の人のチャットをオーナー権限で開かない。

Foundry の active 版と Teams セッションが動かす版は一致するとは限らない。古い版なら、まず該当の操作の
`AppRequests` / `AppDependencies` の session ID と進行中作業を確認する。通常はセッションを一括停止しない。
待機で解消しない場合も、個別の停止が承認され、対象を一意に照合でき、処理中でないと確認したテスト用 compute だけを対象にする。
会話履歴と他の利用者のセッションは保持する。

## リポジトリ境界

- **開発標準の公開リポジトリ**: 汎用のスキル、scaffold、合成テスト、再現手順だけを更新する。
- **個別実装の非公開リポジトリ**: 実装差分、配備版、検証の要約を管理する。実チャット・顧客資料・生成ファイル・リンク・生ログ・認証情報はコミットせず、承認された保管先に限定する。

標準に昇格する修正は、設定値を環境へ外出しし、Scaffold と既存プロジェクトの監査・更新の両方を検証する。
汎用化と差分の公開は [ALM](../../alm/SKILL.md) の検査を通す。
