"""CLI: zonaprop install | probe | search | new | learn | probe-location | history | drops | export | stats | mcp"""
from __future__ import annotations

import argparse
import contextlib
import csv
import json
import logging
import os
import re
import shutil
import subprocess  # nosec B404 - sólo notify-send, sin shell
import sys
import time
from typing import Any, TextIO

from .client import ZonapropError
from .installer import TARGETS, format_summary, install_all
from .normalize import clean_text, compact, csv_safe
from .outputs import output_paths, save_outputs
from .service import ZonapropService

MAX_PAGES = 200  # 6.000 avisos por corrida; más que eso es volumen, no búsqueda
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_ESC_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")


def clean_label(value: Any, limit: int = 36) -> str:
    return clean_text(_ESC_RE.sub(" ", str(value or "")), max_len=limit) or ""


class Progress:
    """Avance en stderr: barra en vivo + pasos en TTY, sólo pasos en pipe, nada con --no-progress."""

    def __init__(self, enabled: bool = True, stream: TextIO | None = None) -> None:
        self.stream = stream if stream is not None else sys.stderr
        self.enabled = enabled
        self.tty = enabled and bool(getattr(self.stream, "isatty", lambda: False)()) and os.getenv("TERM") != "dumb"
        self._t0 = time.monotonic()
        self._spin = self._done = self._total = 0
        self._ctx = self._detail = ""
        self._drawn = False

    def __enter__(self) -> Progress:
        return self

    def __exit__(self, *_: Any) -> None:
        self.clear()

    def clear(self) -> None:
        if self._drawn:
            self.stream.write("\r\033[K")
            self.stream.flush()
            self._drawn = False

    def status(self, detail: str) -> None:
        if not self.enabled:
            return
        if not detail:
            self.clear()
            return
        self._detail = clean_label(detail, 48)
        self._spin += 1
        self._draw()

    def step(self, line: str | None, context: str = "", done: int = 0, total: int = 0) -> None:
        if not self.enabled:
            return
        if line is None and not context:
            self._ctx = self._detail = ""
            self.clear()
            return
        self._ctx, self._done, self._total = clean_label(context, 48), done, total
        if line:
            self.clear()
            self.stream.write(f"  · {clean_label(line, 110)}\n")
            self.stream.flush()
        self._draw()

    def _draw(self) -> None:
        if not self.tty or not (self._ctx or self._detail):
            return
        bar = ""
        if self._total > 0:
            r = min(1.0, max(0.0, self._done / self._total))
            n = round(r * 12)
            bar = f"[{'█' * n}{'░' * (12 - n)}] {round(r * 100):3d}% ({self._done}/{self._total})"
        secs = int(time.monotonic() - self._t0)
        parts = [p for p in (bar, self._ctx, self._detail) if p]
        text = f"{SPINNER[self._spin % len(SPINNER)]} {' · '.join(parts)} · {secs // 60:02d}:{secs % 60:02d}"
        cols = shutil.get_terminal_size((100, 20)).columns
        if len(text) >= cols:
            text = text[: max(10, cols - 2)] + "…"
        self.stream.write(f"\r\033[K{text}")
        self.stream.flush()
        self._drawn = True


def _svc() -> ZonapropService:
    return ZonapropService()


