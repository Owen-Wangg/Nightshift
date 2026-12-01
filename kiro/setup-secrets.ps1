# Stores the Kiro API key and GitHub PAT in AgentCore Identity (Token Vault).
# Prompts for each value with hidden input, so the secrets never appear on screen,
# in shell history, or in files. Re-run it to rotate a secret.
#
# Usage:  $env:AWS_PROFILE = "dev"; .\kiro\setup-secrets.ps1
param(
    [string]$Region = "ca-central-1"
)
$ErrorActionPreference = "Stop"

function Read-Secret([string]$Prompt) {
    $secure = Read-Host -Prompt $Prompt -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
}

function Set-ApiKeyProvider([string]$Name, [string]$Prompt) {
    $value = Read-Secret $Prompt
    if ([string]::IsNullOrWhiteSpace($value)) { throw "No value entered for $Name." }
    $exists = aws bedrock-agentcore-control list-api-key-credential-providers --region $Region `
        --query "credentialProviders[?name=='$Name'].name" --output text
    $verb = if ($exists) { "update" } else { "create" }
    aws bedrock-agentcore-control "$verb-api-key-credential-provider" --name $Name --api-key $value `
        --region $Region --query "name" --output text | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Failed to $verb $Name." }
    Write-Host "$Name ${verb}d."
}

Set-ApiKeyProvider "kiro-api-key" "Kiro API key (from app.kiro.dev)"
Set-ApiKeyProvider "github-pat" "GitHub fine-grained PAT (scoped to the agent's repos)"
Write-Host "Done. Keys are fetched fresh each session, so no redeploy is needed."
