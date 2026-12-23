# Old and new Adukku, same machine, same files, turn about.
param([string]$Old, [string]$New, [int]$Rounds = 2)
$ErrorActionPreference = 'Stop'
$top = Split-Path $PSScriptRoot
$app = Join-Path $top 'speed-test\FileListSpeedTest.exe'; $watch = Join-Path $top 'speed-test\build\watch.exe'
$out = Join-Path $top 'results'; New-Item -ItemType Directory -Force $out | Out-Null
$vhd = Join-Path $env:RUNNER_TEMP 'speedtest.vhd'; $names = @{ big = '100000 test files'; small = 'small' }
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Disk([string[]]$lines) { $f = Join-Path $env:RUNNER_TEMP 'dp.txt'; Set-Content $f $lines -Encoding ascii; $o = diskpart /s $f; if ($LASTEXITCODE) { throw ($o -join "`n") } }
function Forget {
    Disk "select vdisk file=`"$vhd`"", 'detach vdisk', "select vdisk file=`"$vhd`"", 'attach vdisk'
    for ($i = 0; $i -lt 100 -and -not (Test-Path 'V:\'); $i++) { Start-Sleep -Milliseconds 100 }; Start-Sleep 1
}
function Shot($name) {
    $b = [Windows.Forms.Screen]::PrimaryScreen.Bounds; $i = New-Object Drawing.Bitmap $b.Width, $b.Height
    $g = [Drawing.Graphics]::FromImage($i); $g.CopyFromScreen(0, 0, 0, 0, $i.Size); $i.Save((Join-Path $out "$name.png")); $g.Dispose(); $i.Dispose()
}
function Cdp($cmd, $size) { $o = node (Join-Path $PSScriptRoot 'window.mjs') $cmd 'V:\' $names[$size]; if ($LASTEXITCODE) { throw "$cmd $size failed: $o" }; $o | ConvertFrom-Json }
function Watch($key, $shot = 'none') { $o = & $watch 'Adukku' $key '0.36' '0.45' '0.60' '0.80' (Join-Path $out "$shot-first.bmp") | Out-String; $r = $o | ConvertFrom-Json; if ($r.error) { throw $r.error }; $r }
function Keep($version, $size, $what, $data) { Write-Host ('RESULT ' + ([ordered]@{ version = $version; size = $size; what = $what; data = $data } | ConvertTo-Json -Compress -Depth 5)) }
function Try-Step($what, [scriptblock]$do) { try { & $do } catch { Write-Host "::warning::${what}: $_"; Shot ("failed-" + ($what -replace '\W', '-')) } }

Disk "create vdisk file=`"$vhd`" maximum=1024 type=fixed", 'attach vdisk', 'create partition primary', 'format fs=ntfs quick label=SPEED', 'assign letter=V'
$p = Start-Process $app '--make', '--root', 'V:' -Wait -PassThru; if ($p.ExitCode) { throw 'making files failed' }
New-Item -ItemType Directory 'V:\small' | Out-Null
Get-ChildItem 'V:\100000 test files' | Select-Object -First 200 | Copy-Item -Destination 'V:\small'
Get-CimInstance Win32_Processor | Select-Object Name, NumberOfLogicalProcessors | Format-List | Out-Host

foreach ($r in 1..$Rounds) {
    $turn = @(@('old', $Old), @('new', $New)); if ($r % 2 -eq 0) { [array]::Reverse($turn) }
    foreach ($t in $turn) {
        $v, $exe = $t
        Write-Host "== Round $r, $v"
        $ad = Start-Process $exe '--remote-debugging-port=9333' -PassThru
        try {
            Try-Step "$v start" { Cdp ready big | Out-Null; Watch none | Out-Null; Start-Sleep 4 }
            foreach ($size in 'big', 'small') {
                Try-Step "$v $size page" { Cdp open $size | Out-Null; foreach ($i in 1..2) { Keep $v $size 'open again, in page' (Cdp open $size) } }
                if ($size -eq 'big' -and $r -eq 1) {
                    Try-Step "$v scroll" { Keep $v $size 'steady scroll' (Cdp scroll $size) }
                    Try-Step "$v last" { Keep $v $size 'reach the last file' (Cdp last $size) }
                    if ($r -eq 1) { Shot "$v-end" }
                }
                Try-Step "$v $size again" { Cdp ready $size | Out-Null; Keep $v $size 'open again, from the screen' (Watch enter "$v-$size-again"); Shot "$v-$size-again-end" }
                Try-Step "$v $size first" { Cdp ready $size | Out-Null; Forget; Cdp ready $size | Out-Null; Keep $v $size 'first open, from the screen' (Watch enter "$v-$size-first"); Shot "$v-$size-first-end" }
            }
            if ($r -eq 1) { Try-Step "$v shot" { Cdp open big | Out-Null; Start-Sleep 1; Shot "$v-open" } }
        } finally { taskkill /PID $ad.Id /T /F | Out-Null; Start-Sleep 2 }
    }
}
Disk "select vdisk file=`"$vhd`"", 'detach vdisk'
$jpg = [Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object MimeType -eq 'image/jpeg'
$q = New-Object Drawing.Imaging.EncoderParameters 1; $q.Param[0] = New-Object Drawing.Imaging.EncoderParameter ([Drawing.Imaging.Encoder]::Quality), ([long]55)
foreach ($f in Get-ChildItem $out | Where-Object { $_.Name -match '(big.*|open|end)\.(png|bmp)$' }) {
    $m = New-Object IO.MemoryStream; $i = [Drawing.Image]::FromFile($f.FullName); $i.Save($m, $jpg, $q); $i.Dispose()
    Write-Host "PIC $($f.BaseName) $([Convert]::ToBase64String($m.ToArray()))"
}
