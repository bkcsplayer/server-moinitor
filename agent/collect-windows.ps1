# Push disk/pool/network/GPU/log details to the monitor dashboard (Windows).
# Must not flash console windows — scheduled every minute in interactive session.
$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"

$url = $env:MONITOR_URL
$token = $env:MONITOR_TOKEN
$serverKey = $env:MONITOR_SERVER_KEY
if (-not $url -or -not $token -or -not $serverKey) {
    Write-Error "MONITOR_URL / MONITOR_TOKEN / MONITOR_SERVER_KEY required"
    exit 1
}

function Format-Size($bytes) {
    $b = [double]($bytes | ForEach-Object { $_ })
    if (-not $b -or $b -le 0) { return "0 B" }
    foreach ($pair in @(@("TB", 1TB), @("GB", 1GB), @("MB", 1MB))) {
        if ($b -ge $pair[1]) { return "{0:N1} {1}" -f ($b / $pair[1]), $pair[0] }
    }
    return "$([int]$b) B"
}

function Invoke-Silent([string]$FileName, [string]$Arguments = "", [int]$TimeoutMs = 8000) {
    if (-not $FileName -or -not (Test-Path -LiteralPath $FileName)) { return "" }
    try {
        $pinfo = New-Object System.Diagnostics.ProcessStartInfo
        if ($FileName -match '\.(cmd|bat)$') {
            $pinfo.FileName = "$env:SystemRoot\System32\cmd.exe"
            $quoted = '"' + $FileName + '"'
            $pinfo.Arguments = "/d /c $quoted $Arguments"
        } else {
            $pinfo.FileName = $FileName
            $pinfo.Arguments = $Arguments
        }
        $pinfo.RedirectStandardOutput = $true
        $pinfo.RedirectStandardError = $true
        $pinfo.UseShellExecute = $false
        $pinfo.CreateNoWindow = $true
        $pinfo.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
        $p = New-Object System.Diagnostics.Process
        $p.StartInfo = $pinfo
        [void]$p.Start()
        if (-not $p.WaitForExit($TimeoutMs)) {
            try { $p.Kill() } catch {}
            return ""
        }
        return ($p.StandardOutput.ReadToEnd() + "`n" + $p.StandardError.ReadToEnd())
    } catch {
        return ""
    }
}

function Start-SilentProcess([string]$File, [string[]]$ArgList) {
    $argStr = ($ArgList | ForEach-Object {
        if ($_ -match '\s') { '"' + $_ + '"' } else { $_ }
    }) -join ' '
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = $argStr
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()
}

# Physical disks only
$disks = @()
foreach ($d in Get-PhysicalDisk) {
    if (-not $d.Size -or $d.Size -le 0) { continue }
    $disks += @{
        device     = "Disk$($d.DeviceId)"
        model      = $d.FriendlyName
        size       = Format-Size $d.Size
        size_bytes = [int64]$d.Size
        used_pct   = $null
        temp       = $null
        media      = "$($d.MediaType)"
        health     = "$($d.HealthStatus)"
    }
}

# Volumes as storage pools (C:/D:/...)
$pools = @()
foreach ($v in Get-Volume | Where-Object { $_.DriveLetter -and $_.Size -and $_.Size -gt 1GB }) {
    $used = [int64]($v.Size - $v.SizeRemaining)
    $usedPct = if ($v.Size -gt 0) { [math]::Round(($used / $v.Size) * 100) } else { 0 }
    $pools += @{
        name        = "$($v.DriveLetter):"
        fstype      = "$($v.FileSystemType)"
        total_bytes = [int64]$v.Size
        used_bytes  = $used
        free_bytes  = [int64]$v.SizeRemaining
        used_pct    = $usedPct
        size        = Format-Size $v.Size
        used        = Format-Size $used
        free        = Format-Size $v.SizeRemaining
        label       = $v.FileSystemLabel
    }
}

$watch = @("nezha-agent", "Tailscale", "Docker Desktop Service", "ssh-agent", "Spooler")
$services = @()
foreach ($name in $watch) {
    $svc = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($svc) {
        $services += @{
            name   = $svc.Name
            active = ($svc.Status -eq "Running")
            state  = "$($svc.Status)".ToLower()
        }
    }
}

