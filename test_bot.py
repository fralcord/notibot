import base64
import json
import unittest
import urllib.parse
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime

import bot


def feed(items):
    xs = ""
    for t, link, guid, dt, src in items:
        xs += (f"<item><title>{t}</title><link>{link}</link><guid>{guid}</guid>"
               f"<pubDate>{format_datetime(dt)}</pubDate><source>{src}</source></item>")
    return f"<rss><channel>{xs}</channel></rss>".encode()


AHORA = datetime.now(timezone.utc)


class TestBot(unittest.TestCase):
    def test_parseo_orden_y_fuente(self):
        c = feed([("Viejo - Diario A", "l1", "g1", AHORA - timedelta(hours=5), "Diario A"),
                  ("Nuevo - Diario B", "l2", "g2", AHORA - timedelta(hours=1), "Diario B")])
        n = bot.parsear_feed(c)
        self.assertEqual([x["guid"] for x in n], ["g2", "g1"])
        self.assertEqual(n[0]["titulo"], "Nuevo")
        self.assertEqual(n[0]["fuente"], "Diario B")

    def test_dedupe_historial_y_similares(self):
        c = feed([("GORE aprueba proyecto de agua rural - A", "l1", "g1", AHORA, "A"),
                  ("GORE aprueba proyecto de agua rural. - B", "l2", "g2", AHORA, "B"),
                  ("Otra noticia distinta del CORE - C", "l3", "g3", AHORA, "C")])
        n = bot.parsear_feed(c)
        nuevas = bot.seleccionar_nuevas(n, {"g3": "2026-11-01"}, None, [])
        self.assertEqual(len(nuevas), 1)  # g2 es duplicado de g1; g3 ya enviada

    def test_antiguedad(self):
        c = feed([("Muy vieja - A", "l1", "g1", AHORA - timedelta(days=10), "A")])
        self.assertEqual(bot.seleccionar_nuevas(bot.parsear_feed(c), {}, None, []), [])

    def test_filtro(self):
        c = feed([("Dipres recorta presupuesto - A", "l1", "g1", AHORA, "A"),
                  ("Osorno recibe inversión - B", "l2", "g2", AHORA, "B")])
        n = bot.seleccionar_nuevas(bot.parsear_feed(c), {}, ["osorno"], [])
        self.assertEqual([x["guid"] for x in n], ["g2"])

    def test_html_escapado_y_limite(self):
        n = [{"titulo": "A_*[x] <b>&", "fuente": "M", "fecha_txt": "01/01 10:00",
              "enlace": "https://x.cl/?a=1&b=2"}] * 60
        msgs = bot.armar_mensajes("Prueba", n)
        self.assertGreater(len(msgs), 1)
        for texto, inc in msgs:
            self.assertLessEqual(len(texto), bot.LIMITE_TELEGRAM)
            self.assertIn("&lt;b&gt;&amp;", texto)

    def test_historial_poda_y_formato_antiguo(self):
        import os, tempfile
        d = tempfile.mkdtemp(); bot.ARCHIVO_HISTORIAL = os.path.join(d, "h.txt")
        open(bot.ARCHIVO_HISTORIAL, "w").write("guid_viejo_formato\nx\t2000-01-01\n")
        h = bot.cargar_historial()
        self.assertIn("guid_viejo_formato", h)
        bot.guardar_historial(h)
        h2 = bot.cargar_historial()
        self.assertIn("guid_viejo_formato", h2)
        self.assertNotIn("x", h2)  # podado por antigüedad


class TestFuentesNuevas(unittest.TestCase):
    def test_bing_url_real_fuente_y_pais(self):
        xml = (b'<rss xmlns:News="https://www.bing.com/news/search"><channel>'
               b'<item><title>GORE Los Lagos aprueba fondos</title>'
               b'<link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2fwww.biobiochile.cl%2fnoticias%2fa&amp;c=1</link>'
               b'<pubDate>Sun, 29 Nov 2026 10:00:00 GMT</pubDate><News:Source>Chile</News:Source></item>'
               b'<item><title>Otra</title><link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2felinsular.cl%2fb</link>'
               b'<pubDate>Sun, 29 Nov 2026 09:00:00 GMT</pubDate><News:Source>Periodico El Insular</News:Source></item>'
               b'</channel></rss>')
        n = bot.parsear_feed(xml)
        self.assertEqual(n[0]["enlace"], "https://www.biobiochile.cl/noticias/a")
        self.assertEqual(n[0]["fuente"], "biobiochile.cl")  # "Chile" se reemplaza por dominio
        self.assertEqual(n[1]["fuente"], "Periodico El Insular")

    def test_feed_directo_filtra_por_descripcion(self):
        f = format_datetime(AHORA).encode()
        xml = (b'<rss><channel>'
               b'<item><title>Obras en la costanera</title><link>l1</link><guid>g1</guid>'
               b'<pubDate>' + f + b'</pubDate>'
               b'<description>&lt;p&gt;Financiadas por el Gobierno Regional con recursos FNDR&lt;/p&gt;</description></item>'
               b'<item><title>Partido de f\xc3\xbatbol</title><link>l2</link><guid>g2</guid>'
               b'<pubDate>' + f + b'</pubDate><description>Resultado</description></item>'
               b'</channel></rss>')
        n = bot.seleccionar_nuevas(bot.parsear_feed(xml), {}, bot.FILTRO_DIRECTOS, [])
        self.assertEqual([x["guid"] for x in n], ["g1"])

    def test_bing_fuera_de_region_se_descarta(self):
        f = format_datetime(AHORA).encode()
        xml = (b'<rss><channel>'
               b'<item><title>Orrego solicita alerta sanitaria tras vertimiento de Los Bronces</title>'
               b'<link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fwww.pauta.cl%2fa</link>'
               b'<pubDate>' + f + b'</pubDate><description>El gobernador regional de Santiago pide medidas</description></item>'
               b'<item><title>Inician obras en Frutillar</title>'
               b'<link>http://www.bing.com/news/apiclick.aspx?url=https%3a%2f%2fx.cl%2fb</link>'
               b'<pubDate>' + f + b'</pubDate><description>Con fondos del Gobierno Regional</description></item>'
               b'</channel></rss>')
        n = bot.seleccionar_nuevas(bot.parsear_feed(xml), {}, None, [])
        self.assertEqual([x["enlace"] for x in n], ["https://x.cl/b"])

    def test_grupos_incluyen_bing_y_directos(self):
        g = bot.grupos_de_busqueda()
        self.assertEqual(g[-1][0], bot.NOMBRE_DIRECTOS)
        self.assertTrue(any("bing.com" in u for _, urls, _ in g for u in urls))


