# Times the native test app, Adukku and File Explorer on the same machine with
# the same 100,000 files. Runs on a GitHub build machine, not on anyone's PC.
param([int]$Sessions = 5, [string]$AdukkuExe = '')
$ErrorActionPreference = 'Stop'
$here = Split-Path $PSScriptRoot
$app = Join-Path $here 'FileListSpeedTest.exe'
$watch = Join-Path $here 'build\watch.exe'
$out = Join-Path $here 'results'; New-Item -ItemType Directory -Force $out | Out-Null
$vhd = Join-Path $env:RUNNER_TEMP 'speedtest.vhd'
$folder = 'V:\100000 test files'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

function Shot($name) {
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds
    $i = New-Object Drawing.Bitmap $b.Width, $b.Height
    $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size)
    $i.Save((Join-Path $out "$name.png")); $g.Dispose(); $i.Dispose()
}
function Disk([string[]]$lines) {
    $f = Join-Path $env:RUNNER_TEMP 'dp.txt'; Set-Content $f $lines -Encoding ascii
    $o = diskpart /s $f; if ($LASTEXITCODE) { throw ($o -join "`n") }
}
# Detaching and attaching the disk empties what Windows remembers about the
# folder: the nearest a build machine gets to the first open after a restart.
function Forget {
    Disk "select vdisk file=`"$vhd`"", 'detach vdisk', "select vdisk file=`"$vhd`"", 'attach vdisk'
    for ($i = 0; $i -lt 100 -and -not (Test-Path 'V:\'); $i++) { Start-Sleep -Milliseconds 100 }
    Start-Sleep -Seconds 2
}
$rows = [Collections.Generic.List[object]]::new()
function Keep($name, $kind, $how, $data) {
    $r = [ordered]@{ app = $name; open = $kind; how = $how; data = $data }; $rows.Add($r)
    Write-Host ($r | ConvertTo-Json -Compress -Depth 6)
}
function Try-Step($what, [scriptblock]$do) { try { & $do } catch { Write-Host "::warning::${what}: $_"; Keep $what 'failed' "$_" $null; Shot "failed-$($rows.Count)" } }
function Watch($title, $key, $shot = '') {
    $a = @($title, $key, '0.36', '0.45', '0.60', '0.80'); if ($shot) { $a += (Join-Path $env:RUNNER_TEMP "$shot-first.bmp") }
    $o = & $watch @a | Out-String; if (-not $o.Trim()) { throw "the watcher stopped (exit code $LASTEXITCODE)" }
    $o | ConvertFrom-Json
}
function Name($app, $kind, $s) { if ($s -eq 2) { "$app-$kind" } else { '' } }

Write-Host '== Test disk and files'
Disk "create vdisk file=`"$vhd`" maximum=1024 type=fixed", 'attach vdisk', 'create partition primary', 'format fs=ntfs quick label=SPEED', 'assign letter=V'
$t = [Diagnostics.Stopwatch]::StartNew()
$p = Start-Process $app '--make', '--root', 'V:' -Wait -PassThru
if ($p.ExitCode) { throw "making files failed: $($p.ExitCode)" }
$count = [IO.Directory]::GetFiles($folder).Count
Write-Host "made $count files in $([int]$t.Elapsed.TotalSeconds) s"
if ($count -ne 100000) { throw 'wrong number of files' }
try { Get-MpComputerStatus | Select-Object RealTimeProtectionEnabled, AntivirusEnabled | Format-List | Out-Host } catch { Write-Host 'Defender status not available' }

function Native($s) {
    Forget
    $json = Join-Path $env:RUNNER_TEMP "native-$s.json"
    $a = @('--auto', '--root', 'V:', '--runs', '3', '--json', $json); if ($s -gt 2) { $a += '--no-scroll' }
    $p = Start-Process $app $a -PassThru
    if (-not $p.WaitForExit(90000)) { Shot "native-stuck-$s"; $p.Kill(); throw 'native app did not finish' }
    if ($p.ExitCode) { throw "native app exit code $($p.ExitCode)" }
    Keep 'native' 'cold, then 2 warm' 'own timing' (Get-Content $json -Raw | ConvertFrom-Json)
}
function NativeWatched($s) {
    foreach ($kind in 'cold', 'warm') {
        if ($kind -eq 'cold') { Forget }
        $p = Start-Process $app '--root', 'V:' -PassThru
        try { Start-Sleep 2; Keep 'native' $kind 'watched' (Watch 'File list speed test' 'f5' (Name 'native' $kind $s)); if ($s -eq 2) { Shot "native-$kind-settled" } } finally { $p.Kill(); $p.WaitForExit() }
    }
}
$cdp = Join-Path $PSScriptRoot 'adukku.mjs'
function Cdp($cmd) { $o = node $cdp $cmd 'V:\' $folder; if ($LASTEXITCODE) { throw "adukku $cmd failed" }; $o | ConvertFrom-Json }
function Adukku($s) {
    Cdp parent | Out-Null; Watch 'Adukku' 'none' | Out-Null
    if ($s -le 3) {
        Forget; Keep 'adukku' 'cold' 'in-page timing' (Cdp open)
        Keep 'adukku' 'warm' 'in-page timing' (Cdp open)
    } else { Cdp open | Out-Null }
    if ($s -le 2) { Watch 'Adukku' 'none' | Out-Null; Keep 'adukku' 'scroll' 'in-page timing' (Cdp scroll); if ($s -eq 1) { Keep 'adukku' 'reach the end' 'in-page timing' (Cdp end) } }
    foreach ($kind in 'cold', 'warm') {
        if ($kind -eq 'cold') { Cdp parent | Out-Null; Forget }
        Cdp parent | Out-Null
        Keep 'adukku' $kind 'watched' (Watch 'Adukku' 'enter' (Name 'adukku' $kind $s)); if ($s -eq 2) { Shot "adukku-$kind-settled" }
    }
}
function CloseExplorer { $sh = New-Object -ComObject Shell.Application; foreach ($w in @($sh.Windows())) { try { $w.Quit() } catch {} }; Start-Sleep 1 }
function Explorer($s) {
    foreach ($kind in 'cold', 'warm') {
        if ($kind -eq 'cold') { Forget }
        Start-Process explorer.exe "/select,`"$folder`""
        Start-Sleep 4
        Keep 'explorer' $kind 'watched' (Watch 'SPEED (V:)' 'enter' (Name 'explorer' $kind $s)); if ($s -eq 2) { Shot "explorer-$kind-settled" }
        CloseExplorer
    }
}

