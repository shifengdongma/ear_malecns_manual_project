param(
    [ValidateRange(1024,65535)][int]$Port = 8765,
    [switch]$NoBrowser,
    [switch]$Research,
    [switch]$Study,
    [switch]$Restart,
    [string]$PythonExecutable,
    [string]$StorageRoot
)
$ErrorActionPreference = 'Stop'
$projectDirectory = $PSScriptRoot
if ($Research -and $Study) { throw 'Choose -Study for the current comparison report or -Research for the historical pilot.' }
if (-not $StorageRoot) { $StorageRoot = $env:EAR_MALECNS_PROJECT }
if (-not $StorageRoot) { $StorageRoot = $projectDirectory }
$storageDirectory = (Resolve-Path -LiteralPath $StorageRoot -ErrorAction Stop).ProviderPath
if (-not $storageDirectory.StartsWith('H:\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Set -StorageRoot to this project data directory on H: when starting from a separate source checkout.'
}
$env:EAR_MALECNS_PROJECT = $storageDirectory
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
if (-not $PythonExecutable) { $PythonExecutable = Join-Path $env:USERPROFILE '.virtualenvs/ear-malecns/Scripts/python.exe' }
if (-not (Test-Path -LiteralPath $PythonExecutable)) { throw 'Existing ear-malecns Python environment not found.' }
$url = "http://127.0.0.1:$Port"
$logDirectory = Join-Path $storageDirectory 'outputs/workbench'
New-Item -ItemType Directory -Force -Path $logDirectory | Out-Null
$entry = Join-Path $projectDirectory 'scripts\18_signal_workbench.py'
$expectedModule = Join-Path $projectDirectory 'src\ear_malecns\workbench_server.py'
$stateFile = if ($Port -eq 8765) { 'server.json' } else { "server-$Port.json" }
$statePath = Join-Path $logDirectory $stateFile
if ($Restart -and (Test-Path -LiteralPath $statePath)) {
    $serverState = Get-Content -LiteralPath $statePath -Raw -Encoding utf8 | ConvertFrom-Json
    $ownedProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($serverState.pid)"
    if ($ownedProcess -and $ownedProcess.CommandLine -and
            $ownedProcess.CommandLine.IndexOf($entry,[StringComparison]::OrdinalIgnoreCase) -ge 0 -and $serverState.url -eq $url) {
        Stop-Process -Id $serverState.pid
        Wait-Process -Id $serverState.pid -Timeout 15 -ErrorAction SilentlyContinue
    }
}
function Get-WorkbenchHealth([string]$BaseUrl) {
    try { Invoke-RestMethod "$BaseUrl/api/health" -TimeoutSec 2 } catch { $null }
}
$reply = Get-WorkbenchHealth $url
$healthy = $reply -and $reply.dataset -eq 'male-cns:v1.0' -and $reply.source -eq $expectedModule -and
    $reply.storage -eq $storageDirectory -and ($reply.capabilities -contains 'study')
if ($reply -and -not $healthy) {
    throw "Port $Port is already serving a different workbench. Choose another port to preserve that session."
}
$prefix = if ($Port -eq 8765) {'server'} else {"server-$Port"}
$stdoutLog = Join-Path $logDirectory "$prefix.stdout.log"
$stderrLog = Join-Path $logDirectory "$prefix.stderr.log"
if (-not $healthy) {
    $serverProcess = Start-Process -FilePath $PythonExecutable -ArgumentList @('-u', ('"' + $entry + '"'), '--port', $Port) -WorkingDirectory $projectDirectory -WindowStyle Hidden -RedirectStandardOutput $stdoutLog -RedirectStandardError $stderrLog -PassThru
    for ($attempt=0; $attempt -lt 60; $attempt++) {
        Start-Sleep -Milliseconds 500
        if ($serverProcess.HasExited) { throw "Workbench exited. Read $stderrLog" }
        $reply = Get-WorkbenchHealth $url
        $healthy = $reply -and $reply.source -eq $expectedModule -and $reply.storage -eq $storageDirectory
        if ($healthy) { break }
    }
    if (-not $healthy) { throw "Workbench did not become ready. Read $stderrLog" }
}
if ($Research) { $url += '/research' }
if ($Study) { $url += '/study' }
Write-Host "Ready $url"
if (-not $NoBrowser) {
    $edgeExecutable = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
    $profileDirectory = Join-Path $storageDirectory 'downloads/workbench-browser'
    Start-Process -FilePath $edgeExecutable -ArgumentList @(( '--user-data-dir="' + $profileDirectory + '"'), '--no-first-run', '--new-window', $url)
}
