[CmdletBinding()]
param(
    [string]$PythonPath,
    [string]$OutputDir = "release_nuitka"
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

Write-Host "Installing or checking Nuitka build dependencies..."
& $python -m pip install -r requirements-build-nuitka.txt
if ($LASTEXITCODE -ne 0) {
    throw "Dependency installation failed."
}

$outputDir = if ([IO.Path]::IsPathRooted($OutputDir)) {
    $OutputDir
} else {
    Join-Path $projectRoot $OutputDir
}
$nuitkaArgs = @(
    "--standalone",
    "--onefile",
    "--enable-plugin=tk-inter",
    "--windows-console-mode=disable",
    "--output-dir=$outputDir",
    "--output-filename=Kindle2PDF.exe",
    "--assume-yes-for-downloads"
)

$windowsDir = [Environment]::GetEnvironmentVariable("WINDIR")
$msvcp140 = Join-Path $windowsDir "System32\msvcp140.dll"
if (Test-Path -LiteralPath $msvcp140) {
    $nuitkaArgs += "--include-data-files=$msvcp140=msvcp140.dll"
}

$nuitkaArgs += "kindle2pdf_gui.py"
Write-Host "Building Kindle2PDF GUI exe with Nuitka..."
& $python -m nuitka @nuitkaArgs
if ($LASTEXITCODE -ne 0) {
    throw "Nuitka build failed."
}

$artifact = Join-Path $outputDir "Kindle2PDF.exe"
if (-not (Test-Path -LiteralPath $artifact)) {
    throw "Built exe was not found: $artifact"
}
if ((Get-Item -LiteralPath $artifact).Length -lt 10MB) {
    throw "Built exe is unexpectedly small: $artifact"
}

$runtimeDll = Get-ChildItem -LiteralPath (Join-Path $outputDir "kindle2pdf_gui.dist") -Filter "python*.dll" -File -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $runtimeDll) {
    throw "The standalone build did not contain a Python runtime DLL. Do not distribute this exe."
}

Write-Host "Build complete: $artifact"
Write-Host "Bundled runtime: $($runtimeDll.Name)"
