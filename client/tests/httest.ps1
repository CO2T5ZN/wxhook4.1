# Ask Windows which points of a window are the caption (drag area) and which are page content,
# via WM_NCHITTEST. The DevTools protocol injects synthetic input that bypasses this hit test,
# so a broken draggable-region map is invisible to DOM assertions - this asks the OS directly.
#   pwsh -NoProfile -File tests/httest.ps1 -Hwnd <handle> -Points "320,18;115,18"
# Prints JSON [{ dx, dy, pageX, pageY, code, name }]. ASCII only on purpose.
param(
    [long]$Hwnd = 0,
    [string]$Points = ''
)
Add-Type -Namespace Wx -Name H -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
'@
[void][Wx.H]::SetProcessDPIAware()
Add-Type @'
using System;
using System.Runtime.InteropServices;
public struct R4 { public int L, T, Rt, B; }
public static class WT4 {
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out R4 r);
}
'@
$names = @{ 0 = 'HTERROR'; 1 = 'HTCLIENT'; 2 = 'HTCAPTION'; 3 = 'HTSYSMENU'; 4 = 'HTGROWBOX'; 5 = 'HTMENU'; 6 = 'HTHSCROLL'; 7 = 'HTVSCROLL'; 8 = 'HTLEFT'; 9 = 'HTRIGHT'; 10 = 'HTTOP'; 11 = 'HTTOPLEFT'; 12 = 'HTTOPRIGHT'; 13 = 'HTBOTTOM'; 14 = 'HTBOTTOMLEFT'; 15 = 'HTBOTTOMRIGHT'; 16 = 'HTBORDER'; 18 = 'HTCLOSE'; 20 = 'HTMAXBUTTON'; 21 = 'HTMINBUTTON' }
$h = [IntPtr]$Hwnd
$rect = New-Object R4
[void][WT4]::GetWindowRect($h, [ref]$rect)
$result = foreach ($pair in ($Points -split ';')) {
    $parts = $pair -split ','
    $dx = [int]$parts[0]
    $dy = [int]$parts[1]
    $x = $rect.Rt - $dx
    $y = $rect.T + $dy
    $lparam = [IntPtr](($y -band 0xFFFF) -shl 16 -bor ($x -band 0xFFFF))
    $code = [Wx.H]::SendMessage($h, 0x84, [IntPtr]::Zero, $lparam)    # WM_NCHITTEST
    [pscustomobject]@{ dx = $dx; dy = $dy; pageX = ($rect.Rt - $dx) - $rect.L - 8; pageY = $dy; code = [int]$code; name = $names[[int]$code] }
}
# JSON as pure ASCII: every non-ASCII character becomes \uXXXX, so the output means the same
# thing whatever code page the console uses. The Node side reads UTF-8.
$json = ConvertTo-Json -InputObject @($result) -Compress -Depth 3
[regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
