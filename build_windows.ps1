param([switch]$NonInteractive)

# Windows build script - PyInstaller packaging
# PowerShell version

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false

function Assert-LastExitCode([string]$StepName) {
    if ($LASTEXITCODE -ne 0) {
        $exitCode = $LASTEXITCODE
        Write-Host "Error: $StepName failed with exit code $exitCode" -ForegroundColor Red
        exit $exitCode
    }
}

function Copy-CleanStatic([string]$Source, [string]$Destination) {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    foreach ($item in Get-ChildItem -LiteralPath $Source -Force) {
        if ($item.PSIsContainer) {
            if ($item.Name -ne 'output') {
                Copy-CleanStatic -Source $item.FullName -Destination (Join-Path $Destination $item.Name)
            }
        } else {
            Copy-Item -LiteralPath $item.FullName -Destination $Destination -Force
        }
    }
}

Write-Host "======================================"
Write-Host "Starting Windows packaging process"
Write-Host "======================================"

# Build frontend first
Write-Host "0. Building frontend..."
if (-not (Test-Path "frontend")) {
    Write-Host "Error: frontend directory not found" -ForegroundColor Red
    exit 1
}

Push-Location frontend
try {
    if (Get-Command yarn -ErrorAction SilentlyContinue) {
        Write-Host "   Using yarn to install dependencies..."
        yarn install
        Assert-LastExitCode 'yarn install'
        Write-Host "   Using yarn to build frontend..."
        yarn build
        Assert-LastExitCode 'yarn build'
    } elseif (Get-Command npm -ErrorAction SilentlyContinue) {
        Write-Host "   Using npm to install dependencies..."
        npm install
        Assert-LastExitCode 'npm install'
        Write-Host "   Using npm to build frontend..."
        npm run build
        Assert-LastExitCode 'npm run build'
    } else {
        Write-Host "Error: npm or yarn not found" -ForegroundColor Red
        exit 1
    }
} finally {
    Pop-Location
}

Write-Host "   Frontend build complete, output: static/"
Write-Host ""

# Check Python environment
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Error: Python not found, please install Python first" -ForegroundColor Red
    exit 1
}

# Check and create virtual environment
Write-Host "1. Checking Python virtual environment..."
if (-not (Test-Path ".venv")) {
    Write-Host "   .venv does not exist, creating virtual environment..."
    python -m venv .venv
    Assert-LastExitCode 'python -m venv'
    Write-Host "   Virtual environment created successfully"
} else {
    Write-Host "   .venv already exists"
}

# Activate virtual environment
Write-Host "2. Activating virtual environment..."
& ".venv\Scripts\Activate.ps1"

# Install project dependencies
Write-Host "3. Installing project dependencies..."
if (Test-Path "requirements.txt") {
    python -m pip install --upgrade pip
    Assert-LastExitCode 'python -m pip install --upgrade pip'
    pip install -r requirements.txt
    Assert-LastExitCode 'pip install -r requirements.txt'
    Write-Host "   Dependencies installed successfully"
} else {
    Write-Host "   Warning: requirements.txt not found" -ForegroundColor Yellow
}

# Check and install necessary packaging tools
Write-Host "4. Checking and installing packaging tools..."
pip install --upgrade pyinstaller
Assert-LastExitCode 'pip install --upgrade pyinstaller'

