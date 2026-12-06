# A real mouse click / double click at a window position (offset from the right / top edge, physical px).
# Moves the REAL cursor for about a second and restores it afterwards - use sparingly.
# The DevTools protocol injects input behind the native hit test, so it cannot catch problems
# like a button area being treated as caption; only a real click can.
#   pwsh -NoProfile -File tests/native_click.ps1 -Hwnd <handle> -Action click|dblclick -Dx <from right> -Dy <from top>
# ASCII only on purpose.
param(
    [long]$Hwnd = 0,
    [string]$Action = 'click',
    [int]$Dx = 0,
    [int]$Dy = 0
)
Add-Type -Namespace Wx -Name N -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
[DllImport("user32.dll")] public static extern bool GetCursorPos(out P p);
[DllImport("user32.dll")] public static extern void keybd_event(byte key, byte scan, uint flags, System.UIntPtr extra);
[DllImport("user32.dll")] public static extern void mouse_event(uint flags, uint dx, uint dy, uint data, System.UIntPtr extra);
public struct P { public int X; public int Y; }
'@
[void][Wx.N]::SetProcessDPIAware()
Add-Type @'
using System;
using System.Runtime.InteropServices;
public struct R5 { public int L, T, Rt, B; }
public static class WN5 {
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out R5 r);
}
'@
$h = [IntPtr]$Hwnd
# A background process is not allowed to steal the foreground; the classic way around it is to
# tap ALT first (releases the foreground lock). Without this the click may only activate the
# window (eaten), which would make this helper fail on its first click.
[void][Wx.N]::keybd_event(0x12, 0, 0, [UIntPtr]::Zero)              # ALT down
[void][Wx.N]::SetForegroundWindow($h)
[void][Wx.N]::keybd_event(0x12, 0, 2, [UIntPtr]::Zero)              # ALT up (KEYEVENTF_KEYUP)
Start-Sleep -Milliseconds 250
$cur = New-Object Wx.N+P
[void][Wx.N]::GetCursorPos([ref]$cur)
$rect = New-Object R5
[void][WN5]::GetWindowRect($h, [ref]$rect)
$x = $rect.Rt - $Dx
$y = $rect.T + $Dy
[void][Wx.N]::SetCursorPos($x, $y)
Start-Sleep -Milliseconds 120
# LEFTDOWN=0x2 LEFTUP=0x4
[Wx.N]::mouse_event(0x2, 0, 0, 0, [UIntPtr]::Zero)
[Wx.N]::mouse_event(0x4, 0, 0, 0, [UIntPtr]::Zero)
if ($Action -eq 'dblclick') {
    Start-Sleep -Milliseconds 70
    [Wx.N]::mouse_event(0x2, 0, 0, 0, [UIntPtr]::Zero)
    [Wx.N]::mouse_event(0x4, 0, 0, 0, [UIntPtr]::Zero)
}
Start-Sleep -Milliseconds 150
[void][Wx.N]::SetCursorPos($cur.X, $cur.Y)
"clicked $Action at $x,$y"
