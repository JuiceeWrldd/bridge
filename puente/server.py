"""Servidor local: solo escucha en 127.0.0.1 (tu PC), nunca en la red."""
import json
import os
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, escritorio, jobs, storage
from .http_util import ApiError
from .plataformas import PROXIMAMENTE, TITULOS, parejas, servicios
from .spotify import Spotify
from .tidal import Tidal
from .youtube import YouTube

STATIC = os.path.join(storage.BASE_DIR, "static")


class App:
    def __init__(self):
        self.cfg = storage.load_config()
        self.port = int(self.cfg.get("puerto", 8888))
        self.spotify = Spotify(self.cfg["spotify"])
        self.tidal = Tidal(self.cfg["tidal"])
        self.youtube = YouTube(self.cfg["youtube"])
        self.job = None
        self.dirs = parejas(self.spotify, self.tidal, self.youtube)
        self.playlist_names = {d: {} for d in self.dirs}
        self.totales = {d: {} for d in self.dirs}  # cuántos videos tiene cada playlist (para estimar el cupo)
        self.modo_app = False
        self.vigia = None  # solo en modo app: apaga el servidor al cerrar la ventana

    def trabajando(self):
        return bool(self.job and self.job.estado == "corriendo")

    def client(self, name):
        return {"spotify": self.spotify, "tidal": self.tidal, "youtube": self.youtube}.get(name)

    def status(self):
        def info(c):
            return {"configurado": c.configured(), "conectado": c.connected(), "usuario": c.user() if c.connected() else None,
                    "redirect_uri": c.redirect_uri, "vencida": c.vencida()}
        sp = info(self.spotify)
        sp["puede_escribir"] = self.spotify.connected() and self.spotify.can_write()
        yt = info(self.youtube)
        yt["cuota"] = self.youtube.cuota.estado()
        return {
            "version": __version__,
            "modo_app": self.modo_app,
            "spotify": sp,
            "tidal": info(self.tidal),
            "youtube": yt,
            "direcciones": sorted(self.dirs),
            "proximamente": PROXIMAMENTE,
            "trabajo": self.job.snapshot(with_result=False) if self.job else None,
        }

    def falta_conectar(self, d):
        """Texto de error si alguna de las dos plataformas de la dirección no está conectada (o None)."""
        for nombre in servicios(d):
            c = self.client(nombre)
            if not c.connected():
                t = TITULOS[nombre]
                if c.vencida():
                    return "La sesión de %s venció. Pulsa «Reconectar» en %s (paso 1)." % (t, t)
                return "Conecta %s en el paso 1 para usar esta dirección." % t
        return None

    def falta_cupo(self, d, totales):
        """Si la dirección lee de YouTube y el cupo de hoy no alcanza para leer esas playlists, el aviso."""
        origen = self.dirs[d][0]
        if not hasattr(origen, "costo"):
            return None
        necesita = sum(origen.costo(t) for t in totales)
        est = self.youtube.cuota.estado()
        if necesita <= est["restante"]:
            return None
        return ("Leer esas playlists de YouTube gasta unas %d unidades del cupo diario y hoy quedan %d de %d. "
                "Elige menos playlists o espera a que Google renueve el cupo (a las %s de tu PC)."
                % (necesita, est["restante"], est["limite"], est["renueva"]))


def _vinculo(link):
    if not link:
        return None
    return {"nombre": link.get("nombre", ""), "destino_id": link["destino_id"], "actualizado": link.get("actualizado"),
            "repetidas": bool(link.get("repetidas"))}


def _fuente(f, i):
    """De dónde viene una canción en la playlist original (para listar las repetidas)."""
    f = f if isinstance(f, dict) else {}
    try:
        n = int(f.get("n", i))
    except (TypeError, ValueError):
        n = i
    arts = f.get("artistas") if isinstance(f.get("artistas"), list) else []
    return {"n": n, "titulo": str(f.get("titulo") or "")[:200], "artistas": [str(a)[:100] for a in arts[:10]]}


