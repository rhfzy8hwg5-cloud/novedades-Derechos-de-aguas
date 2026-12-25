#!/usr/bin/env python3
"""Recolector de novedades oficiales sobre derechos de aprovechamiento de aguas.

Lee fuentes.json, consulta solo las fuentes con "tipo": "oficial" y genera
novedades.json. Guarda en estado.json lo ya visto para marcar qué es nuevo.

Reglas que el código respeta:
- Ningún dato se inventa: lo que la fuente no entrega queda en null.
- Una fuente que falla se informa con ok=false y su error; no se rellena.
- Títulos y extractos son los de la propia fuente (extracto recortado a 300).
- Máximo 1 solicitud por segundo, tiempo de espera de 20 s, robots.txt.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ZONA = ZoneInfo("America/Santiago")
USER_AGENT = os.environ.get(
    "NOVEDADES_USER_AGENT",
    "HidroderechosNovedades/1.0 (recolector diario de fuentes oficiales de aguas)",
)
TOKEN_ROBOTS = "hidroderechosnovedades"
TIMEOUT = 20
PAUSA = 1.0  # segundos mínimos entre solicitudes
PAUSA_POR_HOST = {"nuevo.leychile.cl": 3.0, "www.leychile.cl": 3.0}
MAX_ITEMS = 60
LARGO_EXTRACTO = 300
DIAS_CAMBIOS = 30  # días que un cambio detectado se mantiene en "cambios"
EXT_DOCUMENTO = re.compile(
    r"\.(pdf|docx?|xlsx?|pptx?|zip|rar|kmz|kml|csv|odt|ods)(\?|#|$)", re.I
)
TERMINOS_DO = [
    "Dirección General de Aguas",
    "Código de Aguas",
    "derechos de aprovechamiento",
    "comunidad de aguas",
    "escasez hídrica",
    "zona de prohibición",
    "área de restricción",
]


class ErrorFuente(Exception):
    """Fallo al leer una fuente; el mensaje se publica en novedades.json."""


class ErrorRobots(ErrorFuente):
    """robots.txt excluye la dirección (pedida o alcanzada por redirección)."""

    def __init__(self, mensaje: str, url: str):
        super().__init__(mensaje)
        self.url = url


# --------------------------------------------------------------------------
# Utilidades de texto y fecha
# --------------------------------------------------------------------------

def ahora() -> datetime:
    return datetime.now(ZONA).replace(microsecond=0)


def limpiar(texto) -> str | None:
    """Quita etiquetas HTML y espacios sobrantes. Devuelve None si queda vacío."""
    if texto is None:
        return None
    plano = BeautifulSoup(str(texto), "html.parser").get_text(" ")
    plano = re.sub(r"\s+", " ", html.unescape(plano)).strip()
    return plano or None


def extracto(texto) -> str | None:
    plano = limpiar(texto)
    if plano is None:
        return None
    return plano[:LARGO_EXTRACTO]


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar términos."""
    sin = unicodedata.normalize("NFKD", texto)
    sin = "".join(c for c in sin if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sin).lower()


def fecha_santiago(dt: datetime) -> str:
    return dt.astimezone(ZONA).date().isoformat()


# --------------------------------------------------------------------------
# robots.txt (coincidencia por regla más larga, con comodines * y $)
# --------------------------------------------------------------------------

class Robots:
    def __init__(self, texto: str | None):
        self.reglas: list[tuple[bool, str]] = []
        if texto:
            self.reglas = self._leer(texto)

    @staticmethod
    def _leer(texto: str) -> list[tuple[bool, str]]:
        grupos: list[tuple[list[str], list[tuple[bool, str]]]] = []
        agentes: list[str] = []
        reglas: list[tuple[bool, str]] = []
        en_reglas = False
        for linea in texto.splitlines():
            linea = linea.split("#", 1)[0].strip()
            if ":" not in linea:
                continue
            campo, valor = (p.strip() for p in linea.split(":", 1))
            campo = campo.lower()
            if campo == "user-agent":
                if en_reglas:
                    grupos.append((agentes, reglas))
                    agentes, reglas, en_reglas = [], [], False
                agentes.append(valor.lower())
            elif campo in ("allow", "disallow"):
                en_reglas = True
                if valor:
                    reglas.append((campo == "allow", valor))
        if agentes:
            grupos.append((agentes, reglas))
        propias = [r for a, rs in grupos if any(x != "*" and x in TOKEN_ROBOTS for x in a) for r in rs]
        if propias:
            return propias
        return [r for a, rs in grupos if "*" in a for r in rs]

    def permite(self, url: str) -> bool:
        partes = urlsplit(url)
        ruta = partes.path or "/"
        if partes.query:
            ruta += "?" + partes.query
        mejor = (-1, True)
        for permitir, patron in self.reglas:
            expr = re.escape(patron).replace(r"\*", ".*")
            if expr.endswith(r"\$"):
                expr = expr[:-2] + "$"
            if re.match(expr, ruta):
                clave = (len(patron), permitir)
                if clave > mejor:
                    mejor = clave
        return mejor[1]


