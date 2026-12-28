import base64
import binascii
import difflib
import html
import json
import os
import re
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import requests

# ================= CONFIGURACIÓN =================
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

# Cada consulta usa operadores de Google News:
#   "frase exacta", OR, -exclusión, when:Nd (antigüedad máxima)
# "filtro": palabras (sin tildes, minúsculas) de las cuales al menos una debe
# aparecer en el título o la fuente; None = sin filtro.
CONSULTAS = [
    {
        "nombre": "Gobierno Regional de Los Lagos",
        "q": '("Gobierno Regional de Los Lagos" OR "Gobierno Regional Los Lagos" '
             'OR "GORE Los Lagos" OR "GORE de Los Lagos") when:2d',
        "bing": '("Gobierno Regional de Los Lagos" OR "GORE Los Lagos")',
        "filtro": None,
    },
    {
        "nombre": "Consejo Regional (CORE)",
        "q": '("Consejo Regional de Los Lagos" OR "CORE Los Lagos" '
             'OR "consejeros regionales" "Los Lagos" OR "consejero regional" "Los Lagos") when:2d',
        "bing": '("Consejo Regional de Los Lagos" OR "consejeros regionales" "Los Lagos")',
        "filtro": None,
    },
    {
        "nombre": "Gobernador Regional",
        "q": '"gobernador regional" "Los Lagos" when:2d',
        "bing": '"gobernador regional" "Los Lagos"',
        "filtro": None,
    },
    {
        "nombre": "Inversión regional (FNDR)",
        "q": '("FNDR" OR "Fondo Nacional de Desarrollo Regional" OR "6% FNDR" '
             'OR "Fondo Comunidad" OR "Circular 33" OR "Anteproyecto Regional de Inversiones") '
             '"Los Lagos" when:3d',
        "bing": '("FNDR" OR "Fondo Nacional de Desarrollo Regional" OR "Fondo Comunidad") "Los Lagos"',
        "filtro": None,
    },
    {
        "nombre": "Inversión pública y Subdere",
        "q": '("inversión pública" OR "Subdere" OR "Dipres") "Los Lagos" when:3d',
        # Consulta amplia: exigir que el titular sea de la región.
        "filtro": "REGION",
    },
]

# Palabras (sin tildes, minúsculas) que ubican una noticia en la región.
# Bing ignora las comillas y trae notas de otros gobiernos regionales (p. ej.
# Santiago), así que TODO resultado de Bing debe mencionar alguna de estas.
FILTRO_REGION = [
    "los lagos", "chiloe", "llanquihue", "palena", "rahue", "achao",
    "entre lagos", "contao", "alejandro santana", "gobernador santana",
    "puerto montt", "calbuco", "cochamo", "fresia", "frutillar", "los muermos",
    "maullin", "puerto varas", "castro", "ancud", "chonchi",
    "curaco de velez", "dalcahue", "puqueldon", "queilen", "quellon", "quemchi",
    "quinchao", "osorno", "puerto octay", "purranque", "puyehue",
    "san juan de la costa", "chaiten", "futaleufu", "hualaihue",
]

# Si el titular o el medio nombran otra región (o su gobernador) y ningún lugar
# de FILTRO_REGION, la nota se descarta, venga de Google, Bing o un feed directo.
# Google busca "Los Lagos" en toda la página, no solo en el titular.
OTRAS_REGIONES = [
    "arica", "parinacota", "tarapaca", "iquique", "antofagasta", "calama",
    "atacama", "copiapo", "coquimbo", "la serena", "valparaiso", "vina del mar",
    "region metropolitana", "la rm", "gore metropolitano", "gore de santiago",
    "gore santiago", "gobernador de santiago", "o higgins", "rancagua",
    "maule", "talca", "nuble", "biobio", "bio bio", "concepcion",
    "araucania", "temuco", "los rios", "valdivia", "lanco", "panguipulli",
    "aysen", "coyhaique", "magallanes", "punta arenas",
    "orrego", "mundaca", "giacaman", "saffirio", "cuvertino", "crisostomo",
    "jorge flies", "marcelo santana", "alvarez salamanca",
]

