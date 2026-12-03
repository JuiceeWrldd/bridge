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
        if "tidal.com" in (e.url or ""):
            if "/playlists/" in e.url:
                return ("Tidal negó el acceso a esa playlist (403). Solo puedes agregar canciones a playlists "
                        "tuyas: si pegaste un enlace, revisa que sea de una playlist creada por ti. "
                        "Detalle: %s" % e.body[:300])
            return ("Tidal negó el acceso (403). Revisa en developer.tidal.com que tu app tenga los permisos "
                    "playlists.read, playlists.write y search.read, y vuelve a conectar Tidal. "
                    "Detalle: %s" % e.body[:300])
        return ("Spotify negó el acceso (403). Revisa que tu cuenta esté agregada en 'User Management' "
                "del Dashboard de Spotify y que sea Premium. Detalle: %s" % e.body[:300])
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
            items = [dict(x) for x in items]  # copias: cada playlist marca lo suyo
            counts = {c: sum(1 for x in items if x["color"] == c) for c in (matcher.VERDE, matcher.AMARILLO, matcher.ROJO)}
            vinculo = _check_link(pid, name, tidal, items, job)
            counts["ya"] = sum(1 for x in items if x.get("ya_en_tidal"))
            result.append({"id": pid, "nombre": name, "canciones": items, "conteo": counts, "vinculo": vinculo})
            job.msg("«%s»: %d verdes, %d amarillas, %d rojas" % (
                name, counts["verde"], counts["amarillo"], counts["rojo"]))
            if vinculo:
                nuevas = sum(1 for x in items if x["incluir"] and not x.get("ya_en_tidal"))
                job.msg("  Vinculada con «%s» en Tidal: %d ya están, %d nuevas" % (vinculo["nombre"], counts["ya"], nuevas))
            cache.save()
        cache.save()
        job.resultado = {"playlists": result}

    return _run(job, work)


def _check_link(pid, name, tidal, items, job):
    """Si esta playlist ya se pasó antes, marca qué canciones ya están en la de Tidal."""
    for x in items:
        x["ya_en_tidal"] = False
    link = storage.load_links().get(pid)
    if not link:
        return None
    tidal_items = []
    try:
        tidal_items = tidal.playlist_items(link["tidal_id"])
        existing = {it["id"] for it in tidal_items}
    except ApiError as e:
        if e.status == 404:
            storage.remove_link(pid)
            job.msg("  La playlist vinculada de «%s» ya no existe en Tidal; se creará una nueva." % name)
            return None
        job.msg("  No pude leer la playlist vinculada en Tidal (%s); al pasar se evitarán repetidas igual." % str(e)[:200])
        existing = set()
    for x in items:
        x["ya_en_tidal"] = bool(x.get("tidal")) and str(x["tidal"]["id"]) in existing
    return {"tidal_id": link["tidal_id"], "nombre": link.get("nombre") or name,
            "url": "https://tidal.com/playlist/%s" % link["tidal_id"],
            "sobrantes": _leftovers(tidal, tidal_items, items, job)}


def _leftovers(tidal, tidal_items, items, job):
    """Canciones que están en la playlist de Tidal pero ya no en la de Spotify.

    Una canción cuenta como "sigue en Spotify" si coincide su id de Tidal con el emparejado
    o si su ISRC está en la playlist de Spotify. Lo segundo evita ofrecer para quitar canciones
    que siguen en Spotify pero el análisis no logró emparejar (rojas, otra versión, búsqueda caída).
    """
    en_spotify = {str(x["tidal"]["id"]) for x in items if x.get("tidal")}
    isrc_spotify = {(x.get("spotify") or {}).get("isrc") for x in items} - {None, ""}
    sobran = [it for it in tidal_items if it["id"] not in en_spotify]
    if not sobran:
        return []
    info = {}
    ids = sorted({it["id"] for it in sobran})
    try:
        info = {t["id"]: t for t in tidal.tracks_by_id(ids)}
    except ApiError as e:
        job.msg("  No pude leer los datos de las canciones sobrantes (%s)" % str(e)[:150])
    out, siguen = [], 0
    for it in sobran:
        t = info.get(it["id"]) or {}
        if t.get("isrc") and t["isrc"].upper() in isrc_spotify:
            siguen += 1  # mismo ISRC que una canción que sigue en Spotify: no se ofrece para quitar
            continue
        out.append({"id": it["id"], "item_id": it["item_id"], "titulo": t.get("titulo") or "(canción %s)" % it["id"],
                    "version": t.get("version", ""), "artistas": t.get("artistas", []),
                    "duracion": t.get("duracion", 0), "borrable": bool(it["item_id"]),
                    # sin ISRC no se pudo comprobar si sigue en Spotify con otro emparejamiento
                    "sin_comprobar": not t.get("isrc")})
    if siguen:
        job.msg("  %d canción(es) de Tidal siguen en Spotify (mismo ISRC) aunque se emparejaron distinto; no se tocan" % siguen)
    if out:
        job.msg("  %d canción(es) están en Tidal pero ya no en Spotify" % len(out))
    return out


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