# --------------------------------------------------------------------------
# Cliente HTTP respetuoso
# --------------------------------------------------------------------------

class Cliente:
    def __init__(self):
        self.sesion = requests.Session()
        self.sesion.headers["User-Agent"] = USER_AGENT
        self._ultima = 0.0
        self._robots: dict[str, Robots] = {}
        self.registro: list[dict] = []  # bitácora de solicitudes de la ejecución

    def _esperar(self, host: str):
        pausa = PAUSA_POR_HOST.get(host, PAUSA)
        falta = pausa - (time.monotonic() - self._ultima)
        if falta > 0:
            time.sleep(falta)
        self._ultima = time.monotonic()

    def _robots_de(self, url: str) -> Robots:
        partes = urlsplit(url)
        base = f"{partes.scheme}://{partes.netloc}"
        if base not in self._robots:
            texto = None
            try:
                self._esperar(partes.netloc)
                r = self.sesion.get(base + "/robots.txt", timeout=TIMEOUT)
                # Solo vale un robots.txt real: 200 y texto plano en el mismo host.
                if (
                    r.status_code == 200
                    and "text/plain" in r.headers.get("Content-Type", "")
                    and urlsplit(r.url).netloc == partes.netloc
                ):
                    texto = r.text
            except requests.RequestException:
                texto = None
            self._robots[base] = Robots(texto)
        return self._robots[base]

    def get(self, url: str, params=None) -> requests.Response:
        """GET que comprueba robots.txt también en cada redirección."""
        destino = requests.Request("GET", url, params=params).prepare().url
        for _ in range(6):
            if not self._robots_de(destino).permite(destino):
                raise ErrorRobots(f"robots.txt no permite leer {destino}", destino)
            self._esperar(urlsplit(destino).netloc)
            try:
                r = self.sesion.get(destino, timeout=TIMEOUT, allow_redirects=False)
            except requests.RequestException as e:
                self.registro.append({"url": destino, "estado": None})
                raise ErrorFuente(f"{type(e).__name__} al leer {url}") from e
            self.registro.append({"url": r.url, "estado": r.status_code})
            if not r.is_redirect:
                break
            destino = urljoin(destino, r.headers["Location"])
        if r.status_code != 200:
            raise ErrorFuente(f"HTTP {r.status_code} al leer {url}")
        return r


# --------------------------------------------------------------------------
# 1. DGA Noticias (API de WordPress; RSS como respaldo)
# --------------------------------------------------------------------------

def leer_wordpress(fuente: dict, cliente, estado: dict) -> dict:
    fid = fuente["id"]
    try:
        r = cliente.get(
            fuente["url"],
            params={"per_page": 20, "_fields": "id,date_gmt,link,title,excerpt"},
        )
        try:
            posts = r.json()
        except ValueError as e:
            raise ErrorFuente("la API no devolvió JSON válido") from e
        if not isinstance(posts, list):
            raise ErrorFuente("la API no devolvió una lista de publicaciones")
        return {"items": [_item_wp(fid, p) for p in posts]}
    except ErrorFuente as error_api:
        respaldo = fuente.get("url_respaldo")
        if not respaldo:
            raise
        try:
            return {"items": _leer_rss(fid, cliente.get(respaldo).content)}
        except ErrorFuente as error_rss:
            raise ErrorFuente(f"API: {error_api}; RSS: {error_rss}") from error_rss


def _item_wp(fid: str, p: dict) -> dict:
    fecha = None
    if p.get("date_gmt"):
        try:
            fecha = fecha_santiago(
                datetime.fromisoformat(p["date_gmt"]).replace(tzinfo=timezone.utc)
            )
        except ValueError:
            fecha = None
    return {
        "id": f"{fid}:{p.get('id')}",
        "fuente_id": fid,
        "clase": "noticia",
        "fecha": fecha,
        "titulo": limpiar((p.get("title") or {}).get("rendered")),
        "extracto": extracto((p.get("excerpt") or {}).get("rendered")),
        "url": p.get("link"),
        "documento": None,
        "identificador": None,
    }


