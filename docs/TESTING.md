# Pruebas

Tres niveles. Los dos primeros corren solos; el tercero necesita tu máquina, porque pega contra el sitio real.

| Nivel | Qué cubre | Cómo | Dónde corre |
|---|---|---|---|
| 1. Unitarios e integración | ~690 tests: lógica, seguridad, CLI, protocolo MCP, salidas (Excel y dashboard), scripts | `python -m pytest` | Cualquier lado, sin red |
| 2. Gate | Lo anterior + lint, cobertura, duplicados, bandit, dependencias, secretos | `bash scripts/gate.sh` | Hook de pre-push y GitHub Actions |
| 3. En vivo | 14 pruebas contra zonaprop.com.ar (7 de base + 7 tipos de búsqueda, una página cada una) | `ZP_LIVE=1 python -m pytest -m live -v` | Tu máquina (IP residencial) |

## Nivel 3: prueba local con Claude Code

Desde la carpeta del repo clonado:

```bash
bash scripts/setup.sh
source .venv/bin/activate
claude
```

Y pegale este pedido a Claude Code:

> Contexto: este repo es un kit para buscar inmuebles en Zonaprop (leé CLAUDE.md y docs/ESTRUCTURA.md).
> Ya corrí scripts/setup.sh.
>
> Tarea: validá que funcione contra el sitio real desde esta máquina, en este orden, y frená en el primer paso que falle:
> 1. `zonaprop probe`. Si da blocked, seguí la sección Cloudflare de docs/TECNICO.md y reintentá una vez.
> 2. `ZP_LIVE=1 python -m pytest -m live -v`.
> 3. Repetí la búsqueda de `data/2026-11-25_deptos-2amb-balcon/search.json` (campo `cli`, una zona por vez) y
>    compará los totales con los de ese archivo. Diferencias de ±15 % son normales (el mercado se mueve).
> 4. Usá las tools MCP (`/mcp` tiene que mostrar `zonaprop` conectado) para hacer la misma búsqueda en Belgrano.
> 5. `zonaprop new` sobre Las Cañitas dos veces seguidas: la primera fija la base, la segunda tiene que dar ~0 nuevos.
>
> Reglas: no cambies código para que un test pase sin explicarme por qué falló. Nada de paralelizar requests.
>
> Salida esperada: una tabla paso | resultado | evidencia (comando y salida resumida), y al final la lista de lo que
> haya que corregir, con el archivo y la línea.

Si el paso 1 o 2 falla, lo más probable es Cloudflare o un cambio del endpoint. Para el primero, ver la
sección Cloudflare de `docs/TECNICO.md`; el segundo se resuelve con `api/endpoint.md` § Recaptura.

## Qué pasa si las pruebas en vivo fallan

| Falla | Causa probable | Qué mirar |
|---|---|---|
| `probe` → `blocked` | Cloudflare frena el cliente fuera del navegador | `docs/TECNICO.md` § Cloudflare |
| `test_items_match_the_schema` | El sitio cambió un campo | Comparar con `api/response.example.json` |
| `test_location_filter_is_respected` | Cambió el campo de ubicación del body | `api/endpoint.md` § Recaptura |
| `test_full_search_like_the_e2e` sin resultados | Cambió el código de balcón o de moneda | `api/catalogs.json`, recapturar desde el navegador |
| `test_new_listings_baseline_then_empty` con muchos nuevos | El orden "más recientes" cambió | `service.new_listings` |
