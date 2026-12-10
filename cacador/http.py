from __future__ import annotations

import random
import time

import httpx

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.6",
}

BLOCK_MARKERS = (
    "validatecaptcha", "robot check", "não somos um robô", "access denied",
    "px-captcha", "pardon our interruption", "attention required", "are you a robot",
    # Cloudflare (Pichau, Terabyte): "Just a moment..." com cf-mitigated: challenge
    "<title>just a moment",
    # Mercado Livre: responde 200 mas com tela de "acesse sua conta"
    "gz/account-verification",
)


class Blocked(Exception):
    """O site respondeu com bloqueio/captcha. Não tentamos contornar: só pulamos a loja."""


def looks_blocked(status: int, html: str) -> bool:
    if status in (403, 429, 503):
        return True
    low = html[:60000].lower()
    return any(m in low for m in BLOCK_MARKERS)


class Http:
    def __init__(self, timeout: float = 25, pause: tuple[float, float] = (2.0, 5.0)):
        self.client = httpx.Client(headers=HEADERS, timeout=timeout, follow_redirects=True, http2=False)
        self.pause = pause
        self._last = 0.0

    def get(self, url: str) -> httpx.Response:
        wait = random.uniform(*self.pause) - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        resp = None
        for attempt in range(3):
            try:
                resp = self.client.get(url)
            except httpx.TransportError:
                if attempt == 2:
                    raise
                time.sleep(3 * (attempt + 1))
                continue
            if resp.status_code >= 500 and resp.status_code != 503 and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            break
        self._last = time.monotonic()
        return resp
