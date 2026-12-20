param([Parameter(Mandatory)][ValidateSet("start","stop")][string]$Action,[switch]$Lab)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = Split-Path $PSScriptRoot
Set-Location -LiteralPath $root
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$root\apps\business-api;$root"
$settings = Join-Path $root '.local\caseaxis.env'
$dc = @('compose','--env-file',$settings,'-f','compose.yaml','-p','caseaxis-poc')
$workerFile = Join-Path $root '.local\serve.pid'
$prefix = ''
$serveArgs = @('-m','scripts.serve')
if ($Lab) {
    $prefix = 'lab-'
    $serveArgs += '--lab'
    $workerFile = Join-Path $root '.local\lab-serve.pid'
}
$gate = $null

function Test-CaseAxisEngine {
    try {
        docker.exe info --format '{{.ServerVersion}}' *> $null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Test-CaseAxisWorker {
    if (!(Test-Path -LiteralPath $workerFile)) { return $false }
    $workerId = [IO.File]::ReadAllText($workerFile).Trim()
    return ($workerId -match '^\d+$' -and $null -ne (Get-Process -Id ([int]$workerId) -ErrorAction SilentlyContinue))
}

function Stop-CaseAxisWorker {
    if (Test-CaseAxisWorker) {
        if ($Lab) {
            [IO.File]::WriteAllText("$root\.local\lab-stop.request","stop")
        } else {
            & .\scripts\axis.ps1 stop
        }
        for ($i=0; $i -lt 80; $i++) {
            if (!(Test-CaseAxisWorker)) {return}
            Start-Sleep -Milliseconds 250
        }
        throw '工作台尚未停止，已保留数据服务。请稍后再试。'
    }
}

function Test-CaseAxisPage {
    try {
        $page = Invoke-WebRequest -UseBasicParsing -Uri "$base/login" -TimeoutSec 3
        if ($page.StatusCode -ne 200 -or $page.Content -notmatch 'CaseAxis') {return $false}
        $reply = Invoke-RestMethod -Uri "$base/api/v1/auth/bootstrap" -TimeoutSec 4
        return [bool]$reply.data.csrf_token
    } catch {return $false}
}

function Start-CaseAxisDesktop {
    if (!(Test-CaseAxisEngine)) {
        Write-Host '正在启动 Docker Desktop，首次启动可能需要一点时间。'
        docker.exe desktop start --timeout 120
        if ($LASTEXITCODE -ne 0 -or !(Test-CaseAxisEngine)) {
            throw 'Docker Desktop 未就绪。请打开 Docker Desktop，确认引擎正常后重试。'
        }
    }
    if (Test-CaseAxisWorker) {
        $healthy = docker.exe @dc ps --status running --format '{{.Health}}' | Where-Object { $_ -eq 'healthy' }
        if (@($healthy).Count -eq 3 -and (Test-CaseAxisPage)) {
            Write-Host '案轴已运行，正在打开工作台。'
            return
        }
        Stop-CaseAxisWorker
    }
    Write-Host '正在准备数据库、会话服务和文件存储…'
    if ($Lab) {
        & "$root\apps\business-api\.venv\Scripts\python.exe" -m scripts.ai_stack prepare --lab
        if ($LASTEXITCODE) {throw '未能准备联调库。请先启动基础数据服务。'}
    } else {
        & .\scripts\axis.ps1 up
        & .\scripts\axis.ps1 password lead
    }
    Write-Host '正在启动案轴…'
    $worker = Start-Process -FilePath "$root\apps\business-api\.venv\Scripts\python.exe" -ArgumentList $serveArgs -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput "$root\.local\${prefix}workbench.log" -RedirectStandardError "$root\.local\${prefix}workbench.err.log"
    for ($i=0; $i -lt 60; $i++) {
        if ($worker.HasExited) { break }
        if ((Test-CaseAxisWorker) -and (Test-CaseAxisPage)) { return }
        Start-Sleep -Milliseconds 500
    }
    Stop-CaseAxisWorker
    throw '网页或接口未能就绪。请检查端口、证书和 .local\workbench.err.log。'
}

try {
    if (!(Test-Path -LiteralPath $settings)) {throw '缺少本机配置，请按 README 完成首次安装。'}
    try {
        $gate = [IO.File]::Open("$root\.local\${prefix}desktop.lock",'OpenOrCreate','ReadWrite','None')
    } catch [IO.IOException] {
        throw '正在启动或停止案轴，请等待前一个窗口完成。'
    }
    if ($Action -eq 'stop') {
        Write-Host '正在停止案轴…'
        Stop-CaseAxisWorker
        if ($Lab) {
            & .\scripts\axis.ps1 ai-stop -Lab
        } elseif (Test-CaseAxisEngine) {
            if (Test-Path -LiteralPath "$root\.local\ai.env") {
                & .\scripts\axis.ps1 ai-stop
            }
            docker.exe @dc stop
            if ($LASTEXITCODE) {throw '未能停止案轴数据服务，请检查 Docker Desktop。'}
        }
        Write-Host '案轴已停止，数据已保留。'
    } else {
        $line = Get-Content -LiteralPath $settings | Where-Object { $_ -match '^WEB_PORT=' }
        if ($line -notmatch '^WEB_PORT=(\d{1,5})$') {throw '请检查 WEB_PORT 配置。'}
        $base = "https://127.0.0.1:$($Matches[1])"
        if ($Lab) { $base = "https://127.0.0.1:18187" }
        Start-CaseAxisDesktop
        if ($Lab -or (Test-Path -LiteralPath "$root\.local\ai.enabled")) {
            try {
                & .\scripts\axis.ps1 ai-start -Lab:$Lab
            } catch {
                Write-Warning '可选的智能处理暂未就绪。收件和人工整理仍可继续。'
            }
        }
        Write-Host "工作台已就绪 $base/login"
        if (!$Lab -and $env:CASEAXIS_TEST_NO_BROWSER -ne '1') {
            Start-Process -FilePath "$base/login"
        }
    }
} catch {
    Write-Host "案轴操作失败。$($_.Exception.Message)" -ForegroundColor Red
    exit 1
} finally {
    if ($gate) { $gate.Dispose() }
}
