[CmdletBinding()]
param(
    [switch]$OneFile,
    [string]$PythonPath
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectRoot

$python = $null
if ($PythonPath) {
    $python = (Resolve-Path -LiteralPath $PythonPath -ErrorAction Stop).Path
} else {
    foreach ($candidateName in @(".venv\Scripts\python.exe", ".venv312\Scripts\python.exe")) {
        $candidatePath = Join-Path $projectRoot $candidateName
        if (Test-Path -LiteralPath $candidatePath) {
            $candidateExitCode = 1
            try {
                & $candidatePath -m pip --version *> $null
                $candidateExitCode = $LASTEXITCODE
            } catch {
                $candidateExitCode = 1
            }
            if ($candidateExitCode -eq 0) {
                $python = (Resolve-Path -LiteralPath $candidatePath).Path
                break
            }
        }
    }
    if (-not $python) {
        $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
        if ($pythonCommand) {
            $python = $pythonCommand.Source
        }
    }
}

if (-not $python) {
    throw "Python was not found. Install Python 3.10+ or pass -PythonPath with python.exe."
}

Write-Host "Installing or checking build dependencies..."
& $python -m pip install -r requirements-build.txt
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

$mode = if ($OneFile) { "--onefile" } else { "--onedir" }
Write-Host "Building Kindle2PDF GUI exe ($mode)..."
& $python -m PyInstaller --clean --noconfirm --windowed $mode --name Kindle2PDF kindle2pdf_gui.py
if ($LASTEXITCODE -ne 0) {
    throw "exe build failed."
}

if ($OneFile) {
    $artifact = Join-Path $projectRoot "dist\Kindle2PDF.exe"
} else {
    $artifact = Join-Path $projectRoot "dist\Kindle2PDF\Kindle2PDF.exe"
}

if (-not (Test-Path -LiteralPath $artifact)) {
    throw "Built exe was not found: $artifact"
}

Write-Host "Build complete: $artifact"
