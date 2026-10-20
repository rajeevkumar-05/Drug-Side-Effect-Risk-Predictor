param([int]$Port = 8501)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pidFile = Join-Path $projectRoot ".runtime\streamlit-$Port.pid"
if (Test-Path -LiteralPath $pidFile) {
    $recordedId = Get-Content -LiteralPath $pidFile
    $parsedId = 0
    if ([int]::TryParse([string]$recordedId, [ref]$parsedId)) {
        $appProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $parsedId" -ErrorAction SilentlyContinue
        if ($appProcess -and ([string]$appProcess.CommandLine).Contains((Join-Path $projectRoot 'app.py'))) {
            Stop-Process -Id $parsedId
            Write-Host 'Medicine Explorer stopped.'
        }
    }
}
