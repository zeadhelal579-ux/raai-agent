# Runs integrity checks and offline restore from the local Python environment.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('check','backup','restore')][string]$Action,
    [string]$Bundle,
    [string]$Destination
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-environment.ps1')
$python = Get-RaaiPython
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
if ($Action -eq 'restore') {
    if (-not $Bundle -or -not $Destination) { throw 'Provide a backup directory and new destination.' }
    & $python -m raai.maintenance restore $Bundle $Destination
} else {
    & $python -m raai.maintenance $Action
}
if ($LASTEXITCODE -ne 0) { throw 'Workspace maintenance failed.' }

