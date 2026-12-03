# Tells Windows apps that proxy settings changed (used by proxy-on / proxy-off).
try {
    if (-not ("PP.WinInet" -as [type])) {
        Add-Type -Namespace PP -Name WinInet -MemberDefinition '[DllImport("wininet.dll")] public static extern bool InternetSetOption(System.IntPtr h, int o, System.IntPtr b, int l);'
    }
    [PP.WinInet]::InternetSetOption([IntPtr]::Zero, 39, [IntPtr]::Zero, 0) | Out-Null   # settings changed
    [PP.WinInet]::InternetSetOption([IntPtr]::Zero, 37, [IntPtr]::Zero, 0) | Out-Null   # refresh
} catch { }
