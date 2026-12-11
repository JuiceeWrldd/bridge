"""Decide qué canción del destino corresponde a cada canción del origen (Spotify, Tidal o YouTube).

Los motivos usan {O} (origen) y {D} (destino); jobs.py los reemplaza por el nombre real.

Orden de intentos:
  1. ISRC (código único de la grabación): coincidencia exacta -> verde.
  2. Búsqueda por texto, de la consulta más precisa a la más amplia (ver search_plan), y puntaje
     por título, artista, duración y tipo de versión.
  3. Último recurso: buscar solo por el artista y elegir por ISRC o por duración (±3 s).

Desde YouTube no hay ISRC: solo texto y duración, con reglas más estrictas (ver _verde_video):
  verde solo si el puntaje es alto, la duración coincide (±3 s) y el título del video era claro
  ("Artista - Canción" del mismo canal, o un canal "Artista - Topic"). Si no, a lo más amarilla.

Semáforo:
  verde    = coincidencia segura
  amarillo = probable, pero conviene revisarla (otra versión, duración distinta, etc.)
  rojo     = no se encontró nada confiable (si muestra un candidato, se puede marcar a mano)

Texto: todo pasa por las mismas funciones, tanto para comparar como para buscar:
  light()  limpia sin perder nada (ancho completo, comillas, espacios raros). Base de las búsquedas.
  norm()   además quita tildes latinas y símbolos, conservando letras de cualquier alfabeto.
  clave()  norm() sin apóstrofos: lo que se compara. Si no queda nada (🔥, "?", "÷"), usa light().
Ninguna función de este módulo debe lanzar errores con texto raro: reciben None, números o listas
mal formadas y devuelven algo razonable.
"""
import difflib
import re
import unicodedata

VERDE, AMARILLO, ROJO = "verde", "amarillo", "rojo"

MAX_QUERY = 100  # largo máximo de una consulta (las APIs fallan o ignoran textos muy largos)

# Palabras que indican una versión distinta de la original. Se buscan como palabras completas
# sobre el texto normalizado ("Alive" no es "live", "Demons" no es "demo").
VERSION_TAGS = {
    "live": ["live", "en vivo", "en directo", "ao vivo"],
    "remix": ["remix", "rmx", "club mix", "extended mix", "dub mix", "radio mix"],
    "acustica": ["acoustic", "acustico", "acustica", "unplugged"],
    "instrumental": ["instrumental"],
    "karaoke": ["karaoke"],
    "sped": ["sped up", "speed up", "nightcore"],
    "slowed": ["slowed", "reverb"],
    "cover": ["cover", "tribute", "originally performed", "in the style of"],
    "demo": ["demo"],
    "extended": ["extended"],
    "regrabada": ["taylor's version"],
}

# ---------------------------------------------------------------- limpieza de texto
_COMILLA_SIMPLE = "'’‘‛`´′ʼʹ‚‹›＇"
_COMILLA_DOBLE = "\"“”„‟″«»＂〝〞"
_TABLA_COMILLAS = {ord(c): "'" for c in _COMILLA_SIMPLE}
_TABLA_COMILLAS.update({ord(c): " " for c in _COMILLA_DOBLE})
# letras latinas que no se descomponen en letra + tilde
_LETRAS_EXTRA = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "đ": "d", "ł": "l",
                               "þ": "th", "ð": "d", "ı": "i"})
_SEPARADORES = re.compile(r"\s+[-–—|·•]\s+")
_FEAT = r"(?:feat\.?|ft\.?|featuring)"


def _texto(s):
    """Cualquier cosa a texto: None -> "", números -> "22", listas -> unidas."""
    if s is None:
        return ""
    if isinstance(s, (list, tuple)):
        return " ".join(_texto(x) for x in s)
    return s if isinstance(s, str) else str(s)


