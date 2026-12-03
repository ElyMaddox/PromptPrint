<#
.SYNOPSIS
  Stop PromptPrint: restore Windows proxy settings, then stop the proxy and dashboard.

.DESCRIPTION
  Safe to run any time, even if PromptPrint isn't running. Your captured data stays in data\.

  powershell -ExecutionPolicy Bypass -File .\down.ps1
  powershell -ExecutionPolicy Bypass -File .\down.ps1 -RemoveCert

.PARAMETER RemoveCert
  Also remove the proxy's certificate from your trusted roots and delete its private key
  (%USERPROFILE%\.mitmproxy). Do this when you're finished with PromptPrint.
#>
param([switch]$RemoveCert)

Set-Location $PSScriptRoot
$Root = $PSScriptRoot
$Data = Join-Path $Root "data"
function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    $text" -ForegroundColor Green }

# ---- 1. Windows proxy first, so nothing loses internet while the proxy stops ------------
Step "Windows proxy setting"
$k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$cur = Get-ItemProperty $k
if ((Test-Path "$Data\proxy-backup.json") -or ($cur.ProxyEnable -eq 1 -and $cur.ProxyServer -like "127.0.0.1:808*")) {
    & (Join-Path $Root "scripts\proxy-off.ps1")
} else {
    Ok "Not pointing at PromptPrint (left unchanged)"
}

# ---- 2. Background processes -----------------------------------------------------------
Step "Capture proxy and dashboard"
$ids = @()
if (Test-Path "$Data\run.json") {
    (Get-Content "$Data\run.json" | ConvertFrom-Json).psobject.Properties | ForEach-Object { $ids += [int]$_.Value }
}
# Also catch copies started some other way (e.g. the older start.ps1), matched by script path.
$ours = Get-CimInstance Win32_Process -Filter "Name like 'python%'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -and ($_.CommandLine -like "*$Root\backend\run_capture.py*" -or $_.CommandLine -like "*$Root\backend\server.py*") }
$ids += $ours | ForEach-Object { [int]$_.ProcessId }
$stopped = 0
foreach ($id in ($ids | Sort-Object -Unique)) {
    $proc = Get-Process -Id $id -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -like "python*") { Stop-Process -Id $id -Force; $stopped++ }
}
Remove-Item "$Data\run.json" -ErrorAction SilentlyContinue
if ($stopped) { Ok "Stopped $stopped process(es)" } else { Ok "Nothing was running" }

# ---- 3. Certificate (optional) ---------------------------------------------------------
if ($RemoveCert) {
    Step "Proxy certificate"
    Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Subject -like "*mitmproxy*" } | Remove-Item
    Remove-Item -Recurse -Force (Join-Path $env:USERPROFILE ".mitmproxy") -ErrorAction SilentlyContinue
    Ok "Removed the certificate and deleted its private key"
}

Write-Host ""
Write-Host "PromptPrint is stopped. Your data is still in data\promptprint.db; .\up.ps1 starts it again." -ForegroundColor Green