class _Resp:
    def __init__(self, status, text):
        self.status_code, self.text = status, text


class TestResolverEnlace(unittest.TestCase):
    ENLACE = "https://news.google.com/rss/articles/CBMiAU_yqLtest123?oc=5"

    def setUp(self):
        self._get, self._post = bot.requests.get, bot.requests.post

    def tearDown(self):
        bot.requests.get, bot.requests.post = self._get, self._post

    def test_no_google_queda_igual(self):
        self.assertEqual(bot.resolver_enlace("https://elinsular.cl/x"), "https://elinsular.cl/x")

    def test_batchexecute(self):
        bot.requests.get = lambda *a, **k: _Resp(
            200, '<c-wiz><div data-n-a-sg="FIRMA" data-n-a-ts="1765000000"></div></c-wiz>')
        enviado = {}

        def post(url, data=None, **k):
            enviado["data"] = data
            interno = json.dumps(["garturlres", "https://medio.cl/nota", 1])
            return _Resp(200, ")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", interno]]) + "\n\n")
        bot.requests.post = post
        self.assertEqual(bot.resolver_enlace(self.ENLACE), "https://medio.cl/nota")
        self.assertIn("FIRMA", urllib.parse.unquote(enviado["data"]))

    def test_falla_devuelve_original(self):
        bot.requests.get = lambda *a, **k: _Resp(429, "sorry")
        self.assertEqual(bot.resolver_enlace(self.ENLACE), self.ENLACE)

    def test_excepcion_devuelve_original(self):
        def boom(*a, **k):
            raise bot.requests.ConnectionError("sin red")
        bot.requests.get = boom
        self.assertEqual(bot.resolver_enlace(self.ENLACE), self.ENLACE)

    def test_formato_antiguo_base64(self):
        crudo = b"\x08\x13\x22\x1bhttps://medio.cl/vieja-nota\xd2\x01\x00"
        id_art = base64.urlsafe_b64encode(crudo).decode().rstrip("=")
        enlace = f"https://news.google.com/rss/articles/{id_art}"
        self.assertEqual(bot.resolver_enlace(enlace), "https://medio.cl/vieja-nota")


class TestOtrasRegiones(unittest.TestCase):
    def otra(self, titulo, fuente=""):
        return bot.es_de_otra_region({"titulo": titulo, "fuente": fuente})

    def test_descarta_otras_regiones(self):
        for t in ["Gobernador de La Araucanía, René Saffirio, condena ataque a Cuba",
                  "Verano, cultura y prevención en salud: seis comunas de Los Ríos reciben fondos del GORE",
                  "Datos desactualizados: autoridad del GORE de Santiago cuestiona información",
                  "Hospital de Valdivia proyecta unidad de psiquiatría infantil"]:
            self.assertTrue(self.otra(t), t)

    def test_mantiene_los_lagos(self):
        for t in ["Los Lagos y Los Ríos firman convenio",
                  "Calle Chillán de Rahue llega al 97% de avance",
                  "Inspeccionan obras de calle Chillán, que registra 97% de avance",
                  "Inauguran posta en Maullín",
                  "Gobierno Regional anuncia fondos para empleos"]:
            self.assertFalse(self.otra(t), t)

    def test_descarta_por_comuna_o_medio(self):
        self.assertTrue(self.otra("Alto Hospicio: proponen multas de hasta 500 UTM"))
        self.assertTrue(self.otra("Gobernador regional anuncia fondos", "Radio Paulina"))
        self.assertTrue(self.otra(
            "Tarapacá cuarta región con más trabajadores del comercio enviados a casa"))

    def test_no_descarta_de_mas(self):
        self.assertFalse(self.otra("Vecinos de Pucón visitan Puerto Varas"))
        self.assertFalse(self.otra("Puerto Montt recibe fondos", "Radio Paulina"))
        self.assertFalse(self.otra("Gobierno Regional entrega fondos", "Radio Bío Bío"))
        self.assertFalse(self.otra("Trabajadores enviados a casa en Navidad"))

    def test_google_tambien_se_filtra(self):
        f = format_datetime(AHORA).encode()
        xml = ('<rss><channel><item><title>Gobernador de La Araucanía condena ataque a Cuba - ELGONG.CL</title>'
               '<link>https://news.google.com/rss/articles/x</link><pubDate>'.encode() + f +
               b'</pubDate></item></channel></rss>')
        self.assertEqual(bot.seleccionar_nuevas(bot.parsear_feed(xml), {}, None, []), [])


if __name__ == "__main__":
    unittest.main()