def light(s):
    """Limpieza suave, sin perder símbolos: ＡＢＣ -> ABC, comillas unificadas, sin saltos de línea."""
    # comillas antes y después de NFKC: NFKC convierte "´" en espacio + tilde
    s = unicodedata.normalize("NFKC", _texto(s).translate(_TABLA_COMILLAS)).translate(_TABLA_COMILLAS)
    # saltos de línea, tabulaciones y espacios raros -> espacio; caracteres invisibles (Cf) se quitan
    s = "".join("" if unicodedata.category(c) == "Cf" else
                (" " if unicodedata.category(c)[0] in "CZ" else c) for c in s)
    return re.sub(r"\s+", " ", s).strip()


def strip_accents(s):
    """Quita tildes de letras latinas (canción -> cancion, Motörhead -> Motorhead). Las de otros
    alfabetos se dejan intactas: separar 'が', '봄' o los signos del hindi cambiaría la palabra."""
    out, prev_ascii = [], False
    for ch in unicodedata.normalize("NFC", _texto(s)):
        if unicodedata.category(ch).startswith("M"):  # signo que se suma a la letra anterior
            if not prev_ascii:
                out.append(ch)
            continue
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        if base and base.isascii():
            out.append(base)
            prev_ascii = True
        else:
            out.append(unicodedata.normalize("NFKC", ch))
            prev_ascii = False
    return "".join(out)


def norm(s):
    """Para comparar y buscar: minúsculas, sin tildes latinas, sin símbolos; conserva apóstrofos
    y letras de cualquier alfabeto (japonés, coreano, ruso, árabe, hindi, griego, tailandés...)."""
    s = strip_accents(light(s).casefold()).translate(_LETRAS_EXTRA)
    s = re.sub(r"(?<=[a-z])!(?=[a-z])", "i", s)            # P!nk -> pink
    s = re.sub(r"\$(?=[a-z])|(?<=[a-z])\$", "s", s)        # Ke$ha -> kesha, $uicideboy$ -> suicideboys
    s = re.sub(r"(?<=\w)\.(?=\w)", "", s)                   # M.I.A. -> mia, will.i.am -> william
    s = s.replace("&", " and ")
    s = "".join(c if (c.isalnum() or c == "'" or unicodedata.category(c).startswith("M")) else " "
                for c in s)
    s = re.sub(r"(?<!\w)'+|'+(?!\w)", " ", s)              # comillas sueltas, no las de L'Amour
    return re.sub(r"\s+", " ", s).strip()


def clave(s):
    """Lo que se compara: norm() sin apóstrofos. Si no queda nada (🔥, "?", "÷"), el texto limpio."""
    n = re.sub(r"\s+", " ", norm(s).replace("'", "")).strip()
    return n or light(s).casefold().replace(" ", "")


def _titulo_ligero(title):
    """El título sin versión ni invitados, todavía con sus símbolos: "So What (Radio Edit)" -> "So What"."""
    t = light(title)
    t = re.sub(r"[\(\[\{][^\(\)\[\]\{\}]*[\)\]\}]", " ", t)  # (Remastered 2011), [Radio Edit]
    t = _SEPARADORES.split(t)[0]                              # "- Live", "— 2011 Remaster"
    t = re.sub(r"(?i)(?:^|\s)%s\s.*$" % _FEAT, " ", t)       # "feat. Bomba Estéreo"
    return re.sub(r"\s+", " ", t).strip()


def base_title(title):
    """Título normalizado sin lo que va entre paréntesis, tras ' - ' ni 'feat.'.
    Si así no queda nada (título solo entre paréntesis), usa el título completo."""
    return norm(_titulo_ligero(title)) or norm(title)


def clave_titulo(title):
    b = base_title(title)
    return b.replace("'", "") if b else clave(title)


def version_tags(text):
    low = " %s " % norm(text)
    tags = set()
    for tag, words in VERSION_TAGS.items():
        if any(re.search(r"(?<!\w)%s(?!\w)" % re.escape(w), low) for w in words):
            tags.add(tag)
    if re.search(r"(?<!\w)remaster", low):
        tags.discard("demo")
    return tags


