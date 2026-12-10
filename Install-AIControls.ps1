[CmdletBinding()]
param(
    [string]$Engine,
    [string]$VulkanEngine,
    [string]$GpuName,
    [string]$WorkspaceWsl,
    [int]$Port = 8765,
    [switch]$NoBrowser
)

$ErrorActionPreference = 'Stop'
function Install-PackageIfMissing([string]$Id) {
    $winget = Get-Command winget -ErrorAction Stop
    & $winget.Source install --id $Id --exact --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "WinGet could not install $Id (code $LASTEXITCODE)." }
    $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')
}

$baseUrl = "http://127.0.0.1:$Port"
try { $running = Invoke-RestMethod "$baseUrl/api/state" -TimeoutSec 3 } catch { $running = $null }
if ($running.host -eq $env:COMPUTERNAME -and $running.engines -and $running.workloads) {
    Write-Host "AI Controls is already running at $baseUrl"
    if (!$NoBrowser) { Start-Process $baseUrl }
    return
}
$python = if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3 -c 'import sys; print(sys.executable if sys.version_info >= (3,12) else "")'
}
if (!$python) {
    Install-PackageIfMissing 'Python.Python.3.12'
    $python = & py -3.12 -c 'import sys; print(sys.executable)'
}
if (!(Get-Command ollama -ErrorAction SilentlyContinue)) { Install-PackageIfMissing 'Ollama.Ollama' }
$cards = @(Get-CimInstance Win32_VideoController)
if (!$GpuName) {
    $preferred = $cards | Where-Object Name -match 'NVIDIA' | Select-Object -First 1
    if (!$preferred) { $preferred = $cards | Where-Object Name -match 'Radeon|Arc' | Select-Object -First 1 }
    if (!$preferred) { $preferred = $cards | Select-Object -First 1 }
    $GpuName = $preferred.Name
}
if (!$GpuName) { throw 'Windows did not report a graphics adapter.' }
$backend = if ($GpuName -match 'NVIDIA') { 'cuda' } else { 'vulkan' }
$settings = @{
    Python = $python
    Backend = $backend
    GpuName = $GpuName
    SharedChat = $true
    StartOllama = $true
    OpenBrowser = !$NoBrowser
    Port = $Port
}
if ($Engine) { $settings.Engine = $Engine } else { $settings.GetEngine = $true }
if ($WorkspaceWsl) { $settings.WorkspaceWsl = $WorkspaceWsl }
if ($VulkanEngine) { $settings.VulkanEngine = $VulkanEngine }
Write-Host "Opening AI Controls on http://127.0.0.1:$Port with $GpuName preferred."
& (Join-Path $PSScriptRoot 'windows/Start-AIControls.ps1') @settings
