# One-time setup for Windows (PowerShell 5.1 or 7). Safe to run again.
# If Windows refuses to run it ("running scripts is disabled" or "not digitally signed"), run it like this from the project folder:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup.ps1
# Needs Python 3.12 or 3.13, Node.js 22.12 or newer (22 LTS), and PostgreSQL 16.
# Optional environment variables: ASO_DB_HOST, ASO_DB_PORT (5432), ASO_DB_NAME (aso), ASO_DB_USER (aso), PGUSER (postgres), PGPASSWORD, ASO_SKIP_BOOTSTRAP=1
# "Continue", not "Stop": in Windows PowerShell 5.1 a native program that writes a warning to stderr would otherwise stop the script
# before its exit code is checked. Every native call below checks its own exit code.
$ErrorActionPreference = "Continue"
$OutputEncoding = New-Object System.Text.UTF8Encoding $false   # so a password with accents reaches Python intact
$Root = Split-Path -Parent $PSScriptRoot
$Backend = Join-Path $Root "backend"; $Frontend = Join-Path $Root "frontend"; $Venv = Join-Path $Root ".venv"
function Say($m) { Write-Host "`n==> $m" -ForegroundColor Cyan }
function Ok($m) { Write-Host "    ok: $m" }
function Fail($m) { Write-Host "`nERROR: $m" -ForegroundColor Red; exit 1 }
function Need($cmd, $how) { if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { Fail "$cmd not found. $how" } }
function Run($exe, [string[]]$a, $msg) { & $exe @a; if ($LASTEXITCODE -ne 0) { Fail $msg } }

$DbHost = if ($env:ASO_DB_HOST) { $env:ASO_DB_HOST } else { "localhost" }
$DbPort = if ($env:ASO_DB_PORT) { $env:ASO_DB_PORT } else { "5432" }
$DbName = if ($env:ASO_DB_NAME) { $env:ASO_DB_NAME } else { "aso" }
$DbUser = if ($env:ASO_DB_USER) { $env:ASO_DB_USER } else { "aso" }
$AdminUser = if ($env:PGUSER) { $env:PGUSER } else { "postgres" }

Say "Checking what is installed"
function Find-Python {
  # Real Pythons only: the Microsoft Store shortcut in WindowsApps is skipped. 3.12 and 3.13 are the tested versions.
  foreach ($c in @(@("py", "-3.12"), @("py", "-3.13"), @("python"), @("python3"))) {
    $cmd = Get-Command $c[0] -ErrorAction SilentlyContinue
    if (-not $cmd -or $cmd.Source -like "*\WindowsApps\*") { continue }
    $pre = @(); if ($c.Count -gt 1) { $pre = @($c[1]) }
    $v = & $cmd.Source @pre -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -eq 0 -and (@("3.12", "3.13") -contains "$v".Trim())) { return @{ Exe = $cmd.Source; Pre = $pre; Version = "$v".Trim() } }
  }
  return $null
}
$Py = Find-Python
if (-not $Py) { Fail "Python 3.12 or 3.13 not found (3.14 is not supported yet). Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this again." }
Ok "Python $($Py.Version) found"
Need node "Install Node.js 22 LTS from https://nodejs.org/ and run this again."
Need npm "npm comes with Node.js. Reinstall Node.js from https://nodejs.org/."
$nv = ("" + (& node --version)).Trim().TrimStart("v").Split(".")
$nodeOk = ([int]$nv[0] -gt 22) -or ([int]$nv[0] -eq 22 -and [int]$nv[1] -ge 12) -or ([int]$nv[0] -eq 20 -and [int]$nv[1] -ge 19)
if (-not $nodeOk) { Fail "Node.js $($nv -join '.') is too old for the web app (it needs 22.12 or newer). Install the current Node.js 22 LTS from https://nodejs.org/ and run this again." }
if (-not (Get-Command psql -ErrorAction SilentlyContinue)) {
  # The PostgreSQL installer does not put psql on PATH. Look where it installs.
  $found = Get-ChildItem "$env:ProgramFiles\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
  if ($found) { $env:PATH = "$($found.DirectoryName);$env:PATH"; Ok "Using psql from $($found.DirectoryName)" }
}
Need psql "PostgreSQL not found: install PostgreSQL 16 from https://www.postgresql.org/download/windows/ (remember the password you set for the postgres user)."
Ok "Node $($nv -join '.') and PostgreSQL found"

Say "Python environment and packages (a few minutes the first time)"
if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) { Run $Py.Exe (@($Py.Pre) + @("-m", "venv", $Venv)) "Could not create the Python environment." }
$VPy = Join-Path $Venv "Scripts\python.exe"
Run $VPy @("-m", "pip", "install", "--quiet", "--upgrade", "pip") "pip upgrade failed."
Run $VPy @("-m", "pip", "install", "--quiet", "-r", (Join-Path $Backend "requirements-dev.txt")) "Installing Python packages failed. Check your internet connection."
Ok "Python packages installed"

