"""Trabajos en segundo plano: analizar (emparejar), pasar y quitar canciones, para cualquier pareja de plataformas."""
import re
import threading
from collections import Counter
import time
import traceback

from . import matcher, storage
from .http_util import ApiError


class Job:
    def __init__(self, kind):
        self.kind = kind  # analizar | crear | borrar | actualizar
        self.direccion = "s2t"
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
                "tipo": self.kind, "direccion": self.direccion, "estado": self.estado, "fase": self.fase,
                "hechas": self.hechas, "total": self.total, "log": list(self.log[-40:]),
                "error": self.error,
                # al cancelar "Actualizar todas" también se muestra lo que alcanzó a hacer
                "resultado": self.resultado if (with_result and self.estado in ("listo", "cancelado")) else None,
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
    if getattr(e, "mensaje", None):
        return e.mensaje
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
        if "insufficient client scope" in (e.body or "").lower():
            return ("Spotify dice que a Bridge le falta un permiso para esta acción (403, Insufficient client scope). "
                    "Desconecta Spotify y vuelve a conectarlo; si sigue, mándale este mensaje a quien te ayuda "
                    "con Bridge. Detalle: %s" % e.body[:200])
        if getattr(e, "escritura", False):
            return ("Spotify no dejó crear o cambiar la playlist (403). Desconecta y vuelve a conectar Spotify "
                    "para darle a Bridge el permiso de crear playlists. Si sigue, revisa que tu cuenta esté en "
                    "'User Management' del Dashboard de Spotify y que sea Premium. Detalle: %s" % e.body[:300])
        return ("Spotify negó el acceso (403). Revisa que tu cuenta esté agregada en 'User Management' "
                "del Dashboard de Spotify y que sea Premium. Detalle: %s" % e.body[:300])
    if e.status == 0:
        return "No hay conexión a internet o el servicio no responde."
    return str(e)


# ------------------------------------------------------------------ analizar
def start_analyze(direccion, origen, destino, playlist_ids, names):
    job = Job("analizar")
    job.direccion = direccion
    O, D = origen.nombre, destino.nombre

    def work(job):
        cache = storage.MatchCache(direccion)
        result = []
        # 1. leer canciones del origen
        job.fase = "Leyendo canciones de %s" % O
        sources = []
        for pid in playlist_ids:
            if job.cancelar:
                return
            name = names.get(pid, pid)
            job.msg("Leyendo «%s»…" % name)
            tracks = [_sano(t) for t in (origen.tracks(pid) or [])]
            sources.append((pid, name, tracks))
            job.msg("  %d elementos" % len(tracks))
            no_disp = [t for t in tracks if t["tipo"] == "no_disponible"]
            if no_disp:
                job.msg("  %d no disponibles (privados o eliminados en %s): no se pueden pasar" % (len(no_disp), O))
            vacios = [t for t in tracks if t["tipo"] == "vacio"]
            if vacios:
                job.msg("  %d sin datos de %s. Ejemplo: id %s → %s" % (
                    len(vacios), O, vacios[0].get("id"), (vacios[0].get("motivo") or "")[:200]))
        all_tracks = [t for _, _, ts in sources for t in ts if t["tipo"] == "track"]
        job.total = len(all_tracks)
        job.hechas = 0

        # 2. buscar por ISRC (exacto). Tidal acepta lotes de 20; Spotify, de a uno.
        job.fase = "Buscando en %s por código ISRC" % D
        pending_isrc = sorted({t["isrc"] for t in all_tracks
                               if t["isrc"] and not cache.get(_key(t))})
        by_isrc = {}
        lote = 20  # cada cuánto se informa el avance
        for i in range(0, len(pending_isrc), lote):
            if job.cancelar:
                return
            by_isrc.update(_by_isrc_seguro(destino, pending_isrc[i:i + lote], job))
            job.msg("ISRC: %d / %d consultados" % (min(i + lote, len(pending_isrc)), len(pending_isrc)))

        # 3. clasificar cada canción; las que fallen por ISRC se buscan por texto
        job.fase = "Emparejando canciones"
        memo = {}
        for pid, name, tracks in sources:
            items = []
            for n, src in enumerate(tracks):
                if job.cancelar:
                    return
                items.append(_match_one(src, n, origen, destino, cache, by_isrc, memo, job))
            items = [dict(x) for x in items]  # copias: cada playlist marca lo suyo
            counts = {c: sum(1 for x in items if x["color"] == c) for c in (matcher.VERDE, matcher.AMARILLO, matcher.ROJO)}
            vinculo = _check_link(direccion, pid, name, destino, items, job)
            counts["ya"] = sum(1 for x in items if x.get("ya"))
            result.append({"id": pid, "nombre": name, "canciones": items, "conteo": counts, "vinculo": vinculo})
            job.msg("«%s»: %d verdes, %d amarillas, %d rojas" % (
                name, counts["verde"], counts["amarillo"], counts["rojo"]))
            if vinculo:
                nuevas = sum(1 for x in items if x["incluir"] and not x.get("ya"))
                job.msg("  Vinculada con «%s» en %s: %d ya están, %d nuevas" % (vinculo["nombre"], D, counts["ya"], nuevas))
            cache.save()
        cache.save()
        job.resultado = {"direccion": direccion, "origen": O, "destino": D, "playlists": result}

    return _run(job, work)


