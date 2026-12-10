import json
from datetime import date, datetime, timedelta

import pytest
import yaml

from cacador.db import DB
from cacador.detect import detect
from cacador.extract import offers_from_embedded, offers_from_json_ld, parse_brl
from cacador.models import Offer
from cacador.notify import brl, format_alert
from cacador.stores import Amazon, KaBuM, MercadoLivre

CFG = {
    "desconto_minimo": 0.5, "desconto_sem_historico": 0.75, "min_dias_historico": 2,
    "janela_dias": 30, "preco_minimo": 0, "realertar_apos_horas": 24,
    "excluir_palavras": ["usado", "recondicionado"],
}
TODAY = date(2026, 12, 10)
NOW = datetime(2026, 12, 10, 12, 0)


@pytest.mark.parametrize("raw,expected", [
    ("R$ 1.299,90", 1299.9), ("1299.90", 1299.9), ("R$\xa0899", 899.0), ("1.299", 1299.0),
    (1299, 1299.0), ("12x de R$ 99,90", 12.0), ("", None), (None, None), (0, None),
])
def test_parse_brl(raw, expected):
    assert parse_brl(raw) == expected


def offer(price, sku="1", store="kabum", title="Placa de Vídeo RTX 4060", list_price=None, gtin=None):
    return Offer(store=store, sku=sku, title=title, price=price, url="https://x", list_price=list_price, gtin=gtin)


def seed_history(db, o_price, days=5, **kw):
    for i in range(days, 0, -1):
        d = TODAY - timedelta(days=i)
        db.record(offer(o_price, **kw), d, datetime.combine(d, datetime.min.time()))


def test_history_drop_alerts():
    db = DB(":memory:")
    seed_history(db, 2000)
    a = detect(db, offer(900), CFG, TODAY, NOW)
    assert a and a.confidence == "alta" and round(a.drop, 2) == 0.55


def test_small_drop_ignored():
    db = DB(":memory:")
    seed_history(db, 2000)
    assert detect(db, offer(1700), CFG, TODAY, NOW) is None          # -15%: nada


def test_promo_tier_between_25_and_50():
    db = DB(":memory:")
    seed_history(db, 2000)
    a = detect(db, offer(1500), CFG, TODAY, NOW)                     # -25% e menor da janela
    assert a.kind == "promo" and a.confidence == "promo"
    assert detect(db, offer(900), CFG, TODAY, NOW).kind == "erro"    # -55%: vira erro, não promo


def test_promo_needs_new_low():
    db = DB(":memory:")
    seed_history(db, 2000)
    seed_history(db, 1400, days=1)                                   # ontem já esteve a 1400
    assert detect(db, offer(1450), CFG, TODAY, NOW) is None          # não é o menor da janela


def test_market_price_by_title():
    from cacador.match import MarketIndex
    db = DB(":memory:")
    z = offer(5699, store="zoom", sku="z1", title="iPhone 17 256GB")
    z.n_lojas = 6
    db.record(z, TODAY, NOW)
    mk = MarketIndex(db, TODAY)
    a = detect(db, offer(2499, store="fastshop", title="Apple iPhone 17 256GB Preto"), CFG, TODAY, NOW, market=mk)
    assert a and a.confidence == "média" and "Zoom" in a.reason and a.ref_price == 5699
    assert detect(db, offer(2499, store="fastshop", sku="2", title="Apple iPhone 17 128GB"), CFG, TODAY, NOW, market=mk) is None


def test_inflated_list_price_without_history_needs_75():
    db = DB(":memory:")
    assert detect(db, offer(900, list_price=2000), CFG, TODAY, NOW) is None   # 55% só no "de": não basta
    a = detect(db, offer(400, list_price=2000), CFG, TODAY, NOW)              # 80%
    assert a and a.confidence == "baixa"


def test_history_beats_fake_list_price():
    db = DB(":memory:")
    seed_history(db, 1000)  # preço normal real é 1000
    # loja diz "de 4000 por 950": não é oferta
    assert detect(db, offer(950, list_price=4000), CFG, TODAY, NOW) is None


