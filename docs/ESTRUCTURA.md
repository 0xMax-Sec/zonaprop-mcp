# Estructura del repositorio

Qué es cada carpeta y cada archivo, quién lo usa y si se edita a mano o se genera.

## Vista general

```
zonaprop-mcp/
├── README.md               Guía de uso: cómo hacer una consulta
├── AGENTS.md               Instrucciones para agentes de IA (Codex, Antigravity)
├── CLAUDE.md               Lo mismo para Claude Code (importa AGENTS.md)
├── REVIEW.md               Code review y security review
├── CHANGELOG.md            Qué cambió en cada versión
├── LICENSE                 Licencia MIT
│
├── zonaprop/               LA HERRAMIENTA: código fuente (paquete Python)
├── tests/                  tests unitarios, de integración y en vivo
├── pyproject.toml          dependencias, comandos y umbrales del gate
│
├── api/                    CÓMO FUNCIONA ZONAPROP POR DENTRO
├── schemas/                FORMATO DE LOS JSON
├── data/                   BÚSQUEDAS YA HECHAS (una carpeta por búsqueda)
├── examples/               PEDIDOS DE EJEMPLO
├── scripts/                INSTALACIÓN, CONSULTAS SIN RED Y GATE
├── gates/                  QUALITY GATE + SECURITY GATE (documentación)
├── docs/                   ESTA DOCUMENTACIÓN + TECNICO.md (verificado vs. supuesto, Cloudflare)
│
├── .codex/config.toml      MCP para Codex
├── .agents/mcp_config.json MCP para Antigravity
├── .mcp.json               MCP para Claude Code
├── .githooks/pre-push      corre el gate antes de cada push
├── .github/                workflows (gate, instalación en 3 sistemas, CodeQL, dependencias, Scorecard, release, demo) y Dependabot
├── SECURITY.md             cómo avisar de una vulnerabilidad
├── CONTRIBUTING.md         cómo proponer un cambio
├── .secrets.baseline       falsos positivos de secretos ya revisados
└── .gitignore
```

## La herramienta: `zonaprop/`

El flujo de una búsqueda pasa por los módulos en este orden:

```
URL o filtros ──► urlparse ──► service.resolve ──► client ──► Zonaprop
                                                     │
            CLI / MCP ◄── service.run ◄── normalize ◄┘
                              │
                            store (SQLite: avisos, historial de precios, ubicaciones)
```

| Módulo | Qué hace | Frontera de confianza |
|---|---|---|
| `urlparse.py` | Traduce una URL de Zonaprop a filtros. Tiene los catálogos verificados (tipos, ubicaciones, balcón) | Sólo acepta `https://(www.)zonaprop.com.ar` y slugs `[a-z0-9-]` |
| `service.py` | Arma la búsqueda (`resolve`), la corre (`run`), detecta nuevos, aprende ubicaciones, diagnostica (`probe`) | Valida cada filtro contra los catálogos antes de salir a la red |
| `client.py` | Habla con el endpoint `POST /rplis-api/postings`: ritmo, reintentos, detección de bloqueo | Piso de 1 s entre requests; no loguea credenciales |
| `normalize.py` | Convierte el aviso crudo al formato del kit (`schemas/listing.schema.json`) | Limpia el texto de anunciantes, acota largos, sólo links a Zonaprop, CSV sin fórmulas |
| `store.py` | SQLite local (`~/.zonaprop/zonaprop.db`): avisos, snapshots de precio, búsquedas, ubicaciones | Consultas parametrizadas |
| `cli.py` | Comando `zonaprop`: un subcomando por trabajo | Errores sin traceback, tope de páginas |
| `geo.py` | Barrios oficiales de CABA, áreas con margen, `locate` y `query_scope` (qué zonas de Zonaprop consultar) | Margen ≤ 3 km; coordenadas inválidas → sin ubicar, no descartar |
| `attributes.py` | Detector de 14 atributos por texto (sí / no / no dice) con evidencia | Texto acotado a 20.000 caracteres; cuantificadores acotados (test de texto hostil en S1) |
| `conditions.py` | Condiciones del alquiler que dice el texto: ajuste, contrato, depósito, garantías, disponibilidad, piso, ascensor, orientación, con evidencia | Texto acotado a 20.000 caracteres, cuantificadores acotados; medido contra `gold_conditions.jsonl` (≥ 95 % por campo) |
| `outputs.py` | Escribe y abre de forma segura Excel y dashboard para la CLI y el MCP | El MCP sólo escribe en `~/.zonaprop/salidas/` con nombre saneado; nunca abre symlinks |
| `fsutil.py` | `atomic_write`: temporal + `os.replace` y `.bak` opcional; lo usan instalador, Excel y dashboard | Nunca escribe a través de un symlink (ni el destino ni el `.bak`) |
| `installer.py` | `zonaprop install`: registra el MCP, `~/.local/bin` y `/zonaprop-asesor` en los harnesses | Escritura atómica con `.bak`, validación TOML y rechazo de symlinks |
| `tracker.py` | Excel de seguimiento (`Avisos`, `Resumen`, `Cómo usar`) y las **definiciones compartidas** con el dashboard: `zone_medians`, `vs_zona`, `MIN_ZONE_N`, `flag_labels` | Sólo 3 columnas calculadas propias como fórmula; links validados; merge seguro (alias de encabezados, columnas del usuario como texto) |
| `dashboard.py` | HTML con fichas por prioridad, mapa (3 bases + Google Maps opcional), Subte offline, POIs Overpass, estados de visita, comparador y modo oscuro | CSP SHA-256, SRI de Leaflet, JSON escapado, cero `innerHTML`, sólo links a Zonaprop y Google Maps |
| `data/` | `barrios_caba.geojson` (48 barrios), `subte_caba.json` (90 estaciones), ids de Zonaprop, zonas aproximadas | Datos fijos del paquete |
| `mcp_server.py` | Servidor MCP `zonaprop-mcp` (`stdio` / `--http` / `--sse`) con 12 tools y prompt `asesor_zonaprop` | Una tool a la vez (lock), topes, errores como dato, aviso al agente sobre texto no confiable |

