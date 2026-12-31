param(
    [Parameter(Mandatory = $true)][ValidateSet('backend','frontend')][string]$Service,
    [Parameter(Mandatory = $true)][string]$ReadyFile
)
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path $PSScriptRoot -Parent
Add-Type -Path (Join-Path $PSScriptRoot 'service-job.cs')
[ZhiChatServiceJob]::Attach()
# No service is launched unless Windows has accepted ownership of its process tree.
Set-Content -LiteralPath $ReadyFile -Value 'ready' -Encoding ASCII
if ($Service -eq 'backend') {
    Set-Location -LiteralPath (Join-Path $projectRoot 'backend')
    & (Join-Path $projectRoot 'backend\.venv\Scripts\python.exe') -E 'app/run_server.py'
} else {
    Set-Location -LiteralPath (Join-Path $projectRoot 'frontend')
    $pnpm = Get-Command pnpm.cmd -ErrorAction SilentlyContinue
    $pnpmPath = if ($pnpm) { $pnpm.Source } else { Join-Path $env:APPDATA 'npm\pnpm.cmd' }
    & $pnpmPath exec next dev --hostname 127.0.0.1 --port 3000
}
exit $LASTEXITCODE