def _lista_artistas(artistas):
    """Lista de artistas como texto, sin vacíos. Separa "A x B" o "A feat. B" en partes (sin quitar
    el original: "Earth, Wind & Fire" o "Tyler, The Creator" quedan enteros)."""
    if not isinstance(artistas, (list, tuple)):
        artistas = [_texto(artistas)]
    out = []
    for a in artistas or []:
        a = light(a)
        if not a:
            continue
        out.append(a)
        partes = [p.strip() for p in re.split(r"(?i)\s+(?:x|with|con|%s)\s+" % _FEAT, a) if p.strip()]
        if len(partes) > 1:
            out.extend(partes)
    return out


def artistas_del_titulo(title):
    """Artistas que vienen dentro del título: "(feat. X)", "(with X & Y)", "(con X)",
    o "Canción - Liz featuring Eddy Herrera" (aquí también Liz)."""
    t = light(title)
    nombres = []
    for m in re.finditer(r"(?i)[\(\[](?:%s|with|con|w/)\s+([^\)\]]+)[\)\]]" % _FEAT, t):
        nombres.append(m.group(1))
    m = re.search(r"(?i)(?:^|\s)%s\s+([^\(\)\[\]]+)$" % _FEAT, t)
    if m:
        nombres.append(m.group(1))
    m = re.search(r"(?i)[-–—(\[]\s*([^()\[\]\-–—]+?)\s+%s\s+" % _FEAT, t)
    if m:
        nombres.append(m.group(1))
    out = []
    for n in nombres:
        for p in re.split(r"(?i)\s*(?:,|&|\band\b|\by\b|\bx\b|/)\s*", n):
            p = p.strip(" -–—")
            if p and p not in out:
                out.append(p)
    return out


# ---------------------------------------------------------------- puntaje
def sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def artist_score(src_artists, cand_artists):
    src = [clave(a) for a in _lista_artistas(src_artists)]
    cand = [clave(a) for a in _lista_artistas(cand_artists)]
    src, cand = [a for a in src if a], [b for b in cand if b]
    if not src or not cand:
        return 0.5  # sin datos: neutro
    best = 0.0
    for a in src:
        for b in cand:
            s = sim(a, b)
            if a and b and (a in b or b in a):
                s = max(s, 0.9)
            best = max(best, s)
    # el artista principal pesa más. Se mira en los dos sentidos porque cada plataforma ordena
    # distinto a los artistas invitados (Tidal: "Liz, Eddy Herrera"; Spotify: "Eddy Herrera").
    main = max(max(sim(src[0], b) for b in cand), max(sim(a, cand[0]) for a in src))
    return 0.6 * main + 0.4 * best


def _segundos(x):
    try:
        return max(0, int(round(float(x or 0))))
    except (TypeError, ValueError):
        return 0


def score(src, cand):
    """Devuelve (puntaje 0-1, motivos[])."""
    reasons = []
    t_src, t_cand = clave_titulo(src.get("titulo")), clave_titulo(cand.get("titulo"))
    t = sim(t_src, t_cand)
    if t_src and t_cand and (t_src in t_cand or t_cand in t_src):
        t = max(t, 0.88)
    a = artist_score(src.get("artistas"), cand.get("artistas"))
    d_src, d_cand = _segundos(src.get("duracion")), _segundos(cand.get("duracion"))
    diff = abs(d_src - d_cand)
    if not d_src or not d_cand:
        d = 0.5
    elif diff <= 3:
        d = 1.0
    elif diff <= 10:
        d = 0.6
    elif diff <= 30:
        d = 0.25
    else:
        d = 0.0
    total = 0.5 * t + 0.32 * a + 0.18 * d

    tags_src = version_tags(_texto(src.get("titulo")) + " " + _texto(src.get("album")))
    video = src.get("video") if isinstance(src.get("video"), dict) else None
    if video:  # en YouTube el "cover" puede venir en cualquier parte del título del video
        tags_src |= version_tags(video.get("titulo")) & {"cover", "karaoke"}
    tags_cand = version_tags(_texto(cand.get("titulo")) + " " + _texto(cand.get("version")))
    # los covers a veces solo se delatan en el nombre del artista ("Tribute Band", "Karaoke Hits")
    tags_cand |= version_tags(cand.get("artistas")) & {"cover", "karaoke"}
    extra = tags_cand - tags_src
    missing = tags_src - tags_cand
    if extra & {"cover", "karaoke"}:
        total = min(total, 0.55)  # un cover o karaoke nunca se marca solo
    if missing & {"cover", "karaoke"}:
        total = min(total, 0.55)  # el origen es un cover: la original no es la misma canción
    if extra:
        total -= 0.25
        reasons.append("En {D} parece versión distinta: " + ", ".join(sorted(extra)))
    if missing:
        total -= 0.15
        reasons.append("En {O} es versión " + ", ".join(sorted(missing)) + " y en {D} no lo dice")
    if t < 0.8:
        reasons.append("El título no coincide del todo")
    if a < 0.5:
        # mismo título pero de otra persona: casi siempre es un cover. Nunca se marca sola.
        total = min(total, 0.55)
        reasons.append("Es de otro artista (posible cover o versión de otra persona)")
    elif a < 0.7:
        reasons.append("El artista no coincide del todo")
    if diff > 5 and d_src and d_cand:
        reasons.append("Duración distinta (%d s de diferencia)" % diff)
    return max(0.0, min(1.0, total)), reasons


