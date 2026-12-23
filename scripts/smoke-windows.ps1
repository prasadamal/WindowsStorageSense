$ErrorActionPreference = 'Stop'
$root = Join-Path $env:RUNNER_TEMP ('wss-smoke-' + [guid]::NewGuid().ToString('N'))
$install = Join-Path $root 'install'
New-Item -ItemType Directory -Path $root | Out-Null
$appData = Join-Path $root 'data'
$profile = Join-Path $root 'profile'
$env:APP_DATA_DIR = $appData
$env:LOCALAPPDATA = Join-Path $root 'local'
New-Item -ItemType Directory -Path $appData,$profile,$env:LOCALAPPDATA | Out-Null
$setup = Get-ChildItem frontend/dist-electron -Filter '*Setup*.exe' | Select-Object -First 1
if (-not $setup) { throw 'No installer produced' }
$app = $null
try {
    $result = Start-Process -FilePath $setup.FullName -ArgumentList '/S', "/D=$install" -Wait -PassThru
    if ($result.ExitCode -ne 0) { throw "Installer returned $($result.ExitCode)" }
    $appExe = Join-Path $install 'Adukku.exe'
    if (-not (Test-Path $appExe -PathType Leaf)) { throw 'The application was not installed' }
    # Content search: the frozen backend must hold FTS5, PDFium and the meaning
    # model (ONNX Runtime). Windows OCR depends on the runner's language packs,
    # so it is reported, not required.
    $checkJson = Join-Path $root 'self-check.json'
    $backendExe = Join-Path $install 'resources\backend\main.exe'
    $check = Start-Process -FilePath $backendExe -ArgumentList '--self-check', $checkJson -Wait -PassThru
    if (Test-Path $checkJson) { Get-Content $checkJson | Out-Host }
    if ($check.ExitCode -ne 0) { throw "Backend self-check failed ($($check.ExitCode))" }
    $results = Get-Content $checkJson -Raw | ConvertFrom-Json
    if ($results.meaning_model.model -ne 'multilingual-e5-small-int8') { throw 'Meaning model not loaded from the installed app' }
    Write-Host ("Windows OCR available on this runner: " + $results.ocr.available)

    $app = Start-Process -FilePath $appExe -ArgumentList "--user-data-dir=$profile" -PassThru
    $deadline = (Get-Date).AddSeconds(70)
    do {
        if ($app.HasExited) { throw "Installed application exited before startup ($($app.ExitCode))" }
        try { $health = Invoke-RestMethod 'http://127.0.0.1:8765/health' -TimeoutSec 2 }
        catch { $health = $null }
        if ($health -and $health.status -eq 'ok') { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    if (-not $health -or $health.status -ne 'ok') { throw 'Installed app backend did not become healthy' }
    Start-Sleep -Seconds 3
    $app.Refresh()
    if ($app.HasExited) { throw 'Installed application did not stay running' }
    Write-Host 'Installed application booted with its bundled backend.'

    # The background part is ended the hard way, as a crash would: the window has
    # to stay, and has to start it again by itself.
    $old = Get-Process -Name main -ErrorAction Stop | Where-Object { $_.Path -eq $backendExe }
    if (-not $old) { throw 'The backend process was not found' }
    $old | Stop-Process -Force
    $deadline = (Get-Date).AddSeconds(60)
    $health = $null
    do {
        Start-Sleep -Seconds 1
        $new = Get-Process -Name main -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $backendExe -and $old.Id -notcontains $_.Id }
        if ($new) {
            try { $health = Invoke-RestMethod 'http://127.0.0.1:8765/health' -TimeoutSec 2 } catch { $health = $null }
        }
    } while (-not ($health -and $health.status -eq 'ok') -and (Get-Date) -lt $deadline)
    $app.Refresh()
    if ($app.HasExited) { throw 'The window closed when its backend was ended' }
    if (-not ($health -and $health.status -eq 'ok')) { throw 'The backend was not started again after it was ended' }
    Write-Host 'The backend was ended and came back by itself.'
} finally {
    if ($app -and -not $app.HasExited) {
        & taskkill.exe /PID $app.Id /T /F | Out-Host
    }
    if ($env:LOCALAPPDATA) {
        $log = Join-Path $env:LOCALAPPDATA 'WindowsStorageSense/backend.log'
        if (Test-Path $log) { Get-Content $log -Tail 20 }
    }
}
