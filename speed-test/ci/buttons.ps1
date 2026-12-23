# Uses the app the way a person would: make files, run the test, copy, remove.
$ErrorActionPreference = 'Stop'
$here = Split-Path $PSScriptRoot
$app = Join-Path $here 'FileListSpeedTest.exe'
$out = Join-Path $here 'results'; New-Item -ItemType Directory -Force $out | Out-Null
$folder = Join-Path $env:LOCALAPPDATA 'FileListSpeedTest\100000 test files'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
Add-Type -Namespace W -Name U -MemberDefinition @'
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr FindWindowW(string c, string t);
[DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr h, int id);
[DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr h);
[DllImport("user32.dll")] public static extern bool PostMessageW(IntPtr h, uint m, IntPtr w, IntPtr l);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr h, System.Text.StringBuilder s, int n);
[DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr SendMessageW(IntPtr h, uint m, IntPtr w, System.Text.StringBuilder l);
'@
function Shot($name) {
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $i = New-Object Drawing.Bitmap $b.Width, $b.Height
    $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size)
    $i.Save((Join-Path $out "$name.png")); $i.Save((Join-Path $out "$name.jpg"), [Drawing.Imaging.ImageFormat]::Jpeg); $g.Dispose(); $i.Dispose()
}
function Text($id, $n = 8000) { $s = New-Object Text.StringBuilder $n; [void][W.U]::SendMessageW([W.U]::GetDlgItem($win, $id), 13, [IntPtr]$n, $s); "$s" }
function Press($id) { if (-not [W.U]::IsWindowEnabled([W.U]::GetDlgItem($win, $id))) { throw "button $id is off" }; [void][W.U]::PostMessageW([W.U]::GetDlgItem($win, $id), 0xF5, 0, 0) }
function Until($what, [scriptblock]$ok, $s = 120) { for ($i = 0; $i -lt $s * 5; $i++) { if (& $ok) { return }; Start-Sleep -Milliseconds 200 }; Shot 'stuck'; throw "waited too long for $what. Status: $(Text 107)" }

$p = Start-Process $app -PassThru
Until 'the window' { $script:win = [W.U]::FindWindowW('FileListSpeedTest', 'File list speed test'); $win -ne 0 } 20
Start-Sleep 1; Write-Host (Text 107); Shot 'app-1-start'
$t = [Diagnostics.Stopwatch]::StartNew(); Press 100; Start-Sleep 2; Write-Host (Text 107)
Until 'the files' { (Text 107) -like '*are ready*' } 480
Write-Host "made in $([int]$t.Elapsed.TotalSeconds) s"
if ([IO.Directory]::GetFiles($folder).Count -ne 100000) { throw 'wrong number of files' }
Press 101; Until 'the test' { (Text 107) -like 'Done.*' }
Start-Sleep 1; Shot 'app-2-results'
$r = Text 108; Write-Host $r
if ($r -notmatch 'OPENING' -or $r -notmatch 'FAST SCROLLING') { throw 'results are missing' }
if ($r -like "*$env:USERNAME*") { throw 'results name the user' }
Press 105; Start-Sleep 1; if ((Get-Clipboard -Raw).Trim() -ne $r.Trim()) { throw 'copy did not match' }
Press 102; Until 'opening again' { (Text 107) -like '100,000 items*' } 20; Write-Host (Text 107)
Press 106; Start-Sleep 2; [Windows.Forms.SendKeys]::SendWait('{ENTER}')
Until 'removing' { (Text 107) -like 'The test files are gone*' } 300
if (Test-Path (Split-Path $folder)) { throw 'the folder is still there' }
Shot 'app-3-removed'
[void][W.U]::PostMessageW($win, 16, 0, 0); if (-not $p.WaitForExit(5000)) { throw 'the app did not close' }
Write-Host "All buttons work. Exit code $($p.ExitCode)."
foreach ($f in @(Get-Item $app) + @(Get-ChildItem $out -Filter 'app-*.jpg')) {
    $b = [Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName))
    for ($n = 0; $n -lt $b.Length; $n += 8000) { Write-Host "@@$($f.Name)|$($b.Substring($n, [Math]::Min(8000, $b.Length - $n)))" }
}
Get-FileHash $app | Format-List | Out-Host