def test_cross_store_by_gtin():
    db = DB(":memory:")
    for store in ("amazon", "magalu"):
        db.record(offer(3000, sku="x", store=store, gtin="789"), TODAY, NOW)
    a = detect(db, offer(1200, sku="y", store="kabum", gtin="789"), CFG, TODAY, NOW)
    assert a and "outras lojas" in a.reason


def test_excluded_words_and_dedup():
    db = DB(":memory:")
    seed_history(db, 2000, title="Notebook usado")
    assert detect(db, offer(500, title="Notebook usado"), CFG, TODAY, NOW) is None

    db2 = DB(":memory:")
    seed_history(db2, 2000)
    a = detect(db2, offer(900), CFG, TODAY, NOW)
    db2.record(a.offer, TODAY, NOW)
    db2.mark_alert(a.offer.key, 900, NOW)
    assert detect(db2, offer(900), CFG, TODAY, NOW + timedelta(hours=1)) is None   # mesmo preço: não repete
    assert detect(db2, offer(700), CFG, TODAY, NOW + timedelta(hours=1)) is not None  # caiu mais: avisa


def test_reading_error_flag():
    db = DB(":memory:")
    seed_history(db, 2000)
    a = detect(db, offer(20), CFG, TODAY, NOW)
    assert a.confidence == "conferir"


def test_format_alert():
    db = DB(":memory:")
    seed_history(db, 2000)
    a = detect(db, offer(899.9, title="Monitor <Gamer> & cia"), CFG, TODAY, NOW)
    txt = format_alert(a)
    assert "R$ 899,90" in txt and "&lt;Gamer&gt;" in txt
    assert brl(12345.6) == "R$ 12.345,60"


# ---------------- parsers ----------------
AMAZON_HTML = """
<div data-component-type="s-search-result" data-asin="B0TESTE123">
  <h2><span>SSD Kingston NV2 1TB</span></h2>
  <span class="a-price"><span class="a-offscreen">R$ 299,90</span></span>
  <span class="a-price a-text-price"><span class="a-offscreen">R$ 599,00</span></span>
</div>"""


def test_amazon_parser():
    [o] = Amazon([]).parse(AMAZON_HTML, "https://www.amazon.com.br/s")
    assert (o.sku, o.price, o.list_price) == ("B0TESTE123", 299.9, 599.0)
    assert o.url.endswith("/dp/B0TESTE123")


ML_HTML = """
<li class="ui-search-layout__item"><div class="poly-card">
  <a class="poly-component__title" href="https://produto.mercadolivre.com.br/MLB-123456-fone-x#pos">Fone Bluetooth X</a>
  <s class="andes-money-amount--previous"><span class="andes-money-amount__fraction">1.000</span></s>
  <div class="poly-price__current"><span class="andes-money-amount__fraction">1.299</span><span class="andes-money-amount__cents">90</span></div>
</div></li>"""


def test_ml_parser():
    [o] = MercadoLivre([]).parse(ML_HTML, "https://lista.mercadolivre.com.br/x")
    assert o.sku == "MLB123456" and o.price == 1299.9 and o.list_price is None
    assert "#" not in o.url
    assert MercadoLivre([]).page_url("https://lista.mercadolivre.com.br/games/", 3).endswith("/_Desde_97_NoIndex_True")


def test_kabum_nested_json_string():
    inner = json.dumps({"catalogServer": {"data": [
        {"code": 555, "name": "Mouse Gamer Logitech G203", "price": 199.9, "priceWithDiscount": 149.9,
         "oldPrice": 249.9, "friendlyName": "mouse-gamer-g203", "installmentPrice": 12.5},
    ]}})
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps({"props": {"pageProps": {"data": inner}}})}</script>'
    [o] = KaBuM([]).parse(html, "https://www.kabum.com.br/perifericos")
    assert o.price == 149.9 and o.list_price == 249.9 and o.sku == "555"
    assert o.url == "https://www.kabum.com.br/produto/555/mouse-gamer-g203"


def test_json_ld():
    html = """<script type="application/ld+json">{"@context":"https://schema.org","@type":"ItemList",
    "itemListElement":[{"@type":"ListItem","item":{"@type":"Product","name":"Smart TV 55 4K","sku":"TV55",
    "gtin13":"7891234567890","url":"/tv-55","offers":{"@type":"Offer","price":"1899.00"}}}]}</script>"""
    [o] = offers_from_json_ld("magalu", html, "https://www.magazineluiza.com.br")
    assert o["price"] == 1899.0 and o["gtin"] == "7891234567890" and o["url"].endswith("/tv-55")


def test_installment_never_used_as_price():
    blob = {"items": [{"name": "Console XYZ Pro", "installmentValue": 99.9, "price": "3999.00"}]}
    html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(blob)}</script>'
    [o] = offers_from_embedded("magalu", html, "https://x")
    assert o["price"] == 3999.0


@pytest.mark.parametrize("title,excluded", [
    ("Capa para iPhone 16 Laut", True),
    ("CAPINHA Anti Impacto Galaxy A17", True),
    ("Pelicula Hydrogel para Galaxy S24", True),        # sem acento
    ("Película de Vidro 3D iPhone 15", True),           # com acento
    ("Kit 2 Películas Privacidade iPhone", True),       # "kit N ..." no começo
    ("Capas Silicone iPhone 17 (3 unidades)", True),    # plural
    ("Cabo HDMI 2.1 8K 2m", True),
    ("Case para AirPods Pro", True),
    ("Pulseira para Smartwatch Samsung Couro", True),
    ("Notebook Recondicionado Dell Latitude", True),    # excluir_palavras vale em qualquer lugar
    ("SSD Kingston NV3 1TB, capacidade de leitura 6000MB/s", False),
    ("Notebook Dell 15 com Cabo de força incluso", False),
    ("Gabinete Gamer Mid Tower Showcase RGB", False),
    ("iPhone 16 128GB com capa de brinde", False),       # "capa" no meio: produto de verdade
    ("Cabeçote de impressão Epson", False),              # começa com "cab", mas não é "cabo"
])
def test_exclusion_whole_word_and_prefix(title, excluded):
    from cacador.detect import _excluded
    cfg = yaml.safe_load(open("config.yaml", encoding="utf-8"))["alerta"]
    assert _excluded(title, cfg["excluir_palavras"], cfg["excluir_se_comecar_com"]) is excluded


def test_uma_loja_cara_nao_vira_erro():
    """Caso real: cadeira a R$ 787 na Americanas, R$ 2.399,99 na Colombo (marketplace caro)."""
    db = DB(":memory:")
    db.record(offer(2399.99, sku="c", store="colombo", gtin="790"), TODAY, NOW)
    assert detect(db, offer(787.82, sku="a", store="americanas", gtin="790"), CFG, TODAY, NOW) is None


def test_outras_lojas_usa_a_mais_barata():
    db = DB(":memory:")
    db.record(offer(2399.99, sku="c", store="colombo", gtin="790"), TODAY, NOW)
    db.record(offer(899.99, sku="k", store="kabum", gtin="790"), TODAY, NOW)
    assert detect(db, offer(787.82, sku="a", store="americanas", gtin="790"), CFG, TODAY, NOW) is None
    a = detect(db, offer(399, sku="b", store="americanas", gtin="790"), CFG, TODAY, NOW)
    assert a and a.ref_price == 899.99


def test_historico_proprio_manda_mais_que_outras_lojas():
    db = DB(":memory:")
    for i in (1, 2, 3):
        d = TODAY - timedelta(days=i)
        db.record(offer(800, sku="a", store="americanas", gtin="790"), d, NOW - timedelta(days=i))
    for s in ("colombo", "havan"):
        db.record(offer(2400, sku=s, store=s, gtin="790"), TODAY, NOW)
    assert detect(db, offer(790, sku="a", store="americanas", gtin="790"), CFG, TODAY, NOW) is None


