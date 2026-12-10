# Tarjeta de puntaje

Misma medición en cada versión (`python scripts/scorecard.py --label <versión>`), sin red: casos trampa de `tests/fixtures/trampas.jsonl` y el corpus de 264 avisos.

| Qué se mide | v0.5 (punto de partida) | v1.0 | Meta |
|---|---|---|---|
| Casos reales dudosos que pasan sin marcar (de 7) | 7 | 0 | 0 |
| Aviso sano marcado o descartado por error | 0 | 0 | 0 |
| La respuesta dice cuántas páginas quedaron sin leer | no | sí | sí |
| Oportunidades que marca el Excel (corpus de 264) | 150 | 79 | = dashboard |
| Oportunidades que marca el dashboard (ARS + USD) | 81 | 79 | = Excel |
| Tests que pasan | 488 | 694 | todos |
| Tests salteados fuera de las pruebas en vivo | 0 | 0 | 0 |
| Celular 390 px: se ve un aviso al abrir | no | sí | sí |
| Celular 390 px: scroll horizontal | no | no | no |
| Celular 390 px: controles de menos de 44 px | 130 | 1 | 0 |
| Contraste del color de acento sobre blanco (AA ≥ 4,5) | 4,3 | 5,18 | ≥ 4,5 |
| Peso del dashboard de ejemplo (KB) | 455 | 502 | — |
| Condiciones del alquiler: peor campo contra los 264 etiquetados | — | 0,966 | ≥ 0,95 |
| Tools del MCP | 8 | 12 | — |

- **v0.5 (punto de partida):** Versión 0.5.0, antes de tocar el motor y las salidas. Los tests de navegador todavía no corrían en los controles automáticos (faltaba Playwright), así que nada probaba el JavaScript del dashboard.
- **v1.0:** Versión 1.0.0. Lo dudoso se marca y se cuenta, la respuesta informa la cobertura, el Excel y el dashboard comparten una sola definición de oportunidad, el dashboard se usa desde el celular y el texto de cada aviso se lee para extraer las condiciones del alquiler. Cuánto se puede confiar en esa lectura: docs/TECNICO.md.
