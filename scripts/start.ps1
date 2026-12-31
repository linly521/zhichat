$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$stateDir = Join-Path $projectRoot '.run'
$logDir = Join-Path $projectRoot 'logs'
$stateFile = Join-Path $stateDir 'services.json'
$helper = Join-Path $PSScriptRoot 'run-service.ps1'
$pythonPath = Join-Path $projectRoot 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { throw 'Run uv sync --frozen in backend first.' }
$pnpm = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
if (-not $pnpm -and -not (Test-Path -LiteralPath (Join-Path $env:APPDATA 'npm\pnpm.cmd'))) {
    throw 'Install pnpm and run pnpm install --frozen-lockfile in frontend first.'
}
if (Test-Path -LiteralPath $stateFile) {
    $existing = @(Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json)
    foreach ($entry in $existing) {
        $process = Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue
        if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq $entry.StartTicks) {
            throw 'A tracked service is already running. Run stop.ps1 first.'
        }
    }
}
foreach ($portNumber in @(8000, 3000)) {
    if (Get-NetTCPConnection -State Listen -LocalPort $portNumber -ErrorAction SilentlyContinue) {
        throw "Port $portNumber is busy. Stop its owner or change the app configuration."
    }
}
New-Item -ItemType Directory -Path $stateDir, $logDir -Force | Out-Null
$records = @()
try {
    foreach ($serviceName in @('backend', 'frontend')) {
        $readyFile = Join-Path $stateDir ($serviceName + '-' + [guid]::NewGuid().ToString('N') + '.ready')
        $arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + $helper + '" -Service ' + $serviceName + ' -ReadyFile "' + $readyFile + '"'
        $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logDir ($serviceName + '.out.log')) -RedirectStandardError (Join-Path $logDir ($serviceName + '.err.log'))
        $records += [pscustomobject]@{
            Service = $serviceName
            ProcessId = $process.Id
            StartTicks = $process.StartTime.ToUniversalTime().Ticks.ToString()
            Helper = $helper
            Executable = $process.Path
            JobManaged = $true
        }
        ConvertTo-Json -InputObject @($records) | Set-Content -LiteralPath $stateFile -Encoding UTF8
        $deadline = [DateTime]::UtcNow.AddSeconds(15)
        while (-not (Test-Path -LiteralPath $readyFile)) {
            if ($process.HasExited -or [DateTime]::UtcNow -ge $deadline) {
                throw ('Could not initialize ' + $serviceName + ' process ownership. See logs/.')
            }
            Start-Sleep -Milliseconds 100
            $process.Refresh()
        }
        Remove-Item -LiteralPath $readyFile -Force
    }
} catch {
    & (Join-Path $PSScriptRoot 'stop.ps1')
    throw
}
Write-Host 'Services started. Frontend: http://127.0.0.1:3000  Backend: http://127.0.0.1:8000/health'
Write-Host 'Logs are in logs/. Use the project stop script to stop only these services.'

