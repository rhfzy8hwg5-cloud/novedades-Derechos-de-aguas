# Informe de implementación

Fecha de las pruebas y de las primeras ejecuciones: 16-12-2026 (America/Santiago). Actualizado el mismo día (21:29) con el estudio de fuentes entregado después.

## Resultado

Las 9 fuentes automatizadas se leen bien. `novedades.json` trae 22 items: 20 noticias DGA y 2 normas de LeyChile. El Diario Oficial se leyó, pero ningún acto de Normas Generales de los últimos 7 días coincidió con los términos.

El archivo entregado corresponde a la tercera ejecución, por eso todos los items van con `nuevo: false`. En la primera (16-12-2026, 19:01) los 22 salieron como nuevos.

## Registro de fuentes (`fuentes.json`)

**Comprobado:** al iniciar la tarea no había `fuentes.json` en la carpeta. Las dos primeras ejecuciones usaron un registro provisional con las fuentes del encargo.

**Antecedente documental:** el 16-12-2026 se recibió el estudio "Fuentes de información DAA" (corte 16-12-2026). Con él se construyó el `fuentes.json` actual, de 43 fuentes en tres grupos:

| Grupo | Cantidad | Tratamiento |
|---|---|---|
| Oficiales automatizadas | 9 | Las lee el recolector. |
| Oficiales con `"metodo": "manual"` | 11 | Registradas, no se leen (Contraloría, Senado, Cámara, Poder Judicial, MOP, CIREN, BCN Resúmenes, RPOU, directorio y boletines DGA). |
| Terceros (prensa, prensa jurídica, gremios, academia, estudios, agregador, plataforma privada) | 23 | Registradas, nunca se leen. |

**Supuestos:** los `id` y los nombres de los tipos de terceros los asigné yo. Solo incluí fuentes que el estudio da por verificadas o con URL concreta; las que marca como no verificadas sin dirección quedaron fuera. Para las oficiales manuales el estudio no entrega, en varios casos, la sección exacta (Contraloría, Poder Judicial, Cámara): quedó la dirección del sitio.

## Por fuente

| Fuente | Estado | URL usada |
|---|---|---|
| DGA Noticias | Funciona | `https://dga.mop.gob.cl/wp-json/wp/v2/posts?per_page=20&_fields=id,date_gmt,link,title,excerpt` |
| Diario Oficial | Funciona, con alcance limitado | `https://www.diariooficial.interior.gob.cl/edicionelectronica/index.php?date=DD-MM-AAAA` |
| LeyChile, Código de Aguas | Funciona | `https://nuevo.leychile.cl/servicios/Navegar/get_norma_json?idNorma=5605&tipoVersion=Vigente` |
| LeyChile, Ley 21.435 | Funciona | Igual, con `idNorma=1174443` |
| DGA Legislación | Funciona (línea base: 124 documentos) | `https://dga.mop.gob.cl/legislacion/` |
| DGA Patente por no uso | Funciona (28 documentos) | `https://dga.mop.gob.cl/derechos-de-agua/patente-por-no-uso/` |
| DGA Decretos de escasez | Funciona (8 documentos) | `https://dga.mop.gob.cl/derechos-de-agua/proteccion-de-las-fuentes/decretos-de-escasez-2/` |
| DGA Zonas de prohibición | Funciona (69 documentos) | `https://dga.mop.gob.cl/derechos-de-agua/proteccion-de-las-fuentes/zonas-de-prohibicion/` |
| DGA Áreas de restricción | Funciona (113 documentos) | `https://dga.mop.gob.cl/derechos-de-agua/proteccion-de-las-fuentes/areas-de-restriccion/` |

### 1. DGA Noticias

- **Comprobado:** la API y el RSS (`https://dga.mop.gob.cl/feed/`) responden 200. `robots.txt` solo excluye `/wp-admin/`.
- **Comprobado:** la API entrega `date` y `date_gmt` idénticos; tomo `date_gmt` como UTC y lo convierto a America/Santiago. Una noticia publicada de noche puede quedar con la fecha del día anterior respecto de lo que muestra el sitio.
- Se traen las 20 publicaciones más recientes, sin filtro temático. `identificador` y `documento` van en null porque la fuente no los entrega.
- **Sin verificar en ejecución real:** el respaldo por RSS. Está implementado y la API no falló, así que solo lo cubre la lógica, no una prueba contra el sitio.

