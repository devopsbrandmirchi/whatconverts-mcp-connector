# Deploy WhatConverts MCP connector to Google Cloud Run (same pattern as meta-mcp / vdp-connector).
#
# Usage:
#   .\deploy-cloudrun.ps1 -ProjectId "YOUR_GCP_PROJECT_ID"
#   .\deploy-cloudrun.ps1 -ProjectId "YOUR_GCP_PROJECT_ID" -Region "us-central1" -Service "whatconverts-mcp"
#
# Secrets (Secret Manager — never committed):
#   WHATCONVERTS_API_TOKEN   → whatconverts-api-token
#   WHATCONVERTS_API_SECRET  → whatconverts-api-secret
#
# Non-secret env vars on Cloud Run:
#   WHATCONVERTS_ACCOUNT_ID, WHATCONVERTS_PROFILE_ID (optional), MCP_PUBLIC_URL (set after deploy)

param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectId,

    [string]$Region = "us-central1",
    [string]$Service = "whatconverts-mcp",
    [string]$TokenSecretName = "whatconverts-api-token",
    [string]$SecretSecretName = "whatconverts-api-secret",
    [string]$SecretFile = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path -LiteralPath ".\Dockerfile")) {
    throw "Dockerfile not found in $PSScriptRoot"
}
if (-not (Test-Path -LiteralPath ".\whatconverts_mcp_server.py")) {
    throw "whatconverts_mcp_server.py not found in $PSScriptRoot"
}

function Get-EnvValue([string]$Key) {
    $envPath = Join-Path $PSScriptRoot ".env"
    if (-not (Test-Path -LiteralPath $envPath)) { return "" }
    foreach ($line in Get-Content -LiteralPath $envPath) {
        $t = $line.Trim()
        if ($t -match '^\s*#' -or $t -eq "") { continue }
        if ($t -match "^(?:export\s+)?$Key\s*=\s*(.*)$") {
            return $Matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return ""
}

function Read-SecretValue([string]$Key, [string]$Prompt) {
    if ($SecretFile -and (Test-Path -LiteralPath $SecretFile)) {
        return (Get-Content -LiteralPath $SecretFile -Raw).Trim()
    }
    $fromEnv = Get-EnvValue $Key
    if ($fromEnv) { return $fromEnv }

    Write-Host "$Prompt (input hidden), then Enter:"
    $secure = Read-Host -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr).Trim()
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
}

function Ensure-Secret([string]$Name, [string]$Value) {
    if (-not $Value) { throw "Secret value for $Name is empty." }
    $tmp = Join-Path $env:TEMP "wc-secret-$([guid]::NewGuid().ToString('N')).txt"
    try {
        Set-Content -LiteralPath $tmp -Value $Value -NoNewline -Encoding utf8
        $exists = $null
        try { $exists = gcloud secrets describe $Name --project $ProjectId 2>$null } catch { $exists = $null }
        if (-not $exists) {
            Write-Host "Creating secret $Name ..."
            gcloud secrets create $Name --project $ProjectId --replication-policy=automatic --data-file=$tmp
        } else {
            Write-Host "Adding new version to secret $Name ..."
            gcloud secrets versions add $Name --project $ProjectId --data-file=$tmp
        }
    } finally {
        if (Test-Path -LiteralPath $tmp) {
            Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
        }
    }
}

Write-Host "Using project $ProjectId / region $Region / service $Service"

gcloud config set project $ProjectId

gcloud services enable `
    run.googleapis.com `
    cloudbuild.googleapis.com `
    secretmanager.googleapis.com `
    artifactregistry.googleapis.com `
    --project $ProjectId

$apiToken = Read-SecretValue "WHATCONVERTS_API_TOKEN" "Paste WHATCONVERTS_API_TOKEN"
$apiSecret = Read-SecretValue "WHATCONVERTS_API_SECRET" "Paste WHATCONVERTS_API_SECRET"
if (-not $apiToken) { throw "WHATCONVERTS_API_TOKEN is empty" }
if (-not $apiSecret) { throw "WHATCONVERTS_API_SECRET is empty" }

Ensure-Secret $TokenSecretName $apiToken
Ensure-Secret $SecretSecretName $apiSecret

$accountId = Get-EnvValue "WHATCONVERTS_ACCOUNT_ID"
$profileId = Get-EnvValue "WHATCONVERTS_PROFILE_ID"

$projectNumber = (gcloud projects describe $ProjectId --format="value(projectNumber)").Trim()

$envVars = "MCP_TRANSPORT=http,HOST=0.0.0.0,CLOUD_RUN_REGION=$Region,CLOUD_RUN_PROJECT_NUMBER=$projectNumber"
if ($accountId) { $envVars += ",WHATCONVERTS_ACCOUNT_ID=$accountId" }
if ($profileId) { $envVars += ",WHATCONVERTS_PROFILE_ID=$profileId" }

$secretsArg = "WHATCONVERTS_API_TOKEN=${TokenSecretName}:latest,WHATCONVERTS_API_SECRET=${SecretSecretName}:latest"

Write-Host "Building and deploying from source (Dockerfile)..."
gcloud run deploy $Service `
    --project $ProjectId `
    --region $Region `
    --source . `
    --command python `
    --args "whatconverts_mcp_server.py" `
    --set-env-vars $envVars `
    --set-secrets $secretsArg `
    --allow-unauthenticated `
    --session-affinity `
    --min-instances 1 `
    --max-instances 1 `
    --timeout 300 `
    --port 8080

$url = gcloud run services describe $Service `
    --project $ProjectId `
    --region $Region `
    --format="value(status.url)"

Write-Host "Setting MCP_PUBLIC_URL=$url for Claude OAuth discovery..."
gcloud run services update $Service `
    --project $ProjectId `
    --region $Region `
    --update-env-vars "MCP_PUBLIC_URL=$url"

Write-Host ""
Write-Host "Deployed. MCP connector URL (use this exact path):"
Write-Host "  $url/mcp"
Write-Host ""
Write-Host "Verify OAuth discovery:"
Write-Host "  $url/.well-known/oauth-authorization-server"
Write-Host ""
Write-Host "Cursor mcp.json:"
Write-Host ("  `"whatconverts`": { `"url`": `"$url/mcp`" }")
Write-Host ""
Write-Host "Claude.ai:"
Write-Host "  Settings -> Connectors -> Add custom connector"
Write-Host "  Name: WhatConverts (or any name)"
Write-Host "  URL:  $url/mcp"
Write-Host "  Leave Advanced OAuth Client ID empty (server supports DCR)."
Write-Host "  Click Connect — browser may briefly authorize, then tools appear."
Write-Host ""
Write-Host "Security note: service is publicly reachable; OAuth restricts tokens to Claude redirects."
