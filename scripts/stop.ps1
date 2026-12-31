$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
$stateFile = Join-Path $projectRoot '.run\services.json'
$expectedHelper = Join-Path $PSScriptRoot 'run-service.ps1'
$defaultExecutable = (Get-Command powershell.exe -ErrorAction Stop).Source
if (-not (Test-Path -LiteralPath $stateFile)) {
    Write-Host 'No tracked services. No processes were stopped.'
    exit 0
}
$records = @(Get-Content -LiteralPath $stateFile -Raw | ConvertFrom-Json)
$remaining = @()
foreach ($entry in $records) {
    $process = Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue
    if (-not $process) { continue }
    $expectedExecutable = if ($entry.Executable) { $entry.Executable } else { $defaultExecutable }
    if ($process.StartTime.ToUniversalTime().Ticks.ToString() -ne $entry.StartTicks -or
        $entry.Helper -ne $expectedHelper -or
        -not $process.Path -or $process.Path -ne $expectedExecutable) {
        Write-Warning ('Skipped unverified process ' + $entry.ProcessId)
        $remaining += $entry
        continue
    }
    if (-not $entry.JobManaged) {
        Write-Warning ('Skipped legacy service without process-tree ownership: ' + $entry.Service)
        $remaining += $entry
        continue
    }
    # Its private Windows job terminates descendants when this verified wrapper exits.
    try {
        Stop-Process -InputObject $process -Force -ErrorAction Stop
        if (-not $process.WaitForExit(5000)) { throw 'The service wrapper did not exit.' }
    } catch {
        $remaining += $entry
        Write-Warning ('Could not stop tracked ' + $entry.Service + ' service.')
        continue
    }
    Write-Host ('Stopped tracked ' + $entry.Service + ' service.')
}
if ($remaining.Count) {
    ConvertTo-Json -InputObject @($remaining) | Set-Content -LiteralPath $stateFile -Encoding UTF8
    throw 'Some tracked services could not be verified or stopped. Their records were retained.'
}
Remove-Item -LiteralPath $stateFile -Force