# Comunas de otras regiones: muchos titulares nombran la comuna y no la región
# ("Alto Hospicio: proponen multas..."). Se omiten a propósito las que también son
# palabras, apellidos o calles comunes (Navidad, Corral, Victoria, Chillán, etc.).
COMUNAS_OTRAS_REGIONES = [
    # Norte
    "alto hospicio", "pozo almonte", "huara", "putre",
    "tocopilla", "mejillones", "taltal", "san pedro de atacama", "sierra gorda",
    "vallenar", "chanaral", "tierra amarilla", "huasco",
    "diego de almagro", "illapel", "los vilos", "andacollo",
    "monte patria", "combarbala",
    # Centro
    "quilpue", "villa alemana", "quillota", "la calera", "limache", "olmue",
    "concon", "puchuncavi", "san felipe", "la ligua",
    "petorca", "isla de pascua", "rapa nui", "puente alto", "la pintana",
    "pudahuel", "quilicura", "penalolen", "lo barnechea", "huechuraba",
    "melipilla", "talagante", "machali", "rengo", "pichilemu",
    "san vicente de tagua tagua", "curico", "cauquenes",
    "parral",
    # Sur
    "quirihue", "coihueco", "chillan viejo", "talcahuano",
    "hualpen", "chiguayante", "curanilahue", "lebu",
    "tirua", "mulchen", "angol", "collipulli",
    "villarrica", "pucon", "padre las casas", "nueva imperial",
    "loncoche", "pitrufquen", "curacautin", "lonquimay", "carahue",
    "rio bueno", "paillaco", "futrono", "lago ranco", "mafil", "mariquina",
    # Austral
    "puerto aysen", "chile chico", "puerto natales",
    "tierra del fuego", "cabo de hornos",
]
# Medios locales de otras regiones cuyo nombre no delata la región.
MEDIOS_OTRAS_REGIONES = [
    "radio paulina", "el longino", "edicion cero", "el morrocotudo",
    "el nortero", "el observatodo", "el ovallino", "el rancaguino",
    "el tipografo", "el amaule", "la discusion", "tiempo21",
    "el divisadero", "la prensa austral", "el pinguino",
]

# RSS directos de medios regionales (verificados). Son feeds generales, por eso
# se filtran por palabras clave (sin tildes, minúsculas) en título y resumen.
# Para agregar otro medio basta una línea nueva en esta lista.
FEEDS_DIRECTOS = [
    {"fuente": "El Insular", "url": "https://elinsular.cl/feed/"},
    {"fuente": "Soy de Osorno", "url": "https://soydeosorno.cl/feed/"},
]
FILTRO_DIRECTOS = [
    "gobierno regional", "gore", "consejo regional", "consejero regional",
    "consejeros regionales", "gobernador regional", "gobernadora regional",
    "fndr", "fondo nacional de desarrollo regional", "fondo comunidad",
    "circular 33", "subdere", "inversion publica", "inversion regional",
]
NOMBRE_DIRECTOS = "Medios regionales"

ARCHIVO_HISTORIAL = "historial.txt"
DIAS_HISTORIAL = 90          # entradas más antiguas se podan
MAX_ANTIGUEDAD_DIAS = 3      # ignora noticias más viejas que esto
MAX_POR_MENSAJE = 8          # noticias por mensaje (el resto sale en la próxima ejecución)
UMBRAL_SIMILITUD = 0.82      # títulos parecidos se consideran la misma noticia
PAUSA_ENTRE_CONSULTAS = 1.5  # segundos
TZ = ZoneInfo("America/Santiago")
LIMITE_TELEGRAM = 4096
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"
}
# =================================================


# ---------- Utilidades ----------
def normalizar(texto):
    """Minúsculas, sin tildes ni signos, para comparar títulos."""
    texto = unicodedata.normalize("NFKD", texto.lower())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]+", " ", texto).strip()


def separar_titulo_fuente(titulo):
    """Google News entrega 'Titular - Medio'. Devuelve (titular, medio)."""
    if " - " in titulo:
        t, m = titulo.rsplit(" - ", 1)
        return t.strip(), m.strip()
    return titulo.strip(), ""


def clave_titulo(titulo):
    return "t:" + normalizar(separar_titulo_fuente(titulo)[0])[:120]


# ---------- Historial ----------
def cargar_historial():
    """Devuelve {clave: fecha_iso}. Acepta el formato antiguo (solo la clave)."""
    historial = {}
    if not os.path.exists(ARCHIVO_HISTORIAL):
        return historial
    hoy = datetime.now(timezone.utc).date().isoformat()
    with open(ARCHIVO_HISTORIAL, "r", encoding="utf-8") as f:
        for linea in f:
            linea = linea.rstrip("\n")
            if not linea.strip():
                continue
            clave, _, fecha = linea.partition("\t")
            historial[clave.strip()] = fecha.strip() or hoy
    return historial


