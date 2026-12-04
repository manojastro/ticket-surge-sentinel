# Run this yourself. It saves a Bedrock API key from your clipboard into .env (never displayed),
# tests Claude, and if the test passes rebuilds the PDFs and restarts the demo.
$root = Split-Path $PSScriptRoot -Parent
$envFile = Join-Path $root '.env'
$python = Join-Path $root '.venv\Scripts\python.exe'
$tasks = Join-Path $root 'scripts\tasks.py'

function Set-EnvValue([string]$name, [string]$value) {
    $lines = @(Get-Content -LiteralPath $envFile)
    if ($lines -match "^$name=") { $lines = $lines -replace "^$name=.*", "$name=$value" }
    else { $lines += "$name=$value" }
    Set-Content -LiteralPath $envFile -Value $lines
}

Read-Host 'In the AWS console click COPY on your Bedrock API key, then press Enter here'
$key = "$(Get-Clipboard -Raw)".Trim()
if ($key -notlike 'bedrock-api-key-*') {
    Write-Host 'The clipboard does not hold a Bedrock key. Run this script again.'
    exit 1
}
Set-EnvValue 'AWS_BEARER_TOKEN_BEDROCK' $key
Set-EnvValue 'AWS_REGION' 'us-east-1'
Set-EnvValue 'SENTINEL_LLM' 'bedrock'
$key = $null
Set-Clipboard -Value ' '

Write-Host 'Testing Claude on Bedrock (one real call)...'
& $python $tasks bedrock-check
if ($LASTEXITCODE -ne 0) {
    Set-EnvValue 'SENTINEL_LLM' 'rules'
    Write-Host 'TEST FAILED. The app is set back to rules. Send the lines above, without account numbers.'
    exit 1
}

Write-Host 'TEST PASSED. Rebuilding the PDFs and restarting the demo...'
& $python $tasks submission
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
Write-Host 'Open http://localhost:8000/incidents  (keep this window open; Ctrl+C stops the demo)'
& $python $tasks demo