def _check_link(direccion, pid, name, destino, items, job):
    """Si esta playlist ya se pasó antes, marca qué canciones ya están en la del destino."""
    for x in items:
        x["ya"] = False
    link = storage.load_links(direccion).get(pid)
    if not link:
        return None
    dest_items = []
    try:
        dest_items = destino.items(link["destino_id"])
        existing = {str(it["id"]) for it in dest_items}
    except ApiError as e:
        if e.status == 404:
            storage.remove_link(direccion, pid)
            job.msg("  La playlist vinculada de «%s» ya no existe en %s; se creará una nueva." % (name, destino.nombre))
            return None
        job.msg("  No pude leer la playlist vinculada en %s (%s); al pasar se evitarán repetidas igual."
                % (destino.nombre, str(e)[:200]))
        existing = set()
    _marcar_ya(items, [str(it["id"]) for it in dest_items])
    for x in items:
        x["ya"] = x["ya_unico"]
    return {"destino_id": link["destino_id"], "nombre": link.get("nombre") or name,
            "repetidas": bool(link.get("repetidas")),
            "url": destino.url(link["destino_id"]), "puede_quitar": destino.puede_quitar,
            "sobrantes": _leftovers(destino, dest_items, items, job) if destino.puede_quitar else []}


def _leftovers(destino, dest_items, items, job):
    """Canciones que están en la playlist del destino pero ya no en la de origen.

    Una canción cuenta como "sigue en el origen" si coincide su id con el emparejado
    o si su ISRC está en la playlist de origen. Lo segundo evita ofrecer para quitar canciones
    que siguen en el origen pero el análisis no logró emparejar (rojas, otra versión, búsqueda caída).
    """
    en_origen = {str(x["dst"]["id"]) for x in items if x.get("dst")}
    isrc_origen = {(x.get("src") or {}).get("isrc") for x in items} - {None, ""}
    sobran = [it for it in dest_items if it["id"] not in en_origen]
    if not sobran:
        return []
    info = {}
    ids = sorted({it["id"] for it in sobran})
    try:
        info = {t["id"]: t for t in destino.details(ids)}
    except ApiError as e:
        job.msg("  No pude leer los datos de las canciones sobrantes (%s)" % str(e)[:150])
    out, siguen = [], 0
    for it in sobran:
        t = info.get(it["id"]) or {}
        if t.get("isrc") and t["isrc"].upper() in isrc_origen:
            siguen += 1  # mismo ISRC que una canción que sigue en el origen: no se ofrece para quitar
            continue
        out.append({"id": it["id"], "item_id": it["item_id"], "titulo": t.get("titulo") or "(canción %s)" % it["id"],
                    "version": t.get("version", ""), "artistas": t.get("artistas", []),
                    "duracion": t.get("duracion", 0), "borrable": bool(it["item_id"]),
                    # sin ISRC no se pudo comprobar si sigue en el origen con otro emparejamiento
                    "sin_comprobar": not t.get("isrc")})
    if siguen:
        job.msg("  %d canción(es) del destino siguen en el origen (mismo ISRC) aunque se emparejaron distinto; no se tocan" % siguen)
    if out:
        job.msg("  %d canción(es) están en %s pero ya no en el origen" % (len(out), destino.nombre))
    return out