def guardar_historial(historial):
    """Reescribe el historial podando entradas de más de DIAS_HISTORIAL días."""
    limite = (datetime.now(timezone.utc) - timedelta(days=DIAS_HISTORIAL)).date().isoformat()
    with open(ARCHIVO_HISTORIAL, "w", encoding="utf-8") as f:
        for clave, fecha in historial.items():
            if fecha >= limite:
                f.write(f"{clave}\t{fecha}\n")


# ---------- Telegram ----------
def enviar_telegram(mensaje):
    """Envía un mensaje HTML a Telegram. Reintenta una vez ante 429."""
    if not TELEGRAM_TOKEN or not CHAT_ID:
        print("[ERROR] Credenciales de Telegram no configuradas.")
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": CHAT_ID,
        "text": mensaje,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    for intento in range(2):
        try:
            r = requests.post(url, json=payload, timeout=15)
        except requests.RequestException as e:
            print(f"[ERROR] Conexión con Telegram: {e}")
            return False
        if r.status_code == 200:
            return True
        if r.status_code == 429 and intento == 0:
            espera = r.json().get("parameters", {}).get("retry_after", 5)
            time.sleep(min(espera, 30))
            continue
        print(f"[ERROR Telegram] Código: {r.status_code} - Respuesta: {r.text}")
        return False
    return False


def formatear_item(n):
    titulo = html.escape(n["titulo"])
    meta = " · ".join(p for p in (n["fuente"], n["fecha_txt"]) if p)
    meta = f" <i>({html.escape(meta)})</i>" if meta else ""
    enlace = html.escape(n["enlace"], quote=True)
    return f'🔹 {titulo}{meta}\n🔗 <a href="{enlace}">Leer nota</a>\n\n'


def armar_mensajes(nombre, noticias):
    """Agrupa noticias en mensajes que respetan el límite de Telegram.
    Devuelve [(texto, [noticias_incluidas])]."""
    cabecera = f"🏛️ <b>NOVEDADES: {html.escape(nombre.upper())}</b>\n\n"
    mensajes, texto, incluidas = [], cabecera, []
    for n in noticias:
        item = formatear_item(n)
        if incluidas and len(texto) + len(item) > LIMITE_TELEGRAM:
            mensajes.append((texto, incluidas))
            texto, incluidas = cabecera, []
        texto += item
        incluidas.append(n)
    if incluidas:
        mensajes.append((texto, incluidas))
    return mensajes


# ---------- Búsqueda ----------
def _texto(item, etiqueta):
    el = item.find(etiqueta)
    return el.text.strip() if el is not None and el.text else ""


def _fuente_namespaced(item):
    """Bing usa <News:Source>; busca cualquier etiqueta que termine en 'Source'."""
    for el in item:
        if el.tag.lower().endswith("source") and el.text:
            return el.text.strip()
    return ""


def url_real(enlace):
    """Los enlaces de Bing News pasan por apiclick.aspx; extrae la URL original."""
    if "bing.com/news/apiclick" in enlace:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(enlace).query)
        if q.get("url"):
            return q["url"][0]
    return enlace


def dominio(enlace):
    d = urllib.parse.urlparse(enlace).netloc.lower()
    return d[4:] if d.startswith("www.") else d


def parsear_feed(contenido):
    """Convierte el RSS en una lista de dicts, ordenada de más reciente a más antigua."""
    raiz = ET.fromstring(contenido)
    noticias = []
    for item in raiz.findall(".//item"):
        titulo_completo = _texto(item, "title") or "Sin título"
        enlace = url_real(_texto(item, "link"))
        guid = _texto(item, "guid") or enlace
        if "bing.com/news" in _texto(item, "link"):
            guid = enlace  # estable aunque cambie el redirector de Bing
        titular, fuente = separar_titulo_fuente(titulo_completo)
        fuente = _texto(item, "source") or _fuente_namespaced(item) or fuente
        if not fuente or fuente.lower() == "chile":  # Bing a veces entrega solo el país
            fuente = dominio(enlace)
        descripcion = re.sub(r"<[^>]+>", " ", html.unescape(_texto(item, "description")))
        try:
            fecha = parsedate_to_datetime(_texto(item, "pubDate"))
            if fecha.tzinfo is None:
                fecha = fecha.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            fecha = None
        noticias.append({
            "titulo": titular,
            "titulo_completo": titulo_completo,
            "bing": "bing.com/news" in _texto(item, "link"),
            "fuente": fuente,
            "descripcion": descripcion[:400],
            "enlace": enlace,
            "guid": guid,
            "fecha": fecha,
            "fecha_txt": fecha.astimezone(TZ).strftime("%d/%m %H:%M") if fecha else "",
        })
    noticias.sort(key=lambda n: n["fecha"] or datetime.min.replace(tzinfo=timezone.utc),
                  reverse=True)
    return noticias


