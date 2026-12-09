# Starts the API and the web app together (Windows). Press Ctrl+C to stop both.
# If Windows refuses to run it, use: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\dev.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"; $Frontend = Join-Path $Root "frontend"
$VPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $VPy)) { Write-Host "ERROR: Run scripts\setup.ps1 first." -ForegroundColor Red; exit 1 }
if (-not (Test-Path (Join-Path $Backend ".env"))) { Write-Host "ERROR: No settings file. Run scripts\setup.ps1 first." -ForegroundColor Red; exit 1 }
if (-not (Test-Path (Join-Path $Frontend "node_modules"))) { Write-Host "ERROR: Web app packages missing. Run scripts\setup.ps1 first." -ForegroundColor Red; exit 1 }
$Port = if ($env:ASO_API_PORT) { $env:ASO_API_PORT } else { "8000" }
$api = Start-Process -PassThru -NoNewWindow -FilePath $VPy -WorkingDirectory $Backend -ArgumentList @("manage.py", "runserver", "127.0.0.1:$Port", "--noreload")
$web = Start-Process -PassThru -NoNewWindow -FilePath "npm.cmd" -WorkingDirectory $Frontend -ArgumentList @("run", "dev", "--", "--host", "127.0.0.1", "--strictPort")
function Code($u) { try { (Invoke-WebRequest -UseBasicParsing -Uri $u -TimeoutSec 2).StatusCode } catch { if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 } } }
try {
  Write-Host "`n==> Waiting for both to start" -ForegroundColor Cyan
  for ($i = 0; $i -lt 90; $i++) {
    $a = Code "http://127.0.0.1:$Port/api/v1/auth/me/"; $w = Code "http://127.0.0.1:5173/"
    if (@(200, 401, 403) -contains $a -and $w -eq 200) { break }
    if ($api.HasExited) { throw "The API stopped. Read the lines above." }
    if ($web.HasExited) { throw "The web app stopped. Read the lines above (is port 5173 already in use?)." }
    Start-Sleep 1
  }
  Write-Host ""
  Write-Host "    Web app:  http://localhost:5173      <- open this in Chrome or Edge"
  Write-Host "    API:      http://localhost:$Port"
  Write-Host "    Till:     http://localhost:5173/till"
  Write-Host "    Press Ctrl+C to stop."
  while (-not $api.HasExited -and -not $web.HasExited) { Start-Sleep 1 }
} finally {
  foreach ($p in @($api, $web)) { if ($p -and -not $p.HasExited) { & taskkill /PID $p.Id /T /F *> $null } }
}
