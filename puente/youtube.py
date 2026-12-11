"""YouTube (y YouTube Music, que usa las mismas playlists) con la API oficial YouTube Data API v3.

Etapa 1: solo se lee (YouTube → Spotify / Tidal). Escribir en YouTube (crear playlists y agregar
videos) llegará en la etapa 2; los costos ya están en COSTOS para cuando llegue.

Cupo: Google da 10.000 unidades al día por proyecto (más 100 búsquedas aparte) y lo reinicia a
medianoche hora del Pacífico. Bridge lleva la cuenta en data/cuota_youtube.json (ver Cuota).
Leer una playlist cuesta poco: 1 unidad por cada 50 videos (playlistItems.list) + 1 por cada
50 duraciones (videos.list).

Los videos no traen ISRC: artista y título se sacan del texto del video (ver interpretar()).
"""
import json
import math
import re
import threading
from datetime import datetime, timedelta, timezone

from . import http_util, matcher, storage
from .oauth import OAuthClient

API = "https://www.googleapis.com/youtube/v3"

# Unidades de cupo por llamada (developers.google.com/youtube/v3/determine_quota_cost, revisado en dic. 2026)
COSTOS = {
    "channels.list": 1,
    "playlists.list": 1,
    "playlistItems.list": 1,
    "videos.list": 1,
    "search.list": 1,             # además tiene su propio tope: BUSQUEDAS_DIA llamadas al día
    "playlists.insert": 50,       # etapa 2
    "playlistItems.insert": 50,   # etapa 2
}
CUPO_DIA = 10000
BUSQUEDAS_DIA = 100
AVISO_CUPO = 0.8  # desde el 80 % usado se avisa en la tarjeta
POR_PAGINA = 50   # máximo que aceptan playlistItems.list y videos.list


# ---------------------------------------------------------------- hora del Pacífico y cupo
def hora_pacifico(ahora_utc=None):
    """La hora en el Pacífico (EE. UU.), sin depender de la base de husos horarios (en Windows no
    viene con Python). Horario de verano: del 2.º domingo de marzo al 1.er domingo de noviembre, 2:00."""
    ahora = ahora_utc or datetime.now(timezone.utc)
    if ahora.tzinfo is None:
        ahora = ahora.replace(tzinfo=timezone.utc)
    ahora = ahora.astimezone(timezone.utc)

    def domingo(mes, n):
        d = datetime(ahora.year, mes, 1, tzinfo=timezone.utc)
        return d + timedelta(days=(6 - d.weekday()) % 7 + 7 * (n - 1))

    inicio = domingo(3, 2) + timedelta(hours=10)  # 2:00 hora estándar (UTC-8)
    fin = domingo(11, 1) + timedelta(hours=9)     # 2:00 hora de verano (UTC-7)
    desfase = -7 if inicio <= ahora < fin else -8
    return (ahora + timedelta(hours=desfase)).replace(tzinfo=None), desfase


def dia_pacifico(ahora_utc=None):
    return hora_pacifico(ahora_utc)[0].date().isoformat()


def proximo_reinicio(ahora_utc=None):
    """Instante (UTC) de la próxima medianoche del Pacífico, cuando Google renueva el cupo."""
    ahora = ahora_utc or datetime.now(timezone.utc)
    if ahora.tzinfo is None:
        ahora = ahora.replace(tzinfo=timezone.utc)
    local, _ = hora_pacifico(ahora)
    falta = datetime.combine(local.date() + timedelta(days=1), datetime.min.time()) - local
    reinicio = ahora + falta
    # si en medio cambia el horario de verano, la medianoche se corre una hora
    _, desfase_antes = hora_pacifico(ahora)
    _, desfase_despues = hora_pacifico(reinicio)
    return reinicio + timedelta(hours=desfase_antes - desfase_despues)


