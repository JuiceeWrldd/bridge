"""Búsqueda de canciones y creación de playlists en TIDAL (API oficial v2, formato JSON:API)."""
import re
import urllib.parse
import uuid

from . import http_util, matcher, storage
from .oauth import OAuthClient

API = "https://openapi.tidal.com/v2"
JSONAPI = "application/vnd.api+json"
ISRC_BATCH = 20
PAIS_RESPALDO = "US"  # solo si Tidal no dice el país de tu cuenta
ADD_BATCH = 20


class Tidal(OAuthClient):
    name = "tidal"
    auth_url = "https://login.tidal.com/authorize"
    token_url = "https://auth.tidal.com/v1/oauth2/token"
    scopes = "user.read collection.read playlists.read playlists.write search.read"

    def _call(self, method, path, params=None, body=None, idempotent_key=None):
        headers = {
            "Authorization": "Bearer " + self.access_token(),
            "Accept": JSONAPI,
        }
        if body is not None:
            headers["Content-Type"] = JSONAPI
        if idempotent_key:
            headers["Idempotency-Key"] = idempotent_key
        if path.startswith("http"):
            url = path
        elif path.startswith("/v2/"):
            url = "https://openapi.tidal.com" + path
        else:
            url = API + path
        return http_util.request(method, url, params=params, json_body=body,
                                 headers=headers, min_interval=0.2)

    # ---------- usuario ----------
    def after_login(self):
        tokens = storage.load_tokens(self.name) or {}
        user = {"id": tokens.get("user_id"), "nombre": "", "pais": None}
        try:
            me = self._call("GET", "/users/me") or {}
            data = me.get("data") or {}
            attrs = data.get("attributes") or {}
            user["id"] = data.get("id") or user["id"]
            user["nombre"] = attrs.get("username") or attrs.get("firstName") or attrs.get("email") or ""
            user["pais"] = attrs.get("country") or None
        except http_util.ApiError:
            pass  # no es grave: se usa PAIS_RESPALDO hasta la próxima conexión
        tokens = storage.load_tokens(self.name) or {}
        tokens["user"] = user
        storage.save_tokens(self.name, tokens)

    def user(self):
        t = storage.load_tokens(self.name) or {}
        return t.get("user") or {}

    @property
    def country(self):
        """El país del catálogo es el de tu cuenta de Tidal. La API siempre pide uno: si Tidal
        no lo informó, se usa PAIS_RESPALDO."""
        return self.user().get("pais") or PAIS_RESPALDO

    # ---------- catálogo ----------
    def tracks_by_isrc(self, isrcs):
        """Devuelve {isrc: [canciones]} para hasta ISRC_BATCH códigos por llamada."""
        found = {}
        for i in range(0, len(isrcs), ISRC_BATCH):
            chunk = isrcs[i:i + ISRC_BATCH]
            resp = self._call("GET", "/tracks", params={
                "countryCode": self.country,
                "filter[isrc]": chunk,
                "include": "artists",
            }) or {}
            for t in _parse_tracks(resp):
                if t["isrc"]:
                    found.setdefault(t["isrc"].upper(), []).append(t)
        return found

    def tracks_by_id(self, ids):
        """Datos de varias canciones. Tidal puede devolver menos de las pedidas en una página
        (las demás quedan en links.next), así que se siguen las páginas y, si aún falta alguna,
        se pide sola. Antes, esas canciones salían como "no disponible en tu país" sin serlo."""
        out, vistos = [], set()
        for i in range(0, len(ids), ISRC_BATCH):
            path, params, pages = "/tracks", {
                "countryCode": self.country,
                "filter[id]": ids[i:i + ISRC_BATCH],
                "include": "artists",
            }, 0
            while path and pages < 20:
                resp = self._call("GET", path, params=params) or {}
                for t in _parse_tracks(resp):
                    if t["id"] not in vistos:
                        vistos.add(t["id"])
                        out.append(t)
                nxt = (resp.get("links") or {}).get("next")
                path, params = (nxt, None) if nxt else (None, None)
                pages += 1
        self.diagnostico = getattr(self, "diagnostico", {})
        for tid in [t for t in ids if str(t) not in vistos]:
            # La API pública de Tidal a veces no tiene en el catálogo de tu país canciones que
            # la app sí reproduce. Para saber título, artista e ISRC basta pedirla en otro catálogo.
            resp, errores = None, []
            for pais in [self.country] + [p for p in ("US", "GB") if p != self.country]:
                try:
                    resp = self._call("GET", "/tracks/%s" % tid, params={
                        "countryCode": pais, "include": "artists"}) or {}
                    if pais != self.country:
                        self.diagnostico[str(tid)] = "datos tomados del catálogo %s de Tidal" % pais
                    break
                except http_util.ApiError as e:
                    if e.status not in (400, 404):
                        raise
                    errores.append("%s: %s" % (pais, e.status))
            if resp is None:
                self.diagnostico[str(tid)] = "Tidal respondió 404 en los catálogos %s" % ", ".join(errores)
                continue  # de verdad no está disponible
            got = _parse_tracks(resp)
            if not got:
                self.diagnostico[str(tid)] = "Tidal respondió sin datos: %s" % str(resp)[:160]
            for t in got:
                if t["id"] != str(tid):
                    # Tidal entregó la misma canción con otro id (p. ej. otra edición para tu país):
                    # se usa con el id que se pidió para que coincida con la playlist
                    t = dict(t, id=str(tid), id_tidal=t["id"])
                if t["id"] not in vistos:
                    vistos.add(t["id"])
                    out.append(t)
        order = {tid: n for n, tid in enumerate(ids)}
        out.sort(key=lambda t: order.get(t["id"], 999))
        return out

    # Formas de buscar. Desde 2026 Tidal usa GET /searchResults?filter[query]=...
    # (la forma antigua con el texto en la ruta responde 400 INVALID_RESOURCE_ID).
    # Se deja la antigua como respaldo y se recuerda la que funcione.
    _SEARCH_VARIANTS = [
        ("filtro", lambda q: q),
        ("rel", lambda q: urllib.parse.quote(q, safe="")),
    ]
    _search_variant = None  # índice de la variante que funcionó

    def _search_once(self, kind, value):
        if kind == "filtro":
            resp = self._call("GET", "/searchResults", params={
                "filter[query]": value, "countryCode": self.country, "include": "tracks",
            }) or {}
            data = resp.get("data") or []
            if isinstance(data, dict):
                data = [data]
            ids = []
            for res in data:
                rel = ((res.get("relationships") or {}).get("tracks") or {}).get("data") or []
                ids.extend(d["id"] for d in rel if d.get("type") == "tracks")
            if not ids:  # por si las canciones solo vienen en "included"
                ids = [d["id"] for d in (resp.get("included") or []) if d.get("type") == "tracks"]
            return ids
        resp = self._call("GET", "/searchResults/%s/relationships/tracks" % value,
                          params={"countryCode": self.country}) or {}
        return [d["id"] for d in (resp.get("data") or []) if d.get("type") == "tracks"]

    def search(self, query, limit=20):
        query = matcher.light(query)[:200].strip()  # textos muy largos: Tidal responde 400
        if not query:
            return []
        order = list(range(len(self._SEARCH_VARIANTS)))
        if self._search_variant is not None:
            order.remove(self._search_variant)
            order.insert(0, self._search_variant)
        last_error = None
        for i in order:
            kind, enc = self._SEARCH_VARIANTS[i]
            try:
                ids = self._search_once(kind, enc(query))[:limit]
            except http_util.ApiError as e:
                if e.status == 404:
                    self._search_variant = i
                    return []  # sin resultados
                if e.status in (400, 422):
                    last_error = e
                    continue
                raise
            self._search_variant = i
            return self.tracks_by_id(ids) if ids else []
        raise last_error

    # ---------- playlists ----------
    def create_playlist(self, name, description="", public=False):
        attrs = {"name": name[:200], "accessType": "PUBLIC" if public else "UNLISTED"}
        if description:
            attrs["description"] = description[:500]
        body = {"data": {"type": "playlists", "attributes": attrs}}
        resp = self._call("POST", "/playlists", params={"countryCode": self.country},
                          body=body, idempotent_key=str(uuid.uuid4())) or {}
        return (resp.get("data") or {}).get("id")

    def add_tracks(self, playlist_id, track_ids, on_progress=None):
        done = 0
        for i in range(0, len(track_ids), ADD_BATCH):
            chunk = track_ids[i:i + ADD_BATCH]
            body = {"data": [{"id": str(t), "type": "tracks"} for t in chunk]}
            self._call("POST", "/playlists/%s/relationships/items" % playlist_id,
                       params={"countryCode": self.country}, body=body,
                       idempotent_key=str(uuid.uuid4()))
            done += len(chunk)
            if on_progress:
                on_progress(done)
        return done

    def playlist_name(self, playlist_id):
        resp = self._call("GET", "/playlists/%s" % playlist_id, params={"countryCode": self.country}) or {}
        return ((resp.get("data") or {}).get("attributes") or {}).get("name") or ""

    def playlist_items(self, playlist_id):
        """Canciones de una playlist de Tidal, en orden: [{"id": id de la canción, "item_id": id de la posición}].
        El item_id es lo que Tidal pide para borrar una canción de la playlist."""
        items = []
        path, params = "/playlists/%s/relationships/items" % playlist_id, {"countryCode": self.country}
        seen_pages = 0
        while path and seen_pages < 500:
            resp = self._call("GET", path, params=params) or {}
            for d in resp.get("data") or []:
                if d.get("type") == "tracks":
                    items.append({"id": str(d["id"]), "item_id": (d.get("meta") or {}).get("itemId")})
            nxt = (resp.get("links") or {}).get("next")
            path, params = (nxt, None) if nxt else (None, None)
            seen_pages += 1
        return items

    def playlist_track_ids(self, playlist_id):
        return [it["id"] for it in self.playlist_items(playlist_id)]

    def remove_items(self, playlist_id, items, on_progress=None):
        """Quita canciones de una playlist. items: [{"id", "item_id"}]."""
        done = 0
        for i in range(0, len(items), ADD_BATCH):
            chunk = items[i:i + ADD_BATCH]
            body = {"data": [{"id": str(it["id"]), "type": "tracks", "meta": {"itemId": it["item_id"]}}
                             for it in chunk]}
            self._call("DELETE", "/playlists/%s/relationships/items" % playlist_id,
                       params={"countryCode": self.country}, body=body,
                       idempotent_key=str(uuid.uuid4()))
            done += len(chunk)
            if on_progress:
                on_progress(done)
        return done


    # ---------- leer (Tidal → Spotify) ----------
    def _playlists_info(self, ids):
        """Nombre y número de canciones de varias playlists."""
        out = {}
        for i in range(0, len(ids), 20):
            params = {"countryCode": self.country, "filter[id]": ids[i:i + 20], "include": "coverArt"}
            try:
                resp = self._call("GET", "/playlists", params=params) or {}
            except http_util.ApiError as e:
                if e.status not in (400, 422):
                    raise
                params.pop("include")  # si Tidal no acepta pedir la portada, sin portada
                resp = self._call("GET", "/playlists", params=params) or {}
            covers = {}
            for inc in resp.get("included") or []:
                if inc.get("type") == "artworks":
                    covers[inc["id"]] = _pick_image((inc.get("attributes") or {}).get("files") or [])
            for d in resp.get("data") or []:
                a = d.get("attributes") or {}
                art = (((d.get("relationships") or {}).get("coverArt") or {}).get("data") or [])
                art = art[0] if isinstance(art, list) and art else (art if isinstance(art, dict) else {})
                out[d["id"]] = {"nombre": a.get("name") or "(sin nombre)", "total": a.get("numberOfItems"),
                                "tipo": a.get("playlistType") or "", "imagen": covers.get(art.get("id"))}
        return out

    def my_playlists(self):
        """Playlists de tu colección en Tidal. Tidal ha cambiado esta ruta varias veces,
        así que se prueban las conocidas y se usa la primera que responda."""
        uid = self.user().get("id") or "me"
        intentos = [
            ("/userCollectionPlaylists/me/relationships/items", {"countryCode": self.country}),
            ("/userCollections/%s/relationships/playlists" % uid, {"countryCode": self.country}),
            ("/playlists", {"countryCode": self.country, "filter[owners.id]": uid}),
        ]
        ultimo = None
        for path, params in intentos:
            ids, included, pages = [], {}, 0
            try:
                while path and pages < 50:
                    resp = self._call("GET", path, params=params) or {}
                    for d in resp.get("data") or []:
                        if d.get("type") == "playlists":
                            ids.append(d["id"])
                            if d.get("attributes"):
                                included[d["id"]] = d["attributes"]
                    for d in resp.get("included") or []:
                        if d.get("type") == "playlists" and d.get("attributes"):
                            included[d["id"]] = d["attributes"]
                    nxt = (resp.get("links") or {}).get("next")
                    path, params = (nxt, None) if nxt else (None, None)
                    pages += 1
            except http_util.ApiError as e:
                if e.status in (400, 403, 404, 405, 422):
                    ultimo = e
                    continue
                raise
            try:
                info = self._playlists_info(ids) if ids else {}  # nombre, total y portada
            except http_util.ApiError:
                info = {}
            out = []
            for pid in ids:
                a = included.get(pid) or {}
                d = info.get(pid) or {"nombre": a.get("name"), "total": a.get("numberOfItems")}
                out.append({"id": pid, "nombre": d.get("nombre") or "(playlist %s)" % pid[:8],
                            "total": d.get("total"), "duenio": "", "legible": True, "imagen": d.get("imagen")})
            return out
        raise ultimo or http_util.ApiError(0, "No pude leer tus playlists de Tidal", "/playlists")

    def playlist_info(self, playlist_id):
        info = self._playlists_info([playlist_id]).get(playlist_id)
        if not info:
            raise http_util.ApiError(404, "No encontré esa playlist en Tidal", playlist_id)
        return info

    def _playlist_included_tracks(self, playlist_id):
        """Datos de las canciones tal como vienen dentro de la propia playlist (include=items).
        Así se leen incluso canciones que /tracks responde como 404 pero la playlist sí trae."""
        for include in ("items,items.artists", "items"):
            found, path, params, pages = {}, "/playlists/%s/relationships/items" % playlist_id, \
                {"countryCode": self.country, "include": include}, 0
            try:
                while path and pages < 500:
                    resp = self._call("GET", path, params=params) or {}
                    inc = resp.get("included") or []
                    tracks = [d for d in inc if d.get("type") == "tracks"]
                    for t in _parse_tracks({"data": tracks, "included": inc}):
                        found[t["id"]] = t
                    nxt = (resp.get("links") or {}).get("next")
                    path, params = (nxt, None) if nxt else (None, None)
                    pages += 1
                return found
            except http_util.ApiError as e:
                if e.status not in (400, 422):
                    raise
        return {}

    def source_tracks(self, playlist_id):
        """Canciones de una playlist de Tidal en el mismo formato que usa Bridge para Spotify."""
        items = self.playlist_items(playlist_id)
        ids = sorted({it["id"] for it in items})
        info = {}
        try:
            info = self._playlist_included_tracks(playlist_id) if ids else {}
        except http_util.ApiError:
            info = {}
        # lo que la playlist no trajo con artistas, o no trajo, se pide aparte
        faltan = [i for i in ids if i not in info or not info[i].get("artistas")]
        if faltan:
            for t in self.tracks_by_id(faltan):
                info[t["id"]] = t
            for tid in faltan:  # si /tracks no la tiene, sirve lo que trajo la playlist aunque sea sin artistas
                if tid in info:
                    getattr(self, "diagnostico", {}).pop(tid, None)
        out = []
        for it in items:
            t = info.get(it["id"])
            if not t:
                out.append({"tipo": "vacio", "id": it["id"], "titulo": "(no disponible en Tidal en tu país)",
                            "motivo": getattr(self, "diagnostico", {}).get(it["id"], "Tidal no devolvió sus datos"),
                            "artistas": [], "album": "", "duracion": 0, "isrc": None, "explicito": False})
                continue
            titulo = t["titulo"] + (" - " + t["version"] if t.get("version") else "")
            out.append({"tipo": "track", "id": t["id"], "titulo": titulo, "artistas": t["artistas"], "album": "",
                        "duracion": t["duracion"], "isrc": t["isrc"], "explicito": t.get("explicito", False)})
        return out