# ------------------------------------------------------------------ borrar
def start_remove(tidal, destino, nombre, items):
    """Quita de una playlist de Tidal las canciones elegidas (solo si siguen ahí)."""
    job = Job("borrar")

    def work(job):
        job.fase = "Quitando canciones de «%s» en Tidal" % nombre
        actuales = {it["item_id"] for it in tidal.playlist_items(destino) if it["item_id"]}
        validos = [it for it in items if it["item_id"] in actuales]
        if len(validos) < len(items):
            job.msg("%d ya no estaban en la playlist; se omiten." % (len(items) - len(validos)))
        job.total = len(validos)

        def prog(done):
            job.hechas = done
        tidal.remove_items(destino, validos, on_progress=prog)
        job.msg("✓ %d canción(es) quitadas de «%s»" % (len(validos), nombre))
        job.resultado = {"borradas": len(validos), "nombre": nombre, "destino": destino,
                         "item_ids": [it["item_id"] for it in validos],
                         "url": "https://tidal.com/playlist/%s" % destino}

    return _run(job, work)


# ------------------------------------------------------------------ crear
def start_create(tidal, playlists):
    """playlists: [{nombre, descripcion, publica, tidal_ids, spotify_id, destino}]
    destino = id de una playlist de Tidal existente (sincronizar) o None (crear nueva)."""
    job = Job("crear")

    def work(job):
        job.total = sum(len(p["tidal_ids"]) for p in playlists)
        job.fase = "Pasando a Tidal"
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
            base = job.hechas
            destino = p.get("destino")
            ya = 0
            if destino:
                job.msg("Sincronizando «%s» con su playlist de Tidal…" % p["nombre"])
                try:
                    existing = set(tidal.playlist_track_ids(destino))
                except ApiError as e:
                    if e.status == 404:
                        raise ApiError(404, "La playlist de Tidal a la que querías agregar ya no existe "
                                            "o el enlace no es tuyo. Elige «Crear una playlist nueva».", destino)
                    raise
                nuevas = [t for t in ids if t not in existing]
                ya = len(ids) - len(nuevas)
                ids = nuevas
                playlist_id = destino
                nombre_tidal = p.get("nombre_destino") or ""
                if not nombre_tidal:
                    try:
                        nombre_tidal = tidal.playlist_name(destino)
                    except ApiError:
                        nombre_tidal = p["nombre"]
                modo = "sincronizada"
            else:
                job.msg("Creando «%s» (%d canciones)…" % (p["nombre"], len(ids)))
                playlist_id = tidal.create_playlist(p["nombre"], p.get("descripcion", ""), p.get("publica", False))
                if not playlist_id:
                    raise ApiError(0, "Tidal no devolvió el id de la playlist nueva", "/playlists")
                nombre_tidal = p["nombre"]
                modo = "creada"

            def prog(done, base=base):
                job.hechas = base + done
            if ids:
                tidal.add_tracks(playlist_id, ids, on_progress=prog)
            job.hechas = base + len(p["tidal_ids"])
            if p.get("spotify_id"):
                storage.save_link(p["spotify_id"], playlist_id, nombre_tidal)
            made.append({"nombre": nombre_tidal, "id": playlist_id, "modo": modo, "canciones": len(ids),
                         "ya_estaban": ya, "duplicadas": dupes,
                         "url": "https://tidal.com/playlist/%s" % playlist_id})
            if modo == "sincronizada":
                job.msg("  ✓ %d nuevas agregadas (%d ya estaban)" % (len(ids), ya))
            else:
                job.msg("  ✓ %s" % made[-1]["url"])
        job.resultado = {"creadas": made}

    return _run(job, work)
