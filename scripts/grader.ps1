# Starts the Software AI Grader with its AI traffic routed through PromptPrint's grader port (8081),
# so every Claude Code / Codex request it makes is labelled "AI grader" on the dashboard.
# Keep start.ps1 running first. Usage:
#     powershell -ExecutionPolicy Bypass -File .\scripts\grader.ps1
param([string]$Grader = "C:\dev\SoftwareAIGrader\SoftwareAIGrader", [int]$Port = 8081)

$start = Join-Path $Grader "start.cmd"
if (-not (Test-Path $start)) { Write-Host "Grader not found at $Grader. Pass -Grader <folder>." -ForegroundColor Yellow; exit 1 }
$listening = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listening) { Write-Host "PromptPrint isn't listening on port $Port. Run .\start.ps1 first." -ForegroundColor Yellow; exit 1 }

$env:HTTPS_PROXY = "http://127.0.0.1:$Port"
$env:HTTP_PROXY  = "http://127.0.0.1:$Port"
$env:NO_PROXY    = "localhost,127.0.0.1,::1"      # the grader's own local UI stays direct
$pem = Join-Path $env:USERPROFILE ".mitmproxy\mitmproxy-ca-cert.pem"
if (Test-Path $pem) { $env:NODE_EXTRA_CA_CERTS = $pem }  # Claude Code also trusts the Windows store; this is a backup

Write-Host "Starting the grader through PromptPrint (port $Port). Its AI requests will show as 'AI grader'." -ForegroundColor Green
Write-Host "Only Claude/OpenAI traffic is decrypted; Canvas traffic passes through the proxy still encrypted." -ForegroundColor DarkGray
& $start
