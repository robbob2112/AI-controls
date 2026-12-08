[CmdletBinding()]
param(
    [string]$Python,
    [string]$Engine,
    [string]$VulkanEngine,
    [string[]]$AlternateEngine = @(),
    [string]$EvalPlusFixtures,
    [string]$EvalPlusImage,
    [string]$EvalPlusDistro,
    [string]$BigCodeBenchImage,
    [string]$LiveCodeBenchSource,
    [string]$FixedFixtures,
    [switch]$GetEngine,
    [switch]$StartOllama,
    [ValidateSet('auto','cuda','vulkan')][string]$Backend = 'auto',
    [string]$GpuName,
    [string[]]$ModelsDirectory = @(),
    [string]$SplitModels,
    [string]$Reports = (Join-Path $env:LOCALAPPDATA 'AI Controls/reports'),
    [int]$Threads = 0,
    [int]$Port = 8765,
    [int]$StopTemp = 83,
    [int]$ResumeTemp = 74,
    [string]$LanAddress,
    [string]$LanSubnet,
    [string]$LhmSensor,
    [string]$LhmLogDirectory,
    [string]$TemperatureFile
)

$ErrorActionPreference = 'Stop'
$pythonProbe = 'import sys; print(sys.executable) if sys.version_info >= (3, 12) else sys.exit(1)'
if (!$Python) {
    if (!(Get-Command py -ErrorAction SilentlyContinue)) { throw 'Install Python 3.12 or later or pass -Python with its executable path.' }
    $Python = & py -3 -c $pythonProbe
    if ($LASTEXITCODE -ne 0) { $Python = & py -3.12 -c $pythonProbe }
}
if (!$Python) { throw 'AI Controls requires Python 3.12 or later. Install it or pass -Python with its executable path.' }
$Python = & $Python -c $pythonProbe
if ($LASTEXITCODE -ne 0 -or !$Python) { throw 'AI Controls requires Python 3.12 or later.' }
if (!$Threads) { $Threads = [int](Get-CimInstance Win32_Processor | Measure-Object NumberOfCores -Sum).Sum }
if (!$Engine) { $Engine = $env:AI_CONTROLS_LLAMA_BENCH }
if (!$Engine -and $GetEngine) {
    if ($Backend -eq 'auto') {
        $Backend = if (Get-CimInstance Win32_VideoController | Where-Object Name -Match 'NVIDIA') { 'cuda' } else { 'vulkan' }
    }
    $catalog = Invoke-RestMethod 'https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15'
    $suffix = if ($Backend -eq 'cuda') { 'cuda-12.4-x64.zip' } else { 'vulkan-x64.zip' }
    $release = $catalog | Where-Object { $_.assets.name -like "llama-*-bin-win-$suffix" } | Select-Object -First 1
    if (!$release) { throw 'No matching official Windows llama.cpp release was found.' }
    $root = Join-Path $env:LOCALAPPDATA "AI Controls/engines/$($release.tag_name)-$Backend"
    $bin = Join-Path $root 'bin'
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    $assets = $release.assets | Where-Object {
        $_.name -like "llama-*-bin-win-$suffix" -or ($_.name -eq 'cudart-llama-bin-win-cuda-12.4-x64.zip' -and $Backend -eq 'cuda')
    }
    if (@($assets).Count -ne $(if ($Backend -eq 'cuda') { 2 } else { 1 })) { throw 'A required engine archive is missing.' }
    foreach ($asset in $assets) {
        $file = Join-Path $root $asset.name
        $digest = ($asset.digest -split ':', 2)
        if ($digest[0] -ne 'sha256' -or $digest[1] -notmatch '^[0-9a-f]{64}$') { throw "No official checksum for $($asset.name)." }
        if (!(Test-Path -LiteralPath $file) -or (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $digest[1]) {
            curl.exe --fail --location --retry 2 --output $file $asset.browser_download_url
            if ($LASTEXITCODE -ne 0) { throw "Failed to download $($asset.name)." }
        }
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $digest[1]) { throw "Checksum mismatch: $($asset.name)." }
        Expand-Archive -LiteralPath $file -DestinationPath $bin -Force
    }
    $rpc = Join-Path $bin 'ggml-rpc.dll'
    if (Test-Path -LiteralPath $rpc) { Move-Item -LiteralPath $rpc -Destination (Join-Path $root 'ggml-rpc.dll.disabled') -Force }
    $Engine = Join-Path $bin 'llama-bench.exe'
}
if (!$Engine -or !(Test-Path -LiteralPath $Engine -PathType Leaf)) { throw 'Pass -Engine with a reviewed llama-bench.exe, or use -GetEngine.' }
if ($LhmSensor -and $TemperatureFile) { throw 'Choose one GPU temperature source.' }
if ($StartOllama) {
    $ollama = Get-Command ollama -ErrorAction SilentlyContinue
    if (!$ollama) { throw 'Install Ollama before using -StartOllama.' }
    try { Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3 | Out-Null }
    catch {
        $env:OLLAMA_HOST = '127.0.0.1:11434'
        $env:OLLAMA_NO_CLOUD = '1'
        Start-Process -FilePath $ollama.Source -ArgumentList 'serve' -WindowStyle Hidden
    }
}
$options = @('--engine', $Engine, '--backend', $Backend, '--reports', $Reports,
    '--threads', $Threads, '--port', $Port, '--stop-temp', $StopTemp, '--resume-temp', $ResumeTemp)
if ($GpuName) { $options += @('--gpu-name', $GpuName) }
foreach ($folder in $ModelsDirectory) { $options += @('--models-dir', $folder) }
if ($SplitModels) { $options += @('--split-models', $SplitModels) }
if ($LhmSensor) { $options += @('--lhm-sensor', $LhmSensor) }
if ($LhmLogDirectory) { $options += @('--lhm-log-dir', $LhmLogDirectory) }
if ($TemperatureFile) { $options += @('--temperature-file', $TemperatureFile) }
if ($LanAddress) { $options += @('--lan-address', $LanAddress) }
if ($LanSubnet) { $options += @('--lan-subnet', $LanSubnet) }
if ($VulkanEngine) { $options += @('--vulkan-engine', $VulkanEngine) }
foreach ($entry in $AlternateEngine) { $options += @('--alternate-engine', $entry) }
if ($EvalPlusFixtures) { $options += @('--evalplus-fixtures', $EvalPlusFixtures) }
if ($EvalPlusImage) { $options += @('--evalplus-image', $EvalPlusImage) }
if ($EvalPlusDistro) { $options += @('--evalplus-distro', $EvalPlusDistro) }
if ($BigCodeBenchImage) { $options += @('--bigcodebench-image', $BigCodeBenchImage) }
if ($LiveCodeBenchSource) { $options += @('--livecodebench-source', $LiveCodeBenchSource) }
if ($FixedFixtures) { $options += @('--fixed-fixtures', $FixedFixtures) }
& $Python -B (Join-Path $PSScriptRoot 'benchmark_control.py') @options