class Cuota:
    """Lleva la cuenta de las unidades gastadas hoy (día del Pacífico) en data/cuota_youtube.json.

    Es la cuenta de Bridge: si usas el mismo proyecto de Google en otra app, Google puede llevar más.
    """
    ARCHIVO = "cuota_youtube.json"

    def __init__(self, limite=CUPO_DIA, reloj=None):
        try:
            self.limite = max(1, int(limite))
        except (TypeError, ValueError):
            self.limite = CUPO_DIA
        self.reloj = reloj or (lambda: datetime.now(timezone.utc))
        self.lock = threading.Lock()

    def _leer(self):
        hoy = dia_pacifico(self.reloj())
        d = storage.leer_json(self.ARCHIVO, {})
        if not isinstance(d, dict) or d.get("dia") != hoy:
            d = {"dia": hoy, "unidades": 0, "busquedas": 0}
        for k in ("unidades", "busquedas"):
            try:
                d[k] = max(0, int(d.get(k) or 0))
            except (TypeError, ValueError):
                d[k] = 0
        return d

    def estado(self):
        with self.lock:
            d = self._leer()
        reinicio = proximo_reinicio(self.reloj())
        usado = min(d["unidades"], self.limite)
        return {"usado": d["unidades"], "limite": self.limite, "restante": self.limite - usado,
                "busquedas": d["busquedas"], "busquedas_limite": BUSQUEDAS_DIA,
                "poco": usado >= AVISO_CUPO * self.limite, "agotado": usado >= self.limite,
                "renueva": reinicio.astimezone().strftime("%H:%M"), "dia": d["dia"]}

    def restante(self):
        return self.estado()["restante"]

    def reservar(self, unidades, busqueda=False):
        """Anota el gasto de una llamada antes de hacerla. Si ya no alcanza, no deja hacerla."""
        with self.lock:
            d = self._leer()
            if d["unidades"] + unidades > self.limite:
                raise self.error_agotado(d["unidades"])
            if busqueda and d["busquedas"] + 1 > BUSQUEDAS_DIA:
                raise self.error_agotado(d["unidades"], busquedas=True)
            d["unidades"] += unidades
            if busqueda:
                d["busquedas"] += 1
            storage.guardar_json(self.ARCHIVO, d)

    def agotar(self):
        """Google dijo que se acabó el cupo: la cuenta local lo refleja (aunque llevara menos)."""
        with self.lock:
            d = self._leer()
            d["unidades"] = max(d["unidades"], self.limite)
            storage.guardar_json(self.ARCHIVO, d)

    def error_agotado(self, usado=None, busquedas=False, de_google=False):
        renueva = proximo_reinicio(self.reloj()).astimezone().strftime("%H:%M")
        if busquedas:
            que = "las %d búsquedas diarias de YouTube" % BUSQUEDAS_DIA
        else:
            que = "el cupo diario de YouTube (%s unidades)" % _miles(self.limite)
        texto = ("Se acabó %s%s. Google lo renueva a medianoche hora del Pacífico: a las %s de tu PC. "
                 "Lo que ya se hizo queda hecho; vuelve a intentarlo después de esa hora."
                 % (que, " según Google" if de_google else "", renueva))
        return http_util.ApiError(429, texto, "cupo de YouTube", mensaje=texto, detener=True)


def _miles(n):
    return "{:,}".format(int(n)).replace(",", ".")


def costo_lectura(total):
    """Unidades para leer una playlist de `total` videos: una página de videos y una de duraciones
    por cada 50."""
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = POR_PAGINA
    return 2 * max(1, math.ceil(max(total, 0) / POR_PAGINA))


# ---------------------------------------------------------------- del video a la canción
_RUIDO = set("""
official oficial officiel ufficiale offizielles music musica musical video videos videoclip clip
audio lyric lyrics letra letras lyrical visualizer visualiser hd hq 4k 8k 1080p 720p 60fps mv m v
explicit explicito clean sub subs subtitulado subtitulada subtitulos subtitles espanol english ingles
traducida traduccion traducido con with y and the color coded han rom eng version full premiere
estreno remasterizado en
""".split())
_FEAT = r"(?:feat\.?|ft\.?|featuring)"
_SEP = re.compile(r"\s+[-–—~]\s+|\s+[-–—]|[-–—]\s+")
_CANAL_SOBRA = re.compile(r"(?i)(?:\s*-\s*topic|vevo|\s+(?:official|oficial|music|musica|música|tv|channel|canal))+\s*$")


def _es_ruido(texto):
    """True si un trozo como "(Official Music Video)" o "[Letra]" no dice nada de la canción."""
    n = matcher.norm(texto)
    if not n:
        return True
    if re.match(r"^prod(?:\.|uced)?\b|^prod by\b", n):  # (prod. by X): el productor, no el artista
        return True
    if re.fullmatch(r"(?:19|20)\d\d", n):  # (2019)
        return True
    return all(p in _RUIDO for p in n.split())