def _pick_image(files):
    """De las portadas en varios tamaños, la más cercana a 160 px (suficiente para la lista)."""
    best, best_d = None, None
    for f in files:
        href = f.get("href")
        w = ((f.get("meta") or {}).get("width")) or 0
        if not href:
            continue
        d = abs(w - 160) if w else 10000
        if best is None or d < best_d:
            best, best_d = href, d
    return best


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def playlist_id_from_text(text):
    """Saca el id de un enlace de Tidal (tidal.com/playlist/<id>, listen.tidal.com/..., etc.)."""
    m = _UUID.search(text or "")
    return m.group(0).lower() if m else None


_DUR = re.compile(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?")


def parse_duration(value):
    if isinstance(value, (int, float)):
        return int(value)
    m = _DUR.fullmatch(value or "")
    if not m:
        return 0
    d, h, mi, s = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + round(float(s or 0))


def _parse_tracks(resp):
    artists = {}
    for inc in resp.get("included") or []:
        if inc.get("type") == "artists":
            artists[inc["id"]] = (inc.get("attributes") or {}).get("name", "")
    data = resp.get("data") or []
    if isinstance(data, dict):
        data = [data]
    out = []
    for d in data:
        if d.get("type") != "tracks":
            continue
        a = d.get("attributes") or {}
        rel = ((d.get("relationships") or {}).get("artists") or {}).get("data") or []
        out.append({
            "id": d["id"],
            "titulo": a.get("title", ""),
            "version": a.get("version") or "",
            "isrc": (a.get("isrc") or "").upper() or None,
            "duracion": parse_duration(a.get("duration")),
            "artistas": [artists.get(r.get("id"), "") for r in rel if artists.get(r.get("id"))],
            "explicito": bool(a.get("explicit")),
        })
    return out
