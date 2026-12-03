# Turns the system proxy back to how it was before proxy-on.ps1.
$k = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
$root = Split-Path $PSScriptRoot -Parent
$backup = Join-Path $root "data\proxy-backup.json"
if (Test-Path $backup) {
    $b = Get-Content $backup | ConvertFrom-Json
    foreach ($name in "ProxyServer", "ProxyOverride") {
        if ($null -ne $b.$name) { Set-ItemProperty $k $name $b.$name } else { Remove-ItemProperty $k $name -ErrorAction SilentlyContinue }
    }
    Set-ItemProperty $k ProxyEnable ([int]($b.ProxyEnable -as [int]))
    Remove-Item $backup
} else {
    Set-ItemProperty $k ProxyEnable 0
}
. (Join-Path $PSScriptRoot "refresh-proxy.ps1")
Write-Host "System proxy restored." -ForegroundColor Green
