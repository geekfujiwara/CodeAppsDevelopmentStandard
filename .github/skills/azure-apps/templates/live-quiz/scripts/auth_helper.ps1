#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('Login', 'Select', 'Status', 'Exec')]
    [string]$Mode = 'Status',
    [string]$Account,
    [string]$Tenant,
    [string]$Subscription,
    [string]$ProfileName = '${APP_SLUG}',
    [switch]$ExistingBrowser,
    [Parameter(Position = 1, ValueFromRemainingArguments)]
    [string[]]$AzureArguments
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'The encrypted Azure CLI profile requires Windows.' }
if ($ProfileName -notmatch '^[a-z0-9][a-z0-9-]{1,48}$') { throw 'Invalid ProfileName.' }

$profile = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) "CodeAppsDevelopmentStandard\live-quiz\$ProfileName"
$selectionPath = Join-Path $profile 'auth-helper.json'
$az = (Get-Command az.cmd -CommandType Application -ErrorAction Stop).Source
$oldProfile = $env:AZURE_CONFIG_DIR
$oldLoginExperience = $env:AZURE_CORE_LOGIN_EXPERIENCE_V2
$oldBroker = $env:AZURE_CORE_ENABLE_BROKER_ON_WINDOWS
$oldBrowser = $env:BROWSER
$oldEncrypt = $env:AZURE_CORE_ENCRYPT_TOKEN_CACHE
$env:AZURE_CONFIG_DIR = $profile
$env:AZURE_CORE_LOGIN_EXPERIENCE_V2 = 'off'
$env:AZURE_CORE_ENABLE_BROKER_ON_WINDOWS = 'false'
$env:AZURE_CORE_ENCRYPT_TOKEN_CACHE = 'true'

function Invoke-Azure {
    param([string[]]$Arguments)
    $value = & $az @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Azure CLI exited with code $LASTEXITCODE." }
    return $value
}

function Read-Selection {
    if (-not (Test-Path -LiteralPath $selectionPath -PathType Leaf)) {
        throw 'No saved selection. Run Login with -Account, -Tenant, and -Subscription.'
    }
    $saved = Get-Content -LiteralPath $selectionPath -Raw | ConvertFrom-Json
    if ($saved.version -ne 1 -or -not $saved.protectedSelection) { throw 'The saved selection is invalid.' }
    return [System.Net.NetworkCredential]::new('', (ConvertTo-SecureString $saved.protectedSelection)).Password |
        ConvertFrom-Json
}

function Get-Account {
    $json = Invoke-Azure @('account','show','--only-show-errors','--output','json')
    return $json | ConvertFrom-Json
}

function Assert-Account {
    param([object]$Selection)
    $active = Get-Account
    if ($active.user.type -ne 'user' -or $active.user.name -ine $Selection.account) {
        throw 'The active Azure account does not match the saved selection.'
    }
    if ($active.tenantId -ne $Selection.tenantId -or $active.id -ne $Selection.subscriptionId) {
        throw 'The active Azure tenant or subscription does not match the saved selection.'
    }
    if ($active.state -ne 'Enabled') { throw 'The selected Azure subscription is not enabled.' }
    return $active
}

try {
    New-Item -ItemType Directory -Path $profile -Force | Out-Null
    if ($Mode -eq 'Login') {
        if (-not $Account -or -not $Tenant -or -not $Subscription) {
            throw 'Login requires -Account, -Tenant, and -Subscription.'
        }
        if ($ExistingBrowser) {
            $python = (Get-Command python -ErrorAction Stop).Source
            $env:BROWSER = '"' + $python + '" -c "print(__import__(''sys'').argv[1])" %s'
        }
        Invoke-Azure @('login','--tenant',$Tenant,'--output','none')
        $accounts = (Invoke-Azure @('account','list','--only-show-errors','--output','json')) | ConvertFrom-Json
        $matches = @($accounts | Where-Object {
            $_.tenantId -eq $Tenant -and $_.state -eq 'Enabled' -and
            $_.user.name -ieq $Account -and ($_.id -eq $Subscription -or $_.name -eq $Subscription)
        })
        if ($matches.Count -ne 1) { throw 'The requested account and subscription did not resolve uniquely.' }
        Invoke-Azure @('account','set','--subscription',$matches[0].id)
        $selection = [ordered]@{
            version = 1
            account = $Account.ToLowerInvariant()
            tenantId = $Tenant.ToLowerInvariant()
            subscriptionId = $matches[0].id
            subscriptionName = $matches[0].name
        }
        Assert-Account $selection | Out-Null
        $protected = ($selection | ConvertTo-Json -Compress) |
            ConvertTo-SecureString -AsPlainText -Force | ConvertFrom-SecureString
        @{version=1;protectedSelection=$protected} | ConvertTo-Json |
            Set-Content -LiteralPath $selectionPath -Encoding UTF8
    } else {
        $selection = Read-Selection
        if ($Mode -eq 'Select') {
            if (-not $Subscription) { throw 'Select requires -Subscription.' }
            Invoke-Azure @('account','set','--subscription',$Subscription)
            $active = Get-Account
            if ($active.user.type -ne 'user' -or $active.user.name -ine $selection.account -or
                $active.tenantId -ne $selection.tenantId -or $active.state -ne 'Enabled') {
                throw 'The selected subscription does not match the saved account and tenant.'
            }
            $candidate = [ordered]@{
                version=1;account=$selection.account;tenantId=$selection.tenantId
                subscriptionId=$active.id;subscriptionName=$active.name
            }
            $protected = ($candidate | ConvertTo-Json -Compress) |
                ConvertTo-SecureString -AsPlainText -Force | ConvertFrom-SecureString
            @{version=1;protectedSelection=$protected} | ConvertTo-Json |
                Set-Content -LiteralPath $selectionPath -Encoding UTF8
            $selection = $candidate
        }
    }

    if (-not $selection) { $selection = Read-Selection }
    $active = Assert-Account $selection
    if ($Mode -eq 'Exec') {
        if (-not $AzureArguments) { throw 'Exec requires an Azure CLI command.' }
        if ($AzureArguments -match '^--(subscription|tenant)(=|$)' -or $AzureArguments[0] -in 'login','logout','cloud') {
            throw 'The isolated profile cannot override its saved account, tenant, or subscription.'
        }
        Invoke-Azure $AzureArguments
    } else {
        Invoke-Azure @('account','get-access-token','--subscription',$active.id,'--only-show-errors','--output','none')
        $active | Select-Object name,id,tenantId,@{Name='account';Expression={$_.user.name}}
    }
} finally {
    $env:AZURE_CONFIG_DIR = $oldProfile
    $env:AZURE_CORE_LOGIN_EXPERIENCE_V2 = $oldLoginExperience
    $env:AZURE_CORE_ENABLE_BROKER_ON_WINDOWS = $oldBroker
    $env:BROWSER = $oldBrowser
    $env:AZURE_CORE_ENCRYPT_TOKEN_CACHE = $oldEncrypt
}
