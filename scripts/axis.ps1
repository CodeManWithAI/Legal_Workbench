param([ValidateSet("init","up","down","check","seed","password","start","stop","test","verify","intake","samples","ai-start","ai-stop","ai-check","ai-embedding","ai-probe","ai-usage","ai-install","ai-trace")][string]$Action="check",
      [ValidateSet("lead","counsel","assistant","admin","ops","successor","observer")][string]$Account="lead",
      [string]$Approval="", [switch]$Lab, [Guid]$RunId)
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$py="$PWD\apps\business-api\.venv\Scripts\python.exe"
$dc=@("compose","--env-file",".local/caseaxis.env","-f","compose.yaml","-p","caseaxis-poc")
function Confirm-Result {if ($LASTEXITCODE -ne 0) {throw "CaseAxis command failed ($LASTEXITCODE)"}}
$scopeArgs=@()
if ($Lab) {
    if ($Action -notin @("ai-start","ai-stop","ai-check","ai-embedding","ai-trace","check")) {
        throw "Unsupported lab action."
    }
    $scopeArgs=@("--lab")
}
if ($Action -in @("test","verify")) {
    $testTemp = Join-Path ([IO.Path]::GetTempPath()) ("caseaxis-" + [Guid]::NewGuid().ToString("N"))
}
switch ($Action) {
    "init" {
        uv.exe sync --locked --project apps/business-api --python 3.12
        Confirm-Result
        npm.cmd --prefix apps/web ci --no-audit --no-fund
        Confirm-Result
        & $py scripts/setup.py init
        Confirm-Result
        foreach ($file in @('.local\localhost.key','.local\caseaxis.env')) {
            $user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
            icacls.exe $file /inheritance:r /grant:r "$($user):F" '*S-1-5-18:F'
            Confirm-Result
        }
    }
    "up" {
        & $py -m scripts.setup intake
        Confirm-Result
        $live=docker.exe @dc ps --status running -q
        Confirm-Result
        if ($live) { & $py scripts/setup.py --services-running } else { & $py scripts/setup.py }
        Confirm-Result
        docker.exe @dc config --quiet
        Confirm-Result
        docker.exe @dc up -d --wait --wait-timeout 75 postgres redis minio
        Confirm-Result
        docker.exe @dc run --rm --no-deps bucket
        Confirm-Result
        & $py -m database.migrate
        Confirm-Result
        & $py -m scripts.diagnose
    }
    "down" { docker.exe @dc down }
    "seed" { & $py -m database.seeds.demo --demo }
    "password" { & $py -m database.seeds.demo --demo --password $Account }
    "check" {
        if ($Lab) {
            & $py -c "from caseaxis.runtime import Runtime; from scripts.diagnose import report; raise SystemExit(0 if report(Runtime('caseaxis_test_ai_lab')) else 1)"
        } else {
            & $py -m scripts.diagnose
        }
        $infraStatus = $LASTEXITCODE
        & $py -m scripts.ai_stack check @scopeArgs
        if ($infraStatus -ne 0) { throw "CaseAxis base services require attention." }
    }
    "ai-install" {
        foreach ($project in @("apps/ai-service","apps/workers","apps/model-gateway")) {
            uv.exe sync --locked --project $project --python 3.12
            Confirm-Result
        }
        docker.exe build -t caseaxis-worker:0.5 apps/workers
        Confirm-Result
        docker.exe pull rabbitmq:4.2-alpine@sha256:260a1a45e055e8481ca5665bc4468e94b094200f6a58f11e3be0839adf702011
        Confirm-Result
        [IO.File]::WriteAllText("$PWD\.local\ai.enabled","1")
        return
    }
    "ai-start" { & $py -m scripts.ai_stack start @scopeArgs }
    "ai-stop" { & $py -m scripts.ai_stack stop @scopeArgs }
    "ai-check" { & $py -m scripts.ai_stack check @scopeArgs }
    "ai-embedding" { & $py -m scripts.ai_stack embedding @scopeArgs }
    "ai-trace" { & $py -m scripts.ai_stack trace --run-id "$RunId" @scopeArgs }
    "ai-probe" {
        if ($Approval -cne 'V05-SYNTHETIC-ONLY') { throw 'Missing V0.5 synthetic batch approval.' }
        & $py -m scripts.ai_probe probe -Approval $Approval
    }
    "ai-usage" { & $py -m scripts.ai_probe usage }
    "start" {
        & $py scripts/setup.py --services-running
        Confirm-Result
        & $py -m scripts.serve
    }
    "stop" {
        [IO.File]::WriteAllText("$PWD\.local\stop.request", "stop")
        return
    }
    "intake" { & $py -m scripts.check_intake }
    "samples" { & $py -m tests.intake_samples }
    "test" { & $py -m pytest -q -p no:cacheprovider --tb=line --show-capture=no --basetemp "$testTemp" tests }
    "verify" { & $py -m pytest -q -p no:cacheprovider --tb=line --show-capture=no --basetemp "$testTemp" tests --live }
}
Confirm-Result
