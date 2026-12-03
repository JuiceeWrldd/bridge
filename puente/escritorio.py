"""Bridge como app de escritorio en Windows: ventana sin pestañas, una sola instancia,
registro en data/bridge.log y apagado automático al cerrar la ventana.

Todo con la librería estándar. Lo que es solo de Windows (registro, ventanas, cuadros de aviso)
se importa dentro de cada función, para que el resto se pueda probar en cualquier sistema.
"""
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from . import storage

TITULO_VENTANA = "Bridge · Spotify"  # el <title> de static/index.html empieza así
LOG_MAX = 512 * 1024                 # data/bridge.log rota a los 512 KB y guarda 1 copia anterior


# ------------------------------------------------------------------ registro
class _AlRegistro:
    """Reemplaza sys.stdout / sys.stderr: cada línea va a data/bridge.log (y a la consola, si hay)."""

    def __init__(self, logger, nivel, consola):
        self.logger, self.nivel, self.consola = logger, nivel, consola
        self.buf = ""
        self.lock = threading.Lock()
        self.dentro = threading.local()  # evita bucles si escribir el registro falla

    def write(self, texto):
        if self.consola is not None:
            try:
                self.consola.write(texto)
            except Exception:  # noqa
                pass
        if getattr(self.dentro, "si", False):
            return len(texto)
        self.dentro.si = True
        try:
            with self.lock:
                self.buf += texto
                lineas = self.buf.split("\n")
                self.buf = lineas.pop()
            for linea in lineas:
                if linea.strip():
                    self.logger.log(self.nivel, linea.rstrip())
        finally:
            self.dentro.si = False
        return len(texto)

    def flush(self):
        if self.consola is not None:
            try:
                self.consola.flush()
            except Exception:  # noqa
                pass

    def isatty(self):
        return False


def configurar_registro(con_consola, carpeta=None):
    """Manda lo que antes salía en la consola a data/bridge.log, con tamaño limitado.
    con_consola=True (iniciar.bat) además lo sigue mostrando en la ventana negra."""
    carpeta = carpeta or storage.DATA_DIR
    os.makedirs(carpeta, exist_ok=True)
    logger = logging.getLogger("bridge")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
        h.close()
    h = logging.handlers.RotatingFileHandler(os.path.join(carpeta, "bridge.log"), maxBytes=LOG_MAX,
                                             backupCount=1, encoding="utf-8", delay=True)
    h.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(h)
    sys.stdout = _AlRegistro(logger, logging.INFO, sys.__stdout__ if con_consola else None)
    sys.stderr = _AlRegistro(logger, logging.ERROR, sys.__stderr__ if con_consola else None)
    return logger


# ------------------------------------------------------------------ instancia única
def bridge_responde(puerto, intentos=3, espera=0.7):
    """¿Lo que escucha en el puerto es Bridge? (para no arrancar un segundo servidor)."""
    url = "http://127.0.0.1:%d/api/estado" % puerto
    for i in range(intentos):
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                return "version" in json.loads(r.read().decode("utf-8"))
        except Exception:  # noqa: puede estar arrancando; se reintenta
            if i + 1 < intentos:
                time.sleep(espera)
    return False


