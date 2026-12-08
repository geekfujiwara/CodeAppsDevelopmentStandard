# 同一テナント Azure target と App Service 配備

## 1. 正本を決める

Power Platform / Entra / Azure を同じ業務環境で使う場合、次を既定とする。

1. Power Platform の対象 environment と接続済み Dataverse から `TENANT_ID` を確定する。
2. Azure は原則として**同じ tenant の subscription**だけを候補にする。
3. 複数 subscription が見えたら、subscription ID を明示して選ぶ。名前の類似だけで選ばない。
4. cross-tenant は既定経路にしない。明示された要件・承認・データ所在地・Entra 同意・ネットワーク経路が揃う場合だけ、
   別の設計変更として扱う。

Azure CLI、Power Platform CLI、Python `auth_helper.py`、npm `pa`、Player は別の認証キャッシュ / クライアント ID を使う。
「同じユーザーを表示した」だけで同じ資格情報とは見なさない。

## 2. target tenant / subscription を先に解決する

```powershell
# read-only。既に Azure CLI にキャッシュされている候補から、同じ tenant の subscription を一意に選ぶ。
python .github/skills/azure-infra/scripts/resolve_azure_target.py `
  --tenant-id $env:AZURE_TENANT_ID `
  --subscription-id $env:AZURE_SUBSCRIPTION_ID

# target subscription を active にするのは、上の read-only 結果を確認した後だけ。
python .github/skills/azure-infra/scripts/resolve_azure_target.py `
  --tenant-id $env:AZURE_TENANT_ID `
  --subscription-id $env:AZURE_SUBSCRIPTION_ID --select
```

対象 tenant の subscription が Azure CLI cache に無い場合だけ、本人が default Microsoft Edge でログインする。

```powershell
python .github/skills/azure-infra/scripts/resolve_azure_target.py `
  --tenant-id $env:AZURE_TENANT_ID `
  --subscription-id $env:AZURE_SUBSCRIPTION_ID `
  --authenticate --select
```

Windows では script が一時的に `core.enable_broker_on_windows=false` を設定し、
`az login --tenant <tenant> --allow-no-subscriptions` を OS default browser で実行する。
終了時は元の CLI 設定を復元する。サインイン・MFA・同意は本人が操作する。

選択後は、書き込み前に必ず次を再確認する。

```powershell
az account show --query "{tenantId:tenantId,subscriptionId:id,state:state}" -o json
```

`AZURE_TENANT_ID` / `AZURE_SUBSCRIPTION_ID` と一致しなければリソース作成、role assignment、
Entra app 変更、connector 公開を開始しない。

## 3. リソース create と role assignment を分ける

1. 既存 resource group / App Service / Foundry project / model deployment を read-back し、同じ名前でも別用途なら再利用しない。
2. 新規 resource plan を作り、GUID / URL / UPN / secret は承認済みローカル plan にだけ残す。
   公開テンプレート・スキル・PR にはプレースホルダーだけを書く。
3. App Service の Managed Identity は作成時に構成し、必要なデータプレーン role を正しい scope へ付与する。
4. role assignment の伝播を待ち、identity の principal ID、role 名、scope を読み戻す。
5. Entra API app とコネクタ client app を分け、受信 token の `tid` / `aud` / `azp` / delegated scope を検証する。

## 4. 配備 artifact は 1 回だけ作る

App Service の remote build へネットワーク依存を寄せず、可能なら CI / ローカルで build と依存解決を済ませてから ZIP を作る。

- `.env`、credential、token、顧客資料、`.secrets/` を ZIP に含めない。
- package manager の lock file と一致する production dependency だけを ZIP に入れる。
- remote Oryx の再buildを使わない場合は、`SCM_DO_BUILD_DURING_DEPLOYMENT=false` /
  `ENABLE_ORYX_BUILD=false` を App Service へ設定する。
- ZIP root に `package.json` と build output を置く。startup command は配備済み build file を指す。

## 5. plan → apply → resume

```powershell
# 1. ZIP hash、target tenant/subscription、health gate を含む plan を作る。
python .github/skills/azure-infra/scripts/deploy_app_service_zip.py plan `
  --tenant-id $env:AZURE_TENANT_ID `
  --subscription-id $env:AZURE_SUBSCRIPTION_ID `
  --resource-group $env:AZURE_RESOURCE_GROUP `
  --app-name $env:AZURE_APP_SERVICE_NAME `
  --zip <prebuilt-artifact>.zip `
  --health-path /healthz --health-status 200 `
  --protected-path /api/proposals --protected-method POST --protected-status 401 `
  --out .mcp/app-service-deploy-plan.json

# 2. PLAN_HASH を確認し、同じ plan / ZIP だけを apply する。
python .github/skills/azure-infra/scripts/deploy_app_service_zip.py apply `
  --plan .mcp/app-service-deploy-plan.json `
  --expected-hash <PLAN_HASH>
```

CLI の `502` / timeout は Kudu 側で deployment が受理済みか不明な場合がある。
スクリプトは **同じ ZIP を自動で再送しない**。deployment history を読み、
直前より新しい 1 件だけを見つけて resume する。新しい deployment ID が見つからないときは
`ambiguous` state を保存して停止する。

```powershell
# 進行中 / 曖昧な状態を deployment ID から再確認する。upload は再実行しない。
python .github/skills/azure-infra/scripts/deploy_app_service_zip.py resume `
  --plan .mcp/app-service-deploy-plan.json `
  --expected-hash <PLAN_HASH>
```

完了条件:

1. deployment history の `complete=true` / success status
2. public health check `200`
3. 保護 route の未認証 `401`
4. Managed Identity / RBAC / App Service settings の read-back
5. 必要なら本人 OAuth で Code Apps / connector から synthetic E2E

## 6. connection owner と API token を同じ主体にする

Power Platform の connection は接続所有者の ACL を持つ。次の取り違えを認証失敗と区別する。

| 操作 | 使用する本人 / client |
|---|---|
| connection 作成・同意 | 接続所有者本人 |
| connection 参照の作成 / bind | solution を変更でき、かつ owner の connection に access できる実行主体 |
| connector invocation | connection owner と一致する Power Platform / API Hub token |
| Code Apps push | 承認済み Maker / npm `pa` account |
| Power Apps Player | 利用者本人が `Allow` し、同じ connection を選ぶ |

`Connected` 表示だけで ACL を仮定しない。`missing connection ACL` のときは共有や管理者昇格で回避せず、
`createdBy`、connection、トークンの audience / client / owner を照合する。

## 7. cleanup

- 一時 plan / state / log は Git 除外フォルダーへ置く。
- connector secret は Key Vault または Git 除外ファイルに保存し、値を PR / command output / 受入記録へ出さない。
- 一時的に付けた editor 権限は、deploy read-back 後に play / viewer へ戻す。
- 新規資産だけを停止・削除し、再利用した Foundry project / resource group / account を削除しない。
