# Starts the workspace API, worker and Ollama as local foreground-owned processes.
[CmdletBinding()]
param([int]$Port = 8765, [switch]$NoBrowser, [switch]$LibraryOnly, [switch]$UseGpu)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-environment.ps1')
Initialize-RaaiFolders
$python = Get-RaaiPython
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Run scripts/setup.ps1 first.' }
if (-not (Test-Path -LiteralPath (Join-Path $raaiProject 'frontend/dist/index.html'))) {
    throw 'Build the dashboard with scripts/setup.ps1.'
}
if ($Port -lt 1024 -or $Port -gt 65535 -or $Port -eq 11445) { throw 'Choose an available application port.' }
$secret = [Guid]::NewGuid().ToString('N') + [Guid]::NewGuid().ToString('N')
$settings = Get-RaaiRuntimeEnvironment
$settings.RAAI_PORT = "$Port"
$settings.RAAI_LAUNCH_SECRET = $null
if ($LibraryOnly) { $settings.RAAI_LIBRARY_ONLY = '1' }
if ($UseGpu) {
    $settings.CUDA_VISIBLE_DEVICES = $null
    $settings.RAAI_COMPUTE_MODE = 'auto'
}
$prior = Enter-RaaiEnvironment $settings
$group = $null
try {
    $group = New-RaaiProcessGroup
    Assert-RaaiPortFree $Port
    $model = Join-Path $raaiRuntime 'ollama/ollama.exe'
    if (-not $LibraryOnly) {
        Assert-RaaiPortFree 11445
        if (Test-Path -LiteralPath $model) {
            $ollama = Start-RaaiProcess $model @('serve') 'ollama' $group
            Wait-RaaiHealth $ollama 'http://127.0.0.1:11445/api/version'
        } else {
            [Environment]::SetEnvironmentVariable('RAAI_LIBRARY_ONLY', '1', 'Process')
        }
    }
    $url = "http://127.0.0.1:$Port"
    $apiOptions = @('-m','uvicorn','raai.api:create_app','--factory','--host','127.0.0.1','--port',"$Port",'--no-access-log')
    [Environment]::SetEnvironmentVariable('RAAI_LAUNCH_SECRET', $secret, 'Process')
    try { $api = Start-RaaiProcess $python $apiOptions 'api' $group }
    finally { [Environment]::SetEnvironmentVariable('RAAI_LAUNCH_SECRET', $null, 'Process') }
    Wait-RaaiHealth $api "$url/health"
    $worker = Start-RaaiProcess $python @('-m','raai.worker') 'worker' $group
    Write-Host "RAAI workspace  $url"
    Write-Host "Launch code     $secret"
    Write-Host 'Press Ctrl+C to stop the workspace processes.'
    if (-not $NoBrowser) {
        $edge = Join-Path ([Environment]::GetEnvironmentVariable('ProgramFiles(x86)')) 'Microsoft/Edge/Application/msedge.exe'
        if (Test-Path -LiteralPath $edge -PathType Leaf) {
            $browserData = Join-Path $raaiScratch 'browser-profile'
            $edgeOptions = @(('--user-data-dir="{0}"' -f $browserData), '--no-first-run', '--disable-sync',
                '--disable-background-networking', "--app=$url")
            $browser = Start-Process -FilePath $edge -ArgumentList $edgeOptions -PassThru
            if (-not $browser.HasExited) { $group.Add($browser.Handle) }
        } else { Write-Host 'Open the local address above in your browser.' }
    }
    while (-not $api.HasExited -and -not $worker.HasExited) { Start-Sleep -Seconds 1 }
    throw 'A workspace process exited. See the corresponding log in .scratch.'
} finally {
    if ($group) { $group.Dispose() }
    Exit-RaaiEnvironment $prior
}