def make_handler(app):
    allowed_hosts = {"127.0.0.1:%d" % app.port, "localhost:%d" % app.port}

    class Handler(BaseHTTPRequestHandler):
        server_version = "Bridge/" + __version__

        def log_message(self, fmt, *args):  # silencio en consola salvo errores
            pass

        # ---------- utilidades ----------
        def _host_ok(self):
            return (self.headers.get("Host") or "") in allowed_hosts

        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            data = body if isinstance(body, bytes) else (
                json.dumps(body, ensure_ascii=False).encode("utf-8") if not isinstance(body, str) else body.encode("utf-8"))
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, url):
            self.send_response(302)
            self.send_header("Location", url)
            self.end_headers()

        def _page(self, title, text):
            html = ("<!doctype html><meta charset=utf-8><title>%s</title>"
                    "<body style='font-family:system-ui;max-width:560px;margin:60px auto;line-height:1.5'>"
                    "<h2>%s</h2><p>%s</p><p><a href='http://127.0.0.1:%d/'>Volver a la app</a></p>"
                    % (title, title, text, app.port))
            self._send(200, html, "text/html; charset=utf-8")

        def _json_body(self):
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                raise ValueError("Se esperaba JSON")
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

        # ---------- GET ----------
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = dict(urllib.parse.parse_qsl(parsed.query))

            # los regresos de inicio de sesión pueden llegar por localhost o 127.0.0.1.
            # Google (YouTube) vuelve a la raíz, http://127.0.0.1:8888/?state=…&code=…
            c = None
            if path.startswith("/callback/"):
                c = app.client(path.split("/")[2])
                if not c:
                    return self._send(404, {"error": "no existe"})
            elif path == "/" and query.get("state") and app.youtube.es_mi_estado(query["state"]):
                c = app.youtube
            if c:
                titulo = getattr(c, "titulo", "") or c.name.capitalize()
                try:
                    c.handle_callback(query)
                except (ValueError, ApiError) as e:
                    return self._page("No se pudo conectar %s" % titulo, getattr(e, "mensaje", None) or str(e))
                return self._redirect("http://127.0.0.1:%d/" % app.port)

            if not self._host_ok():
                return self._send(403, {"error": "host no permitido"})

            if path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path.startswith("/login/"):
                if app.vigia:
                    app.vigia.login()  # la ventana sale a Spotify/Tidal un rato: no apagar
                c = app.client(path.split("/")[2])
                if not c:
                    return self._send(404, {"error": "no existe"})
                if not c.configured():
                    que = "el Client ID y el Client secret" if c.name in ("youtube", "tidal") else "el Client ID"
                    return self._page("Falta configurar", "Pon %s de %s en config.json y reinicia la app."
                                      % (que, TITULOS.get(c.name, c.name)))
                return self._redirect(c.login_url())
            if path == "/api/estado":
                return self._send(200, app.status())
            if path == "/api/playlists":
                d = query.get("dir", "s2t")
                if d in PROXIMAMENTE:
                    return self._send(400, {"error": PROXIMAMENTE[d]})
                if d not in app.dirs:
                    return self._send(400, {"error": "dirección no válida"})
                falta = app.falta_conectar(d)
                if falta:
                    return self._send(400, {"error": falta})
                origen = app.dirs[d][0]
                aviso = None
                try:
                    pls = origen.playlists()
                except ApiError as e:
                    if not hasattr(origen, "info_por_enlace") or e.detener:
                        return self._send(502, {"error": jobs._friendly(e)})
                    pls = []  # sin la lista igual se puede pegar el enlace de una playlist
                    aviso = ("No pude leer tu lista de playlists de %s (%s). Pega el enlace de la que quieras pasar."
                             % (origen.nombre, jobs._friendly(e)[:160]))
                # las que se pegaron por enlace en esta sesión siguen apareciendo
                vistos = {p["id"] for p in pls}
                for pid, extra in app.playlist_names[d].items():
                    if isinstance(extra, dict) and pid not in vistos:
                        pls.append(dict(extra))
                for p in pls:
                    if not isinstance(app.playlist_names[d].get(p["id"]), dict):
                        app.playlist_names[d][p["id"]] = p["nombre"]
                    app.totales[d][p["id"]] = p.get("total")
                links = storage.load_links(d)
                for p in pls:
                    p["vinculo"] = _vinculo(links.get(p["id"]))
                # "Actualizar todas" usa todos los vínculos guardados, aparezcan o no en la lista
                return self._send(200, {"playlists": pls, "aviso": aviso, "vinculadas": len(links)})
            if path == "/api/trabajo":
                return self._send(200, app.job.snapshot() if app.job else {"estado": "ninguno"})
            return self._send(404, {"error": "no encontrado"})

        # ---------- POST ----------
        def do_POST(self):
            if not self._host_ok():
                return self._send(403, {"error": "host no permitido"})
            try:
                body = self._json_body()
            except ValueError as e:
                return self._send(400, {"error": str(e)})
            path = urllib.parse.urlparse(self.path).path
            busy = app.job and app.job.estado == "corriendo"

            sin_direccion = path in ("/api/latido", "/api/adios", "/api/cerrar", "/api/cancelar", "/api/desconectar")
            d = body.get("direccion", "s2t")
            if d in PROXIMAMENTE and not sin_direccion:
                return self._send(400, {"error": PROXIMAMENTE[d]})
            if d not in app.dirs and not sin_direccion:
                return self._send(400, {"error": "dirección no válida"})
            origen, destino = app.dirs.get(d) or app.dirs["s2t"]
            if path in ("/api/playlist-por-enlace", "/api/buscar", "/api/analizar", "/api/actualizar-todas",
                        "/api/crear", "/api/borrar"):
                falta = app.falta_conectar(d)
                if falta:
                    return self._send(400, {"error": falta})

            if path == "/api/playlist-por-enlace":  # orígenes que lo permiten: Tidal y YouTube
                if not hasattr(origen, "info_por_enlace"):
                    return self._send(400, {"error": "Con %s como origen, la lista ya trae todas tus playlists." % origen.nombre})
                try:
                    info = origen.info_por_enlace(str(body.get("enlace") or ""))
                except ApiError as e:
                    if e.mensaje:
                        return self._send(404 if e.status in (403, 404) else 400 if e.status == 400 else 502,
                                          {"error": jobs._friendly(e)})
                    if e.status in (403, 404):
                        return self._send(404, {"error": "No encontré esa playlist en %s, o no es pública ni tuya." % origen.nombre})
                    return self._send(502, {"error": jobs._friendly(e)})
                if not info:
                    return self._send(400, {"error": origen.ayuda_enlace})
                app.playlist_names[d][info["id"]] = info  # se recuerda con sus datos para la lista
                app.totales[d][info["id"]] = info.get("total")
                link = storage.load_links(d).get(info["id"])
                info = dict(info, vinculo=_vinculo(link))
                return self._send(200, {"playlist": info})
            if path == "/api/buscar":  # búsqueda a mano desde la revisión
                q = str(body.get("q") or "").strip()[:200]
                if not q:
                    return self._send(400, {"error": "Escribe qué buscar"})
                try:
                    cands = destino.search(q)
                except ApiError as e:
                    return self._send(502, {"error": jobs._friendly(e)})
                return self._send(200, {"canciones": cands[:10]})
            if path == "/api/analizar":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                ids = [i for i in body.get("playlists", []) if isinstance(i, str)]
                if not ids:
                    return self._send(400, {"error": "Elige al menos una playlist"})
                if d.endswith("2s") and not app.spotify.can_write():
                    return self._send(400, {"error": "Para pasar a Spotify, Bridge necesita permiso para crear playlists. "
                                                     "Desconecta Spotify y vuelve a conectarlo (arriba, paso 1)."})
                sin_cupo = app.falta_cupo(d, [app.totales[d].get(i) for i in ids])
                if sin_cupo:
                    return self._send(400, {"error": sin_cupo})
                names = {k: (v["nombre"] if isinstance(v, dict) else v) for k, v in app.playlist_names[d].items()}
                app.job = jobs.start_analyze(d, origen, destino, ids, names)
                return self._send(200, {"ok": True})
            if path == "/api/actualizar-todas":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                links = storage.load_links(d)
                if not links:
                    return self._send(400, {"error": "No tienes playlists vinculadas en esta dirección"})
                if d.endswith("2s") and not app.spotify.can_write():
                    return self._send(400, {"error": "Para pasar a Spotify, Bridge necesita permiso para crear playlists. "
                                                     "Desconecta Spotify y vuelve a conectarlo (arriba, paso 1)."})
                sin_cupo = app.falta_cupo(d, [app.totales[d].get(i) for i in links])
                if sin_cupo:
                    return self._send(400, {"error": sin_cupo})
                names = {k: (v["nombre"] if isinstance(v, dict) else v) for k, v in app.playlist_names[d].items()}
                app.job = jobs.start_update_all(d, origen, destino, names)
                return self._send(200, {"ok": True})
            if path == "/api/crear":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                pls = []
                for p in body.get("playlists", []):
                    crudos = p.get("ids", []) or []
                    fuentes_in = p.get("fuentes") if isinstance(p.get("fuentes"), list) else []
                    if len(fuentes_in) != len(crudos):
                        fuentes_in = [None] * len(crudos)
                    ids, fuentes = [], []
                    for i, (t, f) in enumerate(zip(crudos, fuentes_in)):
                        if not t:
                            continue
                        ids.append(str(t))
                        fuentes.append(_fuente(f, i))
                    name = str(p.get("nombre") or "").strip()
                    destino_id = None
                    if p.get("destino"):
                        destino_id = destino.parse_id(str(p["destino"]))
                        if not destino_id:
                            return self._send(400, {"error": "El enlace de %s de «%s» no es válido. "
                                                             "Cópialo desde %s con Compartir → Copiar enlace."
                                                             % (destino.nombre, name, destino.nombre)})
                    if name and (ids or destino_id):
                        pls.append({"nombre": name, "publica": bool(p.get("publica")), "ids": ids,
                                    "fuentes": fuentes, "repetidas": bool(p.get("repetidas")),
                                    "origen_id": str(p.get("origen_id") or "") or None,
                                    "destino_id": destino_id, "nombre_destino": str(p.get("nombre_destino") or "")})
                if not pls:
                    return self._send(400, {"error": "No hay canciones para pasar"})
                app.job = jobs.start_create(d, destino, pls)
                return self._send(200, {"ok": True})
            if path == "/api/borrar":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                if not destino.puede_quitar:
                    return self._send(400, {"error": "Quitar canciones aún no está disponible en %s" % destino.nombre})
                destino_id = destino.parse_id(str(body.get("destino") or ""))
                items = [{"id": str(it.get("id")), "item_id": str(it.get("item_id"))}
                         for it in body.get("items", []) if it.get("id") and it.get("item_id")]
                if not destino_id or not items:
                    return self._send(400, {"error": "No hay canciones para quitar"})
                app.job = jobs.start_remove(d, destino, destino_id, str(body.get("nombre") or "la playlist"), items)
                return self._send(200, {"ok": True})
            if path == "/api/desvincular":
                storage.remove_link(d, str(body.get("origen_id") or ""))
                return self._send(200, {"ok": True})
            if path == "/api/latido":  # cada ventana abierta avisa que sigue ahí
                if app.vigia:
                    app.vigia.latido(body.get("cliente") or "?")
                return self._send(200, {"ok": True, "trabajando": app.trabajando()})
            if path == "/api/adios":  # la ventana se cerró o recargó
                if app.vigia:
                    app.vigia.adios(body.get("cliente") or "?")
                return self._send(200, {"ok": True})
            if path == "/api/cerrar":  # botón "Cerrar Bridge"
                if app.trabajando() and not body.get("forzar"):
                    return self._send(409, {"error": "Hay un proceso en curso", "en_curso": True})
                job = app.job if app.trabajando() else None
                if job:
                    job.cancelar = True
                print("Cerrando Bridge desde el botón «Cerrar Bridge».")
                threading.Thread(target=_cerrar, args=(self.server, job), daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/cancelar":
                if app.job:
                    app.job.cancelar = True
                return self._send(200, {"ok": True})
            if path == "/api/desconectar":
                c = app.client(body.get("servicio", ""))
                if c:
                    c.disconnect()
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "no encontrado"})

    return Handler


