# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Las instrucciones de este repo son las mismas para todos los agentes y viven en AGENTS.md:

@AGENTS.md

Mapa del repo (módulos, flujo de una búsqueda, fronteras de confianza, qué prueba cada test): @docs/ESTRUCTURA.md

## Comandos de desarrollo

```bash
. .venv/bin/activate                                  # lo crea scripts/setup.sh
python -m pytest -q                                   # offline; pythonpath = "." → prueba este árbol, no una copia instalada
python -m pytest tests/test_geo.py::test_load_barrios_48_oficiales -q   # un test (o -k patrón)
ZP_LIVE=1 python -m pytest -m live -v                 # 14 pruebas contra el sitio real (docs/TESTING.md § Nivel 3)
ruff check .                                          # Q1: lint + complejidad ≤ 18, línea 130
bash scripts/gate.sh [quality|security]               # gate parcial; logs de cada control en gate-report/<id>.log
GATE_OFFLINE=1 bash scripts/gate.sh                   # saltea pip-audit (S3); correrlo con red antes de publicar
```

- El gate corre los tests con `--cov` (≥ 80 %) y `-W error::DeprecationWarning`: un warning nuevo rompe Q2.
- Q3 falla con bloques duplicados de 6+ líneas en `zonaprop/` y `scripts/` (symilar): extraer en vez de copiar.
- Q4 (`scripts/check_data.py`) compara `api/catalogs.json` con `PROPERTY_SLUGS`, `ROOM_TYPES` y `STATIC_LOCATIONS`
  de `zonaprop/urlparse.py`: si tocás esos catálogos, actualizá el JSON en el mismo cambio.
- Cambios en el detector, el geo, el Excel o el dashboard: regenerar `examples/salidas/` con `python scripts/build_examples.py`.

## Trampas que no se ven leyendo un solo archivo

- **Tests de navegador del dashboard**: necesitan Playwright (`pip install -e ".[dev]" && playwright install chromium`,
  lo hace `scripts/setup.sh`). En el gate, un skip fuera de `tests/test_live.py` hace fallar Q2.
- `python scripts/scorecard.py --label <versión>` mide lo mismo en cada versión y actualiza `docs/SCORECARD.md`.
- **Dashboard (`dashboard.py`)**: el hash de la CSP se calcula sobre `SCRIPT` al renderizar, así que editar el JS inline
  no rompe la CSP; lo que la rompe es sumar otro `<script>` inline, un handler `on*` o un recurso externo sin SRI.
  DOM sólo con `createElement`/`textContent` (cero `innerHTML`, tampoco `divIcon({html:...})` de Leaflet).
- **Excel (`tracker.py`)**: el merge relee el Excel previo **por texto del encabezado** (`KEY_BY_HEADER`). Renombrar una
  columna sin dejar el nombre viejo como alias borra los estados y notas del usuario. Sólo `FORMULA_KEYS` se escriben
  como fórmula; todo lo demás pasa por `_put`, que neutraliza cualquier celda con `data_type == "f"`.
- Toda escritura de archivos del usuario (configs del instalador, Excel, dashboard) va por `fsutil.atomic_write`:
  temporal + `os.replace`, `.bak` opcional, nunca escribe a través de un symlink.
- `zonaprop mcp --http`/`--sse` exige `ZP_MCP_TOKEN` (≥ 16 caracteres) aun en loopback: un túnel que reescribe `Host`
  pasa el control anti-DNS-rebinding. `open_files` de `export_outputs` sólo se honra en stdio.
- **No correr `ruff check --select RUF100 --fix`**: con esa regla sola, ruff toma por sobrantes los `# noqa` de todas
  las demás y los borra en todo el repo. Para limpiar `noqa`: `ruff check --fix` con la config completa.
- Los textos que fijan los tests (p. ej. "Vs. Zona (%)", "No se pudo cargar el mapa") se buscan con `grep -rn` en
  `tests/` antes de cambiar copy.
