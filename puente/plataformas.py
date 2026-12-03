"""Une Spotify y Tidal bajo una misma forma, para que Bridge funcione en las dos direcciones.

  Origen  (de dónde se leen las playlists):  playlists(), tracks(id)
  Destino (a dónde se pasan):                 by_isrc(), search(), items(), create(), add(), ...

Direcciones:
  "s2t"  Spotify -> Tidal
  "t2s"  Tidal -> Spotify
"""
from . import spotify as spotify_mod
from . import tidal as tidal_mod


class OrigenSpotify:
    nombre = "Spotify"

    def __init__(self, sp):
        self.sp = sp

    def playlists(self):
        return self.sp.playlists()

    def tracks(self, pid):
        return self.sp.playlist_tracks(pid)


class OrigenTidal:
    nombre = "Tidal"

    def __init__(self, td):
        self.td = td

    def playlists(self):
        return self.td.my_playlists()

    def tracks(self, pid):
        return self.td.source_tracks(pid)

    def info_por_enlace(self, texto):
        pid = tidal_mod.playlist_id_from_text(texto)
        if not pid:
            return None
        info = self.td.playlist_info(pid)
        return {"id": pid, "nombre": info["nombre"], "total": info.get("total"), "duenio": "",
                "legible": True, "imagen": info.get("imagen"), "pegada": True}


class DestinoTidal:
    nombre = "Tidal"
    puede_quitar = True
    lote_isrc = 20  # Tidal busca hasta 20 ISRC en una sola llamada

    def __init__(self, td):
        self.td = td

    def by_isrc(self, isrcs):
        return self.td.tracks_by_isrc(isrcs)

    def search(self, q):
        return self.td.search(q)

    def items(self, pid):
        return self.td.playlist_items(pid)

    def details(self, ids):
        return self.td.tracks_by_id(ids)

    def create(self, nombre, publica):
        return self.td.create_playlist(nombre, "", publica)

    def add(self, pid, ids, on_progress=None):
        return self.td.add_tracks(pid, ids, on_progress=on_progress)

    def remove(self, pid, items, on_progress=None):
        return self.td.remove_items(pid, items, on_progress=on_progress)

    def name_of(self, pid):
        return self.td.playlist_name(pid)

    def parse_id(self, texto):
        return tidal_mod.playlist_id_from_text(texto)

    def url(self, pid):
        return "https://tidal.com/playlist/%s" % pid


class DestinoSpotify:
    nombre = "Spotify"
    puede_quitar = False  # por ahora quitar canciones solo está disponible en Tidal
    lote_isrc = 1  # Spotify busca un ISRC por llamada

    def __init__(self, sp, td=None):
        self.sp = sp
        self.td = td  # solo para saber el país (el mismo de tu cuenta de Tidal)

    @property
    def market(self):
        return self.td.country if self.td else None

    def by_isrc(self, isrcs):
        return self.sp.tracks_by_isrc(isrcs, market=self.market)

    def search(self, q):
        return self.sp.search_tracks(q, market=self.market)

    def items(self, pid):
        return self.sp.playlist_items(pid)

    def details(self, ids):
        return []

    def create(self, nombre, publica):
        return self.sp.create_playlist(nombre, "", publica)

    def add(self, pid, ids, on_progress=None):
        return self.sp.add_tracks(pid, ids, on_progress=on_progress)

    def remove(self, pid, items, on_progress=None):
        raise NotImplementedError

    def name_of(self, pid):
        return self.sp.playlist_name(pid)

    def parse_id(self, texto):
        return spotify_mod.playlist_id_from_text(texto)

    def url(self, pid):
        return "https://open.spotify.com/playlist/%s" % pid


def direcciones(sp, td):
    return {
        "s2t": (OrigenSpotify(sp), DestinoTidal(td)),
        "t2s": (OrigenTidal(td), DestinoSpotify(sp, td)),
    }
