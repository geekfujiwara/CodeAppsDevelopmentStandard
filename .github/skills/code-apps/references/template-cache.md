# テンプレートの依存関係

Code Apps のテンプレートはスキルに同梱される。共通スキャフォルダーで生成した後、
生成先の `package.json` に対して `npm install --no-audit --no-fund` を実行する。
GitHub Release のアーカイブやロックファイルをダウンロードしない。
依存パッケージの取得には npm レジストリへのアクセスが必要。

旧 `scaffold_from_cache.ps1 -ProjectDir <生成先>` は互換用に残し、同じ `npm install` を実行する。
失敗した場合はエラーを返す。`template-snapshot` は SDK / CLI のバージョン検証用であり、
生成先のロックファイルを上書きしない。
