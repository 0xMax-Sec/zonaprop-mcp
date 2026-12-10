#!/usr/bin/env bash
# Quality gate + security gate del kit. Sale con 0 sólo si TODO pasa.
#   bash scripts/gate.sh            # los dos
#   bash scripts/gate.sh quality    # sólo calidad
#   bash scripts/gate.sh security   # sólo seguridad
# Umbrales: pyproject.toml (ruff, complejidad, cobertura) y este archivo.
# GATE_OFFLINE=1 saltea la auditoría de dependencias (necesita red) y lo deja asentado.
set -uo pipefail
cd "$(dirname "$0")/.."
[ -f .venv/bin/activate ] && . .venv/bin/activate
WHICH="${1:-all}"
mkdir -p gate-report
FAILED=()

check() {  # check <gate> <id> <descripción> <comando...>
  local gate="$1" id="$2" desc="$3"; shift 3
  if "$@" > "gate-report/$id.log" 2>&1; then
    printf '  \033[32m✓\033[0m %-4s %s\n' "$id" "$desc"
  else
    printf '  \033[31m✗\033[0m %-4s %s  (gate-report/%s.log)\n' "$id" "$desc" "$id"
    FAILED+=("$gate/$id")
  fi
}

# symilar (viene con pylint). Trampas verificadas: `pylint --disable=all --enable=duplicate-code` no reporta
# nada; `-d N` exige MÁS de N líneas (por eso 5 = "6 o más"); `--ignore-docstrings` anula la detección.
no_duplicates() { symilar -d 5 --ignore-imports zonaprop/*.py scripts/*.py | tee /dev/stderr | grep -q "duplicates=0 "; }
deps_bounded()  { ! grep -E '^\s+"(curl_cffi|mcp)[^"]*"' pyproject.toml | grep -vq '<'; }
no_new_secrets() { python scripts/check_secrets.py; }
lint()          { ruff check .; }
# Un skip fuera de las pruebas en vivo es una falla: sin Playwright el JS del dashboard quedaría sin probar.
tests() {
  python -m pytest -q -rs --cov -W error::DeprecationWarning "$@" | tee /dev/stderr \
    | { ! grep -E '^SKIPPED' | grep -qv 'tests/test_live.py'; }
}
sec_tests()     { python -m pytest -q tests/test_security.py; }
audit_deps() {
  if [ "${GATE_OFFLINE:-0}" = "1" ]; then echo "SALTEADO por GATE_OFFLINE=1"; return 0; fi
  pip-audit . --progress-spinner off
}

if [ "$WHICH" = all ] || [ "$WHICH" = quality ]; then
  echo "QUALITY GATE"
  check quality Q1 "lint, bugs probables y complejidad ≤ 18 (ruff)"      lint
  check quality Q2 "tests en verde y cobertura ≥ 80 %"                    tests
  check quality Q3 "sin bloques duplicados de 6+ líneas"                  no_duplicates
  check quality Q4 "JSON del kit válidos y catálogos al día con el código" python scripts/check_data.py
fi

if [ "$WHICH" = all ] || [ "$WHICH" = security ]; then
  echo "SECURITY GATE"
  check security S1 "fronteras de confianza (tests/test_security.py)"     sec_tests
  check security S2 "análisis estático sin hallazgos (bandit)"            bandit -q -r zonaprop scripts
  check security S3 "dependencias sin vulnerabilidades conocidas (pip-audit)" audit_deps
  check security S4 "dependencias con techo de versión"                   deps_bounded
  check security S5 "sin secretos nuevos (detect-secrets)"                no_new_secrets
fi

echo
if [ ${#FAILED[@]} -eq 0 ]; then
  [ "${GATE_OFFLINE:-0}" = "1" ] && echo "GATE: PASA (S3 salteado: correrlo con red antes de publicar)" || echo "GATE: PASA"
  exit 0
fi
echo "GATE: NO PASA -> ${FAILED[*]}"
exit 1
