# click_login.ps1 — 给定 PID，点它登录窗口上的"进入微信"按钮（DPI 感知，机制同 recover.ps1）。
param([uint32]$TargetPid = 0)
$ErrorActionPreference = 'Continue'
Add-Type @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class CL2 {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern uint SendInput(uint n, INPUT[] i, int size);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int n);
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] public struct INPUTU { [FieldOffset(0)] public MOUSEINPUT mi; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTU u; }
  public static List<string> WindowsOf(uint want) {
    var o = new List<string>();
    EnumWindows((h, l) => { uint pid; GetWindowThreadProcessId(h, out pid);
      if (pid == want && IsWindowVisible(h)) { var sb = new StringBuilder(256); GetWindowText(h, sb, 256); RECT r; GetWindowRect(h, out r);
        o.Add(h.ToString() + "|" + sb + "|" + r.L + "," + r.T + "," + r.R + "," + r.B); }
      return true; }, IntPtr.Zero);
    return o;
  }
  public static void ClickPhysical(int x, int y, int sw, int sh) {
    int nx = (int)((long)x * 65535 / (sw - 1)), ny = (int)((long)y * 65535 / (sh - 1));
    INPUT[] a = new INPUT[3];
    a[0].type = 0; a[0].u.mi.dx = nx; a[0].u.mi.dy = ny; a[0].u.mi.dwFlags = 0x8001;
    a[1].type = 0; a[1].u.mi.dx = nx; a[1].u.mi.dy = ny; a[1].u.mi.dwFlags = 0x8002;
    a[2].type = 0; a[2].u.mi.dx = nx; a[2].u.mi.dy = ny; a[2].u.mi.dwFlags = 0x8004;
    SendInput(3, a, Marshal.SizeOf(typeof(INPUT)));
  }
}
'@
[CL2]::SetThreadDpiAwarenessContext([IntPtr](-4)) | Out-Null
if ($TargetPid -eq 0) { $TargetPid = (Get-Process Weixin | Where-Object { $_.MainWindowTitle } | Select-Object -First 1).Id }
$ws = [CL2]::WindowsOf($TargetPid)
$win = $null
foreach ($w in $ws) {
  $q = $w.Split('|'); $x = $q[2].Split(',')
  $wq = [int]$x[2] - [int]$x[0]; $hq = [int]$x[3] - [int]$x[1]
  if ($wq -ge 280 -and $wq -le 420 -and $hq -ge 360 -and $hq -le 560) { $win = $w }
}
if (-not $win) { "login window not found for pid=$TargetPid; windows: " + ($ws -join ' ; '); exit 1 }
$q = $win.Split('|'); $x = $q[2].Split(',')
$hwnd = [IntPtr][long]$q[0]
"login window hwnd=$($q[0]) rect=$($q[2])"
$fx = 148 / 294.0; $fy = 352 / 387.0        # 进入微信 按钮（截图中约在窗口 50% 宽、91% 高）
$px = [int]([int]$x[0] + ([int]$x[2] - [int]$x[0]) * $fx)
$py = [int]([int]$x[1] + ([int]$x[3] - [int]$x[1]) * $fy)
$sw = [CL2]::GetSystemMetrics(0); $sh = [CL2]::GetSystemMetrics(1)
[CL2]::BringWindowToTop($hwnd) | Out-Null
Start-Sleep -Milliseconds 300
[CL2]::ClickPhysical($px, $py, $sw, $sh)
"clicked ($px,$py) screen=$sw x $sh"
# 等主窗口（宽 > 800）
$main = $false
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  foreach ($w in [CL2]::WindowsOf($TargetPid)) { $q2 = $w.Split('|'); $x2 = $q2[2].Split(','); if (([int]$x2[2] - [int]$x2[0]) -gt 800) { $main = $true } }
  if ($main) { break }
}
if ($main) { "main window up" } else { "main window not detected yet (login may need phone confirmation)" }
