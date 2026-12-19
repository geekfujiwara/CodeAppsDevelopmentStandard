#requires -Version 5.1
param(
  [Parameter(Mandatory = $true)][string]$ProjectDir
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path -LiteralPath (Join-Path $ProjectDir "package.json") -PathType Leaf)) {
  throw "package.json not found. Scaffold the project first: $ProjectDir"
}

Write-Output "Installing project dependencies from package.json (no GitHub Release cache)."
Push-Location $ProjectDir
try {
  npm install --no-audit --no-fund
  if ($LASTEXITCODE -ne 0) {
    throw "npm install failed with exit code $LASTEXITCODE."
  }
}
finally {
  Pop-Location
}
