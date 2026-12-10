# Cómo proponer un cambio

1. `bash scripts/setup.sh` crea el entorno, instala todo y activa el hook de pre-push (baja Chromium, corre el gate y
   termina con `zonaprop probe`; si probe da `blocked`, el entorno igual quedó listo).
2. Un cambio de lógica o de seguridad lleva un test que falle si el problema reaparece (los de seguridad van en
   `tests/test_security.py`).
3. `bash scripts/gate.sh` tiene que terminar en `GATE: PASA`. Son los mismos 9 controles que corre GitHub en cada PR;
   el detalle está en [`gates/README.md`](gates/README.md). No se bajan umbrales ni se agregan `# noqa` / `# nosec`
   sin el motivo al lado.
4. Si tocás el detector, el geo, el Excel o el dashboard, regenerá los ejemplos: `python scripts/build_examples.py`.
5. Los datos de prueba no llevan datos personales de anunciantes: `scripts/check_data.py` lo controla y forma parte
   del gate.
6. En cambios grandes o de seguridad, quien mantiene corre además el review por agente
   ([`gates/README.md`](gates/README.md) § Capa 2) antes de integrar.

Cómo está armado el repo: [`docs/ESTRUCTURA.md`](docs/ESTRUCTURA.md). Cómo probar cada nivel:
[`docs/TESTING.md`](docs/TESTING.md). Para avisar de una vulnerabilidad: [`SECURITY.md`](SECURITY.md).
