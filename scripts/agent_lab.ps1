[CmdletBinding()]
param(
    [Parameter(Mandatory,Position=0)]
    [ValidateSet("start","status","password","stop")]
    [string]$Action,
    [ValidateSet(2,8)][int]$Slots
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if ((Get-Location).Path -ne $root -or (Split-Path -Leaf $root) -ne "AxisLab" -or
    -not (Test-Path -LiteralPath (Join-Path $root ".git") -PathType Leaf)) {
    throw "Run this command from the dedicated AxisLab worktree."
}
$python = Join-Path $root "apps\business-api\.venv\Scripts\python.exe"
$arguments = @("-X", "utf8", "-m", "scripts.agent_lab", $Action.ToLowerInvariant())
if ($PSBoundParameters.ContainsKey("Slots")) {
    if ($Action -ne "start") { throw "Only start accepts -Slots." }
    $arguments += @("--slots", $Slots)
}
& $python @arguments
if ($LASTEXITCODE -ne 0) { throw "AxisLab command failed ($LASTEXITCODE)." }