def _leer_rss(fid: str, contenido: bytes) -> list[dict]:
    try:
        raiz = ET.fromstring(contenido)
    except ET.ParseError as e:
        raise ErrorFuente("el RSS no es XML válido") from e
    items = []
    for it in raiz.iter("item"):
        guid = (it.findtext("guid") or "").strip()
        enlace = (it.findtext("link") or "").strip() or None
        m = re.search(r"[?&]p=(\d+)", guid)
        clave = m.group(1) if m else (guid or enlace)
        if not clave:
            continue
        fecha = None
        try:
            fecha = fecha_santiago(parsedate_to_datetime(it.findtext("pubDate")))
        except (TypeError, ValueError):
            fecha = None
        items.append({
            "id": f"{fid}:{clave}",
            "fuente_id": fid,
            "clase": "noticia",
            "fecha": fecha,
            "titulo": limpiar(it.findtext("title")),
            "extracto": extracto(it.findtext("description")),
            "url": enlace,
            "documento": None,
            "identificador": None,
        })
    return items


# --------------------------------------------------------------------------
# 2. Diario Oficial: sumario de Normas Generales por fecha
# --------------------------------------------------------------------------

def leer_diario_oficial(fuente: dict, cliente, estado: dict) -> dict:
    fid = fuente["id"]
    terminos = [normalizar(t) for t in fuente.get("terminos") or TERMINOS_DO]
    dias = int(fuente.get("dias", 7))
    hoy = ahora().date()
    items, fallos = [], []
    conocidas: dict[date, int] = {}  # día -> número de edición
    pendientes = []  # días con más de una edición
    for n in range(dias):
        dia = hoy - timedelta(days=n)
        try:
            r = cliente.get(fuente["url"], params={"date": dia.strftime("%d-%m-%Y")})
            items += _actos_sumario(fid, r.text, r.url, dia, terminos)
            m = re.search(r"[?&]edition=(\d+)", r.url)
            if m:
                conocidas[dia] = int(m.group(1))
        except ErrorRobots as e:
            if "select_edition" in e.url:
                pendientes.append(dia)
            else:
                fallos.append(f"{dia.isoformat()}: {e}")
        except ErrorFuente as e:
            fallos.append(f"{dia.isoformat()}: {e}")
    if not conocidas and estado.get("diario_oficial"):
        previo = estado["diario_oficial"]
        conocidas[date.fromisoformat(previo["fecha"])] = previo["edicion"]
    for dia in sorted(pendientes):
        try:
            numero, actos = _varias_ediciones(fid, fuente["url"], cliente, dia, conocidas, terminos)
            conocidas[dia] = numero
            items += actos
        except ErrorFuente as e:
            fallos.append(f"{dia.isoformat()}: {e}")
    if conocidas:
        ultimo = max(conocidas)
        estado["diario_oficial"] = {"fecha": ultimo.isoformat(), "edicion": conocidas[ultimo]}
    resultado = {"items": items}
    if fallos:
        resultado["error"] = f"sin lectura en {len(fallos)} de {dias} días ({'; '.join(fallos)})"
    return resultado


def _varias_ediciones(fid, url, cliente, dia: date, conocidas, terminos):
    """Lee las ediciones de un día que tiene más de una (N, N-B, N-C...).

    El sitio muestra esos días un selector que robots.txt excluye. Se pide en
    cambio index.php con el número de edición, que sí está permitido. El número
    se estima desde un día cercano (una edición por día, salvo domingos) y solo
    se acepta si los PDF del sumario corresponden a esa fecha y edición.
    """
    if not conocidas:
        raise ErrorFuente("día con varias ediciones y sin número de edición de referencia")
    ancla = min(conocidas, key=lambda d: abs((d - dia).days))
    paso = 1 if dia > ancla else -1
    habiles = sum(
        1 for i in range(1, abs((dia - ancla).days) + 1)
        if (ancla + timedelta(days=i * paso)).weekday() != 6
    )
    estimada = conocidas[ancla] + paso * habiles

    def leer(edicion: str):
        r = cliente.get(url, params={"date": dia.strftime("%d-%m-%Y"), "edition": edicion})
        ruta = f"/publicaciones/{dia:%Y/%m/%d}/{edicion}/"
        return r if ruta in r.text else None

    for desvio in (0, -1, 1, -2, 2):
        numero = estimada + desvio
        r = leer(str(numero))
        if r is None:
            continue
        actos = _actos_sumario(fid, r.text, r.url, dia, terminos)
        for letra in "BCD":
            extra = leer(f"{numero}-{letra}")
            if extra is None:
                if letra == "B":
                    raise ErrorFuente(f"no se pudo leer la segunda edición ({numero}-B)")
                break
            actos += _actos_sumario(fid, extra.text, extra.url, dia, terminos)
        return numero, actos
    raise ErrorFuente("día con varias ediciones y no se pudo determinar su número")


