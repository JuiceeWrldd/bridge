"""Lectura de playlists y canciones de Spotify (solo lectura: nunca modifica nada en Spotify)."""
from . import http_util, storage
from .oauth import OAuthClient

API = "https://api.spotify.com/v1"
LIKED_ID = "__liked__"


class Spotify(OAuthClient):
    name = "spotify"
    auth_url = "https://accounts.spotify.com/authorize"
    token_url = "https://accounts.spotify.com/api/token"
    scopes = "playlist-read-private playlist-read-collaborative user-library-read"

    def _get(self, path_or_url, params=None):
        url = path_or_url if path_or_url.startswith("http") else API + path_or_url
        return http_util.request(
            "GET", url, params=params,
            headers={"Authorization": "Bearer " + self.access_token()},
            min_interval=0.1,
        )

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
