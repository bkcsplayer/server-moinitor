# Install monitor collector scheduled task on Windows (no console flash).
param(
    [Parameter(Mandatory = $true)][string]$MonitorUrl,
    [Parameter(Mandatory = $true)][string]$MonitorToken,
    [Parameter(Mandatory = $true)][string]$ServerKey,
    [string]$InstallDir = "$env:USERPROFILE\monitor-collect",
    [string]$TaskName = "MonitorCollect"
)

$ErrorActionPreference = "Stop"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

$agentDir = Split-Path -Parent $PSScriptRoot | Join-Path -ChildPath "agent"
Copy-Item -Force (Join-Path $agentDir "collect-windows.ps1") (Join-Path $InstallDir "collect-windows.ps1")
Copy-Item -Force (Join-Path $agentDir "run-hidden.vbs") (Join-Path $InstallDir "run-hidden.vbs")

$vbsPath = Join-Path $InstallDir "run-hidden.vbs"
$vbs = Get-Content $vbsPath -Raw
$vbs = $vbs.Replace('__INSTALL_DIR__', $InstallDir)
Set-Content -Path $vbsPath -Value $vbs -Encoding ASCII

@(
    '$ErrorActionPreference = "SilentlyContinue"'
    '$ProgressPreference = "SilentlyContinue"'
    "`$env:MONITOR_URL='$MonitorUrl'"
    "`$env:MONITOR_TOKEN='$MonitorToken'"
    "`$env:MONITOR_SERVER_KEY='$ServerKey'"
    "& `"$InstallDir\collect-windows.ps1`""
) -join "`r`n" | Set-Content -Path (Join-Path $InstallDir "run.ps1") -Encoding UTF8

$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\wscript.exe" -Argument "//B //Nologo `"$vbsPath`""
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration ([TimeSpan]::MaxValue)
$settings = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 2)
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Installed $TaskName -> $InstallDir (wscript hidden launcher)"