def _cerrar(httpd, job, espera_max=15):
    """Apaga el servidor. Si había un trabajo, se le pidió cancelar: se le dan unos segundos para parar."""
    fin = time.time() + espera_max
    time.sleep(0.5)  # que alcance a salir la respuesta
    while job and job.estado == "corriendo" and time.time() < fin:
        time.sleep(0.2)
    httpd.shutdown()


class Servidor(ThreadingHTTPServer):
    """En Windows, SO_REUSEADDR deja que DOS programas abran el mismo puerto. Bridge pide el puerto
    en exclusiva: así un segundo Bridge falla al arrancar y solo trae la ventana del primero."""
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def main(modo_app=False):
    """modo_app=True: el acceso directo (pythonw, sin consola, ventana tipo app y apagado automático).
    modo_app=False: iniciar.bat, como siempre (consola y navegador por defecto)."""
    escritorio.configurar_registro(con_consola=not modo_app)
    app = App()
    app.modo_app = modo_app
    url = "http://127.0.0.1:%d/" % app.port
    try:
        httpd = Servidor(("127.0.0.1", app.port), make_handler(app))
    except OSError as e:
        if escritorio.bridge_responde(app.port):
            print("Bridge ya está corriendo en %s; no arranco otro." % url)
            escritorio.mostrar(url, modo_app)
            return
        escritorio.aviso("No pude abrir Bridge: el puerto %d está ocupado por otro programa (%s).\n\n"
                         "Cierra ese programa o cambia \"puerto\" en config.json (y las redirect URI)." % (app.port, e))
        return
    if modo_app:
        app.vigia = escritorio.Vigia()
        escritorio.vigilar(app.vigia, app.trabajando, httpd.shutdown)
        print("Bridge v%s está corriendo en %s (modo app: se apaga solo al cerrar la ventana)" % (__version__, url))
    else:
        print("Bridge v%s está corriendo en %s  (cierra esta ventana para apagarlo)" % (__version__, url))
    threading.Timer(0.8, lambda: escritorio.abrir_ventana(url, modo_app)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nApagando…")
    finally:
        httpd.server_close()
    print("Bridge se cerró.")
