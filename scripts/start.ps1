param([int]$Port = 8501, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $projectRoot
$runtimePath = Join-Path $projectRoot '.runtime'
New-Item -ItemType Directory -Force -Path $runtimePath | Out-Null
$environmentPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $environmentPython)) {
    $environmentPython = (Get-Command python -ErrorAction Stop).Source
}
& $environmentPython -c 'import streamlit, rapidfuzz, bcrypt, requests, PIL'
if ($LASTEXITCODE -ne 0) { throw 'Required packages are missing. Run Setup.cmd once, then try again.' }
$healthUrl = "http://127.0.0.1:$Port/_stcore/health"
$url = "http://127.0.0.1:$Port"
$pidFile = Join-Path $runtimePath "streamlit-$Port.pid"
$alreadyRunning = $false
if (Test-Path -LiteralPath $pidFile) {
    $recordedId = Get-Content -LiteralPath $pidFile -ErrorAction SilentlyContinue
    $parsedId = 0
    $recordedProcess = $null
    if ([int]::TryParse([string]$recordedId, [ref]$parsedId)) {
        $recordedProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $parsedId" -ErrorAction SilentlyContinue
    }
    if ($recordedProcess -and ([string]$recordedProcess.CommandLine).Contains((Join-Path $projectRoot 'app.py'))) {
        try { $alreadyRunning = (Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 2).StatusCode -eq 200 } catch {}
    }
}
if (-not $alreadyRunning) {
    $portOwner = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($portOwner) { throw "Port $Port is already in use by another process. Close that app or run scripts\start.ps1 with -Port 8502." }
    $arguments = @('-m', 'streamlit', 'run', ('"' + (Join-Path $projectRoot 'app.py') + '"'), '--server.address', '127.0.0.1', '--server.port', "$Port", '--server.headless', 'true')
    $serverProcess = Start-Process -FilePath $environmentPython -ArgumentList $arguments -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $runtimePath "streamlit-$Port.out.log") -RedirectStandardError (Join-Path $runtimePath "streamlit-$Port.err.log")
    $serverProcess.Id | Set-Content -LiteralPath $pidFile
    $ready = $false
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        if ($serverProcess.HasExited) { throw "The app could not start. Check .runtime\streamlit-$Port.err.log (the port may already be occupied)." }
        try {
            if ((Invoke-WebRequest -UseBasicParsing -Uri $healthUrl -TimeoutSec 1).StatusCode -eq 200) { $ready = $true; break }
        } catch {}
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) { throw 'The app is still starting. Check the application logs in .runtime.' }
}
Write-Host "Medicine Explorer is ready at $url"
if (-not $NoBrowser) { Start-Process $url }