def _key(t):
    return t.get("id") or "%s|%s" % ("/".join(t["artistas"]), t["titulo"])


_ISRC = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}[0-9]{7}$")


def _sano(t):
    """Deja cada canción con campos del tipo esperado, venga lo que venga de la API."""
    t = dict(t) if isinstance(t, dict) else {"tipo": "vacio"}
    t["tipo"] = str(t.get("tipo") or "vacio")
    t["titulo"] = matcher.light(t.get("titulo"))
    arts = t.get("artistas")
    if isinstance(arts, str):
        arts = [arts]
    t["artistas"] = [matcher.light(a) for a in (arts if isinstance(arts, (list, tuple)) else []) if matcher.light(a)]
    t["album"] = matcher.light(t.get("album"))
    t["duracion"] = matcher._segundos(t.get("duracion"))
    isrc = re.sub(r"[\s-]", "", matcher._texto(t.get("isrc"))).upper()
    t["isrc"] = isrc if _ISRC.match(isrc) else None
    return t


def _by_isrc_seguro(destino, codes, job):
    """Busca un lote de ISRC. Si el lote falla por un código raro, los prueba de a uno
    y se salta los que fallen: un ISRC malo no detiene el análisis."""
    try:
        return destino.by_isrc(codes) or {}
    except ApiError as e:
        if _grave(e):
            raise
        err = e
    except Exception as e:  # noqa: respuesta inesperada de la API
        err = e
    job.msg("Aviso: falló la búsqueda por ISRC de un lote (%s); los pruebo de a uno." % str(err)[:200])
    out = {}
    for code in codes if len(codes) > 1 else []:
        try:
            out.update(destino.by_isrc([code]) or {})
        except ApiError as e:
            if _grave(e):
                raise
        except Exception:  # noqa
            pass
    return out


def _grave(e):
    """Errores de la cuenta o del servicio (no de una canción): detienen el análisis con su mensaje."""
    return e.status in (401, 403, 429) or e.status >= 500 or e.status == 0


def _match_one(src, n, origen, destino, cache, by_isrc, memo, job):
    """Empareja una canción. Pase lo que pase con ella, devuelve un resultado: si algo inesperado
    falla, la canción queda en rojo con el motivo y el análisis sigue con las demás."""
    try:
        return _match_one_inseguro(src, n, origen, destino, cache, by_isrc, memo, job)
    except ApiError as e:
        if _grave(e):
            raise
        err = e
    except Exception as e:  # noqa
        err = e
    job.fallas_cancion = getattr(job, "fallas_cancion", 0) + 1
    if job.fallas_cancion <= 3:
        job.msg("Aviso: no pude procesar «%s» (%s: %s); la dejo en rojo y sigo."
                % (matcher._texto((src or {}).get("titulo") if isinstance(src, dict) else src)[:80],
                   type(err).__name__, str(err)[:200]))
    job.hechas += 1
    return {"n": n, "src": _sano(src), "color": matcher.ROJO, "dst": None, "puntaje": 0, "incluir": False,
            "motivos": ["No se pudo procesar esta canción por un error inesperado (%s: %s). "
                        "Puedes buscarla a mano." % (type(err).__name__, str(err)[:150])]}


