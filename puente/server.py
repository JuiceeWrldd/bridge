"""Servidor local: solo escucha en 127.0.0.1 (tu PC), nunca en la red."""
import json
import os
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, jobs, storage
from .http_util import ApiError
from .spotify import Spotify
from . import tidal as tidal_mod
from .tidal import Tidal

STATIC = os.path.join(storage.BASE_DIR, "static")


class App:
    def __init__(self):
        self.cfg = storage.load_config()
        self.port = int(self.cfg.get("puerto", 8888))
        self.spotify = Spotify(self.cfg["spotify"])
        self.tidal = Tidal(self.cfg["tidal"])
        self.job = None
        self.playlist_names = {}

    def client(self, name):
        return {"spotify": self.spotify, "tidal": self.tidal}.get(name)

    def status(self):
        def info(c):
            return {"configurado": c.configured(), "conectado": c.connected(), "usuario": c.user() if c.connected() else None,
                    "redirect_uri": c.redirect_uri}
        return {
            "version": __version__,
            "spotify": info(self.spotify),
            "tidal": info(self.tidal),
            "trabajo": self.job.snapshot(with_result=False) if self.job else None,
        }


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

            # los regresos de inicio de sesión pueden llegar por localhost o 127.0.0.1
            if path.startswith("/callback/"):
                provider = path.split("/")[2]
                c = app.client(provider)
                if not c:
                    return self._send(404, {"error": "no existe"})
                try:
                    c.handle_callback(query)
                except (ValueError, ApiError) as e:
                    return self._page("No se pudo conectar %s" % provider.capitalize(), str(e))
                return self._redirect("http://127.0.0.1:%d/" % app.port)

            if not self._host_ok():
                return self._send(403, {"error": "host no permitido"})

            if path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path.startswith("/login/"):
                c = app.client(path.split("/")[2])
                if not c:
                    return self._send(404, {"error": "no existe"})
                if not c.configured():
                    return self._page("Falta configurar", "Pon el Client ID de %s en config.json y reinicia la app." % c.name)
                return self._redirect(c.login_url())
            if path == "/api/estado":
                return self._send(200, app.status())
            if path == "/api/spotify/playlists":
                try:
                    pls = app.spotify.playlists()
                except ApiError as e:
                    return self._send(502, {"error": jobs._friendly(e)})
                app.playlist_names = {p["id"]: p["nombre"] for p in pls}
                links = storage.load_links()
                for p in pls:
                    link = links.get(p["id"])
                    p["vinculo"] = {"nombre": link.get("nombre", ""), "tidal_id": link["tidal_id"]} if link else None
                return self._send(200, {"playlists": pls})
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

            if path == "/api/analizar":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                ids = [i for i in body.get("playlists", []) if isinstance(i, str)]
                if not ids:
                    return self._send(400, {"error": "Elige al menos una playlist"})
                app.job = jobs.start_analyze(app.spotify, app.tidal, ids, app.playlist_names)
                return self._send(200, {"ok": True})
            if path == "/api/crear":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                pls = []
                for p in body.get("playlists", []):
                    ids = [str(t) for t in p.get("tidal_ids", []) if t]
                    name = str(p.get("nombre") or "").strip()
                    destino = None
                    if p.get("destino"):
                        destino = tidal_mod.playlist_id_from_text(str(p["destino"]))
                        if not destino:
                            return self._send(400, {"error": "El enlace de Tidal de «%s» no es válido. "
                                                             "Cópialo desde Tidal con Compartir → Copiar enlace." % name})
                    if name and (ids or destino):
                        pls.append({"nombre": name, "descripcion": str(p.get("descripcion") or ""),
                                    "publica": bool(p.get("publica")), "tidal_ids": ids,
                                    "spotify_id": str(p.get("spotify_id") or "") or None,
                                    "destino": destino, "nombre_destino": str(p.get("nombre_destino") or "")})
                if not pls:
                    return self._send(400, {"error": "No hay canciones para pasar"})
                app.job = jobs.start_create(app.tidal, pls)
                return self._send(200, {"ok": True})
            if path == "/api/borrar":
                if busy:
                    return self._send(409, {"error": "Ya hay un proceso en curso"})
                destino = tidal_mod.playlist_id_from_text(str(body.get("destino") or ""))
                items = [{"id": str(it.get("id")), "item_id": str(it.get("item_id"))}
                         for it in body.get("items", []) if it.get("id") and it.get("item_id")]
                if not destino or not items:
                    return self._send(400, {"error": "No hay canciones para quitar"})
                app.job = jobs.start_remove(app.tidal, destino, str(body.get("nombre") or "la playlist"), items)
                return self._send(200, {"ok": True})
            if path == "/api/desvincular":
                storage.remove_link(str(body.get("spotify_id") or ""))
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


def main():
    app = App()
    httpd = ThreadingHTTPServer(("127.0.0.1", app.port), make_handler(app))
    url = "http://127.0.0.1:%d/" % app.port
    print("Bridge v%s está corriendo en %s  (cierra esta ventana para apagarlo)" % (__version__, url))
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nApagando…")
