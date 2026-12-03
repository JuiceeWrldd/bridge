"""Búsqueda de canciones y creación de playlists en TIDAL (API oficial v2, formato JSON:API)."""
import re
import urllib.parse
import uuid

from . import http_util, storage
from .oauth import OAuthClient

API = "https://openapi.tidal.com/v2"
JSONAPI = "application/vnd.api+json"
ISRC_BATCH = 20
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
        country = self.cfg.get("pais_por_defecto") or "CO"
        user = {"id": tokens.get("user_id"), "nombre": "", "pais": country}
        try:
            me = self._call("GET", "/users/me") or {}
            data = me.get("data") or {}
            attrs = data.get("attributes") or {}
            user["id"] = data.get("id") or user["id"]
            user["nombre"] = attrs.get("username") or attrs.get("firstName") or attrs.get("email") or ""
            user["pais"] = attrs.get("country") or country
        except http_util.ApiError:
            pass  # no es grave: seguimos con el país por defecto
        tokens = storage.load_tokens(self.name) or {}
        tokens["user"] = user
        storage.save_tokens(self.name, tokens)

    def user(self):
        t = storage.load_tokens(self.name) or {}
        return t.get("user") or {}

    @property
    def country(self):
        return self.user().get("pais") or self.cfg.get("pais_por_defecto") or "CO"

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
        out = []
        for i in range(0, len(ids), ISRC_BATCH):
            resp = self._call("GET", "/tracks", params={
                "countryCode": self.country,
                "filter[id]": ids[i:i + ISRC_BATCH],
                "include": "artists",
            }) or {}
            out.extend(_parse_tracks(resp))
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

    def search(self, query, limit=8):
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
