"""Thin client for the official Blizzard Game Data API."""
from __future__ import annotations

import time
from dataclasses import dataclass

import requests

TOKEN_URL = "https://oauth.battle.net/token"


@dataclass
class Response:
    status: int
    data: dict | None
    last_modified: str | None


class Blizzard:
    def __init__(self, client_id: str, client_secret: str, region: str = "eu", locale: str = "en_GB"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.region = region
        self.locale = locale
        self.base = f"https://{region}.api.blizzard.com"
        self.session = requests.Session()
        self._token: str | None = None
        self._token_exp = 0.0

    def _ensure_token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        r = self.session.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(self.client_id, self.client_secret),
            timeout=30,
        )
        r.raise_for_status()
        js = r.json()
        self._token = js["access_token"]
        self._token_exp = time.time() + int(js.get("expires_in", 3600))
        return self._token

    def get(self, path: str, namespace: str, retries: int = 4, **params) -> Response:
        """GET a Game Data endpoint. Returns status + parsed JSON (None on error)."""
        params = {"namespace": namespace, "locale": self.locale, **params}
        url = self.base + path
        delay = 1.0
        for attempt in range(retries + 1):
            headers = {"Authorization": f"Bearer {self._ensure_token()}"}
            try:
                r = self.session.get(url, params=params, headers=headers, timeout=60)
            except requests.RequestException:
                if attempt == retries:
                    return Response(0, None, None)
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 401 and attempt < retries:
                self._token = None
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(delay)
                delay *= 2
                continue
            data = None
            if r.status_code == 200:
                try:
                    data = r.json()
                except ValueError:
                    data = None
            return Response(r.status_code, data, r.headers.get("Last-Modified"))
        return Response(0, None, None)
