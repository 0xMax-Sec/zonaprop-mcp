"""Salidas de una búsqueda: Excel de seguimiento y dashboard con mapa.

La CLI escribe donde el usuario dice. El MCP sólo escribe en OUTPUT_DIR, con un nombre saneado:
el agente que llama a la tool no elige rutas del disco.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404  # sólo abre salidas locales .xlsx/.html con el visor del sistema, sin shell
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import geo

OUTPUT_DIR = Path(os.getenv("ZP_OUTPUT_DIR", str(Path.home() / ".zonaprop" / "salidas")))
ALLOWED_OPEN_SUFFIXES = (".xlsx", ".html")
NAME_RE = re.compile(r"[^a-z0-9_-]+")
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(10)), *(f"lpt{i}" for i in range(10))}


def safe_name(name: str | None) -> str:
    """Nombre de archivo sin carpetas ni extensión: [a-z0-9_-], hasta 60 caracteres ("ñandú" -> "nandu")."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode("ascii")
    out = NAME_RE.sub("-", plain.lower()).strip("-_")[:60]
    if out in WINDOWS_RESERVED:
        out += "-"
    return out or "busqueda"


def output_paths(name: str | None) -> tuple[Path, Path]:
    """(excel, dashboard) dentro de OUTPUT_DIR. Crea la carpeta; si es un symlink, se niega."""
    if OUTPUT_DIR.is_symlink():
        raise ValueError(f"{OUTPUT_DIR} es un symlink: no escribo ahí. Definí ZP_OUTPUT_DIR a una carpeta real.")
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    base = OUTPUT_DIR / safe_name(name)
    return base.with_suffix(".xlsx"), base.with_suffix(".html")


def relocate(items: list[dict[str, Any]], area: geo.Area) -> list[dict[str, Any]]:
    """Recalcula `geo` contra el área de ESTA búsqueda (el store guarda el último estado de cada aviso, que pudo
    venir de otra búsqueda o de una sin área)."""
    for it in items:
        loc = it.get("location") or {}
        exact = loc.get("addressVisibility") in (None, "EXACT")
        it["geo"] = geo.locate(loc.get("latitude"), loc.get("longitude"), area, exact=exact)
    return items


def open_file(path: str | os.PathLike) -> bool:
    """Abre un .xlsx o .html local con la aplicación por defecto del sistema, sin seguir symlinks."""
    p = Path(path)
    if p.is_symlink() or not p.is_file() or p.suffix.lower() not in ALLOWED_OPEN_SUFFIXES:
        return False
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # type: ignore[attr-defined]  # noqa: S606  # nosec B606  # ruta local validada sin symlink
            return True
        if sys.platform == "darwin":
            opener = shutil.which("open")
        else:
            if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
                return False
            opener = shutil.which("xdg-open")
        if not opener:
            return False
        subprocess.Popen(  # noqa: S603  # nosec B603  # ejecutable fijo del sistema sobre ruta local .xlsx/.html validada
            [opener, str(p.resolve())],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except OSError:
        return False


def save_outputs(items: list[dict[str, Any]], *, title: str, area: geo.Area | None = None,
                 tracker: str | os.PathLike | None = None, dashboard: str | os.PathLike | None = None,
                 open_files: bool = False, need: Sequence[str] = (),
                 near: tuple[float, float] | None = None,
                 entry: tuple[float, float] = (1.0, 0.0)) -> dict[str, Any]:
    """Escribe lo que se pida. El Excel se fusiona con el que ya exista en esa ruta (conserva estados y notas).

    near: punto de referencia del usuario (lat, lon); recalcula la distancia de cada aviso y lo marca en el mapa.
    entry: (meses de depósito, meses de comisión) para el costo de entrada estimado (como tracker.ENTRY_DEFAULT).
    """
    out: dict[str, Any] = {}
    if near:
        geo.set_near(items, near)
    if tracker:
        from .tracker import export_tracker  # noqa: PLC0415  (openpyxl sólo si se pide el Excel)
        path = str(tracker)
        out["tracker"] = {"path": path, **export_tracker(items, path, previous=path if Path(path).exists() else None,
                                                         need=need, entry=entry)}
    if dashboard:
        from .dashboard import build_dashboard  # noqa: PLC0415  (idem)
        out["dashboard"] = {"path": build_dashboard(items, str(dashboard), title,
                                                    area=geo.area_drawing(area) if area else None, near=near, entry=entry)}
    if open_files:
        for info in out.values():
            info["opened"] = open_file(info["path"])
    return out
