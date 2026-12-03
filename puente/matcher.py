"""Decide qué canción del destino corresponde a cada canción del origen (Spotify ⇄ Tidal).

Los motivos usan {O} (origen) y {D} (destino); jobs.py los reemplaza por el nombre real.

Orden de intentos:
  1. ISRC (código único de la grabación): coincidencia exacta -> verde.
  2. Búsqueda por "artista + título" y puntaje por título, artista, duración y tipo de versión.

Semáforo:
  verde    = coincidencia segura
  amarillo = probable, pero conviene revisarla (otra versión, duración distinta, etc.)
  rojo     = no se encontró nada confiable
"""
import difflib
import re
import unicodedata

VERDE, AMARILLO, ROJO = "verde", "amarillo", "rojo"

# Palabras que indican una versión distinta de la original
VERSION_TAGS = {
    "live": ["live", "en vivo", "en directo", "ao vivo"],
    "remix": ["remix", "mix)", "rmx"],
    "acustica": ["acoustic", "acustico", "acustica", "unplugged"],
    "instrumental": ["instrumental"],
    "karaoke": ["karaoke"],
    "sped": ["sped up", "speed up", "nightcore"],
    "slowed": ["slowed", "reverb"],
    "cover": ["cover", "tribute", "originally performed", "in the style of"],
    "demo": ["demo"],
    "extended": ["extended"],
}


def strip_accents(s):
    """Quita tildes de letras latinas (canción -> cancion). Las de otros alfabetos se dejan
    intactas: separar 'が' o '봄' en partes cambiaría la palabra y Tidal no la encontraría."""
    out = []
    for ch in s:
        base = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
        out.append(base if base.isascii() else unicodedata.normalize("NFKC", ch))
    return "".join(out)


def norm(s):
    s = strip_accents((s or "").lower())
    s = s.replace("&", " and ").replace("’", "'")
    # conserva letras de cualquier idioma (japonés, coreano, ruso...), no solo a-z
    s = re.sub(r"[^\w' ]+|_", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def base_title(title):
    """Quita lo que va entre paréntesis y después de ' - ' (feat., remaster, etc.)."""
    t = re.sub(r"[\(\[].*?[\)\]]", " ", title or "")
    t = t.split(" - ")[0]
    t = re.sub(r"\b(feat|ft|featuring)\b.*", " ", t, flags=re.I)
    return norm(t)


def version_tags(text):
    low = strip_accents((text or "").lower())
    tags = set()
    for tag, words in VERSION_TAGS.items():
        if any(w in low for w in words):
            tags.add(tag)
    if "remaster" in low:
        tags.discard("demo")
    return tags


def sim(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def artist_score(src_artists, cand_artists):
    src = [norm(a) for a in src_artists if a]
    cand = [norm(a) for a in cand_artists if a]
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


def score(src, cand):
    """Devuelve (puntaje 0-1, motivos[])."""
    reasons = []
    t_src, t_cand = base_title(src["titulo"]), base_title(cand["titulo"])
    t = sim(t_src, t_cand)
    if t_src and t_cand and (t_src in t_cand or t_cand in t_src):
        t = max(t, 0.88)
    a = artist_score(src["artistas"], cand["artistas"])
    diff = abs((src.get("duracion") or 0) - (cand.get("duracion") or 0))
    if not src.get("duracion") or not cand.get("duracion"):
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

    tags_src = version_tags(src["titulo"] + " " + src.get("album", ""))
    tags_cand = version_tags(cand["titulo"] + " " + cand.get("version", ""))
    # los covers a veces solo se delatan en el nombre del artista ("CoverZounds", "Tribute Band", "Karaoke Hits")
    # Solo palabras completas: "Discovery" o "Coverdale" no son covers.
    artistas_cand = strip_accents(" ".join(cand.get("artistas") or []).lower())
    for tag in ("cover", "karaoke"):
        if any(re.search(r"\b%s\b" % re.escape(w), artistas_cand) for w in VERSION_TAGS[tag]):
            tags_cand.add(tag)
    extra = tags_cand - tags_src
    missing = tags_src - tags_cand
    if extra & {"cover", "karaoke"}:
        total = min(total, 0.55)  # un cover o karaoke nunca se marca solo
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
    if diff > 5 and src.get("duracion") and cand.get("duracion"):
        reasons.append("Duración distinta (%d s de diferencia)" % diff)
    return max(0.0, min(1.0, total)), reasons


def pick_isrc(src, candidates):
    """Entre varias canciones con el mismo ISRC, prefiere la de igual 'explícito' y duración más cercana."""
    def key(c):
        return (
            c.get("explicito") != src.get("explicito"),
            abs((c.get("duracion") or 0) - (src.get("duracion") or 0)),
        )
    return sorted(candidates, key=key)[0]


def classify_search(src, candidates):
    """Elige el mejor candidato de una búsqueda y le pone color."""
    best, best_score, best_reasons = None, 0.0, []
    for c in candidates:
        s, r = score(src, c)
        if s > best_score:
            best, best_score, best_reasons = c, s, r
    if best is None:
        return ROJO, None, 0.0, ["No apareció en la búsqueda de {D}"]
    if best_score >= 0.86 and not best_reasons:
        return VERDE, best, best_score, ["Encontrada por búsqueda (título, artista y duración coinciden)"]
    if best_score >= 0.6:
        return AMARILLO, best, best_score, best_reasons or ["Coincidencia probable, revísala"]
    return ROJO, best, best_score, (best_reasons or []) + ["El mejor resultado no es confiable"]


def search_queries(src):
    title = base_title(src["titulo"]) or norm(src["titulo"])  # título solo entre paréntesis
    artist = norm(src["artistas"][0]) if src["artistas"] else ""
    queries = []
    if artist:
        queries.append("%s %s" % (artist, title))
    # "A Dormir Juntitos - Liz featuring Eddy Herrera": prueba también con los artistas del título
    m = re.search(r"[-(\[]\s*([^()\[\]-]+?)\s+(?:featuring|feat\.?|ft\.?)\s+", src["titulo"], flags=re.I)
    if m and norm(m.group(1)) and norm(m.group(1)) != artist:
        queries.append("%s %s" % (norm(m.group(1)), title))
    queries.append(title)
    # si el título original tenía info de versión (live, remix), inclúyela
    if version_tags(src["titulo"]):
        queries.insert(0, "%s %s" % (artist, norm(src["titulo"])))
    # "Gigi D'Agostino L'Amour Toujours": algunos buscadores fallan con el apóstrofo
    con_variantes = []
    for q in queries:
        con_variantes.append(q)
        if "'" in q:  # justo después de la original, antes de pasar a búsquedas más amplias
            con_variantes += [q.replace("'", " "), q.replace("'", "")]
    queries = con_variantes
    seen, out = set(), []
    for q in queries:
        q = re.sub(r"\s+", " ", q).strip()
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out
