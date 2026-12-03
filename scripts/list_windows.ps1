param([int]$ProcId = 0)
Add-Type @"
using System; using System.Text; using System.Collections.Generic; using System.Runtime.InteropServices;
public class WinEnum {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  public static List<string> List(uint want) {
    var o = new List<string>();
    EnumWindows((h, l) => {
      uint pid; GetWindowThreadProcessId(h, out pid);
      if (want == 0 || pid == want) {
        var sb = new StringBuilder(512); GetWindowText(h, sb, 512);
        var cls = new StringBuilder(256); GetClassName(h, cls, 256);
        RECT r; GetWindowRect(h, out r);
        if (sb.Length > 0 || IsWindowVisible(h))
          o.Add(string.Format("{0}|pid={1}|vis={2}|cls={3}|title={4}|rect={5},{6},{7},{8}", h, pid, IsWindowVisible(h), cls, sb, r.L, r.T, r.R, r.B));
      }
      return true; }, IntPtr.Zero);
    return o;
  }
}
"@
[WinEnum]::List($ProcId) | ForEach-Object { $_ }
