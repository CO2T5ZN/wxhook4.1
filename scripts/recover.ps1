# recover.ps1 — 一键恢复微信运行环境（无人值守用）
# 1) 关闭遗留的 crashpad "错误报告" 对话框  2) 从版本锁定副本启动微信  3) 点击"进入微信"
# 4) 等待主窗口并确认稳定  5) 以 attach 模式启动网关。输出主进程 PID。
param([int]$StableSeconds = 45)
$ErrorActionPreference = 'Continue'
$root = 'D:\Python\wxhook'
$exe = Join-Path $root 'backup\Weixin_4.1.12.55\Weixin.exe'
Add-Type @'
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class Rec {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint m, IntPtr w, IntPtr l);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
  [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h, uint f);
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr ctx);
  [DllImport("user32.dll")] public static extern int GetSystemMetrics(int n);
  [DllImport("user32.dll", SetLastError=true)] public static extern uint SendInput(uint n, INPUT[] i, int size);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
  [StructLayout(LayoutKind.Sequential)] public struct MOUSEINPUT { public int dx, dy; public uint mouseData, dwFlags, time; public IntPtr dwExtraInfo; }
  [StructLayout(LayoutKind.Explicit)] public struct INPUTU { [FieldOffset(0)] public MOUSEINPUT mi; }
  [StructLayout(LayoutKind.Sequential)] public struct INPUT { public uint type; public INPUTU u; }
  public static List<string> Windows(uint want) {
    var o = new List<string>();
    EnumWindows((h, l) => {
      uint pid; GetWindowThreadProcessId(h, out pid);
      if ((want == 0 || pid == want) && IsWindowVisible(h)) {
        var sb = new StringBuilder(256); GetWindowText(h, sb, 256);
        RECT r; GetWindowRect(h, out r);
        o.Add(h.ToString() + "|" + pid + "|" + sb + "|" + r.L + "," + r.T + "," + r.R + "," + r.B);
      }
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
[Rec]::SetThreadDpiAwarenessContext([IntPtr](-4)) | Out-Null

# 1) 关闭遗留的错误报告框（crashpad_handler 的 #32770）
foreach ($w in [Rec]::Windows(0)) {
  $p = $w.Split('|')
  $proc = (Get-Process -Id ([int]$p[1]) -ErrorAction SilentlyContinue).ProcessName
  if ($proc -eq 'crashpad_handler') { $h = [IntPtr][long]$p[0]; [Rec]::PostMessage($h, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero) | Out-Null; "closed crash dialog hwnd=$($p[0]) pid=$($p[1])" }
}
Start-Sleep -Milliseconds 800

# 2) 启动
Get-Process Weixin -ErrorAction SilentlyContinue | ForEach-Object { "WARNING: weixin already running pid=$($_.Id)"; exit 0 }
$p = Start-Process -FilePath $exe -WorkingDirectory (Split-Path $exe) -PassThru
"launched pid=$($p.Id)"
# 3) 等待登录窗口（294x387 逻辑）
$login = $null
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  $ws = [Rec]::Windows([uint32]$p.Id)
  foreach ($w in $ws) { $q = $w.Split('|'); $x = $q[3].Split(',') ; $wq = [int]$x[2]-[int]$x[0]; $hq = [int]$x[3]-[int]$x[1]; if ($wq -ge 340 -and $wq -le 400 -and $hq -ge 440 -and $hq -le 520) { $login = $w } }
  if ($login) { break }
}
if (-not $login) { "ERROR: login window not found"; exit 1 }
$q = $login.Split('|'); $x = $q[3].Split(',')
$hwnd = [IntPtr][long]$q[0]
$scale = ([int]$x[2] - [int]$x[0]) / 294.0
"login window hwnd=$($q[0]) rect=$($q[3]) scale=$scale"
Start-Sleep -Seconds 2
$px = [int]$x[0] + [int](148 * $scale); $py = [int]$x[1] + [int](296 * $scale)
$sw = [Rec]::GetSystemMetrics(0); $sh = [Rec]::GetSystemMetrics(1)
$pt = New-Object Rec+POINT; $pt.X = $px; $pt.Y = $py
$top = [Rec]::GetAncestor([Rec]::WindowFromPoint($pt), 2)
if ($top -ne $hwnd) { "ERROR: login button covered by hwnd=$top"; exit 1 }
[Rec]::BringWindowToTop($hwnd) | Out-Null
Start-Sleep -Milliseconds 200
[Rec]::ClickPhysical($px, $py, $sw, $sh)
"clicked login at ($px,$py)"
# 4) 等待主窗口（宽 > 800）
$main = $false
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Milliseconds 500
  foreach ($w in [Rec]::Windows([uint32]$p.Id)) { $q2 = $w.Split('|'); $x2 = $q2[3].Split(','); if (([int]$x2[2]-[int]$x2[0]) -gt 800) { $main = $true } }
  if ($main) { break }
}
if (-not $main) { "ERROR: main window not found after click"; exit 1 }
"main window up; waiting $StableSeconds s for stability"
for ($i = 0; $i -lt $StableSeconds; $i += 5) {
  Start-Sleep -Seconds 5
  if (-not (Get-Process -Id $p.Id -ErrorAction SilentlyContinue)) { "ERROR: process exited during stability wait"; exit 1 }
}
"stable pid=$($p.Id)"
# 5) attach 网关
Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Path -like 'D:\Python\wxhook\*' } | ForEach-Object { try { Stop-Process -Id $_.Id -Force } catch {} }
Remove-Item "$root\logs\gateway_cmd.jsonl", "$root\logs\gateway_result.jsonl" -ErrorAction SilentlyContinue
Start-Process -FilePath "$root\.venv\Scripts\python.exe" -ArgumentList 'research/gateway.py', "attach:$($p.Id)" -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput "$root\logs\gateway_out.txt" -RedirectStandardError "$root\logs\gateway_err.txt"
Start-Sleep -Seconds 8
"PID=$($p.Id)"