def canal_como_artista(canal):
    """"Bad Bunny - Topic" -> "Bad Bunny"; "TaylorSwiftVEVO" -> "TaylorSwift"; "Shakira Official" -> "Shakira"."""
    c = matcher.light(canal)
    previo = None
    while c and c != previo:
        previo = c
        c = _CANAL_SOBRA.sub("", c).strip()
    return c


def _mismo_artista(a, b):
    ka, kb = matcher.clave(a).replace(" ", ""), matcher.clave(b).replace(" ", "")
    if not ka or not kb:
        return False
    if ka == kb or (min(len(ka), len(kb)) >= 3 and (ka in kb or kb in ka)):
        return True
    return matcher.sim(ka, kb) >= 0.85


def _partir_artistas(texto):
    """"Bad Bunny ft. Bomba Estéreo" -> ["Bad Bunny", "Bomba Estéreo"]. "&" y "," no se parten:
    "Simon & Garfunkel" y "Earth, Wind & Fire" son un solo artista (el emparejador ya compara por partes)."""
    partes = [p.strip(" -–—") for p in re.split(r"(?i)\s+(?:%s|x|with)\s+" % _FEAT, matcher.light(texto))]
    return [p for p in partes if p]


def _descripcion_topic(descripcion):
    """Las descripciones automáticas de YouTube Music: "Provided to YouTube by …", luego
    "Canción · Artista 1 · Artista 2" y luego el álbum. Devuelve (titulo, artistas, album) o None."""
    lineas = [matcher.light(x) for x in matcher._texto(descripcion).splitlines()]
    lineas = [x for x in lineas if x]
    for i, x in enumerate(lineas):
        if x.lower().startswith("provided to youtube by") and i + 1 < len(lineas):
            partes = [p.strip() for p in lineas[i + 1].split("·")]
            partes = [p for p in partes if p]
            if len(partes) >= 2:
                album = lineas[i + 2] if i + 2 < len(lineas) and not lineas[i + 2].startswith(("℗", "©")) else ""
                return partes[0], partes[1:], album
    return None


