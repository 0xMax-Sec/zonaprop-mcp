# zonaprop-mcp · detalle técnico

Scraper y servidor MCP de Zonaprop sobre su endpoint interno `POST /rplis-api/postings`
(el mismo que usa el frontend). Una request = 30 avisos con todos los campos, sin
parsear HTML. SQLite local con historial de precios y detección de avisos nuevos.

## Instalación

Está en el README: [En dos pasos](../README.md#en-dos-pasos) (`pipx install` + `zonaprop install`) y, para trabajar
sobre el código, [Para desarrollar](../README.md#para-desarrollar) (`bash scripts/setup.sh`).

`zonaprop probe` es la primera prueba real: pide alquileres en CABA fuera del navegador. `"ok": true` con `total`
~31.800 = listo. Si da `"blocked": true`, ver [Cloudflare](#cloudflare-si-probe-da-blocked).

Para registrar el servidor a mano en Claude Code, sin `zonaprop install`:

```bash
claude mcp add zonaprop -- /ruta/absoluta/a/zonaprop-mcp
```

Tools: `search_listings`, `new_listings`, `save_search`, `saved_searches`, `check_updates`, `compare_listings`,
`export_outputs`, `get_listing`, `price_history`, `price_drops`, `catalog_info`, `db_stats`. Aceptan una URL de Zonaprop tal cual o filtros sueltos.

## CLI

```bash
# URL del sitio + filtros que la URL no expresa
zonaprop search https://www.zonaprop.com.ar/departamentos-alquiler-nunez.html \
  --rooms 2 --with balcon --currency ars --price-lt 1300000 --pages 20 --json
# sin URL
zonaprop search --operation rent --type departamentos --location las-canitas --rooms 2 --with balcon
zonaprop search https://www.zonaprop.com.ar/inmuebles-alquiler-capital-federal.html --pages 2
zonaprop search https://www.zonaprop.com.ar/departamentos-alquiler-palermo-2-ambientes.html --sort newest
zonaprop new    https://www.zonaprop.com.ar/departamentos-alquiler-palermo.html   # 1ra vez = línea de base
zonaprop drops --since 2026-11-01      # bajas de precio entre corridas
zonaprop history 60249611
zonaprop export avisos.csv              # o .jsonl con el schema completo
zonaprop learn  https://www.zonaprop.com.ar/inmuebles-venta.html --pages 10   # pobla ubicaciones fuera de CABA
```

### Condiciones del alquiler: cuánto se puede confiar

`zonaprop/conditions.py` extrae del texto ajuste, contrato, depósito, garantías, disponibilidad, piso, ascensor y
orientación. Se midió tres veces:

- **Contra el corpus del repo** (264 avisos de Belgrano, etiquetados por un agente que no vio el código): ≥ 95 % en
  cada campo, en las dos mitades. Las reglas se ajustaron mirando esos errores, así que ese número sólo sirve para
  detectar retrocesos (`tests/test_conditions_gold.py`).
- **Contra una muestra nueva** (150 avisos de toda Capital que el extractor nunca vio, 9/12/2026, sin ajustar nada
  después): índice de ajuste 100 %, frecuencia 99,3 %, ascensor 100 %, depósito 98,0 %, disponibilidad 97,3 %,
  contrato 96,0 %, piso 95,3 %, orientación 94,7 % y garantías 91,3 % (el conjunto exacto; por tipo de garantía:
  propietaria 98,0 %, caución 99,3 %, recibos 96,7 %, otra 97,3 %). Promedio 96,9 %.

- **Contra una tercera muestra** (otros 150 avisos de toda Capital, 9/12/2026, sólo garantías y orientación,
  etiquetados por dos agentes que no vieron el código), después de ajustar esas dos reglas con los errores de la
  segunda: **garantías 95,3 % y orientación 95,3 %** (143 de 150 cada una; por tipo de garantía: propietaria 98,7 %,
  caución 99,3 %, recibos 99,3 %, otra 97,3 %). Los demás campos no se tocaron: su medición de la segunda muestra
  sigue valiendo.

Cómo leer esos números, sin adornos:

- El ajuste hecho con la segunda muestra **no cambió ningún aviso de la tercera**: las reglas de antes daban ahí el
  mismo 95,3 %. La diferencia entre 91,3 % y 95,3 % es variación entre muestras (con 150 avisos, ± 3,5 puntos), no
  una mejora. Con las dos muestras independientes juntas (300 avisos) las reglas de antes daban 93,3 % en garantías
  y 95,0 % en orientación. Los errores que quedan son variantes raras (errores de tipeo, empresas de garantía poco
  conocidas, frases sobre otra cosa), distintas en cada muestra.
- Una regla amplia ("ingresos" a secas = piden demostrar ingresos) acertaba 106 de 107 veces en los avisos ya
  etiquetados y falló 2 veces en la tercera muestra ("Ingresos / Pagos iniciales"): se descartó.
- Después de medir se corrigieron 5 errores de la tercera muestra (negaciones como "no se acepta garantía
  propietaria", "contra-frente" con guion, "patio al frente"). Sobre los 564 avisos etiquetados no rompen nada, pero
  ya no hay una muestra sin ver que lo confirme.

Es decir: lo que muestra es casi siempre cierto, pero en 1 de cada 15 a 20 avisos la lista de garantías está
incompleta o de más. Cada valor viene con su frase de evidencia: ante la duda, leela. Las muestras segunda y tercera
no están en el repo porque son avisos reales sin anonimizar.

### Novedades automáticas

```bash
zonaprop search --operation rent --type depto --area "belgrano+300m" --rooms 2 --total-max 1300000 --save belgrano-2amb
zonaprop watch            # lo nuevo y las bajas de precio de todas las guardadas (--list, --remove NOMBRE, --json)
```

Para que corra solo todas las mañanas y avise en el escritorio (`notify-send`), con un timer de usuario de systemd:

```ini
# ~/.config/systemd/user/zonaprop-watch.service
[Service]
Type=oneshot
ExecStart=%h/.local/bin/zonaprop watch --notify --no-progress

# ~/.config/systemd/user/zonaprop-watch.timer
[Timer]
OnCalendar=*-*-* 09:00
Persistent=true
[Install]
WantedBy=timers.target
```

`systemctl --user enable --now zonaprop-watch.timer`. Con cron: `0 9 * * * ~/.local/bin/zonaprop watch --notify --no-progress`.
Cada chequeo lee 3 páginas por búsqueda guardada (tope de 10 búsquedas), al ritmo de siempre. Desde un agente,
lo mismo con las tools `save_search` y `check_updates`.

## Salidas en detalle

Ejemplos generados con datos anonimizados: `examples/salidas/`. Las dos salidas usan las mismas definiciones
(`zonaprop/tracker.py`): "vs. zona" compara el `$/m²` del aviso contra la mediana de su zona (sub-barrio o barrio) en
la misma moneda, y sólo si la zona tiene al menos 5 avisos. Oportunidad = 10 % o más por debajo.

### Excel de seguimiento (`zonaprop/tracker.py`)

- **Hoja `Avisos`**, pensada para trabajar: primero lo que se compara (*Total con expensas, Precio, Expensas, m²,
  Ambientes, Vs. Zona (%)*), después *Novedad* y *A verificar* (precio a consultar, expensas mal cargadas, posible
  duplicado…), la ubicación con *Subte más cercano* (distancia en línea recta) y links a Zonaprop y Google Maps /
  Street View, y tus columnas en azul: *Estado, Guardado, Visita, Puntaje (lista 1–5) y Notas*.
  - Los 14 atributos van agrupados y plegados, salvo los que pediste en la búsqueda. Las columnas vacías o con un único
    valor se ocultan. Las visitas de los próximos 7 días se resaltan. Sale lista para imprimir (apaisada, una página de ancho).
  - Fusión entre corridas: al regenerar el mismo `.xlsx` conserva tus estados, fechas, puntajes, notas y las
    columnas que hayas agregado vos, y marca *Nuevo*, *Bajó de precio* o *Ya no publicado*. Lee también los Excel
    generados con los encabezados de versiones anteriores.
  - Sólo tres columnas son fórmula (*Total con expensas*, *Precio por m²*, *Vs. Zona (%)*): ningún texto de un aviso ni
    de un Excel previo se escribe como fórmula.
  - Lo que Zonaprop no deja comparar: *Para entrar (estimado)* (primer mes + depósito + comisión), *A tu punto
    (m)* si pasaste `--near`, y las condiciones que el aviso dice en su texto: *Ajuste*, *Depósito*, *Requisitos*,
    *Disponible*, *Piso* y *Contrato*.
- **Hoja `Resumen`:** panorama por zona con medianas y percentiles (las zonas con pocos avisos se marcan), *Tu
  seguimiento en vivo* (cuenta tus estados y muestra la próxima visita), top de oportunidades y 2 gráficos.
- **Hoja `Cómo usar`:** guía rápida de lectura, colores y seguridad.

### Dashboard con mapa (`zonaprop/dashboard.py`)

- Un solo archivo HTML, claro u oscuro (sigue al sistema), que funciona en el celular: la lista de candidatos va
  primero y los controles tienen tamaño táctil.
- Fichas ordenadas por tu prioridad, con el puntaje desglosado (total con expensas, precio por m², superficie y lo
  que pediste). El orden usa el total con expensas; si el aviso no las declara, se asume un 15 % y se avisa.
  Cada ficha muestra "vs. zona", "actualizado hace N días", el Subte más cercano y lo que hay que verificar.
- Lo que mirás para mudarte: distancia a tu punto (trabajo, facultad), que también pesa en el orden; "Para
  entrar", con depósito y comisión editables; y las condiciones del alquiler que dice el aviso (ajuste,
  depósito, requisitos, disponibilidad, piso).
- Tu lista: marcá *Visitar / Visitado / Descartado* y dejá una nota por aviso (queda en tu navegador), filtrá por
  estado y bajá el CSV. Comparador de hasta 4 avisos que muestra sólo en qué difieren.
- Mapa con los 15 mejores numerados y coloreados por "vs. zona" (azul = barato para su zona, naranja = caro), 3 mapas
  base, Subte de CABA sin conexión, capas en vivo de Overpass (colectivos, bares y cafés, educación,
  estacionamientos, parques), tu punto de referencia con radio en metros y links a Google Maps y Street View.
  Google Maps SDK es opcional (`ZP_GOOGLE_MAPS_KEY`; no compartas dashboards generados con tu clave).

## Fronteras de confianza

Todo texto de un aviso (título, dirección, descripción, inmobiliaria) se trata como dato no confiable:

- **Contra prompt injection:** limpieza de caracteres de control e invisibles (`U+E0000–E007F`, escapes ANSI/OSC),
  topes de longitud y advertencia explícita en las instrucciones del MCP.
- **Contra inyección en planillas:** neutralización `csv_safe` y bloqueo de fórmulas provenientes de archivos `.xlsx`
  previos manipulados (sólo las columnas calculadas propias se escriben con `data_type == "f"`).
- **Contra XSS y exfiltración en el dashboard:** construcción 100 % DOM (`createElement` / `textContent`, cero
  `innerHTML`), `Content-Security-Policy` con hash SHA-256 exacto del script propio, SRI en Leaflet 1.9.4,
  `referrer="no-referrer"` y links restringidos a `zonaprop.com.ar` y coordenadas numéricas de Google Maps.
- **Escritura segura en disco:** reemplazo atómico con `.bak`, nombres saneados en `~/.zonaprop/salidas/` y rechazo de
  symlinks tanto al escribir como al abrir archivos o instalar configuraciones.

La frontera de cada módulo está en `docs/ESTRUCTURA.md`; los hallazgos y lo que queda abierto, en `REVIEW.md`. El gate
que lo controla en cada push (`bash scripts/gate.sh`, 9 controles) está en `gates/README.md`.

## Qué está verificado contra el sitio (2026-11-25 y 2026-12-09)

| Ítem | Estado |
|---|---|
| Endpoint, body completo, 30 avisos/página | ✅ capturado del frontend |
| Paginación profunda (≥ página 1.000) | ✅ |
| `tipoDeOperacion` venta `1`, alquiler `2` | ✅ |
| `tipoDePropiedad` (depto 2, casa 1, PH 2001, ...) | ✅ (de los filtros del propio endpoint) |
| Ubicación: nivel B→`province`, C (barrio)→`city`, D (sub-barrio)→`zone`, **un solo campo por vez** | ✅ CABA 31.805 / Palermo deptos 3.514 / Belgrano 2.488 / Palermo Hollywood 790, 30/30 coincidencias |
| `moneda` `1`=ARS `2`=USD + `preciomax` + ambientes | ✅ |
| `sort` `relevance` / `more_recent` | ✅ |
| Fotos (`url730x532`), expensas, `modified_date`, `avisoDuplicado` | ✅ |
| Balcón `roomType=1000100`, ubicaciones de `catalogs.json`, descarte de otra moneda | ✅ e2e 2026-11-25 (646 avisos) |
| Alquiler temporal = `4` | ✅ 2026-12-09: 30/30 avisos `temporary_rent` (25 en USD, 5 en ARS) |
| Otros tipos en una página cada uno: venta de deptos (Palermo), casas y PH en alquiler (CABA), locales y oficinas en alquiler (CABA), venta de casas en GBA (Vicente López) | ✅ 2026-12-09: operación y tipo correctos en 30/30, schema válido (`tests/test_live.py`) |
| `sort` `price_asc` / `price_desc` y slugs `orden-precio-*` | ⚠️ supuestos |
| Slugs de precio en la URL (`menos-900000-pesos`, ...) | ⚠️ supuestos; los filtros sueltos sí están verificados |
| **Funciona fuera del navegador (Cloudflare)** | ✅ 2026-12-09 (las 14 pruebas en vivo). Depende de la red: correr `zonaprop probe` |

Si algo supuesto falla, el endpoint devuelve HTTP 500 y el cliente lo informa como
"filtro inválido", sin reintentar.

## Ubicaciones

Se aprenden de los propios avisos (cada uno trae su jerarquía `V1-<nivel>-<id>`).
Si pedís un barrio que no está en la base, se leen hasta 8 páginas de CABA para
encontrarlo. Para otras provincias corré antes `zonaprop learn` sobre esa provincia.
Niveles no mapeados (p. ej. `SUBZONA`) caen a filtrado del lado cliente y
`zonaprop probe-location <slug>` intenta calibrarlos.

## Cloudflare (si `probe` da `blocked`)

Zonaprop está detrás de Cloudflare, que a veces frena los pedidos automatizados (HTTP 403/429/503 o una página
"Just a moment"). Si `probe` da `blocked`:

1. Bajá el ritmo: `ZP_MIN_DELAY=4 ZP_MAX_DELAY=8`.
2. Esperá y probá más tarde, desde tu conexión habitual.

La herramienta no intenta saltear la protección ni resolver captchas: detecta el bloqueo y lo informa.

## Configuración

| Variable | Default |
|---|---|
| `ZP_DB` | `~/.zonaprop/zonaprop.db` |
| `ZP_MIN_DELAY` / `ZP_MAX_DELAY` | 2 / 4 s entre requests |
| `ZP_PROXY` | — Proxy HTTP propio |
| `ZP_COOKIES` / `ZP_USER_AGENT` | — Cookies y User-Agent de tu propia sesión |
| `ZP_OUTPUT_DIR` | `~/.zonaprop/salidas`: dónde escriben `export_outputs` y `--open` sin ruta |
| `ZP_MCP_TOKEN` | — Obligatorio para `zonaprop mcp --http` / `--sse` (16 caracteres o más); el cliente lo manda como `Authorization: Bearer` |
| `ZP_GOOGLE_MAPS_KEY` | — Opcional: suma Google Maps al dashboard. La clave queda dentro del HTML: no compartas dashboards generados con ella |

## Schema de salida

Base: `juanoox/zonaprop-ar`, con estas correcciones: `id` = `postingId` real; coordenadas
siempre; `coveredAreaM2`, `ageYears`, `expenses {amount, currency}`, `modifiedAt`,
`isDuplicate`, `contact.publisherId`, `contact.whatsapp`, `location.hierarchy`. Los
"a consultar" se guardan con `price.onRequest = true`.

## Uso responsable

Consulta un endpoint interno no oficial, y los términos de Zonaprop seguramente prohíben la extracción automatizada.
Pensado para uso personal y a bajo ritmo (default ≈ 1 request cada 3 s). No redistribuir datos de contacto de
anunciantes. Los avisos de prueba del repo están anonimizados (sin nombres, matrículas, usuarios, alturas exactas ni
domicilios de anunciantes); los ids y los links a Zonaprop son reales.
