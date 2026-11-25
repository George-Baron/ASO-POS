# Shared helpers for the Aso ERP scripts (sourced, not run).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
VENV="$ROOT/.venv"

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    ok: %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

need() {  # need <command> <how to get it>
  command -v "$1" >/dev/null 2>&1 || fail "$1 not found. $2"
}

py_bin() {
  for c in python3.12 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else 1)' 2>/dev/null; then echo "$c"; return; fi
  done
  fail "Python 3.12 or newer not found. Install it from https://www.python.org/downloads/ and run this again."
}

activate() {
  [ -f "$VENV/bin/activate" ] || fail "No virtual environment yet. Run scripts/setup first."
  # shellcheck disable=SC1091
  . "$VENV/bin/activate"
}
