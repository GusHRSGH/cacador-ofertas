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


def test_kabum_total_pages_from_fixture():
    assert KaBuM([]).total_pages(load("kabum.html")) == 39


# ---------------------------------------------------------------- rotação
class FakeResp:
    def __init__(self, text):
        self.status_code, self.text = 200, text


class FakeHttp:
    def __init__(self):
        self.urls = []

    def get(self, url):
        self.urls.append(url)
        return FakeResp(url)


class FakeStore:
    """Cada 'página' vira 1 produto com sku = a própria URL; 5 páginas por URL."""
    name = "fake"

    def __init__(self, urls):
        self.urls = urls

    def page_url(self, url, page):
        return f"{url}?p={page}"

    def total_pages(self, html):
        return 5

    def parse(self, html, page_url):
        from cacador.models import Offer
        return [Offer(store="fake", sku=page_url, title="Produto qualquer", price=100.0, url=page_url)]


def test_rotation_walks_deep_pages_and_wraps(tmp_path):
    from cacador.__main__ import collect
    from cacador.db import DB
    db = DB(tmp_path / "t.db")
    store = FakeStore(["a", "b"])           # páginas fundas: a3 a4 a5 b3 b4 b5 (6)
    seen = []
    for _ in range(3):                       # 3 rodadas de 4 páginas fundas = 12 = 2 voltas
        http = FakeHttp()
        collect(store, http, pages=2, debug_dir=None, db=db, rotating=4)
        assert http.urls[:4] == ["a?p=1", "a?p=2", "b?p=1", "b?p=2"]   # quentes sempre
        seen.append(http.urls[4:])
    assert seen[0] == ["a?p=3", "a?p=4", "a?p=5", "b?p=3"]
    assert seen[1] == ["b?p=4", "b?p=5", "a?p=3", "a?p=4"]             # deu a volta
    assert seen[2] == ["a?p=5", "b?p=3", "b?p=4", "b?p=5"]


def test_rotation_off_without_db_or_zero():
    from cacador.__main__ import collect
    http = FakeHttp()
    collect(FakeStore(["a"]), http, pages=2, debug_dir=None, db=None, rotating=4)
    assert http.urls == ["a?p=1", "a?p=2"]


def test_vtex_americanas_uses_pix_spot_price():
    from cacador.stores import Americanas
    st = Americanas([])
    html = (FIX / "americanas.json").read_text(encoding="utf-8")
    o = {x.sku: x for x in st.parse(html, "https://www.americanas.com.br/api")}
    a17 = o["8254077"]                       # conferido no site: R$ 1.245 no Pix
    assert a17.price == 1245
    assert a17.list_price == 1383.33         # preço "cheio" vira o "de"
    assert a17.gtin == "7892509144902"
    assert a17.seller == "AMERICANAS SA"
    assert a17.url.startswith("https://www.americanas.com.br/celular-samsung-galaxy-a17")
    assert "999" not in o                    # indisponível fica de fora
    assert st.total_pages(html) == 50        # 8.172 itens, mas a API para na página 50


def test_block_midway_keeps_what_was_collected():
    from cacador.__main__ import collect

    class BlockOnPage2(FakeHttp):
        def get(self, url):
            self.urls.append(url)
            r = FakeResp(url)
            if url.endswith("p=2"):
                r.status_code, r.text = 403, "<title>Just a moment...</title>"
            return r

    class Store1(FakeStore):
        def parse(self, html, page_url):
            return [] if "Just a moment" in html else super().parse(html, page_url)

    http = BlockOnPage2()
    out = collect(Store1(["a", "b"]), http, pages=2, debug_dir=None)
    assert [o.sku for o in out] == ["a?p=1"]     # ficou com a página 1
    assert http.urls == ["a?p=1", "a?p=2"]       # e parou de insistir no site