# nvidia-smi is a console app and may flash even with CreateNoWindow; cache ~2 min
$gpu = $null
$gpuCachePath = Join-Path $PSScriptRoot "gpu-cache.json"
$gpuFromCache = $false
if (Test-Path $gpuCachePath) {
    try {
        $gpuAge = (Get-Date) - (Get-Item $gpuCachePath).LastWriteTime
        if ($gpuAge.TotalMinutes -lt 2) {
            $cachedGpu = Get-Content $gpuCachePath -Raw | ConvertFrom-Json
            if ($cachedGpu) {
                $gpu = @{
                    name      = $cachedGpu.name
                    temp      = [int]$cachedGpu.temp
                    util_pct  = [int]$cachedGpu.util_pct
                    mem_used  = $cachedGpu.mem_used
                    mem_total = $cachedGpu.mem_total
                }
                $gpuFromCache = $true
            }
        }
    } catch { $gpuFromCache = $false }
}
if (-not $gpuFromCache) {
    $smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($smi) {
        $line = Invoke-Silent $smi.Source "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits" 5000
        $line = ($line -split "`r?`n" | Where-Object { $_.Trim() } | Select-Object -First 1)
        if ($line) {
            $parts = $line -split ",\s*"
            if ($parts.Count -ge 5) {
                $gpu = @{
                    name      = $parts[0]
                    temp      = [int]$parts[1]
                    util_pct  = [int]$parts[2]
                    mem_used  = "$($parts[3]) MiB"
                    mem_total = "$($parts[4]) MiB"
                }
                try {
                    ($gpu | ConvertTo-Json -Depth 3) | Set-Content -Path $gpuCachePath -Encoding UTF8
                } catch {}
            }
        }
    }
}

# Network adapters
$network = @()
foreach ($a in Get-NetAdapter | Where-Object { $_.Status -eq "Up" -and $_.Virtual -eq $false }) {
    $stats = Get-NetAdapterStatistics -Name $a.Name -ErrorAction SilentlyContinue
    $network += @{
        name     = $a.Name
        link     = "$($a.LinkSpeed)"
        mac      = $a.MacAddress
        rx_bytes = [int64]$stats.ReceivedBytes
        tx_bytes = [int64]$stats.SentBytes
        rx       = Format-Size $stats.ReceivedBytes
        tx       = Format-Size $stats.SentBytes
    }
}

# Recent warning/error events
$logs = @()
try {
    Get-WinEvent -FilterHashtable @{ LogName = "System"; Level = 2, 3 } -MaxEvents 20 -ErrorAction SilentlyContinue |
        ForEach-Object {
            $msg = ("[{0}] {1}" -f $_.TimeCreated.ToString("yyyy-MM-dd HH:mm"), $_.Message)
            $logs += @{
                source = $_.ProviderName
                line   = $msg.Substring(0, [Math]::Min(240, $msg.Length))
            }
        }
} catch {}

$cs = Get-CimInstance Win32_ComputerSystem
$os = Get-CimInstance Win32_OperatingSystem
$system = @{
    hostname       = $env:COMPUTERNAME
    os             = $os.Caption
    kernel         = $os.Version
    cpus           = [int]$cs.NumberOfLogicalProcessors
    mem_total      = [int64]$os.TotalVisibleMemorySize * 1024
    mem_available  = [int64]$os.FreePhysicalMemory * 1024
    ips            = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } | Select-Object -ExpandProperty IPAddress -First 6)
    collected_at   = [int][double]::Parse((Get-Date -UFormat %s))
}

function Get-ToolVersion($id, $command, $argList, $manager) {
    $cmd = Get-Command $command -ErrorAction SilentlyContinue
    if (-not $cmd) { return $null }
    $exe = $cmd.Source
    if (-not $exe) { return $null }
    $out = Invoke-Silent $exe ($argList -join ' ') 6000
    if (-not $out) { return $null }
    $m = [regex]::Match($out, '(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)')
    if (-not $m.Success) { return $null }
    return @{
        id      = $id
        name    = $id
        version = $m.Groups[1].Value
        manager = $manager
        path    = $exe
    }
}

# Cache runtimes 30 minutes so we do not spawn console tools every minute
$cachePath = Join-Path $PSScriptRoot "runtimes-cache.json"
$runtimes = @()
$useCache = $false
if (Test-Path $cachePath) {
    try {
        $age = (Get-Date) - (Get-Item $cachePath).LastWriteTime
        if ($age.TotalMinutes -lt 30) {
            $cached = Get-Content $cachePath -Raw | ConvertFrom-Json
            if ($cached) {
                $runtimes = @($cached | ForEach-Object {
                    @{
                        id = $_.id; name = $_.name; version = $_.version
                        manager = $_.manager; path = $_.path
                    }
                })
                $useCache = $true
            }
        }
    } catch { $useCache = $false }
}

