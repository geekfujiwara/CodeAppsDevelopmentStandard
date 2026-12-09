#Requires -Version 7.0
[CmdletBinding(SupportsShouldProcess, DefaultParameterSetName = 'Full')]
param(
    [string]$EnvFile = (Join-Path (Split-Path $PSScriptRoot -Parent) '.env'),
    [Parameter(Mandatory, ParameterSetName = 'Infrastructure')]
    [switch]$InfrastructureOnly,
    [Parameter(Mandatory, ParameterSetName = 'Package')]
    [switch]$PackageOnly
)

$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$auth = Join-Path $PSScriptRoot 'auth_helper.ps1'
$appDisplayName = '${APP_DISPLAY_NAME}'
$appSlug = '${APP_SLUG}'
$graph = 'https://graph.microsoft.com/v1.0'

function Read-Env {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Missing $Path. Scaffold with --write-env before deployment."
    }
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
        $name,$value = $trimmed.Split('=',2)
        $values[$name.Trim()] = $value.Trim().Trim('"').Trim("'")
    }
    return $values
}

function Required {
    param([hashtable]$Values,[string]$Name)
    if (-not $Values[$Name]) { throw "Missing $Name in $(Resolve-Path -LiteralPath $EnvFile)." }
    return $Values[$Name]
}

$settings = Read-Env $EnvFile
$resourceGroup = Required $settings 'AZURE_RESOURCE_GROUP'
$location = Required $settings 'AZURE_LOCATION'
$resourcePrefix = Required $settings 'RESOURCE_PREFIX'
$expectedAccount = Required $settings 'AZURE_ACCOUNT'
$expectedTenant = Required $settings 'AZURE_TENANT_ID'
$expectedSubscription = Required $settings 'AZURE_SUBSCRIPTION_ID'
$primaryAdminUpn = Required $settings 'PRIMARY_ADMIN_UPN'
$allowedTenantDomainMap = Required $settings 'ACCESS_TENANT_DOMAIN_MAP'
$deployment = "$resourcePrefix-live-quiz"

if ($resourceGroup -notmatch '^[a-zA-Z0-9._()\\-]{1,90}$') { throw 'Invalid AZURE_RESOURCE_GROUP.' }
if ($resourcePrefix -notmatch '^[a-z0-9][a-z0-9-]{2,20}$') { throw 'Invalid RESOURCE_PREFIX.' }

function Azure {
    param([string[]]$Arguments)
    & $auth Exec -ProfileName $resourcePrefix -AzureArguments $Arguments
}

function Read-Azure {
    param([string[]]$Arguments)
    $result = Azure ($Arguments + @('--only-show-errors','--output','json'))
    if ($result) { $result | ConvertFrom-Json }
}

function Graph {
    param([string]$Method, [string]$Uri, [object]$Body)
    $arguments = @('rest','--method',$Method,'--uri',"$graph/$Uri",'--only-show-errors','--output','json')
    if ($null -ne $Body) { $arguments += @('--body',($Body | ConvertTo-Json -Depth 20 -Compress)) }
    $result = Azure $arguments
    if ($result) { $result | ConvertFrom-Json }
}

function Ensure-App {
    param([string]$Kind)
    $marker = "$appSlug`:$resourceGroup.$Kind"
    $name = "$appDisplayName $Kind ($resourceGroup)"
    $filter = [uri]::EscapeDataString("displayName eq '$name'")
    $matches = @((Graph 'GET' "applications?`$filter=$filter").value | Where-Object {
        $_ -and $_.description -eq $marker
    })
    if ($matches.Count -gt 1) { throw "More than one managed app registration exists: $name" }
    if ($matches.Count -eq 1) { return $matches[0] }
    return Graph 'POST' 'applications' @{
        displayName = $name
        description = $marker
        signInAudience = 'AzureADMultipleOrgs'
    }
}

function Ensure-ServicePrincipal {
    param([string]$AppId)
    $filter = [uri]::EscapeDataString("appId eq '$AppId'")
    $matches = @((Graph 'GET' "servicePrincipals?`$filter=$filter").value | Where-Object { $_ })
    if ($matches.Count -eq 1) { return $matches[0] }
    if ($matches.Count -gt 1) { throw 'Unexpected duplicate service principals.' }
    return Graph 'POST' 'servicePrincipals' @{appId=$AppId}
}

