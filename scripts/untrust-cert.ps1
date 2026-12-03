# Removes mitmproxy's certificate from your trusted roots.
certutil -user -delstore Root mitmproxy
Write-Host "Removed. To also destroy the private key, delete: $env:USERPROFILE\.mitmproxy" -ForegroundColor Green