if (-not $useCache) {
    $probes = @(
        @{ id='python'; cmd='python'; args=@('--version'); mgr='winget' },
        @{ id='node'; cmd='node'; args=@('--version'); mgr='winget' },
        @{ id='npm'; cmd='npm'; args=@('--version'); mgr='npm' },
        @{ id='pnpm'; cmd='pnpm'; args=@('--version'); mgr='npm' },
        @{ id='yarn'; cmd='yarn'; args=@('--version'); mgr='npm' },
        @{ id='docker'; cmd='docker'; args=@('--version'); mgr='winget' },
        @{ id='go'; cmd='go'; args=@('version'); mgr='winget' },
        @{ id='rust'; cmd='rustc'; args=@('--version'); mgr='rustup' },
        @{ id='java'; cmd='java'; args=@('-version'); mgr='winget' },
        @{ id='git'; cmd='git'; args=@('--version'); mgr='winget' },
        @{ id='dotnet'; cmd='dotnet'; args=@('--version'); mgr='winget' },
        @{ id='cuda'; cmd='nvcc'; args=@('--version'); mgr='cuda' },
        @{ id='cmake'; cmd='cmake'; args=@('--version'); mgr='winget' },
        @{ id='uv'; cmd='uv'; args=@('--version'); mgr='pip' },
        @{ id='poetry'; cmd='poetry'; args=@('--version'); mgr='pip' }
    )
    foreach ($p in $probes) {
        $item = Get-ToolVersion $p.id $p.cmd $p.args $p.mgr
        if ($item) { $runtimes += $item }
    }
    try {
        ($runtimes | ConvertTo-Json -Depth 4) | Set-Content -Path $cachePath -Encoding UTF8
    } catch {}
}

$payloadObj = @{
    server_key = $serverKey
    disks      = $disks
    pools      = $pools
    services   = $services
    containers = @()
    gpu        = $gpu
    network    = $network
    logs       = $logs
    system     = $system
    runtimes   = $runtimes
    storage_summary = @{
        pool_count  = $pools.Count
        disk_count  = $disks.Count
        total_bytes = ($pools | Measure-Object -Property total_bytes -Sum).Sum
        used_bytes  = ($pools | Measure-Object -Property used_bytes -Sum).Sum
    }
    capabilities = @{
        reboot         = $true
        shutdown       = $true
        system_update  = $true
        runtime_update = $true
    }
}
$payload = $payloadObj | ConvertTo-Json -Depth 6

$headers = @{ Authorization = "Bearer $token"; "Content-Type" = "application/json" }
Invoke-RestMethod -Uri $url -Method Post -Body $payload -Headers $headers -TimeoutSec 30 | Out-Null

# Claim and execute pending actions
$base = $url -replace '/api/ingest$',''
try {
    $claimBody = @{ server_key = $serverKey } | ConvertTo-Json
    $claimed = Invoke-RestMethod -Uri "$base/api/actions/claim" -Method Post -Body $claimBody -Headers $headers -TimeoutSec 15
    foreach ($act in @($claimed.actions)) {
        $status = 'done'
        $result = ''
        try {
            switch ($act.action) {
                'reboot' {
                    Start-SilentProcess "$env:SystemRoot\System32\shutdown.exe" @('/r','/t','60','/c','monitor-dashboard reboot')
                    $result = 'reboot scheduled in 60s'
                }
                'shutdown' {
                    Start-SilentProcess "$env:SystemRoot\System32\shutdown.exe" @('/s','/t','60','/c','monitor-dashboard shutdown')
                    $result = 'shutdown scheduled in 60s'
                }
                'system_update' {
                    $winget = (Get-Command winget -ErrorAction SilentlyContinue).Source
                    if ($winget) {
                        Start-SilentProcess $winget @('upgrade','--all','--accept-package-agreements','--accept-source-agreements')
                        $result = 'started winget upgrade --all (background)'
                    } else {
                        throw 'winget not found'
                    }
                }
                'runtime_update' {
                    $map = @{
                        python = @{ file='winget'; args=@('upgrade','--id','Python.Python.3.12','--accept-package-agreements','--accept-source-agreements') }
                        node   = @{ file='winget'; args=@('upgrade','--id','OpenJS.NodeJS.LTS','--accept-package-agreements','--accept-source-agreements') }
                        git    = @{ file='winget'; args=@('upgrade','--id','Git.Git','--accept-package-agreements','--accept-source-agreements') }
                        docker = @{ file='winget'; args=@('upgrade','--id','Docker.DockerDesktop','--accept-package-agreements','--accept-source-agreements') }
                        go     = @{ file='winget'; args=@('upgrade','--id','GoLang.Go','--accept-package-agreements','--accept-source-agreements') }
                        rust   = @{ file='rustup'; args=@('update','stable') }
                        npm    = @{ file='npm'; args=@('install','-g','npm@latest') }
                    }
                    $recipe = $map[$act.target]
                    if (-not $recipe) { throw "no recipe for $($act.target)" }
                    $exe = (Get-Command $recipe.file -ErrorAction SilentlyContinue).Source
                    if (-not $exe) { throw "$($recipe.file) not found" }
                    Start-SilentProcess $exe $recipe.args
                    Remove-Item $cachePath -Force -ErrorAction SilentlyContinue
                    $result = "started update for $($act.target)"
                }
                default { throw "unknown action $($act.action)" }
            }
        } catch {
            $status = 'failed'
            $result = "$_"
        }
        $resBody = @{ status = $status; result = $result } | ConvertTo-Json
        Invoke-RestMethod -Uri "$base/api/actions/$($act.id)/result" -Method Post -Body $resBody -Headers $headers -TimeoutSec 15 | Out-Null
    }
} catch {
    # claim optional; ignore
}