def _print(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _table(items: list[dict[str, Any]]) -> None:
    for i in map(compact, items):
        print(f"{i['id']:>10}  {i['price']!s:>16}  {i['m2'] or ''!s:>5}m²  {i['rooms'] or ''!s:>2}amb  "
              f"{(i['barrio'] or i['city'] or '')[:22]:<22}  {(i['title'] or '')[:60]}")


def _search_params(a: argparse.Namespace) -> dict[str, Any]:
    """Los argumentos de la línea de comandos como filtros de `resolve` (también es lo que guarda --save)."""
    if not a.url and not a.location and not a.area:
        raise ValueError("pasá una URL de Zonaprop, --location o --area")
    rooms_min = a.rooms if a.rooms is not None else a.rooms_min
    rooms_max = a.rooms if a.rooms is not None else a.rooms_max
    price_max = (a.price_lt - 1) if a.price_lt is not None else a.price_max
    return dict(
        url=a.url, operation=a.operation, property_type=a.property_type, location=a.location,
        price_min=a.price_min, price_max=price_max, currency=a.currency,
        rooms_min=rooms_min, rooms_max=rooms_max, sort=getattr(a, "sort", None),
        room_types=a.room_types, area=a.area, need=_split(a.need), avoid_no=_split(a.avoid_no),
        exclude=_split(a.exclude), usage=a.usage, m2_min=a.m2_min, m2_max=a.m2_max,
        bedrooms_min=a.bedrooms_min, bathrooms_min=a.bathrooms_min, garages_min=a.garages_min,
        expenses_max=a.expenses_max, total_max=a.total_max, near=getattr(a, "near", None),
    )


def _resolve(s: ZonapropService, a: argparse.Namespace):
    return s.resolve(**_search_params(a))


def _split(values: list[str] | None) -> list[str]:
    return [v.strip() for raw in values or [] for v in raw.split(",") if v.strip()]


def _report(res: dict[str, Any]) -> None:
    for note in res["notes"]:
        print("nota:", note, file=sys.stderr)
    print(f"total en sitio: {res['totalOnSite']} | leídas: {res['pagesRead']} pág | guardados: {res['returned']}"
          f" | otra moneda: {res['skippedOtherCurrency']} | precio sospechoso: {res['skippedSuspiciousPrice']}"
          + (f" | no era lo pedido: {res['skippedNotRequested']}" if res.get("skippedNotRequested") else "")
          + (f" | posibles duplicados: {res['possibleDuplicates']}" if res.get("possibleDuplicates") else "")
          + (f" | fuera de presupuesto total: {res['skippedBudget']} | total sin confirmar: {res['unverifiedBudget']}"
             if "skippedBudget" in res else "")
          + (f" | fuera de m²: {res['skippedByM2']}" if "skippedByM2" in res else "")
          + (f" | fuera del área: {res['skippedOutsideArea']} | ubicación sin verificar: {res['unverifiedLocation']}"
             if "area" in res else "")
          + (f" | descartados por atributos: {res['skippedByAttributes']}" if "want" in res else ""),
          file=sys.stderr)


# -- comandos (uno por trabajo) ---------------------------------------------
def cmd_probe(s: ZonapropService, a: argparse.Namespace) -> int:
    res = s.probe()
    _print(res)
    return 0 if res["ok"] else 1


def _outputs(rs, res: dict[str, Any], a: argparse.Namespace) -> None:
    tracker, dashboard = a.tracker, a.dashboard
    if a.open_files and not (tracker or dashboard):
        def_xlsx, def_html = output_paths(f"busqueda-{rs.key[:10]}")
        tracker, dashboard = str(def_xlsx), str(def_html)
    if not (tracker or dashboard):
        return
    title = f"Zonaprop · {rs.area.spec if rs.area else (a.location or a.url or 'búsqueda')}"
    for kind, info in save_outputs(res["items"], title=title, area=rs.area,
                                   tracker=tracker, dashboard=dashboard, open_files=a.open_files,
                                   need=_split(a.need), near=rs.near,
                                   entry=(a.deposit_months, a.fee_months)).items():
        extra = {k: v for k, v in info.items() if k != "path"}
        print(f"{kind}: {info['path']}" + (f" {extra}" if extra else ""), file=sys.stderr)


def _check_budget(rs, pages: int) -> None:
    zones = max(1, len(rs.scope_fields))
    if zones * pages > MAX_PAGES:
        raise ValueError(f"{zones} zonas x {pages} páginas = {zones * pages} requests: el tope es {MAX_PAGES}. "
                         "Bajá --pages o achicá el área.")


def cmd_search(s: ZonapropService, a: argparse.Namespace) -> int:
    rs = _resolve(s, a)
    _check_budget(rs, a.pages)
    res = s.run(rs, max_pages=a.pages, start_page=a.start_page)
    _report(res)
    _print(res["items"]) if a.json else _table(res["items"])
    _outputs(rs, res, a)
    if a.save:
        print(f"búsqueda guardada como {s.watch_save(a.save, _search_params(a))}: `zonaprop watch` trae lo nuevo",
              file=sys.stderr)
    return 0


def _notify(text: str) -> None:
    """Notificación de escritorio si hay `notify-send` (para cron / systemd). Sólo cuentas, nunca texto de avisos."""
    exe = shutil.which("notify-send")
    if exe:  # comando fijo, sin shell; si el escritorio no responde, el chequeo no falla por eso
        with contextlib.suppress(subprocess.TimeoutExpired, OSError):
            subprocess.run([exe, "Zonaprop", text], check=False, timeout=10)  # noqa: S603  # nosec B603


def cmd_watch(s: ZonapropService, a: argparse.Namespace) -> int:
    if a.list:
        _print(s.watches())
        return 0
    if a.remove:
        if not s.watch_remove(a.remove):
            raise ValueError(f"no hay una búsqueda guardada llamada {a.remove!r}")
        return 0

    def pages(rs) -> int:
        _check_budget(rs, a.pages)
        return a.pages

    res = s.check_updates(pages=pages)
    if a.json:
        _print(res)
        return 0
    total = 0
    for sr in res["searches"]:
        if "error" in sr:
            print(f"{sr['name']}: error: {sr['error']}")
            continue
        total += len(sr["new"])
        print(f"{sr['name']}: {len(sr['new'])} nuevos" + (" (primera corrida: línea de base)" if sr["firstRun"] else ""))
        _table(sr["new"]) if sr["new"] else None
    print(f"bajas de precio: {len(res['priceDrops'])}")
    for d in res["priceDrops"]:
        print(f"  {d['id']}  {d['currency']} {d['before']:,.0f} -> {d['after']:,.0f} ({d['pct']} %)  {d['url']}")
    if a.notify and (total or res["priceDrops"]):
        _notify(f"{total} avisos nuevos, {len(res['priceDrops'])} bajas de precio")
    return 0


def cmd_new(s: ZonapropService, a: argparse.Namespace) -> int:
    rs = _resolve(s, a)
    _check_budget(rs, a.pages)
    res = s.new_listings(rs, max_pages=a.pages)
    _report(res)
    print(f"nuevos: {len(res['items'])}", file=sys.stderr)
    _print(res["items"]) if a.json else _table(res["items"])
    return 0


def cmd_learn(s: ZonapropService, a: argparse.Namespace) -> int:
    _report(s.run(s.resolve(a.url), max_pages=a.pages))
    _print(s.store.stats())
    return 0


def cmd_probe_location(s: ZonapropService, a: argparse.Namespace) -> int:
    _print(s.probe_location_field(a.slug))
    return 0


def cmd_history(s: ZonapropService, a: argparse.Namespace) -> int:
    _print(s.store.price_history(a.listing_id))
    return 0


def cmd_drops(s: ZonapropService, a: argparse.Namespace) -> int:
    _print(s.store.price_changes(since=a.since, limit=a.limit))
    return 0


def cmd_stats(s: ZonapropService, a: argparse.Namespace) -> int:
    _print(s.store.stats())
    return 0


def cmd_export(s: ZonapropService, a: argparse.Namespace) -> int:
    rows = s.store.all_listings()
    if a.out.endswith(".jsonl"):
        with open(a.out, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    else:
        flat = [compact(r) for r in rows]
        with open(a.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(flat[0]) if flat else ["id"])
            w.writeheader()
            w.writerows({k: csv_safe(v) for k, v in r.items()} for r in flat)
    print(f"{len(rows)} avisos -> {a.out}", file=sys.stderr)
    return 0


def cmd_install(a: argparse.Namespace) -> int:
    targets = _split(a.targets) or None
    res = install_all(home=a.home, targets=targets, link_cli=not a.no_links,
                      install_skill=not a.no_skill, uninstall=a.uninstall, dry_run=a.dry_run)
    if a.json:
        _print(res)
    else:
        print(format_summary(res))
    return 0


COMMANDS = {"probe": cmd_probe, "search": cmd_search, "new": cmd_new, "learn": cmd_learn, "watch": cmd_watch,
            "probe-location": cmd_probe_location, "history": cmd_history, "drops": cmd_drops,
            "stats": cmd_stats, "export": cmd_export}


def _pages(value: str) -> int:
    n = int(value)
    if not 1 <= n <= MAX_PAGES:
        raise argparse.ArgumentTypeError(f"entre 1 y {MAX_PAGES}")
    return n


class _Parser(argparse.ArgumentParser):
    """argparse (antes de 3.14) toma `-34.56,-58.45` por una opción y falla con «expected one argument»: las
    coordenadas, que en Argentina son siempre negativas, se unen a su flag con `=`."""

    def parse_known_args(self, args=None, namespace=None):  # type: ignore[override]
        glued: list[str] = []
        for arg in sys.argv[1:] if args is None else args:
            flag = glued[-1] if glued else ""  # vale también abreviado (`--nea`), como lo acepta argparse
            if len(flag) > 2 and ("--near".startswith(flag) or "--area".startswith(flag)) and re.match(r"-\d", arg):
                glued[-1] += f"={arg}"
            else:
                glued.append(arg)
        return super().parse_known_args(glued, namespace)


def build_parser() -> argparse.ArgumentParser:
    p_net = argparse.ArgumentParser(add_help=False)
    p_net.add_argument("--no-progress", action="store_true", default=argparse.SUPPRESS,
                       help="Oculta el indicador de carga en stderr")

    ap = _Parser(prog="zonaprop", description="Buscador de inmuebles de Zonaprop: CLI y servidor MCP")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--no-progress", action="store_true", help="Oculta el indicador de carga en stderr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probe", parents=[p_net], help="Prueba si el endpoint responde fuera del navegador")

    pi = sub.add_parser("install", help="Instala el MCP y la skill /zonaprop-asesor en todos tus harnesses de CLI/chat")
    pi.add_argument("--target", dest="targets", action="append",
                    help=f"Harnesses a configurar ({', '.join([*TARGETS, 'all'])}; por defecto autodetecta)")
    pi.add_argument("--uninstall", action="store_true", help="Quita zonaprop de los harnesses configurados")
    pi.add_argument("--dry-run", action="store_true", help="Muestra qué haría sin escribir archivos")
    pi.add_argument("--no-links", action="store_true", help="No crear symlinks en ~/.local/bin")
    pi.add_argument("--no-skill", action="store_true", help="No instalar la skill /zonaprop-asesor")
    pi.add_argument("--home", help=argparse.SUPPRESS)
    pi.add_argument("--json", action="store_true", help="Salida JSON detallada")

    for name, pages, about in (("search", 1, "Busca avisos (URL de Zonaprop o filtros) y los guarda en la base local"),
                               ("new", 3, "Sólo los avisos nuevos desde la corrida anterior de la misma búsqueda")):
        p = sub.add_parser(name, parents=[p_net], help=about)
        p.add_argument("url", nargs="?", help="URL de listado de Zonaprop (opcional si pasás --location)")
        p.add_argument("--pages", type=_pages, default=pages)
        if name == "search":
            p.add_argument("--start-page", type=_pages, default=1,
                           help="página desde la que seguir una búsqueda larga (ver la nota de cobertura parcial)")
        p.add_argument("--operation", choices=["sale", "rent", "temporary_rent"], help="venta/alquiler")
        p.add_argument("--type", dest="property_type",
                       help="depto, casa, ph, galpon, deposito, local, oficina, consultorio, cochera, terreno, ...")
        p.add_argument("--usage", choices=["habitacional", "profesional", "comercial"],
                       help="uso buscado (ej. profesional exige apto profesional en vivienda)")
        p.add_argument("--location", help="slug, nombre o id: palermo, vicente-lopez, V1-C-1003694")
        p.add_argument("--area", help='barrios oficiales de CABA con margen: "belgrano+300m", "belgrano,nunez+200m", '
                       '"-34.56,-58.45 r=1200m". Filtra por polígono, no por la etiqueta del aviso. '
                       "--pages es por cada zona consultada")
        p.add_argument("--rooms", type=int, help="ambientes exactos (atajo de --rooms-min/--rooms-max)")
        p.add_argument("--rooms-min", type=int)
        p.add_argument("--rooms-max", type=int)
        p.add_argument("--bedrooms-min", type=int, help="dormitorios mínimos")
        p.add_argument("--bathrooms-min", type=int, help="baños mínimos")
        p.add_argument("--garages-min", type=int, help="cocheras mínimas")
        p.add_argument("--m2-min", type=int, help="superficie mínima en m²")
        p.add_argument("--m2-max", type=int, help="superficie máxima en m²")
        p.add_argument("--price-min", type=int)
        p.add_argument("--price-max", type=int, help="inclusivo")
        p.add_argument("--price-lt", type=int, help='estrictamente menor ("menos de")')
        p.add_argument("--expenses-max", type=int, help="tope de expensas en ARS")
        p.add_argument("--total-max", type=int, help="presupuesto mensual máximo sumando precio + expensas")
        p.add_argument("--currency", choices=["ars", "usd"])
        p.add_argument("--with", dest="room_types", action="append",
                       help="filtro DEL SITIO: balcon, lavadero, suite, ... (repetible). Pierde avisos: preferí --need")
        p.add_argument("--need", action="append", help="filtro propio por texto: el aviso tiene que decir que sí "
                       "(balcon, mascotas, aire, cochera, amoblado, dueno_directo, ...)")
        p.add_argument("--avoid-no", action="append",
                       help="filtro propio: descarta sólo los que dicen que no (p. ej. mascotas)")
        p.add_argument("--without", dest="exclude", action="append",
                       help="filtro propio: descarta los que confirman que sí (p. ej. --without amoblado para sin amoblar)")
        p.add_argument("--json", action="store_true", help="Salida JSON completa (schema listing.schema.json)")
        if name == "search":  # `new` devuelve sólo lo nuevo: el Excel marcaría todo lo demás como dado de baja
            p.add_argument("--tracker", metavar="ARCHIVO.xlsx",
                           help="Excel de seguimiento; si ya existe, conserva tus estados y notas")
            p.add_argument("--dashboard", metavar="ARCHIVO.html", help="Dashboard con mapa y gráficos")
            p.add_argument("--open", dest="open_files", action="store_true",
                           help="Abre Excel y Dashboard al terminar (en ~/.zonaprop/salidas si no diste ruta)")
            p.add_argument("--sort", choices=["relevance", "newest"], default=None)
            p.add_argument("--deposit-months", type=float, default=1.0, metavar="N",
                           help="meses de depósito para el costo de entrada estimado del Excel y el dashboard (default 1)")
            p.add_argument("--fee-months", type=float, default=0.0, metavar="N",
                           help="meses de comisión a cargo del inquilino para ese estimado (default 0)")
            p.add_argument("--near", metavar="LAT,LON",
                           help='tu punto de referencia (trabajo, facultad): suma la distancia en línea recta de cada '
                                'aviso, p. ej. --near "-34.5627,-58.4563". No filtra')
            p.add_argument("--save", metavar="NOMBRE",
                           help="guarda esta búsqueda; después `zonaprop watch` trae sólo lo nuevo y las bajas de precio")

    p = sub.add_parser("watch", parents=[p_net], help="Novedades de las búsquedas guardadas con `search --save`")
    p.add_argument("--list", action="store_true", help="muestra las búsquedas guardadas")
    p.add_argument("--remove", metavar="NOMBRE", help="quita una búsqueda guardada")
    p.add_argument("--pages", type=_pages, default=3, help="páginas a leer de cada búsqueda")
    p.add_argument("--notify", action="store_true", help="notificación de escritorio si hay novedades (notify-send)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("learn", parents=[p_net], help="Lee páginas para aprender ubicaciones")
    p.add_argument("url")
    p.add_argument("--pages", type=_pages, default=5)
    sub.add_parser("probe-location", parents=[p_net], help="Calibra el campo del body para una zona").add_argument("slug")
    sub.add_parser("history", help="Historial de precio de un aviso").add_argument("listing_id")
    p = sub.add_parser("drops", help="Bajas de precio detectadas entre corridas")
    p.add_argument("--since")
    p.add_argument("--limit", type=int, default=30)
    sub.add_parser("export", help="Exporta la base local a CSV o JSONL").add_argument("out", help="archivo .csv o .jsonl")
    sub.add_parser("stats", help="Estado de la base local")
    pm = sub.add_parser("mcp", help="Levanta el servidor MCP (stdio por defecto, o --http para ChatGPT/remoto)")
    mg = pm.add_mutually_exclusive_group()
    mg.add_argument("--http", action="store_true", help="Transporte Streamable HTTP (http://127.0.0.1:8765/mcp)")
    mg.add_argument("--sse", action="store_true", help="Transporte HTTP SSE")
    pm.add_argument("--host", default="127.0.0.1", help="Host de escucha en modo HTTP/SSE (default: 127.0.0.1)")
    pm.add_argument("--port", type=int, default=8765, help="Puerto en modo HTTP/SSE (default: 8765)")
    pm.add_argument("--allow-host", action="append", default=[],
                    help="Host externo permitido tras túnel HTTPS (requiere ZP_MCP_TOKEN)")
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows redirige en cp1252: `--json > x.json` no sería UTF-8
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    a = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(name)s: %(message)s")
    if a.cmd == "mcp":
        from .mcp_server import run_server  # noqa: PLC0415  (no cargar el SDK de MCP para la CLI)
        try:
            run_server("streamable-http" if a.http else ("sse" if a.sse else "stdio"),
                       host=a.host, port=a.port, allow_hosts=a.allow_host)
        except ValueError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    try:
        if a.cmd == "install":
            return cmd_install(a)
        svc = _svc()
        with Progress(enabled=not a.no_progress) as prog:
            svc.on_progress = prog.step
            if hasattr(svc.client, "on_status"):
                svc.client.on_status = prog.status
            return COMMANDS[a.cmd](svc, a)
    except (ZonapropError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrumpido", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
