# Recolector de novedades oficiales de aguas

`actualizar_fuentes.py` lee las fuentes oficiales registradas en `fuentes.json` y genera `novedades.json` para la página web. Guarda en `estado.json` lo ya visto, para marcar qué es nuevo en cada ejecución.

## Ejecutar

```bash
pip install -r requirements.txt
```

```bash
python3 actualizar_fuentes.py
```

Opciones: `--fuentes`, `--salida` y `--estado` para usar otras rutas. Por defecto los tres archivos están junto al script. Una ejecución completa tarda cerca de un minuto, porque se espera al menos 1 segundo entre solicitudes.

El User-Agent se puede cambiar con la variable de entorno `NOVEDADES_USER_AGENT` (conviene agregarle una dirección de contacto).

## Programarlo una vez al día

Con cron (ejemplo: todos los días a las 07:40, hora del servidor):

```bash
crontab -e
```

```
40 7 * * * cd /ruta/a/la/carpeta && /usr/bin/python3 actualizar_fuentes.py >> actualizar.log 2>&1
```

`estado.json` debe conservarse entre ejecuciones. Si se borra, la siguiente ejecución marca todo como nuevo y vuelve a fijar la línea base de las páginas vigiladas.

## Pruebas

```bash
pip install pytest
```

```bash
python3 -m pytest tests
```

Las pruebas no usan la red.

## Formato de `fuentes.json`

Lista de fuentes, directa o bajo la clave `"fuentes"`. Solo se leen las que tienen `"tipo": "oficial"`. Las oficiales con `"metodo": "manual"` quedan registradas para revisión humana y tampoco se leen.

| Campo | Uso |
|---|---|
| `id` | Identificador; pasa a `fuente_id` en la salida. |
| `tipo` | Debe ser `oficial` para que la fuente se lea. |
| `metodo` | `wordpress`, `diario_oficial`, `leychile` o `vigilancia`. Si falta, se deduce de la URL. |
| `url` | Dirección de consulta. |
| `url_respaldo` | Solo `wordpress`: RSS que se usa si la API falla. |
| `dias`, `terminos` | Solo `diario_oficial`: días hacia atrás (7) y términos de filtro. |
| `id_norma` | Solo `leychile`: idNorma de la norma. |

## Qué significa cada cosa en la salida

- `nuevo`: el `id` no estaba en `estado.json` antes de esta ejecución.
- `fuentes[].ok = false`: la fuente no se pudo leer; sus items no aparecen (no se reutilizan datos anteriores).
- `cambios`: páginas vigiladas donde cambió el contenido o aparecieron enlaces a documentos. Cada cambio se mantiene 30 días. Si `enlaces_nuevos` viene vacío, cambió el texto pero no hay documentos nuevos. La primera lectura de una página solo fija la línea base.
- Items de LeyChile: `fecha` es la fecha de la última versión y `extracto` reproduce las notas marginales de LeyChile que citan la norma modificatoria.

Detalle por fuente, límites y supuestos: ver `INFORME.md`.

## Publicación en el sitio (Wix)

Wix no ejecuta este script. El esquema es:

1. Este repositorio vive en GitHub. `.github/workflows/actualizar.yml` ejecuta el recolector una vez al día y guarda `novedades.json` y `estado.json` en el mismo repositorio.
2. GitHub Pages publica el repositorio, de modo que el archivo queda en `https://rhfzy8hwg5-cloud.github.io/novedades-Derechos-de-aguas/novedades.json`.
3. `wix/novedades-wix.html` es el bloque que se pega en Wix como código HTML incrustado. Antes de pegarlo hay que reemplazar `URL_NOVEDADES` por la dirección del paso 2. Los colores y la tipografía se ajustan en el bloque `:root` del mismo archivo.

El repositorio debe ser público para usar GitHub Pages en el plan gratuito: todo lo que se suba (script, `fuentes.json`, informe) queda a la vista.
