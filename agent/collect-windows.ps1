# Push disk/pool/network/GPU/log details to the monitor dashboard (Windows).
$ErrorActionPreference = "SilentlyContinue"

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

$gpu = $null
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) {
    $line = & nvidia-smi --query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>$null | Select-Object -First 1
    if ($line) {
        $parts = $line -split ",\s*"
        $gpu = @{
            name      = $parts[0]
            temp      = [int]$parts[1]
            util_pct  = [int]$parts[2]
            mem_used  = "$($parts[3]) MiB"
            mem_total = "$($parts[4]) MiB"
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
            $logs += @{
                source = $_.ProviderName
                line   = ("[{0}] {1}" -f $_.TimeCreated.ToString("yyyy-MM-dd HH:mm"), $_.Message).Substring(0, [Math]::Min(240, ("[{0}] {1}" -f $_.TimeCreated.ToString("yyyy-MM-dd HH:mm"), $_.Message).Length))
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
    try {
        $pinfo = New-Object System.Diagnostics.ProcessStartInfo
        $pinfo.FileName = $cmd.Source
        $pinfo.Arguments = ($argList -join ' ')
        $pinfo.RedirectStandardOutput = $true
        $pinfo.RedirectStandardError = $true
        $pinfo.UseShellExecute = $false
        $pinfo.CreateNoWindow = $true
        $p = New-Object System.Diagnostics.Process
        $p.StartInfo = $pinfo
        [void]$p.Start()
        if (-not $p.WaitForExit(8000)) {
            try { $p.Kill() } catch {}
            return $null
        }
        $out = $p.StandardOutput.ReadToEnd() + "`n" + $p.StandardError.ReadToEnd()
    } catch { return $null }
    if (-not $out) { return $null }
    $m = [regex]::Match($out, '(\d+\.\d+(?:\.\d+)?(?:[-+][\w.]+)?)')
    if (-not $m.Success) { return $null }
    return @{
        id      = $id
        name    = $id
        version = $m.Groups[1].Value
        manager = $manager
        path    = $cmd.Source
    }
}

$runtimes = @()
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

# Claim and execute pending actions (short timeout; skip winget interactive hangs)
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
                    Start-Process shutdown -ArgumentList '/r','/t','60','/c','monitor-dashboard reboot' -WindowStyle Hidden
                    $result = 'reboot scheduled in 60s'
                }
                'shutdown' {
                    Start-Process shutdown -ArgumentList '/s','/t','60','/c','monitor-dashboard shutdown' -WindowStyle Hidden
                    $result = 'shutdown scheduled in 60s'
                }
                'system_update' {
                    $result = 'queued winget upgrade --all (run manually if needed)'
                    Start-Process winget -ArgumentList 'upgrade','--all','--accept-package-agreements','--accept-source-agreements' -WindowStyle Hidden
                }
                'runtime_update' {
                    $map = @{
                        python = @('winget','upgrade','--id','Python.Python.3.12','--accept-package-agreements','--accept-source-agreements')
                        node   = @('winget','upgrade','--id','OpenJS.NodeJS.LTS','--accept-package-agreements','--accept-source-agreements')
                        git    = @('winget','upgrade','--id','Git.Git','--accept-package-agreements','--accept-source-agreements')
                        docker = @('winget','upgrade','--id','Docker.DockerDesktop','--accept-package-agreements','--accept-source-agreements')
                        go     = @('winget','upgrade','--id','GoLang.Go','--accept-package-agreements','--accept-source-agreements')
                        rust   = @('rustup','update','stable')
                        npm    = @('npm','install','-g','npm@latest')
                    }
                    $cmd = $map[$act.target]
                    if (-not $cmd) { throw "no recipe for $($act.target)" }
                    Start-Process $cmd[0] -ArgumentList $cmd[1..($cmd.Length-1)] -WindowStyle Hidden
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
