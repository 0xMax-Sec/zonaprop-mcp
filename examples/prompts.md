# Pedidos de ejemplo y cómo resolverlos

Todos asumen la herramienta instalada (README § En dos pasos). Los pedidos 1 y 3 usan `data/`, así que necesitan el
repo clonado. Antes de buscar en vivo, revisar `data/*/search.json`.

## 1. Consultar lo ya relevado (sin red)

> "De lo que ya tenés, mostrame los 10 más baratos en Núñez contando expensas."

```bash
python3 scripts/query.py data/2026-11-25_deptos-2amb-balcon/listings.json --zona Núñez --sort total --limit 10
```
Responder con la fecha del relevamiento (25/11/2026) y ofrecer re-correrlo.

## 2. Búsqueda nueva

> "Buscame PH de 3 ambientes en venta en Villa Devoto hasta USD 180.000."

```bash
zonaprop search --operation sale --type ph --location villa-devoto --rooms 3 \
  --currency usd --price-max 180000 --pages 10 --json > devoto.json
```
`villa-devoto` está en `catalogs.json`. Si la zona no está, la herramienta la aprende (ver AGENTS.md § Ubicaciones).

## 3. Repetir la búsqueda del 25/11 con datos frescos

> "Actualizá la búsqueda de 2 ambientes con balcón."

Tomar `data/2026-11-25_deptos-2amb-balcon/search.json → cli` y correr cada línea agregando
`--rooms 2 --with balcon --currency ars --price-lt 1300000`. Guardar en `data/<fecha>_deptos-2amb-balcon/` con los
mismos archivos (search.json, listings.json validando contra `schemas/snapshot-listing.schema.json`, listings.csv).
Comparar contra el relevamiento anterior: nuevos, dados de baja y cambios de precio (`zonaprop drops`).

## 4. Monitoreo diario

> "Avisame todos los días si aparece algo nuevo en Las Cañitas."

```bash
zonaprop search --operation rent --type depto --rooms 2 --currency ars --total-max 1300000 \
  --area "las-canitas+200m" --need balcon --save canitas-2amb
zonaprop watch --notify
```
`--save` guarda la búsqueda con ese nombre (tope de 10). `zonaprop watch` trae sólo los avisos nuevos y las bajas de
precio de todas las guardadas; `--notify` avisa en el escritorio. Para que corra solo cada mañana: timer de systemd o
cron en `docs/TECNICO.md` § Novedades automáticas. Sin guardarla, `zonaprop new <misma búsqueda>` hace lo mismo para
una sola: la primera corrida fija la línea de base y devuelve vacío.

## 5. Por MCP (Codex / Antigravity / Claude Code)

> "Usá la tool de Zonaprop y traeme deptos de 2 ambientes con balcón en Belgrano, hasta 1,3 millones con expensas,
> que no prohíban mascotas."

Llamada esperada:
```json
{"tool": "search_listings", "arguments": {
  "operation": "rent", "property_type": "depto", "area": "belgrano+300m",
  "rooms_min": 2, "rooms_max": 2, "currency": "ars", "total_max": 1300000,
  "need": ["balcon"], "avoid_no": ["mascotas"], "max_pages": 5, "limit": 30}}
```
Informar `coverage` (páginas leídas y cuántas quedaron), `skippedOtherCurrency`, `skippedSuspiciousPrice`,
`skippedNotRequested` y los `flags` de cada aviso junto con los resultados. Después, `export_outputs(search_key,
open_files=True)` genera y abre el Excel y el dashboard; para seguirla, `save_search(search_key, name)` y
`check_updates()`.
