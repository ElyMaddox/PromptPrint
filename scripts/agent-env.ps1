# For command-line AI tools such as Claude Code (`claude`), Codex and your own scripts.
# Dot-source it in a terminal, then run your tool in that same terminal:
#     . .\scripts\agent-env.ps1
#     claude
# Claude Code is recognized automatically and labelled "Claude Code" on the dashboard.
$env:HTTPS_PROXY = "http://127.0.0.1:8080"
$env:HTTP_PROXY  = "http://127.0.0.1:8080"
$env:NO_PROXY    = "localhost,127.0.0.1"
$env:NODE_EXTRA_CA_CERTS = Join-Path $env:USERPROFILE ".mitmproxy\mitmproxy-ca-cert.pem"
Write-Host "This terminal now routes through PromptPrint. Close it to undo." -ForegroundColor Green
