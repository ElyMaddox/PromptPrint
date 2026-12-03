<#
.SYNOPSIS
  Start PromptPrint: set up (first run only), start the capture proxy and dashboard in the
  background, route Windows traffic through the proxy, and open the dashboard.

.DESCRIPTION
  Safe to run again: anything already done or already running is skipped.
  Stop everything with .\down.ps1

  powershell -ExecutionPolicy Bypass -File .\up.ps1
  powershell -ExecutionPolicy Bypass -File .\up.ps1 -NoSystemProxy -NoBrowser

.PARAMETER NoSystemProxy
  Don't change Windows proxy settings (only tools pointed at the proxy by hand are captured,
  e.g. Claude Code via scripts\agent-env.ps1 or the grader via scripts\grader.ps1).
.PARAMETER NoBrowser
  Don't open the dashboard.
.PARAMETER Force
  Turn on the system proxy even if this PC uses a proxy auto-config script (work networks).
#>
param([switch]$NoSystemProxy, [switch]$NoBrowser, [switch]$Force)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Root = $PSScriptRoot
$Data = Join-Path $Root "data"
New-Item -ItemType Directory -Force $Data | Out-Null
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Ports = @{ Proxy = 8080; Grader = 8081; Dashboard = 8787 }

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Ok($text) { Write-Host "    $text" -ForegroundColor Green }
function Info($text) { Write-Host "    $text" -ForegroundColor DarkGray }
function Fail($text) { Write-Host "    $text" -ForegroundColor Red; exit 1 }
function Listening($port) {
    [bool](Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

# ---- 1. Python environment -------------------------------------------------------------
Step "Python environment"
if (-not (Test-Path $Py)) {
    $base = $null
    $candidates = @(@{ Exe = "py"; Pre = @("-3") }, @{ Exe = "python"; Pre = @() })
    foreach ($cand in $candidates) {
        if (Get-Command $cand.Exe -ErrorAction SilentlyContinue) {
            $pre = $cand.Pre
            $ver = & $cand.Exe @pre -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($ver -and [version]$ver -ge [version]"3.12") { $base = $cand; break }
        }
    }
    if (-not $base) { Fail "Python 3.12 or newer is required. Install it from https://www.python.org and run this again." }
    Info "Creating .venv with Python $ver"
    $pre = $base.Pre
    & $base.Exe @pre -m venv .venv
    & $Py -m pip install --quiet --upgrade pip
    & $Py -m pip install --quiet -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Fail "Installing requirements failed (see the messages above)." }
}
Ok "Ready ($(& $Py --version))"

# ---- 2. Proxy certificate --------------------------------------------------------------
Step "Proxy certificate"
$CertDir = Join-Path $env:USERPROFILE ".mitmproxy"
$Cer = Join-Path $CertDir "mitmproxy-ca-cert.cer"
if (-not (Test-Path $Cer)) {
    # Create mitmproxy's local certificate authority without starting the proxy.
    & $Py -c "from pathlib import Path; from mitmproxy.certs import CertStore; CertStore.from_store(Path.home() / '.mitmproxy', 'mitmproxy', 2048)"
}
$cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2 $Cer
$trusted = Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $cert.Thumbprint }
if (-not $trusted) {
    Write-Host "    Windows will ask you to confirm installing the 'mitmproxy' certificate. Click Yes." -ForegroundColor Yellow
    Import-Certificate -FilePath $Cer -CertStoreLocation Cert:\CurrentUser\Root | Out-Null
    $trusted = Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $cert.Thumbprint }
    if (-not $trusted) { Fail "The certificate wasn't trusted, so HTTPS capture can't work. Run .\up.ps1 again and click Yes." }
    Info "Restart open browsers so they pick up the certificate."
}
Ok "Trusted (only AI sites are decrypted; remove it with .\down.ps1 -RemoveCert)"

