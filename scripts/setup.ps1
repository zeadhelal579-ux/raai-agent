# Installs dependencies locally and builds the same-origin dashboard.
[CmdletBinding()]
param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-environment.ps1')
Initialize-RaaiFolders
$tempDirectory = Join-Path $raaiScratch 'temp'
$prior = Enter-RaaiEnvironment @{
    PIP_CACHE_DIR = Join-Path $raaiScratch 'pip-cache'
    PIP_USE_FEATURE = 'truststore'
    NPM_CONFIG_CACHE = Join-Path $raaiScratch 'npm-cache'
    NODE_USE_SYSTEM_CA = '1'
    TEMP = $tempDirectory
    TMP = $tempDirectory
    PYTHONNOUSERSITE = '1'
}
try {
    $version = & $Python -c "import sys; print('.'.join(map(str,sys.version_info[:2])))"
    if ($LASTEXITCODE -ne 0 -or $version -notin @('3.11','3.12','3.13')) { throw 'Use Python 3.11 through 3.13.' }
    $nodeVersion = & node.exe -p "process.versions.node"
    if ($LASTEXITCODE -ne 0 -or [int]($nodeVersion.Split('.')[0]) -lt 20) { throw 'Use Node.js 20 or newer.' }
    $venv = Join-Path $raaiProject '.venv'
    $venvPython = Join-Path $venv 'Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
        & $Python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create the local Python environment.' }
    }
    if (-not (Select-String -LiteralPath (Join-Path $venv 'pyvenv.cfg') -Pattern '^include-system-site-packages = false$')) {
        throw 'The Python environment must exclude global site-packages.'
    }
    Push-Location -LiteralPath $raaiProject
    try {
        & $venvPython -m pip install --constraint requirements.lock -e '.[dev]'
        if ($LASTEXITCODE -ne 0) { throw 'Could not install local Python dependencies.' }
        & $venvPython -c "import sqlite3; sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE ready USING fts5(text)')"
        if ($LASTEXITCODE -ne 0) { throw 'This Python build requires SQLite FTS5.' }
        Push-Location -LiteralPath (Join-Path $raaiProject 'frontend')
        try {
            & npm.cmd ci --no-fund --no-audit
            if ($LASTEXITCODE -ne 0) { throw 'Could not install local dashboard dependencies.' }
            & npm.cmd run build
            if ($LASTEXITCODE -ne 0) { throw 'Dashboard build did not pass.' }
        } finally { Pop-Location }
    } finally { Pop-Location }
    if (-not (Test-Path -LiteralPath (Join-Path $raaiRuntime 'ollama/ollama.exe'))) {
        Write-Host 'Use scripts/install-model.ps1 to provision the portable local model.'
    }
} finally { Exit-RaaiEnvironment $prior }

