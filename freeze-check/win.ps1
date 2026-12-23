param([string]$what, [int]$id)
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type @'
using System; using System.Text; using System.Runtime.InteropServices; using System.Collections.Generic;
public static class W {
  delegate bool P(IntPtr h, IntPtr l);
  [DllImport("user32")] static extern bool EnumWindows(P p, IntPtr l);
  [DllImport("user32")] static extern bool EnumChildWindows(IntPtr h, P p, IntPtr l);
  [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h, out int pid);
  [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32")] public static extern bool IsHungAppWindow(IntPtr h);
  [DllImport("user32")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32")] public static extern void mouse_event(uint f, uint x, uint y, uint d, IntPtr e);
  [StructLayout(LayoutKind.Sequential)] public struct R { public int L, T, Rr, B; }
  [DllImport("user32")] public static extern bool GetWindowRect(IntPtr h, out R r);
  public static string Cls(IntPtr h) { var s = new StringBuilder(200); GetClassName(h, s, 200); return s.ToString(); }
  public static string Txt(IntPtr h) { var s = new StringBuilder(500); GetWindowText(h, s, 500); return s.ToString(); }
  public static List<IntPtr> All(int pid) { var l = new List<IntPtr>(); EnumWindows((h, x) => { int p; GetWindowThreadProcessId(h, out p); if (p == pid && IsWindowVisible(h)) l.Add(h); return true; }, IntPtr.Zero); return l; }
}
'@
$all = [W]::All($id)
$main = $all | Where-Object { [W]::Cls($_) -like 'Chrome_WidgetWin*' -and [W]::Txt($_) } | Select-Object -First 1
$box = $all | Where-Object { [W]::Cls($_) -eq '#32770' } | Select-Object -First 1
switch ($what) {
  'hung' { if ($main) { [W]::IsHungAppWindow($main) } }
  'click' { if ($main) { $r = New-Object W+R; [void][W]::GetWindowRect($main, [ref]$r); [void][W]::SetForegroundWindow($main); [void][W]::SetCursorPos(($r.L + $r.Rr) / 2, ($r.T + $r.B) / 2); [W]::mouse_event(2, 0, 0, 0, 0); [W]::mouse_event(4, 0, 0, 0, 0) } }
  'dialog' { if ($box) { 'dialog: ' + [W]::Txt($box) } }
'reload' { if ($box) { $r = New-Object W+R; [void][W]::GetWindowRect($box, [ref]$r); [void][W]::SetCursorPos($r.L + 0.725 * ($r.Rr - $r.L), $r.T + 0.87 * ($r.B - $r.T)); Start-Sleep -Milliseconds 200; [W]::mouse_event(2, 0, 0, 0, 0); [W]::mouse_event(4, 0, 0, 0, 0) } }
  'shot' {
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object Drawing.Bitmap $b.Width, $b.Height
    $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size)
    $m = New-Object IO.MemoryStream; $jpg = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg'
    $q = New-Object Drawing.Imaging.EncoderParameters 1; $q.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality), ([long]45)
    $i.Save($m, $jpg, $q); [Convert]::ToBase64String($m.ToArray())
  }
}
