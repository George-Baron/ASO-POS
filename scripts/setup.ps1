# One-time setup for Windows (PowerShell). Safe to run again.
# Optional environment variables: ASO_DB_HOST, ASO_DB_PORT (5432), ASO_DB_NAME (aso), ASO_DB_USER (aso), PGUSER (postgres), PGPASSWORD, ASO_SKIP_BOOTSTRAP=1
$ErrorActionPreference = "Stop"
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
$Py = $null
foreach ($c in @("py", "python3", "python")) {
  if (Get-Command $c -ErrorAction SilentlyContinue) {
    $args1 = if ($c -eq "py") { @("-3", "-c", "import sys;sys.exit(0 if sys.version_info>=(3,12) else 1)") } else { @("-c", "import sys;sys.exit(0 if sys.version_info>=(3,12) else 1)") }
    & $c @args1 2>$null
    if ($LASTEXITCODE -eq 0) { $Py = $c; break }
  }
}
if (-not $Py) { Fail "Python 3.12 or newer not found. Install it from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this again." }
Ok "Python found"
Need node "Install Node.js 22 LTS from https://nodejs.org/ and run this again."
Need npm "npm comes with Node.js. Reinstall Node.js from https://nodejs.org/."
Need psql "PostgreSQL not found: install PostgreSQL 16 from https://www.postgresql.org/download/windows/ (remember the password you set for the postgres user) and add its bin folder to PATH."
Ok "Node and PostgreSQL found"

Say "Python environment and packages (a few minutes the first time)"
if (-not (Test-Path $Venv)) { if ($Py -eq "py") { Run "py" @("-3", "-m", "venv", $Venv) "Could not create the Python environment." } else { Run $Py @("-m", "venv", $Venv) "Could not create the Python environment." } }
$VPy = Join-Path $Venv "Scripts\python.exe"
Run $VPy @("-m", "pip", "install", "--quiet", "--upgrade", "pip") "pip upgrade failed."
Run $VPy @("-m", "pip", "install", "--quiet", "-r", (Join-Path $Backend "requirements-dev.txt")) "Installing Python packages failed. Check your internet connection."
Ok "Python packages installed"

Say "Web app packages"
Push-Location $Frontend; & npm install --no-audit --no-fund --loglevel=error; $rc = $LASTEXITCODE; Pop-Location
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
