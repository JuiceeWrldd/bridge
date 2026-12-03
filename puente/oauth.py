"""Inicio de sesión OAuth (Authorization Code + PKCE) y renovación de tokens."""
import secrets
import threading
import time
import urllib.parse

from . import http_util, storage


class OAuthClient:
    name = ""
    auth_url = ""
    token_url = ""
    scopes = ""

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
        return bool(t and t.get("refresh_token") or (t and t.get("access_token")))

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
        if not tokens:
            raise http_util.ApiError(401, "No has conectado %s." % self.name, self.name)
        if time.time() < tokens.get("expires_at", 0):
            return tokens["access_token"]
        if not tokens.get("refresh_token"):
            raise http_util.ApiError(401, "La sesión de %s venció. Conéctate de nuevo." % self.name, self.name)
        with self._lock:
            resp = http_util.request("POST", self.token_url, form=self._token_form({
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
            }))
            return self._store(resp, tokens)["access_token"]

    def disconnect(self):
        storage.save_tokens(self.name, None)