# ---- 3. Background processes -----------------------------------------------------------
Step "Capture proxy and dashboard"
$started = @{}
if (-not (Listening $Ports.Proxy)) {
    $p = Start-Process $Py -ArgumentList "`"$Root\backend\run_capture.py`"" -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$Data\proxy.stdout.log" -RedirectStandardError "$Data\proxy.stderr.log"
    $started.proxy = $p.Id
} else { Info "Proxy already running" }
if (-not (Listening $Ports.Dashboard)) {
    $s = Start-Process $Py -ArgumentList "`"$Root\backend\server.py`"" -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$Data\server.log" -RedirectStandardError "$Data\server.err.log"
    $started.server = $s.Id
} else { Info "Dashboard already running" }
if ($started.Count) {
    $run = @{}
    if (Test-Path "$Data\run.json") { (Get-Content "$Data\run.json" | ConvertFrom-Json).psobject.Properties | ForEach-Object { $run[$_.Name] = $_.Value } }
    foreach ($k in $started.Keys) { $run[$k] = $started[$k] }
    $run | ConvertTo-Json | Set-Content "$Data\run.json"
}

# Wait until everything is actually listening before touching Windows proxy settings.
$deadline = (Get-Date).AddSeconds(45)
while (-not ((Listening $Ports.Proxy) -and (Listening $Ports.Grader) -and (Listening $Ports.Dashboard))) {
    if ((Get-Date) -gt $deadline) {
        Write-Host "    Something didn't start. Last lines of the logs:" -ForegroundColor Red
        foreach ($log in "proxy.log", "proxy.stderr.log", "server.err.log") {
            if (Test-Path "$Data\$log") { Write-Host "    --- $log"; Get-Content "$Data\$log" -Tail 8 | ForEach-Object { Write-Host "    $_" } }
        }
        Fail "Windows proxy settings were NOT changed. Fix the error above, then run .\down.ps1 and .\up.ps1."
    }
    Start-Sleep -Milliseconds 500
}
Ok "Proxy on 127.0.0.1:$($Ports.Proxy) (grader port $($Ports.Grader)), dashboard on http://127.0.0.1:$($Ports.Dashboard)"

# ---- 4. Windows proxy setting ----------------------------------------------------------
Step "Windows proxy setting"
if ($NoSystemProxy) {
    Info "Skipped (-NoSystemProxy). Browsers aren't captured; CLI tools can use scripts\agent-env.ps1."
} else {
    $k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $cur = Get-ItemProperty $k
    if ($cur.ProxyEnable -eq 1 -and $cur.ProxyServer -eq "127.0.0.1:$($Ports.Proxy)") {
        Ok "Already pointing at PromptPrint"
        Write-Host "    If Claude replies don't show up, reload the Claude app (Ctrl+R) so it reconnects through the proxy." -ForegroundColor Yellow
    } else {
        $onArgs = @{}
        if ($Force) { $onArgs.Force = $true }
        & (Join-Path $Root "scripts\proxy-on.ps1") @onArgs
        if ((Get-ItemProperty $k).ProxyEnable -ne 1) { Fail "Couldn't turn on the Windows proxy (see above). Capture of browsers is off." }
        Ok "Browsers and most apps now go through PromptPrint."
        Write-Host "    Reload open AI apps once (Ctrl+R in the Claude desktop app, refresh ChatGPT/Claude tabs)." -ForegroundColor Yellow
        Write-Host "    Connections they opened before this can stay open for minutes and bypass the proxy." -ForegroundColor Yellow
    }
}

# ---- 5. Done ---------------------------------------------------------------------------
if (-not $NoBrowser) { Start-Process "http://127.0.0.1:$($Ports.Dashboard)" }
Write-Host ""
Write-Host "PromptPrint is running." -ForegroundColor Green
Write-Host "  Dashboard:        http://127.0.0.1:$($Ports.Dashboard)"
Write-Host "  Claude Code CLI:  . .\scripts\agent-env.ps1   then   claude"
Write-Host "  AI grader:        powershell -ExecutionPolicy Bypass -File .\scripts\grader.ps1"
Write-Host "  Logs and status:  data\proxy.log, data\proxy-status.json"
Write-Host "  Stop everything:  powershell -ExecutionPolicy Bypass -File .\down.ps1" -ForegroundColor Yellow
