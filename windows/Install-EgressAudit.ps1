[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string[]]$ChinaList,
    [string[]]$Lan = @()
)

$ErrorActionPreference = 'Stop'
$task = 'AI Controls External Connection Audit'
$category = '{0CCE9226-69AE-11D9-BED3-505054503030}'
$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (!$principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Start PowerShell as an administrator to install the connection audit.'
}

$programFiles = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
$root = Join-Path $programFiles 'AI Controls Egress'
$interpreter = Get-Item -LiteralPath $Python
if ($interpreter.Name -ne 'python.exe' -or !$interpreter.FullName.StartsWith("$programFiles\", [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Use a machine-wide python.exe installed under Program Files.'
}
if ($interpreter.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Use a Python installation without symbolic links.' }
for ($path = $interpreter.Directory; $path; $path = $path.Parent) {
    if ($path.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Use a Python installation without symbolic links.' }
}
$signature = Get-AuthenticodeSignature -LiteralPath $interpreter.FullName
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
    throw 'Use a verified machine-wide Python from the Python Software Foundation.'
}
if ((Test-Path -LiteralPath $root) -or (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) {
    throw 'An audit installation already exists. Review it before replacing it.'
}

$private = Join-Path $root 'private'
$public = Join-Path $root 'status'
$collector = Join-Path $root 'egress_audit.py'
$previous = $null
$registered = $false

function Set-AuditFlags([int]$Flags) {
    $success = if ($Flags -band 1) { 'enable' } else { 'disable' }
    $failure = if ($Flags -band 2) { 'enable' } else { 'disable' }
    & auditpol.exe /set "/subcategory:$category" "/success:$success" "/failure:$failure" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Updating Filtering Platform Connection auditing failed.' }
}

try {
    New-Item -ItemType Directory -Path $root, $private, $public | Out-Null
    & icacls.exe $private /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)(F)' '*S-1-5-32-544:(OI)(CI)(F)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict access to the private log.' }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'egress_audit.py') -Destination $collector
    $flags = & $interpreter.FullName -I -B $collector --policy-flags
    if ($LASTEXITCODE -ne 0 -or "$flags" -notmatch '^[0-3]$') { throw 'Could not read the prior audit policy.' }
    $previous = [int]$flags
    Set-Content -LiteralPath (Join-Path $private 'previous-policy.txt') -Value $previous -Encoding ASCII

    $database = Join-Path $private 'network-egress.sqlite'
    $status = Join-Path $public 'network-egress-status.json'
    $arguments = @('-I', '-B', ('"' + $collector + '"'), '--database', ('"' + $database + '"'),
        '--status', ('"' + $status + '"'))
    $index = 0
    foreach ($source in $ChinaList) {
        $copy = Join-Path $private ('china-{0}.txt' -f $index++)
        Copy-Item -LiteralPath $source -Destination $copy
        $arguments += @('--china-list', ('"' + $copy + '"'))
    }
    foreach ($network in $Lan) {
        if ($network -notmatch '^[0-9A-Fa-f.:]+/\d{1,3}$') { throw 'Use CIDR notation for LAN exceptions.' }
        $arguments += @('--lan', $network)
    }
    Set-AuditFlags 3
    $trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $action = New-ScheduledTaskAction -Execute $interpreter.FullName -Argument ($arguments -join ' ') -WorkingDirectory $root
    $identity = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
        -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger $trigger -Principal $identity -Settings $settings | Out-Null
    $registered = $true
    Start-ScheduledTask -TaskName $task
    foreach ($attempt in 1..30) {
        if (Test-Path -LiteralPath $status) {
            $snapshot = Get-Content -LiteralPath $status -Raw | ConvertFrom-Json
            if ($snapshot.active -eq $true) { Write-Output 'Connection auditing is active.'; return }
        }
        Start-Sleep -Seconds 1
    }
    throw 'The connection collector did not verify both audit settings.'
} catch {
    if ($registered) { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
    if ($null -ne $previous) { Set-AuditFlags $previous }
    throw
}
