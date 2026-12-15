import unittest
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
        fecha = format_datetime(AHORA).encode()
        xml = (b'<rss><channel>'
               b'<item><title>Obras en la costanera</title><link>l1</link><guid>g1</guid>'
               b'<pubDate>' + fecha + b'</pubDate>'
               b'<description>&lt;p&gt;Financiadas por el Gobierno Regional con recursos FNDR&lt;/p&gt;</description></item>'
               b'<item><title>Partido de f\xc3\xbatbol</title><link>l2</link><guid>g2</guid>'
               b'<pubDate>' + fecha + b'</pubDate><description>Resultado</description></item>'
               b'</channel></rss>')
        n = bot.seleccionar_nuevas(bot.parsear_feed(xml), {}, bot.FILTRO_DIRECTOS, [])
        self.assertEqual([x["guid"] for x in n], ["g1"])

    def test_grupos_incluyen_bing_y_directos(self):
        g = bot.grupos_de_busqueda()
        self.assertEqual(g[-1][0], bot.NOMBRE_DIRECTOS)
        self.assertTrue(any("bing.com" in u for _, urls, _ in g for u in urls))



class TestFiltroRegional(unittest.TestCase):
    def n(self, titulo, fuente="", descripcion="", origen=""):
        return {"titulo": titulo, "fuente": fuente, "descripcion": descripcion, "origen": origen}

    def test_descarta_otras_regiones(self):
        for t in ["Gobierno Regional de Los Ríos impulsa participación ciudadana",
                  "Bomberos de Valdivia y Lanco contarán con nuevo equipamiento",
                  "Cuvertino cambiará jefaturas del gabinete regional",
                  "Copiapó reunirá a atletas de nueve regiones"]:
            self.assertFalse(bot.es_de_la_region(self.n(t)), t)

    def test_mantiene_los_lagos(self):
        for t in ["CORE de Los Lagos aprobó proyecto del gimnasio de Casma",
                  "Calle Chillán de Rahue llega al 97% de avance",
                  "UACh lanza proyecto contra el caligus en Los Lagos",
                  "Gobierno Regional anuncia hasta $19.200 millones para empleos"]:
            self.assertTrue(bot.es_de_la_region(self.n(t)), t)

    def test_maule_no_confunde_maullin(self):
        self.assertTrue(bot.es_de_la_region(self.n("Inauguran posta en Maullín")))

    def test_bing_exige_marcador(self):
        self.assertFalse(bot.es_de_la_region(
            self.n("Citación a asamblea del Colegio de Contadores", origen="bing")))
        self.assertTrue(bot.es_de_la_region(
            self.n("Gobernador anuncia fondos", descripcion="En Puerto Montt...", origen="bing")))

if __name__ == "__main__":
    unittest.main()
