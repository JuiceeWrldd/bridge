"""Pruebas de "Actualizar todas" con APIs simuladas (sin red y sin tocar tus cuentas).

Los vínculos y la caché se guardan en una carpeta temporal, no en data/.
Correr desde la carpeta del proyecto:
    python -X utf8 -m unittest discover -s tests -v
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from puente import jobs, matcher, storage  # noqa: E402
from puente.http_util import ApiError  # noqa: E402


def cancion(titulo, artistas, tid, isrc=None, dur=200):
    return {"tipo": "track", "id": tid, "titulo": titulo, "artistas": artistas, "album": "",
            "duracion": dur, "isrc": isrc}


class Origen:
    def __init__(self, nombre, playlists, fallas=None):
        self.nombre = nombre
        self.pls = playlists          # {id: [canciones]}
        self.fallas = fallas or {}    # {id: excepción al leerla}
        self.leidas = []

    def tracks(self, pid):
        self.leidas.append(pid)
        if pid in self.fallas:
            raise self.fallas[pid]
        if pid not in self.pls:
            raise ApiError(404, "no existe", "/playlists/%s" % pid)
        return [dict(t) for t in self.pls[pid]]


class Destino:
    """Un catálogo y unas playlists en memoria. Registra todo lo que se le pide hacer."""
    puede_quitar = True
    lote_isrc = 20

    def __init__(self, nombre, catalogo, playlists, fallas_items=None, al_agregar=None):
        self.nombre = nombre
        self.catalogo = catalogo
        self.pls = {k: list(v) for k, v in playlists.items()}   # {id destino: [ids]}
        self.fallas_items = fallas_items or {}
        self.al_agregar = al_agregar
        self.agregadas = {}
        self.creadas = []
        self.quitadas = []

    def by_isrc(self, codes):
        out = {}
        for c in codes:
            hits = [t for t in self.catalogo if t.get("isrc") == c]
            if hits:
                out[c] = hits
        return out

    def search(self, q):
        qn = matcher.norm(q)
        return [dict(t) for t in self.catalogo
                if matcher.norm(t["titulo"]) and matcher.norm(t["titulo"]) in qn][:10]

    def items(self, pid):
        if pid in self.fallas_items:
            raise self.fallas_items[pid]
        if pid not in self.pls:
            raise ApiError(404, "no existe", "https://openapi.tidal.com/v2/playlists/%s" % pid)
        return [{"id": i, "item_id": "it-" + i} for i in self.pls[pid]]

    def add(self, pid, ids, on_progress=None):
        self.pls[pid].extend(ids)
        self.agregadas.setdefault(pid, []).extend(ids)
        if self.al_agregar:
            self.al_agregar(pid)
        return len(ids)

    def create(self, *a, **k):
        self.creadas.append(a)
        raise AssertionError("Actualizar todas nunca debe crear playlists")

    def remove(self, *a, **k):
        self.quitadas.append(a)
        raise AssertionError("Actualizar todas nunca debe quitar canciones")

    def name_of(self, pid):
        return "Playlist %s" % pid

    def url(self, pid):
        return "https://destino/%s" % pid


def esperar(job, segundos=20):
    fin = time.time() + segundos
    while job.estado == "corriendo" and time.time() < fin:
        time.sleep(0.02)
    return job


class Base(unittest.TestCase):
    direccion = "s2t"

    def setUp(self):
        self._data = storage.DATA_DIR
        self.tmp = tempfile.mkdtemp(prefix="bridge-test-")
        storage.DATA_DIR = self.tmp

    def tearDown(self):
        storage.DATA_DIR = self._data
        shutil.rmtree(self.tmp, ignore_errors=True)

    def vincular(self, origen_id, destino_id, nombre):
        storage.save_link(self.direccion, origen_id, destino_id, nombre)
        links = storage.load_links(self.direccion)
        links[origen_id]["actualizado"] = "2020-01-01 00:00"  # para ver que se renueva
        storage._write_json(storage._links_path(self.direccion), links)

    def correr(self, origen, destino, names=None):
        return esperar(jobs.start_update_all(self.direccion, origen, destino, names or {}))

    def fila(self, job, origen_id):
        return next(f for f in job.resultado["playlists"] if f["origen_id"] == origen_id)


# Catálogo del destino: lo que hay en Tidal (o en Spotify, en la otra dirección)
CAT = [
    cancion("Uno", ["Artista"], "d1", isrc="USAAA0000001"),
    cancion("Dos", ["Artista"], "d2", isrc="USAAA0000002"),
    cancion("Tres", ["Artista"], "d3", isrc="USAAA0000003"),
    cancion("Cuatro", ["Artista"], "d4"),                             # sin ISRC: se halla por texto
    cancion("Cinco (Live)", ["Artista"], "d5"),                       # solo hay la versión en vivo
    cancion("Seis", ["Otra Banda"], "d6", isrc="USAAA0000006"),
]


class TestActualizarTodas(Base):

    def test_playlist_al_dia(self):
        self.vincular("p1", "D1", "Merengue")
        origen = Origen("Spotify", {"p1": [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001"),
                                           cancion("Dos", ["Artista"], "s2", isrc="USAAA0000002")]})
        destino = Destino("Tidal", CAT, {"D1": ["d1", "d2"]})
        job = self.correr(origen, destino, {"p1": "Merengue"})
        self.assertEqual(job.estado, "listo", job.error or job.log)
        f = self.fila(job, "p1")
        self.assertEqual((f["estado"], f["agregadas"], f["pendientes"], f["ya_estaban"]), ("ok", 0, 0, 2))
        self.assertEqual(destino.agregadas, {})
        self.assertEqual(job.resultado["revision"], [])
        self.assertNotEqual(storage.load_links("s2t")["p1"]["actualizado"], "2020-01-01 00:00")

    def test_agrega_solo_las_verdes_nuevas_sin_repetir(self):
        self.vincular("p1", "D1", "Merengue")
        origen = Origen("Spotify", {"p1": [
            cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001"),     # ya está
            cancion("Dos", ["Artista"], "s2", isrc="USAAA0000002"),     # verde nueva (ISRC)
            cancion("Cuatro", ["Artista"], "s4"),                       # verde nueva (texto)
            cancion("Dos", ["Artista"], "s2b", isrc="USAAA0000002"),    # repetida en el origen
        ]})
        destino = Destino("Tidal", CAT, {"D1": ["d1"]})
        job = self.correr(origen, destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        f = self.fila(job, "p1")
        self.assertEqual(destino.agregadas, {"D1": ["d2", "d4"]})
        self.assertEqual(destino.pls["D1"], ["d1", "d2", "d4"])
        self.assertEqual((f["agregadas"], f["pendientes"], f["ya_estaban"], f["duplicadas"]), (2, 0, 1, 1))

    def test_amarillas_y_rojas_nuevas_no_se_agregan(self):
        self.vincular("p1", "D1", "Merengue")
        origen = Origen("Spotify", {"p1": [
            cancion("Tres", ["Artista"], "s3", isrc="USAAA0000003"),    # verde
            cancion("Cinco", ["Artista"], "s5"),                        # solo hay "(Live)": no es verde
            cancion("No Existe", ["Nadie"], "s9"),                      # roja
            {"tipo": "local", "id": None, "titulo": "Mi archivo", "artistas": ["Yo"], "duracion": 100},
        ]})
        destino = Destino("Tidal", CAT, {"D1": []})
        job = self.correr(origen, destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        f = self.fila(job, "p1")
        self.assertEqual(destino.agregadas, {"D1": ["d3"]})
        self.assertEqual((f["agregadas"], f["pendientes"], f["no_disponibles"]), (1, 2, 1))
        rev = job.resultado["revision"]
        self.assertEqual([p["id"] for p in rev], ["p1"])
        por = {c["src"]["titulo"]: c for c in rev[0]["canciones"]}
        self.assertTrue(por["Tres"]["ya"])                    # la verde agregada sale en gris
        self.assertNotEqual(por["Cinco"]["color"], matcher.VERDE)
        self.assertFalse(por["Cinco"]["ya"])
        self.assertEqual(por["No Existe"]["color"], matcher.ROJO)
        self.assertEqual(rev[0]["vinculo"]["destino_id"], "D1")
        self.assertFalse(rev[0]["vinculo"]["puede_quitar"])

    def test_playlist_borrada_en_el_destino_se_salta(self):
        self.vincular("p1", "BORRADA", "Vieja")
        self.vincular("p2", "D2", "Salsa")
        origen = Origen("Spotify", {"p1": [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001")],
                                    "p2": [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001")]})
        destino = Destino("Tidal", CAT, {"D2": []})
        job = self.correr(origen, destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        f1, f2 = self.fila(job, "p1"), self.fila(job, "p2")
        self.assertEqual(f1["estado"], "saltada")
        self.assertIn("ya no existe", f1["mensaje"])
        self.assertNotIn("p1", origen.leidas)                 # ni siquiera se lee del origen
        self.assertEqual(destino.creadas, [])                 # no se recrea
        self.assertIn("p1", storage.load_links("s2t"))        # el vínculo no se borra solo
        self.assertEqual(storage.load_links("s2t")["p1"]["actualizado"], "2020-01-01 00:00")
        self.assertEqual((f2["estado"], f2["agregadas"]), ("ok", 1))

    def test_playlist_borrada_en_el_origen_se_salta(self):
        self.vincular("ya-no", "D1", "Merengue")
        job = self.correr(Origen("Spotify", {}), Destino("Tidal", CAT, {"D1": []}))
        f = self.fila(job, "ya-no")
        self.assertEqual(f["estado"], "saltada")
        self.assertIn("Spotify", f["mensaje"])

    def test_un_error_a_mitad_no_detiene_las_demas(self):
        for i in (1, 2, 3, 4):
            self.vincular("p%d" % i, "D%d" % i, "Lista %d" % i)
        u = [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001")]
        origen = Origen("Spotify", {"p1": u, "p2": u, "p3": u, "p4": u},
                        fallas={"p2": ApiError(500, "caído", "/playlists/p2/items")})
        destino = Destino("Tidal", CAT, {"D1": [], "D2": [], "D3": [], "D4": []},
                          fallas_items={"D3": RuntimeError("respuesta rara")})
        job = self.correr(origen, destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        estados = {f["origen_id"]: f["estado"] for f in job.resultado["playlists"]}
        self.assertEqual(estados, {"p1": "ok", "p2": "error", "p3": "error", "p4": "ok"})
        self.assertEqual(destino.agregadas, {"D1": ["d1"], "D4": ["d1"]})
        self.assertTrue(self.fila(job, "p2")["mensaje"])
        self.assertIn("RuntimeError", self.fila(job, "p3")["mensaje"])

    def test_error_al_agregar_en_una_playlist(self):
        self.vincular("p1", "D1", "Uno")
        self.vincular("p2", "D2", "Dos")
        u = [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001")]
        destino = Destino("Tidal", CAT, {"D1": [], "D2": []})
        original = destino.add

        def add(pid, ids, on_progress=None):
            if pid == "D1":
                raise ApiError(400, "no se pudo", "https://openapi.tidal.com/v2/playlists/D1/relationships/items")
            return original(pid, ids, on_progress)
        destino.add = add
        job = self.correr(Origen("Spotify", {"p1": u, "p2": u}), destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        self.assertEqual(self.fila(job, "p1")["estado"], "error")
        self.assertEqual(self.fila(job, "p2")["estado"], "ok")
        self.assertEqual(destino.agregadas, {"D2": ["d1"]})

    def test_sesion_vencida_detiene_con_aviso(self):
        self.vincular("p1", "D1", "Uno")
        self.vincular("p2", "D2", "Dos")
        origen = Origen("Spotify", {"p2": []}, fallas={"p1": ApiError(401, "token", "/playlists/p1/items")})
        job = self.correr(origen, Destino("Tidal", CAT, {"D1": [], "D2": []}))
        self.assertEqual(job.estado, "listo", job.error)
        self.assertIn("sesión", job.resultado["aviso"])
        self.assertEqual(self.fila(job, "p2")["estado"], "error")
        self.assertIn("No se intentó", self.fila(job, "p2")["mensaje"])

    def test_cancelar_deja_lo_agregado(self):
        self.vincular("p1", "D1", "Uno")
        self.vincular("p2", "D2", "Dos")
        u = [cancion("Uno", ["Artista"], "s1", isrc="USAAA0000001")]
        destino = Destino("Tidal", CAT, {"D1": [], "D2": []})
        # start_update_all lanza el hilo antes de devolver el trabajo: al_agregar puede llegar antes
        # de que el test tenga la referencia. Por eso espera a que el test la guarde y avise.
        caja = {}
        guardado = threading.Event()

        def cancelar_tras_la_primera(pid):
            self.assertTrue(guardado.wait(10), "el test no alcanzó a guardar el trabajo")
            caja["job"].cancelar = True
        destino.al_agregar = cancelar_tras_la_primera

        nombres = {"p1": "Uno", "p2": "Dos"}
        job = jobs.start_update_all("s2t", Origen("Spotify", {"p1": u, "p2": u}), destino, nombres)
        caja["job"] = job
        guardado.set()
        esperar(job)
        self.assertEqual(job.estado, "cancelado")
        snap = job.snapshot()
        self.assertIsNotNone(snap["resultado"])                # el resumen se ve aunque se cancele
        self.assertEqual(destino.agregadas, {"D1": ["d1"]})
        self.assertEqual(self.fila(job, "p1")["estado"], "ok")
        self.assertEqual(self.fila(job, "p2")["estado"], "cancelada")

    def test_usa_la_cache(self):
        self.vincular("p1", "D1", "Uno")
        storage.MatchCache("s2t")  # crea la carpeta
        c = storage.MatchCache("s2t")
        c.put("s4", {"color": matcher.VERDE, "dst": CAT[3], "puntaje": 1.0, "motivos": ["guardada"]})
        c.save()
        destino = Destino("Tidal", CAT, {"D1": []})
        busquedas = []
        original = destino.search
        destino.search = lambda q: busquedas.append(q) or original(q)
        job = self.correr(Origen("Spotify", {"p1": [cancion("Cuatro", ["Artista"], "s4")]}), destino)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        self.assertEqual(busquedas, [])
        self.assertEqual(destino.agregadas, {"D1": ["d4"]})


class TestActualizarTodasT2S(Base):
    """La misma lógica en la otra dirección: de Tidal a Spotify."""
    direccion = "t2s"

    def test_tidal_a_spotify(self):
        self.vincular("t1", "S1", "Merengue")
        self.vincular("t2", "S-BORRADA", "Vieja")
        origen = Origen("Tidal", {
            "t1": [cancion("Uno", ["Artista"], "1001", isrc="USAAA0000001"),
                   cancion("Dos", ["Artista"], "1002", isrc="USAAA0000002"),
                   cancion("Cinco", ["Artista"], "1005")],
            "t2": [cancion("Uno", ["Artista"], "1001", isrc="USAAA0000001")]})
        destino = Destino("Spotify", CAT, {"S1": ["d1"]})
        destino.puede_quitar = False
        job = self.correr(origen, destino, {"t1": "Merengue"})
        self.assertEqual(job.estado, "listo", job.error or job.log)
        self.assertEqual(job.direccion, "t2s")
        f = self.fila(job, "t1")
        self.assertEqual((f["estado"], f["agregadas"], f["pendientes"], f["ya_estaban"]), ("ok", 1, 1, 1))
        self.assertEqual(destino.agregadas, {"S1": ["d2"]})
        self.assertEqual(self.fila(job, "t2")["estado"], "saltada")
        self.assertIn("Spotify", self.fila(job, "t2")["mensaje"])
        # los vínculos de cada dirección van en su propio archivo
        self.assertNotEqual(storage.load_links("t2s")["t1"]["actualizado"], "2020-01-01 00:00")
        self.assertEqual(storage.load_links("s2t"), {})


# ---------------------------------------------------------------- repetidas
R = cancion("Bohemian Rhapsody", ["Queen"], "s-br", isrc="USAAA0000001")   # en el destino es "d1"


def con_repetidas():
    """Playlist de origen: Bohemian Rhapsody en las posiciones 1, 3 y 5; Dos en la 2 y la 4."""
    return [R, cancion("Dos", ["Artista"], "s2", isrc="USAAA0000002"), dict(R),
            cancion("Dos", ["Artista"], "s2", isrc="USAAA0000002"), dict(R)]


def pasar(direccion, destino, **p):
    p.setdefault("nombre", "Prueba")
    p.setdefault("origen_id", "p1")
    return esperar(jobs.start_create(direccion, destino, [p]))


class TestPlanRepetidas(unittest.TestCase):
    def entradas(self, ids):
        return [{"id": t, "n": i, "titulo": "T" + t, "artistas": ["A"]} for i, t in enumerate(ids)]

    def test_sin_repetidas_lista_cuales_y_donde(self):
        estados, agregar, reps = jobs._planear(self.entradas(["a", "b", "a", "c", "a", "b"]), [], False)
        self.assertEqual(agregar, ["a", "b", "c"])
        self.assertEqual(estados, ["agregar", "agregar", "repetida", "agregar", "repetida", "repetida"])
        self.assertEqual({r["id"]: r["posiciones"] for r in reps}, {"a": [1, 3, 5], "b": [2, 6]})
        self.assertEqual(reps[0]["titulo"], "Ta")

    def test_con_repetidas_cuenta_cuantas_faltan(self):
        # origen: a ×3, b ×2. Destino: a ×1, b ×2 → faltan dos "a"
        estados, agregar, reps = jobs._planear(self.entradas(["a", "b", "a", "b", "a"]), ["b", "a", "b"], True)
        self.assertEqual(agregar, ["a", "a"])
        self.assertEqual(estados, ["ya", "ya", "agregar", "ya", "agregar"])
        self.assertEqual(reps, [])

    def test_con_repetidas_destino_con_mas_de_la_cuenta_no_quita(self):
        estados, agregar, _ = jobs._planear(self.entradas(["a"]), ["a", "a", "a"], True)
        self.assertEqual((estados, agregar), (["ya"], []))

    def test_las_no_agregables_quedan_pendientes(self):
        e = self.entradas(["a", "b"])
        e[1]["agregable"] = False
        for permite in (False, True):
            estados, agregar, _ = jobs._planear(e, [], permite)
            self.assertEqual((estados, agregar), (["agregar", "pendiente"], ["a"]))

    def test_fuente_del_servidor_aguanta_datos_raros(self):
        from puente import server
        self.assertEqual(server._fuente(None, 4), {"n": 4, "titulo": "", "artistas": []})
        self.assertEqual(server._fuente({"n": "x", "titulo": 5, "artistas": "no"}, 2)["n"], 2)


class TestPasarConRepetidas(Base):
    def fuentes(self, n):
        return [{"n": i, "titulo": t, "artistas": a} for i, (t, a) in enumerate(n)]

    def test_playlist_nueva_sin_repetidas_dice_cuales(self):
        destino = Destino("Tidal", CAT, {})
        destino.create = lambda nombre, publica: destino.pls.setdefault("NUEVA", []) and None or "NUEVA"
        ids = ["d1", "d2", "d1", "d2", "d1"]
        src = [("Bohemian Rhapsody", ["Queen"]), ("Dos", ["Artista"])] * 2 + [("Bohemian Rhapsody", ["Queen"])]
        job = pasar("s2t", destino, ids=ids, fuentes=self.fuentes(src))
        self.assertEqual(job.estado, "listo", job.error or job.log)
        c = job.resultado["creadas"][0]
        self.assertEqual(destino.pls["NUEVA"], ["d1", "d2"])
        self.assertEqual(c["duplicadas"], 3)
        self.assertFalse(c["permite_repetidas"])
        br = next(r for r in c["repetidas"] if r["id"] == "d1")
        self.assertEqual((br["titulo"], br["artistas"], br["posiciones"]), ("Bohemian Rhapsody", ["Queen"], [1, 3, 5]))
        self.assertFalse(storage.load_links("s2t")["p1"]["repetidas"])

    def test_playlist_nueva_con_repetidas_queda_identica(self):
        destino = Destino("Tidal", CAT, {})
        destino.create = lambda nombre, publica: destino.pls.setdefault("NUEVA", []) and None or "NUEVA"
        ids = ["d1", "d2", "d1", "d2", "d1"]
        job = pasar("s2t", destino, ids=ids, repetidas=True)
        self.assertEqual(job.estado, "listo", job.error or job.log)
        self.assertEqual(destino.pls["NUEVA"], ids)
        self.assertEqual(job.resultado["creadas"][0]["duplicadas"], 0)
        self.assertTrue(storage.load_links("s2t")["p1"]["repetidas"])   # la elección queda en el vínculo

    def test_sincronizar_con_repetidas_agrega_solo_las_que_faltan(self):
        for d in ("s2t", "t2s"):
            destino = Destino("Spotify" if d == "t2s" else "Tidal", CAT, {"D1": ["d1", "d2"]})
            job = pasar(d, destino, ids=["d1", "d2", "d1", "d2", "d1"], destino_id="D1", repetidas=True)
            self.assertEqual(job.estado, "listo", job.error or job.log)
            self.assertEqual(destino.agregadas, {"D1": ["d1", "d2", "d1"]}, d)
            self.assertEqual(sorted(destino.pls["D1"]), ["d1", "d1", "d1", "d2", "d2"])
            self.assertEqual(job.resultado["creadas"][0]["ya_estaban"], 2)
            # repetirla no agrega nada más
            job = pasar(d, destino, ids=["d1", "d2", "d1", "d2", "d1"], destino_id="D1", repetidas=True)
            self.assertEqual(job.resultado["creadas"][0]["canciones"], 0, d)

    def test_sincronizar_sin_repetidas_no_agrega_copias(self):
        destino = Destino("Tidal", CAT, {"D1": ["d1"]})
        job = pasar("s2t", destino, ids=["d1", "d2", "d1", "d2"], destino_id="D1")
        self.assertEqual(destino.agregadas, {"D1": ["d2"]})
        self.assertEqual(job.resultado["creadas"][0]["duplicadas"], 2)


class TestActualizarConRepetidas(Base):
    def test_respeta_la_eleccion_del_vinculo_en_las_dos_direcciones(self):
        for d, O, D in (("s2t", "Spotify", "Tidal"), ("t2s", "Tidal", "Spotify")):
            self.direccion = d
            storage.save_link(d, "con", "DC", "Con repetidas", repetidas=True)
            storage.save_link(d, "sin", "DS", "Sin repetidas", repetidas=False)
            origen = Origen(O, {"con": con_repetidas(), "sin": con_repetidas()})
            destino = Destino(D, CAT, {"DC": ["d1"], "DS": ["d1"]})
            job = self.correr(origen, destino)
            self.assertEqual(job.estado, "listo", job.error or job.log)
            con, sin = self.fila(job, "con"), self.fila(job, "sin")
            self.assertEqual(destino.agregadas["DC"], ["d2", "d1", "d2", "d1"], d)
            self.assertEqual(destino.agregadas["DS"], ["d2"], d)
            self.assertEqual((con["agregadas"], con["duplicadas"], con["permite_repetidas"]), (4, 0, True))
            self.assertEqual((sin["agregadas"], sin["duplicadas"], sin["permite_repetidas"]), (1, 3, False))
            br = next(r for r in sin["repetidas"] if r["id"] == "d1")
            self.assertEqual((br["titulo"], br["posiciones"]), ("Bohemian Rhapsody", [1, 3, 5]))
            # la segunda vez ya está todo al día
            job = self.correr(origen, destino)
            self.assertEqual(self.fila(job, "con")["agregadas"], 0)
            self.assertEqual(self.fila(job, "sin")["agregadas"], 0)
            self.assertEqual(self.fila(job, "sin")["duplicadas"], 3)   # se siguen informando

    def test_pendiente_repetida_cuenta_una_vez_sin_repetidas(self):
        storage.save_link("s2t", "p1", "D1", "Lista")
        dudosa = cancion("Cinco", ["Artista"], "s5")   # solo hay "(Live)": amarilla o roja
        job = self.correr(Origen("Spotify", {"p1": [dudosa, dict(dudosa)]}), Destino("Tidal", CAT, {"D1": []}))
        f = self.fila(job, "p1")
        self.assertEqual(f["agregadas"], 0)
        self.assertEqual(f["pendientes"], 1)      # la segunda aparición es repetida, no otra pendiente
        storage.save_link("s2t", "p1", "D1", "Lista", repetidas=True)
        job = self.correr(Origen("Spotify", {"p1": [dudosa, dict(dudosa)]}), Destino("Tidal", CAT, {"D1": []}))
        self.assertEqual(self.fila(job, "p1")["pendientes"], 2)  # con repetidas, las dos cuentan

    def test_analizar_marca_ya_de_las_dos_formas(self):
        storage.save_link("s2t", "p1", "D1", "Lista", repetidas=True)
        destino = Destino("Tidal", CAT, {"D1": ["d1"]})
        job = esperar(jobs.start_analyze("s2t", Origen("Spotify", {"p1": con_repetidas()}), destino, ["p1"], {}))
        self.assertEqual(job.estado, "listo", job.error or job.log)
        pl = job.resultado["playlists"][0]
        self.assertTrue(pl["vinculo"]["repetidas"])
        br = [c for c in pl["canciones"] if c["dst"] and c["dst"]["id"] == "d1"]
        self.assertEqual([c["ya_unico"] for c in br], [True, True, True])
        self.assertEqual([c["ya_rep"] for c in br], [True, False, False])  # el destino la tiene una sola vez

if __name__ == "__main__":
    unittest.main()
