# Verifies the portable Ollama release and downloads an explicitly selected model locally.
[CmdletBinding()]
param([ValidateSet('qwen3.5:9b-q4_K_M','qwen3.5:4b-q4_K_M','gemma4:12b-it-q4_K_M')][string]$Model = 'qwen3.5:9b-q4_K_M')
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'local-environment.ps1')
Initialize-RaaiFolders
$version = '0.40.17'
$checksum = '3dd80f6e3a9699f2eadf4ac418f00529cee594df9557541806eda1f1f3f5588a'
$archive = Join-Path $raaiRuntime 'ollama-windows-amd64.zip'
$directory = Join-Path $raaiRuntime 'ollama'
$executable = Join-Path $directory 'ollama.exe'
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
    if (-not (Test-Path -LiteralPath $archive) -or (Get-FileHash -LiteralPath $archive).Hash -ne $checksum) {
        curl.exe --fail --location --retry 2 --continue-at - --output $archive "https://github.com/ollama/ollama/releases/download/v$version/ollama-windows-amd64.zip"
        if ($LASTEXITCODE -ne 0) { throw 'Ollama download was interrupted. Run the command again to resume.' }
    }
    if ((Get-FileHash -LiteralPath $archive).Hash -ne $checksum) { throw 'The Ollama release checksum did not match.' }
    Expand-Archive -LiteralPath $archive -DestinationPath $directory -Force
}
$prior = Enter-RaaiEnvironment (Get-RaaiRuntimeEnvironment)
$group = $null
try {
    $group = New-RaaiProcessGroup
    Assert-RaaiPortFree 11445
    $server = Start-RaaiProcess $executable @('serve') 'install-model' $group
    Wait-RaaiHealth $server 'http://127.0.0.1:11445/api/version'
    & $executable pull $Model
    if ($LASTEXITCODE -ne 0) { throw 'Model download was interrupted. Run the command again to resume.' }
    & $executable list
} finally {
    if ($group) { $group.Dispose() }
    Exit-RaaiEnvironment $prior
}

