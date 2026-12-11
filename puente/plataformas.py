"""Une Spotify, Tidal y YouTube bajo una misma forma, para pasar playlists entre cualquier pareja.

  Origen  (de dónde se leen las playlists):  playlists(), tracks(id), info_por_enlace(texto)
  Destino (a dónde se pasan):                 by_isrc(), search(), items(), create(), add(), ...

Dirección = letra del origen + "2" + letra del destino (s = Spotify, t = Tidal, y = YouTube):
  "s2t"  Spotify -> Tidal        "t2s"  Tidal -> Spotify
  "y2s"  YouTube -> Spotify      "y2t"  YouTube -> Tidal
  "s2y", "t2y"  hacia YouTube: etapa 2 (aún no; ver PROXIMAMENTE). Para sumarlas basta escribir
                DestinoYouTube con la misma forma que DestinoTidal y agregarla en parejas().
"""
from . import spotify as spotify_mod
from . import tidal as tidal_mod
from . import youtube as youtube_mod

LETRAS = {"s": "spotify", "t": "tidal", "y": "youtube"}
TITULOS = {"spotify": "Spotify", "tidal": "Tidal", "youtube": "YouTube"}
PROXIMAMENTE = {"s2y": "Pasar a YouTube llegará en una próxima versión de Bridge.",
                "t2y": "Pasar a YouTube llegará en una próxima versión de Bridge."}


def direccion(origen, destino):
    """("spotify", "tidal") -> "s2t"."""
    inv = {v: k for k, v in LETRAS.items()}
    return "%s2%s" % (inv[origen], inv[destino])


def servicios(d):
    """"y2s" -> ("youtube", "spotify")."""
    return LETRAS[d[0]], LETRAS[d[2]]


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
    ayuda_enlace = "Ese no parece un enlace de playlist de Tidal. En Tidal: Compartir → Copiar enlace."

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


class OrigenYouTube:
    nombre = "YouTube"
    ayuda_enlace = ("Ese no parece un enlace de playlist de YouTube. En YouTube o YouTube Music: "
                    "Compartir → Copiar enlace (debe tener «list=»).")

    def __init__(self, yt):
        self.yt = yt

    def playlists(self):
        return self.yt.my_playlists()

    def tracks(self, pid):
        return self.yt.playlist_tracks(pid)

    def costo(self, total):
        return youtube_mod.costo_lectura(total)

    def info_por_enlace(self, texto):
        pid = youtube_mod.playlist_id_from_text(texto)
        if not pid:
            return None
        if youtube_mod.es_mix(pid):
            raise youtube_mod.http_util.ApiError(
                400, "mix", pid, mensaje="Las «Mix» las arma YouTube para ti y su API no deja leerlas. "
                                         "Guarda esas canciones en una playlist tuya y pega ese enlace.")
        info = self.yt.playlist_info(pid)
        return dict(info, id=pid, pegada=True)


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

    def __init__(self, sp, td=None, yt=None):
        self.sp = sp
        self.td = td  # solo para saber el país (el mismo de tu cuenta de Tidal)
        self.yt = yt  # si no hay Tidal conectado, el de tu canal de YouTube

    @property
    def market(self):
        return pais(self.td, self.yt)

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


def pais(td=None, yt=None):
    """País del catálogo: el de tu cuenta de Tidal; si no la conectaste, el de tu canal de YouTube;
    si ninguno lo dice, tidal.PAIS_RESPALDO."""
    if td is not None and td.connected():
        return td.country
    if yt is not None and (yt.user() or {}).get("pais"):
        return yt.user()["pais"]
    return tidal_mod.PAIS_RESPALDO


def parejas(sp, td, yt=None):
    """Las direcciones que Bridge sabe hacer: {dirección: (origen, destino)}."""
    out = {
        "s2t": (OrigenSpotify(sp), DestinoTidal(td)),
        "t2s": (OrigenTidal(td), DestinoSpotify(sp, td, yt)),
    }
    if yt is not None:
        out["y2s"] = (OrigenYouTube(yt), DestinoSpotify(sp, td, yt))
        out["y2t"] = (OrigenYouTube(yt), DestinoTidal(td))
    return out


direcciones = parejas  # nombre de las versiones anteriores