### 2. Diario Oficial

- **Comprobado:** el sumario se consulta por fecha con `index.php?date=DD-MM-AAAA`; el sitio redirige a la misma URL con `&edition=N`. Los días sin edición responden "No existen publicaciones en esta edición en la fecha seleccionada" (probado con el domingo 13-12-2026) y se cuentan como lectura correcta con cero actos.
- **Comprobado:** cada acto trae título, enlace al PDF y CVE. El sumario no trae extracto ni fecha del acto: `extracto` va en null y `fecha` es la de la edición. `url` apunta al sumario de la edición y `documento` al PDF.
- **Límite por robots.txt (comprobado):** el sitio solo permite a robots `/edicionelectronica/index.php` (Normas Generales) y los PDF de esa sección. Las demás secciones (`normas_particulares.php`, `publicaciones_judiciales.php`, `avisos_destacados.php`, etc.) están excluidas y **no se leen**. Efecto: quedan fuera los actos de la DGA publicados en Normas Particulares y los extractos de solicitudes de derechos de aprovechamiento. Leerlos exigiría autorización del Diario Oficial o revisión manual.
- El filtro compara los términos, sin distinguir tildes ni mayúsculas, contra el título del acto y contra el ministerio y servicio bajo los que aparece. No se abre el PDF, por lo que un acto que mencione los términos solo en su texto no se detecta.
- **Comprobado:** el lector extrae bien los actos de la edición 44.624 (15-12-2026). **Sin verificar:** un caso real que pase el filtro, porque no hubo ninguno en los 7 días; y el comportamiento cuando un mismo día tiene más de una edición.

### 3. BCN / LeyChile

- **Comprobado:** existen dos consultas por idNorma sin credenciales.
  - JSON: `https://nuevo.leychile.cl/servicios/Navegar/get_norma_json?idNorma=N&tipoVersion=Vigente`. Es la que usa el propio sitio de LeyChile; no encontré documentación pública. Entrega la lista de vigencias y las notas marginales. Es la principal.
  - XML: `https://www.leychile.cl/Consulta/obtxml?opt=7&idNorma=N`. Entrega `fechaVersion`, pero no la norma modificatoria. Queda como respaldo; si se usa, `extracto` va en null.
- **Resultado obtenido:** ambas normas tienen última versión de 09-10-2026. Las notas de LeyChile con esa fecha citan "Ley 21841 Art. 2 D.O. 09.10.2026" (Código de Aguas) y "Ley 21841 Art. 1 N° 1 ... N° 5 D.O. 09.10.2026" (Ley 21.435). El dato proviene de las notas de LeyChile; no fue contrastado con el Diario Oficial.
- **Supuesto:** la norma modificatoria se identifica por las notas cuya fecha de D.O. coincide con la fecha de la última versión. Si una modificación entra en vigencia en una fecha distinta de su publicación, no habrá coincidencia y `extracto` quedará en null.
- **Bloqueo observado:** una de las solicitudes de prueba al XML respondió 401 con el aviso "API con autenticación mediante API-KEY", que anuncia el reemplazo de los servicios web por una API con clave. El reintento, con más separación, respondió 200. Por eso el script espera 3 segundos entre solicitudes a LeyChile y no reintenta un 401. **Riesgo:** ambos servicios pueden dejar de responder sin clave; en ese caso la fuente saldrá con `ok: false`. Lo estable sería solicitar la API-KEY a la BCN; el script no usa credenciales.
- **Sin verificar:** `robots.txt`. Ni `www.leychile.cl` ni `nuevo.leychile.cl` ni `www.bcn.cl` publican uno (devuelven una página HTML), por lo que se trató como sin restricciones declaradas.
- El Código de Aguas tiene además texto con vigencia diferida (rige desde 25-02-2027, según la alerta de LeyChile). El script informa solo la "Última Versión" vigente.

### 4. Páginas DGA vigiladas

