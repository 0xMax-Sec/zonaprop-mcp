"""Regenera examples/salidas/ con el detector y el geo REALES sobre el corpus de tests, anonimizado.

    python scripts/build_examples.py

Anonimiza: anunciante -> "Anunciante N", sin @handles en el texto, dirección -> "Calle al 2100" (sin altura exacta),
coordenadas redondeadas a 3 decimales (~100 m), sin WhatsApp. Los ids siguen siendo de avisos reales.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from salidas_corpus import corpus_items  # noqa: E402  (vive en tests/, se agrega al path arriba)

from zonaprop import geo  # noqa: E402
from zonaprop.attributes import classify  # noqa: E402
from zonaprop.conditions import extract  # noqa: E402
from zonaprop.dashboard import build_dashboard  # noqa: E402
from zonaprop.normalize import quality_flags  # noqa: E402
from zonaprop.service import mark_duplicates  # noqa: E402
from zonaprop.tracker import export_tracker  # noqa: E402

AREA = "belgrano+300m"
OUT = ROOT / "examples" / "salidas"
ALTURA = re.compile(r"\b(\d{3,5})\b")
HANDLE = re.compile(r"@[\w.]{2,30}")


def anonymize(items: list[dict]) -> list[dict]:
    names: dict[str, str] = {}
    for it in items:
        pub = it["contact"].get("agencyName") or ""
        names.setdefault(pub, f"Anunciante {len(names) + 1}")
        for field in ("title", "description"):
            it[field] = HANDLE.sub("@…", it.get(field) or "")
        it["contact"] = {"agencyName": names[pub], "publisherId": None, "whatsapp": None}
        loc = it["location"]
        loc["address"] = ALTURA.sub(lambda m: str(int(m.group(1)) // 100 * 100), loc.get("address") or "") or None
        for k in ("latitude", "longitude"):
            if isinstance(loc.get(k), float):
                loc[k] = round(loc[k], 3)
    return items


def build(out: Path = OUT) -> tuple[Path, Path]:
    """Escribe el Excel y el dashboard de ejemplo en `out` y devuelve sus rutas (lo reusa scripts/scorecard.py)."""
    area = geo.area_from_spec(AREA)
    items = anonymize(corpus_items(with_extras=False))
    for it in items:
        text = f"{it['title']}\n{it.get('description') or ''}"
        it["attributes"] = classify(text)
        it["conditions"] = extract(text)
        loc = it["location"]
        it["geo"] = geo.locate(loc["latitude"], loc["longitude"], area)
        it["flags"] = quality_flags(it)
    mark_duplicates(items)
    out.mkdir(parents=True, exist_ok=True)
    xlsx, page = out / "ejemplo_seguimiento.xlsx", out / "ejemplo_dashboard.html"
    xlsx.unlink(missing_ok=True)
    export_tracker(items, str(xlsx))
    build_dashboard(items, str(page), f"Ejemplo · alquiler 2 ambientes · {AREA} (datos anonimizados)",
                    area=geo.area_drawing(area),
                    google_maps_key="")  # "" = sin clave aunque ZP_GOOGLE_MAPS_KEY esté seteada: va al repo
    return xlsx, page


def main() -> None:
    print(*build(), sep="\n")


if __name__ == "__main__":
    main()
