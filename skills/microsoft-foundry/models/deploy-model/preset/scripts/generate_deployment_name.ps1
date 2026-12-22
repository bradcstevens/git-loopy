# Generated from `skills/microsoft-foundry/models/deploy-model/scripts/generate_deployment_name.ps1` by `scripts/sync-shared-skill-resources.py`; do not edit directly.
<#
.SYNOPSIS
    Generate a unique Azure OpenAI deployment name inside an AI Services account.
.PARAMETER AccountName
    Cognitive Services / Foundry account name.
.PARAMETER ResourceGroup
    Resource group name.
.PARAMETER ModelName
    Base model name (e.g., "gpt-4o").
.PARAMETER SubscriptionId
    Optional Azure subscription ID.
#>
param(
    [Parameter(Mandatory = $true)][string]$AccountName,
    [Parameter(Mandatory = $true)][string]$ResourceGroup,
    [Parameter(Mandatory = $true)][string]$ModelName,
    [string]$SubscriptionId = ""
)

$ErrorActionPreference = "Stop"

if ($ModelName -notmatch '^[A-Za-z0-9._-]{2,60}$') {
    throw "Invalid base model name '$ModelName' for deployment naming."
}

$azArgs = @(
    "cognitiveservices", "account", "deployment", "list",
    "--name", $AccountName,
    "--resource-group", $ResourceGroup,
    "--query", "[].name",
    "-o", "json"
)
if ($SubscriptionId) {
    $azArgs += @("--subscription", $SubscriptionId)
}

$raw = & az @azArgs
if ($LASTEXITCODE -ne 0) {
    throw "Failed to list existing deployments for account '$AccountName'."
}
$existing = @()
if ($raw) {
    $parsed = $raw | Out-String | ConvertFrom-Json
    if ($null -ne $parsed) {
        $existing = @($parsed)
    }
}

if ($existing -notcontains $ModelName) {
    Write-Output $ModelName
    return
}

$suffix = 2
while ($existing -contains "$ModelName-$suffix") {
    $suffix++
}
Write-Output "$ModelName-$suffix"
