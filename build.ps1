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
& $runtime -m PyInstaller --noconfirm --clean --onefile --console --name 'FITS星点筛选器' --distpath (Join-Path $workspaceDir 'FITS星点筛选器_v2.1') --workpath (Join-Path $sourceDir '.build') --specpath $sourceDir --additional-hooks-dir (Join-Path $sourceDir 'hooks') --exclude-module astropy.visualization --exclude-module matplotlib --exclude-module pandas --exclude-module IPython --exclude-module pytest (Join-Path $sourceDir 'launcher.py')
if ($LASTEXITCODE -ne 0) { throw 'Executable packaging failed' }
Write-Host 'Executable created in FITS星点筛选器_v2.1.'
