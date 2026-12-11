"""Pruebas de la búsqueda y el emparejamiento de Bridge (solo librería estándar, sin red).

Correr desde la carpeta del proyecto:
    python -m unittest discover -s tests -v
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from puente import jobs, matcher  # noqa: E402
from puente.http_util import ApiError  # noqa: E402


# (texto, lo que debe contener norm() o None si basta con que no falle)
CASOS_NORM = [
    # apóstrofos y comillas
    ("L'Amour Toujours", "l'amour toujours"),
    ("L’Amour Toujours", "l'amour toujours"),
    ("L‘Amour Toujours", "l'amour toujours"),
    ("L`Amour Toujours", "l'amour toujours"),
    ("L´Amour Toujours", "l'amour toujours"),
    ("Gigi D’Agostino", "gigi d'agostino"),
    ("Rock 'n' Roll", "rock n roll"),
    ("12″ Mix", "12 mix"),
    ('"Heroes"', "heroes"),
    ("“Heroes”", "heroes"),
    ("«Bésame»", "besame"),
    # tildes y diéresis
    ("Beyoncé", "beyonce"),
    ("Sigur Rós", "sigur ros"),
    ("Motörhead", "motorhead"),
    ("Ñengo Flow", "nengo flow"),
    ("canción", "cancion"),
    ("Mø", "mo"),
    # otros alfabetos: no se pierde ninguna letra
    ("夜に駆ける", "夜に駆ける"),
    ("告白气球", "告白气球"),
    ("봄날", "봄날"),
    ("Кино", "кино"),
    ("عمرو دياب", "عمرو دياب"),
    ("तुम ही हो", "तुम ही हो"),
    ("Ελλάδα", "ελλάδα"),
    ("ภาษาไทย", "ภาษาไทย"),
    # ancho completo y variantes Unicode
    ("ＡＢＣ", "abc"),
    ("１２３", "123"),
    ("ﬁre", "fire"),
    # símbolos dentro de nombres
    ("P!nk", "pink"),
    ("Ke$ha", "kesha"),
    ("AC/DC", "ac dc"),
    ("M.I.A.", "mia"),
    ("will.i.am", "william"),
    ("$uicideboy$", "suicideboys"),
    ("Tyler, The Creator", "tyler the creator"),
    ("Earth, Wind & Fire", "earth wind and fire"),
    ("+44", "44"),
    ("Sunn O)))", "sunn o"),
    # números
    ("1999", "1999"),
    ("22", "22"),
    # espacios raros, saltos de línea, mayúsculas
    ("  HOLA\n\tMundo  ", "hola mundo"),
    ("Hola​Mundo", "holamundo"),
]

# Textos que no deben romper nada (aunque norm() quede vacío)
RAROS = [None, "", " ", 22, 3.5, ["a", None], ("x",), "🔥", "?", "×", "÷", "!!!", "🔥🔥 💯",
         "(", ")", "[]", "((()))", " - ", "feat.", "x" * 5000, "\x00\x01", "\ud800" if False else "á",
         "' ' '", "''", "&", "$", "!", ".", "-–—|·"]

# Títulos con contenido: ninguna consulta puede salir vacía y siempre hay al menos una
TITULOS = ["L'Amour Toujours", "Bohemian Rhapsody - Remastered 2011", "Song - Live", "Song [Radio Edit]",
           "Love Story (Taylor's Version)", "Cruel Summer (Sped Up)", "夜に駆ける", "봄날", "Кино",
           "🔥", "?", "1999", "22", "÷", "So What – Radio Edit", "Hello — Live at Wembley",
           "A Dormir Juntitos - Liz featuring Eddy Herrera", "Ojitos Lindos (feat. Bomba Estéreo)",
           "Peaches (with Daniel Caesar & Giveon)", "Calma (con Farruko)", "(Untitled)",
           "Song / Other | Thing · Again", "Rock 'n' Roll Train", "x" * 400 + " end"]
ARTISTAS = [["Gigi D'Agostino"], ["P!nk"], ["AC/DC"], ["Ke$ha"], ["$uicideboy$"], ["!!!"], ["Sunn O)))"],
            ["Tyler, The Creator"], ["YOASOBI"], ["Bad Bunny x Jhay Cortez"], [], [None], None, ["🔥"]]


def cancion(titulo, artistas, dur=200, isrc=None, album="", version="", tid="1"):
    return {"tipo": "track", "id": tid, "titulo": titulo, "artistas": artistas, "duracion": dur,
            "isrc": isrc, "album": album, "version": version, "explicito": False}


class TestNormalizacion(unittest.TestCase):
    def test_tabla_norm(self):
        for texto, esperado in CASOS_NORM:
            with self.subTest(texto=texto):
                self.assertEqual(matcher.norm(texto), esperado)

    def test_misma_clave_para_variantes(self):
        grupos = [["L'Amour Toujours", "L’Amour Toujours", "L`Amour Toujours", "L´amour toujours", "LAmour Toujours"],
                  ["Beyoncé", "Beyonce", "BEYONCÉ", "Ｂｅｙｏｎｃé"],
                  ["Motörhead", "Motorhead"],
                  ["P!nk", "Pink"], ["Ke$ha", "Kesha"], ["M.I.A.", "MIA"]]
        for g in grupos:
            with self.subTest(grupo=g):
                self.assertEqual(len({matcher.clave(x) for x in g}), 1, [matcher.clave(x) for x in g])

    def test_simbolos_solos_no_quedan_vacios_al_comparar(self):
        for s in ["🔥", "?", "×", "÷", "!!!"]:
            with self.subTest(s=s):
                self.assertTrue(matcher.clave(s))
                self.assertTrue(matcher.clave_titulo(s))

    def test_nunca_falla(self):
        for s in RAROS:
            with self.subTest(s=repr(s)[:30]):
                for fn in (matcher.light, matcher.norm, matcher.clave, matcher.base_title,
                           matcher.clave_titulo, matcher.version_tags, matcher.artistas_del_titulo):
                    fn(s)

    def test_base_title(self):
        casos = {
            "Bohemian Rhapsody - Remastered 2011": "bohemian rhapsody",
            "Bohemian Rhapsody (Remastered 2011)": "bohemian rhapsody",
            "Song - Live": "song",
            "Song [Radio Edit]": "song",
            "Love Story (Taylor's Version)": "love story",
            "Cruel Summer (Sped Up)": "cruel summer",
            "So What – Radio Edit": "so what",
            "Hello — Live at Wembley": "hello",
            "Ojitos Lindos (feat. Bomba Estéreo)": "ojitos lindos",
            "Ojitos Lindos feat. Bomba Estéreo": "ojitos lindos",
            "Ojitos Lindos ft Bomba Estéreo": "ojitos lindos",
            "(Untitled)": "untitled",
            "22": "22",
        }
        for t, esperado in casos.items():
            with self.subTest(t=t):
                self.assertEqual(matcher.base_title(t), esperado)

    def test_versiones(self):
        self.assertIn("live", matcher.version_tags("Song - Live"))
        self.assertIn("sped", matcher.version_tags("Cruel Summer (Sped Up)"))
        self.assertIn("regrabada", matcher.version_tags("Love Story (Taylor’s Version)"))
        self.assertEqual(matcher.version_tags("Bohemian Rhapsody - Remastered 2011"), set())
        # palabras completas: no son versiones
        self.assertEqual(matcher.version_tags("Stayin' Alive"), set())
        self.assertEqual(matcher.version_tags("Demons"), set())
        self.assertEqual(matcher.version_tags("Discovery"), set())

    def test_artistas_del_titulo(self):
        self.assertEqual(matcher.artistas_del_titulo("Ojitos Lindos (feat. Bomba Estéreo)"), ["Bomba Estéreo"])
        self.assertEqual(matcher.artistas_del_titulo("Peaches (with Daniel Caesar & Giveon)"), ["Daniel Caesar", "Giveon"])
        self.assertEqual(matcher.artistas_del_titulo("Calma (con Farruko)"), ["Farruko"])
        self.assertIn("Liz", matcher.artistas_del_titulo("A Dormir Juntitos - Liz featuring Eddy Herrera"))


class TestConsultas(unittest.TestCase):
    def test_nunca_vacias_ni_repetidas(self):
        for t in TITULOS:
            for a in ARTISTAS:
                with self.subTest(titulo=t[:30], artistas=a):
                    plan = matcher.search_plan({"titulo": t, "artistas": a})
                    qs = [q for q, _ in plan]
                    self.assertTrue(qs, "sin consultas")
                    self.assertTrue(all(q.strip() for q in qs), qs)
                    self.assertEqual(len(qs), len({q.casefold() for q in qs}), qs)
                    self.assertTrue(all(len(q) <= matcher.MAX_QUERY for q in qs))
                    # solo la última puede ser "solo artista"
                    modos = [m for _, m in plan]
                    self.assertNotIn("artista", modos[:-1])

    def test_textos_raros_no_rompen(self):
        for s in RAROS:
            with self.subTest(s=repr(s)[:30]):
                matcher.search_plan({"titulo": s, "artistas": [s]})
                matcher.search_plan({"titulo": s, "artistas": s})
                matcher.search_plan({})

    def test_orden_de_mas_preciso_a_mas_amplio(self):
        qs = matcher.search_queries({"titulo": "L’Amour Toujours", "artistas": ["Gigi D’Agostino"]})
        self.assertEqual(qs[0], "Gigi D'Agostino L'Amour Toujours")
        self.assertIn("Gigi D Agostino L Amour Toujours", qs)
        self.assertIn("Gigi DAgostino LAmour Toujours", qs)
        self.assertIn("L'Amour Toujours", qs)
        self.assertEqual(qs[-1], "Gigi D'Agostino")  # último recurso: solo el artista

    def test_simbolos_se_buscan_tal_cual_y_normalizados(self):
        qs = matcher.search_queries({"titulo": "So What", "artistas": ["P!nk"]})
        self.assertEqual(qs[0], "P!nk So What")
        self.assertIn("pink so what", qs)

    def test_version_y_artistas_del_titulo(self):
        qs = matcher.search_queries({"titulo": "Hello - Live", "artistas": ["Adele"]})
        self.assertIn("Adele Hello Live", qs)
        qs = matcher.search_queries({"titulo": "A Dormir Juntitos - Liz featuring Eddy Herrera",
                                     "artistas": ["Eddy Herrera"]})
        self.assertIn("Liz A Dormir Juntitos", qs)

    def test_otros_alfabetos_y_emoji(self):
        self.assertEqual(matcher.search_queries({"titulo": "夜に駆ける", "artistas": ["YOASOBI"]})[0], "YOASOBI 夜に駆ける")
        self.assertEqual(matcher.search_queries({"titulo": "🔥", "artistas": ["P!nk"]})[0], "P!nk 🔥")

    def test_texto_largo_se_recorta(self):
        qs = matcher.search_queries({"titulo": "palabra " * 100, "artistas": ["Artista"]})
        self.assertTrue(all(len(q) <= matcher.MAX_QUERY for q in qs))


class TestEmparejamiento(unittest.TestCase):
    def color(self, src, cand):
        return matcher.classify_search(src, [cand])[0]

    def test_lamour_toujours_original_verde_y_cover_rojo(self):
        src = cancion("L'Amour Toujours", ["Gigi D'Agostino"], 238)
        self.assertEqual(self.color(src, cancion("L’Amour Toujours", ["Gigi D’Agostino"], 238)), matcher.VERDE)
        self.assertEqual(self.color(src, cancion("L'Amour Toujours", ["CoverZounds"], 238)), matcher.ROJO)

    def test_liz_eddy_herrera_verde(self):
        src = cancion("A Dormir Juntitos", ["Eddy Herrera"], 250)
        self.assertEqual(self.color(src, cancion("A Dormir Juntitos", ["Liz", "Eddy Herrera"], 250)), matcher.VERDE)

    def test_ojitos_lindos_feat_verde(self):
        src = cancion("Ojitos Lindos (feat. Bomba Estéreo)", ["Bad Bunny"], 258)
        self.assertEqual(self.color(src, cancion("Ojitos Lindos", ["Bad Bunny", "Bomba Estéreo"], 258)), matcher.VERDE)
        src = cancion("Ojitos Lindos", ["Bad Bunny", "Bomba Estéreo"], 258)
        self.assertEqual(self.color(src, cancion("Ojitos Lindos (feat. Bomba Estereo)", ["Bad Bunny"], 258)), matcher.VERDE)

    def test_remasters_verde(self):
        src = cancion("Bohemian Rhapsody - Remastered 2011", ["Queen"], 354)
        self.assertEqual(self.color(src, cancion("Bohemian Rhapsody", ["Queen"], 355)), matcher.VERDE)
        src = cancion("Bohemian Rhapsody", ["Queen"], 354)
        self.assertEqual(self.color(src, cancion("Bohemian Rhapsody (Remastered 2011)", ["Queen"], 354)), matcher.VERDE)

    def test_simbolos_y_alfabetos_verde(self):
        pares = [(cancion("So What", ["P!nk"]), cancion("So What", ["P!nk"])),
                 (cancion("TiK ToK", ["Ke$ha"]), cancion("Tik Tok", ["Kesha"])),
                 (cancion("Thunderstruck", ["AC/DC"]), cancion("Thunderstruck", ["AC⁄DC"])),
                 (cancion("夜に駆ける", ["YOASOBI"]), cancion("夜に駆ける", ["YOASOBI"])),
                 (cancion("봄날", ["BTS"]), cancion("봄날", ["BTS"])),
                 (cancion("🔥", ["Artista"]), cancion("🔥", ["Artista"])),
                 (cancion("1999", ["Prince"]), cancion("1999", ["Prince"])),
                 (cancion("Discovery", ["Discovery"]), cancion("Discovery", ["Discovery"]))]
        for a, b in pares:
            with self.subTest(titulo=a["titulo"]):
                self.assertEqual(self.color(a, b), matcher.VERDE)

    def test_versiones_distintas_no_verde(self):
        src = cancion("Love Story (Taylor's Version)", ["Taylor Swift"], 235)
        self.assertNotEqual(self.color(src, cancion("Love Story", ["Taylor Swift"], 235)), matcher.VERDE)
        src = cancion("Cruel Summer", ["Taylor Swift"], 178)
        self.assertNotEqual(self.color(src, cancion("Cruel Summer (Sped Up)", ["Taylor Swift"], 150)), matcher.VERDE)

    def test_covers_nunca_solos(self):
        src = cancion("Song", ["Real Artist"])
        for falso in ["The Tribute Band", "Karaoke Hits", "Cover Nation", "Someone Else"]:
            with self.subTest(falso=falso):
                color, *_ = matcher.classify_search(src, [cancion("Song", [falso])])
                self.assertEqual(color, matcher.ROJO)

    def test_origen_cover_no_se_empareja_con_la_original(self):
        src = cancion("Hotel California (Cover)", ["Cover Nation"], 391)
        color, *_ = matcher.classify_search(src, [cancion("Hotel California", ["Eagles"], 391)])
        self.assertEqual(color, matcher.ROJO)
        # desde YouTube el "cover" puede estar en cualquier parte del título del video
        src = dict(cancion("Hotel California", ["Eagles"], 391), video={"titulo": "Eagles - Hotel California (piano cover)", "claro": True})
        self.assertEqual(matcher.classify_search(src, [cancion("Hotel California", ["Eagles"], 391)])[0], matcher.ROJO)

    def test_desde_youtube_verde_mas_estricto(self):
        original = cancion("Shape of You", ["Ed Sheeran"], 234)
        video = lambda dur, claro=True: dict(cancion("Shape of You", ["Ed Sheeran"], dur),  # noqa: E731
                                             video={"titulo": "Ed Sheeran - Shape of You", "claro": claro})
        self.assertEqual(self.color(video(234), original), matcher.VERDE)
        self.assertEqual(self.color(video(238), original), matcher.AMARILLO)   # 4 s: sin video, sería verde
        self.assertEqual(self.color(cancion("Shape of You", ["Ed Sheeran"], 238), original), matcher.VERDE)
        self.assertEqual(self.color(video(234, claro=False), original), matcher.AMARILLO)
        self.assertEqual(self.color(video(0), original), matcher.AMARILLO)

    def test_solo_artista(self):
        src = cancion("夜に駆ける", ["YOASOBI"], 261, isrc="JPXX01912345")
        romaji = cancion("Yoru ni Kakeru", ["YOASOBI"], 262)
        otra = cancion("Gunjou", ["YOASOBI"], 240)
        color, cand, _, motivos = matcher.classify_artist_only(src, [otra, romaji])
        self.assertEqual(color, matcher.ROJO)  # nunca se marca sola
        self.assertIs(cand, romaji)  # pero se muestra como candidata
        self.assertIn("otro idioma", motivos[0])
        con_isrc = dict(romaji, isrc="JPXX01912345")
        self.assertEqual(matcher.classify_artist_only(src, [otra, con_isrc])[0], matcher.VERDE)

    def test_puntaje_con_datos_raros(self):
        for s in RAROS:
            with self.subTest(s=repr(s)[:30]):
                src = {"titulo": s, "artistas": s, "duracion": s, "album": s, "isrc": s}
                matcher.classify_search(src, [src, None, "basura", {}])
                matcher.classify_artist_only(src, [src, {}])


# ---------------------------------------------------------------- análisis completo (simulado)
class Origen:
    nombre = "Spotify"

    def __init__(self, tracks):
        self._tracks = tracks

    def tracks(self, pid):
        return self._tracks


class Destino:
    """Búsqueda simulada: devuelve la canción si la consulta contiene su título.
    Algunas consultas fallan a propósito con distintos errores."""
    nombre = "Tidal"
    puede_quitar = True

    def __init__(self, catalogo, fallas):
        self.catalogo, self.fallas, self.consultas = catalogo, fallas, []

    def by_isrc(self, codes):
        if any(c.startswith("ZZ") for c in codes):
            raise ApiError(400, "isrc raro", "/tracks")
        return {}

    def search(self, q):
        self.consultas.append(q)
        for palabra, err in self.fallas.items():
            if palabra in q:
                raise err
        return [c for c in self.catalogo if matcher.clave_titulo(c["titulo"]) in matcher.clave(q)]


class CacheFalsa:
    def get(self, key):
        return None

    def put(self, key, value):
        pass

    def save(self):
        pass


class TestAnalisis(unittest.TestCase):
    def setUp(self):
        self._cache, self._links = jobs.storage.MatchCache, jobs.storage.load_links
        jobs.storage.MatchCache = lambda direccion="s2t": CacheFalsa()
        jobs.storage.load_links = lambda direccion="s2t": {}

    def tearDown(self):
        jobs.storage.MatchCache, jobs.storage.load_links = self._cache, self._links

    def analizar(self, tracks, catalogo, fallas):
        destino = Destino(catalogo, fallas)
        job = jobs.start_analyze("s2t", Origen(tracks), destino, ["pl"], {"pl": "Prueba"})
        fin = time.time() + 20
        while job.estado == "corriendo" and time.time() < fin:
            time.sleep(0.02)
        return job, destino

    def test_errores_en_una_cancion_no_detienen_el_analisis(self):
        tracks = [
            cancion("Uno", ["Artista"], tid="1"),
            cancion("Rompe Valor", ["Artista"], tid="2"),       # la API responde algo inesperado
            cancion("Rompe Api", ["Artista"], tid="3"),         # la API responde 400
            {"tipo": "track", "id": "4", "titulo": None, "artistas": [None, 7], "duracion": "x", "isrc": 5},
            "esto no es una canción",
            cancion("Dos", ["Artista"], tid="6", isrc="ZZ0000000000"),
            cancion("Tres", ["Artista"], tid="7"),
        ]
        catalogo = [cancion(t, ["Artista"], tid="t" + t) for t in ("Uno", "Dos", "Tres")]
        fallas = {"Rompe Valor": ValueError("respuesta rara"), "Rompe Api": ApiError(400, "mala consulta", "/searchResults")}
        job, destino = self.analizar(tracks, catalogo, fallas)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        canciones = job.resultado["playlists"][0]["canciones"]
        self.assertEqual(len(canciones), len(tracks))
        por_titulo = {c["src"]["titulo"]: c for c in canciones}
        for t in ("Uno", "Dos", "Tres"):
            self.assertEqual(por_titulo[t]["color"], matcher.VERDE, t)
        for t in ("Rompe Valor", "Rompe Api"):
            self.assertEqual(por_titulo[t]["color"], matcher.ROJO)
            self.assertTrue(por_titulo[t]["motivos"])
        for c in canciones:
            self.assertTrue(c["motivos"], c)  # toda canción roja explica por qué

    def test_error_inesperado_dentro_del_emparejamiento(self):
        original = matcher.search_plan

        def plan_que_falla(src):
            if src["titulo"] == "Explota":
                raise RuntimeError("fallo interno")
            return original(src)
        matcher.search_plan = plan_que_falla
        try:
            tracks = [cancion("Explota", ["A"], tid="1"), cancion("Uno", ["Artista"], tid="2")]
            job, _ = self.analizar(tracks, [cancion("Uno", ["Artista"], tid="t1")], {})
        finally:
            matcher.search_plan = original
        self.assertEqual(job.estado, "listo", job.error)
        c = job.resultado["playlists"][0]["canciones"]
        self.assertEqual(c[0]["color"], matcher.ROJO)
        self.assertIn("error inesperado", c[0]["motivos"][0])
        self.assertEqual(c[1]["color"], matcher.VERDE)

    def test_error_grave_de_la_cuenta_si_detiene(self):
        # un 401 (sesión vencida) no es culpa de una canción: se informa con su mensaje
        job, _ = self.analizar([cancion("Uno", ["A"])], [], {"Uno": ApiError(401, "token", "/searchResults")})
        self.assertEqual(job.estado, "error")
        self.assertIn("sesión", job.error)


if __name__ == "__main__":
    unittest.main()