# Clean previous packaging files
Write-Host "5. Cleaning old packaging files..."
foreach ($path in 'build', 'dist', 'dist_windows_staging') {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
Get-ChildItem -LiteralPath . -File -Filter '*.spec' | Remove-Item -Force

$staticClean = 'build\static_clean'
Copy-CleanStatic -Source 'static' -Destination $staticClean
if (-not (Test-Path -LiteralPath $staticClean -PathType Container)) {
    throw "Clean static directory was not created: $staticClean"
}

# Package with PyInstaller
Write-Host "6. Packaging with PyInstaller..."

# Prepare FFmpeg
Write-Host "5.5. Preparing FFmpeg..."
if (-not (Test-Path "bin")) { New-Item -ItemType Directory -Path "bin" | Out-Null }

if (-not (Test-Path "bin\ffmpeg.exe")) {
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
        Write-Host "   Copying FFmpeg from system path..."
        $ffmpegPath = (Get-Command ffmpeg).Source
        Copy-Item -Path $ffmpegPath -Destination "bin\ffmpeg.exe"
        Write-Host "   FFmpeg copied to bin\ffmpeg.exe"
    } else {
        Write-Host "   Error: FFmpeg not found. Please install FFmpeg or place ffmpeg.exe in bin/" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "   Using existing bin\ffmpeg.exe"
}

# Check if icon file exists
$iconParam = ""
if (Test-Path "icon.ico") {
    $iconParam = "--icon=icon.ico"
} else {
    Write-Host "Note: icon.ico not found, using default icon" -ForegroundColor Yellow
}

# Build PyInstaller command arguments
$pyinstallerArgs = @(
    "--clean",
    "--noconfirm",
    "--onefile",
    "--name", "AtelierOS",
    "--windowed",
    "--add-data", "build\static_clean;static",
    "--add-data", "src;src",
    "--add-binary", "bin\ffmpeg.exe;.",
    "--exclude-module", "uvloop",
    "--hidden-import=uvicorn.logging",
    "--hidden-import=uvicorn.loops",
    "--hidden-import=uvicorn.loops.auto",
    "--hidden-import=uvicorn.protocols",
    "--hidden-import=uvicorn.protocols.http",
    "--hidden-import=uvicorn.protocols.http.auto",
    "--hidden-import=uvicorn.protocols.websockets",
    "--hidden-import=uvicorn.protocols.websockets.auto",
    "--hidden-import=uvicorn.protocols.http.h11_impl",
    "--hidden-import=uvicorn.protocols.websockets.wsproto_impl",
    "--hidden-import=uvicorn.lifespan",
    "--hidden-import=uvicorn.lifespan.on",
    "--hidden-import=webview",
    "--hidden-import=winreg",
    "--hidden-import=urllib.request",
    "--hidden-import=tempfile",
    "--hidden-import=subprocess",
    "--hidden-import=starlette",
    "--hidden-import=starlette.staticfiles",
    "--hidden-import=fastapi",
    "--hidden-import=pydantic",
    "--hidden-import=dashscope",
    "--hidden-import=oss2",
    "--hidden-import=alibabacloud_videoenhan20200320",
    "--hidden-import=alibabacloud_tea_openapi",
    "--hidden-import=alibabacloud_tea_util",
    "--hidden-import=yaml",
    "--hidden-import=dotenv",
    "--hidden-import=httptools",
    "--hidden-import=requests",
    "--hidden-import=multipart",
    "--collect-all", "uvicorn",
    "--collect-all", "fastapi",
    "--collect-all", "starlette",
    "--collect-all", "pydantic"
)

if ($iconParam) {
    $pyinstallerArgs += $iconParam
}
$pyinstallerArgs += 'main.py'

# Execute PyInstaller
pyinstaller @pyinstallerArgs
Assert-LastExitCode 'pyinstaller'

# Verify the new package before replacing the previous release.
Write-Host "7. Staging packaging results..."
if (-not (Test-Path -LiteralPath 'dist\AtelierOS.exe' -PathType Leaf)) {
    throw 'PyInstaller did not produce dist\AtelierOS.exe'
}

$stagingPath = 'dist_windows_staging'
$releasePath = 'dist_windows'
$backupPath = $null
try {
    New-Item -ItemType Directory -Path $stagingPath | Out-Null
    Copy-Item -Path 'dist\*' -Destination $stagingPath -Recurse -Force
    if (-not (Test-Path -LiteralPath (Join-Path $stagingPath 'AtelierOS.exe') -PathType Leaf)) {
        throw 'Staging did not produce dist_windows_staging\AtelierOS.exe'
    }

    if (Test-Path -LiteralPath $releasePath) {
        $backupName = "dist_windows_backup_$([Guid]::NewGuid().ToString('N'))"
        Rename-Item -LiteralPath $releasePath -NewName $backupName
        $backupPath = $backupName
    }
    Rename-Item -LiteralPath $stagingPath -NewName $releasePath
} catch {
    if ($backupPath -and -not (Test-Path -LiteralPath $releasePath)) {
        try {
            Rename-Item -LiteralPath $backupPath -NewName $releasePath
        } catch {
            Write-Warning "Could not restore the previous release from $backupPath. $_"
        }
    }
    throw
} finally {
    if (Test-Path -LiteralPath $stagingPath) {
        Remove-Item -LiteralPath $stagingPath -Recurse -Force -ErrorAction Continue
    }
}
if ($backupPath) {
    Remove-Item -LiteralPath $backupPath -Recurse -Force -ErrorAction Continue
}

Write-Host "======================================"
Write-Host "Packaging complete!" -ForegroundColor Green
Write-Host "Output directory: dist_windows\"
Write-Host "======================================"
Write-Host ""
if (-not $NonInteractive -and [Environment]::UserInteractive) {
    try {
        Write-Host "Press any key to exit..."
        $null = $Host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
    } catch {}
}
