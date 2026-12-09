<#
.SYNOPSIS
    End-to-end Windows build script for WindowsStorageSense.
    Produces a single NSIS installer: frontend/dist-electron/Adukku Setup <version>.exe

.DESCRIPTION
    Steps performed:
      1. Generate icon.ico / tray-icon.png via Pillow
      2. Run the backend test suite (pytest)
      3. Compile Python backend with PyInstaller -> backend/dist/main/main.exe
      4. Build React frontend with Vite -> frontend/dist/
      5. Package everything with electron-builder -> NSIS installer

.USAGE
    # From the repository root:
    .\scripts\build-win.ps1

    # Skip specific steps (for re-runs):
    .\scripts\build-win.ps1 -SkipIcons -SkipTests -SkipPyInstaller

.NOTES
    Requirements:
      - Python 3.11+ in PATH
      - Node.js 18+ in PATH
      - python -m pip install pyinstaller Pillow (done automatically)
      - npm install (done automatically)
#>

param(
    [switch]$SkipIcons,
    [switch]$SkipTests,
    [switch]$SkipPyInstaller,
    [switch]$SkipFrontend,
    [switch]$SkipElectron
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$Root = Split-Path $PSScriptRoot -Parent
$BackendDir  = Join-Path $Root 'backend'
$FrontendDir = Join-Path $Root 'frontend'
$ScriptsDir  = Join-Path $Root 'scripts'

function Step([string]$msg) {
    Write-Host ""
    Write-Host "--------------------------------------------------" -ForegroundColor Cyan
    Write-Host "  $msg" -ForegroundColor White
    Write-Host "--------------------------------------------------" -ForegroundColor Cyan
}

function Die([string]$msg) {
    Write-Host "[X] ERROR: $msg" -ForegroundColor Red
    exit 1
}

function Ok([string]$msg) {
    Write-Host "  [OK] $msg" -ForegroundColor Green
}

# -- Ensure Python can locate its own standard library -------------------------
# A stale or wrong PYTHONHOME/PYTHONPATH causes the fatal
# "Could not find platform independent libraries" error at Python startup.
# Clearing them lets Python resolve its prefix from the executable location.
Remove-Item Env:PYTHONHOME  -ErrorAction SilentlyContinue
Remove-Item Env:PYTHONPATH  -ErrorAction SilentlyContinue

# -- 0. Sanity checks ----------------------------------------------------------

Step "Checking prerequisites"

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { Die "Python not found in PATH." }
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) { Die "Python 3.11 or newer is required (found $(python --version))." }
Ok "Python: $(python --version)"

$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { Die "Node.js not found in PATH." }
Ok "Node.js: $(node --version)"

# -- 1. Icons -----------------------------------------------------------------

if (-not $SkipIcons) {
    Step "Generating icons"
    python -m pip install Pillow --quiet
    if ($LASTEXITCODE -ne 0) { Die "pip install Pillow failed." }
    python "$ScriptsDir\generate-icon.py"
    if ($LASTEXITCODE -ne 0) { Die "Icon generation failed." }
    Ok "Icons written to frontend/public/"
}

# -- 1b. Bundled FFmpeg, 7-Zip and search model (pinned, hash-checked) ---------

Step "Fetching bundled FFmpeg, 7-Zip and the search model"
python "$ScriptsDir\fetch-tools.py"
if ($LASTEXITCODE -ne 0) { Die "Fetching FFmpeg / 7-Zip / search model failed." }
Ok "Tools ready in backend/tools/, search model in backend/models/"

# -- 2. Backend tests -----------------------------------------------------------

if (-not $SkipTests) {
    Step "Running backend tests"
    python -m pip install -r "$BackendDir\requirements-dev.txt" --quiet
    if ($LASTEXITCODE -ne 0) { Die "pip install (requirements-dev.txt) failed." }
    Set-Location $BackendDir
    python -m pytest -q
    if ($LASTEXITCODE -ne 0) { Set-Location $Root; Die "Backend tests failed." }
    Ok "Backend tests passed"
    Set-Location $Root
}

# -- 3. PyInstaller (Python backend -> main.exe) --------------------------------

if (-not $SkipPyInstaller) {
    Step "Installing Python dependencies"
    python -m pip install -r "$BackendDir\requirements.txt" --quiet
    if ($LASTEXITCODE -ne 0) { Die "pip install (requirements.txt) failed." }
    python -m pip install pyinstaller --quiet
    if ($LASTEXITCODE -ne 0) { Die "pip install pyinstaller failed." }
    Ok "Python deps installed"

    Step "Compiling Python backend with PyInstaller"
    Set-Location $BackendDir
    python -m PyInstaller backend.spec --clean --noconfirm
    if ($LASTEXITCODE -ne 0) { Die "PyInstaller failed." }
    Ok "Backend compiled -> backend/dist/main/main.exe"
    Set-Location $Root
}

# -- 4. React/Vite frontend ----------------------------------------------------

if (-not $SkipFrontend) {
    Step "Installing npm dependencies"
    Set-Location $FrontendDir
    npm install --silent
    if ($LASTEXITCODE -ne 0) { Die "npm install failed." }
    Ok "npm packages installed"

    Step "Building React frontend"
    npm run build:react
    if ($LASTEXITCODE -ne 0) { Die "Vite build failed." }
    Ok "Frontend built -> frontend/dist/"
    Set-Location $Root
}

# -- 5. Electron Builder (NSIS installer) -------------------------------------

if (-not $SkipElectron) {
    Step "Building Windows installer with electron-builder"
    Set-Location $FrontendDir
    npx electron-builder build --win
    if ($LASTEXITCODE -ne 0) { Die "electron-builder failed." }
    Ok "Installer built -> frontend/dist-electron/"
    Set-Location $Root
}

# -- Done ----------------------------------------------------------------------

Step "Build complete!"
$installer = Get-ChildItem "$FrontendDir\dist-electron\*.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($installer) {
    Write-Host ""
    Write-Host "  [EXE] Installer: $($installer.FullName)" -ForegroundColor Yellow
    Write-Host "  [Size] Size:      $([math]::Round($installer.Length / 1MB, 1)) MB" -ForegroundColor Yellow
}
Write-Host ""
