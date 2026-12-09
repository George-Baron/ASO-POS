# Runs every automatic check (Windows) and prints a summary.
# If Windows refuses to run it, use: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test.ps1
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"; $Frontend = Join-Path $Root "frontend"
$Scripts = Join-Path $Root ".venv\Scripts"
if (-not (Test-Path "$Scripts\python.exe")) { Write-Host "ERROR: Run scripts\setup.ps1 first." -ForegroundColor Red; exit 1 }
$env:PATH = "$Scripts;$env:PATH"
$results = @(); $failed = $false
function Step($label, $dir, $exe, $argv) {
  Write-Host "`n==> $label" -ForegroundColor Cyan
  Push-Location $dir; & $exe @argv; $rc = $LASTEXITCODE; Pop-Location
  if ($rc -eq 0) { $script:results += "PASS  $label" } else { $script:results += "FAIL  $label"; $script:failed = $true }
}
Step "Backend tests" $Backend "python" @("-m", "pytest", "-q")
Step "Backend module boundaries" $Backend "lint-imports" @()
Step "Backend lint" $Backend "ruff" @("check", ".")
Step "Web app type check" $Frontend "npm.cmd" @("run", "typecheck", "--silent")
Step "Web app tests" $Frontend "npm.cmd" @("test", "--silent")
Step "Web app lint" $Frontend "npm.cmd" @("run", "lint", "--silent")
Step "Web app production build" $Frontend "npm.cmd" @("run", "build", "--silent")
Write-Host "`n==> Summary" -ForegroundColor Cyan
$results | ForEach-Object { Write-Host "    $_" }
if ($failed) { Write-Host "    Some checks FAILED. Scroll up for the first red line."; exit 1 } else { Write-Host "    All checks passed."; exit 0 }