if ($AdukkuExe) {
    $ad = Start-Process $AdukkuExe '--remote-debugging-port=9333' -PassThru
    Try-Step 'adukku' { Cdp parent | Out-Null; Shot 'adukku-parent' }
    Start-Sleep 5
}
# Where Adukku's list request spends its time: its own listing function on its
# own, then turning the answer into JSON. The rest is the web server layer.
Try-Step 'listing' {
    $py = "import sys,time,json; sys.path.insert(0,sys.argv[2]); import file_explorer as f`nfor i in range(3):`n a=time.perf_counter(); d=f.list_directory(sys.argv[1]); b=time.perf_counter(); s=json.dumps(d); c=time.perf_counter()`nprint(json.dumps({'listMs':round((b-a)*1000),'jsonMs':round((c-b)*1000),'jsonMB':round(len(s)/1e6,1)}))"
    $f = Join-Path $env:RUNNER_TEMP 'listing.py'; Set-Content $f $py
    Keep 'adukku' 'warm' 'listing code alone' ((python $f $folder (Join-Path (Split-Path $here) 'backend') | Out-String) | ConvertFrom-Json)
}
foreach ($s in 1..$Sessions) {
    Write-Host "== Session $s"
    Try-Step 'native' { Native $s }
    Try-Step 'native' { NativeWatched $s }
    if ($AdukkuExe) { Try-Step 'adukku' { Adukku $s } }
    Try-Step 'explorer' { Explorer $s }
    try { CloseExplorer } catch {}
}
if ($AdukkuExe) { taskkill /PID $ad.Id /T /F | Out-Null }

Write-Host '== Removing the test files again'
Set-Content "$folder\not made by the app.txt" 'keep me'
$err = Join-Path $env:RUNNER_TEMP 'remove.txt'
$p = Start-Process $app '--remove', '--root', 'V:', '--json', $err -Wait -PassThru
$left = @([IO.Directory]::GetFiles($folder))
if ($p.ExitCode -ne 1 -or $left.Count -ne 1) { throw "remove should leave only the foreign file, left $($left.Count)" }
Remove-Item $left[0]
$p = Start-Process $app '--remove', '--root', 'V:' -Wait -PassThru
if ($p.ExitCode -or (Test-Path $folder)) { throw 'remove did not finish' }
Write-Host 'only the app''s own files were removed'
Disk "select vdisk file=`"$vhd`"", 'detach vdisk'
$rows | ConvertTo-Json -Depth 8 | Set-Content (Join-Path $out 'results.json') -Encoding utf8

# Copies of the app and the pictures in the log, so they can be checked from
# anywhere the log can be read.
$jpg = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg'
$q = New-Object Drawing.Imaging.EncoderParameters 1
$q.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality), ([long]55)
foreach ($f in @(Get-ChildItem $env:RUNNER_TEMP -Filter '*-first.bmp') + @(Get-ChildItem $out -Filter '*.png')) {
    $i = [Drawing.Image]::FromFile($f.FullName); $i.Save((Join-Path $out "$($f.BaseName).jpg"), $jpg, $q); $i.Dispose()
}
foreach ($f in @(Get-Item $app) + @(Get-ChildItem $out -Filter '*.jpg')) {
    $b = [Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName))
    for ($n = 0; $n -lt $b.Length; $n += 8000) { Write-Host "@@$($f.Name)|$($b.Substring($n, [Math]::Min(8000, $b.Length - $n)))" }
}
Get-FileHash $app | Format-List | Out-Host
