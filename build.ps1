$ErrorActionPreference = 'Stop'
$sourceDir = $PSScriptRoot
$workspaceDir = Split-Path -Parent $sourceDir
$runtime = Join-Path $workspaceDir '.venv-fits\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $runtime)) {
    python -m venv (Join-Path $workspaceDir '.venv-fits')
    if ($LASTEXITCODE -ne 0) { throw 'Python environment creation failed' }
}
& $runtime -m pip install -r (Join-Path $sourceDir 'requirements.txt') 'pyinstaller==6.22.3'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed' }
Push-Location -LiteralPath $sourceDir
try {
    $version = & $runtime -c 'from fits_quality import VERSION; print(VERSION)'
    if ($LASTEXITCODE -ne 0) { throw 'Could not determine the application version' }
    $outputDir = Join-Path $workspaceDir "FITS星点筛选器_v$version"
    & $runtime -m PyInstaller --noconfirm --clean --distpath $outputDir --workpath (Join-Path $sourceDir '.build') 'FITS星点筛选器.spec'
    if ($LASTEXITCODE -ne 0) { throw 'Executable packaging failed' }
    Write-Host "Executable created in $outputDir."
} finally {
    Pop-Location
}