## Tests: `tests/`

| Archivo | Qué prueba | Red |
|---|---|---|
| `test_zonaprop.py` | Normalizador, parser de URL, servicio, base, regresiones del e2e y del review | No |
| `test_security.py` | Las fronteras de confianza (es el control S1 del gate) | No |
| `test_client.py` | Cliente HTTP: variables de entorno, bloqueos, reintentos y paginado | No |
| `test_normalize.py` | Tablas de casos del normalizador (números, moneda, precio, fotos, duplicados, link del aviso, expensas dudosas) y del parser de URL | No |
| `conftest.py` | Cierra las bases SQLite que abre cada test | No |
| `test_cli.py` | Cada comando de la CLI de punta a punta | No |
| `test_probe.py` | Diagnóstico de conectividad y calibración de ubicaciones | No |
| `test_mcp_stdio.py` | El servidor MCP levantado como proceso, hablando el protocolo real | No |
| `test_scripts.py` | `scripts/query.py` y `scripts/check_data.py` sobre los datos del kit | No |
| `test_geo.py` · `test_area.py` | Polígonos, márgenes, `query_scope` y el modo área de punta a punta | No |
| `test_attributes.py` · `test_attributes_gold.py` · `test_need.py` | Detector por frases, contra el gold set (≥ 95 % por atributo) y filtros `--need` | No |
| `test_conditions.py` · `test_conditions_gold.py` | Condiciones del alquiler: casos a mano y contra 264 avisos etiquetados (≥ 95 % por campo) | No |
| `test_tracker.py` · `test_dashboard.py` · `test_outputs.py` | Excel (merge, fórmulas, gráficos), dashboard (XSS, CSP, Playwright) y rutas/apertura segura | No |
| `test_installer.py` · `test_advisor_mcp.py` | `zonaprop install` (idempotencia, symlinks, backups) y asesor/tools MCP ampliados | No |
| `test_installer_harnesses.py` | Contrato de los 15 harnesses: ruta, formato, variables de entorno, OpenCode V1/V2, y que lo registrado levanta un servidor MCP real | No |
| `test_packaging.py` | Lo que hace que el paquete instalado funcione: comandos, datos empaquetados, versión única, Python soportado, dependencias declaradas, comandos del README | No |
| `test_claims.py` | Cada número publicado (README, `docs/SCORECARD.md`, CHANGELOG) se recalcula con el código real | No |
| `test_scripts_units.py` | `scripts/` función por función, en proceso | No |
| `test_urlparse_rules.py` · `test_normalize_rules.py` · `test_service_rules.py` · `test_service_monitoring.py` · `test_geo_rules.py` · `test_store_client_rules.py` · `test_cli_rules.py` · `test_tracker_rules.py` · `test_text_rules.py` · `test_mcp_rules.py` · `test_dashboard_rules.py` | Regla por regla de cada módulo (bordes, contadores, mensajes, formatos de celda): escritos contra mutaciones del código, para que un cambio de lógica no pase sin que un test falle | No |
| `test_live.py` | Contra zonaprop.com.ar: schema, filtros de ubicación, la búsqueda del 25/11, monitoreo | **Sí**, sólo con `ZP_LIVE=1` |

Cómo correr cada nivel: `docs/TESTING.md`.

## Datos y referencia

| Ruta | Qué es | Se edita |
|---|---|---|
| `api/endpoint.md` | Contrato del endpoint: request, response, comportamientos raros del sitio, cómo recapturarlo | A mano |
| `api/catalogs.json` | Valores válidos de cada filtro, con `verified` | **Generado** desde `urlparse.py`; el gate falla si no coinciden |
| `api/*.example.json` | Body, respuesta y aviso normalizado reales | Ejemplos fijos |
| `schemas/*.schema.json` | JSON Schema (draft 2020-12) del aviso, del registro de dataset y de la búsqueda guardada | A mano, con test |
| `data/<fecha>_<tema>/search.json` | Criterios, requests exactos, totales del sitio, exclusiones, medianas | Generado al relevar |
| `data/<fecha>_<tema>/listings.json` / `.csv` | Los avisos de esa búsqueda, en formato plano | Generado al relevar |
| `data/<fecha>_<tema>/reporte.html` | Página interactiva para mirarlos | Generado |

## Scripts

| Script | Qué hace |
|---|---|
| `scripts/setup.sh` | Crea `.venv`, instala, activa el hook de pre-push, corre el gate y el probe |
| `scripts/gate.sh` | Quality gate + security gate (`all`, `quality` o `security`) |
| `scripts/query.py` | Filtra un `listings.json` sin red |
| `scripts/check_data.py` | Control Q4: datos válidos y catálogos al día |
| `scripts/check_secrets.py` | Control S5: secretos nuevos fuera de la línea base |
| `scripts/build_examples.py` | Regenera `examples/salidas/` con el detector y el geo reales, anonimizados |
| `scripts/scorecard.py` | Tarjeta de puntaje (`docs/SCORECARD.md`): la misma medición en cada versión, sobre `tests/fixtures/trampas.jsonl` y el corpus |

## Qué NO va al repo

`.venv/`, la base `*.db`, `gate-report/`, cachés y cobertura (ver `.gitignore`). La base local es tuya: tiene tu
historial de búsquedas.
