<#
.SYNOPSIS
    Build the ForgePOS Windows application folder, portable zip and installer.

.DESCRIPTION
    1. Runs the pytest suite (unless -SkipTests).
    2. Builds dist\ForgePOS\ForgePOS.exe with PyInstaller (packaging\forgepos.spec).
    3. Zips the application folder to release\ForgePOS-<version>-portable.zip.
    4. Compiles release\ForgePOS-Setup-<version>.exe with Inno Setup (unless -SkipInstaller).

    Requires: Python 3.10+ with requirements.txt installed (PyInstaller) and
    Inno Setup 6 (https://jrsoftware.org/isdl.php) on PATH or in its default
    per-user / per-machine install folder.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1
    powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -SkipTests
#>
param(
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    [switch]$SkipPortableZip
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot
try {
    # ---- version from the single source of truth ---------------------------
    $InitFile = Join-Path $RepoRoot "src\forgepos\__init__.py"
    $InitText = Get-Content -Raw -Encoding UTF8 $InitFile
    if ($InitText -notmatch '__version__\s*=\s*"([^"]+)"') {
        throw "Could not read __version__ from $InitFile"
    }
    $Version = $Matches[1]
    Write-Host "== ForgePOS $Version build ==" -ForegroundColor Cyan

    # ---- sanity checks ------------------------------------------------------
    if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
        throw "Python was not found on PATH."
    }
    python -m PyInstaller --version *> $null
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller is not installed. Run: python -m pip install -r requirements.txt"
    }

    # ---- tests --------------------------------------------------------------
    if (-not $SkipTests) {
        Write-Host "`n[1/4] Running tests..." -ForegroundColor Cyan
        python -m pytest -q
        if ($LASTEXITCODE -ne 0) {
            throw "Tests failed - installer build aborted."
        }
    } else {
        Write-Host "`n[1/4] Skipping tests (-SkipTests)." -ForegroundColor Yellow
    }

    # ---- PyInstaller build --------------------------------------------------
    Write-Host "`n[2/4] Building dist\ForgePOS with PyInstaller..." -ForegroundColor Cyan
    if (Test-Path (Join-Path $RepoRoot "dist\ForgePOS")) {
        Remove-Item -Recurse -Force (Join-Path $RepoRoot "dist\ForgePOS")
    }
    python -m PyInstaller --noconfirm --clean "packaging\forgepos.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed."
    }
    $ExePath = Join-Path $RepoRoot "dist\ForgePOS\ForgePOS.exe"
    if (-not (Test-Path $ExePath)) {
        throw "PyInstaller finished but $ExePath is missing."
    }
    $MigDir = Join-Path $RepoRoot "dist\ForgePOS\_internal\database\migrations"
    if (-not (Test-Path $MigDir)) {
        throw "Bundled migrations are missing at $MigDir."
    }
    Write-Host "Built $ExePath"

    # Never ship activation files written by local runs of the built app: an
    # included .forgepos-install would make every fresh install demand activation.
    foreach ($RuntimeName in @(".forgepos-install", "activation_config.json", ".forgepos.lic", ".forgepos-otp.json")) {
        $RuntimePath = Join-Path $RepoRoot "dist\ForgePOS\$RuntimeName"
        if (Test-Path -LiteralPath $RuntimePath) {
            Remove-Item -LiteralPath $RuntimePath -Force
            Write-Host "Removed local runtime file from build: $RuntimeName"
        }
    }

    # ---- portable zip (copy to another PC for activation flow) -------------
    $ReleaseDir = Join-Path $RepoRoot "release"
    New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
    if (-not $SkipPortableZip) {
        Write-Host "`n[3/4] Creating portable zip..." -ForegroundColor Cyan
        $ZipPath = Join-Path $ReleaseDir "ForgePOS-$Version-portable.zip"
        if (Test-Path $ZipPath) {
            Remove-Item -Force $ZipPath
        }
        Compress-Archive -Path (Join-Path $RepoRoot "dist\ForgePOS") -DestinationPath $ZipPath -CompressionLevel Optimal
        Write-Host "Created $ZipPath"
    } else {
        Write-Host "`n[3/4] Skipping portable zip (-SkipPortableZip)." -ForegroundColor Yellow
    }

    # ---- Inno Setup installer ----------------------------------------------
    if ($SkipInstaller) {
        Write-Host "`n[4/4] Skipping installer (-SkipInstaller)." -ForegroundColor Yellow
        return
    }
    Write-Host "`n[4/4] Building installer with Inno Setup..." -ForegroundColor Cyan
    $IsccCandidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    $Iscc = Get-Command iscc -ErrorAction SilentlyContinue
    if ($Iscc) {
        $IsccPath = $Iscc.Source
    } else {
        $IsccPath = $IsccCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    }
    if (-not $IsccPath) {
        throw "Inno Setup 6 (ISCC.exe) was not found. Install it from https://jrsoftware.org/isdl.php and run the build again."
    }
    Write-Host "Using $IsccPath"

    & $IsccPath "/DAppVersion=$Version" "packaging\ForgePOS.iss"
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed."
    }
    $SetupPath = Join-Path $ReleaseDir "ForgePOS-Setup-$Version.exe"
    if (-not (Test-Path $SetupPath)) {
        throw "Installer finished but $SetupPath is missing."
    }
    $SizeMb = [math]::Round((Get-Item $SetupPath).Length / 1MB, 1)
    Write-Host "`nCreated $SetupPath ($SizeMb MB)" -ForegroundColor Green
}
finally {
    Pop-Location
}
