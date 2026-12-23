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
function Watch($title, $key) { (& $watch $title $key 0.36 0.45 0.60 0.80 | Out-String) | ConvertFrom-Json }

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
        try { Start-Sleep 2; Keep 'native' $kind 'watched' (Watch 'File list speed test' 'f5'); if ($s -eq 1) { Shot "native-$kind" } } finally { $p.Kill(); $p.WaitForExit() }
    }
}
$cdp = Join-Path $PSScriptRoot 'adukku.mjs'
function Cdp($cmd) { $o = node $cdp $cmd 'V:\' $folder; if ($LASTEXITCODE) { throw "adukku $cmd failed" }; $o | ConvertFrom-Json }
function Adukku($s) {
    Cdp parent | Out-Null; Watch 'Adukku' 'none' | Out-Null
    Forget; Keep 'adukku' 'cold' 'in-page timing' (Cdp open)
    Keep 'adukku' 'warm' 'in-page timing' (Cdp open)
    Keep 'adukku' 'warm' 'in-page timing' (Cdp open)
    if ($s -le 2) { Watch 'Adukku' 'none' | Out-Null; Keep 'adukku' 'scroll' 'in-page timing' (Cdp scroll) }
    foreach ($kind in 'cold', 'warm') {
        if ($kind -eq 'cold') { Cdp parent | Out-Null; Forget }
        Cdp parent | Out-Null
        Keep 'adukku' $kind 'watched' (Watch 'Adukku' 'enter'); if ($s -eq 1) { Shot "adukku-$kind" }
    }
}
function CloseExplorer { $sh = New-Object -ComObject Shell.Application; foreach ($w in @($sh.Windows())) { try { $w.Quit() } catch {} }; Start-Sleep 1 }
function Explorer($s) {
    foreach ($kind in 'cold', 'warm') {
        if ($kind -eq 'cold') { Forget }
        Start-Process explorer.exe "/select,`"$folder`""
        Start-Sleep 4
        Keep 'explorer' $kind 'watched' (Watch 'SPEED (V:)' 'enter'); if ($s -eq 1) { Shot "explorer-$kind" }
        CloseExplorer
    }
}

if ($AdukkuExe) {
    $ad = Start-Process $AdukkuExe '--remote-debugging-port=9333' -PassThru
    Try-Step 'adukku' { Cdp parent | Out-Null; Shot 'adukku-parent' }
    Start-Sleep 5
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
