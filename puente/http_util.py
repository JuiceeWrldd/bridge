"""Peticiones HTTP con reintentos, respeto de límites (429) y ritmo por servidor.

Solo usa la librería estándar de Python: no hay que instalar nada.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


class ApiError(Exception):
    def __init__(self, status, body, url, mensaje=None, detener=False):
        self.status = status
        self.body = body or ""
        self.url = url
        self.mensaje = mensaje   # texto ya listo para mostrarle a la persona (si lo hay)
        self.detener = detener   # True: es de la cuenta o del cupo, no de una playlist; las demás fallarían igual
        super().__init__("HTTP %s en %s: %s" % (status, url.split("?")[0], self.body[:400]))


_pace_lock = threading.Lock()
_last_call = {}  # host -> instante de la última llamada


def _pace(host, min_interval):
    if not min_interval:
        return
    with _pace_lock:
        now = time.monotonic()
        wait = _last_call.get(host, 0) + min_interval - now
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()


def build_url(url, params=None):
    if not params:
        return url
    query = urllib.parse.urlencode(params, doseq=True, safe="[],:")
    return url + ("&" if "?" in url else "?") + query


def request(method, url, headers=None, params=None, json_body=None, form=None,
            max_retries=6, min_interval=0.0, timeout=30):
    """Hace la petición y devuelve el JSON (o None si la respuesta viene vacía)."""
    full_url = build_url(url, params)
    host = urllib.parse.urlparse(full_url).netloc
    hdrs = dict(headers or {})
    data = None
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"

    attempt = 0
    while True:
        attempt += 1
        _pace(host, min_interval)
        req = urllib.request.Request(full_url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if not raw:
                    return None
                try:
                    return json.loads(raw.decode("utf-8"))
                except ValueError:
                    return None
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", "replace")
            except Exception:
                pass
            if e.code == 429 and attempt <= max_retries:
                retry_after = e.headers.get("Retry-After")
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = 2.0 * attempt
                time.sleep(min(max(delay, 1.0), 60.0))
                continue
            if 500 <= e.code < 600 and attempt <= max_retries:
                time.sleep(min(2 ** attempt, 30))
                continue
            raise ApiError(e.code, body, full_url)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt <= max_retries:
                time.sleep(min(2 ** attempt, 30))
                continue
            raise ApiError(0, "Sin conexión: %s" % e, full_url)
