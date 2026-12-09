# Fabric IQ を Copilot Cowork へ接続する

## 使う場面

- Fabric / Power BI の統制済み分析を Cowork で質問したい
- KPI を要約し、メール・文書・会議・定期レビューへつなぎたい
- Ontology と Cowork を同じ semantic model 上で使うデモを作る

Fabric IQ plugin は Copilot Cowork に既定であり、カスタム MCP connector や Entra アプリ登録を追加しない。

## 現行の接続経路

1. Power BI report を Cowork の `+` から Attach する
2. Power BI report URL を貼る
3. アクセス可能な report を名前で指定する

Cowork は Power BI report と、その背後の semantic model をサインイン利用者として照会する。
item permission、Build/Read、Power BI RLS、sensitivity label が引き継がれる。

## 直接接続できないもの

- Ontology item
- Lakehouse / Eventhouse / SQL Database item
- Fabric Data Agent
- Power BI Dashboard
- Paginated (RDL) report
- semantic model の直接名参照
- report / dashboard / semantic model の share link

Ontology を一緒に使う場合は、semantic model から Ontology を生成し、同じ semantic model を使う Power BI report を
Cowork の入口にする。Foundry Agent Service から Ontology MCP へ直接接続する構成は Cowork の標準経路ではない。

## テナント前提

- 対象利用者に Copilot Cowork のアクセスと使用量課金が有効
- Power BI report と underlying semantic model の Read 権限
- Microsoft 365 admin: `Fabric data available in M365 Copilot`
- Fabric admin: `Share Fabric data with your Microsoft 365 services`（report 名・Attach の discovery に利用。off でも URL や report 名の直接参照は可能）
- DLP は Cowork の現行制約を確認し、権限だけで代替しない

## 回答と外部 action の境界

Cowork の data answer には現在、元 Power BI report / semantic model への citation が自動で付かない。
メール・文書・会議・定期配信へ進む前に、元 report を開いて件数・金額・期間・filter を確認する。

- 数値回答は候補
- draft を作ることと送信は分ける
- AI は外部送信を自動確定しない
- RLS と item permission が効いた利用者で E2E を実行する

## 検証プロンプト

```text
この Power BI レポートから、指定期間の売上、件数、上位製品を要約してください。
元レポートで確認できる値だけを使い、推定値は出さないでください。
```

続けて:

```text
この結果を営業レビューの1ページ下書きにしてください。
送信・共有・会議登録はせず、下書きだけを作ってください。
```

## 参考

- [Fabric IQ in Copilot Cowork](https://learn.microsoft.com/en-us/fabric/iq/connectors/cowork-overview)
- [Copilot Cowork overview](https://learn.microsoft.com/en-us/microsoft-365/copilot/cowork/get-started)
