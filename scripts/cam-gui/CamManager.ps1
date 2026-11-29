# Code Agent Manager 桌面启动器 (WinForms)
# 管理 start.cmd / stop.cmd 对应的后端 (uvicorn) 与前端 (vite) 的启动、停止与日志查看.
# 由桌面快捷方式双击运行, 不要直接在终端里长期占用地使用.

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
. (Join-Path $PSScriptRoot 'cam-service.ps1')

[System.Windows.Forms.Application]::EnableVisualStyles()

$bePort = Get-CamBackendPort
$fePort = $script:CamFrontendPort
$publicUrl = $script:CamPublicUrl
$script:logSpec = Get-CamAllLogSpec  # backend / frontend / frp 三组日志
$script:offsets = @{}           # 文件路径 -> 已读偏移

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Code Agent Manager'
$form.Size = New-Object System.Drawing.Size(880, 560)
$form.MinimumSize = $form.Size
$form.StartPosition = 'CenterScreen'
$form.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 9)

function New-StatusLabel([string]$text, [int]$x, [int]$y) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $text; $l.AutoSize = $true; $l.Location = New-Object System.Drawing.Point($x, $y)
    $l.Font = New-Object System.Drawing.Font('Microsoft YaHei UI', 10)
    $form.Controls.Add($l); $l
}
$lblBackend = New-StatusLabel 'Backend' 18 16
$lblFrontend = New-StatusLabel 'Frontend' 18 46
$lblFrp = New-StatusLabel 'FRP' 18 76

function New-Button([string]$text, [int]$x, [int]$y, [int]$w) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text; $b.Location = New-Object System.Drawing.Point($x, $y)
    $b.Size = New-Object System.Drawing.Size($w, 30)
    $form.Controls.Add($b); $b
}
$btnStart = New-Button '启动' 420 12 90
$btnStop = New-Button '停止' 520 12 90
$btnRestart = New-Button '重启' 420 50 90
$btnFront = New-Button '打开前端' 620 12 100
$btnPublic = New-Button '打开公网' 730 12 100
$btnDocs = New-Button '后端文档' 620 50 100
$btnClear = New-Button '清空日志' 730 50 100

$txtLog = New-Object System.Windows.Forms.TextBox
$txtLog.Multiline = $true; $txtLog.ReadOnly = $true; $txtLog.ScrollBars = 'Vertical'
$txtLog.Font = New-Object System.Drawing.Font('Consolas', 9)
$txtLog.BackColor = [System.Drawing.Color]::White
$txtLog.MaxLength = 0  # 不设 WinForms 的 32767 字符输入上限
$txtLog.Location = New-Object System.Drawing.Point(16, 112)
$txtLog.Size = New-Object System.Drawing.Size(836, 372)
$txtLog.Anchor = 'Top,Left,Right,Bottom'
$form.Controls.Add($txtLog)

$lblHint = New-Object System.Windows.Forms.Label
$lblHint.Text = ''
$lblHint.ForeColor = [System.Drawing.Color]::DimGray
$lblHint.Location = New-Object System.Drawing.Point(16, 492)
$lblHint.Size = New-Object System.Drawing.Size(836, 22)
$lblHint.Anchor = 'Left,Right,Bottom'
$form.Controls.Add($lblHint)

# TextBox.Text 的整块读写很贵: 只在超过硬上限时裁一次，别每轮询都重设全文
$script:logMaxChars = 200000
$script:logTrimToChars = 100000
# 单次轮询最多追加的字符数; 每个文件另由 Read-CamLogDelta 的 16KB 上限兜底
$script:logTickBudget = 49152

function Append-Log([string]$text) {
    if (-not $text) { return }
    $txtLog.AppendText($text)
    if ($txtLog.TextLength -gt $script:logMaxChars) {
        $keep = $txtLog.Text.Substring($txtLog.TextLength - $script:logTrimToChars)
        $txtLog.Text = $keep
        $txtLog.SelectionStart = $txtLog.TextLength
        $txtLog.ScrollToCaret()
    }
}

function Update-Status {
    $beUp = Test-CamPortListening $bePort
    $feUp = Test-CamPortListening $fePort
    $frpUp = Test-CamFrpRunning
    $lblBackend.Text = "Backend  http://127.0.0.1:$bePort   $(if ($beUp) {'● 运行中'} else {'○ 已停止'})"
    $lblBackend.ForeColor = if ($beUp) { [System.Drawing.Color]::ForestGreen } else { [System.Drawing.Color]::Gray }
    $lblFrontend.Text = "Frontend http://127.0.0.1:$fePort   $(if ($feUp) {'● 运行中'} else {'○ 已停止'})"
    $lblFrontend.ForeColor = if ($feUp) { [System.Drawing.Color]::ForestGreen } else { [System.Drawing.Color]::Gray }
    $lblFrp.Text = "FRP      $publicUrl   $(if ($frpUp) {'● 隧道运行中'} else {'○ 已停止'})"
    $lblFrp.ForeColor = if ($frpUp) { [System.Drawing.Color]::ForestGreen } else { [System.Drawing.Color]::Gray }
    $btnStart.Enabled = -not ($beUp -and $feUp)
    $btnStop.Enabled = $beUp -or $feUp -or $frpUp
}

