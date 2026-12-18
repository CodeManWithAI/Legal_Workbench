param([ValidateSet("init","up","down","check","seed","password","start","stop","test","verify","intake","samples")][string]$Action="check",
      [ValidateSet("lead","counsel","assistant","admin","ops","successor","observer")][string]$Account="lead")
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
$env:PYTHONPATH="$PWD\apps\business-api;$PWD"
$env:PYTHONUTF8="1"
$py="$PWD\apps\business-api\.venv\Scripts\python.exe"
$dc=@("compose","--env-file",".local/caseaxis.env","-f","compose.yaml","-p","caseaxis-poc")
function Confirm-Result {if ($LASTEXITCODE -ne 0) {throw "CaseAxis command failed ($LASTEXITCODE)"}}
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
    "check" { & $py -m scripts.diagnose }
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
    "test" { & $py -m pytest -q -p no:cacheprovider --tb=line --show-capture=no tests }
    "verify" { & $py -m pytest -q -p no:cacheprovider --tb=line --show-capture=no tests --live }
}
Confirm-Result
