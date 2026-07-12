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

$payload = @{
    server_key = $serverKey
    disks      = $disks
    pools      = $pools
    services   = $services
    containers = @()
    gpu        = $gpu
    network    = $network
    logs       = $logs
    system     = $system
    storage_summary = @{
        pool_count  = $pools.Count
        disk_count  = $disks.Count
        total_bytes = ($pools | Measure-Object -Property total_bytes -Sum).Sum
        used_bytes  = ($pools | Measure-Object -Property used_bytes -Sum).Sum
    }
} | ConvertTo-Json -Depth 6

$headers = @{ Authorization = "Bearer $token"; "Content-Type" = "application/json" }
Invoke-RestMethod -Uri $url -Method Post -Body $payload -Headers $headers -TimeoutSec 20 | Out-Null