def url_google(consulta):
    q = urllib.parse.quote(consulta)
    return f"https://news.google.com/rss/search?q={q}&hl=es-419&gl=CL&ceid=CL:es-419"


def url_bing(consulta):
    q = urllib.parse.quote_plus(consulta)
    return f"https://www.bing.com/news/search?q={q}&format=rss&cc=CL&setlang=es"


# ---------- Enlaces reales de Google News ----------
# Los <link> de Google News apuntan a news.google.com/rss/articles/CBMi...
# Al abrirlos desde Telegram, Google suele responder "We're sorry... automated
# queries". Por eso, antes de enviar, se resuelve la URL original del medio.
# Si la resolución falla, se envía el enlace de Google como antes.
_RE_ID_GOOGLE = re.compile(r"news\.google\.com/(?:rss/)?articles/([A-Za-z0-9_\-]+)")
_URL_BATCH = "https://news.google.com/_/DotsSplashUi/data/batchexecute"


def _id_google(enlace):
    m = _RE_ID_GOOGLE.search(enlace or "")
    return m.group(1) if m else None


def _decodificar_base64(id_art):
    """Formato antiguo: la URL viene dentro del ID en base64."""
    try:
        crudo = base64.urlsafe_b64decode(id_art + "=" * (-len(id_art) % 4))
    except (ValueError, binascii.Error):
        return None
    m = re.search(rb"https?://[\x21-\x7e]+", crudo)
    if not m or b"AU_yqL" in crudo[:12]:
        return None
    return m.group(0).decode("ascii", "ignore")


