# Seguridad

## Cómo avisar de una vulnerabilidad

Usá **[Report a vulnerability](https://github.com/0xMax-Sec/zonaprop-mcp/security/advisories/new)** (pestaña
*Security* del repo). El aviso es privado: no abras un issue público con los detalles.

Contá qué versión usaste, cómo reproducirlo y qué impacto le ves. Es un proyecto personal: la respuesta es a mejor
esfuerzo, normalmente dentro de la semana. Si el problema se confirma, se corrige con un test que falle si reaparece y
se publica una versión nueva con el crédito a quien lo reportó, salvo que prefiera no figurar.

## Qué se mantiene

La última versión publicada (rama `main`).

## Qué cuenta como vulnerabilidad acá

La herramienta lee texto escrito por terceros (los avisos) y lo lleva a un agente de IA, a un Excel y a una página
HTML. Interesa todo lo que rompa esas fronteras:

- Texto de un aviso que termine ejecutándose: fórmula en el Excel o el CSV, HTML o script en el dashboard.
- Una URL o un filtro que haga que la herramienta le pegue a un host que no sea `zonaprop.com.ar`.
- Escritura o apertura de archivos fuera de donde corresponde (rutas, symlinks) desde la CLI, el instalador o el MCP.
- Acceso al servidor MCP por HTTP sin el token, o lectura del token.
- Texto que cuelgue el proceso (expresiones regulares, archivos previos armados a propósito).
- Datos personales de anunciantes que hayan quedado en los datos de prueba del repo.

Cada frontera y su control están en [`docs/TECNICO.md`](docs/TECNICO.md#fronteras-de-confianza); las revisiones
hechas, en [`REVIEW.md`](REVIEW.md).

## Qué queda afuera

Fallas del sitio de Zonaprop o de su API (reportalas a Zonaprop) y el uso de la herramienta para saltear sus
protecciones: no es un objetivo del proyecto.
