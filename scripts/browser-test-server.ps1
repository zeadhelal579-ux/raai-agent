# Owns the disposable browser test server for the lifetime of the Playwright invocation.
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-environment.ps1')
Initialize-RaaiFolders
$group = New-RaaiProcessGroup
try {
    $python = Get-RaaiPython
    $server = Start-RaaiProcess $python @('tests/e2e_server.py') 'browser-test-server' $group
    $server.WaitForExit()
    exit $server.ExitCode
} finally { $group.Dispose() }

