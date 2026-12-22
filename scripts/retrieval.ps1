param([ValidateSet("up","stop","status")][string]$Action="status")
$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
$key = Join-Path $PWD ".local/retrieval.key"
if (!(Test-Path -LiteralPath $key)) {
    if ($Action -ne "up") {throw "Retrieval not configured"}
    [IO.File]::WriteAllText($key, [guid]::NewGuid().ToString("N"))
}
$env:AXIS_VECTOR_PASSWORD=[IO.File]::ReadAllText($key).Trim()
try {
    [string[]]$argsList = switch ($Action) {
        "up" { "up","-d","--wait" }
        "stop" { "stop" }
        "status" { "ps" }
    }
    docker compose -f compose.retrieval.yaml @argsList
    if ($LASTEXITCODE) { throw "Milvus command failed" }
} finally {
    Remove-Item Env:AXIS_VECTOR_PASSWORD
}
