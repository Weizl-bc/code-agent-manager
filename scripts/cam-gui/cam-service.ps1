# 服务操作模块 — 供 CamManager.ps1 点源引入, 不要单独运行.
# 语义对齐 start.cmd / stop.cmd: 按端口守护与清理, 绝不按进程名杀 (避免误杀编辑器).

$script:CamRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$script:CamFrontendPort = 8010  # vite strictPort, 与前端配置一致
$script:CamFrpDir = Join-Path $PSScriptRoot 'frp'
$script:CamFrpcExe = Join-Path $script:CamFrpDir 'frpc.exe'
$script:CamFrpcConfig = Join-Path $script:CamFrpDir 'frpc.toml'
$script:CamPublicUrl = if ($env:CAM_PUBLIC_URL) { $env:CAM_PUBLIC_URL } else { 'http://127.0.0.1:8010/' }

function Get-CamBackendPort {
    if ($env:CAM_PORT) { [int]$env:CAM_PORT } else { 8000 }
}

function Get-CamLogDir { Join-Path $script:CamRoot 'logs\gui' }

function Test-CamPortListening([int]$Port) {
    # Get-NetTCPConnection 在请求频繁时会明显拖慢 UI 线程; IPGlobalProperties 快一个量级
    try {
        foreach ($ep in [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()) {
            if ($ep.Port -eq $Port) { return $true }
        }
        return $false
    } catch {
        return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
    }
}

# 杀掉监听某端口的进程; taskkill 处理子进程树, wrapper (cmd/npm) 随之退出
function Stop-CamPortListeners([int]$Port) {
    $pids = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($p in @($pids)) {
        if ($p) { taskkill /F /T /PID $p 2>$null | Out-Null }
    }
    @($pids).Count
}

function Get-CamGuardedPorts {
    # 当前守护端口 = 后端 + 前端, 再并上 .dev-ports.txt 里上次遗留的记录
    $ports = @((Get-CamBackendPort), $script:CamFrontendPort)
    $portFile = Join-Path $script:CamRoot '.dev-ports.txt'
    if (Test-Path $portFile) {
        Get-Content $portFile | Where-Object { $_ -match '^\d+$' } | ForEach-Object { $ports += [int]$_ }
    }
    $ports | Select-Object -Unique
}

function Start-CamServices {
    $bePort = Get-CamBackendPort
    $be = Join-Path $script:CamRoot 'backend'
    $front = Join-Path $script:CamRoot 'frontend'
    $py = Join-Path $be '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { throw "backend venv 不存在: $py`n请先在 backend/ 里创建: py -m venv .venv && .venv\Scripts\pip install -e ." }

    # 1) 释放上次强杀遗留的占用 (与 start.cmd 第 1 步一致)
    Get-CamGuardedPorts | ForEach-Object { Stop-CamPortListeners $_ } | Out-Null

    # 2) 先记录守护端口再启动, 保证被强杀后 stop.cmd / 下次启动仍能按记录清理
    Set-Content -Path (Join-Path $script:CamRoot '.dev-ports.txt') -Value @($bePort, $script:CamFrontendPort)

    $logDir = Get-CamLogDir
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $beHost = if ($env:CAM_HOST) { $env:CAM_HOST } else { '0.0.0.0' }
    $env:CAM_BACKEND_URL = "http://127.0.0.1:$bePort"  # 子进程继承, vite proxy 用它
    # 重定向后 Python 默认按控制台码页 (GBK) 编码, 中文日志会变 ???; 强制 UTF-8
    $env:PYTHONIOENCODING = 'utf-8'

    $beOut = Join-Path $logDir 'backend.out.log'
    $beErr = Join-Path $logDir 'backend.err.log'
    $feOut = Join-Path $logDir 'frontend.out.log'
    $feErr = Join-Path $logDir 'frontend.err.log'
    Remove-Item $beOut, $beErr, $feOut, $feErr -ErrorAction SilentlyContinue

    Start-Process -FilePath $py `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', $beHost, '--port', $bePort) `
        -WorkingDirectory $be -WindowStyle Hidden `
        -RedirectStandardOutput $beOut -RedirectStandardError $beErr

    # 缺 node_modules 先装再 dev, 与 start.cmd 一致; 组合命令交 cmd 解析,
    # 不能直接塞给 Start-Process (含 & 的参数会被 cmd 引号规则吃掉)
    $frontCmd = Join-Path $PSScriptRoot 'run-frontend.cmd'
    Start-Process -FilePath 'cmd.exe' `
        -ArgumentList @('/c', "`"$frontCmd`"") `
        -WorkingDirectory $front -WindowStyle Hidden `
        -RedirectStandardOutput $feOut -RedirectStandardError $feErr

    @{
        BackendPort    = $bePort
        FrontendPort   = $script:CamFrontendPort
        LogFiles       = @(
            @{ Tag = 'backend';  Files = @($beOut, $beErr) }
            @{ Tag = 'frontend'; Files = @($feOut, $feErr) }
        )
    }
}

function Stop-CamServices {
    $killed = 0
    Get-CamGuardedPorts | ForEach-Object { $killed += Stop-CamPortListeners $_ }
    Remove-Item (Join-Path $script:CamRoot '.dev-ports.txt') -ErrorAction SilentlyContinue
    $killed
}

# ---------------- frp 隧道 ----------------

# frp 没有 8010 转发规则时补一条; 返回是否补过
function Ensure-CamFrpProxy {
    if (-not (Test-Path $script:CamFrpcConfig)) {
        throw "frpc 配置不存在: $($script:CamFrpcConfig)"
    }
    $text = Get-Content $script:CamFrpcConfig -Raw
    if ($text -match '(?m)^\s*remotePort\s*=\s*8010\s*$') { return $false }
    $block = @(
        ''
        '[[proxies]]'
        'name = "cam-frontend"'
        'type = "tcp"'
        'localIP = "127.0.0.1"'
        "localPort = $($script:CamFrontendPort)"
        'remotePort = 8010'
    ) -join "`r`n"
    Add-Content -Path $script:CamFrpcConfig -Value $block -Encoding ASCII
    $true
}

function Get-CamFrpcProcesses {
    Get-CimInstance Win32_Process -Filter "Name='frpc.exe'" -ErrorAction SilentlyContinue
}

function Test-CamFrpRunning { [bool](Get-Process -Name 'frpc' -ErrorAction SilentlyContinue) }

function Start-CamFrp {
    $ruleAdded = Ensure-CamFrpProxy
    if (Test-CamFrpRunning) {
        return @{ Started = $false; RuleAdded = $ruleAdded }
    }
    if (-not (Test-Path $script:CamFrpcExe)) {
        throw "frpc.exe 不存在: $($script:CamFrpcExe)"
    }
    $logDir = Get-CamLogDir
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $out = Join-Path $logDir 'frpc.out.log'
    $err = Join-Path $logDir 'frpc.err.log'
    Remove-Item $out, $err -ErrorAction SilentlyContinue
    Start-Process -FilePath $script:CamFrpcExe `
        -ArgumentList @('-c', "`"$($script:CamFrpcConfig)`"") `
        -WorkingDirectory $script:CamFrpDir -WindowStyle Hidden `
        -RedirectStandardOutput $out -RedirectStandardError $err
    @{ Started = $true; RuleAdded = $ruleAdded }
}

# 只停用本配置启动的 frpc, 不误杀用于其他隧道的 frpc
function Stop-CamFrp {
    $procs = Get-CamFrpcProcesses | Where-Object {
        $_.CommandLine -and $_.CommandLine.Contains($script:CamFrpcConfig)
    }
    foreach ($p in @($procs)) { taskkill /F /PID $p.ProcessId 2>$null | Out-Null }
    @($procs).Count
}

function Get-CamAllLogSpec {
    $logDir = Get-CamLogDir
    @(
        @{ Tag = 'backend';  Files = @((Join-Path $logDir 'backend.out.log'), (Join-Path $logDir 'backend.err.log')) }
        @{ Tag = 'frontend'; Files = @((Join-Path $logDir 'frontend.out.log'), (Join-Path $logDir 'frontend.err.log')) }
        @{ Tag = 'frp';      Files = @((Join-Path $logDir 'frpc.out.log'), (Join-Path $logDir 'frpc.err.log')) }
    )
}

# 增量读取日志: 返回 @(新偏移量, 新增文本, 跳过字节数); 文件被截断重建时自动从头读.
# 单次最多读 MaxBytes: 积压过多时只取文件尾部并跳过旧内容, 保证 UI 线程不被大日志卡死.
function Read-CamLogDelta([string]$Path, [long]$Offset, [int]$MaxBytes = 16384) {
    if (-not (Test-Path $Path)) { return @([long]$Offset, '', [long]0) }
    $fs = $null
    try {
        $fs = [System.IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite')
        if ($fs.Length -lt $Offset) { $Offset = 0 }
        $pending = $fs.Length - $Offset
        if ($pending -le 0) { return @([long]$Offset, '', [long]0) }

        $skipped = [long]0
        if ($pending -gt $MaxBytes) {
            $skipped = $pending - $MaxBytes
            $Offset = $fs.Length - $MaxBytes
        }

        $fs.Seek($Offset, 'Begin') | Out-Null
        $len = [int]($fs.Length - $Offset)
        if ($len -le 0) { return @([long]$fs.Length, '', [long]0) }
        $buf = New-Object byte[] $len
        $read = 0
        while ($read -lt $len) {
            $n = $fs.Read($buf, $read, $len - $read)
            if ($n -le 0) { break }
            $read += $n
        }
        $text = [System.Text.Encoding]::UTF8.GetString($buf, 0, $read)
        if ($skipped -gt 0) {
            # 从文件中间起读, 丢掉第一个不完整行
            $nl = $text.IndexOf("`n")
            $text = if ($nl -ge 0) { $text.Substring($nl + 1) } else { '' }
        }
        return @([long]($Offset + $read), $text, $skipped)
    } finally {
        if ($fs) { $fs.Dispose() }
    }
}