Say "Web app packages"
Push-Location $Frontend; & npm.cmd install --no-audit --no-fund --loglevel=error; $rc = $LASTEXITCODE; Pop-Location
if ($rc -ne 0) { Fail "npm install failed. Check your internet connection." }
Ok "Web app packages installed"

$EnvFile = Join-Path $Backend ".env"
if (Test-Path $EnvFile) { Say "Using the existing settings file ($EnvFile)" }
else {
  Say "Creating the settings file ($EnvFile)"
  if (-not $env:PGPASSWORD) {
    $sec = Read-Host "Password of the PostgreSQL '$AdminUser' user (hidden)" -AsSecureString
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
  }
  $AppPw = (& $VPy -c "import secrets;print(secrets.token_urlsafe(24))").Trim()
  $Secret = (& $VPy -c "import secrets;print(secrets.token_urlsafe(64))").Trim()
  $MfaKey = (& $VPy -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())").Trim()
  Say "Creating the database"
  $psql = @("-h", $DbHost, "-p", $DbPort, "-U", $AdminUser, "-v", "ON_ERROR_STOP=1", "-tA", "-d", "postgres")
  & psql @psql -c "select 1" *> $null
  if ($LASTEXITCODE -ne 0) { Fail "Could not sign in to PostgreSQL at ${DbHost}:${DbPort} as '$AdminUser'. Check that PostgreSQL is running and the password is right (set ASO_DB_PORT if it is not 5432)." }
  $exists = (& psql @psql -c "select 1 from pg_roles where rolname='$DbUser'")
  if ("$exists".Trim() -eq "1") { Fail "A PostgreSQL user named '$DbUser' already exists but there is no settings file. Set ASO_DB_USER to a different name, or create $EnvFile yourself (see .env.example)." }
  & psql @psql -c "create role ""$DbUser"" login createdb password '$AppPw'" | Out-Null
  if ($LASTEXITCODE -ne 0) { Fail "Could not create the database user '$DbUser'. Read the lines above." }
  & psql @psql -c "create database ""$DbName"" owner ""$DbUser""" | Out-Null
  if ($LASTEXITCODE -ne 0) { Fail "Could not create the database '$DbName' (it may already exist). Set ASO_DB_NAME to a different name." }
  $url = "postgres://${DbUser}:${AppPw}@${DbHost}:${DbPort}/${DbName}"
  $lines = @("# Written by scripts/setup.ps1. Never commit this file.", "DJANGO_ENV=dev", "SECRET_KEY=$Secret", "MFA_ENCRYPTION_KEY=$MfaKey", "DATABASE_URL=$url", "TEST_DATABASE_URL=$url", "FRONTEND_URL=http://localhost:5173", "CSRF_TRUSTED_ORIGINS=http://localhost:5173,http://127.0.0.1:5173")
  [IO.File]::WriteAllLines($EnvFile, $lines)
  Ok "Settings file written; the database and its user were created"
  Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}

Say "Creating the database tables"
Push-Location $Backend; & $VPy manage.py migrate --noinput; $rc = $LASTEXITCODE; Pop-Location
if ($rc -ne 0) { Fail "Creating the tables failed. Read the lines above." }
Ok "database ready"

if ($env:ASO_SKIP_BOOTSTRAP -ne "1") {
  Push-Location $Backend
  $n = (& $VPy manage.py shell -c "from apps.core.models import Company; print(Company.objects.unscoped().count())" 2>$null | Select-Object -Last 1)
  Pop-Location
  if ("$n".Trim() -eq "0") {
    Say "Creating your company and the first administrator"
    $org = Read-Host "Organisation name (for example: Aso)"
    $code = Read-Host "Company code, short and no spaces (for example: ASO)"
    $cname = Read-Host "Company legal name (for example: Aso Retail Ltd)"
    $cur = Read-Host "Currency code [NGN]"; if (-not $cur) { $cur = "NGN" }
    $email = Read-Host "Administrator email"
    do {
      $sec = Read-Host "Administrator password (at least 12 characters, hidden)" -AsSecureString
      $pw = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
      if ($pw.Length -lt 12) { Write-Host "    Too short; try again." }
    } while ($pw.Length -lt 12)
    Push-Location $Backend
    $pw | & $VPy manage.py bootstrap_org --organisation $org --company-code $code --company-name $cname --admin-email $email --currency $cur --password-stdin
    $rc = $LASTEXITCODE; Pop-Location
    if ($rc -ne 0) { Fail "Creating the administrator failed. Read the lines above." }
  }
}
Say "Done"
Write-Host "    Next: run  scripts\dev.ps1  and open the web address it prints."