function Scope-Id {
    param([object]$Api)
    $existing = @($Api.api.oauth2PermissionScopes | Where-Object value -eq 'access_as_user')
    if ($existing.Count -gt 1) { throw 'The API has duplicate access_as_user scopes.' }
    if ($existing.Count -eq 1) { return $existing[0].id }
    return [guid]::NewGuid().ToString()
}

function Role-Definition-Id {
    param([string]$Name)
    $matches = @(Read-Azure @('role','definition','list','--name',$Name))
    if ($matches.Count -ne 1 -or -not $matches[0].name) {
        throw "Azure role definition did not resolve uniquely: $Name"
    }
    return $matches[0].name
}

function Approve-FrontDoorOrigin {
    param([string]$FunctionName)
    $resourceId = "/subscriptions/$((Read-Azure @('account','show')).id)/resourceGroups/$resourceGroup/providers/Microsoft.Web/sites/$FunctionName"
    for ($attempt = 0; $attempt -lt 24; $attempt++) {
        $connections = Read-Azure @('rest','--method','get','--url',
            "https://management.azure.com$resourceId/privateEndpointConnections?api-version=2024-04-01")
        $frontDoor = @($connections.value | Where-Object {
            $_.properties.privateLinkServiceConnectionState.status -in @('Pending','Approved')
        })
        foreach ($connection in $frontDoor) {
            if ($connection.properties.privateLinkServiceConnectionState.status -ne 'Approved') {
                $body = @{properties=@{privateLinkServiceConnectionState=@{
                    status='Approved';description="Approved $appDisplayName Front Door origin";actionsRequired='None'
                }}} | ConvertTo-Json -Depth 8 -Compress
                Azure @('rest','--method','put','--url',
                    "https://management.azure.com$($connection.id)?api-version=2024-04-01",
                    '--body',$body,'--output','none','--only-show-errors')
            }
        }
        if ($frontDoor.Count -gt 0 -and @($frontDoor | Where-Object {
            $_.properties.privateLinkServiceConnectionState.status -ne 'Approved'
        }).Count -eq 0) { return }
        Start-Sleep -Seconds 5
    }
    throw 'Front Door did not create an approved Private Link connection.'
}

function Restrict-SignalRNetwork {
    param([string]$SignalRName)
    $rules = $null
    for ($attempt = 0; $attempt -lt 24; $attempt++) {
        $rules = Read-Azure @('signalr','network-rule','list','--resource-group',$resourceGroup,'--name',$SignalRName)
        if (@($rules.privateEndpoints).Count -gt 0) { break }
        Start-Sleep -Seconds 5
    }
    if (@($rules.privateEndpoints).Count -eq 0) { throw 'SignalR Private Endpoint is not ready.' }
    Azure @('signalr','network-rule','update','--resource-group',$resourceGroup,'--name',$SignalRName,
        '--public-network','--allow','ClientConnection','--deny','ServerConnection','RESTAPI',
        '--only-show-errors','--output','none')
    $connections = @($rules.privateEndpoints | ForEach-Object name | Where-Object { $_ })
    if ($connections.Count -gt 0) {
        Azure (@('signalr','network-rule','update','--resource-group',$resourceGroup,'--name',$SignalRName,
            '--connection-name') + $connections + @('--allow','ServerConnection','RESTAPI',
            '--deny','ClientConnection','--only-show-errors','--output','none'))
    }
}

$account = & $auth Status -ProfileName $resourcePrefix
if (-not $account.id) { throw 'The verified Azure deployment account is unavailable.' }
if ($account.account -ine $expectedAccount -or $account.tenantId -ne $expectedTenant -or
    $account.id -ne $expectedSubscription) {
    throw 'The saved Azure CLI selection does not match the approved .env target.'
}
if (-not $PSCmdlet.ShouldProcess("$($account.id)/$resourceGroup",
    "Build and deploy $appDisplayName without changing unrelated resources")) { return }

