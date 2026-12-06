# 同梱 3D サンプル

- モデル: Refinery Column Unit v2 / LOD2
- ライセンス: [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)
- 出典: [tevy.dev](https://tevy.dev/models/refinery-unit)
- 同梱版 SHA-256: `8c29b719abd2886f68802d5d72ad4fde5b5a4900c915e4a94dbdc153c18635a40`
- 派生元 SHA-256: `9adeb7832c12079dd8e00906026b2973cb9db08f4e33893e1948074d6416e209`

Code Apps の既定 CSP で Worker/`blob:` を使わないため、`scripts/prepare_csp_glb.py` で KTX2 テクスチャ参照を外し、名前付きの単色材質へ置き換えます。続いて `gltf-transform copy` と `dequantize` で Meshopt・量子化を解除した、圧縮拡張なしの GLB です。

この架空プラントは営業提案画面の体験確認専用です。実設備の寸法検証、設計、施工計画、構造安全判断には使用しません。