def _actos_sumario(fid, pagina: str, url: str, dia: date, terminos) -> list[dict]:
    sopa = BeautifulSoup(pagina, "html.parser")
    if "No existen publicaciones" in sopa.get_text(" "):
        return []
    if sopa.find("td", class_="title1") is None and not sopa.select("tr.content"):
        raise ErrorFuente("el sumario no tiene la estructura esperada")
    actos = []
    contexto = {"title3": "", "title4": "", "title5": ""}
    for fila in sopa.find_all("tr"):
        celdas = fila.find_all("td")
        if not celdas:
            continue
        clases = celdas[0].get("class") or []
        nivel = next((c for c in clases if c in contexto), None)
        if nivel:
            contexto[nivel] = limpiar(celdas[0]) or ""
            if nivel == "title3":
                contexto["title4"] = contexto["title5"] = ""
            elif nivel == "title4":
                contexto["title5"] = ""
            continue
        if "content" not in (fila.get("class") or []):
            continue
        titulo = limpiar(celdas[0])
        enlace = fila.find("a", href=True)
        pdf = urljoin(url, enlace["href"]) if enlace else None
        cve = None
        if enlace:
            m = re.search(r"CVE-?\s*(\d+)", enlace.get_text(" "))
            cve = f"CVE-{m.group(1)}" if m else None
        donde = normalizar(" ".join([titulo or "", contexto["title4"], contexto["title5"]]))
        if not any(t in donde for t in terminos):
            continue
        clave = cve or hashlib.sha1(f"{dia}|{titulo}".encode()).hexdigest()[:16]
        actos.append({
            "id": f"{fid}:{clave}",
            "fuente_id": fid,
            "clase": "acto",
            "fecha": dia.isoformat(),
            "titulo": titulo,
            "extracto": None,  # el sumario no trae extracto
            "url": url,
            "documento": pdf,
            "identificador": cve,
        })
    return actos


# --------------------------------------------------------------------------
# 3. BCN / LeyChile: fecha de la última versión y norma que la modificó
# --------------------------------------------------------------------------

URL_LEYCHILE_JSON = "https://nuevo.leychile.cl/servicios/Navegar/get_norma_json"
URL_LEYCHILE_XML = "https://www.leychile.cl/Consulta/obtxml"
NS_LEYCHILE = "{http://www.leychile.cl/esquemas}"


def leer_leychile(fuente: dict, cliente, estado: dict) -> dict:
    fid = fuente["id"]
    id_norma = str(fuente.get("id_norma") or "")
    if not id_norma:
        consulta = parse_qs(urlsplit(fuente.get("url", "")).query)
        id_norma = (consulta.get("idNorma") or [""])[0]
    if not id_norma.isdigit():
        raise ErrorFuente("la fuente no indica un idNorma válido")
    try:
        datos = _norma_json(cliente, id_norma)
    except ErrorFuente as error_json:
        try:
            datos = _norma_xml(cliente, id_norma)
        except ErrorFuente as error_xml:
            raise ErrorFuente(f"JSON: {error_json}; XML: {error_xml}") from error_xml
    version = datos["version"]
    url = f"https://www.bcn.cl/leychile/navegar?idNorma={id_norma}"
    if version:
        url += f"&idVersion={version}"
    return {"items": [{
        "id": f"{fid}:{id_norma}:{version or 'sin-fecha'}",
        "fuente_id": fid,
        "clase": "modificacion",
        "fecha": version,
        "titulo": datos["titulo"],
        # Notas marginales de LeyChile para esa versión, textuales
        # (por ejemplo "Ley 21841 Art. 2 D.O. 09.10.2026").
        "extracto": datos["modificada_por"],
        "url": url,
        "documento": None,
        "identificador": f"idNorma {id_norma}",
    }]}


