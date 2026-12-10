# Fabric スキル トラブルシュート

## Ontology `relationships.tmdl` の update が `ALMOperationInvalidTmdlDefinition`

### 症状

`deploy_ontology.py --update` が 400 を返し、`relationships.tmdl` の先頭コメント行を
deserialize できないと報告する。

### 原因

Generation 2 Ontology の entity / property TMDL では `///` コメントを利用できるが、
物理 `relationships.tmdl` の relationship block 前へ TMDL doc comment を置くと
Fabric service が definition 全体を拒否する。

### 対処

- relationship の意味は `references/ontology-model.md` と entity relationship の名前 / synonym へ置く
- `relationships.tmdl` には comment を入れず、`relationship`・`isActive`・`fromColumn`・`toColumn` だけを出力する
- `build_ontology_definition.relationships_tmdl()` は通常系で comment 禁止を検証する

### 恒久対策

`test_ontology_definition.py` が生成した `relationships.tmdl` に `///` がないことを検証し、
`deploy_ontology.py` の full read-back 前に builder が失敗させる。

## Ontology Agent で作った関係の lineage tag が update 時に `NotFound`

### 症状

code-first definition を update すると、
`No element with lineage tag ... in EntityRelationships` または property 相当の `NotFound` が返る。

### 原因

Ontology Agent が追加した entity / property / relationship の lineage tag は、
repo 内で決定的に生成する tag と同値とは限らない。
`updateDefinition` は既存論理要素の tag を参照するため、別 tag へ置換すると失敗する。

### 対処

- update 前に getDefinition で現在 definition を取得する
- path・element kind・element name が一致する既存 element の lineage tag を生成 definition へ引き継ぐ
- 新規 element には repo の deterministic tag を維持する
- update 後はマージ済み expected definition と read-back を full compare する

### 恒久対策

`deploy_ontology.preserve_existing_lineage_tags()` を update の通常経路で毎回実行する。
`test_deploy_semantic_model.py` に Agent-generated tag を保持する回帰テストを置く。

## 同名 Ontology が複数あると別 item を更新する可能性がある

### 症状

同じ display name の Ontology が複数 workspace page に存在すると、名前だけの
`next(...)` 選択で意図しない item を update できる。

### 対処

- items API の continuation token / continuation URI を最後まで走査する
- display name が一意でなければ停止し、`--ontology-id` を要求する
- explicit ID を使った場合も display name が payload と一致することを確認する

### 恒久対策

`deploy_ontology.select_ontology()` と `list_ontologies()` を通常経路で使い、
重複名・2 ページ目・ID/name 不一致を unit test する。

## 同名 Semantic Model を先頭ページから誤って選択する

### 症状

同じ display name の semantic model が複数ある、または対象が continuation page にあると、
別 model を update するか、存在しないと誤判定して重複作成する。

### 対処

- `deploy_semantic_model.list_models()` で continuation token / URI を最後まで走査する
- display name が複数なら停止し、`--model-id` を要求する
- explicit ID の display name と `SemanticModel` type の一致を確認する

### 恒久対策

`deploy_semantic_model.select_model()` を update/create 両経路で使い、
duplicate・continuation URI・ID/name mismatch を unit test する。
