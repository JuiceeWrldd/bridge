"""Inicio de sesión OAuth (Authorization Code + PKCE) y renovación de tokens."""
import secrets
import threading
import time
import urllib.parse

from . import http_util, storage


class OAuthClient:
    name = ""
    titulo = ""        # nombre para mostrar ("YouTube")
    auth_url = ""
    token_url = ""
    scopes = ""
    extra_auth = {}    # parámetros extra del inicio de sesión (Google: access_type=offline)
    aviso_vencida = ""  # por qué pudo vencer la sesión (se suma al mensaje)

    def __init__(self, cfg):
        self.cfg = cfg
        self._pending = {}  # state -> verifier
        self._lock = threading.Lock()

    @property
    def client_id(self):
        return (self.cfg.get("client_id") or "").strip()

    @property
    def client_secret(self):
        return (self.cfg.get("client_secret") or "").strip()

    @property
    def redirect_uri(self):
        return self.cfg["redirect_uri"]

    def configured(self):
        return bool(self.client_id)

    def connected(self):
        t = storage.load_tokens(self.name)
        if not t or t.get("vencida"):
            return False
        return bool(t.get("refresh_token") or t.get("access_token"))

    def vencida(self):
        """True si la sesión se cerró sola (el servicio rechazó renovarla): hay que reconectar."""
        t = storage.load_tokens(self.name) or {}
        return bool(t.get("vencida"))

    def es_mi_estado(self, state):
        with self._lock:
            return state in self._pending

    def login_url(self):
        verifier, challenge = storage.pkce_pair()
        state = secrets.token_urlsafe(24)
        with self._lock:
            self._pending[state] = verifier
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": self.scopes,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
        params.update(self.extra_auth)
        return self.auth_url + "?" + urllib.parse.urlencode(params)

    def _token_form(self, extra):
        form = {"client_id": self.client_id}
        if self.client_secret:
            form["client_secret"] = self.client_secret
        form.update(extra)
        return form

    def _store(self, resp, old=None):
        tokens = dict(old or {})
        tokens["access_token"] = resp["access_token"]
        if resp.get("refresh_token"):
            tokens["refresh_token"] = resp["refresh_token"]
        tokens["expires_at"] = time.time() + int(resp.get("expires_in", 3600)) - 60
        for k in ("user_id", "scope"):
            if resp.get(k) is not None:
                tokens[k] = resp[k]
        tokens.pop("vencida", None)
        storage.save_tokens(self.name, tokens)
        return tokens

    def handle_callback(self, query):
        if query.get("error"):
            raise ValueError("El servicio respondió: %s" % query.get("error"))
        state = query.get("state", "")
        with self._lock:
            verifier = self._pending.pop(state, None)
        if not verifier:
            raise ValueError("La sesión de inicio expiró o no coincide. Vuelve a intentarlo.")
        resp = http_util.request("POST", self.token_url, form=self._token_form({
            "grant_type": "authorization_code",
            "code": query.get("code", ""),
            "redirect_uri": self.redirect_uri,
            "code_verifier": verifier,
        }))
        self._store(resp)
        self.after_login()

    def after_login(self):
        pass

    def access_token(self):
        tokens = storage.load_tokens(self.name)
        titulo = self.titulo or self.name.capitalize()
        if not tokens:
            raise http_util.ApiError(401, "No has conectado %s." % titulo, self.name,
                                     mensaje="No has conectado %s. Conéctalo en el paso 1." % titulo, detener=True)
        if tokens.get("vencida"):
            raise self._error_vencida()
        if time.time() < tokens.get("expires_at", 0):
            return tokens["access_token"]
        if not tokens.get("refresh_token"):
            raise self._marcar_vencida(tokens)
        with self._lock:
            try:
                resp = http_util.request("POST", self.token_url, form=self._token_form({
                    "grant_type": "refresh_token",
                    "refresh_token": tokens["refresh_token"],
                }))
            except http_util.ApiError as e:
                # invalid_grant: la sesión venció o la revocaste. No es un error raro: hay que reconectar.
                if e.status in (400, 401) and "invalid_grant" in (e.body or ""):
                    raise self._marcar_vencida(tokens)
                raise
            if not isinstance(resp, dict) or not resp.get("access_token"):
                raise http_util.ApiError(0, "%s no devolvió una sesión nueva" % titulo, self.token_url)
            return self._store(resp, tokens)["access_token"]

    def _error_vencida(self):
        titulo = self.titulo or self.name.capitalize()
        texto = "La sesión de %s venció. Pulsa «Reconectar» en %s (paso 1) y vuelve a intentarlo." % (titulo, titulo)
        if self.aviso_vencida:
            texto += " " + self.aviso_vencida
        return http_util.ApiError(401, texto, self.name, mensaje=texto, detener=True)

    def _marcar_vencida(self, tokens):
        """Guarda que la sesión venció (sin las claves viejas, que ya no sirven) y devuelve el error amable."""
        guardar = {k: v for k, v in (tokens or {}).items() if k not in ("access_token", "refresh_token", "expires_at")}
        guardar["vencida"] = True
        storage.save_tokens(self.name, guardar)
        return self._error_vencida()

    def disconnect(self):
        storage.save_tokens(self.name, None)
