#Requires -Version 7.0
[CmdletBinding()]
param(
    [ValidatePattern('^https://[a-z0-9.-]+$')]
    [string]$Origin,
    [string]$EnvFile = (Join-Path (Split-Path $PSScriptRoot -Parent) '.env'),
    [ValidateRange(0,12)]
    [int]$ExpectedAlwaysReadyInstances = 12,
    [switch]$OpenBrowser
)

$ErrorActionPreference = 'Stop'
$capacityScript = Join-Path $PSScriptRoot 'event_capacity.ps1'
$checks = [System.Collections.Generic.List[object]]::new()

if (-not $Origin) {
    $resourceGroup = $null
    $resourcePrefix = $null
    foreach ($line in Get-Content -LiteralPath $EnvFile) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#') -or -not $trimmed.Contains('=')) { continue }
        $name,$value = $trimmed.Split('=',2)
        if ($name.Trim() -eq 'AZURE_RESOURCE_GROUP') { $resourceGroup = $value.Trim() }
        if ($name.Trim() -eq 'RESOURCE_PREFIX') { $resourcePrefix = $value.Trim() }
    }
    if (-not $resourceGroup -or -not $resourcePrefix) { throw 'Provide -Origin or AZURE_RESOURCE_GROUP and RESOURCE_PREFIX in .env.' }
    $auth = Join-Path $PSScriptRoot 'auth_helper.ps1'
    $deployment = & $auth Exec -ProfileName $resourcePrefix -AzureArguments @(
        'deployment','group','show','--name',"$resourcePrefix-live-quiz",
        '--resource-group',$resourceGroup,'--output','json'
    ) | ConvertFrom-Json
    $Origin = $deployment.properties.outputs.origin.value
}

function Add-Check {
    param([string]$Name,[bool]$Passed,[string]$Detail)
    $checks.Add([pscustomobject]@{ Check=$Name; Result=$(if($Passed){'PASS'}else{'FAIL'}); Detail=$Detail })
    if (-not $Passed) { throw "Preflight failed: $Name — $Detail" }
}

function Get-Url {
    param([string]$Path)
    Invoke-WebRequest -Uri "$Origin$Path" -TimeoutSec 30 -SkipHttpErrorCheck
}

Write-Host '${APP_DISPLAY_NAME} real-user UAT preflight' -ForegroundColor Cyan
Write-Host "Origin: $Origin"

$health = Get-Url '/healthz'
Add-Check 'Health' ($health.StatusCode -eq 200) "$($health.StatusCode) $($health.Content)"

$config = (Get-Url '/api/config').Content | ConvertFrom-Json
Add-Check 'Realtime mode' ($config.realtime -eq 'signalr') "realtime=$($config.realtime)"

foreach ($path in @('/','/present','/manage/control','/manage/questions','/manage/results')) {
    $page = Get-Url $path
    Add-Check "Public page $path" ($page.StatusCode -eq 200 -and $page.Content -match 'id="root"') "HTTP $($page.StatusCode)"
}

foreach ($path in @('/api/me','/api/admin/questions','/api/quiz/current?lang=ja','/api/realtime')) {
    $protected = Get-Url $path
    Add-Check "Protected API $path" ($protected.StatusCode -eq 401) "HTTP $($protected.StatusCode)"
}

$index = Get-Url '/'
$bundle = [regex]::Match($index.Content,'/assets/index-[^"\s]+\.js').Value
Add-Check 'Versioned client bundle' ([bool]$bundle) $bundle
if ($bundle) {
    $asset = Get-Url $bundle
    Add-Check 'Client bundle available' ($asset.StatusCode -eq 200 -and $asset.RawContentLength -gt 1000) "HTTP $($asset.StatusCode), $($asset.RawContentLength) bytes"
}
$worker = Get-Url '/assets/sw.js'
Add-Check 'Service worker' ($worker.StatusCode -eq 200 -and
    $worker.Headers['Service-Worker-Allowed'] -eq '/' -and
    "$($worker.Headers['Cache-Control'])" -match 'no-cache') "HTTP $($worker.StatusCode), allowed=$($worker.Headers['Service-Worker-Allowed']), cache=$($worker.Headers['Cache-Control'])"
Add-Check 'Worker CSP' ("$($index.Headers['Content-Security-Policy'])" -match "worker-src 'self'") "$($index.Headers['Content-Security-Policy'])"

$capacity = & $capacityScript -Mode Status -EnvFile $EnvFile
Add-Check 'Event capacity' ($capacity.AlwaysReadyInstances -eq $ExpectedAlwaysReadyInstances -and
    $capacity.PerInstanceConcurrency -eq 32)
    "AlwaysReady=$($capacity.AlwaysReadyInstances), expected=$ExpectedAlwaysReadyInstances, concurrency=$($capacity.PerInstanceConcurrency)"

$checks | Format-Table -AutoSize
Write-Host ''
Write-Host 'PREFLIGHT PASS — the real-user UAT can start.' -ForegroundColor Green
Write-Host ''
Write-Host 'Actual-user URLs:' -ForegroundColor Cyan
Write-Host "Admin:       $Origin/manage/control"
Write-Host "Presenter:   $Origin/present"
Write-Host "Participant: $Origin/?play=1"
Write-Host ''
Write-Host 'Use at least three distinct signed-in participant accounts; four is recommended.'

if ($OpenBrowser) {
    foreach ($path in @('/manage/control','/present','/?play=1')) {
        Start-Process "$Origin$path"
        Start-Sleep -Milliseconds 400
    }
}