- **Comprobado:** en las cinco páginas el contenido está en `.entry-content`. Se guarda el SHA-256 de su texto y los enlaces a documentos (pdf, doc, xls, zip, kmz y similares) que estén dentro de ese bloque; se excluyen menús y pie de página.
- **Comprobado:** `/areas-de-restriccion/` redirige a `/derechos-de-agua/proteccion-de-las-fuentes/areas-de-restriccion/` y se lee bien.
- **Corregido:** la dirección corta `/zonas-de-prohibicion/` del encargo redirige a `https://dga.mop.gob.cl/document/zonas-de-prohibicion/`, una ficha sin contenido. La dirección que indica el estudio, bajo `/derechos-de-agua/proteccion-de-las-fuentes/`, se lee bien y es la que quedó en `fuentes.json`.
- **Sin verificar en ejecución real:** la detección de un cambio (no hubo cambios entre las dos ejecuciones). Está cubierta por una prueba automática.

## Ejecución en GitHub Actions

**Comprobado (16-12-2026, 21:39):** la tarea `Actualizar novedades` se ejecutó completa en GitHub y guardó `novedades.json` y `estado.json` en el repositorio.

| Fuente | Resultado desde GitHub |
|---|---|
| DGA Noticias | Funciona (20 items) |
| Diario Oficial | Funciona (0 coincidencias) |
| Páginas DGA vigiladas (5) | Funcionan |
| LeyChile, Código de Aguas y Ley 21.435 | **Fallan.** El servicio JSON no devolvió la norma y el XML respondió HTTP 401 (aviso de API-KEY). |

**Interpretación:** LeyChile rechaza las consultas sin clave cuando provienen de los servidores de GitHub; las mismas consultas respondieron bien desde el equipo donde se desarrolló el script. Con una sola ejecución no se puede afirmar que el rechazo sea permanente.

**Efecto:** mientras dure, el sitio no mostrará los dos items de normas y el bloque avisará que BCN · Ley Chile no se pudo leer. No se usan datos anteriores.

**Pendiente:** solicitar la API-KEY a la BCN y conocer el formato de la nueva API para adaptar el lector. El script no intenta saltar el bloqueo.

## Correcciones del 25-12-2026

1. **Días con más de una edición del Diario Oficial.** Esos días (17, 18, 19, 21, 22 y 24 de diciembre) el sitio redirige a `select_edition.php`, que `robots.txt` no permite; el script llegaba ahí por la redirección y luego no reconocía la página. Ahora `robots.txt` se comprueba en cada redirección y las ediciones se piden por número a `index.php`, que sí está permitido (`edition=44628`, `44628-B`, `44628-C`). El número se estima desde un día cercano y solo se acepta si los PDF corresponden a esa fecha y edición. Con el arreglo apareció la Res. Ex. DGA N° 2.425 (CVE-2922325, edición 44.628-B del 19-12-2026), que se había omitido.
2. **Falsos cambios en las páginas de la DGA.** El 24-12-2026 el sitio retiró un botón "Descargar todos los archivos (.zip)" y las cinco páginas se informaron como modificadas. En cuatro se comprobó que ese era el único cambio; en Zonas de prohibición se asumió, por coincidir fecha y cantidad de documentos. El botón ya no se considera y los cinco avisos se retiraron.

## Supuestos de diseño

1. `clase`: `noticia` para DGA, `acto` para el Diario Oficial, `modificacion` para LeyChile. `norma` queda disponible sin uso.
2. `nuevo` se calcula contra `estado.json`; en la primera ejecución todo es nuevo.
3. `fuentes[].items` cuenta los items aportados a la lista. Las páginas vigiladas aportan 0 y se reflejan en `cambios`.
4. Si el Diario Oficial falla solo algunos días, la fuente sale con `ok: false`, el error indica los días y se conservan los actos de los días leídos en esa misma ejecución.
5. Un cambio detectado se mantiene 30 días en `cambios`, para que la web no lo pierda al día siguiente.
6. `robots.txt` se evalúa con la regla más específica (RFC 9309), porque el analizador estándar de Python aplica la primera regla que coincide y habría bloqueado el sumario que el Diario Oficial permite expresamente.
7. No instalé `feedparser`: el RSS se lee con la biblioteca estándar.

## Verificación

- `python3 -m pytest tests`: 7 pruebas, todas pasan (formato, orden y tope de 60, fuente caída, error inesperado, filtro y CVE del Diario Oficial, enlaces nuevos, solo fuentes oficiales, robots.txt).
- Tres ejecuciones reales completas: todas el 16-12-2026: dos con el registro provisional (8 de 9 fuentes) y una a las 21:29 con el registro definitivo (9 de 9).
