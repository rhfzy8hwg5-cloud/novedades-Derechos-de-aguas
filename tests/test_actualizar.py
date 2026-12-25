"""Pruebas mínimas: formato de salida y manejo de una fuente caída (sin red)."""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import actualizar_fuentes as af

CLAVES_ITEM = {"id", "fuente_id", "clase", "fecha", "titulo", "extracto", "url",
               "documento", "identificador", "nuevo"}
CLASES = {"noticia", "norma", "acto", "modificacion"}

SUMARIO = """<html><body><table>
<tr><td class="title1">Sumario</td><td></td></tr>
<tr><td class="title4">MINISTERIO DE OBRAS PÚBLICAS</td><td></td></tr>
<tr><td class="title5">Dirección General de Aguas</td><td></td></tr>
<tr class="content"><td>Resolución exenta número 1, de 2026.- Declara lo que indica</td>
<td><a href="https://www.diariooficial.interior.gob.cl/publicaciones/2026/12/15/44624/01/111.pdf">Ver PDF (CVE-111)</a></td></tr>
<tr><td class="title4">MINISTERIO DE HACIENDA</td><td></td></tr>
<tr class="content"><td>Certificado número 12, de 2026.- Determina interés corriente</td>
<td><a href="https://www.diariooficial.interior.gob.cl/publicaciones/2026/12/15/44624/01/222.pdf">Ver PDF (CVE-222)</a></td></tr>
</table></body></html>"""


class Respuesta:
    def __init__(self, url, cuerpo):
        self.url = url
        self.text = cuerpo if isinstance(cuerpo, str) else json.dumps(cuerpo)
        self.content = self.text.encode("utf-8")
        self._cuerpo = cuerpo

    def json(self):
        if isinstance(self._cuerpo, str):
            raise ValueError("no es JSON")
        return self._cuerpo


class ClienteFalso:
    """Responde según un diccionario {fragmento de URL: cuerpo o excepción}."""

    def __init__(self, rutas):
        self.rutas = rutas

    def get(self, url, params=None, **kw):
        for fragmento, cuerpo in self.rutas.items():
            if fragmento in url:
                if isinstance(cuerpo, Exception):
                    raise cuerpo
                return Respuesta(url, cuerpo)
        raise af.ErrorFuente(f"HTTP 404 al leer {url}")


def posts(n):
    return [{
        "id": i,
        "date_gmt": f"2026-12-{(i % 28) + 1:02d}T02:00:00",
        "link": f"https://dga.mop.gob.cl/nota-{i}/",
        "title": {"rendered": f"Título &#8211; {i}"},
        "excerpt": {"rendered": "<p>" + "x" * 500 + "</p>"},
    } for i in range(1, n + 1)]


FUENTES = [
    {"id": "dga-noticias", "tipo": "oficial", "metodo": "wordpress",
     "url": "https://dga.mop.gob.cl/wp-json/wp/v2/posts"},
    {"id": "diario-oficial", "tipo": "oficial", "metodo": "diario_oficial", "dias": 1,
     "url": "https://www.diariooficial.interior.gob.cl/edicionelectronica/index.php"},
    {"id": "dga-legislacion", "tipo": "oficial", "metodo": "vigilancia",
     "url": "https://dga.mop.gob.cl/legislacion/"},
]
PAGINA = '<div class="entry-content">%s <a href="/uploads/a.pdf">Documento A</a>%s</div>' % ("Texto de la página. " * 5, "%s")


def estado_vacio():
    return {"vistos": {}, "paginas": {}, "cambios": []}


