[CmdletBinding()]
param(
    [string]$ExePath = "release_nuitka\Kindle2PDF.exe",
    [string]$OutputPath = "Kindle2PDF_distribution.zip"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $projectRoot

$exe = (Resolve-Path -LiteralPath $ExePath -ErrorAction Stop).Path
$guide = Join-Path $projectRoot "distribution_guide.txt"
if (-not (Test-Path -LiteralPath $guide)) {
    throw "Distribution guide was not found: $guide"
}

$exeInfo = Get-Item -LiteralPath $exe
if ($exeInfo.Length -lt 10MB) {
    throw "The selected exe is too small for the self-contained build: $exe"
}

$output = if ([IO.Path]::IsPathRooted($OutputPath)) {
    $OutputPath
} else {
    Join-Path $projectRoot $OutputPath
}
$staging = Join-Path $projectRoot "distribution_staging"

if (Test-Path -LiteralPath $staging) {
    Remove-Item -LiteralPath $staging -Recurse -Force
}
New-Item -ItemType Directory -Path $staging | Out-Null

try {
    Copy-Item -LiteralPath $exe -Destination (Join-Path $staging "Kindle2PDF.exe")
    Copy-Item -LiteralPath $guide -Destination (Join-Path $staging "README.txt")
    Compress-Archive -Path (Join-Path $staging "*") -DestinationPath $output -Force
} finally {
    if (Test-Path -LiteralPath $staging) {
        Remove-Item -LiteralPath $staging -Recurse -Force
    }
}

$outputInfo = Get-Item -LiteralPath $output
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash
Write-Host "Distribution package: $($outputInfo.FullName)"
Write-Host "Executable SHA256: $hash"