def test_zoom_trava_o_de_inflado():
    class FakeMarket:
        def find(self, title):
            return ("Cadeira X 2 0", 750.0)
    db = DB(":memory:")
    o = offer(780, sku="a", store="americanas", list_price=4000)
    assert detect(db, o, CFG, TODAY, NOW) is not None            # sem a Zoom: "de" inflado passaria
    assert detect(db, o, CFG, TODAY, NOW, market=FakeMarket()) is None


def test_zoom_com_uma_loja_so_nao_e_referencia():
    """Caso real: Redmi Note 17 Pro a R$ 2.429 vs "mercado" R$ 4.999 de um vendedor só na Zoom."""
    from cacador.match import MarketIndex
    db = DB(":memory:")
    t = "Smartphone Xiaomi Redmi Note 17 Pro 5G 256GB 8GB RAM Azul"
    for n, sku in ((1, "z1"), (None, "z2")):
        z = offer(4999.99, store="zoom", sku=sku, title=t)
        z.n_lojas = n
        db.record(z, TODAY, NOW)
    mk = MarketIndex(db, TODAY)
    assert len(mk) == 0
    assert detect(db, offer(2429.91, store="carrefour", title="Smartphone Xiaomi Redmi Note 17 Pro 5G 256GB 8GB RAM Preto"),
                  CFG, TODAY, NOW, market=mk) is None


def test_de_inflado_validacao():
    """'De' é o sinal mais mentiroso: produto barato e desconto dentro do hábito da loja não apitam."""
    from cacador.detect import habito_de
    from cacador.match import PriceIndex
    cfg = dict(CFG, desconto_sem_historico=0.75, sem_historico_preco_minimo=300, margem_habito_de=0.10)
    db = DB(":memory:")
    # headset de R$ 59 "de" R$ 333 (caso real da KaBuM): barato demais pro sinal fraco
    assert detect(db, offer(59.99, sku="h", list_price=333.32, title="Headset Gamer Rise Mode"), cfg, TODAY, NOW) is None
    # loja que mostra ~78% de desconto no "de" o tempo todo: 80% não é anormal lá
    loja = [offer(100, sku=str(i), store="kabum", list_price=455) for i in range(40)]
    cfg2 = dict(cfg, _habito_de=habito_de(loja))
    assert cfg2["_habito_de"]["kabum"] > 0.75
    assert detect(db, offer(2000, sku="n", list_price=10000, title="Notebook Gamer X 16GB 512GB"), cfg2, TODAY, NOW) is None
    # loja que normalmente mostra 30%: 80% abaixo do "de" é anormal de verdade
    cfg3 = dict(cfg, _habito_de={"kabum": 0.30})
    a = detect(db, offer(2000, sku="n", list_price=10000, title="Notebook Gamer X 16GB 512GB"), cfg3, TODAY, NOW)
    assert a and a.confidence == "baixa"


def test_alguem_vende_parecido_entao_nao_e_erro():
    from cacador.match import PriceIndex
    cfg = dict(CFG, desconto_sem_historico=0.75, sem_historico_preco_minimo=300, _habito_de={"americanas": 0.30})
    db = DB(":memory:")
    db.record(offer(2100, sku="k", store="kabum", title="Notebook Acer Aspire Go 15 i5 8GB 512GB"), TODAY, NOW)
    pi = PriceIndex(db, TODAY)
    o = offer(1999, sku="a", store="americanas", list_price=9999, title="Notebook Acer Aspire Go 15 i5 8GB 512GB Prata")
    assert detect(db, o, cfg, TODAY, NOW) is not None                 # sem a trava: "de" de 9.999 apitaria
    assert detect(db, o, cfg, TODAY, NOW, prices=pi) is None          # a KaBuM vende por 2.100: não é erro