def _decodificar_batchexecute(id_art):
    """Formato actual: pide firma y timestamp a la página del artículo y luego
    la URL al endpoint interno batchexecute."""
    r = requests.get(f"https://news.google.com/rss/articles/{id_art}",
                     headers=HEADERS, timeout=10)
    if r.status_code != 200:
        return None
    sg = re.search(r'data-n-a-sg="([^"]+)"', r.text)
    ts = re.search(r'data-n-a-ts="([^"]+)"', r.text)
    if not sg or not ts:
        return None
    interno = (
        '["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,'
        'null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],'
        f'"{id_art}",{ts.group(1)},"{sg.group(1)}"]'
    )
    payload = "f.req=" + urllib.parse.quote(json.dumps([[["Fbv4je", interno]]]))
    r = requests.post(
        _URL_BATCH, data=payload, timeout=10,
        headers={**HEADERS,
                 "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
    )
    if r.status_code != 200:
        return None
    for bloque in r.text.split("\n\n")[1:]:
        try:
            datos = json.loads(bloque)
            url = json.loads(datos[0][2])[1]
        except (ValueError, TypeError, IndexError, KeyError):
            continue
        if isinstance(url, str) and url.startswith("http"):
            return url
    return None


def resolver_enlace(enlace):
    """Devuelve la URL del medio para un enlace de Google News; si no se puede,
    devuelve el enlace original."""
    id_art = _id_google(enlace)
    if not id_art:
        return enlace
    try:
        return (_decodificar_base64(id_art)
                or _decodificar_batchexecute(id_art)
                or enlace)
    except (requests.RequestException, ValueError) as e:
        print(f"[AVISO] No se pudo resolver enlace de Google News: {e}")
        return enlace


def descargar_feed(url):
    for intento in range(3):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code == 200:
                return r.content
            print(f"[AVISO] HTTP {r.status_code} (intento {intento + 1}/3)")
        except requests.RequestException as e:
            print(f"[AVISO] {e} (intento {intento + 1}/3)")
        time.sleep(2 * (intento + 1))
    return None


def _contiene(texto, palabras):
    """True si alguna palabra o frase aparece completa ("maule" no es "maullin")."""
    return any(re.search(rf"\b{re.escape(p)}\b", texto) for p in palabras)


def es_de_otra_region(noticia):
    titulo, fuente = normalizar(noticia["titulo"]), normalizar(noticia["fuente"])
    # Radio Bío Bío es un medio nacional, no una señal de la Región del Biobío.
    fuente = re.sub(r"\bradio bio ?bio\b", "", fuente)
    cabecera = f"{titulo} {fuente}"
    if _contiene(cabecera, FILTRO_REGION):
        return False
    return (_contiene(cabecera, OTRAS_REGIONES)
            or _contiene(titulo, COMUNAS_OTRAS_REGIONES)
            or _contiene(fuente, MEDIOS_OTRAS_REGIONES))


def pasa_filtro(noticia, filtro):
    if not filtro:
        return True
    if filtro == "REGION":
        filtro = FILTRO_REGION
    texto = normalizar(noticia["titulo"] + " " + noticia["fuente"] + " "
                       + noticia.get("descripcion", ""))
    return any(p in texto for p in filtro)


def seleccionar_nuevas(noticias, historial, filtro, titulos_vistos):
    """Filtra por antigüedad, relevancia, historial y duplicados entre medios.
    titulos_vistos: lista de títulos normalizados ya aceptados en esta ejecución."""
    limite = datetime.now(timezone.utc) - timedelta(days=MAX_ANTIGUEDAD_DIAS)
    nuevas = []
    for n in noticias:
        if n["fecha"] and n["fecha"] < limite:
            continue
        if n["guid"] in historial or clave_titulo(n["titulo_completo"]) in historial:
            continue
        if not pasa_filtro(n, filtro):
            continue
        if es_de_otra_region(n):
            continue
        if n.get("bing") and not pasa_filtro(n, FILTRO_REGION):
            continue
        norm = normalizar(n["titulo"])
        if any(difflib.SequenceMatcher(None, norm, v).ratio() >= UMBRAL_SIMILITUD
               for v in titulos_vistos):
            continue
        titulos_vistos.append(norm)
        nuevas.append(n)
    return nuevas


def obtener_noticias(urls):
    """Descarga y une varios feeds; ignora los que fallan. Devuelve lista ordenada."""
    todas = []
    for url in urls:
        contenido = descargar_feed(url)
        if contenido is None:
            print(f"[ERROR] Sin respuesta de: {url[:80]}")
            continue
        try:
            todas.extend(parsear_feed(contenido))
        except ET.ParseError as e:
            print(f"[ERROR] Feed inválido ({url[:80]}): {e}")
    todas.sort(key=lambda n: n["fecha"] or datetime.min.replace(tzinfo=timezone.utc),
               reverse=True)
    return todas


def grupos_de_busqueda():
    """[(nombre, [urls], filtro)] a partir de la configuración."""
    grupos = []
    for cfg in CONSULTAS:
        urls = [url_google(cfg["q"])]
        if cfg.get("bing"):
            urls.append(url_bing(cfg["bing"]))
        grupos.append((cfg["nombre"], urls, cfg["filtro"]))
    if FEEDS_DIRECTOS:
        grupos.append((NOMBRE_DIRECTOS, [f["url"] for f in FEEDS_DIRECTOS], FILTRO_DIRECTOS))
    return grupos


def main():
    print("Iniciando revisión de noticias regionales...")
    historial = cargar_historial()
    hoy = datetime.now(timezone.utc).date().isoformat()
    titulos_vistos = []
    enviadas = 0

    for i, (nombre, urls, filtro) in enumerate(grupos_de_busqueda()):
        if i:
            time.sleep(PAUSA_ENTRE_CONSULTAS)
        print(f"Consultando: {nombre}")
        noticias = obtener_noticias(urls)
        nuevas = seleccionar_nuevas(noticias, historial, filtro, titulos_vistos)
        if not nuevas:
            print(f"Sin novedades nuevas para: {nombre}")
            continue

        # Lo que excede el máximo no se marca: saldrá en la próxima ejecución.
        a_enviar = nuevas[:MAX_POR_MENSAJE]
        for n in a_enviar:
            if _id_google(n["enlace"]):
                n["enlace"] = resolver_enlace(n["enlace"])
                time.sleep(0.5)
        for texto, incluidas in armar_mensajes(nombre, a_enviar):
            if enviar_telegram(texto):
                for n in incluidas:
                    historial[n["guid"]] = hoy
                    historial[clave_titulo(n["titulo_completo"])] = hoy
                enviadas += len(incluidas)
                print(f"Enviadas {len(incluidas)} noticias de: {nombre}")
            # Si falla el envío, no se guardan: se reintentan en la próxima ejecución.

    guardar_historial(historial)
    print(f"Listo. Noticias enviadas: {enviadas}. Historial: {len(historial)} entradas.")


if __name__ == "__main__":
    main()
