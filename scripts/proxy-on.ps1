# Points Windows (browsers, VS Code, most apps) at the capture proxy.
# Saves your current settings first so proxy-off.ps1 can put them back.
param([switch]$Force)
$k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$root = Split-Path $PSScriptRoot -Parent
$backup = Join-Path $root "data\proxy-backup.json"
$cur = Get-ItemProperty $k
if ($cur.AutoConfigURL -and -not $Force) {
    Write-Warning "This PC uses a proxy auto-config script ($($cur.AutoConfigURL)), common on work networks."
    Write-Warning "Overriding it may cut off internet access. See README 'Work networks'. Use -Force to continue anyway."
    exit 1
}
New-Item -ItemType Directory -Force (Split-Path $backup) | Out-Null
if (-not (Test-Path $backup)) {
    @{ ProxyEnable = $cur.ProxyEnable; ProxyServer = $cur.ProxyServer; ProxyOverride = $cur.ProxyOverride } |
        ConvertTo-Json | Set-Content $backup
}
Set-ItemProperty $k ProxyServer "127.0.0.1:8080"
Set-ItemProperty $k ProxyOverride "<local>;localhost;127.0.0.1"
Set-ItemProperty $k ProxyEnable 1
. (Join-Path $PSScriptRoot "refresh-proxy.ps1")
Write-Host "System proxy ON (127.0.0.1:8080). Keep start.ps1 running, or run proxy-off.ps1, or you'll lose internet." -ForegroundColor Green