Push-Location $root
$temporary = Join-Path ([System.IO.Path]::GetTempPath()) "live-quiz-deploy-$([guid]::NewGuid())"
try {
    if (-not $InfrastructureOnly) {
        npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Build failed; Azure resources were not changed.' }
    }

    $exists = Azure @('group','exists','--name',$resourceGroup,'--only-show-errors','--output','tsv')
    if ("$exists".Trim() -eq 'true') {
        $group = Read-Azure @('group','show','--name',$resourceGroup)
        if ($group.tags.deploymentKit -ne 'live-quiz' -or $group.location -ne $location) {
            throw 'Refusing to change an existing resource group not created for this live-quiz deployment.'
        }
    } else {
        if ($PackageOnly) { throw 'Provision the live-quiz infrastructure before publishing a package.' }
        Azure @('group','create','--name',$resourceGroup,'--location',$location,
            '--tags',"deploymentKit=live-quiz","workload=$appDisplayName",'--only-show-errors','--output','none')
    }

    if ($PackageOnly) {
        $deploymentResult = Read-Azure @('deployment','group','show','--name',$deployment,
            '--resource-group',$resourceGroup)
        if ($deploymentResult.properties.provisioningState -ne 'Succeeded') {
            throw 'The live-quiz infrastructure deployment must succeed before package publication.'
        }
        $outputs = $deploymentResult.properties.outputs
        $origin = $outputs.origin.value
    } else {
        $api = Ensure-App 'API'
        $spa = Ensure-App 'Web'
        $scopeId = Scope-Id $api
        $identifier = "api://$($api.appId)"
        $apiOptions = @{
            requestedAccessTokenVersion = 2
            oauth2PermissionScopes = @(@{
                adminConsentDescription = 'Use the quiz as a signed-in user.'
                adminConsentDisplayName = 'Access live quiz'
                userConsentDescription = 'Use the live quiz as yourself.'
                userConsentDisplayName = 'Use live quiz'
                id = $scopeId
                isEnabled = $true
                type = 'User'
                value = 'access_as_user'
            })
        }
        Graph 'PATCH' "applications/$($api.id)" @{
            signInAudience='AzureADMultipleOrgs';identifierUris=@($identifier);api=$apiOptions
            optionalClaims=@{accessToken=@(
                @{name='email';essential=$false},
                @{name='upn';essential=$true;additionalProperties=@('include_externally_authenticated_upn')},
                @{name='acct';essential=$true}
            )}
        } | Out-Null
        Ensure-ServicePrincipal $api.appId | Out-Null
        Ensure-ServicePrincipal $spa.appId | Out-Null
        Graph 'PATCH' "applications/$($spa.id)" @{
            signInAudience='AzureADMultipleOrgs'
            requiredResourceAccess=@(@{
                resourceAppId=$api.appId
                resourceAccess=@(@{id=$scopeId;type='Scope'})
            })
        } | Out-Null
        $apiOptions.preAuthorizedApplications = @(@{
            appId=$spa.appId;delegatedPermissionIds=@($scopeId)
        })
        Graph 'PATCH' "applications/$($api.id)" @{api=$apiOptions} | Out-Null

        foreach ($namespace in @('Microsoft.App','Microsoft.SignalRService','Microsoft.Cdn')) {
            $provider = Read-Azure @('provider','show','--namespace',$namespace)
            if ($provider.registrationState -ne 'Registered') {
                Azure @('provider','register','--namespace',$namespace,'--wait',
                    '--only-show-errors','--output','none')
            }
        }

        $parameters = @(
            "webClientId=$($spa.appId)",
            "apiClientId=$($api.appId)",
            "resourcePrefix=$resourcePrefix",
            "primaryAdminUpn=$primaryAdminUpn",
            "allowedTenantDomainMap=$allowedTenantDomainMap",
            "blobDataOwnerRoleId=$(Role-Definition-Id 'Storage Blob Data Owner')",
            "blobDataContributorRoleId=$(Role-Definition-Id 'Storage Blob Data Contributor')",
            "queueDataContributorRoleId=$(Role-Definition-Id 'Storage Queue Data Contributor')",
            "signalRAppServerRoleId=$(Role-Definition-Id 'SignalR App Server')",
            "alwaysReadyInstanceCount=$($settings['ALWAYS_READY_INSTANCES'] ? $settings['ALWAYS_READY_INSTANCES'] : 0)"
        )
        if ($settings['DIAGNOSTIC_WORKSPACE_RESOURCE_ID']) {
            $parameters += "diagnosticWorkspaceId=$($settings['DIAGNOSTIC_WORKSPACE_RESOURCE_ID'])"
        }
        $whatIfArguments = @('deployment','group','what-if','--name',$deployment,
            '--resource-group',$resourceGroup,'--template-file',(Join-Path $root 'infra\main.bicep'),
            '--parameters') + $parameters + @('--only-show-errors','--output','json')
        Azure $whatIfArguments | Out-Null
        $deploymentResult = Read-Azure (@('deployment','group','create','--name',$deployment,
            '--resource-group',$resourceGroup,'--template-file',(Join-Path $root 'infra\main.bicep'),
            '--parameters') + $parameters)
        $outputs = $deploymentResult.properties.outputs
        $origin = $outputs.origin.value
        Approve-FrontDoorOrigin $outputs.functionName.value
        Restrict-SignalRNetwork $outputs.signalRName.value
        Graph 'PATCH' "applications/$($spa.id)" @{
            spa=@{redirectUris=@("$origin/","$($outputs.functionOrigin.value)/")}
        } | Out-Null
    }

    if (-not $outputs.functionName.value -or $origin -notmatch '^https://[a-z0-9.-]+\.azurefd\.net$' -or
        -not $outputs.functionOrigin.value.StartsWith('https://')) {
        throw 'The deployment did not return valid live-quiz endpoints.'
    }
    $summary = [pscustomobject]@{
        Application=$origin;ResourceGroup=$resourceGroup;Storage=$outputs.storageAccount.value
        HostStorage=$outputs.hostStorageAccount.value;FunctionApp=$outputs.functionName.value
        FunctionOrigin=$outputs.functionOrigin.value;FrontDoor=$outputs.frontDoorName.value;Location=$location
    }
    if ($InfrastructureOnly) { return $summary }

    $payload = Join-Path $temporary 'package'
    New-Item -ItemType Directory -Path $payload -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $root 'apps\api\dist\server.cjs') -Destination $payload
    Copy-Item -LiteralPath (Join-Path $root 'apps\api\host.json') -Destination $payload
    Copy-Item -LiteralPath (Join-Path $root 'apps\api\function-package.json') -Destination (Join-Path $payload 'package.json')
    Copy-Item -LiteralPath (Join-Path $root 'apps\web\dist') -Destination (Join-Path $payload 'web') -Recurse
    $zip = Join-Path $temporary 'live-quiz.zip'
    [System.IO.Compression.ZipFile]::CreateFromDirectory($payload,$zip)
    Azure @('functionapp','deployment','source','config-zip','--resource-group',$resourceGroup,
        '--name',$outputs.functionName.value,'--src',$zip,'--build-remote','false','--timeout','600',
        '--only-show-errors','--output','none')

    $health = $null
    for ($attempt = 0; $attempt -lt 48; $attempt++) {
        try {
            $health = Invoke-RestMethod -Uri "$origin/healthz" -TimeoutSec 10
            if ($health.status -eq 'ok') { break }
        } catch { Write-Verbose "Health check $($attempt + 1): $($_.Exception.Message)" }
        Start-Sleep -Seconds 5
    }
    if ($health.status -ne 'ok') { throw "App not ready: $origin/healthz" }
    foreach ($path in '/', '/present', '/manage', '/manage/control', '/manage/questions', '/manage/results', '/manage/access') {
        $page = Invoke-WebRequest -Uri "$origin$path" -TimeoutSec 20
        if ($page.StatusCode -ne 200 -or $page.Content -notmatch 'id="root"') { throw "App page not served: $path" }
    }
    $worker = Invoke-WebRequest -Uri "$origin/assets/sw.js" -TimeoutSec 20
    if ($worker.StatusCode -ne 200 -or $worker.Headers['Service-Worker-Allowed'] -ne '/' -or
        $worker.Headers['Cache-Control'] -notmatch 'no-cache') {
        throw 'The service worker is not served with update-safe root scope.'
    }
    foreach ($path in '/api/me','/api/realtime','/api/admin/questions',
        '/api/admin/quiz/history','/api/quiz/current/review') {
        $protected = Invoke-WebRequest -Uri "$origin$path" -TimeoutSec 20 -SkipHttpErrorCheck
        if ($protected.StatusCode -ne 401) { throw "Protected route did not require sign-in: $path" }
    }
    $negotiate = Invoke-WebRequest -Method POST -Uri "$origin/api/realtime/negotiate" -TimeoutSec 20 -SkipHttpErrorCheck
    if ($negotiate.StatusCode -ne 401) { throw 'SignalR negotiation did not require sign-in.' }
    $summary
} finally {
    Pop-Location
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Recurse -Force }
}
