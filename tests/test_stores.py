"""Parsers de loja contra HTML real (trechos salvos em tests/fixtures/)."""
import time
from pathlib import Path

import pytest

from cacador.http import looks_blocked
from cacador.stores import KaBuM

FIX = Path(__file__).parent / "fixtures"


def load(name):
    return (FIX / name).read_text(encoding="utf-8")


def kabum(_):
    return {o.sku: o for o in KaBuM([]).parse(load("kabum.html"), "https://www.kabum.com.br/hardware")}


def test_kabum_campaign_price_wins_while_active(monkeypatch):
    # produto 1032835: Pix normal 464,07, campanha relâmpago 371,07 (dez/2026)
    monkeypatch.setattr(time, "time", lambda: 1797000000)
    o = kabum(None)
    camp = o["1032835"]
    assert camp.price == 371.07
    assert camp.list_price == 499.0
    assert camp.url == f"https://www.kabum.com.br/produto/1032835/{camp.url.rsplit('/', 1)[-1]}"


def test_kabum_campaign_ignored_after_it_ends(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1798722000 + 3600)
    assert kabum(None)["1032835"].price == 464.07


def test_kabum_regular_and_unavailable(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: 1797000000)
    o = kabum(None)
    assert o["1049973"].price == 4742.07          # priceWithDiscount (Pix), não o de cartão
    assert o["1049973"].list_price == 5099.0
    assert "1" not in o                            # available: false fica de fora
    assert len(o) == 2                             # banner de campanha NÃO vira produto


def test_kabum_broken_layout_gives_zero_not_garbage():
    html = '<script id="__NEXT_DATA__" type="application/json">{"x": {"name": "OFERTAS KABUM", "price": 10}}</script>'
    assert KaBuM([]).parse(html, "https://www.kabum.com.br/hardware") == []


@pytest.mark.parametrize("status,html", [
    (403, "<html><head><title>Just a moment...</title></head></html>"),                       # Cloudflare
    (200, '<a href="https://www.mercadolivre.com.br/gz/account-verification">Sou novo</a>'),  # ML login
    (503, "<title>Amazon.com.br Algo deu errado</title>"),
])
def test_block_pages_detected(status, html):
    assert looks_blocked(status, html)
