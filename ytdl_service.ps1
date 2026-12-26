<#
  ytdl-server service control (Windows Task Scheduler).
  Usage (from C:\Projects\ytdl-server):
    .\ytdl_service.ps1 install     # once, as Administrator: deps, Deno, task, firewall, start
    .\ytdl_service.ps1 status      # task, process, /health, URLs
    .\ytdl_service.ps1 start | stop | restart
    .\ytdl_service.ps1 log         # follow ytdl.log (Ctrl+C to exit)
    .\ytdl_service.ps1 update      # stop, update yt-dlp, start
    .\ytdl_service.ps1 firewall    # (re)create firewall rule, as Administrator
    .\ytdl_service.ps1 uninstall   # remove task and firewall rule, as Administrator
#>
param([Parameter(Position = 0)][string]$Command = 'status')

$ErrorActionPreference = 'Stop'
$Base     = $PSScriptRoot
$Script   = Join-Path $Base 'ytdl_server.py'
$EnvFile  = Join-Path $Base 'ytdl.env'
$LogFile  = Join-Path $Base 'ytdl.log'
$TaskName = 'YtdlServer'
$RuleName = 'ytdl-server'

function Get-EnvValue($key, $default) {
    if (Test-Path $EnvFile) {
        foreach ($line in Get-Content $EnvFile -Encoding UTF8) {
            if ($line -match "^\s*$key\s*=\s*(.*)$") { $v = $Matches[1].Trim().Trim('"'); if ($v) { return $v } }
        }
    }
    return $default
}

function Set-EnvValue($key, $value) {
    $lines = @(Get-Content $EnvFile -Encoding UTF8)
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^\s*$key\s*=") { $lines[$i] = "$key=$value"; $found = $true }
    }
    if (-not $found) { $lines += "$key=$value" }
    Set-Content -Path $EnvFile -Value $lines -Encoding UTF8
}

$Port = [int](Get-EnvValue 'PORT' '9100')

function Assert-Admin {
    $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run PowerShell as Administrator for '$Command'."
    }
}

function Update-SessionPath {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Get-Python {
    $exe = (& python -c "import sys; print(sys.executable)" 2>$null)
    if (-not $exe -or -not (Test-Path $exe)) { throw 'python not found in PATH' }
    return $exe.Trim()
}

function Get-ServerProcesses {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like '*ytdl_server.py*' }
}

function Wait-Health([int]$seconds = 90) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        try { return Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3 } catch { Start-Sleep 2 }
    }
    return $null
}

function Show-Urls {
    Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } |
        ForEach-Object { Write-Host "  http://$($_.IPAddress):$Port/" }
}

