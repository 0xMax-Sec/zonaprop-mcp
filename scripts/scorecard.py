#!/usr/bin/env python3
"""Tarjeta de puntaje: mide lo mismo en cada versión para corroborar que la nueva es mejor. Sin red.

    python scripts/scorecard.py --label v1.1 [--note "..."] [--shots docs/img/despues]

Guarda las mediciones en docs/scorecard.json (una entrada por etiqueta) y regenera docs/SCORECARD.md.
Necesita Playwright (dev) y, para contar las oportunidades del Excel, LibreOffice (`soffice`); sin él queda "n/d".
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess  # nosec B404 - sólo ejecuta soffice y pytest, sin shell
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]

from build_examples import build  # noqa: E402  (scripts/, se agrega al path arriba)
from openpyxl import load_workbook  # noqa: E402

from zonaprop.service import ZonapropService  # noqa: E402
from zonaprop.store import Store  # noqa: E402

TRAMPAS = ROOT / "tests" / "fixtures" / "trampas.jsonl"
LEAFLET = ROOT / "tests" / "fixtures" / "leaflet-1.9.4"
DATA, CARD = ROOT / "docs" / "scorecard.json", ROOT / "docs" / "SCORECARD.md"
METRICS = [  # (clave, qué mide, meta)
    ("trampas_sin_marcar", "Casos reales dudosos que pasan sin marcar (de 7)", "0"),
    ("control_marcado", "Aviso sano marcado o descartado por error", "0"),
    ("informa_cobertura", "La respuesta dice cuántas páginas quedaron sin leer", "sí"),
    ("oport_excel", "Oportunidades que marca el Excel (corpus de 264)", "= dashboard"),
    ("oport_dashboard", "Oportunidades que marca el dashboard (ARS + USD)", "= Excel"),
    ("tests_ok", "Tests que pasan", "todos"),
    ("tests_salteados", "Tests salteados fuera de las pruebas en vivo", "0"),
    ("movil_primera_ficha", "Celular 390 px: se ve un aviso al abrir", "sí"),
    ("movil_scroll_horizontal", "Celular 390 px: scroll horizontal", "no"),
    ("movil_targets_chicos", "Celular 390 px: controles de menos de 44 px", "0"),
    ("contraste_acento", "Contraste del color de acento sobre blanco (AA ≥ 4,5)", "≥ 4,5"),
    ("html_kb", "Peso del dashboard de ejemplo (KB)", "—"),
    ("cond_min", "Condiciones del alquiler: peor campo contra los 264 etiquetados", "≥ 0,95"),
    ("mcp_tools", "Tools del MCP", "—"),
]


class _Fake:
    def __init__(self, postings):
        self.postings = postings

    def iter_pages(self, filters, max_pages=1, **_):
        yield 1, {"paging": {"total": len(self.postings), "totalPages": 1, "lastPage": True},
                  "listPostings": self.postings}


def motor(tmp: Path) -> dict:
    rows = [json.loads(line) for line in TRAMPAS.read_text(encoding="utf-8").splitlines()]
    svc = ZonapropService(Store(str(tmp / "s.db")), _Fake([r["posting"] for r in rows]))  # type: ignore[arg-type]
    rs = svc.resolve(operation="rent", property_type="depto", location="capital-federal", currency="ars",
                     rooms_min=1, rooms_max=1, total_max=700_000, need=["amoblado"])
    res = svc.run(rs, max_pages=1)
    got = {it["id"]: it for it in res["items"]}
    missed = control = 0
    for r in rows:
        item, want = got.get(r["posting"]["postingId"]), r["espera"]
        if want is None:
            control += item is None or bool(item.get("flags")) if r["caso"].startswith("control") else 0
        elif want.startswith("flag:"):
            missed += item is None or want[5:] not in (item.get("flags") or [])
        else:  # skip:<motivo>
            missed += item is not None
    return {"trampas_sin_marcar": missed, "control_marcado": control,
            "informa_cobertura": "sí" if "coverage" in res else "no"}


def excel(xlsx: Path, tmp: Path) -> dict:
    soffice = shutil.which("soffice")
    if not soffice:
        return {"oport_excel": "n/d"}
    out = tmp / "recalc"
    # Comando fijo, sin shell; recalcula las fórmulas para poder leer sus valores.
    subprocess.run([soffice, "--headless", "--convert-to", "xlsx", "--outdir", str(out), str(xlsx)],  # noqa: S603  # nosec B603
                   check=True, capture_output=True, timeout=120)
    ws = load_workbook(out / xlsx.name, data_only=True)["Avisos"]
    col = next(c.column for c in ws[1] if str(c.value or "").lower().startswith("vs. zona"))
    vals = [ws.cell(row=r, column=col).value for r in range(2, ws.max_row + 1)]
    return {"oport_excel": sum(1 for v in vals if isinstance(v, (int, float)) and v <= -0.10)}


MOBILE_JS = """() => {
  const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const card = document.querySelector('#ranking li');
  const ctl = [...document.querySelectorAll('button, a[href], input, select, [role=button]')].filter(vis);
  const lum = h => { const c = [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255)
      .map(v => v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4));
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
  return {
    first: card ? card.getBoundingClientRect().top < innerHeight : false,
    hscroll: document.documentElement.scrollWidth > innerWidth + 1,
    small: ctl.filter(e => e.getBoundingClientRect().height < 44).length,
    contrast: /^#[0-9a-f]{6}$/i.test(accent) ? Math.round(1.05 / (lum(accent) + 0.05) * 100) / 100 : null,
  };
}"""


def dashboard(page_path: Path, shots: Path | None) -> dict:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415  (sólo dev)

    def route(r):
        url = r.request.url
        if url.startswith("file://"):
            return r.continue_()
        if url.startswith("https://unpkg.com/leaflet@1.9.4/dist/"):
            name = url.rsplit("/", 1)[1]
            kind = "text/css" if name.endswith(".css") else "application/javascript"
            return r.fulfill(body=(LEAFLET / name).read_bytes(),
                             headers={"content-type": kind, "access-control-allow-origin": "*"})
        return r.abort()

    out: dict = {"html_kb": round(page_path.stat().st_size / 1024)}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, size, scheme in (("escritorio-claro", (1440, 900), "light"), ("escritorio-oscuro", (1440, 900), "dark"),
                                   ("celular-claro", (390, 844), "light"), ("celular-oscuro", (390, 844), "dark")):
            page = browser.new_page(viewport={"width": size[0], "height": size[1]}, color_scheme=scheme)
            page.route("**/*", route)
            page.goto(page_path.as_uri())
            page.wait_for_function("document.querySelector('#zp-visible').textContent !== '0'")
            if shots:  # antes de recorrer monedas: la captura es la vista con la que abre
                shots.mkdir(parents=True, exist_ok=True)
                page.screenshot(path=str(shots / f"{name}.png"))
            if name == "escritorio-claro":
                deals = 0
                for cur in page.eval_on_selector_all("#f-cur option", "els => els.map(e => e.value)"):
                    page.select_option("#f-cur", cur)
                    page.wait_for_timeout(400)
                    deals += int(page.inner_text("#kpi-deals"))
                out["oport_dashboard"] = deals
            if name == "celular-claro":
                m = page.evaluate(MOBILE_JS)
                out.update(movil_primera_ficha="sí" if m["first"] else "no",
                           movil_scroll_horizontal="sí" if m["hscroll"] else "no",
                           movil_targets_chicos=m["small"], contraste_acento=m["contrast"])
            page.close()
        browser.close()
    return out


def tests() -> dict:
    # Comando fijo, sin shell.
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider"],  # nosec B603
                         cwd=ROOT, capture_output=True, text=True, timeout=600, check=False)
    lines = run.stdout.splitlines()
    skipped = sum(int(ln.split("]")[0].split("[")[1]) for ln in lines
                  if ln.startswith("SKIPPED") and "tests/test_live.py" not in ln)
    passed = next((int(tok) for ln in reversed(lines) for i, tok in enumerate(ln.split()[:-1])
                   if tok.isdigit() and ln.split()[i + 1].startswith("passed")), 0)
    return {"tests_ok": passed, "tests_salteados": skipped}


def capacidades() -> dict:
    """Lo que la versión sabe hacer: precisión del extractor de condiciones (si existe) y tools del MCP."""
    out: dict = {}
    gold = ROOT / "tests" / "fixtures" / "gold_conditions.jsonl"
    try:
        from zonaprop.conditions import FIELDS, extract  # noqa: PLC0415  (no existe en versiones viejas)
    except ImportError:
        FIELDS = ()
    if FIELDS and gold.exists():
        from datetime import date  # noqa: PLC0415

        rows = [json.loads(line) for line in gold.read_text(encoding="utf-8").splitlines()]
        corpus = {r["id"]: f'{r["title"]}\n{r["desc"]}' for r in map(
            json.loads, (ROOT / "tests" / "fixtures" / "corpus_belgrano_2amb.jsonl").read_text(encoding="utf-8").splitlines())}
        pred = {g["id"]: extract(corpus[g["id"]], date(2026, 11, 26)) for g in rows}

        def same(field: str, a, b) -> bool:
            if field == "garantia":
                return sorted(a or []) == sorted(b or [])
            return (None if a is None else float(a)) == (None if b is None else float(b)) if field == "deposito_meses" else a == b

        out["cond_min"] = round(min(sum(same(f, pred[g["id"]].get(f), g[f]) for g in rows) / len(rows) for f in FIELDS), 3)
    from zonaprop import mcp_server  # noqa: PLC0415  (import pesado: sólo para contar)

    tools = getattr(getattr(mcp_server.mcp, "_tool_manager", None), "_tools", None)
    out["mcp_tools"] = len(tools) if tools else "n/d"
    return out


def _cell(value) -> str:
    return str(value).replace(".", ",") if isinstance(value, float) else str(value)   # coma decimal, como las metas


def render(data: dict) -> str:
    labels = list(data)
    head = "| Qué se mide | " + " | ".join(labels) + " | Meta |"
    rows = [head, "|---|" + "---|" * (len(labels) + 1)]
    for key, desc, goal in METRICS:
        rows.append(f"| {desc} | " + " | ".join(_cell(data[lb]["m"].get(key, "—")) for lb in labels) + f" | {goal} |")
    notes = [f"- **{lb}:** {data[lb]['nota']}" for lb in labels if data[lb].get("nota")]
    return ("# Tarjeta de puntaje\n\nMisma medición en cada versión (`python scripts/scorecard.py --label <versión>`), "
            "sin red: casos trampa de `tests/fixtures/trampas.jsonl` y el corpus de 264 avisos.\n\n"
            + "\n".join(rows) + ("\n\n" + "\n".join(notes) if notes else "") + "\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--label", required=True)
    ap.add_argument("--note", default="")
    ap.add_argument("--shots", type=Path, default=None, help="carpeta para las 4 capturas del dashboard")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        xlsx, page = build(tmp / "salidas")
        m = {**motor(tmp), **excel(xlsx, tmp), **dashboard(page, args.shots), **tests(), **capacidades()}
    data = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    data[args.label] = {"m": m, "nota": args.note}
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    CARD.write_text(render(data), encoding="utf-8")
    print(json.dumps(m, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
