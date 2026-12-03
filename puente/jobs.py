"""Trabajos en segundo plano: analizar (emparejar) y crear playlists en Tidal."""
import threading
import time
import traceback

from . import matcher, storage
from .http_util import ApiError
from .spotify import LIKED_ID


class Job:
    def __init__(self, kind):
        self.kind = kind  # analizar | crear
        self.estado = "corriendo"  # corriendo | listo | error | cancelado
        self.fase = ""
        self.hechas = 0
        self.total = 0
        self.log = []
        self.resultado = None
        self.error = None
        self.cancelar = False
        self.busqueda_fallas = 0
        self.inicio = time.time()
        self.lock = threading.Lock()

    def msg(self, text):
        with self.lock:
            self.log.append(time.strftime("%H:%M:%S ") + text)
            self.log = self.log[-200:]

    def snapshot(self, with_result=True):
        with self.lock:
            return {
                "tipo": self.kind, "estado": self.estado, "fase": self.fase,
                "hechas": self.hechas, "total": self.total, "log": list(self.log[-40:]),
                "error": self.error,
                "resultado": self.resultado if (with_result and self.estado == "listo") else None,
            }


def _run(job, fn):
    def target():
        try:
            fn(job)
            if job.cancelar:
                job.estado = "cancelado"
            else:
                job.estado = "listo"
        except ApiError as e:
            job.error = _friendly(e)
            job.msg("Error: " + job.error)
            job.estado = "error"
        except Exception as e:  # noqa
            job.error = "Error inesperado: %s" % e
            job.msg(traceback.format_exc()[-800:])
            job.estado = "error"
    threading.Thread(target=target, daemon=True).start()
    return job


def _friendly(e):
    if e.status == 401:
        return "La sesión venció o no tiene permiso. Desconecta y vuelve a conectar. (%s)" % e.body[:200]
    if e.status == 403:
        return ("El servicio negó el acceso (403). En Spotify, revisa que tu cuenta esté agregada en "
                "'User Management' del Dashboard. Detalle: %s" % e.body[:300])
    if e.status == 0:
        return "No hay conexión a internet o el servicio no responde."
    return str(e)


# ------------------------------------------------------------------ analizar
def start_analyze(spotify, tidal, playlist_ids, names):
    job = Job("analizar")

    def work(job):
        cache = storage.MatchCache()
        result = []
        # 1. leer canciones de Spotify
        job.fase = "Leyendo canciones de Spotify"
        sources = []
        for pid in playlist_ids:
            if job.cancelar:
                return
            name = names.get(pid, pid)
            job.msg("Leyendo «%s»…" % name)
            tracks = spotify.playlist_tracks(pid)
            sources.append((pid, name, tracks))
            job.msg("  %d elementos" % len(tracks))
        all_tracks = [t for _, _, ts in sources for t in ts if t["tipo"] == "track"]
        job.total = len(all_tracks)
        job.hechas = 0

        # 2. buscar por ISRC en lote (rápido y exacto)
        job.fase = "Buscando en Tidal por código ISRC"
        pending_isrc = sorted({t["isrc"] for t in all_tracks
                               if t["isrc"] and not cache.get(_key(t))})
        by_isrc = {}
        for i in range(0, len(pending_isrc), 20):
            if job.cancelar:
                return
            by_isrc.update(tidal.tracks_by_isrc(pending_isrc[i:i + 20]))
            job.msg("ISRC: %d / %d consultados" % (min(i + 20, len(pending_isrc)), len(pending_isrc)))

        # 3. clasificar cada canción; las que fallen por ISRC se buscan por texto
        job.fase = "Emparejando canciones"
        memo = {}
        for pid, name, tracks in sources:
            items = []
            for n, src in enumerate(tracks):
                if job.cancelar:
                    return
                items.append(_match_one(src, n, tidal, cache, by_isrc, memo, job))
            counts = {c: sum(1 for x in items if x["color"] == c) for c in (matcher.VERDE, matcher.AMARILLO, matcher.ROJO)}
            result.append({"id": pid, "nombre": name, "canciones": items, "conteo": counts})
            job.msg("«%s»: %d verdes, %d amarillas, %d rojas" % (
                name, counts["verde"], counts["amarillo"], counts["rojo"]))
            cache.save()
        cache.save()
        job.resultado = {"playlists": result}

    return _run(job, work)


def _key(t):
    return t.get("id") or "%s|%s" % ("/".join(t["artistas"]), t["titulo"])


