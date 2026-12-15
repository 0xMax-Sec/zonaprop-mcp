# Tarjeta de puntaje

Se mide sin red con `python scripts/scorecard.py --label <versión>`: casos trampa de `tests/fixtures/trampas.jsonl` y el corpus de 264 avisos.

| Qué se mide | Hoy | Meta |
|---|---|---|
| Casos reales dudosos que pasan sin marcar (de 7) | 0 | 0 |
| Aviso sano marcado o descartado por error | 0 | 0 |
| La respuesta dice cuántas páginas quedaron sin leer | sí | sí |
| Oportunidades que marca el Excel (corpus de 264) | 79 | = dashboard |
| Oportunidades que marca el dashboard (ARS + USD) | 79 | = Excel |
| Tests que pasan | 2532 | todos |
| Tests salteados fuera de las pruebas en vivo | 0 | 0 |
| Celular 390 px: se ve un aviso al abrir | sí | sí |
| Celular 390 px: scroll horizontal | no | no |
| Celular 390 px: controles de menos de 44 px | 1 | 0 |
| Contraste del color de acento sobre blanco (AA ≥ 4,5) | 5,18 | ≥ 4,5 |
| Peso del dashboard de ejemplo (KB) | 499 | — |
| Condiciones del alquiler: peor campo contra los 264 etiquetados | 0,966 | ≥ 0,95 |
| Tools del MCP | 12 | — |
