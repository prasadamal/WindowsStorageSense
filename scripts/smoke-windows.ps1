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
    $appExe = Join-Path $install 'WindowsStorageSense.exe'
    if (-not (Test-Path $appExe -PathType Leaf)) { throw 'The application was not installed' }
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
} finally {
    if ($app -and -not $app.HasExited) {
        & taskkill.exe /PID $app.Id /T /F | Out-Host
    }
    if ($env:LOCALAPPDATA) {
        $log = Join-Path $env:LOCALAPPDATA 'WindowsStorageSense/backend.log'
        if (Test-Path $log) { Get-Content $log -Tail 20 }
    }
}