def _norma_json(cliente, id_norma: str) -> dict:
    r = cliente.get(URL_LEYCHILE_JSON, params={"idNorma": id_norma, "tipoVersion": "Vigente"})
    try:
        d = r.json()
        meta = d["metadatos"]
    except (ValueError, KeyError, TypeError) as e:
        raise ErrorFuente("el servicio JSON no devolvió la norma") from e
    version = None
    for v in meta.get("vigencias") or []:
        if str(v.get("tipo_version")) == "2" or v.get("tipo_version_s") == "Última Versión":
            version = v.get("desde") or None
            break
    notas = None
    if version:
        notas = _notas_de_version(json.dumps(d.get("html") or [], ensure_ascii=False), version)
    return {"titulo": limpiar(meta.get("titulo_norma")), "version": version, "modificada_por": notas}


def _notas_de_version(html_norma: str, version: str) -> str | None:
    """Notas marginales cuya fecha de D.O. coincide con la fecha de versión."""
    marca = "D.O. " + datetime.strptime(version, "%Y-%m-%d").strftime("%d.%m.%Y")
    vistas: list[str] = []
    for m in re.finditer(r'<span class=\\"n\\"[^>]*>(.*?)</span>', html_norma):
        nota = limpiar(m.group(1).replace('\\"', '"'))
        if nota and marca in nota and nota not in vistas:
            vistas.append(nota)
    return extracto("; ".join(vistas)) if vistas else None


def _norma_xml(cliente, id_norma: str) -> dict:
    r = cliente.get(URL_LEYCHILE_XML, params={"opt": "7", "idNorma": id_norma})
    try:
        raiz = ET.fromstring(r.content)
    except ET.ParseError as e:
        raise ErrorFuente("el servicio XML no devolvió XML válido") from e
    if raiz.tag != NS_LEYCHILE + "Norma":
        raise ErrorFuente("el servicio XML no devolvió una norma")
    titulo = raiz.findtext(f"{NS_LEYCHILE}Metadatos/{NS_LEYCHILE}TituloNorma")
    # El XML no informa qué norma modificó el texto: ese dato queda en null.
    return {"titulo": limpiar(titulo), "version": raiz.get("fechaVersion") or None, "modificada_por": None}


# --------------------------------------------------------------------------
# 4. Páginas DGA sin RSS: vigilancia de cambios
# --------------------------------------------------------------------------

def leer_vigilancia(fuente: dict, cliente, estado: dict) -> dict:
    fid = fuente["id"]
    r = cliente.get(fuente["url"])
    sopa = BeautifulSoup(r.text, "html.parser")
    cuerpo = sopa.select_one(".entry-content") or sopa.find("article") or sopa.find("main")
    texto = limpiar(cuerpo) if cuerpo else None
    if not texto or len(texto) < 50:
        destino = f" (redirige a {r.url})" if r.url != fuente["url"] else ""
        raise ErrorFuente(f"la página no trae contenido principal legible{destino}")
    enlaces: dict[str, str | None] = {}
    for a in cuerpo.find_all("a", href=True):
        destino = urljoin(r.url, a["href"])
        if EXT_DOCUMENTO.search(destino) and destino not in enlaces:
            enlaces[destino] = limpiar(a)
    # Botones del portal que aparecen y desaparecen sin que cambie el contenido.
    sin_botones = re.sub(r"\s+", " ", texto.replace("Descargar todos los archivos (.zip)", " ")).strip()
    huella = hashlib.sha256(sin_botones.encode("utf-8")).hexdigest()

    paginas = estado.setdefault("paginas", {})
    previo = paginas.get(fid)
    cambio = None
    if previo is not None:
        nuevos = [{"texto": t, "url": u} for u, t in enlaces.items() if u not in set(previo.get("enlaces", []))]
        if nuevos or previo.get("hash") != huella:
            cambio = {
                "fuente_id": fid,
                "url": fuente["url"],
                "detectado": ahora().date().isoformat(),
                "enlaces_nuevos": nuevos,
            }
    # La primera lectura solo fija la línea base: no se informa como cambio.
    paginas[fid] = {"hash": huella, "enlaces": list(enlaces), "revisado": ahora().date().isoformat()}
    return {"items": [], "cambio": cambio}


# --------------------------------------------------------------------------
# Orquestación
# --------------------------------------------------------------------------

