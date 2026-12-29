<#
.SYNOPSIS
    Reproducible release builder for WeCom Desk v1.0.0 (PyInstaller onedir + Portable ZIP + Inno Setup EXE).
.DESCRIPTION
    Builds in an isolated external directory using a dedicated Python 3.12 virtualenv managed by uv.
    Never modifies .runtime, .venv, or user data directories.
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$BuildRoot = "",
    [string]$PythonVersion = "3.12",
    [string]$IsccPath = "",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if (-not $Version) {
    $initPy = Get-Content -Raw -Encoding UTF8 (Join-Path $RepoRoot "wecom_bulk\__init__.py")
    if ($initPy -match 'APP_VERSION\s*=\s*["'']([^"'']+)["'']') {
        $Version = $Matches[1].Trim()
    } else {
        throw "无法从 wecom_bulk/__init__.py 读取 APP_VERSION，请显式传入 -Version。"
    }
}
if (-not $BuildRoot) {
    $BuildRoot = if (Test-Path "D:\") { "D:\WeComDesk-Build" } else { Join-Path $env:TEMP "WeComDesk-Build" }
}

$BuildVenv = Join-Path $BuildRoot "build-venv"
$WorkDir   = Join-Path $BuildRoot "pyi-work"
$DistDir   = Join-Path $BuildRoot "pyi-dist"
$OutDir    = Join-Path $BuildRoot "release-$Version"
$AppDir    = Join-Path $DistDir "WeComDesk"

Write-Host "=== WeCom Desk v$Version Build Configuration ==="
Write-Host "RepoRoot  : $RepoRoot"
Write-Host "BuildRoot : $BuildRoot"
Write-Host "OutputDir : $OutDir"

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    throw "未找到 uv，请先安装 uv 或指定已有独立 Python 3.12 打包环境。"
}

New-Item -ItemType Directory -Force -Path $BuildRoot, $OutDir | Out-Null

# 1. Prepare isolated Python 3.12 build venv (never touches .runtime or .venv)
$PyExe = Join-Path $BuildVenv "Scripts\python.exe"
if (-not (Test-Path $PyExe)) {
    Write-Host "[1/5] Creating isolated Python $PythonVersion build venv..."
    & $uv.Source venv $BuildVenv --python $PythonVersion
    if ($LASTEXITCODE -ne 0) { throw "uv venv failed" }
}

Write-Host "[2/5] Installing runtime requirements + PyInstaller into isolated build venv..."
& $uv.Source pip install --python $PyExe -r (Join-Path $RepoRoot "requirements.txt") "pyinstaller>=6.10,<7"
if ($LASTEXITCODE -ne 0) { throw "uv pip install failed" }

# Record exact build environment and dependency versions for reproducibility
$DepsFile = Join-Path $OutDir "build-deps.txt"
$pyVer = (& $PyExe --version 2>&1) -join ""
$freeze = & $uv.Source pip freeze --python $PyExe
@("Python: $pyVer", "BuildTime: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')", "") + $freeze | Set-Content -Path $DepsFile -Encoding UTF8

# 2. Run PyInstaller onedir build
Write-Host "[3/5] Running PyInstaller onedir build..."
if (Test-Path $WorkDir) { Remove-Item -Recurse -Force $WorkDir }
if (Test-Path $DistDir) { Remove-Item -Recurse -Force $DistDir }

& $PyExe -m PyInstaller `
    --noconfirm `
    --clean `
    --workpath $WorkDir `
    --distpath $DistDir `
    (Join-Path $RepoRoot "packaging\wecom_desk.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

# 3. Verify mandatory bundled assets & runtime files
$requiredFiles = @(
    (Join-Path $AppDir "WeComDesk.exe"),
    (Join-Path $AppDir "_internal\tool-icon.ico"),
    (Join-Path $AppDir "_internal\wecom_bulk\nap.png"),
    (Join-Path $AppDir "_internal\wecom_export\ocr.ps1")
)
foreach ($f in $requiredFiles) {
    if (-not (Test-Path $f)) {
        throw "Missing required bundled file: $f"
    }
}
$tzdataDir = Join-Path $AppDir "_internal\tzdata"
if (-not (Test-Path $tzdataDir)) {
    throw "Missing required tzdata directory: $tzdataDir"
}
$pywinDlls = Get-ChildItem -Path (Join-Path $AppDir "_internal") -Recurse -File -Filter "pywintypes*.dll"
if (-not $pywinDlls) {
    throw "Missing required pywintypes DLL in _internal"
}
$pycomDlls = Get-ChildItem -Path (Join-Path $AppDir "_internal") -Recurse -File -Filter "pythoncom*.dll"
if (-not $pycomDlls) {
    throw "Missing required pythoncom DLL in _internal"
}

# 4. Create Portable ZIP from the verified onedir output
Write-Host "[4/5] Creating Portable ZIP..."
$PortableZip = Join-Path $OutDir "WeComDesk-Portable-$Version.zip"
if (Test-Path $PortableZip) { Remove-Item -Force $PortableZip }
Compress-Archive -Path $AppDir -DestinationPath $PortableZip -CompressionLevel Optimal

# 5. Build Inno Setup installer EXE
$SetupExe = Join-Path $OutDir "WeComDesk-Setup-$Version.exe"
if (-not $SkipInstaller) {
    if (-not $IsccPath) {
        $candidates = @(
            (Get-Command iscc -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
            "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
            "C:\Program Files\Inno Setup 6\ISCC.exe",
            (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
        ) | Where-Object { $_ -and (Test-Path $_) }
        $IsccPath = $candidates | Select-Object -First 1
    }
    if (-not $IsccPath) {
        throw "未找到 Inno Setup 6 (ISCC.exe)。请先安装 Inno Setup 6，或传入 -IsccPath / -SkipInstaller。"
    }
    Write-Host "[5/5] Building Inno Setup installer via $IsccPath..."
    & $IsccPath "/DDistDir=$AppDir" "/DOutputDir=$OutDir" "/DMyAppVersion=$Version" (Join-Path $RepoRoot "packaging\WeComDesk.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC build failed" }
} else {
    Write-Host "[5/5] Skipping Inno Setup installer (-SkipInstaller)."
}

# 6. Generate SHA256SUMS.txt
$Artifacts = @($PortableZip)
if (Test-Path $SetupExe) { $Artifacts += $SetupExe }
$ShaLines = foreach ($art in $Artifacts) {
    $h = (Get-FileHash -Path $art -Algorithm SHA256).Hash.ToLowerInvariant()
    "$h  $(Split-Path -Leaf $art)"
}
$ShaFile = Join-Path $OutDir "SHA256SUMS.txt"
Set-Content -Path $ShaFile -Value $ShaLines -Encoding UTF8

Write-Host "`n=== Build Complete ==="
$ShaLines | ForEach-Object { Write-Host $_ }
Write-Host "Output folder: $OutDir"