function Poll-Logs {
    if (-not $script:logSpec) { return }
    $sb = New-Object System.Text.StringBuilder
    foreach ($group in $script:logSpec) {
        foreach ($file in $group.Files) {
            if ($sb.Length -ge $script:logTickBudget) { break }
            if (-not $script:offsets.ContainsKey($file)) { $script:offsets[$file] = 0 }
            $delta = Read-CamLogDelta $file ([long]$script:offsets[$file])
            $script:offsets[$file] = $delta[0]
            if (-not $delta[1] -and $delta[2] -le 0) { continue }
            $tag = $group.Tag
            if ($file -like '*err*') { $tag = "${tag}:err" }
            if ($delta[2] -gt 0) {
                [void]$sb.Append("[$tag] (积压 $($delta[2]) 字节, 已跳到日志尾部)").AppendLine()
            }
            # 不走管道: 单行拼接在 UI 线程定时器里开销明显
            foreach ($line in ($delta[1] -split "`r?`n")) {
                if ($line) { [void]$sb.Append('[').Append($tag).Append('] ').AppendLine($line) }
            }
        }
        if ($sb.Length -ge $script:logTickBudget) { break }
    }
    if ($sb.Length -gt 0) { Append-Log $sb.ToString() }
}

$btnStart.Add_Click({
    try {
        Start-CamServices | Out-Null
        $frp = Start-CamFrp
        Append-Log "`n===== 已发起启动 (backend:$bePort / frontend:$fePort / frp) ====="
        if ($frp.RuleAdded) { Append-Log '[frp] 配置缺少 8010 转发规则, 已自动补充 cam-frontend' }
        $lblHint.Text = "服务启动中, 首次运行需要 npm install 会慢一些..."
    } catch {
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '启动失败', 'OK', 'Error')
    }
})

$btnStop.Add_Click({
    try {
        $k = Stop-CamServices
        $f = Stop-CamFrp
        $lblHint.Text = "已释放端口 (结束 $k 个监听进程), 已停止 $f 个 frpc 进程。"
    } catch {
        $lblHint.Text = "停止时出错: $($_.Exception.Message)"
    }
    Update-Status
})

$btnRestart.Add_Click({
    $btnRestart.Enabled = $false
    try {
        Append-Log "`n===== 重启中: 停止前后端与 frp... ====="
        Stop-CamServices | Out-Null
        Stop-CamFrp | Out-Null
        $script:offsets = @{}
        Start-CamServices | Out-Null
        $frp = Start-CamFrp
        if ($frp.RuleAdded) { Append-Log '[frp] 配置缺少 8010 转发规则, 已自动补充 cam-frontend' }
        Append-Log "===== 已重新发起启动 (backend:$bePort / frontend:$fePort / frp) ====="
        $lblHint.Text = "已重启前后端与 frp。"
    } catch {
        Append-Log "[重启失败] $($_.Exception.Message)"
        [System.Windows.Forms.MessageBox]::Show($_.Exception.Message, '重启失败', 'OK', 'Error')
    } finally {
        $btnRestart.Enabled = $true
        Update-Status
    }
})

$btnFront.Add_Click({ if (Test-CamPortListening $fePort) { Start-Process "http://127.0.0.1:$fePort" } })
$btnPublic.Add_Click({ Start-Process $publicUrl })
$btnDocs.Add_Click({ if (Test-CamPortListening $bePort) { Start-Process "http://127.0.0.1:$bePort/docs" } })
$btnClear.Add_Click({ $txtLog.Clear() })

$tStatus = New-Object System.Windows.Forms.Timer; $tStatus.Interval = 3000
$tStatus.Add_Tick({ Update-Status })
$tLog = New-Object System.Windows.Forms.Timer; $tLog.Interval = 1000
$tLog.Add_Tick({ Poll-Logs })

# 打开窗口即确保 frp 客户端在运行 (缺转发规则会先补), 服务本身仍由按钮控制
$form.Add_Shown({
    try {
        $frp = Start-CamFrp
        if ($frp.RuleAdded) { Append-Log '[frp] 配置缺少 8010 转发规则, 已自动补充 cam-frontend' }
        if ($frp.Started) { Append-Log "[frp] 隧道已启动 -> $publicUrl" }
    } catch {
        Append-Log "[frp] 启动失败: $($_.Exception.Message)"
        $lblHint.Text = "frp 启动失败, 详见日志"
    }
    Update-Status
    $tStatus.Start(); $tLog.Start()
})

# 退出时若有东西在运行, 询问: 是=全部停止并退出 / 否=保持运行 / 取消=不退出
$form.Add_FormClosing({
    param($s, $e)
    $running = (Test-CamPortListening $bePort) -or (Test-CamPortListening $fePort) -or (Test-CamFrpRunning)
    if ($running) {
        $r = [System.Windows.Forms.MessageBox]::Show(
            '服务或 FRP 隧道还在运行。退出前是否全部停止?', 'Code Agent Manager',
            'YesNoCancel', 'Question')
        if ($r -eq 'Yes') { Stop-CamServices | Out-Null; Stop-CamFrp | Out-Null }
        elseif ($r -eq 'Cancel') { $e.Cancel = $true }
    }
})

[System.Windows.Forms.Application]::Run($form)