def interpretar(titulo, canal="", descripcion="", categoria=None):
    """Saca artista y canción del texto de un video. Nunca lanza errores.

    Devuelve {"titulo", "artistas", "album", "claro", "como"}:
      como = "topic"     canal automático de YouTube Music ("Artista - Topic"): el artista es seguro
             "separado"  "Artista - Canción" y el artista coincide con el canal
             "texto"     "Artista - Canción" pero el canal es otro (sello, canal de letras...)
             "canal"     no hay "Artista - Canción": se usa el canal como artista
      claro = si se puede confiar en ese artista y título para marcar en verde.
    """
    titulo_v = matcher.light(titulo)
    canal_l = matcher.light(canal)
    canal_art = canal_como_artista(canal_l)
    es_topic = bool(re.search(r"(?i)\s-\s*topic$", canal_l))

    if es_topic:
        d = _descripcion_topic(descripcion)
        if d:
            return {"titulo": d[0], "artistas": d[1], "album": d[2], "claro": True, "como": "topic"}
        return {"titulo": titulo_v, "artistas": [canal_art] if canal_art else [], "album": "",
                "claro": bool(canal_art and titulo_v), "como": "topic"}

    t = titulo_v
    # 1. quitar lo que no es la canción: (Official Video), [Lyrics], 【MV】, (Audio), (prod. X)...
    def grupo(m):
        if _es_ruido(m.group(1)):
            return " "
        dentro = m.group(1).strip()
        if re.match(r"(?i)(?:%s|with|con)\s" % _FEAT, dentro):
            return m.group(0)  # (feat. X & Y): se deja tal cual, con sus artistas
        # "(Official Video Remastered)" -> "(Remastered)": se quitan las palabras de relleno
        palabras = [w for w in dentro.split() if matcher.norm(w) not in _RUIDO]
        return " (%s) " % " ".join(palabras) if palabras else " "
    for _ in range(3):
        t = re.sub(r"[\(\[【{]([^\(\)\[\]【】{}]*)[\)\]】}]", grupo, t)
    # "Canción | Official Video" o "Canción // Letra"
    trozos = [x.strip() for x in re.split(r"\s+(?:\||//|‖)\s+|\s*｜\s*", t) if x.strip()]
    utiles = [x for x in trozos if not _es_ruido(x)]
    sobran_trozos = len(utiles) > 1
    t = utiles[0] if utiles else t
    # al final y sin paréntesis ("Canción Official Video"); una canción que se llame "Video" no se toca
    t = re.sub(r"(?i)\s+(?:official\s+(?:music\s+|lyric\s+)?(?:video|audio)|lyrics?\s+video|video\s+oficial|audio\s+oficial)\s*$", "", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—~|:")

    # 2. "Artista - Canción"
    partes = _SEP.split(t, maxsplit=1)
    if len(partes) == 2 and partes[0].strip() and partes[1].strip():
        izq, der = partes[0].strip(), partes[1].strip()
        if not _mismo_artista(izq, canal_art) and canal_art and _mismo_artista(der, canal_art):
            izq, der = der, izq  # "Canción - Artista"
        der = _sin_comillas(der)
        artistas = _partir_artistas(izq)
        coincide = bool(canal_art) and any(_mismo_artista(a, canal_art) for a in artistas + [izq])
        claro = coincide and not sobran_trozos and (categoria in (None, "", "10"))
        return {"titulo": der, "artistas": artistas or [izq], "album": "", "claro": claro,
                "como": "separado" if coincide else "texto"}

    # 3. Artista 'Canción' o Artista「Canción」 (habitual en K-pop y J-pop)
    m = re.match(r"^(.*?)\s*(?:「([^」]+)」|『([^』]+)』|“([^”]+)”|\"([^\"]+)\"|(?<!\w)'([^']+)'(?!\w))\s*(.*)$", t)
    if m:
        dentro = next(g for g in m.groups()[1:6] if g)
        antes = m.group(1).strip(" -–—_:")
        if antes:
            artistas = _partir_artistas(antes)
            coincide = bool(canal_art) and any(_mismo_artista(a, canal_art) for a in artistas)
            return {"titulo": dentro.strip(), "artistas": artistas, "album": "",
                    "claro": coincide and not sobran_trozos, "como": "separado" if coincide else "texto"}
        t = dentro.strip()

    # 4. Solo el título: el artista es el canal (sin "VEVO", "Official"...). Nunca es claro.
    return {"titulo": t or titulo_v, "artistas": [canal_art] if canal_art else [], "album": "",
            "claro": False, "como": "canal"}


def _sin_comillas(t):
    t = t.strip()
    for a, b in (("'", "'"), ('"', '"'), ("“", "”"), ("「", "」"), ("『", "』"), ("‘", "’")):
        if len(t) > 2 and t.startswith(a) and t.endswith(b):
            return t[1:-1].strip()
    m = re.match(r"^['\"“‘「『](.+?)['\"”’」』](\s.*)?$", t)  # 'Canción' (feat. X) o 'Canción' M/V
    if m and m.group(2):
        resto = "" if _es_ruido(m.group(2)) else m.group(2)
        return (m.group(1) + resto).strip()
    return t


_ISO = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$")


def duracion_iso(valor):
    """"PT4M13S" -> 253. Cualquier otra cosa -> 0."""
    m = _ISO.match(matcher._texto(valor).strip().upper())
    if not m:
        return 0
    d, h, mi, s = m.groups()
    return int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + int(round(float(s or 0)))


def video_a_cancion(item, video):
    """Un elemento de playlist (y los datos del video, si YouTube los dio) -> canción para Bridge."""
    item = item if isinstance(item, dict) else {}
    sn = item.get("snippet") or {}
    vid = (item.get("contentDetails") or {}).get("videoId") or (sn.get("resourceId") or {}).get("videoId")
    titulo_item = matcher.light(sn.get("title"))
    if not isinstance(video, dict) or not video:
        privado = (item.get("status") or {}).get("privacyStatus") == "private" or titulo_item == "Private video"
        return {"tipo": "no_disponible", "id": vid, "titulo": titulo_item or "(video no disponible)",
                "artistas": [], "album": "", "duracion": 0, "isrc": None,
                "motivo": ("Video privado en YouTube: no se puede leer" if privado
                           else "Video eliminado o no disponible en YouTube")}
    vs = video.get("snippet") or {}
    canal = vs.get("channelTitle") or sn.get("videoOwnerChannelTitle") or ""
    info = interpretar(vs.get("title") or titulo_item, canal, vs.get("description"), vs.get("categoryId"))
    return {"tipo": "track", "id": vid, "titulo": info["titulo"], "artistas": info["artistas"],
            "album": info["album"], "duracion": duracion_iso((video.get("contentDetails") or {}).get("duration")),
            "isrc": None,
            "video": {"titulo": matcher.light(vs.get("title") or titulo_item), "canal": matcher.light(canal),
                      "claro": info["claro"], "como": info["como"],
                      "url": "https://www.youtube.com/watch?v=%s" % vid}}


# ---------------------------------------------------------------- enlaces
_LISTA = re.compile(r"[?&]list=([A-Za-z0-9_-]+)|/browse/(VL[A-Za-z0-9_-]+)")
_ID_SUELTO = re.compile(r"^(?:PL|OL|UU|FL|LL|LM|RD|VL)[A-Za-z0-9_-]*$")


def playlist_id_from_text(text):
    """Saca el id de una playlist: youtube.com/playlist?list=…, music.youtube.com/playlist?list=…,
    watch?v=…&list=…, o el id suelto (PL…)."""
    text = matcher.light(text)
    m = _LISTA.search(text)
    pid = (m.group(1) or m.group(2)) if m else (text if _ID_SUELTO.match(text) else None)
    if pid and pid.startswith("VL") and len(pid) > 4:  # algunos enlaces de YouTube Music anteponen "VL"
        pid = pid[2:]
    return pid


def es_mix(pid):
    return bool(pid) and pid.startswith("RD")


# ---------------------------------------------------------------- cliente
class YouTube(OAuthClient):
    name = "youtube"
    titulo = "YouTube"
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    token_url = "https://oauth2.googleapis.com/token"
    # Etapa 1 solo lee. La etapa 2 (pasar a YouTube) necesitará ".../auth/youtube" y reconectar.
    scopes = "https://www.googleapis.com/auth/youtube.readonly"
    # offline: para recibir la clave que renueva la sesión; consent: para que la den cada vez que te conectas
    extra_auth = {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"}
    aviso_vencida = ("Mientras tu app de Google Cloud esté en modo «Prueba», Google cierra la sesión "
                     "cada 7 días: es normal, solo hay que reconectar.")

    def __init__(self, cfg, cuota=None):
        super().__init__(cfg)
        self.cuota = cuota or Cuota(cfg.get("cupo_diario") or CUPO_DIA)

    def configured(self):
        return bool(self.client_id and self.client_secret)

    def _call(self, metodo_api, path, params=None):
        token = self.access_token()  # si la sesión venció, su propio aviso (sin gastar cupo)
        self.cuota.reservar(COSTOS[metodo_api], busqueda=metodo_api == "search.list")
        try:
            return http_util.request("GET", API + path, params=params, min_interval=0.05,
                                     headers={"Authorization": "Bearer " + token}) or {}
        except http_util.ApiError as e:
            raise self._traducir(e)

    def _traducir(self, e):
        """Los errores de Google, en palabras claras."""
        if e.mensaje:
            return e
        razon = ""
        try:
            err = (json.loads(e.body) or {}).get("error") or {}
            razon = ((err.get("errors") or [{}])[0].get("reason") or err.get("status") or "")
        except (ValueError, TypeError, AttributeError, IndexError):
            pass
        if razon in ("quotaExceeded", "dailyLimitExceeded"):
            self.cuota.agotar()
            return self.cuota.error_agotado(de_google=True)
        if razon in ("accessNotConfigured", "SERVICE_DISABLED") or "has not been used in project" in e.body:
            e.mensaje = ("La API de YouTube no está activada en tu proyecto de Google Cloud. En console.cloud.google.com "
                         "→ APIs y servicios → Biblioteca, busca «YouTube Data API v3» y pulsa Habilitar. "
                         "Luego vuelve a intentarlo.")
            e.detener = True
        elif e.status == 401:
            e.mensaje = ("YouTube rechazó la sesión (401). Pulsa «Desconectar» en YouTube (paso 1) y vuelve a "
                         "conectarlo.")
            e.detener = True
        elif e.status == 403 and razon in ("playlistItemsNotAccessible", "forbidden", "channelClosed"):
            e.mensaje = "YouTube no deja leer esa playlist (es privada y no es tuya, o el canal se cerró)."
        elif e.status == 403 and razon in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"):
            e.mensaje = "A Bridge le falta un permiso de YouTube. Desconecta YouTube y vuelve a conectarlo."
            e.detener = True
        return e

    # ---------- usuario ----------
    def after_login(self):
        user = {"id": None, "nombre": "", "pais": None, "megusta": None}
        try:
            r = self._call("channels.list", "/channels", {"part": "snippet,contentDetails", "mine": "true"})
            ch = (r.get("items") or [{}])[0]
            sn = ch.get("snippet") or {}
            user.update(id=ch.get("id"), nombre=sn.get("title") or "", pais=sn.get("country") or None,
                        megusta=((ch.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("likes") or None)
        except http_util.ApiError:
            pass  # sin canal o sin datos: igual se puede pegar el enlace de una playlist
        tokens = storage.load_tokens(self.name) or {}
        tokens["user"] = user
        storage.save_tokens(self.name, tokens)

    def user(self):
        t = storage.load_tokens(self.name) or {}
        return t.get("user") or {}

    # ---------- leer ----------
    def my_playlists(self):
        u = self.user()
        out = []
        if u.get("megusta"):
            try:  # "Videos que me gustan": solo se pide cuántos tiene
                r = self._call("playlistItems.list", "/playlistItems",
                               {"part": "id", "playlistId": u["megusta"], "maxResults": 1})
                out.append({"id": u["megusta"], "nombre": "Videos que me gustan",
                            "total": (r.get("pageInfo") or {}).get("totalResults"), "duenio": u.get("nombre") or "",
                            "legible": True, "imagen": None})
            except http_util.ApiError as e:
                if e.detener:
                    raise
        token, paginas = None, 0
        while paginas < 40:
            params = {"part": "snippet,contentDetails", "mine": "true", "maxResults": POR_PAGINA}
            if token:
                params["pageToken"] = token
            r = self._call("playlists.list", "/playlists", params)
            out.extend(_playlist(p) for p in r.get("items") or [] if isinstance(p, dict) and p.get("id"))
            token, paginas = r.get("nextPageToken"), paginas + 1
            if not token:
                break
        return out

    def playlist_info(self, playlist_id):
        r = self._call("playlists.list", "/playlists", {"part": "snippet,contentDetails", "id": playlist_id})
        items = r.get("items") or []
        if not items:
            raise http_util.ApiError(404, "No encontré esa playlist en YouTube", playlist_id,
                                     mensaje="No encontré esa playlist en YouTube, o es privada y no es tuya.")
        return _playlist(items[0])

    def playlist_tracks(self, playlist_id):
        """Los videos de la playlist, en orden, convertidos en canciones (ver video_a_cancion)."""
        items, token, paginas = [], None, 0
        while paginas < 400:  # 20.000 videos: el máximo de una playlist de YouTube es 5.000
            params = {"part": "snippet,contentDetails,status", "playlistId": playlist_id, "maxResults": POR_PAGINA}
            if token:
                params["pageToken"] = token
            r = self._call("playlistItems.list", "/playlistItems", params)
            items.extend(x for x in r.get("items") or [] if isinstance(x, dict))
            token, paginas = r.get("nextPageToken"), paginas + 1
            if not token:
                break
        ids = []
        for it in items:
            vid = (it.get("contentDetails") or {}).get("videoId")
            if vid and vid not in ids:
                ids.append(vid)
        videos = {}
        for i in range(0, len(ids), POR_PAGINA):
            r = self._call("videos.list", "/videos", {"part": "snippet,contentDetails", "id": ",".join(ids[i:i + POR_PAGINA]),
                                                      "maxResults": POR_PAGINA})
            for v in r.get("items") or []:
                if isinstance(v, dict) and v.get("id"):
                    videos[v["id"]] = v
        return [video_a_cancion(it, videos.get((it.get("contentDetails") or {}).get("videoId"))) for it in items]


def _playlist(p):
    sn = p.get("snippet") or {}
    th = sn.get("thumbnails") or {}
    img = next((th[k]["url"] for k in ("medium", "default", "high") if isinstance(th.get(k), dict) and th[k].get("url")), None)
    return {"id": p["id"], "nombre": sn.get("title") or "(sin nombre)",
            "total": (p.get("contentDetails") or {}).get("itemCount"), "duenio": sn.get("channelTitle") or "",
            "legible": True, "imagen": img}
