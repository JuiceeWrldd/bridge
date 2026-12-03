"""Pruebas de Bridge como app de escritorio: apagado automático, instancia única,
botón «Cerrar Bridge», registro en archivo, ícono y acceso directo.

No abren ventanas ni navegadores, y no tocan data/ ni el puerto 8888: usan una carpeta
temporal y un puerto libre.
    python -X utf8 -m unittest discover -s tests -v
"""
import json
import logging
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

from puente import escritorio, icono, server, storage  # noqa: E402


class Reloj:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def pasa(self, s):
        self.t += s


def puerto_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------------------------------------------------------- apagado automático
class TestVigia(unittest.TestCase):
    def setUp(self):
        self.r = Reloj()
        self.v = escritorio.Vigia(reloj=self.r)

    def test_con_una_ventana_abierta_no_se_apaga(self):
        self.v.latido("a")
        for _ in range(10):
            self.r.pasa(15)
            self.v.latido("a")
            self.assertFalse(self.v.debe_apagar(False))

    def test_al_cerrar_la_ultima_ventana_se_apaga_a_los_pocos_segundos(self):
        self.v.latido("a")
        self.v.latido("b")
        self.v.adios("a")
        self.assertFalse(self.v.debe_apagar(False))   # queda "b"
        self.v.adios("b")
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(escritorio.Vigia.GRACIA - 1)
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(2)
        self.assertTrue(self.v.debe_apagar(False))

    def test_recargar_la_pagina_no_lo_apaga(self):
        self.v.latido("vieja")
        self.v.adios("vieja")
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(1)
        self.v.latido("nueva")                        # la página recargada vuelve a avisar
        self.r.pasa(30)
        self.assertFalse(self.v.debe_apagar(False))

    def test_nunca_se_apaga_con_un_trabajo_en_curso(self):
        self.v.latido("a")
        self.v.adios("a")
        for _ in range(100):                          # media hora de análisis sin ventana
            self.r.pasa(20)
            self.assertFalse(self.v.debe_apagar(True))
        self.assertFalse(self.v.debe_apagar(False))   # terminó: empieza a contar la gracia
        self.r.pasa(escritorio.Vigia.GRACIA + 1)
        self.assertTrue(self.v.debe_apagar(False))

    def test_ventana_colgada_deja_de_contar(self):
        self.v.latido("a")
        self.r.pasa(escritorio.Vigia.VENCE + 1)       # dejó de mandar latidos sin avisar
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(escritorio.Vigia.GRACIA + 1)
        self.assertTrue(self.v.debe_apagar(False))

    def test_iniciar_sesion_fuera_de_bridge_no_lo_apaga(self):
        self.v.latido("a")
        self.v.login()
        self.v.adios("a")                             # la ventana se fue a accounts.spotify.com
        self.r.pasa(300)
        self.assertFalse(self.v.debe_apagar(False))
        self.v.latido("b")                            # volvió de iniciar sesión
        self.v.adios("b")
        self.assertFalse(self.v.debe_apagar(False))   # el vigilante revisa cada segundo
        self.r.pasa(escritorio.Vigia.GRACIA + 1)
        self.assertTrue(self.v.debe_apagar(False))    # ya no se espera el login

    def test_login_abandonado_vence(self):
        self.v.latido("a")
        self.v.login()
        self.v.adios("a")
        self.r.pasa(escritorio.Vigia.LOGIN + 1)
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(escritorio.Vigia.GRACIA + 1)
        self.assertTrue(self.v.debe_apagar(False))

    def test_si_la_ventana_nunca_abre_espera_mas(self):
        self.r.pasa(escritorio.Vigia.GRACIA + 1)
        self.assertFalse(self.v.debe_apagar(False))
        self.r.pasa(escritorio.Vigia.GRACIA_INICIAL)
        self.assertTrue(self.v.debe_apagar(False))

    def test_hilo_vigilante_apaga_y_respeta_trabajo(self):
        apagado = threading.Event()
        trabajando = {"si": True}
        v = escritorio.Vigia()
        v.GRACIA = 0.2
        v.latido("a")
        v.adios("a")
        escritorio.vigilar(v, lambda: trabajando["si"], apagado.set, cada=0.05)
        self.assertFalse(apagado.wait(0.5))           # hay trabajo: no apaga
        trabajando["si"] = False
        self.assertTrue(apagado.wait(2))


