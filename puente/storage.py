"""Configuración, tokens y caché guardados solo en la carpeta de la app."""
import base64
import hashlib
import json
import os
import secrets
import threading
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")

_lock = threading.Lock()

DEFAULT_CONFIG = {
    "puerto": 8888,
    "spotify": {
        "client_id": "",
        "redirect_uri": "http://127.0.0.1:8888/callback/spotify",
    },
    "tidal": {
        "client_id": "",
        "client_secret": "",
        "redirect_uri": "http://127.0.0.1:8888/callback/tidal",
        "pais_por_defecto": "CO",
    },
}


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_config():
    cfg = _read_json(CONFIG_PATH, None)
    if cfg is None:
        # primera vez: crea config.json para que solo tengas que pegar tus Client ID
        if not os.path.exists(CONFIG_PATH):
            _write_json(CONFIG_PATH, DEFAULT_CONFIG)
        return json.loads(json.dumps(DEFAULT_CONFIG))
    # completar claves faltantes con los valores por defecto
    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for key, val in cfg.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key].update(val)
        else:
            merged[key] = val
    return merged


def load_tokens(provider):
    with _lock:
        return _read_json(os.path.join(DATA_DIR, "tokens.json"), {}).get(provider)


def save_tokens(provider, tokens):
    with _lock:
        path = os.path.join(DATA_DIR, "tokens.json")
        allt = _read_json(path, {})
        if tokens is None:
            allt.pop(provider, None)
        else:
            allt[provider] = tokens
        _write_json(path, allt)


# ---------- vínculos Spotify -> Tidal (para sincronizar) ----------
def _links_path():
    return os.path.join(DATA_DIR, "vinculos.json")


def load_links():
    with _lock:
        return _read_json(_links_path(), {})


def save_link(spotify_id, tidal_id, nombre):
    with _lock:
        links = _read_json(_links_path(), {})
        links[spotify_id] = {"tidal_id": tidal_id, "nombre": nombre, "actualizado": time.strftime("%Y-%m-%d %H:%M")}
        _write_json(_links_path(), links)


def remove_link(spotify_id):
    with _lock:
        links = _read_json(_links_path(), {})
        if links.pop(spotify_id, None) is not None:
            _write_json(_links_path(), links)


class MatchCache:
    """Recuerda canciones ya emparejadas para no gastar búsquedas repitiendo."""

    def __init__(self):
        self.path = os.path.join(DATA_DIR, "cache_tidal.json")
        self.data = _read_json(self.path, {})
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            return self.data.get(key)

    def put(self, key, value):
        with self.lock:
            self.data[key] = value

    def save(self):
        with self.lock:
            _write_json(self.path, self.data)


def pkce_pair():
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge
