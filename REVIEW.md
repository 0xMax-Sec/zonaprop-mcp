# Code review y security review · zonaprop-mcp

Una sección por revisión, de la más vieja a la más nueva: v0.3 (esta primera), v0.4, v0.5 y la de la versión pública 1.0.

Fecha: 2026-11-25 (v0.3.0). Alcance: `zonaprop/` (809 sentencias en 8 módulos), `scripts/`, datos y configuración del kit.
Carga asumida: una persona o un agente, de a una búsqueda por vez, contra un sitio de terceros.

Criterios aplicados: los de **ponytail-review / ponytail-audit** (correcto, seguro, aguanta la carga, testeado,
rápido, liviano; cada hallazgo con un caso concreto) y los de **cloudflare/security-audit** (sólo cuenta lo que
cruza una frontera de confianza real; severidad sólo para lo confirmado). Se aplicaron en una pasada manual más
herramientas automáticas: **no** se corrió el flujo completo de seis fases de Cloudflare con agentes verificadores
independientes, ni se ejecutaron las skills como plugins.

## Qué hace este repo

Consulta el endpoint interno de listados de Zonaprop, normaliza los avisos, los guarda en SQLite con historial de
precios y los expone por CLI y por un servidor MCP. Los datos entran de dos lados: texto escrito por anunciantes
(no confiable) y argumentos del usuario o de un agente.

## Fronteras de confianza

| De | Hacia | Qué podría pasar |
|---|---|---|
| Anunciante (título, dirección, inmobiliaria) | Agente que lee la salida | Instrucciones escondidas en un aviso |
| Anunciante | CSV abierto en Excel | Una celda que se ejecuta como fórmula |
| Anunciante / sitio | Links del reporte | Un link que no va a Zonaprop |
| Agente o usuario (URL, filtros) | Request HTTP | Pedidos a otro host, headers inyectados |
| Entorno (proxy con clave, cookies) | Logs | Credenciales en un mensaje de error |

## Hallazgos (todos reproducidos antes de corregir; todos con test)

### Había que arreglar

1. **Avisos con venta y alquiler tomaban el precio equivocado** (`normalize.py`, `_price`)
   - Problema: un aviso con las dos operaciones devolvía siempre la primera. Buscando alquiler, un depto salía
     como "venta USD 150.000" y el filtro de moneda lo descartaba.
   - Arreglo: se elige la operación que se buscó. Test: `test_listing_with_two_operations_uses_the_searched_one`.
2. **CSV con fórmulas** (`cli.py export`, `scripts/query.py`) · seguridad, confirmado, severidad baja
   - Problema: un título `=HYPERLINK(...)` llegaba crudo a la celda. Al abrir el CSV, Excel lo trata como fórmula.
   - Arreglo: las celdas de texto que empiezan con `= + - @` se anteponen con comilla. Test: `test_csv_export_neutralizes_formulas`.
3. **Se aceptaban URLs de cualquier host y con saltos de línea** (`urlparse.py`) · seguridad, endurecimiento
   - Problema: `https://evil.example/...html` se aceptaba (nunca se le pegaba, pero confundía) y un `\r\n` en la
     URL viajaba al header `Referer`.
   - Arreglo: sólo `https://(www.)zonaprop.com.ar` y slug `[a-z0-9-]`. Test: `test_parse_url_rejects_foreign_or_malformed`.
4. **El link de un aviso podía no ser de Zonaprop** (`normalize.py`) · seguridad, endurecimiento
   - Problema: si el sitio devolvía `javascript:...` u otro dominio en `url`, se guardaba tal cual y terminaba en el reporte.
   - Arreglo: cualquier URL ajena se reemplaza por el link corto armado con el id. Test: `test_listing_url_only_points_to_zonaprop`.
5. **Dos búsquedas a la vez por MCP** (`mcp_server.py`) · aguanta la carga
   - Problema: el SDK corre las tools en hilos. Dos llamadas simultáneas compartían la conexión SQLite sin
     protección y duplicaban el ritmo contra el sitio.
   - Arreglo: un lock, una tool por vez. Test: cuatro llamadas en paralelo, nunca más de una activa.
6. **El auto-aprendizaje de barrios funcionaba una sola vez por proceso** (`service.py`)
   - Problema: en el servidor MCP (vive horas), el segundo barrio desconocido fallaba sin intentar aprenderlo.
   - Arreglo: un intento por ubicación. Test: `test_auto_learn_runs_once_per_location_not_once_per_process`.
7. **Ubicación ambigua resuelta en silencio** (`service.py`)
   - Problema: "centro" existe en varias ciudades; se elegía una por orden alfabético de id.
   - Arreglo: error con las opciones, y se acepta el id (`V1-C-1003694`) como ubicación. Test incluido.

### Convenía arreglar

8. **Un 502 del sitio se informaba como "filtro inválido"** (`client.py`): ahora 502/504 se reintentan; sólo 500 es filtro.
9. **Texto de anunciantes sin límites** (`normalize.py`): se quitan caracteres de control y secuencias de terminal,
   y se acota a 200 caracteres. El servidor MCP avisa al agente que ese texto es dato, no instrucciones.
10. **Filtros desconocidos viajaban al sitio** (`service.py`): `operation`, `currency`, `sort`, `property_type` y
    `room_types` se validan contra los catálogos; un valor inválido falla acá con la lista de válidos.
11. **Credenciales del proxy en los logs** (`client.py`): el mensaje de error de red sólo lleva el tipo de error.
12. **El ritmo se podía poner en cero** (`client.py`): piso de 1 segundo entre requests.
13. **Dependencias sin techo de versión** (`pyproject.toml`): `mcp 2.x` ya había roto la API una vez. Ahora `<3` y `<1`.
14. **`cli.main` hacía diez trabajos** (25 caminos): partida en una función por comando. Errores sin traceback.
15. **Tests faltantes en lo riesgoso**: cliente HTTP 32 % y servidor MCP 0 % → 85 % y 86 %. Total 65 % → 85 % (15 → 42 tests).

### Menores

16. SHA-1 para la clave de búsqueda (no era un control de seguridad): SHA-256.
17. `search.json` listaba comandos sin los filtros: corregido para que la búsqueda se pueda repetir tal cual.

## Queda abierto (no corregido)

- **Instrucciones escondidas en avisos:** mitigado (limpieza, tope de largo, aviso al agente y regla en `AGENTS.md`),
  no eliminado. Qué pasa si un agente igual obedece depende del agente y de sus permisos: *necesita validación* en
  cada host, sin severidad asignada.
- **`new_listings` puede dar falsos nuevos:** sólo mira las primeras páginas; un aviso viejo republicado aparece como nuevo.
- **Duplicados entre inmobiliarias:** el dataset los marca, la herramienta todavía no.
- **Auto-aprendizaje sólo en CABA:** para otras zonas hay que correr `zonaprop learn` o pasar el id.
- **`reporte.html` carga tipografías de Google** al abrirse: un pedido externo desde quien lo abra.
- **Configuración MCP por proyecto:** quien reciba el kit registra un comando local al abrirlo; que lo revise antes de confiar.

## No revisado

- El sitio en vivo (no se le pegó durante este review) ni el comportamiento de Cloudflare fuera del navegador.
- Codex y Antigravity reales; Windows.
- Auditoría con verificadores independientes (fases 3 y 5 de la skill de Cloudflare).

## Veredicto

Sano para el uso previsto. Sin hallazgos de severidad media o alta. `bash scripts/gate.sh` pasa; se verificó que
detecta 12 de 12 roturas inyectadas a propósito (ver `gates/README.md`).

---

# Review v0.4 · filtros propios y salidas

Fecha: 2026-11-26. Alcance: `git diff` de la v0.3 a la v0.4 (33 archivos, ~6.300 líneas): `geo.py`, `attributes.py`,
`tracker.py`, `dashboard.py`, `outputs.py` y los cambios en `service`, `cli`, `mcp_server`, `normalize` y `store`.
Lo hizo un **agente revisor independiente**, que no escribió el código y no tuvo permiso de modificarlo. Cada hallazgo
vino con una reproducción. Las correcciones las hizo quien integró, cada una con su test en `tests/test_security.py`.

Fronteras nuevas: texto del anunciante → Excel / dashboard / detector; agente → archivos de salida;
**Excel previo** (un archivo que pudo armar otro) → merge del seguimiento.

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| M1 | media | Los ejemplos mostraban avisos reales con atributos y ubicación de un detector "de juguete" (202 de 264 distintos del real) | `scripts/build_examples.py` los regenera con el detector y el geo reales, anonimizados |
| M2 | media | Si fallaba el guardado del Excel, el archivo quedaba roto y se perdían las notas | `fsutil.atomic_write`: temporal + `os.replace`, y `.bak` del anterior |
| M3 | media | El export de una búsqueda por área tomaba el `geo` de la última búsqueda que vio el aviso (o ninguno) | Se guarda el área por búsqueda y el export recalcula `geo` contra esa área |
| M4 | media | Datos personales en fixtures y ejemplos (nombres de particulares con domicilio, handles) | Ejemplos anonimizados. Corpus y gold: cerrado el 2026-12-09 (ver § M4 cerrado) |
| B1 | baja | Fórmulas de un Excel previo manipulado (`=WEBSERVICE` en Notas) sobrevivían al merge | Ninguna celda que empiece con `=` se guarda como fórmula, salvo Total y $/m² |
| B2 | baja | La carpeta de salida seguía symlinks | `os.replace` reemplaza el link; `OUTPUT_DIR` symlink se rechaza |
| B3 | baja | Un área grande (54 zonas) pasaba el tope de páginas del MCP | El MCP rechaza áreas con más zonas que el tope; la CLI limita zonas × páginas a 200 |
| B4 | baja | Backtracking cuadrático (1,5 s con "mascotas" × 2.500) | Cuantificadores acotados `\w{0,15}`: 7 ms |
| B5 | baja | Una zona `__proto__` rompía el ranking del dashboard | `Object.create(null)` |
| B6 | baja | Excel previo corrupto: excepción sin capturar | `ValueError` con mensaje claro (apunta al `.bak`) |
| B7 | baja | Dos búsquedas con el nombre por defecto se fusionaban en el mismo Excel | El nombre por defecto sale del `search_key` |
| B8 | baja | La clave de búsqueda dependía de cómo se escribió el área | Se hashean barrios, círculos y margen, no el texto |
| B9 | baja | Contadores inflados (repetidos entre zonas, "sin verificar" de descartados) | Todo aviso evaluado queda visto; "sin verificar" sólo cuenta aceptados |
| B10 | baja | Excel previo con una celda formateada en la fila 100.000: 9 s con el lock tomado | Tope de 20.000 filas y corte tras 200 vacías seguidas |
| B11 | baja | La CSP permitía cualquier script de unpkg | Sólo la URL exacta de Leaflet 1.9.4 (con SRI) |
| B12 | baja | Los controles de la v0.4 no estaban en el gate S1 | Agregados a `tests/test_security.py` |

Menores corregidos: notas duplicadas en modo área, `apto_credito` en el docstring del MCP, `safe_name` translitera
("ñandú" → "nandu") y evita nombres reservados de Windows, `description` y la evidencia marcadas como no confiables
en las instrucciones del MCP, caracteres "tag" (U+E0000–E007F) fuera de la evidencia, `defusedxml` declarado.

**Queda abierto:** anonimizar `tests/fixtures/corpus_belgrano_2amb.jsonl`, `gold_attributes.jsonl`,
`api/response.example.json` y `data/` (M4; hecho el 2026-12-09, ver § M4 cerrado); el dashboard dibuja sólo el primer
círculo y no dibuja el margen de los polígonos; no se probó en Excel/LibreOffice reales ni en Windows.

# Review v0.5 · instalador, MCP HTTP y salidas ampliadas

Fecha: 2026-12-02. Alcance: cambios sin commitear sobre la v0.4: `installer.py` (nuevo), transporte `--http`/`--sse`
de `mcp_server.py`, `outputs.py`, `client.py`, `service.py`, y el crecimiento de `dashboard.py` y `tracker.py`.
Lo hicieron **tres agentes revisores independientes** (instalador · servidor MCP · salidas), sin permiso de modificar.
Quien integró reprodujo cada hallazgo antes de corregirlo; cada corrección tiene test.

Fronteras nuevas: **cliente HTTP remoto vía túnel** → tools MCP; configs de otros harnesses del usuario → instalador.

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| M1 | media | El MCP HTTP en loopback no exigía token. Un túnel que reescribe `Host` a `localhost` (arreglo habitual del 421) dejaba a cualquiera leer la base, disparar búsquedas desde tu IP y escribir en `salidas/`. El README llevaba justo a ese caso | `ZP_MCP_TOKEN` (≥ 16) obligatorio en todo transporte HTTP/SSE; README y AGENTS actualizados |
| B1 | baja | Fórmula matricial (`ArrayFormula`) en un Excel previo sobrevivía al merge: el control de B1 v0.4 sólo miraba strings `=...` | `_put` neutraliza por `cell.data_type == "f"` |
| B2 | baja | El `.bak` de `atomic_write` seguía un symlink plantado en `<archivo>.bak` (instalador, salidas y tracker) | Copia a temporal + `os.replace` |
| B3 | baja | Reinstalar borraba el `env` propio de la entrada (`ZP_COOKIES`, `ZP_PROXY`) y otras claves; con `--uninstall` se iba también del `.bak` | Merge: lo nuevo pisa sólo sus claves (JSON y Codex) |
| B4 | baja | `--uninstall` borraba el `~/.local/bin/zonaprop` de otra instalación (pipx/uv) | Sólo borra links que apuntan a este venv (`skipped_foreign`) |
| B5 | baja | Un `SKILL.md` editado se pisaba sin backup y el uninstall lo borraba | Backup al pisar; el uninstall deja los modificados (`skipped_modified`) |
| B6 | baja | `build_examples.py` metía `ZP_GOOGLE_MAPS_KEY` del entorno en el dashboard de ejemplo del repo (S5 lo detecta como alta entropía, pero no debería llegar) | Pasa `google_maps_key=""` |
| I1 | info | Ruta sin escapar en el comando HTTP sugerido para copiar y pegar | `shlex.quote` |

También: `test_advisor_mcp` levantaba un uvicorn real sin token y colgaba la suite (ahora mockeado); 3 tests de
`test_installer` desactualizados; el `global` del transporte pasó a un dict de estado.

**Queda abierto:** reinstalar en Codex conserva sólo `env` (otras claves propias como `startup_timeout_sec` se pierden);
el install todavía re-apunta un link ajeno en `~/.local/bin` (comportamiento testeado, decidir si pedir `--force`);
un `~/.claude/skills` symlink aborta después de escribir los configs; `~/.claude.json` sin lock frente a Claude Code
corriendo (race, no reproducido); `open_files` depende de que la app HTTP se levante vía `run_server`; sin tope de
tamaño para el `.xlsx` previo (zip bomb, el archivo es del usuario). M4 de la v0.4 seguía abierto (cerrado después: ver § M4 cerrado).

## Salidas v0.5 (2026-12-09) · fronteras nuevas

No fue un review independiente: lo implementaron dos agentes (Excel / dashboard) y lo verificó quien integró (diff,
capturas, gate, `docs/SCORECARD.md`). Revisado después: ver § Review de capa 2.

| Frontera | Control | Test |
|---|---|---|
| Columnas propias del usuario en un Excel previo → Excel nuevo | Texto por `csv_safe`, tope 20 columnas y 500 caracteres; nunca fórmula | `test_user_added_columns_never_become_formulas` (falla sin el saneo: verificado) |
| Nota y estado por aviso en `localStorage` → fichas, comparador y CSV | Sólo `textContent`; tope 280 caracteres; CSV sin fórmulas; todo acceso en `try/catch` | `test_hostile_note_and_title_stay_text`, `test_works_without_storage`, `test_csv_shortlist_only_marked` |
| `flags` y `posibleDuplicadoDe` del aviso → Excel y dashboard | Sólo etiquetas conocidas (`tracker.flag_labels`); id de duplicado sólo si es numérico | `test_vs_zona_and_flag_labels_are_shared_definitions` |
| `start_page` pedido por un agente | Tope `MAX_START_PAGE` | `test_mcp_search_clamps_start_page_and_reports_coverage_and_flags` |

Sin cambios en los invariantes: CSP con hash del único script, cero `innerHTML` (el top 15 del mapa usa `DivIcon` con
`className` + `textContent`), SRI, links sólo a Zonaprop y Google Maps, 3 columnas-fórmula. La CSP perdió dos hosts de
imágenes (USIG y osm.fr) porque esos mapas base se quitaron.

## Búsquedas guardadas, comparador y condiciones (2026-12-09) · fronteras nuevas

Igual que la sección anterior: implementado por agentes y verificado por quien integró. Revisado después: ver § Review de capa 2.

| Frontera | Control | Test |
|---|---|---|
| Búsquedas guardadas en la base (`config`, `watch:*`) → `check_updates` / `zonaprop watch` | Filtros validados al guardar; al leer, una entrada ilegible o con claves de más queda como error y no frena a las otras; tope de 10; páginas por chequeo acotadas | `test_saved_search_is_validated_capped_and_survives_a_broken_entry` |
| `notify-send` desde `zonaprop watch --notify` | Comando fijo sin shell; el texto son sólo cuentas, nunca texto de avisos | `cmd_watch` (revisión de código; sin test: depende del escritorio) |
| `near` ("lat,lon") de un agente o de la CLI → búsqueda, Excel, dashboard | `geo.parse_point`: sólo dos números dentro de Argentina; en el Excel sólo números; en el dashboard se valida de nuevo y va como `float` | `test_near_point_is_parsed_strictly`, `test_distance_to_your_point_column_only_shows_when_there_is_one` |
| Supuestos de "Para entrar" (meses de depósito y comisión) → Excel, dashboard, `compare_listings` | Numéricos entre 0 y 6 o `ValueError`; en el dashboard, lo guardado en `localStorage` se valida igual | `test_entry_cost_is_first_month_plus_deposit_and_fee`, `test_mcp_near_and_entry_cost_reach_compare_and_exports` |
| Texto del aviso → `conditions` → Excel, dashboard, MCP | Extractor con texto acotado y cuantificadores acotados; `tracker.condition_texts` relee `conditions` como dato no confiable (sólo valores conocidos) antes de mostrarlo | `test_hostile_text_is_bounded`, `test_condition_texts_are_plain_language_and_ignore_garbage` |
| `compare_listings(ids)` | De 2 a 4 ids; sólo avisos ya guardados | `test_mcp_save_search_check_updates_and_compare` |

## M4 cerrado (2026-12-09) · datos de prueba anonimizados

El hallazgo M4 del review v0.4 ("datos personales en fixtures y ejemplos") queda corregido en el árbol actual:

| Archivo | Qué se quitó |
|---|---|
| `tests/fixtures/corpus_belgrano_2amb.jsonl` | 215 anunciantes → "Anunciante N"; nombres de personas e inmobiliarias, usuarios, sitios y códigos de publicación en el texto de 145 avisos → `[anunciante]` (lista armada por un agente que leyó los 264 avisos; no está en el repo); números de matrícula en cero (la sigla queda: la usa el detector de "dueño directo"); alturas a la cuadra; coordenadas a 3 decimales (~100 m); URL corta |
| `gold_attributes.jsonl` · `gold_conditions.jsonl` | Las mismas tachaduras en las frases de evidencia |
| `api/response.example.json` · `api/normalized.example.json` | Anunciante, id de anunciante, altura y coordenadas |
| `data/2026-11-25_deptos-2amb-balcon/` | 167 alturas exactas → a la cuadra (JSON, CSV y reporte). No tenía nombres |
| `examples/salidas/` · `docs/img/` | Regenerados desde el corpus anonimizado |

Control: `scripts/check_data.py` (Q4 del gate) falla si reaparece un anunciante con nombre, una matrícula con número, un
usuario o una altura o coordenada exacta. Después de anonimizar, los detectores miden igual (gold de atributos y de
condiciones ≥ 95 % en las dos mitades).

**Lo que NO cubre:** los ids y links de los avisos siguen siendo reales (son avisos públicos; sin ellos los ejemplos no
abren nada).

La versión pública arranca sin historia previa: las versiones sin anonimizar no forman parte de este repo.

## Review de capa 2 (2026-12-09) · antes de publicar

Tres revisores independientes, sin permiso de modificar, sobre todos los cambios hechos desde la v0.5: seguridad
del motor y el MCP, seguridad de las salidas, y código que sobra. Quien integró reprodujo cada hallazgo antes de
corregirlo; cada corrección tiene test.

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| A1 | **alta** | ReDoS en `conditions.py` (`CAUCION_BRANDS_RX`): "seguro de caución" + 30 puntos no terminaba en 30 s, con el lock del MCP tomado. Texto que puede aparecer sin malicia | Palabras `[a-z]+` y separadores `[^a-z0-9]` que no se solapan; además `extract` colapsa los espacios antes de buscar (miles de espacios seguidos tardaban 6 s). 6 textos hostiles en `test_hostile_text_is_bounded` |
| M1 | media | El control de datos personales no veía alturas exactas en títulos y descripciones (quedaban 23 en 15 avisos), ni revisaba los gold, ni teléfonos, emails o variantes de matrícula | Corpus y gold corregidos; `check_data.personal_text_errors` cubre texto libre y evidencias (`test_personal_data_guard_catches_what_must_not_be_published`) |
| B1 | baja | CSV del dashboard: con separador `;` (configuración regional de Argentina) una dirección `x;=cmd…` abría una celda con fórmula; un `\r` en la nota guardada partía la fila | `esc` quita caracteres de control y neutraliza fórmulas también después de `;` |
| B2 | baja | Excel previo con una celda en `XFD1`: 3 s y 867 MB con 200 filas (reabría B10 por columnas) | Lectura con `max_col` acotado |
| B3 | baja | Una columna propia llamada como una del kit ("notas", "Me gustó", "id ") pisaba notas y estados | Gana la primera columna con ese encabezado |
| B4 | baja | Estado guardado en `localStorage` sin validar contra claves propias (`"constructor"`) | `hasOwnProperty` sobre los tres estados |
| B5 | baja | `check_updates`: el tope era por búsqueda; 10 áreas guardadas = 160 requests en una llamada | Presupuesto total de 60 páginas por llamada, repartido |
| B6 | baja | Entradas `watch:*` plantadas en la base: más de 10 búsquedas, JSON muy anidado (`RecursionError`), nombres con secuencias de escape | `watches()` sólo acepta nombres `[a-z0-9-]{1,40}`, corta en el tope y atrapa el error |
| B7 | baja | Un aviso con `mainFeatures` nulo abortaba la búsqueda y todo el chequeo de novedades | `normalize` lo saltea; `check_updates` aísla el error por búsqueda |
| I1 | info | `img-src` permitía `unpkg.com` sin necesidad | Quitado |

Código que sobraba (revisor de calidad): se quitaron una constante y un selector sin uso, dos funciones de una línea y
parámetros que nunca variaban. Se dejó como está, por decisión: la barra de progreso de la terminal, la entrevista del
asesor escrita en tres lugares (la redacción no es idéntica) y el segundo parser de `--http`.

**Queda abierto:** con `ZP_GOOGLE_MAPS_KEY`, la CSP permite `maps.googleapis.com` entero y `*.googleapis.com` (no se
pudo verificar sin red qué hosts exactos necesita Google); el SDK de Google se carga sin SRI. Garantías y
orientación del extractor: 95,3 % en una tercera muestra independiente (91,3 % y 94,7 % en la segunda), justo en la meta
y dentro del margen de la muestra (± 3,5 puntos; detalle en `docs/TECNICO.md`).

**Cierre 1.0.0 (review automático del commit):** la regla de garantía propietaria aceptaba texto pegado con `\s*`
después del ancla y, con "gtia" repetido sin espacios, se volvía cuadrática (0,27 s en el tope de 20.000 caracteres;
bajo el límite del test, pero evitable). Ahora el texto pegado sólo puede ir directo a la palabra clave (0,006 s);
test `pegado` en `tests/test_conditions.py`. Las salidas sobre los 564 avisos etiquetados no cambian.

## Auditoría de publicación (2026-12-09)

Antes de abrir el repo, tres lecturas independientes sobre el árbol publicado: un visitante (README y documentos), una
instalación desde un clon limpio y una auditoría de datos personales que no usó el control propio (`check_data.py`).

**Lo que el control no veía y la auditoría encontró** (todo corregido, con test en `tests/test_scripts.py`):

- Un nombre y apellido en una frase de evidencia que no era cita del corpus. Ahora cada evidencia tiene que ser una
  cita literal del corpus anonimizado.
- Matrículas y una dirección reales usadas como ejemplo dentro del test del propio control. Ahora son inventadas.
- Alturas exactas en descripciones cuando la calle venía sin tilde, con "Av."/"Calle" o pegada a otra palabra, y
  domicilios de oficinas de anunciantes ("Santa Fe 1234, Oficina", "Av. … 742 caba"). El control arma la lista de
  calles con todas las direcciones del kit, sin tildes ni prefijos, y suma dos patrones generales.
- Tomo, libro y folio con número (equivalen a una matrícula): van en cero.
- Nombres comerciales y códigos internos de publicación sueltos en el texto: tachados a mano.
- Notas libres del etiquetador en el gold de atributos: se quitaron, porque no hay forma de controlarlas.
- Piso, unidad, entrecalles y códigos en 69 direcciones de `data/`: la dirección termina en la altura.

**Segunda pasada de la misma auditoría**, sobre el árbol ya corregido: confirmó cada punto y sumó cuatro, también
corregidos. Tomo y folio abreviados ("Tº 1 - Fº 26"); un comentario del propio control que citaba dos domicilios
reales; piso, unidad y entrecalles en 48 direcciones del corpus (ahora terminan en la altura, igual que en `data/`); y
dos avisos cuyo texto prohíbe expresamente su reproducción y extracción: se les retiró título y descripción (quedan
sus datos numéricos y sus etiquetas pasaron a "no dice"), así que 262 de los 264 avisos conservan texto. Leyó a mano
otras 40 descripciones sin encontrar nombres, teléfonos ni códigos.

**Límite conocido:** el control busca formas (calles conocidas, prefijos, lo que sigue al número). Un domicilio en una
calle que no figura en el kit, sin "Av." y sin "piso/caba/oficina" después, no lo detecta; la auditoría leyó a mano
42 descripciones y no encontró otros. Los ids y links de los avisos son reales: es seudonimización, no anonimato total.

**Instalación limpia:** todo lo que dice el README funciona en un clon nuevo. Se corrigieron la versión vacía que
informaba el servidor MCP, seis subcomandos sin descripción en `zonaprop --help` y la carpeta `build/` sin ignorar.

**Cambio de criterio:** la documentación ya no explica cómo saltear el bloqueo de Cloudflare (cookie del navegador,
proxy residencial). Si el sitio bloquea, la indicación es bajar el ritmo y probar más tarde.

## Review de capa 2 (2026-12-10) · tests nuevos e instalador de Codex

Dos revisores independientes, sin permiso de modificar, sobre el cambio desde el commit publicado (`1abc676`):
calidad (`ponytail-review`) y seguridad (`security-audit` en modo guía, sin red y con HOME falso). Ninguno encontró
bloqueos: sin "Must fix" y sin hallazgos `confirmed` de severidad media o más. Quien integró reprodujo cada punto antes
de corregirlo; cada corrección tiene un test que falla sin ella.

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| C1 | baja | Desinstalación a medias: con `zonaprop` declarado inline en el `config.toml` de Codex, `zonaprop install --uninstall` cortaba en Codex y dejaba registrado Cursor, los links y las skills (regresión del propio cambio) | `install_all` procesa todos los harnesses, links y skills y recién al final lanza el error del que falló |
| C2 | baja | Los comentarios del usuario que seguían al bloque de zonaprop al final de `config.toml` se perdían al instalar o desinstalar (ya pasaba antes) | El reescritor los conserva también cuando el bloque es lo último del archivo |
| C3 | baja | `zonaprop.command = …` con punto más un encabezado `[mcp_servers.zonaprop.env]`: instalar decía "TOML inválido" y desinstalar devolvía `removed` dejando la entrada | Postcondiciones en lugar de pre-escaneo: si después de reescribir `zonaprop` sigue declarado, o el bloque nuevo choca con uno existente, error claro y archivo intacto |
| C4 | info | `mcp_servers = 5` (TOML válido) terminaba en `AttributeError` (ya pasaba antes) | "mcp_servers debe ser una tabla" al instalar; al desinstalar, sin cambios |
| C5 | info | El regex del encabezado era cuadrático: 125 KB de espacios en una línea, 6 s. Sólo el usuario contra su propio archivo | Alternativas que no se solapan; test con tope de tiempo |
| C6 | — | Cuatro tests nuevos no detectaban una mutación del código: Bearer con token incorrecto fuera del control S1, orden por precio cruzado (el esperado salía de la misma tabla), resumen de `install` reemplazado por otro texto, página de inicio de una URL paginada | Los de Bearer pasaron a `tests/test_security.py`; los otros afirman valores literales y el comportamiento, no el texto. Cada mutación se volvió a correr y ahora falla |
| C7 | — | El README decía "≥ 95 % en cada condición del alquiler" citando el corpus con el que se ajustaron las reglas | Cita la medición sobre avisos que el extractor no había visto |

**Queda abierto de este review:**

- Al reescribir el `config.toml` de Codex, los fines de línea CRLF (y U+2028/U+0085 dentro de comentarios) pasan a
  `\n`, y un archivo con BOM se rechaza como TOML inválido. Sin pérdida de contenido.
- `scripts/check_secrets.py` saltea `graphify-out` en cualquier nivel del árbol, igual que ya hacía con `gate-report`.
  Git lo ignora a cualquier profundidad, así que sólo entraría con `git add -f`.
- `scripts/scorecard.py`: `--note` se guarda y ya no se muestra; la tarjeta muestra la última etiqueta del JSON.
- `tests/test_normalize.py` importa helpers privados del normalizador y `tests/test_geo.py` usa `_scope.__wrapped__`:
  un renombre interno los rompe.

**No revisado:** Windows, cómo lee el parser real de Codex un BOM o un encabezado con espacios (sólo `tomllib`), y el
render de los `<details>` del README en GitHub.

## Review de capa 2 (2026-12-15) · instalador de 15 clientes y tests por mutación

Un revisor de seguridad independiente, sin permiso de modificar, sin red y con HOME falso, sobre el cambio del
instalador (7 clientes nuevos, variables de entorno, OpenCode V2). No encontró pérdida de datos ni escritura a un
archivo ajeno. Quien integró reprodujo cada punto con el script del revisor antes y después de corregir; cada
corrección tiene un test en `tests/test_installer_harnesses.py`.

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| H1 | baja | Con `XDG_CONFIG_HOME`, `GEMINI_CLI_HOME` o `APPDATA` apuntando a un symlink se escribía a través de él (con `CODEX_HOME` y `CLAUDE_CONFIG_DIR` no). Regresión del cambio | La frontera del control es la carpeta que nombra la variable, para las seis |
| H2 | media | Un `opencode.jsonc` con comentarios hacía fallar siempre instalar, simular y desinstalar. Regresión del cambio | Queda intacto y la entrada va en `opencode.json` al lado (el binario de OpenCode lee los dos) |
| H3 | media | Una config ilegible, una carpeta sin escritura o una config que es un directorio cortaban con traceback y dejaban sin procesar a los clientes siguientes, los enlaces y la skill (ya pasaba antes; con 15 clientes es más probable) | Cada cliente, los enlaces y la skill fallan por separado; el primer error se informa al final |
| H4 | baja | OpenCode: un servidor del usuario llamado `servers` sin `type` ni `command` se tomaba por el contenedor V2 | Se decide por forma (todos los valores son objetos), no por nombre de clave |
| H5 | baja | En Python 3.11 y 3.12 una carpeta sin permiso de cualquier cliente abortaba la detección, aunque se pidiera otro | La detección tolera `OSError` |
| H6 | info | `--dry-run` anunciaba una skill menos que la corrida real cuando sólo existía `~/.gemini` | El simulacro cuenta la carpeta que va a crear el cliente Antigravity |
| H8 | info | Un número fuera de rango (`1e999`) se reescribía como `Infinity`, JSON inválido | Error con el nombre del archivo, sin tocarlo |
| H9 | info | `APPDATA` relativo se resolvía contra el directorio actual | Se ignora, igual que las otras variables |

Segunda pasada del mismo revisor sobre las correcciones: H1 a H6, H8 y H9 ya no se reproducen, y revirtiendo cada
corrección a mano algún test falla. Encontró cuatro puntos menores, también corregidos con test:

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| N1 | baja | Un `opencode.jsonc` que es un FIFO colgaba cualquier instalación, pidiera el cliente que pidiera (lo introdujo la corrección de H2) | Sólo se leen archivos regulares |
| N2 | baja | Instalar en un `.jsonc` plano, agregarle después un comentario y desinstalar devolvía "sin cambios" y dejaba la entrada (ídem) | Si el `.jsonc` comentado declara `zonaprop`, se avisa que hay que cambiarlo a mano, al instalar y al desinstalar |
| N3 | info | Un JSON con 200.000 niveles de anidamiento terminaba en `RecursionError` y frenaba a los clientes siguientes | Error de ese cliente, con el nombre del archivo |
| N4 | info | Con una variable que es symlink y otra más profunda que contiene la ruta, el control de symlinks miraba sólo la más profunda | Ninguna de las carpetas de variables que contienen la ruta puede ser un enlace |

