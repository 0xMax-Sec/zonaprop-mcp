# Diseño · filtros propios, ubicación real, Excel y dashboard

> **Documento histórico (26/11/2026).** Es el diseño original de los filtros propios, la ubicación real, el Excel y
> el dashboard, y se conserva como contexto.
> Lo vigente está en el [README](../README.md), `docs/ESTRUCTURA.md` y `docs/TECNICO.md`. Por ejemplo, el Excel y
> el dashboard hoy se piden por MCP con una sola tool, `export_outputs`.

## Por qué

Medición del 26/11/2026 sobre los 643 deptos de 2 ambientes en alquiler en Belgrano:

- Los filtros de atributos del sitio son binarios: incluyen sólo lo que la inmobiliaria tildó. Con "Permite mascotas"
  quedan 146; otros 427 no dicen nada (se puede preguntar) y sólo 69 dicen explícitamente que no.
- Errores del sitio contra el texto: ~1 % (balcón 1–4, aire 4 que dicen "frío-calor", mascotas 0).
- El sitio filtra por el barrio que cargó el anunciante, no por dónde está el depto: uno a una cuadra del límite queda afuera.

- **La paginación por relevancia pierde avisos**: con el mismo pedido (643 avisos según el sitio), ordenar por
  relevancia devolvió 560 distintos (83 nunca aparecieron, 13 %); ordenar por más recientes devolvió los 643.
- La taxonomía de barrios de Zonaprop no es la oficial (tiene Abasto, Barrio Norte, Once; no tiene Agronomía).

Principio: **traer amplio y completo (siempre `sort=more_recent`), clasificar en casa, filtrar con criterio del
usuario y mostrar la evidencia.** El orden que pide el usuario se aplica después, localmente.

## Módulos nuevos (contratos)

Todos en `zonaprop/`, sin red, sin estado global, con tests en `tests/`.

### `attributes.py` · detector de atributos

```python
AttrValue = Literal["si", "no", "?"]

class Attr(TypedDict):
    value: AttrValue          # "?" = el aviso no dice nada
    source: Literal["texto", "sitio", "ambos", "conflicto"] | None
    evidence: str | None      # fragmento (≤ 160 caracteres) del texto que lo prueba

ATTRIBUTES: dict[str, str]    # clave -> nombre para mostrar (ver lista abajo)

def classify(text: str, site: Mapping[str, bool] | None = None) -> dict[str, Attr]
def matches(attrs: dict[str, Attr], want: Mapping[str, Literal["si", "no_descartar", "si_o_desconocido"]]) -> bool
```

- `text` = título + descripción ya limpios (`normalize` deja `description`).
- `site[attr] = True` cuando el aviso apareció en la consulta del sitio filtrada por ese atributo.
- Negaciones primero ("no se aceptan mascotas", "no es apto mascotas", "sin aires acondicionados",
  palabras pegadas tipo "2027no se aceptan"). "Preinstalación para aire" **no** es aire.
- Conflicto texto vs sitio: gana el texto si es una negación explícita; `source = "conflicto"`.
- Atributos: `balcon`, `terraza`, `mascotas`, `aire`, `cochera`, `dueno_directo`, `apto_profesional`, `amoblado`,
  `luminoso`, `pileta`, `seguridad` (encargado / vigilancia / seguridad 24 h), `lavadero`, `apto_credito`, `seguro_caucion`.
- Modos de `matches`: `"si"` (confirmado), `"si_o_desconocido"` (confirmado o no dice), `"no_descartar"` (excluye
  sólo los que dicen que no).
- **Banco de pruebas** `tests/fixtures/gold_attributes.jsonl`: ≥ 200 avisos reales etiquetados a mano (id, texto,
  etiqueta por atributo). `tests/test_attributes_gold.py` mide aciertos por atributo y **falla si alguno baja de 95 %**.
  Incluye los casos que fallaron en la medición del 26/11.

### `geo.py` · ubicación real

```python
def load_barrios() -> dict[str, Polygon]           # 48 barrios oficiales de CABA (zonaprop/data/barrios_caba.geojson), cacheado
class Polygon: contains(lat, lon) -> bool; distance_m(lat, lon) -> float; geometry (GeoJSON lon/lat, para dibujar)
class Circle: lat, lon, radius_m, name, approx        # approx=True: zona sin polígono oficial
class Area: barrios: tuple[str, ...]; circles: tuple[Circle, ...]; margin_m: float; notes; spec; to_dict()
def area_from_spec(spec: str) -> Area                # "belgrano+300m", "belgrano,nunez+200m", "palermo, colegiales + 0.5km",
                                                     # "las canitas+200m", "-34.56,-58.45 r=1200m"
def locate(lat, lon, area, *, exact=True) -> dict    # {"inside": bool|None, "distance_m": float|None, "barrio": str|None}
def query_scope(area) -> QueryScope                  # .fields [("city", "1003652"), ...], .warnings, .barrios, .names
def barrio_at(lat, lon) -> str | None                # barrio oficial que contiene el punto
```

- Sin dependencias: proyección equirectangular local centrada en CABA (radios WGS84; error < 0,2 % en CABA), ray
  casting con MultiPolygon y agujeros, distancia punto-segmento. Aristas agrupadas en bloques con caja envolvente:
  10.000 `locate` ≈ 0,35 s.
- `area_from_spec`: nombres sin tildes ni mayúsculas, separados por coma; margen único al final (`+300m`, `+ 0.5km`,
  `+0,5 km`; unidad obligatoria; máx. 3 km). Alias oficial ↔ Zonaprop/usuario (`nunez`, `villa general mitre`,
  `pompeya`, `la paternal`, `constitucion`...). Círculo: `lat,lon r=<radio>` (radio ≤ 5 km, centro a ≤ 40 km de CABA:
  si no, avisa que probablemente estén invertidas). Spec inválida → `ValueError` con ejemplos y sugerencias.