def _match_one_inseguro(src, n, origen, destino, cache, by_isrc, memo, job):
    O, D = origen.nombre, destino.nombre
    item = {"n": n, "src": src, "color": matcher.ROJO, "dst": None, "puntaje": 0,
            "motivos": [], "incluir": False}
    if src["tipo"] == "local":
        item["motivos"] = ["Es un archivo local de tu PC; no existe en catálogos"]
        return item
    if src["tipo"] == "vacio" and O == "Tidal":
        item["motivos"] = ["Tidal no entregó los datos de esta canción (id %s). Detalle: %s"
                           % (src.get("id"), src.get("motivo") or "sin detalle")]
        return item
    if src["tipo"] != "track":
        item["motivos"] = [src.get("motivo") or "No es una canción (podcast o elemento no disponible)"]
        return item

    key = _key(src)
    if key in memo:
        job.hechas += 1
        return dict(memo[key], n=n)

    cached = cache.get(key)
    if cached and cached.get("color") != matcher.VERDE:
        cached = None  # las amarillas se vuelven a buscar: así se corrigen si ahora hay algo mejor
    if cached:
        item.update({k: cached[k] for k in ("color", "dst", "puntaje", "motivos") if k in cached})
        item["n"] = n
        item["src"] = src
        item["motivos"] = list(cached.get("motivos", [])) + ["(guardada de una vez anterior)"]
    elif src["isrc"] and by_isrc.get(src["isrc"]):
        cand = matcher.pick_isrc(src, by_isrc[src["isrc"]])
        item.update(color=matcher.VERDE, dst=cand, puntaje=1.0,
                    motivos=["Coincidencia exacta por código ISRC"])
    else:
        best = None
        fallo = False
        omitida = False
        for q, modo in matcher.search_plan(src):
            if modo == "artista" and best and best[0] != matcher.ROJO:
                break  # ya hay una probable: no hace falta el último recurso
            if job.busqueda_fallas >= 3:
                cands = []  # la búsqueda del destino no está respondiendo: solo se usa ISRC
                omitida = True
            else:
                try:
                    cands = destino.search(q) or []
                    job.busqueda_fallas = 0
                except Exception as e:  # noqa: un error con esta consulta no detiene nada
                    if isinstance(e, ApiError) and _grave(e):
                        raise
                    cands = []
                    fallo = True
                    job.busqueda_fallas += 1
                    if job.busqueda_fallas == 1:
                        job.msg("Aviso: la búsqueda por texto de %s falló (%s). "
                                "Esas canciones quedan en rojo; las de ISRC siguen bien." % (D, str(e)[:300]))
                    if job.busqueda_fallas == 3:
                        job.msg("La búsqueda por texto falló 3 veces seguidas; sigo solo con ISRC.")
            if modo == "artista":
                color, cand, sc, reasons = matcher.classify_artist_only(src, cands)
            else:
                color, cand, sc, reasons = matcher.classify_search(src, cands)
            if best is None or sc > best[2]:
                best = (color, cand, sc, reasons)
            if color == matcher.VERDE:
                break
        if best is None:  # no hubo con qué buscar (título vacío o ilegible)
            best = (matcher.ROJO, None, 0.0, ["No se pudo armar una búsqueda con este título"])
        color, cand, sc, reasons = best
        if not cand and fallo:
            reasons = ["La búsqueda por texto de %s dio error (ver registro del paso 3)" % D]
        elif not cand and omitida:
            reasons = ["No se buscó por texto: la búsqueda de %s falló varias veces seguidas "
                       "(ver registro del paso 3). Puede que sí esté en %s." % (D, D)]
        reasons = [r.replace("{O}", O).replace("{D}", D) for r in reasons]
        if src.get("video"):
            pass  # YouTube nunca tiene ISRC: ya se sabe, no hace falta decirlo en cada canción
        elif not src["isrc"]:
            reasons = ["%s no dio código ISRC" % O] + reasons
        item.update(color=color, dst=cand, puntaje=round(sc, 2), motivos=reasons)

    item["incluir"] = item["color"] in (matcher.VERDE, matcher.AMARILLO) and bool(item["dst"])
    if item["color"] == matcher.VERDE and item["dst"] and not cached:
        cache.put(key, {k: item[k] for k in ("color", "dst", "puntaje", "motivos")})
    memo[key] = item
    job.hechas += 1
    return item


# ------------------------------------------------------------------ repetidas
def _dst_id(x):
    d = x.get("dst") if isinstance(x, dict) else None
    return str(d["id"]) if isinstance(d, dict) and d.get("id") is not None else None


