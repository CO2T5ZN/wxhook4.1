# Window state of the verification instance: the Electron main process started with --remote-debugging-port=<Port>.
# Electron's DevTools protocol has no "get window bounds" command (that is Chrome only), so the window is asked directly.
# ASCII only on purpose, so the file reads the same under Windows PowerShell 5.1 and pwsh 7.
#
#   pwsh -NoProfile -File tests/winstate.ps1                 -> JSON { pid, handle, visible, minimized, maximized, dpi, left, top, width, height }
#   pwsh -NoProfile -File tests/winstate.ps1 -Restore        -> restore / show the window, then print the state
#   pwsh -NoProfile -File tests/winstate.ps1 -Width 980 -Height 640   -> resize the window (position kept), then print the state
#   pwsh -NoProfile -File tests/winstate.ps1 -List           -> list every Electron main process (which one is the verification instance)
#   pwsh -NoProfile -File tests/winstate.ps1 -Windows        -> JSON list of every top-level window of the verification instance
#   pwsh -NoProfile -File tests/winstate.ps1 -DismissDialog  -> close a system dialog the instance is showing (same as its Cancel button)
param(
    [int]$Port = 9333,
    [switch]$Restore,
    [switch]$List,
    [switch]$Windows,
    [switch]$DismissDialog,
    [int]$Width = 0,
    [int]$Height = 0
)

Add-Type -Namespace Wx -Name U -MemberDefinition @'
[DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
[DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
[DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
[DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr h, int cmd);
[DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
[DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h, int x, int y, int w, int ht, bool repaint);
[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
[DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
[DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc callback, IntPtr param);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr h, System.Text.StringBuilder name, int max);
[DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder text, int max);
[DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
public delegate bool EnumProc(IntPtr h, IntPtr param);
public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
'@

# JSON as pure ASCII: every non-ASCII character (window titles are Chinese) becomes \uXXXX,
# so the output means the same thing whatever code page the console uses. The Node side reads UTF-8.
function Write-Json($value) {
    $json = ConvertTo-Json -InputObject $value -Compress -Depth 4
    [regex]::Replace($json, '[^\x00-\x7F]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
}

$mains = Get-CimInstance Win32_Process -Filter "Name='electron.exe'" | Where-Object { $_.CommandLine -notmatch '--type=' }
if ($List) {
    foreach ($m in $mains) {
        '{0} | started {1} | debug port {2} | {3}' -f $m.ProcessId, $m.CreationDate.ToString('HH:mm:ss'), ($m.CommandLine -match '--remote-debugging-port=(\d+)' ? $Matches[1] : '-'), $m.CommandLine
    }
    exit 0
}

$mine = $mains | Where-Object { $_.CommandLine -match "--remote-debugging-port=$Port(\s|$)" } | Select-Object -First 1
if (-not $mine) { Write-Error "no Electron main process with --remote-debugging-port=$Port"; exit 1 }
$script:procId = [uint32]$mine.ProcessId

# Every top-level window of that process, found by enumerating: (Get-Process).MainWindowHandle turns zero
# as soon as the window is hidden in the tray, and the tray tests need the window exactly then.
$script:found = New-Object System.Collections.ArrayList
$callback = [Wx.U+EnumProc]{
    param([IntPtr]$h, [IntPtr]$lparam)
    [uint32]$owner = 0
    [void][Wx.U]::GetWindowThreadProcessId($h, [ref]$owner)
    if ($owner -eq $script:procId) {
        $name = New-Object System.Text.StringBuilder 256
        $text = New-Object System.Text.StringBuilder 512
        [void][Wx.U]::GetClassName($h, $name, $name.Capacity)
        [void][Wx.U]::GetWindowText($h, $text, $text.Capacity)
        $r = New-Object Wx.U+RECT
        [void][Wx.U]::GetWindowRect($h, [ref]$r)
        [void]$script:found.Add([pscustomobject]@{ handle = $h.ToInt64(); class = $name.ToString(); title = $text.ToString()
            visible = [Wx.U]::IsWindowVisible($h); width = $r.Right - $r.Left; height = $r.Bottom - $r.Top })
    }
    return $true
}
[void][Wx.U]::EnumWindows($callback, [IntPtr]::Zero)
$tops = @($script:found)
if ($Windows) { Write-Json $tops; exit 0 }

# A system dialog the instance is showing (class #32770). WM_CLOSE on a message box is the same as its Cancel button.
if ($DismissDialog) {
    $dialog = $tops | Where-Object { $_.class -eq '#32770' -and $_.visible } | Select-Object -First 1
    if ($dialog) { [void][Wx.U]::PostMessage([IntPtr]$dialog.handle, 0x0010, [IntPtr]::Zero, [IntPtr]::Zero); 'dismissed'; exit 0 }
    exit 1
}

# The app window is the BrowserWindow: class Chrome_WidgetWin_1 and it has a title
$app = $tops | Where-Object { $_.class -eq 'Chrome_WidgetWin_1' -and $_.title } | Select-Object -First 1
if (-not $app) { Write-Error "the verification instance (pid $script:procId) has no app window"; exit 1 }
$h = [IntPtr]$app.handle
if ($Restore) { [void][Wx.U]::ShowWindowAsync($h, 9) }    # 9 = SW_RESTORE
$r = New-Object Wx.U+RECT
[void][Wx.U]::GetWindowRect($h, [ref]$r)
if ($Width -gt 0 -and $Height -gt 0) {
    [void][Wx.U]::MoveWindow($h, $r.Left, $r.Top, $Width, $Height, $true)    # keep the position, change the size
    Start-Sleep -Milliseconds 300                                                   # let the window settle before reporting
    [void][Wx.U]::GetWindowRect($h, [ref]$r)
}
Write-Json @{ pid = $script:procId; handle = $h.ToInt64(); visible = [Wx.U]::IsWindowVisible($h); minimized = [Wx.U]::IsIconic($h); maximized = [Wx.U]::IsZoomed($h)
   dpi = [Wx.U]::GetDpiForWindow($h); left = $r.Left; top = $r.Top; width = $r.Right - $r.Left; height = $r.Bottom - $r.Top }
