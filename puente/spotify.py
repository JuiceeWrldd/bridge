"""Spotify: leer playlists (Spotify → Tidal) y crear/llenar playlists (Tidal → Spotify).

En la dirección Spotify → Tidal solo lee. Escribe únicamente cuando pasas algo de Tidal a Spotify,
y solo crea playlists nuevas o agrega canciones a playlists tuyas.
"""
import re

from . import http_util, matcher, storage
from .oauth import OAuthClient

API = "https://api.spotify.com/v1"
LIKED_ID = "__liked__"


class Spotify(OAuthClient):
    name = "spotify"
    auth_url = "https://accounts.spotify.com/authorize"
    token_url = "https://accounts.spotify.com/api/token"
    scopes = ("playlist-read-private playlist-read-collaborative user-library-read "
              "playlist-modify-private playlist-modify-public")
    WRITE_SCOPES = ("playlist-modify-private", "playlist-modify-public")
    ADD_BATCH = 100

    def _call(self, method, path_or_url, params=None, body=None):
        url = path_or_url if path_or_url.startswith("http") else API + path_or_url
        try:
            return http_util.request(
                method, url, params=params, json_body=body,
                headers={"Authorization": "Bearer " + self.access_token()},
                min_interval=0.1,
            )
        except http_util.ApiError as e:
            e.escritura = method != "GET"  # para explicar bien un 403 (leer vs. crear/cambiar)
            raise

    def _get(self, path_or_url, params=None):
        return self._call("GET", path_or_url, params)

    def can_write(self):
        """¿La sesión actual tiene permiso para crear playlists? (las sesiones viejas no lo tienen)."""
        t = storage.load_tokens(self.name) or {}
        granted = set((t.get("scope") or "").split())
        return all(s in granted for s in self.WRITE_SCOPES)

    def after_login(self):
        me = self._get("/me")
        tokens = storage.load_tokens(self.name) or {}
        tokens["user"] = {"id": me.get("id"), "nombre": me.get("display_name") or me.get("id")}
        storage.save_tokens(self.name, tokens)

    def user(self):
        t = storage.load_tokens(self.name) or {}
        return t.get("user")

    def playlists(self):
        me = self.user() or {}
        out = []
        liked = self._get("/me/tracks", {"limit": 1})
        out.append({
            "id": LIKED_ID, "nombre": "Canciones que me gustan", "total": liked.get("total", 0),
            "duenio": me.get("nombre", ""), "legible": True, "imagen": None,
        })
        url, params = "/me/playlists", {"limit": 50}
        while url:
            page = self._get(url, params)
            params = None
            for p in page.get("items", []) or []:
                if not p:
                    continue
                owner = p.get("owner") or {}
                info = p.get("items") or p.get("tracks") or {}
                images = p.get("images") or []
                own = owner.get("id") == me.get("id")
                out.append({
                    "id": p["id"],
                    "nombre": p.get("name") or "(sin nombre)",
                    "total": info.get("total"),
                    "duenio": owner.get("display_name") or owner.get("id") or "",
                    # Desde 2026 Spotify solo deja leer canciones de playlists propias o colaborativas
                    "legible": own or bool(p.get("collaborative")),
                    "imagen": images[0]["url"] if images else None,
                })
            url = page.get("next")
        return out

    def playlist_tracks(self, playlist_id):
        if playlist_id == LIKED_ID:
            url, params = "/me/tracks", {"limit": 50}
        else:
            url, params = "/playlists/%s/items" % playlist_id, {"limit": 50, "additional_types": "track"}
        tracks = []
        while url:
            page = self._get(url, params)
            params = None
            for entry in page.get("items", []) or []:
                t = entry.get("item") or entry.get("track")
                tracks.append(_simplify(t))
            url = page.get("next")
        return tracks


    # ---------- escribir (solo Tidal → Spotify) ----------
    def search_tracks(self, query, limit=10, market=None):
        # Desde 2026 el modo desarrollo de Spotify devuelve como máximo 10 resultados por búsqueda.
        # El país va explícito (el de tu cuenta de Tidal): "from_token" exige un permiso extra (user-read-private)
        # y Spotify responde 403 "Insufficient client scope".
        query = _q_spotify(query)
        if not query:
            return []
        params = {"q": query, "type": "track", "limit": min(limit, 10)}
        if market:
            params["market"] = market
        resp = self._get("/search", params) or {}
        return [_simplify(t) for t in ((resp.get("tracks") or {}).get("items") or []) if t]

    def _search_raw(self, q, market=None):
        params = {"q": q, "type": "track", "limit": 10}
        if market:
            params["market"] = market
        resp = self._get("/search", params) or {}
        return [_simplify(t) for t in ((resp.get("tracks") or {}).get("items") or []) if t]

    def tracks_by_isrc(self, isrcs, market=None):
        """{isrc: [canciones]}. Spotify no busca varios ISRC a la vez: es una búsqueda por código."""
        found = {}
        for code in isrcs:
            hits = [t for t in self._search_raw("isrc:%s" % code, market=market) if (t.get("isrc") or "") == code.upper()]
            if hits:
                found[code.upper()] = hits
        return found

    def create_playlist(self, name, description="", public=False):
        body = {"name": name[:100], "public": bool(public)}
        if description:
            body["description"] = description[:300]
        resp = self._call("POST", "/me/playlists", body=body) or {}
        return resp.get("id")

    def add_tracks(self, playlist_id, track_ids, on_progress=None):
        done = 0
        for i in range(0, len(track_ids), self.ADD_BATCH):
            chunk = track_ids[i:i + self.ADD_BATCH]
            self._call("POST", "/playlists/%s/items" % playlist_id,
                       body={"uris": ["spotify:track:%s" % t for t in chunk]})
            done += len(chunk)
            if on_progress:
                on_progress(done)
        return done

    def playlist_name(self, playlist_id):
        resp = self._get("/playlists/%s" % playlist_id, {"fields": "name"}) or {}
        return resp.get("name") or ""

    def playlist_items(self, playlist_id):
        """Para sincronizar: [{"id", "item_id"}] de una playlist tuya en Spotify."""
        return [{"id": t["id"], "item_id": None} for t in self.playlist_tracks(playlist_id)
                if t.get("tipo") == "track" and t.get("id")]