Un segundo revisor, también de sólo lectura, sobre los cambios de lógica (CLI, geo, Excel, URL, scripts) y el
workflow de instalación. Confirmó que las cinco correcciones son correctas y que sus tests fallan sin ellas, y encontró:

| # | Sev. | Hallazgo | Corrección |
|---|---|---|---|
| L1 | alta (sólo Windows) | `--json > archivo` salía en cp1252: el JSON dejaba de ser UTF-8 y el workflow de instalación habría fallado en sus tres jobs de Windows. Emulado en Linux, no corrido en Windows | La CLI escribe siempre en UTF-8; test con la codificación forzada |
| L2 | media | Con precio y expensas en dólares, el dashboard no sumaba las expensas en "Para entrar" (el Excel sí) y las rotulaba en pesos | Misma regla que el Excel; caso nuevo en el test que compara las dos cuentas en el navegador |
| L3 | media-baja | `mas-de-2-habitaciones`, `desde-2-hasta-3-ambientes` o `hasta-2-ambientes` dejaban `mas-de`/`desde`/`hasta` como nombre de ubicación: 8 páginas contra el sitio buscándola | Error claro antes de salir a la red (no se inventa qué significa cada rango); `mas-de-1-ambiente` en singular se acepta |
| L4 | baja | El test de coordenadas negativas pasaba sin el arreglo en Python 3.14+ | Mira lo que recibe argparse, en cualquier versión |
| L5 | baja | El arreglo no cubría el flag abreviado (`--nea`) | Cubre los prefijos que argparse acepta |
| L6 | baja | El aviso de área fuera de CABA no miraba el tamaño del margen: `villa urquiza+300m` no avisaba (ya pasaba antes) | Avisa si el barrio toca el borde o si un punto a la distancia del margen queda a más de 100 m de todo barrio (los diques de Puerto Madero no cuentan) |
| L7 | baja | El formato en dólares de las expensas se perdía al regenerar el Excel cuando la fila no tenía fórmula de total | El formato sigue la moneda de las expensas y se relee de la celda |

Defectos que destaparon los tests nuevos, corregidos en la causa con su test: `mas-de-N-ambientes` leído como N exacto;
`--near`/`--area` con coordenadas negativas en Python 3.11 a 3.13; `villa real+300m` sin aviso de área fuera de CABA;
total del Excel sin las expensas cuando precio y expensas están en dólares; celdas CSV con tabulación o retorno de
carro en `scripts/query.py`; títulos sin anonimizar y regex vacío en `scripts/`; `uvicorn` sin declarar; y el 26,6 %
publicado, que era 28,6 %.

**Queda abierto de este review:**

- H7: desinstalar con una variable de entorno distinta de la usada al instalar no encuentra la entrada (queda en la
  ruta anterior). Documentado en el README; no se buscan las dos rutas.
- Una clave duplicada en el JSON del usuario se pierde al reescribir (queda en el `.bak`); un `.bak` propio del
  usuario se pisa; el archivo reescrito queda en modo 0600.
- OpenCode nuevo sin config: se escribe el formato V1 (`mcp.zonaprop`), que su documentación sigue aceptando.
- Tests por mutación (mutmut, sólo tests en proceso): la corrida inicial mataba cerca del 70 % de las mutaciones
  evaluadas. Después de los tests nuevos sobreviven, por módulo: `conditions` 1, `fsutil` 2, `outputs` 3, `client` 6,
  `normalize` 7, `dashboard` 17, `attributes` 21, `urlparse` 26, `service` 33, `mcp_server` 43, `geo` 57 y `store` 71
  (68 son mayúsculas del SQL). Quien los escribió los clasificó como equivalentes o de texto; no se volvió a medir
  después de las correcciones de este review. `cli.py` y `tracker.py` tienen tests nuevos pero quedaron sin la segunda
  medición, y `installer.py` no se midió.
- Correr mutaciones ejecuta el abridor real del sistema cuando la mutación quita una validación: hay que
  reemplazarlo por un comando que no haga nada antes de lanzarlas.
- `_BearerAuthApp` cierra con `websocket.close` los websockets sin token; no se probó contra un cliente websocket real
  (el servidor no publica rutas de ese tipo).

- El aviso de área fuera de CABA es por muestreo (12 direcciones por vértice): con márgenes de varios kilómetros puede
  no avisar en un barrio que apenas llega al borde.
- `scripts/build_examples.py` no quita teléfonos ni alturas de los títulos: hoy la entrada es el fixture ya anonimizado.
- Qué rangos emite de verdad el sitio en sus URLs (`mas-de-N`, `desde-N-hasta-M`) no se verificó contra zonaprop.com.ar.

**No revisado:** los 7 clientes nuevos y OpenCode con el cliente real (sólo contra su documentación y, en OpenCode,
el binario instalado); Copilot CLI; Windows y macOS reales (`install.yml` todavía no corrió en GitHub); concurrencia
con un cliente que reescribe su config mientras se instala.
