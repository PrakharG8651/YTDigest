param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8765,
    [switch]$Reload
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

Write-Host "Starting YouTube Lecture Notes Maker API (Approach A)..." -ForegroundColor Cyan
Write-Host "  URL:  http://$BindHost`:$Port" -ForegroundColor Gray
Write-Host "  Docs: http://$BindHost`:$Port/docs" -ForegroundColor Gray

$argsList = @("-m", "uvicorn", "backend.app:app", "--host", $BindHost, "--port", "$Port")
if ($Reload) {
    $argsList += "--reload"
}

& python @argsList