def pick_isrc(src, candidates):
    """Entre varias canciones con el mismo ISRC, prefiere la de igual 'explícito' y duración más cercana."""
    def key(c):
        return (
            bool(c.get("explicito")) != bool(src.get("explicito")),
            abs(_segundos(c.get("duracion")) - _segundos(src.get("duracion"))),
        )
    return sorted(candidates, key=key)[0]


def classify_search(src, candidates):
    """Elige el mejor candidato de una búsqueda y le pone color."""
    best, best_score, best_reasons = None, 0.0, []
    for c in candidates or []:
        if not isinstance(c, dict):
            continue
        s, r = score(src, c)
        if s > best_score:
            best, best_score, best_reasons = c, s, r
    if best is None:
        return ROJO, None, 0.0, ["No apareció en la búsqueda de {D}"]
    if isinstance(src.get("video"), dict):
        return _verde_video(src, best, best_score, best_reasons)
    if best_score >= 0.86 and not best_reasons:
        return VERDE, best, best_score, ["Encontrada por búsqueda (título, artista y duración coinciden)"]
    if best_score >= 0.6:
        return AMARILLO, best, best_score, best_reasons or ["Coincidencia probable, revísala"]
    return ROJO, best, best_score, (best_reasons or []) + ["El mejor resultado no es confiable"]


UMBRAL_VIDEO = 0.92


def _verde_video(src, best, best_score, best_reasons):
    """Desde un video de YouTube (sin ISRC): verde solo con todo a favor; si algo falta, amarilla."""
    if best_score < 0.6:
        return ROJO, best, best_score, (best_reasons or []) + ["El mejor resultado no es confiable"]
    d_src, d_cand = _segundos(src.get("duracion")), _segundos(best.get("duracion"))
    claro = bool(src["video"].get("claro"))
    if best_score >= UMBRAL_VIDEO and not best_reasons and d_src and d_cand and abs(d_src - d_cand) <= 3 and claro:
        return VERDE, best, best_score, ["Encontrada por título, artista y duración (coinciden del todo)"]
    motivos = list(best_reasons)
    if not claro:
        motivos.append("El título del video no dice con claridad artista y canción: revísala")
    if d_src and d_cand and 3 < abs(d_src - d_cand) <= 5:
        motivos.append("La duración difiere %d s (el video puede tener intro o final)" % abs(d_src - d_cand))
    elif not (d_src and d_cand):
        motivos.append("Sin duración para comparar")
    if not motivos:
        motivos = ["Coincidencia probable, revísala (desde YouTube se exige más para marcarla sola)"]
    return AMARILLO, best, best_score, motivos