def _marcar_ya(items, existentes):
    """Marca qué canciones ya están en el destino, de las dos formas que puede elegir la revisión:
    ya_unico (sin repetidas: basta con que esté una vez) y ya_rep (con repetidas: cada aparición
    del destino cubre una sola aparición del origen)."""
    hay, quedan = set(existentes), Counter(existentes)
    for x in items:
        tid = _dst_id(x)
        x["ya_unico"] = bool(tid) and tid in hay
        x["ya_rep"] = bool(tid) and quedan[tid] > 0
        if x["ya_rep"]:
            quedan[tid] -= 1


def _planear(entradas, existentes, permite_repetidas):
    """Decide qué agregar al destino, en el orden de la playlist original.

    entradas: [{"id": id en el destino, "n": posición en el origen (desde 0), "titulo", "artistas",
                "agregable": bool}]
    existentes: ids que ya están en la playlist del destino (una vez por cada aparición).

    Sin repetidas: cada canción va una sola vez; las apariciones siguientes se omiten y se listan.
    Con repetidas: se cuenta cuántas veces aparece cada canción en el origen y en el destino,
    y se agregan solo las que falten, para que el destino quede idéntico al origen.

    Devuelve (estados, agregar, repetidas): un estado por entrada ("ya", "agregar", "repetida",
    "pendiente"), los ids a agregar en orden y [{id, titulo, artistas, posiciones}] de las omitidas.
    """
    estados, agregar = [], []
    if permite_repetidas:
        quedan = Counter(existentes)
        for e in entradas:
            if quedan[e["id"]] > 0:
                quedan[e["id"]] -= 1
                estados.append("ya")
            elif e.get("agregable", True):
                agregar.append(e["id"])
                estados.append("agregar")
            else:
                estados.append("pendiente")
        return estados, agregar, []
    hay = set(existentes)
    grupos = {}
    for e in entradas:
        if e["id"] in grupos:
            grupos[e["id"]].append(e)
            estados.append("repetida")
            continue
        grupos[e["id"]] = [e]
        if e["id"] in hay:
            estados.append("ya")
        elif e.get("agregable", True):
            agregar.append(e["id"])
            estados.append("agregar")
        else:
            estados.append("pendiente")
    repetidas = [{"id": tid, "titulo": g[0].get("titulo") or "", "artistas": list(g[0].get("artistas") or []),
                  "posiciones": [int(x["n"]) + 1 for x in g]}
                 for tid, g in grupos.items() if len(g) > 1]
    return estados, agregar, repetidas


# ------------------------------------------------------------------ borrar
def start_remove(direccion, destino, playlist_id, nombre, items):
    """Quita de una playlist del destino las canciones elegidas (solo si siguen ahí)."""
    job = Job("borrar")
    job.direccion = direccion

    def work(job):
        job.fase = "Quitando canciones de «%s» en %s" % (nombre, destino.nombre)
        actuales = {it["item_id"] for it in destino.items(playlist_id) if it["item_id"]}
        validos = [it for it in items if it["item_id"] in actuales]
        if len(validos) < len(items):
            job.msg("%d ya no estaban en la playlist; se omiten." % (len(items) - len(validos)))
        job.total = len(validos)

        def prog(done):
            job.hechas = done
        destino.remove(playlist_id, validos, on_progress=prog)
        job.msg("✓ %d canción(es) quitadas de «%s»" % (len(validos), nombre))
        job.resultado = {"direccion": direccion, "destino": destino.nombre, "borradas": len(validos),
                         "nombre": nombre, "destino_id": playlist_id,
                         "item_ids": [it["item_id"] for it in validos], "url": destino.url(playlist_id)}

    return _run(job, work)