LECTORES = {
    "wordpress": leer_wordpress,
    "diario_oficial": leer_diario_oficial,
    "leychile": leer_leychile,
    "vigilancia": leer_vigilancia,
}


def metodo_de(fuente: dict) -> str | None:
    """Método declarado en fuentes.json o, si falta, deducido de la URL."""
    if fuente.get("metodo") in LECTORES:
        return fuente["metodo"]
    url = fuente.get("url") or ""
    host = urlsplit(url).netloc
    if "diariooficial" in host:
        return "diario_oficial"
    if "leychile" in host or "bcn.cl" in host:
        return "leychile"
    if "wp-json" in url or url.rstrip("/").endswith("/feed"):
        return "wordpress"
    if host:
        return "vigilancia"
    return None


def cargar_fuentes(ruta: str) -> list[dict]:
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    lista = datos.get("fuentes", []) if isinstance(datos, dict) else datos
    # Solo fuentes oficiales: prensa, estudios y otros terceros no se leen.
    # Las oficiales con metodo "manual" quedan registradas, pero no se automatizan.
    return [
        x for x in lista
        if isinstance(x, dict) and x.get("tipo") == "oficial" and x.get("id")
        and x.get("metodo") != "manual"
    ]


def cargar_estado(ruta: str) -> dict:
    try:
        with open(ruta, encoding="utf-8") as f:
            estado = json.load(f)
    except FileNotFoundError:
        estado = {}
    estado.setdefault("vistos", {})
    estado.setdefault("paginas", {})
    estado.setdefault("cambios", [])
    return estado


def guardar(ruta: str, datos: dict):
    temporal = ruta + ".tmp"
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(temporal, ruta)


def recolectar(fuentes: list[dict], estado: dict, cliente) -> dict:
    """Lee todas las fuentes y devuelve el contenido de novedades.json."""
    momento = ahora()
    hoy = momento.date().isoformat()
    resumen, items = [], []
    for fuente in fuentes:
        fid = fuente["id"]
        lector = LECTORES.get(metodo_de(fuente) or "")
        try:
            if lector is None:
                raise ErrorFuente("no hay un método de lectura para esta fuente")
            resultado = lector(fuente, cliente, estado)
        except ErrorFuente as e:
            resumen.append({"id": fid, "ok": False, "items": 0, "error": str(e)})
            continue
        except Exception as e:  # una fuente rota no detiene a las demás
            resumen.append({"id": fid, "ok": False, "items": 0, "error": f"{type(e).__name__}: {e}"})
            continue
        propios = resultado.get("items", [])
        error = resultado.get("error")
        resumen.append({"id": fid, "ok": error is None, "items": len(propios), "error": error})
        items += propios
        if resultado.get("cambio"):
            estado["cambios"].append(resultado["cambio"])

    vistos = estado["vistos"]
    for it in items:
        it["nuevo"] = it["id"] not in vistos
    for it in items:
        vistos.setdefault(it["id"], hoy)

    items.sort(key=lambda it: it["id"])
    items.sort(key=lambda it: it["fecha"] or "", reverse=True)

    limite = (momento.date() - timedelta(days=DIAS_CAMBIOS)).isoformat()
    estado["cambios"] = [c for c in estado["cambios"] if c["detectado"] >= limite]
    cambios = sorted(estado["cambios"], key=lambda c: c["detectado"], reverse=True)

    return {
        "generado": momento.isoformat(),
        "fuentes": resumen,
        "items": items[:MAX_ITEMS],
        "cambios": cambios,
    }


def main(argv=None) -> int:
    aqui = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--fuentes", default=os.path.join(aqui, "fuentes.json"))
    p.add_argument("--salida", default=os.path.join(aqui, "novedades.json"))
    p.add_argument("--estado", default=os.path.join(aqui, "estado.json"))
    args = p.parse_args(argv)

    fuentes = cargar_fuentes(args.fuentes)
    estado = cargar_estado(args.estado)
    salida = recolectar(fuentes, estado, Cliente())
    guardar(args.salida, salida)
    guardar(args.estado, estado)

    for f in salida["fuentes"]:
        marca = "ok   " if f["ok"] else "FALLA"
        print(f"{marca} {f['id']}: {f['items']} items" + (f" | {f['error']}" if f["error"] else ""))
    nuevos = sum(1 for it in salida["items"] if it["nuevo"])
    print(f"{len(salida['items'])} items ({nuevos} nuevos), {len(salida['cambios'])} cambios -> {args.salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
