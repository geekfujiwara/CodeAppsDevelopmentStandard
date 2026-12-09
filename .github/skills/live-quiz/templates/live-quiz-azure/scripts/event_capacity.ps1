#Requires -Version 7.0
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateSet('Status', 'Warm', 'Idle')]
    [string]$Mode = 'Status',
    [string]$EnvFile = (Join-Path (Split-Path $PSScriptRoot -Parent) '.env'),
    [string]$ResourceGroup,
    [string]$FunctionName
)

$ErrorActionPreference = 'Stop'
$auth = Join-Path $PSScriptRoot 'auth_helper.ps1'
$apiVersion = '2024-04-01'

if (-not (Test-Path -LiteralPath $EnvFile -PathType Leaf)) { throw "Missing $EnvFile." }
$settings = @{}
foreach ($line in Get-Content -LiteralPath $EnvFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
    $name,$value = $trimmed.Split('=',2)
    $settings[$name.Trim()] = $value.Trim().Trim('"').Trim("'")
}
$ResourceGroup = if ($ResourceGroup) { $ResourceGroup } else { $settings['AZURE_RESOURCE_GROUP'] }
$profile = $settings['RESOURCE_PREFIX']
if (-not $ResourceGroup -or -not $profile) { throw 'AZURE_RESOURCE_GROUP and RESOURCE_PREFIX are required.' }
$desired = switch ($Mode) {
    'Warm' { 12 }
    'Idle' { 0 }
    default { $null }
}

function Azure {
    param([string[]]$Arguments)
    & $auth Exec -ProfileName $profile -AzureArguments $Arguments
}

function Read-Azure {
    param([string[]]$Arguments)
    $result = Azure ($Arguments + @('--only-show-errors','--output','json'))
    if ($result) { $result | ConvertFrom-Json }
}

$account = & $auth Status -ProfileName $profile
if (-not $account.id) { throw 'The verified deployment account is not available.' }
if (-not $FunctionName) {
    $deploymentName = "$profile-live-quiz"
    $deployment = Read-Azure @('deployment','group','show','--name',$deploymentName,'--resource-group',$ResourceGroup)
    $FunctionName = $deployment.properties.outputs.functionName.value
}
if (-not $FunctionName) { throw 'Unable to resolve the Function App name.' }
$resourceId = "/subscriptions/$($account.id)/resourceGroups/$ResourceGroup/providers/Microsoft.Web/sites/$FunctionName"
$url = "https://management.azure.com$resourceId"

function Get-Site {
    Read-Azure @('rest','--method','get','--url',("{0}?api-version={1}" -f $url,$apiVersion))
}

function Get-ReadyCount {
    param([object]$Site)
    $entry = @($Site.properties.functionAppConfig.scaleAndConcurrency.alwaysReady |
        Where-Object { $_.name -eq 'http' })
    if ($entry.Count -ne 1) { throw 'The Function App must have exactly one HTTP Always Ready setting.' }
    [int]$entry[0].instanceCount
}

function Show-Capacity {
    param([object]$Site)
    $scale = $Site.properties.functionAppConfig.scaleAndConcurrency
    [pscustomobject]@{
        FunctionApp = $FunctionName
        State = $Site.properties.state
        AlwaysReadyInstances = Get-ReadyCount $Site
        PerInstanceConcurrency = $scale.triggers.http.perInstanceConcurrency
        MaximumOnDemandInstances = $scale.maximumInstanceCount
        MemoryMB = $scale.instanceMemoryMB
    }
}

$site = Get-Site
if ($Mode -eq 'Status') {
    Show-Capacity $site
    return
}

$current = Get-ReadyCount $site
if ($current -eq $desired) {
    Write-Host "${APP_DISPLAY_NAME} is already in $Mode mode."
    Show-Capacity $site
    return
}

$target = if ($Mode -eq 'Warm') {
    "$desired Always Ready instances (12 x 32 = 384 prewarmed HTTP executions)"
} else {
    '0 Always Ready instances (On-Demand only)'
}
if (-not $PSCmdlet.ShouldProcess("$FunctionName in $ResourceGroup", "Set $target")) { return }

$functionConfig = $site.properties.functionAppConfig | ConvertTo-Json -Depth 20 | ConvertFrom-Json
$functionConfig.scaleAndConcurrency.alwaysReady = @(
    @{ name = 'http'; instanceCount = $desired }
)
$body = @{
    properties = @{
        functionAppConfig = $functionConfig
    }
} | ConvertTo-Json -Depth 10 -Compress
Azure @('rest','--method','patch','--url',("{0}?api-version={1}" -f $url,$apiVersion),'--body',$body,
    '--only-show-errors','--output','none')

$deadline = [DateTime]::UtcNow.AddMinutes(10)
do {
    Start-Sleep -Seconds 5
    $site = Get-Site
    $ready = Get-ReadyCount $site
} while ($ready -ne $desired -and [DateTime]::UtcNow -lt $deadline)
if ($ready -ne $desired) { throw "Always Ready did not reach $desired instances within ten minutes." }

Show-Capacity $site