# ------------------------------------------------------------------ crear
def start_create(direccion, destino, playlists):
    """playlists: [{nombre, publica, ids, fuentes, repetidas, origen_id, destino_id, nombre_destino}]
    destino_id = id de una playlist existente en el destino (sincronizar) o None (crear nueva).
    fuentes = [{n, titulo, artistas}] paralela a ids (de dónde viene cada una, para listar repetidas).
    repetidas = True para que el destino quede idéntico al origen, con las repetidas incluidas."""
    job = Job("crear")
    job.direccion = direccion
    D = destino.nombre

    def work(job):
        job.total = sum(len(p["ids"]) for p in playlists)
        job.fase = "Pasando a %s" % D
        made = []
        for p in playlists:
            if job.cancelar:
                return
            permite = bool(p.get("repetidas"))
            fuentes = p.get("fuentes") or []
            if len(fuentes) != len(p["ids"]):
                fuentes = [{} for _ in p["ids"]]  # sin datos de origen: igual se omiten, pero sin detalle
            entradas = [{"id": tid, "n": f.get("n", i), "titulo": f.get("titulo", ""), "artistas": f.get("artistas", [])}
                        for i, (tid, f) in enumerate(zip(p["ids"], fuentes))]
            base = job.hechas
            destino_id = p.get("destino_id")
            existentes = []
            if destino_id:
                job.msg("Sincronizando «%s» con su playlist de %s…" % (p["nombre"], D))
                try:
                    existentes = [str(it["id"]) for it in destino.items(destino_id)]
                except ApiError as e:
                    if e.status == 404:
                        raise ApiError(404, "La playlist de %s a la que querías agregar ya no existe "
                                            "o el enlace no es tuyo. Elige «Crear una playlist nueva»." % D, destino_id)
                    raise
            estados, ids, repetidas = _planear(entradas, existentes, permite)
            ya = estados.count("ya")
            dupes = sum(len(r["posiciones"]) - 1 for r in repetidas)
            if dupes:
                job.msg("  %d repetida(s) omitidas" % dupes)
            if destino_id:
                playlist_id = destino_id
                nombre_dest = p.get("nombre_destino") or ""
                if not nombre_dest:
                    try:
                        nombre_dest = destino.name_of(destino_id)
                    except ApiError:
                        nombre_dest = p["nombre"]
                modo = "sincronizada"
            else:
                job.msg("Creando «%s» en %s (%d canciones)…" % (p["nombre"], D, len(ids)))
                playlist_id = destino.create(p["nombre"], p.get("publica", False))
                if not playlist_id:
                    raise ApiError(0, "%s no devolvió el id de la playlist nueva" % D, "/playlists")
                nombre_dest = p["nombre"]
                modo = "creada"

            def prog(done, base=base):
                job.hechas = base + done
            if ids:
                destino.add(playlist_id, ids, on_progress=prog)
            job.hechas = base + len(p["ids"])
            if p.get("origen_id"):
                storage.save_link(direccion, p["origen_id"], playlist_id, nombre_dest, repetidas=permite)
            made.append({"nombre": nombre_dest, "id": playlist_id, "modo": modo, "canciones": len(ids),
                         "ya_estaban": ya, "duplicadas": dupes, "repetidas": repetidas,
                         "permite_repetidas": permite, "url": destino.url(playlist_id)})
            if modo == "sincronizada":
                job.msg("  ✓ %d nuevas agregadas (%d ya estaban)" % (len(ids), ya))
            else:
                job.msg("  ✓ %s" % made[-1]["url"])
        job.resultado = {"direccion": direccion, "destino": D, "creadas": made}

    return _run(job, work)


