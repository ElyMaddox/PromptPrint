# Adds mitmproxy's certificate to YOUR user's trusted roots so apps accept the proxy.
# Windows will show a security warning asking you to confirm.
$cer = Join-Path $env:USERPROFILE ".mitmproxy\mitmproxy-ca-cert.cer"
if (-not (Test-Path $cer)) {
    Write-Host "No certificate yet. Run .\start.ps1 once (it creates one), then run this again." -ForegroundColor Yellow
    exit 1
}
certutil -user -addstore Root $cer
Write-Host "Trusted. Restart your browser and VS Code. Undo any time with scripts\untrust-cert.ps1" -ForegroundColor Green