_SP_ID = re.compile(r"(?:open\.spotify\.com/(?:intl-[a-z-]+/)?playlist/|spotify:playlist:)([A-Za-z0-9]{22})")


def _q_spotify(q, maximo=200):
    """Texto libre -> consulta segura para Spotify. En su buscador "artist:", "-palabra",
    OR/AND/NOT y las comillas tienen significado especial; aquí se neutralizan."""
    q = matcher.light(q)
    q = re.sub(r"(?<=\w):|:(?=\w)", " ", q).replace(":", " ")      # "Interlude: 2" no es un filtro
    q = re.sub(r"(^|\s)-+(?=\S)", r"\1", q)                    # "-palabra" excluiría la palabra
    q = re.sub(r"\b(OR|AND|NOT)\b", lambda m: m.group(1).lower(), q)
    q = re.sub(r"\s+", " ", q).strip()
    if len(q) > maximo:
        q = q[:maximo].rsplit(" ", 1)[0]
    return q


def playlist_id_from_text(text):
    """Saca el id de un enlace de Spotify (open.spotify.com/playlist/<id> o spotify:playlist:<id>)."""
    text = (text or "").strip()
    m = _SP_ID.search(text)
    if m:
        return m.group(1)
    return text if re.fullmatch(r"[A-Za-z0-9]{22}", text) else None


def _simplify(t):
    if not t:
        return {"tipo": "vacio", "titulo": "(elemento no disponible)", "artistas": [], "album": "",
                "duracion": 0, "isrc": None, "id": None}
    kind = t.get("type", "track")
    if t.get("is_local"):
        kind = "local"
    return {
        "tipo": kind,  # track | episode | local
        "id": t.get("id"),
        "titulo": t.get("name") or "",
        "artistas": [a.get("name", "") for a in (t.get("artists") or []) if a],
        "album": (t.get("album") or {}).get("name", ""),
        "duracion": round((t.get("duration_ms") or 0) / 1000),
        "explicito": bool(t.get("explicit")),
        "isrc": ((t.get("external_ids") or {}).get("isrc") or "").upper() or None,
    }