def traer_ventana(titulo=TITULO_VENTANA):
    """Si la ventana de Bridge ya está abierta, la restaura y la pone al frente (solo Windows)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        hallada = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cada(hwnd, _):
            if user32.IsWindowVisible(hwnd):
                n = user32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    user32.GetWindowTextW(hwnd, buf, n + 1)
                    if titulo in buf.value:
                        hallada.append(hwnd)
                        return False
            return True
        user32.EnumWindows(cada, 0)
        if not hallada:
            return False
        if user32.IsIconic(hallada[0]):
            user32.ShowWindow(hallada[0], 9)  # SW_RESTORE
        user32.SetForegroundWindow(hallada[0])
        return True
    except Exception:  # noqa
        return False


# ------------------------------------------------------------------ ventana tipo app
def buscar_navegador():
    """Ruta de Edge o Chrome (los dos tienen modo app). None si no hay ninguno."""
    if os.name != "nt":
        return None
    candidatos = []
    try:
        import winreg
        for exe in ("msedge.exe", "chrome.exe"):
            for raiz in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(raiz, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\%s" % exe) as k:
                        candidatos.append(winreg.QueryValue(k, None))
                except OSError:
                    pass
    except ImportError:
        pass
    for var in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(var)
        if base:
            candidatos.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
            candidatos.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for c in candidatos:
        c = (c or "").strip('"')
        if c and os.path.isfile(c):
            return c
    return None


def abrir_ventana(url, modo_app):
    """modo_app: ventana propia de Edge/Chrome, sin pestañas ni barra de direcciones.
    Si no hay ninguno (o es iniciar.bat), el navegador por defecto, como siempre."""
    if modo_app:
        nav = buscar_navegador()
        if nav:
            try:
                flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                subprocess.Popen([nav, "--app=" + url, "--window-size=1180,860"], close_fds=True,
                                 creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print("Ventana abierta con %s" % os.path.basename(nav))
                return "app"
            except OSError as e:
                print("No pude abrir %s en modo app (%s); uso el navegador por defecto." % (nav, e))
        else:
            print("No encontré Edge ni Chrome; uso el navegador por defecto.")
    webbrowser.open(url)
    return "navegador"


def mostrar(url, modo_app):
    """Bridge ya estaba corriendo: trae su ventana o abre una nueva."""
    if traer_ventana():
        print("Bridge ya estaba abierto: traje su ventana al frente.")
        return "traida"
    return abrir_ventana(url, modo_app)


def aviso(texto, titulo="Bridge"):
    """Cuadro de aviso de Windows (sin consola no hay otra forma de avisar)."""
    print(texto)
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, texto, titulo, 0x10)
        except Exception:  # noqa
            pass


# ------------------------------------------------------------------ apagado automático
class Vigia:
    """Decide cuándo apagar el servidor en modo app.

    Cada ventana de Bridge manda un latido cada 15 s y avisa al cerrarse. Bridge se apaga cuando
    no queda ninguna ventana durante GRACIA segundos, pero nunca mientras haya un trabajo en curso
    ni mientras inicias sesión en Spotify o Tidal (la ventana sale de Bridge por un rato).
    """
    GRACIA = 8             # segundos sin ventanas antes de apagar
    GRACIA_INICIAL = 120   # si nunca llegó a abrirse una ventana
    VENCE = 180            # un latido más viejo ya no cuenta (ventana colgada o minimizada mucho rato)
    LOGIN = 600            # tiempo máximo para iniciar sesión fuera de Bridge

    def __init__(self, reloj=time.monotonic):
        self.reloj = reloj
        self.inicio = reloj()
        self.clientes = {}
        self.vista = False
        self.login_hasta = 0
        self.libre_desde = None
        self.lock = threading.Lock()

    def latido(self, cliente):
        with self.lock:
            self.clientes[str(cliente)[:64]] = self.reloj()
            self.vista = True
            self.login_hasta = 0  # volvió a Bridge

    def adios(self, cliente):
        with self.lock:
            self.clientes.pop(str(cliente)[:64], None)

    def login(self):
        with self.lock:
            self.login_hasta = self.reloj() + self.LOGIN

    def debe_apagar(self, trabajando):
        with self.lock:
            ahora = self.reloj()
            self.clientes = {c: t for c, t in self.clientes.items() if ahora - t < self.VENCE}
            if trabajando or self.clientes or ahora < self.login_hasta:
                self.libre_desde = None
                return False
            if self.libre_desde is None:
                self.libre_desde = ahora
            if not self.vista:
                return ahora - self.inicio >= self.GRACIA_INICIAL
            return ahora - self.libre_desde >= self.GRACIA


def vigilar(vigia, trabajando, apagar, cada=1.0, parar=None):
    """Hilo que revisa cada segundo si toca apagar. trabajando() dice si hay un trabajo en curso."""
    def bucle():
        while not (parar and parar.is_set()):
            time.sleep(cada)
            try:
                ocupado = bool(trabajando())
            except Exception:  # noqa
                ocupado = True
            if vigia.debe_apagar(ocupado):
                print("No queda ninguna ventana de Bridge abierta: apago el servidor.")
                apagar()
                return
    t = threading.Thread(target=bucle, daemon=True)
    t.start()
    return t