# ---------------------------------------------------------------- servidor real en un puerto libre
class ServidorDePrueba(unittest.TestCase):
    def setUp(self):
        self._data, self._cfg = storage.DATA_DIR, server.storage.load_config
        self.tmp = tempfile.mkdtemp(prefix="bridge-test-")
        storage.DATA_DIR = self.tmp
        self.puerto = puerto_libre()
        cfg = json.loads(json.dumps(storage.DEFAULT_CONFIG))
        cfg["puerto"] = self.puerto
        server.storage.load_config = lambda: cfg
        self.app = server.App()
        self.httpd = server.Servidor(("127.0.0.1", self.puerto), server.make_handler(self.app))
        self.hilo = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.hilo.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        storage.DATA_DIR, server.storage.load_config = self._data, self._cfg
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, ruta, body):
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (self.puerto, ruta), json.dumps(body).encode(),
                                   {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


class TestInstanciaUnica(ServidorDePrueba):
    def test_un_segundo_servidor_no_puede_abrir_el_mismo_puerto(self):
        with self.assertRaises(OSError):
            server.Servidor(("127.0.0.1", self.puerto), server.make_handler(self.app))

    def test_reconoce_que_es_bridge(self):
        self.assertTrue(escritorio.bridge_responde(self.puerto, intentos=1))

    def test_otro_programa_en_el_puerto_no_es_bridge(self):
        otro = socket.socket()
        otro.bind(("127.0.0.1", 0))
        otro.listen(1)
        try:
            self.assertFalse(escritorio.bridge_responde(otro.getsockname()[1], intentos=1))
        finally:
            otro.close()

    def test_segundo_arranque_solo_muestra_la_ventana(self):
        mostradas, abiertas = [], []
        orig = (escritorio.mostrar, escritorio.abrir_ventana, escritorio.configurar_registro)
        escritorio.mostrar = lambda url, modo: mostradas.append((url, modo))
        escritorio.abrir_ventana = lambda url, modo: abiertas.append(url)
        escritorio.configurar_registro = lambda **k: None
        try:
            fin = threading.Event()
            threading.Thread(target=lambda: (server.main(modo_app=True), fin.set()), daemon=True).start()
            self.assertTrue(fin.wait(10), "el segundo arranque se quedó corriendo")
        finally:
            escritorio.mostrar, escritorio.abrir_ventana, escritorio.configurar_registro = orig
        self.assertEqual(mostradas, [("http://127.0.0.1:%d/" % self.puerto, True)])
        self.assertEqual(abiertas, [])

    def test_puerto_ocupado_por_otro_programa_avisa(self):
        otro = socket.socket()
        otro.bind(("127.0.0.1", 0))
        otro.listen(1)
        puerto = otro.getsockname()[1]
        avisos = []
        orig = (escritorio.aviso, escritorio.configurar_registro, server.storage.load_config, escritorio.bridge_responde)
        cfg = json.loads(json.dumps(storage.DEFAULT_CONFIG))
        cfg["puerto"] = puerto
        escritorio.aviso = avisos.append
        escritorio.configurar_registro = lambda **k: None
        server.storage.load_config = lambda: cfg
        escritorio.bridge_responde = lambda p: False
        try:
            server.main(modo_app=True)
        finally:
            (escritorio.aviso, escritorio.configurar_registro, server.storage.load_config,
             escritorio.bridge_responde) = orig
            otro.close()
        self.assertEqual(len(avisos), 1)
        self.assertIn("ocupado por otro programa", avisos[0])


class TestEndpoints(ServidorDePrueba):
    def test_latido_y_adios_llegan_al_vigia(self):
        self.app.vigia = escritorio.Vigia()
        self.assertEqual(self.post("/api/latido", {"cliente": "v1"})[0], 200)
        self.assertIn("v1", self.app.vigia.clientes)
        self.post("/api/adios", {"cliente": "v1"})
        self.assertNotIn("v1", self.app.vigia.clientes)

    def test_sin_modo_app_el_latido_no_hace_nada(self):
        self.assertEqual(self.post("/api/latido", {"cliente": "v1"}), (200, {"ok": True, "trabajando": False}))

    def test_iniciar_sesion_avisa_al_vigia(self):
        self.app.vigia = escritorio.Vigia()
        r = urllib.request.Request("http://127.0.0.1:%d/login/spotify" % self.puerto)
        try:
            urllib.request.urlopen(r, timeout=5).read()
        except urllib.error.HTTPError:
            pass
        self.assertGreater(self.app.vigia.login_hasta, 0)

    def test_estado_dice_si_es_modo_app(self):
        with urllib.request.urlopen("http://127.0.0.1:%d/api/estado" % self.puerto, timeout=5) as r:
            self.assertIs(json.loads(r.read())["modo_app"], False)

    def test_cerrar_sin_nada_en_curso_apaga(self):
        self.assertEqual(self.post("/api/cerrar", {})[0], 200)
        self.hilo.join(5)
        self.assertFalse(self.hilo.is_alive(), "el servidor no se apagó")

    def test_cerrar_con_trabajo_en_curso_pide_confirmacion(self):
        job = server.jobs.Job("crear")
        self.app.job = job
        codigo, r = self.post("/api/cerrar", {})
        self.assertEqual((codigo, r.get("en_curso")), (409, True))
        self.assertTrue(self.hilo.is_alive())
        self.assertFalse(job.cancelar)
        # confirmado: se cancela el trabajo y, cuando para, se apaga
        self.assertEqual(self.post("/api/cerrar", {"forzar": True})[0], 200)
        self.assertTrue(job.cancelar)
        time.sleep(1)
        self.assertTrue(self.hilo.is_alive())         # espera a que el trabajo pare
        job.estado = "cancelado"
        self.hilo.join(5)
        self.assertFalse(self.hilo.is_alive())


# ---------------------------------------------------------------- registro, ícono y acceso directo
class TestRegistro(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bridge-log-")
        self.out, self.err, self.max = sys.stdout, sys.stderr, escritorio.LOG_MAX

    def tearDown(self):
        sys.stdout, sys.stderr = self.out, self.err
        escritorio.LOG_MAX = self.max
        for h in list(logging.getLogger("bridge").handlers):
            logging.getLogger("bridge").removeHandler(h)
            h.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_los_mensajes_van_al_archivo(self):
        escritorio.configurar_registro(con_consola=False, carpeta=self.tmp)
        print("Hola desde Bridge ⇄ ñ")
        sys.stderr.write("un error\n")
        sys.stdout, sys.stderr = self.out, self.err
        with open(os.path.join(self.tmp, "bridge.log"), encoding="utf-8") as f:
            texto = f.read()
        self.assertIn("Hola desde Bridge ⇄ ñ", texto)
        self.assertIn("un error", texto)

    def test_no_crece_sin_limite(self):
        escritorio.LOG_MAX = 20 * 1024
        escritorio.configurar_registro(con_consola=False, carpeta=self.tmp)
        for i in range(3000):
            print("línea %05d %s" % (i, "x" * 40))
        sys.stdout, sys.stderr = self.out, self.err
        tam = sum(os.path.getsize(os.path.join(self.tmp, f)) for f in os.listdir(self.tmp))
        self.assertLessEqual(tam, 2 * escritorio.LOG_MAX + 1024)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "bridge.log.1")))