# ------------------------------------------------------------------ actualizar todas
def start_update_all(direccion, origen, destino, names):
    """Sincroniza en un clic todas las playlists vinculadas de una dirección.

    Usa el mismo emparejamiento que "Analizar" (ISRC, búsqueda, caché, "ya está en el destino"),
    pero solo agrega las canciones nuevas en VERDE. Las amarillas y rojas nuevas quedan pendientes
    para la revisión normal. Nunca quita canciones ni crea playlists: si la playlist vinculada ya no
    existe en el destino, la salta. Un error en una playlist no detiene las demás.
    """
    job = Job("actualizar")
    job.direccion = direccion
    O, D = origen.nombre, destino.nombre

    def work(job):
        links = storage.load_links(direccion)
        cache = storage.MatchCache(direccion)
        filas, revision = [], []
        job.resultado = {"direccion": direccion, "origen": O, "destino": D,
                         "playlists": filas, "revision": revision, "aviso": None}
        detener = None  # sesión vencida: las demás fallarían igual

        # 1. comprobar cada vínculo y leer sus canciones del origen
        job.fase = "Leyendo las playlists vinculadas"
        trabajo = []
        for oid, link in links.items():
            if job.cancelar:
                break
            did = link.get("destino_id")
            nombre = names.get(oid) or link.get("nombre") or oid
            fila = {"origen_id": oid, "nombre": nombre, "destino_id": did,
                    "destino_nombre": link.get("nombre") or nombre, "url": destino.url(did) if did else "",
                    "estado": "sin_hacer", "agregadas": 0, "pendientes": 0, "ya_estaban": 0,
                    "no_disponibles": 0, "duplicadas": 0, "repetidas": [],
                    "permite_repetidas": bool(link.get("repetidas")), "mensaje": ""}
            filas.append(fila)
            if detener:
                continue
            if not did:
                _saltar(fila, "El vínculo no tiene playlist de %s." % D, job)
                continue
            job.msg("Leyendo «%s»…" % nombre)
            try:
                try:
                    existentes = [str(it["id"]) for it in destino.items(did)]
                except ApiError as e:
                    if e.status == 404:
                        _saltar(fila, "La playlist vinculada «%s» ya no existe en %s. No la creo de nuevo: "
                                      "si la quieres, analízala y pásala como playlist nueva, o desvincúlala."
                                % (fila["destino_nombre"], D), job)
                        continue
                    raise
                try:
                    tracks = [_sano(t) for t in (origen.tracks(oid) or [])]
                except ApiError as e:
                    if e.status == 404:
                        _saltar(fila, "Esta playlist ya no existe en %s (o ya no se puede leer). "
                                      "Puedes desvincularla." % O, job)
                        continue
                    raise
            except Exception as e:  # noqa: un fallo en una playlist no detiene las demás
                if _error_en_fila(fila, e, job):
                    detener = fila["mensaje"]
                continue
            trabajo.append((fila, tracks, existentes))

        # 2. emparejar y agregar las verdes nuevas, playlist por playlist
        job.total = sum(1 for _, ts, _ in trabajo for t in ts if t["tipo"] == "track")
        job.hechas = 0
        by_isrc, consultados, memo = {}, set(), {}
        for fila, tracks, existentes in trabajo:
            if job.cancelar or detener:
                break
            base = job.hechas
            job.fase = "Actualizando «%s»" % fila["nombre"]
            try:
                _actualizar_una(fila, tracks, existentes, origen, destino, cache, by_isrc, consultados,
                                memo, revision, job)
            except Exception as e:  # noqa
                if _error_en_fila(fila, e, job):
                    detener = fila["mensaje"]
            cache.save()
            if not job.cancelar:
                job.hechas = base + sum(1 for t in tracks if t["tipo"] == "track")

        for fila in filas:
            if fila["estado"] == "sin_hacer":
                if detener:
                    fila.update(estado="error", mensaje="No se intentó: " + detener)
                else:
                    fila.update(estado="cancelada", mensaje="No se alcanzó a actualizar (cancelaste). "
                                                           "Lo que ya se agregó queda agregado.")
        if detener:
            job.resultado["aviso"] = detener
        job.hechas = job.total
        agregadas = sum(f["agregadas"] for f in filas)
        job.fase = "Actualización terminada"
        job.msg("Listo: %d canción(es) agregadas en total" % agregadas)

    return _run(job, work)


def _saltar(fila, texto, job):
    fila.update(estado="saltada", mensaje=texto)
    job.msg("  Salto «%s»: %s" % (fila["nombre"], texto))


def _error_en_fila(fila, e, job):
    """Anota el error de una playlist. Devuelve True si es de la sesión (401) o del cupo: las demás fallarían igual."""
    if isinstance(e, ApiError):
        texto = _friendly(e)
    else:
        texto = "Error inesperado (%s: %s)" % (type(e).__name__, str(e)[:200])
    fila.update(estado="error", mensaje=texto)
    job.msg("  ✗ «%s»: %s" % (fila["nombre"], texto[:300]))
    return isinstance(e, ApiError) and (e.status == 401 or bool(getattr(e, "detener", False)))


