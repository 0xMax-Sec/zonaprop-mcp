#!/usr/bin/env python3
"""Falla si aparece un secreto que no está en .secrets.baseline (funciona sin git)."""
import json
import pathlib
import subprocess  # nosec B404 - sólo ejecuta detect-secrets, sin shell
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
# graphify-out: grafo local de /graphify, ignorado por git; sus hashes de caché disparan falsos positivos
SKIP_DIRS = {".venv", ".git", "gate-report", "graphify-out", "__pycache__", ".pytest_cache", ".ruff_cache"}
EXTS = {".py", ".md", ".json", ".toml", ".sh", ".yml", ".yaml", ".csv", ".html", ".txt", ".env"}


def main():
    files = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
             if p.is_file() and not SKIP_DIRS & set(p.relative_to(ROOT).parts)
             and (p.suffix in EXTS or p.name.startswith(".env")) and p.name != ".secrets.baseline"]
    # Comando fijo, sin shell; los argumentos son rutas de este repo, no entrada externa.
    scan = subprocess.run(["detect-secrets", "scan", *files], cwd=ROOT,  # noqa: S603, S607  # nosec B603 B607
                          capture_output=True, text=True, check=True)
    found = {(f, s["hashed_secret"]): s for f, items in json.loads(scan.stdout)["results"].items() for s in items}
    baseline = json.loads((ROOT / ".secrets.baseline").read_text())["results"]
    known = {(f, s["hashed_secret"]) for f, items in baseline.items() for s in items}
    new = [(f, s["type"], s["line_number"]) for (f, h), s in found.items() if (f, h) not in known]
    for f, kind, line in new:
        print(f"  ✗ {f}:{line} {kind}")
    print(f"secretos: {len(files)} archivos, {len(new)} nuevos, {len(known)} en línea base")
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main())
