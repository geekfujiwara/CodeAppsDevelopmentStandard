# 異常系と恒久対策

## 同じ問題パックが同時に2回取得される

原因: IndexedDB確認より先に同時呼び出しが走り、in-flight Promiseを共有しない。

対処: in-flight MapへPromiseを先に登録し、IndexedDB確認とHTTP取得を1本にまとめる。
恒久対策: E2Eでpack request数が1、再読込後も1であることを確認する。

## Service Worker更新後に古い画面が残る

原因: WorkerのHTML / JS / CSSとcache versionが同じまま更新される。

対処: ハッシュ付きJS / CSSの新しいHTMLをnetwork-firstで取得し、cache prefixを更新する。
恒久対策: `/assets/sw.js` は `no-cache` とroot scope、`worker-src 'self'` を配備後に検査する。

## `/api/*`がブラウザーキャッシュへ入る

原因: broad runtime cacheが認証応答も保存する。

対処: fetch handlerの最初でmethod / origin / `/api/`を明示的に除外する。
恒久対策: E2EでCache Storageの全キーに`/api/`が無いこと、認証トークンが保存されないことを確認する。

## 旧ランに問題鍵がない

原因: compact stateだけを読んだランが、暗号化パック機構導入前である。

対処: `open`かつcache keyが無い場合だけfull-state APIへ戻す。
恒久対策: 単体テストで旧ランのfallbackを常に通す。

## ZIP配備後にヘルスだけ成功せずUIが不正

原因: packageのWeb root、Worker header、CSP、資産hashの一部が欠ける。

対処: HTTP 200だけで完了とせず、HTML内asset、JS、Service Worker、CSP、保護APIを個別に確認する。
恒久対策: deploy scriptにこれらのread-backを組み込み、失敗したら完了扱いしない。

## Azure targetが別Tenant / Subscriptionに切り替わっている

対処: saved selectionと`az account show`を比較し、アカウント、Tenant、Subscriptionのどれかが異なれば停止する。
恒久対策: `detect_azure_target.py`とauth helperをdeploy前に必ず実行し、自動フォールバックでloginをやり直さない。
