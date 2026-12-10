# Endpoint de listados de Zonaprop

Relevado el 2026-11-25 capturando el tráfico del propio frontend (RPLIS v8.330). No es una API pública:
puede cambiar sin aviso. Si algo deja de andar, recapturar el body desde el navegador (ver § Recaptura).

## Request

```
POST https://www.zonaprop.com.ar/rplis-api/postings
content-type: application/json
accept: application/json
origin: https://www.zonaprop.com.ar
referer: https://www.zonaprop.com.ar/<la URL de listado equivalente>
```

Body: objeto plano con ~55 claves. Ejemplo completo y real en `request-body.example.json`. Las que importan:

| Clave | Tipo | Valores (ver `catalogs.json`) |
|---|---|---|
| `tipoDeOperacion` | string | `"1"` venta · `"2"` alquiler · `""` todas |
| `tipoDePropiedad` | string | `"2"` depto · `"1"` casa · `"2001"` PH · `""` todos ... |
| `province` / `city` / `zone` | string \| null | número final del `locationId`; **uno solo** por request |
| `ambientesminimo` / `ambientesmaximo` | int | `0` = sin filtro |
| `habitacionesminimo` / `habitacionesmaximo` | int | dormitorios; `0` = sin filtro |
| `moneda` | string | `"1"` ARS · `"2"` USD · `""` (obligatoria si hay precio) |
| `preciomin` / `preciomax` | int \| null | **inclusivo** (`<=`); sin expensas |
| `expensasminimo` / `expensasmaximo` | int \| null | sin verificar |
| `roomType` | string | `"1000100"` balcón (verificado); otros en `catalogs.json` |
| `sort` | string | `"relevance"` · `"more_recent"` |
| `pagina` | int | 1..N; 30 avisos por página; probado hasta la 1.000 |

El resto de las claves va con su valor por defecto (`BODY_TEMPLATE` en `zonaprop/client.py`).

## Response

```jsonc
{
  "paging": {"currentPage": 1, "lastPage": false, "limit": 30, "total": 149, "totalPages": 5},
  "listPostings": [ /* 30 avisos */ ],
  "filters": { /* opciones de filtros visibles */ },
  "moreFilters": { /* incluye roomType, comodidades, etc. con sus ids */ },
  // ~55 claves más de UI/SEO que no se usan
}
```

Campos de cada aviso que usa el normalizador (ejemplo real en `response.example.json`):

| Campo crudo | Normalizado | Nota |
|---|---|---|
| `postingId` | `id` | clave estable |
| `priceOperationTypes[0].prices[0]` | `price {amount, currency, onRequest}` | `currencyId` 1=ARS 2=USD; `amount` 0/null = a consultar |
| `expenses` | `expenses {amount, currency}` | `currency "$"` = ARS |
| `mainFeatures.CFT1/2/3/4/5/7/100/101` | rooms, bedrooms, bathrooms, toilets, ageYears, parkingSpaces, totalAreaM2, coveredAreaM2 | labels en singular/plural; usar el id |
| `postingLocation.location` (anidado por `parent`) | `location.hierarchy`, `neighborhood`, `subNeighborhood`, `city`, `province` | niveles `BARRIO`, `ZONA`, `CIUDAD`, `PROVINCIA`, `PAIS` |
| `postingLocation.postingGeolocation.geolocation` | `latitude`, `longitude` | |
| `publisher` | `contact.agencyName`, `contact.publisherId` | |
| `whatsApp` | `contact.whatsapp` | |
| `visiblePictures.pictures[].url730x532` | `images[]` | |
| `avisoDuplicado` | `isDuplicate` | string `"aviso_sinduplicado_<id>"` = **no** es duplicado |
| `modified_date` | `modifiedAt` | ISO con offset |

## Comportamientos del sitio a tener en cuenta

1. **Ubicación:** un solo campo. `city` + `province` juntos → ignora `city` (devuelve toda la provincia).
2. **Moneda:** con `moneda` y precio, el sitio **convierte** y mezcla avisos en la otra moneda (63 de 646 en el e2e).
3. **Tope de precio inclusivo:** `preciomax: 1300000` trae avisos de exactamente $1.300.000.
4. **Datos sucios:** precios de $1 ("Reservado"), expensas de $20 M, superficies de 6 m² o 3.830 m². Filtrar o marcar.
5. **Duplicados:** el mismo depto publicado por varias inmobiliarias, a veces en zonas distintas.
6. **Link corto:** `https://www.zonaprop.com.ar/propiedades/-<postingId>.html` redirige a la ficha.
7. **Cloudflare:** desde un navegador con sesión no hubo challenge; una URL de ficha mal formada sí lo disparó.

## Desde Python (sin MCP)

```python
from zonaprop.service import ZonapropService
s = ZonapropService()
rs = s.resolve("https://www.zonaprop.com.ar/departamentos-alquiler-belgrano.html",
               rooms_min=2, rooms_max=2, price_max=1299999, currency="ars", room_types=["balcon"])
res = s.run(rs, max_pages=20)
print(res["totalOnSite"], res["returned"], res["skippedOtherCurrency"], res["skippedSuspiciousPrice"])
for it in res["items"]: ...   # cada uno valida contra schemas/listing.schema.json
```

## Recaptura (si el endpoint cambia)

En el navegador, abrir una URL de listado, ir a la página 2 y capturar el body del `fetch` a `/rplis-api/postings`
(DevTools → Network, o interceptando `window.fetch`). Comparar con `request-body.example.json` y actualizar
`BODY_TEMPLATE` y `catalogs.json` (vía `urlparse.py`). Para descubrir el id de un barrio, abrir
`/departamentos-alquiler-<barrio>.html`, pasar de página y mirar qué campo (`city`/`zone`) lleva valor.
