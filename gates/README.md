# Quality gate y security gate

Dos capas. La primera es determinística y bloquea sola; la segunda la hace un agente y encuentra lo que una
herramienta no ve (lógica, fronteras de confianza, código que sobra).

## Capa 1 · `bash scripts/gate.sh` (bloqueante)

Corre en el hook `pre-push` (`.githooks/`, lo activa `scripts/setup.sh`) y en CI (`.github/workflows/gate.yml`, en Python 3.11 a 3.15).
Sale con 0 sólo si todo pasa. Los logs quedan en `gate-report/`.

| Id | Control | Umbral | Herramienta |
|---|---|---|---|
| Q1 | Lint, bugs probables, complejidad | 0 hallazgos; complejidad ≤ 18 por función | ruff |
| Q2 | Tests y cobertura | 100 % en verde; cobertura ≥ 80 % (hoy 97 %) | pytest + coverage |
| Q3 | Código duplicado | 0 bloques de 6+ líneas | symilar (pylint) |
| Q4 | Datos y catálogos | JSON válidos contra `schemas/`; `api/catalogs.json` igual al código | `scripts/check_data.py` |
| S1 | Fronteras de confianza | 100 % en verde | `tests/test_security.py` |
| S2 | Análisis estático de seguridad | 0 hallazgos (excepciones con `# nosec` y motivo) | bandit |
| S3 | Vulnerabilidades en dependencias | 0 conocidas | pip-audit |
| S4 | Dependencias con techo de versión | todas | grep |
| S5 | Secretos | 0 fuera de `.secrets.baseline` | detect-secrets |

Umbrales en `pyproject.toml`. Bajarlos es un cambio que se revisa como cualquier otro.
`GATE_OFFLINE=1` saltea S3 (necesita red) y lo deja escrito en el resultado.

### El gate fue probado al revés

Se rompió el código a propósito, una vez por control, y se verificó que el gate lo frenara (12 de 12).
La primera versión de Q3 (pylint `duplicate-code`) no detectaba nada: falso verde. Esta prueba lo descubrió y
se reemplazó por `symilar`, verificado en las dos direcciones. Si cambiás un control, repetí la prueba.

| Rotura inyectada | Lo frenó |
|---|---|
| Aceptar URLs de otro host | S1 |
| Título del anunciante sin limpiar | S1 |
| CSV sin neutralizar fórmulas | S1 |
| Tools MCP sin lock | S1 |
| `eval()` agregado | S2 |
| Secreto en el código | S5 |
| Dependencia sin techo | S4 |
| "menos de" convertido en "hasta" | Q2 |
| Función copiada en otro módulo | Q3 |
| Ubicación nueva sin regenerar el catálogo | Q4 |
| 250 líneas nuevas sin test | Q2 |
| Dataset con tipos y URL inválidos | Q4 |

## Capa 2 · review por agente (antes de un PR o de pasar el kit)

Instalar una vez las dos skills:

```bash
npx -y skills add DietrichGebert/ponytail --skill ponytail-review
npx skills add https://github.com/cloudflare/security-audit-skill --skill security-audit
```

Pedido al agente, con el gate de la capa 1 ya en verde:

1. **Calidad:** `/ponytail-review` sobre el cambio (o `/ponytail-audit` sobre todo el repo).
   **Bloquea** cualquier hallazgo en "Must fix". "Should fix" se arregla o se anota en `REVIEW.md` § Queda abierto.
2. **Seguridad:** `security-audit` en modo guía sobre el cambio, partiendo de la tabla de fronteras de `REVIEW.md`.
   **Bloquea** cualquier hallazgo `confirmed` de severidad media o más. Los `needs_validation` se anotan con el
   dato que falta. Auditoría completa (seis fases) sólo antes de una versión mayor.
3. Todo hallazgo que se corrige entra con **un test que falla si reaparece**: los de seguridad en
   `tests/test_security.py`, así pasan a ser parte de S1.

Reglas para el agente que revisa:
- Cada hallazgo necesita un caso concreto (esta entrada produce este resultado). Sin caso, no hay hallazgo.
- No ejecutar nada contra zonaprop.com.ar durante el review: sólo código y tests locales.
- El review lista; los arreglos van en un cambio aparte, con el gate otra vez en verde.

## Excepciones aceptadas hoy

- `.secrets.baseline`: un falso positivo (una credencial falsa de un test).
- `# nosec` / `# noqa` con motivo al lado: jitter con `random` (no es criptografía), nombres de tabla fijos en
  `stats()`, y la llamada a `detect-secrets` del propio gate.