class TestIcono(unittest.TestCase):
    def test_ico_valido_con_todos_los_tamanos(self):
        datos = icono.ico((16, 32, 256))
        reservado, tipo, n = struct.unpack("<HHH", datos[:6])
        self.assertEqual((reservado, tipo, n), (0, 1, 3))
        for i, s in enumerate((16, 32, 256)):
            w, h, _, _, planos, bpp, largo, off = struct.unpack("<BBBBHHII", datos[6 + 16 * i:22 + 16 * i])
            self.assertEqual((w, h, bpp), (s % 256, s % 256, 32))
            self.assertEqual(datos[off:off + 8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack(">II", datos[off + 16:off + 24]), (s, s))

    def test_dibujo(self):
        filas = icono.pixeles(32)
        esquina = filas[0][0:4]
        centro_fondo = filas[4][16 * 4:16 * 4 + 4]
        pilar = filas[19][16 * 4:16 * 4 + 4]          # el pilar del medio (x=33, y=39 del lienzo de 64)
        self.assertEqual(esquina[3], 0)               # esquina redondeada: transparente
        self.assertEqual(tuple(centro_fondo), (0x19, 0x19, 0x19, 255))
        self.assertGreater(pilar[0], 200)             # blanco


@unittest.skipUnless(os.name == "nt", "el acceso directo es de Windows")
class TestAccesoDirecto(unittest.TestCase):
    def test_crea_el_acceso_directo_con_pythonw_e_icono(self):
        tmp = tempfile.mkdtemp(prefix="bridge-lnk-")
        try:
            r = subprocess.run([sys.executable, os.path.join(RAIZ, "crear_acceso_directo.py"), "--carpeta", tmp],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            lnk = os.path.join(tmp, "Bridge.lnk")
            self.assertTrue(os.path.exists(lnk))
            leer = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:L);"
                    "$s.TargetPath; $s.Arguments; $s.WorkingDirectory; $s.IconLocation")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", leer], capture_output=True, text=True,
                                 env=dict(os.environ, L=lnk)).stdout.splitlines()
            destino, args, carpeta, ico = out[:4]
            self.assertTrue(destino.lower().endswith("pythonw.exe"), destino)
            self.assertIn("iniciar.py", args)
            self.assertTrue(args.strip().endswith("--app"))
            self.assertEqual(os.path.normcase(carpeta), os.path.normcase(RAIZ))
            self.assertTrue(ico.lower().startswith(os.path.join(RAIZ, "static", "bridge.ico").lower()))
            self.assertTrue(os.path.exists(os.path.join(RAIZ, "static", "bridge.ico")))
            # volver a crearlo no falla (si lo borras o ya existe)
            r = subprocess.run([sys.executable, os.path.join(RAIZ, "crear_acceso_directo.py"), "--carpeta", tmp],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_encuentra_un_navegador_con_modo_app(self):
        nav = escritorio.buscar_navegador()
        if nav is None:
            self.skipTest("este PC no tiene Edge ni Chrome")
        self.assertTrue(os.path.basename(nav).lower() in ("msedge.exe", "chrome.exe"))


if __name__ == "__main__":
    unittest.main()