def _actualizar_una(fila, tracks, existentes, origen, destino, cache, by_isrc, consultados, memo, revision, job):
    O, D = origen.nombre, destino.nombre
    did = fila["destino_id"]
    pend = sorted({t["isrc"] for t in tracks if t["tipo"] == "track" and t["isrc"]
                   and t["isrc"] not in consultados and not cache.get(_key(t))})
    for i in range(0, len(pend), 20):
        if job.cancelar:
            return
        by_isrc.update(_by_isrc_seguro(destino, pend[i:i + 20], job))
    consultados.update(pend)

    items = []
    for n, src in enumerate(tracks):
        if job.cancelar:
            return
        items.append(dict(_match_one(src, n, origen, destino, cache, by_isrc, memo, job)))

    permite = fila["permite_repetidas"]
    entradas = [{"id": _dst_id(x), "n": x["n"], "titulo": x["src"].get("titulo", ""),
                 "artistas": x["src"].get("artistas", []), "agregable": x["color"] == matcher.VERDE, "x": x}
                for x in items if _dst_id(x)]
    estados, agregar, repetidas = _planear(entradas, existentes, permite)
    ya_antes = estados.count("ya")
    agregadas = []
    if agregar:
        # se vuelve a leer justo antes de agregar, igual que la sincronización normal: nada se repite
        existentes = [str(it["id"]) for it in destino.items(did)]
        estados, agregadas, repetidas = _planear(entradas, existentes, permite)
        if agregadas:
            job.msg("  Agregando %d canción(es) verdes a «%s» en %s…" % (len(agregadas), fila["destino_nombre"], D))
            destino.add(did, agregadas)
    # cómo queda el destino después de agregar: las agregadas ya cuentan como "ya está"
    estados, _, _ = _planear(entradas, existentes + agregadas, permite)
    hay = set(existentes + agregadas)
    for x in items:
        x["ya"] = False
    for e, est in zip(entradas, estados):
        e["x"]["ya"] = est == "ya" or (est == "repetida" and e["id"] in hay)
    _marcar_ya(items, existentes + agregadas)  # para la revisión, con y sin "Permitir repetidas"
    pendientes = [e["x"] for e, est in zip(entradas, estados)
                  if est == "pendiente" and (e["x"].get("src") or {}).get("tipo") == "track"]
    sin_cand = [x for x in items if not _dst_id(x) and x["color"] != matcher.VERDE
                and (x.get("src") or {}).get("tipo") == "track"]
    if not permite:  # sin candidato no hay id del destino: las repetidas se reconocen por la canción de origen
        unicas = {}
        for x in sin_cand:
            unicas.setdefault(_key(x["src"]), x)
        sin_cand = list(unicas.values())
    pendientes += sin_cand
    no_disp = sum(1 for x in items if not x["ya"] and (x.get("src") or {}).get("tipo") != "track")
    fila.update(estado="ok", agregadas=len(agregadas), pendientes=len(pendientes), ya_estaban=ya_antes,
                no_disponibles=no_disp, duplicadas=sum(len(r["posiciones"]) - 1 for r in repetidas),
                repetidas=repetidas)
    storage.marcar_actualizado(job.direccion, fila["origen_id"])

    partes = ["%d agregadas" % len(agregadas)] if agregadas else []
    if pendientes:
        partes.append("%d pendientes de revisar" % len(pendientes))
    job.msg("  ✓ «%s»: %s" % (fila["nombre"], " · ".join(partes) or "ya estaba al día"))

    if pendientes:  # para "Revisar pendientes": la misma forma que deja "Analizar"
        counts = {c: sum(1 for x in items if x["color"] == c) for c in (matcher.VERDE, matcher.AMARILLO, matcher.ROJO)}
        counts["ya"] = sum(1 for x in items if x["ya"])
        revision.append({"id": fila["origen_id"], "nombre": fila["nombre"], "canciones": items, "conteo": counts,
                         "vinculo": {"destino_id": did, "nombre": fila["destino_nombre"], "url": fila["url"],
                                     "repetidas": permite, "puede_quitar": False, "sobrantes": []}})
