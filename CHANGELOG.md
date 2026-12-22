# Changelog

## Sin publicar

- **Aviso nuevo, `solo_profesional`**: una vivienda cuyo texto dice "exclusivamente para uso profesional" (o "no apto
  vivienda") se marca "Sólo uso profesional" y va al final del orden del dashboard; antes podía salir primera. Si pedís
  apto profesional, no se marca ni se baja.
- La demo publicada muestra imagen y descripción al compartir el link. Capturas del README e imagen del repo al día.
- El CI instala `build`, `pipx` y `uv` con versiones fijadas por hash (`.github/requirements/`).

## 1.1.0 · 2026-12-15

- **`zonaprop install` llega a 15 clientes**: se suman Kiro, Windsurf, Qwen Code, Factory Droid, JetBrains Junie, Warp
  y Cline. Respeta `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `COPILOT_HOME`, `GEMINI_CLI_HOME`, `XDG_CONFIG_HOME` y
  `CLINE_MCP_SETTINGS_PATH`. Antigravity pasa a su archivo documentado (`~/.gemini/config/mcp_config.json`; el anterior
  se sigue actualizando si existe). OpenCode: formato `mcp.servers` cuando el archivo ya lo usa, y un `opencode.jsonc`
  con comentarios queda intacto (la entrada va en `opencode.json`).
- **Instalador más robusto**: una config ilegible, una carpeta sin permiso o un disco lleno en un cliente ya no cortan
  la instalación de los demás; `--dry-run` anticipa las mismas skills que instala la corrida real; el control de
  symlinks cubre también las carpetas que vienen de variables de entorno.
- **`--near` y `--area` con coordenadas**: `--near "-34.5627,-58.4563"` fallaba con "expected one argument" en
  Python 3.11 a 3.13.
- **Windows**: `--json > archivo.json` sale en UTF-8 (antes, en la codificación de la consola).
- **URL `mas-de-N-ambientes`**: se leía como exactamente N ambientes; ahora es N+1 o más. Un rango que la herramienta
  no conoce (`desde-2-hasta-3-ambientes`, `mas-de-2-habitaciones`) da un error claro en vez de salir a buscar una
  ubicación que no existe.
- **Aviso de área fuera de CABA**: tiene en cuenta el tamaño del margen (`villa urquiza+300m` ahora avisa) y ve los
  barrios que tocan el borde con un solo tramo (`villa real+300m`).
- **Expensas en dólares**: con precio y expensas en dólares, el Excel sumaba sólo el precio en "Total con expensas"
  y el dashboard no las contaba en "Para entrar". Ahora los dos las suman y las muestran en dólares.
- **Servidor HTTP**: el token también se exige en conexiones websocket (hoy el servidor no tiene ninguna ruta de ese
  tipo; es una defensa más).
- **Condiciones**: la evidencia de la garantía propietaria muestra la palabra entera ("garantía propietaria", no
  "garantía propietari").
- `scripts/query.py` neutraliza también celdas CSV que empiezan con tabulación o retorno de carro; `uvicorn` queda
  declarado como dependencia (lo usa `zonaprop mcp --http`).
- Corregido un número publicado: 72 de 252 avisos de "Belgrano" con coordenadas exactas están fuera del barrio
  (28,6 %), no 67 (26,6 %).
- Tests offline: de 869 a 2.820, con un test por cada número publicado, el contrato de los 15 clientes, lo que hace que el
  paquete instalado funcione y la instalación en Linux, macOS y Windows (`.github/workflows/install.yml`).

## 1.0.0 · 2026-12-09

Primera versión pública. Extractor de condiciones medido contra una tercera muestra independiente (150 avisos):
garantías 95,3 % y orientación 95,3 %; negaciones nuevas ("no se acepta garantía propietaria", "ni garantía
bancaria", "no se aceptan fianzas") y variantes de escritura ("contra-frente", "al frente de 42 m2", "a pulmón",
"garante con propiedad en CABA"). Cómo leer esos números: `docs/TECNICO.md`.

Resultados confiables: lo dudoso se marca y se cuenta en vez de pasar como bueno (7 casos reales del 9/12 en
`tests/fixtures/trampas.jsonl`; medición en `docs/SCORECARD.md`).

- **`zonaprop install` en Codex**: si `config.toml` ya declara `zonaprop` con una forma que el instalador no
  escribe (tabla inline, claves con punto), avisa qué hacer en vez de fallar con "TOML inválido" o de no sacarlo al
  desinstalar; conserva los comentarios que siguen a su bloque; y un harness que falla ya no frena al resto.
- **`flags` por aviso**: `precio_a_consultar`, `sin_expensas`, `expensas_dudosas` (expensas de "$1"),
  `ubicacion_invalida` (coordenadas fuera de Argentina → sin ubicar) y `posible_duplicado` (`posibleDuplicadoDe`).
  La respuesta suma `unverifiedBudget`, `possibleDuplicates` y `skippedNotRequested`.
- Se descartan habitaciones por persona, residencias y cocheras listadas como depto/casa/PH, y "alquileres" de más de
  US$ 20.000 (ventas mal categorizadas).
- **Cobertura honesta**: `coverage {pagesRead, pagesTotal, complete}`, nota cuando es parcial, `siteOrder`, y
  `start_page` / `--start-page` para seguir una búsqueda larga. `sort` queda documentado como orden de presentación.
- **Salidas con una sola definición** (`tracker.zone_medians`, `vs_zona`, mínimo de 5 avisos por zona): el Excel y el
  dashboard marcan las mismas oportunidades (en el corpus: 79 y 79; antes 150 y 81).
- **Excel**: columnas de trabajo primero, "A verificar", atributos agrupados y plegados salvo los pedidos, columnas
  vacías ocultas, puntaje con lista 1–5, visitas próximas resaltadas, impresión apaisada, "próxima visita" corregida,
  gráficos con todas las zonas y **columnas propias del usuario conservadas** al regenerar. Encabezados renombrados
  (Guardado, Visita…) con alias: los Excel anteriores se siguen leyendo.
- **Dashboard**: ranking por total con expensas y robusto a precios extremos (percentiles 5–95), puntaje desglosado,
  mapa coloreado por "vs. zona" con el top 15 numerado, gráfico de $/m² con rango P25–P75, vista de celular (lista
  primero, controles de 44 px), contraste AA, foco y lector de pantalla, estados Visitar/Visitado/Descartado con nota,
  comparador que muestra sólo las diferencias, "actualizado hace N días", avisos a verificar y duplicados ocultables.
  Tema oscuro según el sistema. Sin la marca "Zonaprop · desde 1999": "Radar de alquileres · datos de Zonaprop".
- **Novedades sin repetir la búsqueda**: `zonaprop search ... --save NOMBRE` + `zonaprop watch [--notify]`, y las tools
  `save_search`, `saved_searches` y `check_updates` (avisos nuevos por búsqueda y bajas de precio; tope 10 guardadas).
- **`compare_listings`**: de 2 a 4 avisos lado a lado, con lo que difieren.
- **Tu punto de referencia** (`--near "lat,lon"` / `near`): distancia en línea recta por aviso en la búsqueda, el
  Excel, el comparador y el dashboard, donde además pesa en el orden y se recuerda entre visitas.
- **"Para entrar (estimado)"**: primer mes + depósito + comisión (`--deposit-months`, `--fee-months`; por defecto 1 y
  0). En el Excel, el dashboard (editable) y `compare_listings`. Si el aviso dice cuánto depósito pide, usa eso.
- **Condiciones del alquiler por texto** (`zonaprop/conditions.py`): ajuste (índice y frecuencia), contrato,
  depósito, garantías, disponibilidad, piso, ascensor y orientación, con evidencia. En cada aviso (`conditions`),
  el Excel, el dashboard y el comparador. Medido contra 264 avisos etiquetados por un agente independiente.
- **Más tipos de búsqueda verificados en vivo** (9/12): venta en USD, alquiler temporario (deja de ser un supuesto),
  casas, PH, locales y oficinas en alquiler y venta de casas en GBA. Con los datos reales se ajustó: precios absurdos
  descartados aunque no se filtre por moneda (pisos propios para cocheras); `sin_expensas` sólo en deptos en
  alquiler; expensas mayores que el alquiler sólo son dudosas en viviendas; el título dice "alquileres temporarios".
- **Datos de prueba anonimizados**: sin nombres de anunciantes, matrículas, usuarios ni alturas o
  coordenadas exactas en el corpus, los gold, los ejemplos y `data/`. El gate (Q4) lo controla.
- **Revisión final de calidad y seguridad** (tres revisores independientes): 1 hallazgo alto (expresión regular que se colgaba en `conditions.py`), 1 medio y 8 bajos,
  corregidos con test (`REVIEW.md`). `check_updates` tiene un tope total de 60 páginas por llamada.
- Expensas mayores que el alquiler también se marcan como `expensas_dudosas`.
- Gate: los tests de navegador del dashboard son obligatorios (Playwright en `dev`; un skip hace fallar Q2).
- `scripts/scorecard.py`: la misma medición en cada versión.

## 0.5.0 · 2026-11-27

Instalador universal, asesor MCP interactivo y rediseño ejecutivo de salidas (Excel + Dashboard).

- **Instalador universal (`zonaprop install`)**: registra `zonaprop-mcp` con rutas absolutas sin pisar otras tools en
  Claude Code, Claude Desktop, Antigravity, Gemini CLI, Codex, OpenCode, GitHub Copilot CLI y Cursor; enlaza `zonaprop`
  en `~/.local/bin`, instala la skill `/zonaprop-asesor` y suma transporte HTTP (`zonaprop mcp --http`) para clientes remotos.
- **Asesor conversacional y filtros ampliados**: prompt MCP `asesor_zonaprop`, tool `catalog_info`, soporte para
  tipologías comerciales/industriales (`galpon`, `deposito`, `local`, `oficina`, `consultorio`, `cochera`, `terreno`),
  `--usage habitacional|profesional|comercial`, `--without` / `exclude` (p. ej. sin amoblar), `--m2-min/--m2-max`,
  `--expenses-max`, `--total-max` (alquiler + expensas) y apertura automática (`--open` / `open_files=True`).
- **Progreso en vivo en la CLI**: barra interactiva con spinner en `stderr` en terminales TTY, líneas limpias al
  redirigir y `--no-progress`, sanitizando secuencias de control/escape en etiquetas.
- **Excel ejecutivo (`zonaprop/tracker.py`)**: identidad editorial Zonaprop, apertura directa en `Resumen` sin grilla,
  bloque estadístico institucional (`Máx`, `P75`, `Mediana`, `P25`, `Mín`), vínculos entre hojas en verde (`#15803D`),
  columna `Subte más cercano`, fórmula viva `Vs. Zona (%)` (`AVERAGEIFS`), `DataBar` en `m²`, Top 10 de oportunidades,
  2 gráficos nativos (`openpyxl.chart`) y links a Google Maps / Street View 360°.
- **Dashboard proptech (`zonaprop/dashboard.py`)**: identidad *Papel & Ladrillo* (modo claro y oscuro), tira unificada
  de KPIs, chips de filtros activos removibles, fichas fotográficas con descuento vs. barrio, red de Subte CABA offline
  (90 estaciones), POIs en vivo vía Overpass (colectivos, bares, educación, estacionamientos, parques), pin arrastrable
  de radio, capas Esri + USIG GCBA compatibles con `file://` sin bloqueo `403`, soporte opcional de `ZP_GOOGLE_MAPS_KEY`,
  favoritos, comparador lado a lado y exportación CSV.

## 0.4.0 · 2026-11-26

Filtros propios: no depender de los filtros de Zonaprop, que pierden avisos.

- **Búsqueda por área real** (`--area "belgrano+300m"`, `"belgrano,nunez+200m"`, `"-34.56,-58.45 r=1200m"`):
  consulta los barrios vecinos y se queda con lo que cae adentro del polígono oficial de CABA más el margen.
  Medido: 72 de 252 avisos cargados como "Belgrano" (28,6 %) están fuera del barrio oficial.
- **Atributos por texto** (`--need balcon`, `--avoid-no mascotas`): 14 atributos (balcón, terraza, mascotas, aire,
  cochera, dueño directo, apto profesional, amoblado, luminoso, pileta, seguridad, lavadero, apto crédito,
  seguro de caución) con sí / no / no dice y la frase que lo prueba. Entiende negaciones ("no se aceptan
  mascotas", "preinstalación para aire"). Banco de pruebas de 264 avisos etiquetados a mano.
- **Excel de seguimiento** (`--tracker seguimiento.xlsx`): links, WhatsApp publicado, atributos, distancia al área
  y columnas tuyas (visto, contactado, visitado, me gustó, notas) que se conservan entre corridas.
- **Dashboard** (`--dashboard mapa.html`): mapa OpenStreetMap con el área, filtros, gráficos de precio y ranking.
- MCP: `search_listings(area, need, avoid_no)` y la tool `export_outputs` (escribe sólo en `~/.zonaprop/salidas/`).
- Paginación: al sitio se le pide siempre "más recientes" y el orden se aplica en casa; por relevancia
  repetía avisos entre páginas y perdía el 13 %.

## 0.3.0 · 2026-11-26

- Code review y security review completos (`REVIEW.md`): 17 hallazgos corregidos, cada uno con test.
- Quality gate y security gate (`scripts/gate.sh`) en hook de pre-push y GitHub Actions; probados con 12 roturas inyectadas.
- Tests: de 15 a 53 (cobertura 92 %), incluye el servidor MCP por stdio y 7 pruebas en vivo opcionales (`ZP_LIVE=1`).
- La CLI acepta todos los filtros como flags (`--rooms`, `--with balcon`, `--price-lt`, `--location`...).
- Ubicaciones ambiguas dan error con opciones; se acepta el id (`V1-C-1003694`) como ubicación.
- Documentación: `docs/ESTRUCTURA.md`, `docs/TESTING.md`, `CLAUDE.md`.

## 0.2.0 · 2026-11-25

- Filtro de balcón y otros tipos de ambiente, descarte de avisos en otra moneda y de precios basura.
- Sub-barrios (Las Cañitas, Olivos) y ubicaciones verificadas contra el sitio.
- Kit portable para Codex, Antigravity y Claude Code; dataset de ejemplo de 545 avisos.

## 0.1.0 · 2026-11-25

- Cliente del endpoint interno, normalizador, SQLite con historial de precios, CLI y servidor MCP.