def _match_one(src, n, tidal, cache, by_isrc, memo, job):
    item = {"n": n, "spotify": src, "color": matcher.ROJO, "tidal": None, "puntaje": 0,
            "motivos": [], "incluir": False}
    if src["tipo"] == "local":
        item["motivos"] = ["Es un archivo local de tu PC; no existe en catálogos"]
        return item
    if src["tipo"] != "track":
        item["motivos"] = ["No es una canción (podcast o elemento no disponible)"]
        return item

    key = _key(src)
    if key in memo:
        job.hechas += 1
        return dict(memo[key], n=n)

    cached = cache.get(key)
    if cached:
        item.update(cached)
        item["n"] = n
        item["spotify"] = src
        item["motivos"] = list(cached.get("motivos", [])) + ["(guardada de una vez anterior)"]
    elif src["isrc"] and by_isrc.get(src["isrc"]):
        cand = matcher.pick_isrc(src, by_isrc[src["isrc"]])
        item.update(color=matcher.VERDE, tidal=cand, puntaje=1.0,
                    motivos=["Coincidencia exacta por código ISRC"])
    else:
        best = None
        fallo = False
        omitida = False
        for q in matcher.search_queries(src):
            if job.busqueda_fallas >= 3:
                cands = []  # la búsqueda de Tidal no está respondiendo: solo se usa ISRC
                omitida = True
            else:
                try:
                    cands = tidal.search(q)
                    job.busqueda_fallas = 0
                except ApiError as e:
                    if e.status in (401, 403, 429) or e.status >= 500 or e.status == 0:
                        raise
                    cands = []
                    fallo = True
                    job.busqueda_fallas += 1
                    if job.busqueda_fallas == 1:
                        job.msg("Aviso: la búsqueda por texto de Tidal falló (%s). "
                                "Esas canciones quedan en rojo; las de ISRC siguen bien." % str(e)[:300])
                    if job.busqueda_fallas == 3:
                        job.msg("La búsqueda por texto falló 3 veces seguidas; sigo solo con ISRC.")
            color, cand, sc, reasons = matcher.classify_search(src, cands)
            if best is None or sc > best[2]:
                best = (color, cand, sc, reasons)
            if color == matcher.VERDE:
                break
        if best is None:  # no hubo con qué buscar (título vacío o ilegible)
            best = (matcher.ROJO, None, 0.0, ["No se pudo armar una búsqueda con este título"])
        color, cand, sc, reasons = best
        if not cand and fallo:
            reasons = ["La búsqueda por texto de Tidal dio error (ver registro del paso 3)"]
        elif not cand and omitida:
            reasons = ["No se buscó por texto: la búsqueda de Tidal falló varias veces seguidas "
                       "(ver registro del paso 3). Puede que sí esté en Tidal."]
        if not src["isrc"]:
            reasons = ["Spotify no dio código ISRC"] + reasons
        item.update(color=color, tidal=cand, puntaje=round(sc, 2), motivos=reasons)

    item["incluir"] = item["color"] in (matcher.VERDE, matcher.AMARILLO) and bool(item["tidal"])
    if item["color"] in (matcher.VERDE, matcher.AMARILLO) and item["tidal"] and not cached:
        cache.put(key, {k: item[k] for k in ("color", "tidal", "puntaje", "motivos")})
    memo[key] = item
    job.hechas += 1
    return item


# ------------------------------------------------------------------ crear
def start_create(tidal, playlists):
    """playlists: [{nombre, descripcion, publica, tidal_ids: [...]}]"""
    job = Job("crear")

    def work(job):
        job.total = sum(len(p["tidal_ids"]) for p in playlists)
        job.fase = "Creando playlists en Tidal"
        made = []
        for p in playlists:
            if job.cancelar:
                return
            ids, seen, dupes = [], set(), 0
            for tid in p["tidal_ids"]:
                if tid in seen:
                    dupes += 1
                    continue
                seen.add(tid)
                ids.append(tid)
            job.msg("Creando «%s» (%d canciones)…" % (p["nombre"], len(ids)))
            new_id = tidal.create_playlist(p["nombre"], p.get("descripcion", ""), p.get("publica", False))
            if not new_id:
                raise ApiError(0, "Tidal no devolvió el id de la playlist nueva", "/playlists")
            base = job.hechas

            def prog(done, base=base):
                job.hechas = base + done
            tidal.add_tracks(new_id, ids, on_progress=prog)
            job.hechas = base + len(p["tidal_ids"])
            made.append({"nombre": p["nombre"], "id": new_id, "canciones": len(ids), "duplicadas": dupes,
                         "url": "https://tidal.com/playlist/%s" % new_id})
            job.msg("  Lista ✓ %s" % made[-1]["url"])
        job.resultado = {"creadas": made}

    return _run(job, work)
