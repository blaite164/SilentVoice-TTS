<#
.SYNOPSIS
    Full build of the SilentVoice TTS distribution bundle and installer.
.DESCRIPTION
    1. Cleans temporary build/ and dist/ folders.
    2. Builds the optimized onedir bundle via PyInstaller (SilentVoice.spec).
    3. Runs a --verify-imports smoke test on the built SilentVoice.exe.
    4. Compiles the installer + uninstaller via Inno Setup 6 (LZMA2/ultra64).
#>
[CmdletBinding()]
param(
    [switch]$SkipPyInstaller,
    [switch]$SkipInstaller,
    [switch]$Fast
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Find-Executable([string]$Name, [string[]]$ExtraPaths) {
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in $ExtraPaths) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

$PyInstaller = Find-Executable "pyinstaller.exe" @(
    "$env:APPDATA\Python\Python314\Scripts\pyinstaller.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python314\Scripts\pyinstaller.exe",
    "C:\Program Files\Python314\Scripts\pyinstaller.exe"
)

$ISCC = Find-Executable "ISCC.exe" @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)

if (-not $SkipPyInstaller) {
    if (-not $PyInstaller) {
        throw "pyinstaller.exe not found! Install PyInstaller: pip install pyinstaller"
    }
    Write-Host "[1/3] Cleaning previous build artifacts..." -ForegroundColor Cyan
    if (-not $Fast -and (Test-Path "$Root\build")) { Remove-Item "$Root\build" -Recurse -Force }
    if (Test-Path "$Root\dist\SilentVoice") { Remove-Item "$Root\dist\SilentVoice" -Recurse -Force }

    Write-Host "[2/3] Building PyInstaller bundle (SilentVoice.spec)..." -ForegroundColor Cyan
    $pyiArgs = @("--noconfirm")
    if (-not $Fast) { $pyiArgs += "--clean" }
    & $PyInstaller @pyiArgs "$Root\SilentVoice.spec"
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller build failed (exit code $LASTEXITCODE)"
    }

    $DistDir = "$Root\dist\SilentVoice"
    $DistSizeMB = [math]::Round(((Get-ChildItem $DistDir -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 2)
    Write-Host "      Unpacked bundle size: $DistSizeMB MB" -ForegroundColor Green

    $FrozenExe = Join-Path $DistDir "SilentVoice.exe"
    if (-not (Test-Path $FrozenExe)) {
        throw "Built executable not found: $FrozenExe"
    }
    Write-Host "      Running --verify-imports smoke check on built bundle..." -ForegroundColor Cyan
    $VerifyTmp = Join-Path $env:TEMP ("sv_verify_" + [guid]::NewGuid().ToString("N"))
    $PrevAppData = $env:APPDATA
    try {
        New-Item -ItemType Directory -Path $VerifyTmp -Force | Out-Null
        $env:APPDATA = $VerifyTmp
        $VerifyProc = Start-Process -FilePath $FrozenExe -ArgumentList "--verify-imports" -Wait -PassThru -NoNewWindow
        $VerifyLog = Join-Path $VerifyTmp "SilentVoice\verify_imports.log"
        if (Test-Path $VerifyLog) {
            Get-Content $VerifyLog -Encoding UTF8 | ForEach-Object { Write-Host "        $_" }
        }
        if ($VerifyProc.ExitCode -ne 0 -or -not (Test-Path $VerifyLog)) {
            throw "--verify-imports smoke check failed on SilentVoice.exe (exit code $($VerifyProc.ExitCode))"
        }
    } finally {
        $env:APPDATA = $PrevAppData
        if (Test-Path $VerifyTmp) {
            Remove-Item $VerifyTmp -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

if (-not $SkipInstaller) {
    if (-not $ISCC) {
        throw "ISCC.exe (Inno Setup 6) not found!"
    }
    Write-Host "[3/3] Compiling Inno Setup 6 installer & uninstaller (LZMA2 Ultra64)..." -ForegroundColor Cyan
    if (-not (Test-Path "$Root\dist\installer")) {
        New-Item -ItemType Directory -Path "$Root\dist\installer" | Out-Null
    }
    $isccArgs = @()
    if ($Fast) { $isccArgs += "/DFastBuild" }
    & $ISCC @isccArgs "$Root\installer\SilentVoice.iss"
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup compilation failed (exit code $LASTEXITCODE)"
    }

    $SetupExe = Get-ChildItem "$Root\dist\installer\SilentVoice_Setup_*.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($SetupExe) {
        $SetupMB = [math]::Round(($SetupExe.Length / 1MB), 2)
        $HashObj = Get-FileHash -Path $SetupExe.FullName -Algorithm SHA256
        $ShaLine = "$($HashObj.Hash.ToLower())  $($SetupExe.Name)"
        $SumsFile = Join-Path $SetupExe.DirectoryName "SHA256SUMS.txt"
        Set-Content -Path $SumsFile -Value $ShaLine -Encoding UTF8
        Write-Host "`n[DONE] Installer created: $($SetupExe.FullName) ($SetupMB MB)" -ForegroundColor Green
        Write-Host "       SHA256SUMS.txt:    $ShaLine" -ForegroundColor Cyan
    }
}