- Zonas sin polígono oficial (barrios propios de Zonaprop: Abasto, Barrio Norte, Once, Congreso, Tribunales,
  Centro / Microcentro, Parque Centenario; sub-barrios: Belgrano C/R/Chico, Barrio Chino, Las Cañitas, Palermo
  Soho/Hollywood/Viejo/Chico, Botánico, Cid Campeador, Parque Rivadavia) → **círculo aproximado** de
  `zonaprop/data/zonas_aproximadas.json` (centro en un punto de referencia o mediana del corpus; criterio en el
  archivo). Partes de un barrio sin centro claro (Palermo Nuevo, Caballito Norte, Lomas de Núñez...) → el barrio
  oficial completo. El resto → error con sugerencias. Cada aproximación queda en `Area.notes`.
- `locate`: `distance_m` = metros al núcleo (0 = dentro del barrio/círculo); `inside` = `distance_m <= margin_m`;
  `barrio` = barrio oficial que contiene el punto (None fuera de CABA). Sin coordenadas, no numéricas o (0, 0) →
  todo None. `exact=False` (aviso con `addressVisibility` no exacta) → `inside = None`, con distancia y barrio de
  referencia: se marcan, no se descartan.
- `query_scope` devuelve `QueryScope(fields, warnings, barrios, names)`, un campo por request:
  - barrios oficiales que se superponen con el área expandida (distancia < margen; con margen 0 sólo el núcleo),
    núcleo primero y después por distancia, traducidos a `("city", n)` con `zonaprop/data/zonaprop_location_ids.json`;
  - barrios propios de Zonaprop cuyo círculo aproximado toca el área (ej. `balvanera` suma Once, Abasto, Congreso),
    porque Zonaprop los trata como hermanos y no como hijos del barrio oficial;
  - barrio oficial sin id (Agronomía) → ids de sus vecinos con advertencia; sin vecinos con id → `("province", "6")`;
  - advertencia si el área con margen sale de CABA (río o provincia: esa parte no se consulta) o no toca CABA.
  - Las zonas `D` (Belgrano R, Las Cañitas) no se agregan: son hijas de su barrio `C` y quedan cubiertas.
- Medición: `python scripts/measure_geo.py [--json]` (avisos etiquetados como un barrio que caen fuera de su polígono).

### `tracker.py` · Excel de seguimiento

```python
def export_tracker(items: list[dict], path: str, previous: str | None = None) -> dict   # resumen: nuevos, actualizados, bajas
```

- Hoja **Avisos**: una fila por aviso con link clickeable, zona, sub-barrio, dirección, precio, expensas, total, m²,
  ambientes, $/m², cada atributo (Sí / No / No dice) con la evidencia como comentario de celda, anunciante, tipo
  (dueño directo / inmobiliaria), WhatsApp publicado en el aviso, distancia al área, fecha de publicación.
- Columnas del usuario con listas desplegables: **Estado** (Por ver, Contactado, Visita agendada, Visitado,
  Descartado), **Guardado** (antes "Me gustó": Sí, Tal vez, No), **Visita** (antes "Fecha de visita"), **Puntaje** (1–5), **Notas**.
- Formato condicional por Estado, filtros, encabezado fijo, anchos legibles.
- Hoja **Resumen**: cantidad y medianas por zona; hoja **Cómo usar**.
- `previous`: si existe, **conserva las columnas del usuario por id**, actualiza precios, agrega nuevos y marca los
  que ya no aparecen (no los borra).
- Todo texto del anunciante pasa por `csv_safe` (sin fórmulas).

### `dashboard.py` · HTML con mapa

```python
def build_dashboard(items: list[dict], path: str, title: str, area: dict | None = None) -> str
```

- Un solo archivo HTML: Leaflet + OpenStreetMap (sin API key). Marcadores coloreados por $/m², popup con foto, precio,
  atributos y link. Contorno del área buscada y del margen.
- Filtros en vivo: precio máx., total con expensas máx., m² mín., cada atributo en tres estados, zona.
- Gráficos: distribución de precios por zona, $/m² por zona, precio vs. m² (dispersión).
- Ranking "mejores" con pesos ajustables (precio, $/m², m², atributos deseados).
- Texto del anunciante escapado (nunca innerHTML con datos). Funciona offline salvo los tiles del mapa.

## Integración

- `service.run`: modo `scope="amplio"` → consulta sin filtros de atributos sobre `query_scope(area)`, clasifica,
  ubica y filtra en casa; opcionalmente consulta los filtros del sitio para `site=`.
- CLI: `--area "belgrano+300m"`, `--need balcon`, `--avoid-no mascotas`, `--tracker archivo.xlsx`, `--dashboard archivo.html`.
- MCP: `search_listings(area=..., need=[...], avoid_no=[...])`, `export_tracker`, `build_dashboard`.

## Corpus de trabajo

`tests/fixtures/corpus_belgrano_2amb.jsonl`: 264 avisos reales distintos (26/11/2026; muestra de los 643, con
prioridad a los casos donde texto y filtro del sitio no coinciden) con título, descripción, coordenadas,
jerarquía de ubicación y pertenencia a los filtros del sitio (`site_balcon`, `site_mascotas`, `site_aire`,
`site_dueno`, `site_cochera`). Es dato de prueba y está anonimizado (sin nombres, matrículas, usuarios ni alturas exactas).