def test_formato_de_salida():
    cliente = ClienteFalso({"wp-json": posts(70), "diariooficial": SUMARIO, "legislacion": PAGINA % ""})
    estado = estado_vacio()
    salida = af.recolectar(FUENTES, estado, cliente)

    assert list(salida) == ["generado", "fuentes", "items", "cambios"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d-0[34]:00", salida["generado"])
    for f in salida["fuentes"]:
        assert set(f) == {"id", "ok", "items", "error"}
        assert f["ok"] is True and f["error"] is None
    assert len(salida["items"]) == af.MAX_ITEMS
    fechas = [it["fecha"] for it in salida["items"]]
    assert fechas == sorted(fechas, reverse=True)
    for it in salida["items"]:
        assert set(it) == CLAVES_ITEM
        assert it["clase"] in CLASES
        assert re.fullmatch(r"\d{4}-\d\d-\d\d", it["fecha"])
        assert it["nuevo"] is True
        assert it["extracto"] is None or (len(it["extracto"]) <= 300 and "<" not in it["extracto"])
    json.dumps(salida)  # serializable

    noticia = next(it for it in salida["items"] if it["fuente_id"] == "dga-noticias")
    assert noticia["titulo"].startswith("Título – ")
    # 02:00 UTC corresponde al día anterior en America/Santiago
    assert next(it for it in salida["items"] if it["id"] == "dga-noticias:27")["fecha"] == "2026-12-27"


def test_diario_oficial_filtra_y_guarda_cve():
    cliente = ClienteFalso({"diariooficial": SUMARIO})
    salida = af.recolectar([FUENTES[1]], estado_vacio(), cliente)
    assert len(salida["items"]) == 1  # solo el acto de la DGA; el de Hacienda se descarta
    acto = salida["items"][0]
    assert acto["identificador"] == "CVE-111"
    assert acto["documento"].endswith("/01/111.pdf")
    assert acto["clase"] == "acto" and acto["extracto"] is None


def test_fuente_caida_no_se_rellena():
    estado = estado_vacio()
    af.recolectar(FUENTES, estado, ClienteFalso({"wp-json": posts(3), "diariooficial": SUMARIO, "legislacion": PAGINA % ""}))
    assert len(estado["vistos"]) == 4

    caida = ClienteFalso({"wp-json": af.ErrorFuente("HTTP 503 al leer la API"),
                          "diariooficial": SUMARIO, "legislacion": PAGINA % ""})
    salida = af.recolectar(FUENTES, estado, caida)
    resumen = {f["id"]: f for f in salida["fuentes"]}
    assert resumen["dga-noticias"] == {"id": "dga-noticias", "ok": False, "items": 0,
                                        "error": "HTTP 503 al leer la API"}
    assert resumen["diario-oficial"]["ok"] is True
    # Nada de la fuente caída: ni datos antiguos ni simulados
    assert all(it["fuente_id"] != "dga-noticias" for it in salida["items"])
    # Lo ya visto deja de marcarse como nuevo
    assert [it["nuevo"] for it in salida["items"]] == [False]


def test_excepcion_inesperada_no_detiene_las_demas():
    cliente = ClienteFalso({"wp-json": "esto no es json", "diariooficial": SUMARIO, "legislacion": PAGINA % ""})
    salida = af.recolectar(FUENTES, estado_vacio(), cliente)
    resumen = {f["id"]: f for f in salida["fuentes"]}
    assert resumen["dga-noticias"]["ok"] is False and resumen["dga-noticias"]["error"]
    assert resumen["diario-oficial"]["ok"] is True


def test_vigilancia_informa_enlaces_nuevos():
    estado = estado_vacio()
    primera = af.recolectar([FUENTES[2]], estado, ClienteFalso({"legislacion": PAGINA % ""}))
    assert primera["cambios"] == []  # la primera lectura es línea base
    extra = '<a href="https://dga.mop.gob.cl/uploads/b.pdf">Documento B</a>'
    segunda = af.recolectar([FUENTES[2]], estado, ClienteFalso({"legislacion": PAGINA % extra}))
    assert len(segunda["cambios"]) == 1
    cambio = segunda["cambios"][0]
    assert set(cambio) == {"fuente_id", "url", "detectado", "enlaces_nuevos"}
    assert cambio["enlaces_nuevos"] == [{"texto": "Documento B", "url": "https://dga.mop.gob.cl/uploads/b.pdf"}]


def test_solo_fuentes_oficiales(tmp_path):
    ruta = tmp_path / "fuentes.json"
    ruta.write_text(json.dumps({"fuentes": [
        {"id": "a", "tipo": "oficial", "url": "https://dga.mop.gob.cl/x/"},
        {"id": "b", "tipo": "prensa", "url": "https://ejemplo.cl/"},
        {"id": "c", "tipo": "oficial", "metodo": "manual", "url": "https://www.contraloria.cl/"},
    ]}), encoding="utf-8")
    assert [f["id"] for f in af.cargar_fuentes(str(ruta))] == ["a"]


def test_robots_del_diario_oficial():
    robots = af.Robots("""User-agent: *
Disallow: /publicaciones/
Disallow: /edicionelectronica/
Allow: /publicaciones/*/*/*/*/01/
Allow: /edicionelectronica/index.php
""")
    base = "https://www.diariooficial.interior.gob.cl"
    assert robots.permite(base + "/edicionelectronica/index.php?date=15-12-2026")
    assert not robots.permite(base + "/edicionelectronica/normas_particulares.php?date=15-12-2026")
    assert robots.permite(base + "/publicaciones/2026/12/15/44624/01/111.pdf")
    assert not robots.permite(base + "/publicaciones/2026/12/15/44624/02/111.pdf")


def test_dia_con_dos_ediciones(monkeypatch):
    """El selector está excluido por robots.txt: se lee index.php por número."""
    from datetime import datetime
    monkeypatch.setattr(af, "ahora", lambda: datetime(2026, 12, 16, 9, 0, tzinfo=af.ZONA))
    raiz = "https://www.diariooficial.interior.gob.cl/edicionelectronica/"
    segunda = SUMARIO.replace("/44624/01/111", "/44624-B/01/333").replace("CVE-111", "CVE-333")

    class Cliente:
        def get(self, url, params=None):
            dia, edicion = params["date"], params.get("edition")
            if dia == "16-12-2026":
                return Respuesta(raiz + "index.php?date=16-12-2026&edition=44625", "<td class='title1'></td>")
            if edicion is None:
                raise af.ErrorRobots("excluido", raiz + "select_edition.php?date=15-12-2026")
            cuerpo = {"44624": SUMARIO, "44624-B": segunda}.get(edicion, "sin publicaciones")
            return Respuesta(f"{raiz}index.php?date={dia}&edition={edicion}", cuerpo)

    fuente = dict(FUENTES[1], dias=2)
    salida = af.recolectar([fuente], estado_vacio(), Cliente())
    assert salida["fuentes"][0]["ok"] is True
    assert {it["identificador"] for it in salida["items"]} == {"CVE-111", "CVE-333"}


def test_boton_del_portal_no_es_un_cambio():
    estado = estado_vacio()
    af.recolectar([FUENTES[2]], estado, ClienteFalso({"legislacion": PAGINA % " Descargar todos los archivos (.zip)"}))
    segunda = af.recolectar([FUENTES[2]], estado, ClienteFalso({"legislacion": PAGINA % ""}))
    assert segunda["cambios"] == []