def classify_artist_only(src, candidates):
    """Último recurso, con lo que devolvió buscar solo el artista.

    - Si alguna trae el mismo ISRC, es esa (verde).
    - Si no, la búsqueda normal decide; si sale verde o amarilla, vale.
    - Si no, la del mismo artista con duración a ±3 s se muestra como candidata, pero en rojo:
      nunca se marca sola, porque con solo artista y duración podría ser otra canción.
    """
    candidates = [c for c in candidates or [] if isinstance(c, dict)]
    isrc = (_texto(src.get("isrc")).strip().upper())
    if isrc:
        mismos = [c for c in candidates if _texto(c.get("isrc")).strip().upper() == isrc]
        if mismos:
            return VERDE, pick_isrc(src, mismos), 1.0, ["Mismo código ISRC (encontrada buscando por artista)"]
    color, cand, sc, reasons = classify_search(src, candidates)
    if color != ROJO:
        return color, cand, sc, reasons
    d_src = _segundos(src.get("duracion"))
    cercanas = []
    for c in candidates:
        d_c = _segundos(c.get("duracion"))
        if d_src and d_c and abs(d_src - d_c) <= 3 and artist_score(src.get("artistas"), c.get("artistas")) >= 0.7:
            cercanas.append((abs(d_src - d_c), -sim(clave_titulo(src.get("titulo")), clave_titulo(c.get("titulo"))), c))
    if cercanas:
        cercanas.sort(key=lambda x: (x[0], x[1]))
        return ROJO, cercanas[0][2], 0.58, [
            "Mismo artista y casi la misma duración (±3 s), pero el título no coincide: puede estar en "
            "otro idioma o alfabeto. Márcala a mano solo si es la correcta"]
    return color, cand, sc, reasons


# ---------------------------------------------------------------- búsquedas
def _recorta(q):
    q = re.sub(r"\s+", " ", q).strip()
    if len(q) <= MAX_QUERY:
        return q
    corte = q[:MAX_QUERY]
    return (corte.rsplit(" ", 1)[0] if " " in corte else corte).strip()


def search_plan(src):
    """Consultas de la más precisa a la más amplia, sin repetir: [(consulta, modo)].
    modo "texto" = se elige por título/artista/duración; "artista" = último recurso (ver classify_artist_only)."""
    titulo = src.get("titulo")
    artistas = _lista_artistas(src.get("artistas"))
    a_light = artistas[0] if artistas else ""
    t_light = _titulo_ligero(titulo) or light(titulo)
    a_norm, t_norm = norm(a_light), base_title(titulo)

    textos = []

    def con_variantes(q):
        textos.append(q)
        if "'" in q:  # "Gigi D'Agostino L'Amour Toujours": algunos buscadores fallan con el apóstrofo
            textos.append(q.replace("'", " "))
            textos.append(q.replace("'", ""))

    # 1. artista + título limpio, tal como se escribe (con sus símbolos: P!nk, AC/DC, Ke$ha)
    if a_light and t_light:
        con_variantes("%s %s" % (a_light, t_light))
    # 2. lo mismo normalizado (sin tildes ni símbolos) y sin apóstrofos
    if a_norm and t_norm:
        con_variantes("%s %s" % (a_norm, t_norm))
    elif t_norm:
        con_variantes(t_norm)
    # 3. el título con su versión, si la tiene (live, remix, sped up...)
    if version_tags(titulo):
        completo = _SEPARADORES.sub(" ", light(titulo))
        con_variantes(("%s %s" % (a_light, completo)).strip())
        con_variantes(("%s %s" % (a_norm, norm(titulo))).strip())
    # 4. artistas que vienen dentro del título
    for otro in artistas_del_titulo(titulo):
        if norm(otro) and norm(otro) != a_norm:
            con_variantes("%s %s" % (light(otro), t_light))
    # 5. solo el título
    con_variantes(t_light)
    if t_norm:
        con_variantes(t_norm)

    out, vistos = [], set()
    for q in textos:
        q = _recorta(q)
        k = q.casefold()
        if q and k not in vistos:
            vistos.add(k)
            out.append((q, "texto"))
    # 6. último recurso: solo el artista
    if a_light:
        q = _recorta(a_light)
        if q.casefold() not in vistos:
            out.append((q, "artista"))
    return out


def search_queries(src):
    """Solo las consultas (en orden), para quien no necesita el modo."""
    return [q for q, _ in search_plan(src)]
