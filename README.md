<div align="center">

# zonaprop-mcp

**Buscá avisos inmobiliarios de Zonaprop Argentina desde tu asistente de IA o la terminal,<br>y decidí con los datos que el portal no te muestra.**

<sub>MCP es el protocolo con el que asistentes como Claude, ChatGPT o Codex usan herramientas externas: instalás esto y le pedís la búsqueda en lenguaje natural.</sub>

[![Gate CI](https://github.com/0xMax-Sec/zonaprop-mcp/actions/workflows/gate.yml/badge.svg)](https://github.com/0xMax-Sec/zonaprop-mcp/actions/workflows/gate.yml)
[![CodeQL](https://github.com/0xMax-Sec/zonaprop-mcp/actions/workflows/codeql.yml/badge.svg)](https://github.com/0xMax-Sec/zonaprop-mcp/actions/workflows/codeql.yml)
[![Versión](https://img.shields.io/github/v/release/0xMax-Sec/zonaprop-mcp?label=versi%C3%B3n&color=C2410C)](https://github.com/0xMax-Sec/zonaprop-mcp/releases/latest)
[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-0F766E)](LICENSE)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/img/portada/escritorio-oscuro.png">
  <img src="docs/img/portada/escritorio-claro.png" width="920"
       alt="Dashboard: avisos ordenados por prioridad y mapa coloreado según el precio de cada aviso contra su zona">
</picture>

**[Probá la demo en vivo](https://0xmax-sec.github.io/zonaprop-mcp/)**

<sub>El dashboard que genera cada búsqueda, con datos de ejemplo anonimizados
([`examples/salidas/`](examples/salidas/)).</sub>

[En dos pasos](#en-dos-pasos) ·
[Cómo se usa](#tres-formas-de-usarlo) ·
[Excel y dashboard](#salidas-excel-de-seguimiento-y-dashboard-con-mapa) ·
[Tools MCP](#tools-y-prompts-del-servidor-mcp) ·
[Seguridad y controles](#seguridad-y-controles-automáticos) ·
[Uso responsable](#uso-responsable)

</div>

---

## En dos pasos

```bash
pipx install git+https://github.com/0xMax-Sec/zonaprop-mcp   # o: uv tool install git+https://github.com/0xMax-Sec/zonaprop-mcp
zonaprop install     # lo registra en Claude Code, Cursor, Codex, Gemini CLI…
```

Para comprobar que Zonaprop responde desde tu red, `zonaprop probe` tiene que dar `"ok": true`. Si da
`"blocked": true`, mirá [Cloudflare](docs/TECNICO.md#cloudflare-si-probe-da-blocked).

Después, en tu asistente:

> *Buscame un 2 ambientes con balcón en Belgrano o Núñez, hasta $1.300.000 con expensas, que no prohíba mascotas.*

O directo en la terminal:

```bash
zonaprop search --operation rent --type depto --rooms 2 --currency ars --total-max 1300000 \
  --area "belgrano,nunez+300m" --need balcon --avoid-no mascotas --pages 5 --open
```

Las dos formas terminan igual: los mejores candidatos con su link, qué se descartó y por qué, un Excel de seguimiento
y el dashboard con mapa.

## Qué hace distinto

| En el portal | Con `zonaprop-mcp` |
|---|---|
| El barrio lo carga el anunciante: 1 de cada 4 avisos de "Belgrano" está fuera del barrio (28,6 % de los 252 con coordenadas exactas, sobre 264 avisos). | **`--area "belgrano+300m"`**: el polígono oficial de CABA más el margen que elijas, o un radio alrededor de un punto. |
| Filtros de casilla que pierden lo que el aviso sólo dice en el texto. | **14 atributos leídos del texto**, con negaciones ("no se aceptan mascotas") y la frase citada. ≥ 95 % de acierto sobre 264 avisos etiquetados a mano. |
| Tope de precio sin expensas, monedas mezcladas y "Reservado" a $1. | **Presupuesto total con expensas.** Lo absurdo se descarta y lo dudoso se **marca**: expensas mal cargadas, precio a consultar, ubicación inválida, posible duplicado. |
| Ajuste, depósito y garantías enterrados en la descripción. | **Condiciones del alquiler** extraídas con su evidencia, **cuánto necesitás para entrar** y la **distancia a tu trabajo o facultad** (`--near`). |
| Volver a buscar a mano para ver qué cambió. | **`zonaprop watch`**: sólo los avisos nuevos y las bajas de precio de tus búsquedas guardadas. |
| Una lista con 30 avisos por página. | **Excel** que conserva tus notas entre corridas y **dashboard** con mapa, Subte y comparador. La respuesta dice cuántas páginas quedaron sin leer. |

### También en el celular

<p align="center">
  <img src="docs/img/portada/celular-claro.png" width="270" alt="Dashboard en el celular, tema claro: la lista de avisos primero">
  &nbsp;&nbsp;
  <img src="docs/img/portada/celular-oscuro.png" width="270" alt="Dashboard en el celular, tema oscuro">
</p>

### Medido, no prometido

Lo que la herramienta infiere del texto se mide sin red, y los números se publican con sus límites
([`docs/SCORECARD.md`](docs/SCORECARD.md)):

- **Atributos** (balcón, mascotas, cochera…): ≥ 95 % de acierto en cada uno, sobre 264 avisos reales etiquetados a mano.
- **Condiciones del alquiler:** en avisos que el extractor nunca había visto, entre 95,3 % y 100 % según el campo.
- **Ningún caso dudoso pasa sin marcar:** los 7 casos trampa reales salen marcados, y ningún aviso sano se descarta
  por error.
- **Una sola definición de oportunidad:** el Excel y el dashboard marcan los mismos 79 avisos.
- **Hecho para el celular:** el primer aviso se ve al abrir, sin scroll horizontal.

Cuánto se puede confiar en cada dato extraído del texto, con sus límites:
[`docs/TECNICO.md`](docs/TECNICO.md#condiciones-del-alquiler-cuánto-se-puede-confiar).

---

## Instalación en detalle

Son dos pasos: instalar los comandos `zonaprop` y `zonaprop-mcp`, y conectarlos con tus asistentes. Necesitás
**Python 3.11+**; funciona en Linux, macOS y Windows.

### 1. Instalar los comandos

| Método | Comando |
|---|---|
| **pipx** (recomendado) | `pipx install git+https://github.com/0xMax-Sec/zonaprop-mcp` |
| **uv** | `uv tool install git+https://github.com/0xMax-Sec/zonaprop-mcp` |
| **pip**, en un entorno propio | `python -m venv ~/.venvs/zonaprop && ~/.venvs/zonaprop/bin/pip install git+https://github.com/0xMax-Sec/zonaprop-mcp` |
| **Wheel publicado**, con procedencia verificable | Ver abajo |
| **Sin instalar** (uvx) | `uvx --from git+https://github.com/0xMax-Sec/zonaprop-mcp zonaprop probe` |
| **Desde el código** | [Para desarrollar](#para-desarrollar) |

- Con **pip en un entorno propio** los comandos quedan en `~/.venvs/zonaprop/bin/` (en Windows,
  `Scripts\`): corré `~/.venvs/zonaprop/bin/zonaprop install` y los enlaza en `~/.local/bin`.
- **Wheel publicado:** cada release trae el paquete firmado por el workflow que lo construyó.
  ```bash
  gh release download -R 0xMax-Sec/zonaprop-mcp -p '*.whl'
  gh attestation verify zonaprop_mcp-*.whl -R 0xMax-Sec/zonaprop-mcp
  pipx install ./zonaprop_mcp-*.whl
  ```
- **Actualizar:** `pipx upgrade zonaprop-mcp` o `uv tool upgrade zonaprop-mcp`. No hace falta volver a registrar nada.
- **Desinstalar:** primero `zonaprop install --uninstall` (saca la entrada de cada asistente) y después
  `pipx uninstall zonaprop-mcp` o `uv tool uninstall zonaprop-mcp`.

Para comprobar la instalación: `zonaprop --help` muestra los subcomandos y `zonaprop probe` dice si Zonaprop responde
desde tu red.

### 2. Conectarlo con tus asistentes: `zonaprop install`

Registra el servidor MCP con rutas absolutas, sin pisar tus otras tools, en todos los clientes que encuentra instalados.
Además enlaza `zonaprop` y `zonaprop-mcp` en `~/.local/bin` (en Windows no hace falta: pipx y uv ya los dejan en el
`PATH`) e instala la skill `/zonaprop-asesor`.

| Cliente | `--target` | Archivo que edita | Cómo comprobarlo |
|---|---|---|---|
| Claude Code ✔ | `claude-code` | `~/.claude.json` + skill en `~/.claude/skills/` | `claude mcp list` o `/mcp` |
| Claude Desktop | `claude-desktop` | `claude_desktop_config.json` (Linux, macOS y Windows) | Ajustes → Desarrollador |
| Antigravity (IDE y CLI) | `antigravity` | `~/.gemini/config/mcp_config.json` + skill en `~/.gemini/config/skills/` | `/mcp` |
| Gemini CLI ✔ | `gemini` | `~/.gemini/settings.json` | `gemini mcp list` o `/mcp` |
| Codex CLI ✔ | `codex` | `~/.codex/config.toml` + skill en `~/.agents/skills/` | `codex mcp list` o `/mcp` |
| OpenCode | `opencode` | `~/.config/opencode/opencode.json` | `opencode mcp list` |
| GitHub Copilot CLI | `copilot` | `~/.copilot/mcp-config.json` | `/mcp` |
| Cursor ✔ | `cursor` | `~/.cursor/mcp.json` | `cursor-agent mcp list` o Ajustes → MCP |
| Kiro (IDE y CLI) | `kiro` | `~/.kiro/settings/mcp.json` | `kiro-cli mcp list` o `/mcp` |
| Windsurf / Devin | `windsurf` | `~/.config/devin/mcp_config.json` | Panel de MCP de Cascade |
| Qwen Code | `qwen` | `~/.qwen/settings.json` | `/mcp` |
| Factory Droid | `droid` | `~/.factory/mcp.json` | `droid mcp list` o `/mcp` |
| JetBrains Junie | `junie` | `~/.junie/mcp/mcp.json` | `/mcp` |
| Warp | `warp` | `~/.warp/.mcp.json` | Ajustes → Agentes → Servidores MCP |
| Cline CLI | `cline` | `~/.cline/data/settings/cline_mcp_settings.json` | Panel de servidores MCP |

✔ = comprobado con el cliente real: después de `zonaprop install`, su propio comando lista el servidor. El resto
sigue la documentación oficial de cada cliente, y un test fija ruta y formato de los quince.

```bash
zonaprop install --dry-run           # qué tocaría en tu máquina, sin escribir nada
zonaprop install --target cursor     # sólo uno (repetible; `all` los registra todos aunque no estén instalados)
zonaprop install --uninstall         # lo saca de todos
zonaprop install --no-links --no-skill --json   # sin enlaces ni skill, y con el detalle en JSON
```

- Cada archivo se escribe de forma atómica y deja un `.bak` con el contenido anterior. Volver a correrlo no cambia nada.
- Respeta las variables con las que cada cliente mueve su configuración: `CLAUDE_CONFIG_DIR`, `CODEX_HOME`,
  `COPILOT_HOME`, `GEMINI_CLI_HOME`, `XDG_CONFIG_HOME` y `CLINE_MCP_SETTINGS_PATH`. Desinstalá con las mismas variables
  con las que instalaste: busca la entrada donde apuntan en ese momento.
- En OpenCode, un `opencode.jsonc` con comentarios no se reescribe: la entrada va en un `opencode.json` al lado, que
  OpenCode fusiona con el otro. Si ese `.jsonc` ya declara `zonaprop`, avisa para que lo cambies a mano.
- No escribe a través de symlinks. Si la config de un cliente es un enlace, está rota o no se puede escribir, sigue
  con los demás y avisa al final.
- Después de instalar, reiniciá el cliente para que levante el servidor.

<details>
<summary><b>A mano, o en un cliente que no está en la tabla</b></summary>

Cualquier cliente MCP con transporte `stdio` sirve. La entrada es siempre la misma: el comando `zonaprop-mcp`, sin
argumentos. Si el cliente no hereda tu `PATH`, poné la ruta completa (`command -v zonaprop-mcp`).

```json
{
  "mcpServers": {
    "zonaprop": {
      "command": "zonaprop-mcp",
      "args": [],
      "env": { "ZP_MIN_DELAY": "2", "ZP_MAX_DELAY": "4" }
    }
  }
}
```

Con el comando propio de cada cliente:

```bash
claude mcp add --scope user zonaprop -- zonaprop-mcp
codex mcp add zonaprop -- zonaprop-mcp
gemini mcp add -s user zonaprop zonaprop-mcp
code --add-mcp '{"name":"zonaprop","command":"zonaprop-mcp"}'   # VS Code
```

Sin instalar nada, con uvx como comando:

```json
{ "command": "uvx", "args": ["--from", "git+https://github.com/0xMax-Sec/zonaprop-mcp", "zonaprop-mcp"] }
```

| Cliente | Dónde va |
|---|---|
| VS Code | `code --add-mcp` o el comando *MCP: Add Server* |
| Zed | `settings.json`, bajo `"context_servers"` en vez de `"mcpServers"` |
| Amp | `amp mcp add zonaprop -- zonaprop-mcp` |
| Goose | `goose configure` → *Add Extension* → *Command-line Extension* |
| LM Studio, JetBrains AI Assistant, Continue | Aceptan el JSON de arriba tal cual |

</details>

### Clientes remotos (ChatGPT web)

```bash
ZP_MCP_TOKEN=<secreto> zonaprop mcp --http --port 8765 --allow-host <tu-dominio>
```

- Sirve Streamable HTTP en `http://127.0.0.1:8765/mcp`: ponelo detrás de tu túnel HTTPS.
- `ZP_MCP_TOKEN` es obligatorio (16 caracteres o más) y el cliente tiene que mandar `Authorization: Bearer <token>`.
- No reescribas el encabezado `Host` en el túnel.

### Para desarrollar

```bash
git clone https://github.com/0xMax-Sec/zonaprop-mcp && cd zonaprop-mcp
bash scripts/setup.sh
.venv/bin/zonaprop install     # opcional: registra este checkout en tus asistentes
```

`scripts/setup.sh` crea `.venv`, instala el paquete con las dependencias de desarrollo, baja Chromium para los tests
del dashboard (~130 MB, una sola vez), activa el hook `pre-push`, corre todos los controles automáticos (el *gate*,
ver [Seguridad y controles automáticos](#seguridad-y-controles-automáticos)) y termina con `zonaprop probe`.
En Windows: Git Bash o WSL.

---

## Tres formas de usarlo

### A. Asesor guiado desde tu asistente

Abrí tu asistente desde cualquier carpeta e invocá `/zonaprop-asesor` (o el prompt MCP `asesor_zonaprop`, o
simplemente pedilo conversando). Antes de buscar te pregunta lo que falte:

- **Operación y tipo de inmueble:** alquiler, venta o temporario · depto, casa, PH, galpón, depósito, local, oficina,
  consultorio, cochera, terreno.
- **Uso:** habitacional, profesional (exige apto profesional) o comercial.
- **Tamaño y presupuesto:** ambientes, m² mínimos, tope sin expensas o presupuesto total con expensas.
- **Lo fino:** amoblado o sin amoblar, mascotas, balcón, cochera, terraza.

Al terminar te abre el Excel de seguimiento y el dashboard. Un pedido y su respuesta:

> *"Buscame un 2 ambientes en alquiler en Belgrano, con 300 m de margen alrededor del barrio."*
>
> Encontré **264 avisos**: 190 en pesos y 74 en dólares. Sigo con los 190 en pesos, porque no se mezclan monedas.
> - **Medianas:** alquiler $850.000; con expensas $1.100.000 (167 avisos con expensas confirmables).
> - **Mejores candidatos**, en el orden del dashboard (pesa el total con expensas, el precio por m² y la superficie):
>   1. Belgrano C, 51 m²: $770.000 con expensas, 40 % bajo la mediana de su zona, Subte D José Hernández a 197 m.
>      El aviso dice "uso profesional": confirmá que sirve como vivienda.
>   2. Barrio Chino, 50 m²: $700.000 sin expensas declaradas, zona con pocos avisos, Subte D Juramento a 763 m.
>   3. Belgrano, 50 m²: $885.000 con expensas, 40 % bajo la mediana de su zona, Subte D Juramento a 90 m.
> - **A verificar:** 23 avisos traen marcas: 18 no declaran expensas y 5 las tienen mal cargadas.

<sub>Respuesta armada con los datos de ejemplo anonimizados de [`examples/salidas/`](examples/salidas/): los números
salen de esos archivos, no de una conversación real.</sub>

Pedidos directos que también funcionan:

> *"Buscame departamentos de 2 o 3 ambientes sin amoblar en alquiler en Belgrano y Núñez + 300 m, hasta $1.300.000 contando expensas, que no prohíban mascotas, y abrime el Excel y el mapa."*

> *"Necesito alquilar un galpón o depósito comercial de al menos 250 m² en Capital Federal. Mostrame las mejores opciones por m²."*

> *"Buscame un 2 ambientes apto profesional en Palermo o Colegiales + 200 m para consultorio y armame el tablero."*

Más pedidos de ejemplo y cómo se resuelven: [`examples/prompts.md`](examples/prompts.md).

### B. Desde la terminal

Mientras recorre zonas y páginas respetando el rate limit del sitio, la CLI muestra una barra de progreso en `stderr`
(no ensucia `stdout` cuando redirigís `--json > archivo.json`).

```bash
# Búsqueda recomendada: filtros propios y, al terminar, abre el Excel y el dashboard
zonaprop search --operation rent --type depto --rooms-min 2 --rooms-max 3 \
  --currency ars --total-max 1300000 --area "belgrano,nunez+300m" \
  --need balcon --avoid-no mascotas --without amoblado --pages 5 --open

# Búsqueda comercial / industrial
zonaprop search --operation rent --type galpon --usage comercial \
  --location capital-federal --m2-min 250 --pages 5 --open

# También podés partir de una URL armada en el navegador
zonaprop search https://www.zonaprop.com.ar/departamentos-alquiler-nunez.html \
  --rooms 2 --need balcon --currency ars --price-lt 1300000 --pages 10
```

<details>
<summary><b>Flags principales de <code>zonaprop search</code> y <code>zonaprop new</code></b></summary>

| Flag | Qué controla | Ejemplos |
|---|---|---|
| `--operation` | Tipo de operación | `rent`, `sale`, `temporary_rent` |
| `--type` | Tipo de inmueble (singular, plural o alias) | `depto`, `casa`, `ph`, `galpon`, `deposito`, `local`, `oficina`, `consultorio`, `cochera`, `terreno` |
| `--usage` | Uso previsto | `habitacional`, `profesional` *(exige apto profesional)*, `comercial` |
| `--area` | Polígono oficial de CABA + margen, o círculo *(recomendado)* | `"belgrano+300m"`, `"palermo,colegiales+200m"`, `"-34.56,-58.45 r=1200m"` |
| `--location` | Ubicación fuera de CABA o ID puntual | `vicente-lopez`, `capital-federal`, `V1-C-1003694` |
| `--rooms` / `--rooms-min` / `--rooms-max` | Cantidad de ambientes | `--rooms 2`, `--rooms-min 2 --rooms-max 3` |
| `--m2-min` / `--m2-max` | Superficie cubierta en m² | `--m2-min 45 --m2-max 90` |
| `--bedrooms-min` / `--bathrooms-min` / `--garages-min` | Dormitorios, baños y cocheras mínimas | `--bedrooms-min 2 --garages-min 1` |
| `--price-lt` / `--price-max` / `--price-min` | Precio sin expensas (`<` estricto o `<=` inclusivo) | `--price-lt 1100000` |
| `--expenses-max` / `--total-max` | Tope de expensas o de **alquiler + expensas** | `--total-max 1300000` |
| `--currency` | Moneda del filtro | `ars` *(default alquiler)*, `usd` *(default venta)* |
| `--need` | El texto del aviso tiene que confirmarlo | `--need balcon --need luminoso` |
| `--avoid-no` | Descarta sólo los que dicen que no | `--avoid-no mascotas` |
| `--without` | Descarta los que confirman el atributo (p. ej. sin amoblar) | `--without amoblado` |
| `--pages` | Páginas de 30 avisos por cada zona consultada (~2–4 s por página; por defecto 1 en `search`, 3 en `new`) | `--pages 10` |
| `--json` / `--no-progress` | Salida JSON completa / sin barra de progreso | `--json > avisos.json` |
| `--tracker` / `--dashboard` / `--open` *(sólo `search`)* | Genera el Excel, el dashboard, o los genera y los abre | `--tracker seg.xlsx --dashboard mapa.html --open` |
| `--near` *(sólo `search`)* | Tu punto de referencia: suma la distancia en línea recta de cada aviso. No filtra | `--near "-34.5627,-58.4563"` |
| `--save` *(sólo `search`)* | Guarda la búsqueda con un nombre para `zonaprop watch` | `--save belgrano-2amb` |

</details>

#### Novedades y bajas de precio

```bash
# Guardá la búsqueda con un nombre; después, sólo lo nuevo y las bajas de precio de todas las guardadas
zonaprop search --operation rent --type depto --area "belgrano+300m" --rooms 2 --total-max 1300000 --save belgrano-2amb
zonaprop watch                        # --notify avisa en el escritorio; --list y --remove NOMBRE las administran

# Sin guardarla: sólo lo publicado desde la corrida anterior de esa misma búsqueda (la 1ra fija la base)
zonaprop new --operation rent --type depto --area "las-canitas+200m" --rooms 2 --total-max 1300000

zonaprop drops --since 2026-11-25     # avisos que bajaron de precio entre corridas
zonaprop history 60647294             # historial de precio y expensas de un aviso
zonaprop export mis-avisos.csv        # exporta la base local completa (.csv o .jsonl)
```

Para que `watch` corra solo todas las mañanas (systemd o cron): [`docs/TECNICO.md`](docs/TECNICO.md#novedades-automáticas).

### C. Consultas sin red sobre el relevamiento de ejemplo

Con el repo clonado tenés un relevamiento de ejemplo (`data/2026-11-25_deptos-2amb-balcon/`, 545 departamentos) para
probar filtros sin salir a internet:

```bash
D=data/2026-11-25_deptos-2amb-balcon/listings.json
python3 scripts/query.py "$D" --zona Núñez --max-total 1100000 --sort total --limit 10
python3 scripts/query.py "$D" --zona Belgrano --min-m2 45 --sort precio_m2
```

---

## Salidas: Excel de seguimiento y dashboard con mapa

Para verlas sin instalar nada: la [demo en vivo](https://0xmax-sec.github.io/zonaprop-mcp/) es el dashboard de ejemplo, y el
Excel está en [`ejemplo_seguimiento.xlsx`](examples/salidas/ejemplo_seguimiento.xlsx). Son datos reales anonimizados.

Las dos salidas usan las mismas definiciones, así que dan los mismos números: "vs. zona" compara el `$/m²` del aviso
contra la mediana de su zona (sub-barrio o barrio) en la misma moneda, y sólo si la zona tiene al menos 5 avisos.
Oportunidad = 10 % o más por debajo. La medición está en [`docs/SCORECARD.md`](docs/SCORECARD.md).

**Excel de seguimiento**

- Hoja `Avisos`: primero lo que se compara (total con expensas, precio, m², vs. zona), después las novedades y lo
  que hay que verificar, el Subte más cercano, links a Zonaprop y Google Maps, y tus columnas: estado, visita,
  puntaje y notas.
- Al regenerar el mismo archivo conserva tus estados, notas y las columnas que hayas agregado, y marca *Nuevo*,
  *Bajó de precio* o *Ya no publicado*.
- Suma lo que el portal no deja comparar: *Para entrar (estimado)*, la distancia a tu punto y las condiciones del
  alquiler que dice el aviso.
- Hoja `Resumen`: medianas y percentiles por zona, tu seguimiento, top de oportunidades y 2 gráficos.

<p align="center">
  <img src="docs/img/portada/excel.png" width="860"
       alt="Hoja Avisos del Excel de seguimiento: cada aviso con total con expensas, precio, expensas, m², diferencia contra la mediana de su zona (en verde las oportunidades, en rojo lo caro) y lo que hace falta para entrar">
  <br><sub>El Excel de ejemplo con datos anonimizados: hoja <code>Avisos</code>, primeras columnas.</sub>
</p>

**Dashboard con mapa**

- Un solo archivo HTML, claro u oscuro según el sistema, que funciona en el celular.
- Fichas ordenadas por tu prioridad, con el puntaje desglosado. El orden usa el total con expensas.
- Tu lista (*Visitar / Visitado / Descartado*, con una nota por aviso) y comparador de hasta 4 avisos que muestra
  sólo en qué difieren.
- Mapa con los 15 mejores numerados y coloreados por "vs. zona", Subte de CABA sin conexión, capas en vivo
  (colectivos, bares y cafés, educación, estacionamientos, parques) y tu punto de referencia con radio en metros.

Cada hoja y cada panel, en detalle: [`docs/TECNICO.md`](docs/TECNICO.md#salidas-en-detalle).

---

## Tools y prompts del servidor MCP

| Tool / prompt | Descripción |
|---|---|
| `asesor_zonaprop(pedido_inicial?)` *(prompt)* | Entrevista guiada para definir criterios, correr la búsqueda y abrir el Excel y el dashboard. |
| `catalog_info()` | Catálogo de operaciones, tipos habitacionales y comerciales, usos, atributos y sintaxis de `area`. |
| `search_listings(...)` | Busca avisos con todos los filtros propios (`area`, `need`, `avoid_no`, `exclude`, `usage`, `total_max`, `m2_min`…) y los guarda en la base local. |
| `export_outputs(search_key, name?, tracker?, dashboard?, open_files?)` | Genera el Excel de seguimiento y el dashboard en `~/.zonaprop/salidas/` (y los abre si `open_files=True`). |
| `new_listings(...)` | Sólo los avisos nuevos desde la corrida anterior de esa misma búsqueda. |
| `save_search(search_key, name)` · `saved_searches(remove?)` | Guarda la búsqueda recién corrida con un nombre (tope 10) · las lista o quita una. |
| `check_updates(max_pages?)` | Novedades de todas las guardadas: avisos nuevos por búsqueda y bajas de precio detectadas ahora. |
| `compare_listings(listing_ids)` | De 2 a 4 avisos lado a lado (costo, tamaño, $/m², Subte, atributos, qué verificar) y en qué difieren. |
| `get_listing(listing_id)` | Ficha completa de un aviso + historial de precios. |
| `price_history(listing_id)` | Cambios de precio y expensas de un aviso entre corridas. |
| `price_drops(since?, include_increases?, limit?)` | Avisos que bajaron de precio entre corridas, de mayor a menor baja. |
| `db_stats()` | Estado de la base local (`~/.zonaprop/zonaprop.db`). |

---

## Seguridad y controles automáticos

El texto de los avisos lo escribe el anunciante, así que se trata como dato no confiable: se limpia antes de llegar al
agente y nunca se ejecuta como fórmula ni como HTML. Y hay controles automáticos que bloquean cada cambio al código
que no los pase. Las revisiones están en [`REVIEW.md`](REVIEW.md) y los controles, con sus umbrales, en
[`gates/README.md`](gates/README.md).

Para avisar de una vulnerabilidad: [`SECURITY.md`](SECURITY.md).

<details>
<summary><b>Fronteras de confianza y los 9 controles del gate</b></summary>

```mermaid
flowchart LR
    A["CLI / Agente MCP"] --> B["urlparse + service.resolve"]
    B --> C["client (curl_cffi · rate limit)"]
    C --> D["normalize (clean_text · validación URL)"]
    D --> E["geo (48 barrios CABA) + attributes (14 detectores)"]
    E --> F[("SQLite local + historial")]
    E --> G["tracker.py (Excel de seguimiento)"]
    E --> H["dashboard.py (.html + CSP SHA-256)"]
```

Todo texto de un aviso (título, dirección, descripción, inmobiliaria) se trata como **dato no confiable**: se limpia y
se acota antes de llegar al agente, y nunca se escribe como fórmula en el Excel ni como HTML en el dashboard. Los
archivos se escriben con reemplazo atómico y sin seguir symlinks. El control de cada frontera está en
[`docs/TECNICO.md`](docs/TECNICO.md#fronteras-de-confianza) y las revisiones en [`REVIEW.md`](REVIEW.md).

Antes de cada push y en GitHub Actions corre `bash scripts/gate.sh`, el *gate*: 9 controles bloqueantes (lint y
complejidad, tests con cobertura, código duplicado, datos y catálogos, fronteras de confianza, análisis estático,
dependencias vulnerables, techos de versión y secretos). Umbrales y cómo se probó: [`gates/README.md`](gates/README.md).

</details>

<details>
<summary><b>Qué corre en GitHub en cada cambio</b></summary>

| Qué | Cuándo | Para qué |
|---|---|---|
| [`gate`](.github/workflows/gate.yml) | push a `main` y cada PR | los 9 controles en Python 3.11 a 3.15 |
| [`codeql`](.github/workflows/codeql.yml) | push a `main`, cada PR y una vez por semana | análisis estático de GitHub sobre el código y los workflows |
| [`dependency-review`](.github/workflows/dependency-review.yml) | cada PR | frena dependencias nuevas con vulnerabilidades conocidas de severidad media o más |
| [`scorecard`](.github/workflows/scorecard.yml) | push a `main` y una vez por semana | nota pública de OpenSSF sobre las prácticas del repo |
| [`release`](.github/workflows/release.yml) | al pushear un tag `vX.Y.Z` | arma el paquete, firma su procedencia y publica el release |
| [`pages`](.github/workflows/pages.yml) | cuando cambia el ejemplo | publica la demo del dashboard |
| Dependabot, alertas de secretos y protección de push | siempre | actualizaciones semanales y bloqueo de secretos antes de que entren |

Las acciones de terceros van fijadas por hash de commit; los workflows arrancan con permisos de sólo lectura y cada job
pide sólo lo que necesita escribir. Para verificar la procedencia de un paquete descargado del release:
`gh attestation verify zonaprop_mcp-*.whl --repo 0xMax-Sec/zonaprop-mcp`.

</details>

---

## Problemas comunes

| Síntoma | Solución |
|---|---|
| `zonaprop: command not found` | Con pipx: `pipx ensurepath` y abrí otra terminal. Con el repo clonado: `.venv/bin/zonaprop install` (enlaza en `~/.local/bin`) o `source .venv/bin/activate`. |
| `"blocked": true` o `HTTP 403` al buscar | Cloudflare frenó el pedido automatizado. Bajá el ritmo (`ZP_MIN_DELAY=4 ZP_MAX_DELAY=8`), esperá y probá más tarde desde tu conexión habitual. La herramienta no intenta saltear la protección ni resolver captchas: [`docs/TECNICO.md` § Cloudflare](docs/TECNICO.md#cloudflare-si-probe-da-blocked). |
| `Ubicación '...' todavía no aprendida` | Pasá la URL de Zonaprop de esa zona o corré `zonaprop learn https://www.zonaprop.com.ar/inmuebles-alquiler-<provincia>.html --pages 10`. |
| `'...' es ambiguo` | Hay varias localidades con ese nombre; pasá el código exacto que te sugiere el mensaje (`--location V1-C-1003694`). |
| El asistente no toma un cambio reciente del repo | Reiniciá la ventana del cliente (Claude Code, Antigravity, Cursor) para recargar el proceso `zonaprop-mcp`. |

---

## Mapa del repositorio

<details>
<summary><b>Qué hay en cada carpeta</b> (el detalle completo está en <a href="docs/ESTRUCTURA.md"><code>docs/ESTRUCTURA.md</code></a>)</summary>

| Ruta | Contenido |
|---|---|
| [`zonaprop/`](zonaprop/) · [`tests/`](tests/) · [`pyproject.toml`](pyproject.toml) | Paquete Python (CLI `zonaprop` + servidor `zonaprop-mcp`) y tests offline y en vivo (`ZP_LIVE=1`). |
| [`examples/salidas/`](examples/salidas/) · [`examples/prompts.md`](examples/prompts.md) | Excel y dashboard de ejemplo (anonimizados) y pedidos de ejemplo. |
| [`api/endpoint.md`](api/endpoint.md) · [`api/catalogs.json`](api/catalogs.json) | Contrato del endpoint interno `/rplis-api/postings` y catálogos verificados. |
| [`schemas/`](schemas/) | JSON Schemas (draft 2020-12) de avisos, búsquedas y snapshots. |
| [`docs/ESTRUCTURA.md`](docs/ESTRUCTURA.md) · [`docs/TECNICO.md`](docs/TECNICO.md) · [`docs/TESTING.md`](docs/TESTING.md) | Qué es cada archivo · detalle técnico (salidas, fronteras de confianza, Cloudflare, variables de entorno) · cómo probar. |
| [`gates/README.md`](gates/README.md) · [`REVIEW.md`](REVIEW.md) | Los controles del gate (probado con 12 roturas inyectadas) y el historial de revisiones. |
| [`AGENTS.md`](AGENTS.md) · [`CLAUDE.md`](CLAUDE.md) | Instrucciones operativas para agentes de IA. |

</details>

---

## Uso responsable

Herramienta pensada para **uso personal y a bajo ritmo** (1 request cada 2 a 4 segundos, con piso duro en código).
Consulta un endpoint interno no oficial de Zonaprop, y los términos del sitio seguramente prohíben la extracción
automatizada: no paralelices corridas masivas ni redistribuyas datos de contacto de anunciantes. Si el sitio cambia su
contrato, puede requerir ajustes. Los datos de ejemplo y de prueba de este repo están anonimizados (sin nombres,
matrículas, usuarios, alturas exactas ni domicilios de anunciantes) y el gate lo controla; los ids y los links a
Zonaprop son reales.

Proyecto independiente, sin relación comercial ni institucional con Zonaprop, Navent ni QuintoAndar. Distribuido bajo licencia [MIT](LICENSE).

---

[Contribuir](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [Issues](https://github.com/0xMax-Sec/zonaprop-mcp/issues)

Hecho por [0xMax-Sec](https://github.com/0xMax-Sec).
