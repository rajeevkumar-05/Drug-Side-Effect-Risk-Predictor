$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$environmentPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $environmentPython)) {
    python -m venv (Join-Path $projectRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the project Python environment.' }
}
& $environmentPython -m pip install -r (Join-Path $projectRoot 'requirements-lock.txt')
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed. Check the connection and Python version.' }
& $environmentPython (Join-Path $PSScriptRoot 'refresh_catalog.py')
if ($LASTEXITCODE -ne 0) { throw 'The medicine catalogue could not be prepared.' }
Write-Host 'Setup complete. Double-click Start.cmd to open Medicine Explorer.'
