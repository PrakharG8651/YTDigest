param(
    [switch]$Gpu,
    [switch]$Down,
    [switch]$Logs
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    throw "Docker is not installed or not on PATH. Install Docker Desktop first."
}

$composeFiles = @("-f", "docker-compose.yml")
if ($Gpu) {
    $composeFiles += @("-f", "docker-compose.gpu.yml")
}

if ($Down) {
    Write-Host "Stopping LectureLens Docker backend..." -ForegroundColor Yellow
    & docker compose @composeFiles down
    exit $LASTEXITCODE
}

if ($Logs) {
    & docker compose @composeFiles logs -f backend
    exit $LASTEXITCODE
}

$mode = if ($Gpu) { "GPU (CUDA)" } else { "CPU" }
Write-Host "Building & starting LectureLens backend in Docker [$mode]..." -ForegroundColor Cyan
Write-Host "Tip: Enable 'Start Docker Desktop when you sign in' in Docker Desktop Settings for automatic startup." -ForegroundColor Gray

& docker compose @composeFiles up -d --build
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

Write-Host "Waiting for backend healthcheck at http://127.0.0.1:8765/api/health ..." -ForegroundColor Gray
$healthy = $false
for ($i = 0; $i -lt 30; $i++) {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/health" -TimeoutSec 3
        if ($resp.status -eq "ok") {
            $healthy = $true
            Write-Host "Backend is UP!" -ForegroundColor Green
            Write-Host "  API:     http://127.0.0.1:8765" -ForegroundColor Gray
            Write-Host "  Docs:    http://127.0.0.1:8765/docs" -ForegroundColor Gray
            Write-Host "  Gemini:  $($resp.gemini_configured)" -ForegroundColor Gray
            Write-Host "  Qwen:    $($resp.local_qwen_available)" -ForegroundColor Gray
            Write-Host "  Browser: $($resp.browser_available)" -ForegroundColor Gray
            Write-Host "  CUDA:    $($resp.cuda_available)" -ForegroundColor Gray
            break
        }
    } catch {
        Start-Sleep -Seconds 2
    }
}

if (-not $healthy) {
    Write-Warning "Container started but healthcheck did not answer yet. Check logs with: .\start_docker.ps1 -Logs"
}