function Install-Firewall {
    Assert-Admin
    Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Protocol TCP -LocalPort $Port `
        -RemoteAddress LocalSubnet, '100.64.0.0/10' -Action Allow -Profile Any | Out-Null
    Write-Host "Firewall: TCP $Port allowed from local subnet and Tailscale (100.64.0.0/10)."
}

function Start-Server {
    if (Get-ServerProcesses) { Write-Host 'Already running.'; return }
    Start-ScheduledTask -TaskName $TaskName
    Write-Host 'Starting (yt-dlp update on start may take ~30 s)...'
    $h = Wait-Health 120
    if ($h) { Write-Host "OK: yt-dlp $($h.yt_dlp), deno=$($h.deno), ffmpeg=$($h.ffmpeg)"; Show-Urls }
    else { Write-Host "No answer from /health. See: .\ytdl_service.ps1 log" }
}

function Test-TaskRunning {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    return [bool]($task -and $task.State -eq 'Running')
}

function Stop-Server {
    Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    Get-ServerProcesses | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    # A killed process stays in the list for some seconds; a start in that time would say "Already running" and do nothing.
    # The task can count as running a little longer than its process, and Windows ignores a start in that time.
    $end = (Get-Date).AddSeconds(30)
    while ((Get-ServerProcesses) -or (Test-TaskRunning)) {
        if ((Get-Date) -gt $end) { throw "The server does not end. Processes left: $(@(Get-ServerProcesses).Count). Task still running: $(Test-TaskRunning)." }
        Start-Sleep -Milliseconds 500
    }
    Write-Host 'Stopped.'
}

switch ($Command.ToLower()) {

    'install' {
        Assert-Admin
        Update-SessionPath
        if (-not (Test-Path $EnvFile)) {
            Copy-Item (Join-Path $Base 'ytdl.env.example') $EnvFile
            Write-Host 'Created ytdl.env from ytdl.env.example'
        }
        $py = Get-Python
        Write-Host "Python: $py"

        Write-Host 'Installing Python packages...'
        & $py -m pip install -U --disable-pip-version-check 'yt-dlp[default]' fastapi 'uvicorn[standard]'
        if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

        $deno = Get-Command deno -ErrorAction SilentlyContinue
        if (-not $deno) {
            Write-Host 'Deno not found - installing via winget (needed for YouTube)...'
            winget install --id DenoLand.Deno -e --accept-source-agreements --accept-package-agreements
            Update-SessionPath
            $deno = Get-Command deno -ErrorAction SilentlyContinue
        }
        if ($deno) { Set-EnvValue 'DENO_PATH' $deno.Source; Write-Host "Deno: $($deno.Source)" }
        else { Write-Warning 'Deno still not found. Install it manually: https://deno.com - YouTube may fail without it.' }

        $ff = Get-Command ffmpeg -ErrorAction SilentlyContinue
        if ($ff) { Set-EnvValue 'FFMPEG_PATH' $ff.Source; Write-Host "ffmpeg: $($ff.Source)" }
        else { Write-Warning 'ffmpeg not found in PATH - merging video+audio and MP3 will fail.' }

        $dl = Get-EnvValue 'DOWNLOAD_DIR' 'D:\Storage\Ytdl'
        $fb = Get-EnvValue 'FALLBACK_DIR' (Join-Path $Base 'downloads')
        New-Item -ItemType Directory -Force -Path $fb | Out-Null
        try { New-Item -ItemType Directory -Force -Path $dl | Out-Null; Write-Host "Storage: $dl (fallback: $fb)" }
        catch { Write-Warning "Cannot create $dl - files will go to $fb until it is available." }

        $action   = New-ScheduledTaskAction -Execute $py -Argument "`"$Script`"" -WorkingDirectory $Base
        $trigger  = New-ScheduledTaskTrigger -AtStartup
        $trigger.Delay = 'PT1M'
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
            -Principal $principal -Force | Out-Null
        Write-Host "Task '$TaskName' registered (starts with Windows, no login needed)."

        Install-Firewall
        Start-Server
    }

    'start'    { Start-Server }
    'stop'     { Stop-Server }
    'restart'  { Stop-Server; Start-Server }
    'firewall' { Install-Firewall }

    'update' {
        Stop-Server
        $py = Get-Python
        & $py -m pip install -U --disable-pip-version-check 'yt-dlp[default]'
        Start-Server
    }

    'status' {
        $t = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($t) { Write-Host "Task: $($t.State)" } else { Write-Host 'Task: not installed (run install)' }
        $procs = Get-ServerProcesses
        if ($procs) { Write-Host "Process: PID $(($procs | ForEach-Object ProcessId) -join ', ')" } else { Write-Host 'Process: not running' }
        try {
            $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3
            Write-Host "Health: OK, yt-dlp $($h.yt_dlp), active downloads: $($h.active)"
            Write-Host "  deno=$($h.deno)  ffmpeg=$($h.ffmpeg)  cookies=$($h.cookies)"
            Write-Host "  storage now: $($h.storage_now)  (main: $($h.download_dir), fallback: $($h.fallback_dir))"
            Show-Urls
        } catch { Write-Host 'Health: no answer' }
    }

    'log' { Get-Content $LogFile -Tail 40 -Wait -Encoding UTF8 }

    'uninstall' {
        Assert-Admin
        try { Stop-Server } catch { Write-Warning $_ }  # the task and the rule must go in any case
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
        Write-Host 'Task and firewall rule removed. Files are kept.'
    }

    default { Write-Host 'Commands: install | status | start | stop | restart | log | update | firewall | uninstall' }
}
