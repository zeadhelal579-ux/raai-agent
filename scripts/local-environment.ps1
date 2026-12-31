# Creates and restores process-only variables for the local workspace.
$raaiProject = Split-Path -Parent $PSScriptRoot
$raaiScratch = Join-Path $raaiProject '.scratch'
$raaiRuntime = Join-Path $raaiScratch 'runtime'

function Enter-RaaiEnvironment([hashtable]$Settings) {
    $prior = @{}
    foreach ($key in $Settings.Keys) {
        $prior[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $Settings[$key], 'Process')
    }
    return $prior
}

function Exit-RaaiEnvironment([hashtable]$Prior) {
    foreach ($key in $Prior.Keys) {
        [Environment]::SetEnvironmentVariable($key, $Prior[$key], 'Process')
    }
}

function Initialize-RaaiFolders {
    foreach ($folder in @($raaiScratch, (Join-Path $raaiScratch 'temp'), $raaiRuntime,
                           (Join-Path $raaiRuntime 'models'), (Join-Path $raaiRuntime 'profile'))) {
        $item = Get-Item -LiteralPath $folder -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "A local runtime folder is redirected: $folder"
        }
        [IO.Directory]::CreateDirectory($folder) | Out-Null
    }
}

function Assert-RaaiPortFree([int]$Number) {
    $probe = [Net.Sockets.TcpClient]::new()
    try {
        try { $probe.Connect('127.0.0.1', $Number) } catch [Net.Sockets.SocketException] {}
        if ($probe.Connected) { throw "Port $Number is in use. Stop the other local process or choose a free port." }
    } finally { $probe.Dispose() }
}

function Get-RaaiRuntimeEnvironment {
    $profile = Join-Path $raaiRuntime 'profile'
    $tempDirectory = Join-Path $raaiScratch 'temp'
    $drive = [IO.Path]::GetPathRoot($profile).TrimEnd('\')
    return @{
        PYTHONNOUSERSITE = '1'
        USERPROFILE = $profile
        HOMEDRIVE = $drive
        HOMEPATH = $profile.Substring($drive.Length)
        TEMP = $tempDirectory
        TMP = $tempDirectory
        OLLAMA_HOST = '127.0.0.1:11445'
        OLLAMA_MODELS = Join-Path $raaiRuntime 'models'
        OLLAMA_NO_CLOUD = '1'
        OLLAMA_NUM_PARALLEL = '1'
        OLLAMA_MAX_LOADED_MODELS = '1'
        CUDA_VISIBLE_DEVICES = '-1'
        OLLAMA_VULKAN = '0'
        RAAI_COMPUTE_MODE = 'cpu'
        RAAI_RUNTIME_URL = 'http://127.0.0.1:11445'
        RAAI_LIBRARY_ONLY = $null
    }
}

function New-RaaiProcessGroup {
    if (-not ('Raai.ProcessGroup' -as [type])) {
        Add-Type -Path (Join-Path $PSScriptRoot 'ProcessGroup.cs')
    }
    return [Raai.ProcessGroup]::new()
}

function Get-RaaiPython {
    $portable = Join-Path $raaiRuntime 'python/python.exe'
    if (Test-Path -LiteralPath $portable -PathType Leaf) { return $portable }
    return (Join-Path $raaiProject '.venv/Scripts/python.exe')
}

function Start-RaaiProcess([string]$Executable, [string[]]$Arguments, [string]$Name, $Group) {
    $options = @{
        WindowStyle = 'Hidden'
        FilePath = $Executable
        ArgumentList = $Arguments
        WorkingDirectory = $raaiProject
        RedirectStandardOutput = Join-Path $raaiScratch "$Name.out"
        RedirectStandardError = Join-Path $raaiScratch "$Name.err"
        PassThru = $true
    }
    $process = Start-Process @options
    try { $Group.Add($process.Handle) }
    catch {
        if (-not $process.HasExited) { Stop-Process -Id $process.Id }
        throw
    }
    return $process
}

function Wait-RaaiHealth($Process, [string]$Endpoint) {
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ($Process.HasExited) { throw 'Local process stopped before its health check. See the logs in .scratch.' }
        try {
            $null = Invoke-RestMethod $Endpoint -TimeoutSec 1
            return
        } catch { Start-Sleep -Milliseconds 500 }
    }
    throw 'Local process did not become healthy. See the logs in .scratch.'
}

