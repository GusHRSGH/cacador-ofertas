import json

from cacador.db import DB
from cacador.detect import detect
from cacador.match import SiblingIndex
from cacador.models import Alert, Offer
from cacador.recheck import page_state, recheck, verdict
from tests.test_core import CFG, NOW, TODAY


def of(price, sku, title, store="fastshop"):
    return Offer(store=store, sku=sku, title=title, price=price, url=f"https://x/{sku}")


def test_irma_de_outra_cor_mais_cara_vira_alerta():
    a = of(2999, "1", "Apple iPhone 17 256GB Azul")
    b = of(6999, "2", "Apple iPhone 17 256GB Preto")
    c = of(7199, "3", "Apple iPhone 17 256GB Lavanda")
    sib = SiblingIndex([a, b, c])
    al = detect(DB(":memory:"), a, CFG, TODAY, NOW, siblings=sib)
    assert al and al.ref_price == 6999 and "mesma loja" in al.reason
    assert detect(DB(":memory:"), b, CFG, TODAY, NOW, siblings=sib) is None   # a cara não alerta


def test_irma_nao_confunde_produto_diferente():
    offers = [
        of(1099, "1", "Celular Realme Note 70 256GB 8 GB"), of(4499, "2", "Celular Motorola Razr 70 256GB 8 GB"),
        of(2706, "3", "Monitor de Referência 95W HS 7 Branco"), of(5413, "4", "Par de Monitores de Referência 95W HS 7"),
        of(3000, "5", "Galaxy S26 256GB"), of(8729, "6", "Galaxy S26+ 256GB"),
        of(3000, "7", "Notebook Dell Pro 16"), of(9000, "8", "Notebook Dell Pro 16"),      # mesmo título: não diz o que muda
        of(900, "9", "Gabinete Z20 Preto", store="waz"), of(2500, "10", "Gabinete Z20 Branco", store="kabum"),  # loja diferente
    ]
    sib = SiblingIndex(offers)
    assert not any(sib.prices(o) for o in offers)


def test_irma_barata_abaixo_do_minimo_nao_alerta():
    a, b = of(99, "1", "Mouse Gamer X9 Preto"), of(299, "2", "Mouse Gamer X9 Branco")
    assert detect(DB(":memory:"), a, CFG, TODAY, NOW, siblings=SiblingIndex([a, b])) is None


def ld(price, avail="InStock"):
    return ('<script type="application/ld+json">' + json.dumps({
        "@type": "Product", "name": "X", "offers": {"price": price, "availability": f"https://schema.org/{avail}"}})
        + "</script>")


def test_estado_da_pagina():
    assert page_state(ld(1000)) == (1000.0, True)
    assert verdict(900, ld(1000))[0] == "ok"          # cartão x Pix: dentro da margem
    assert verdict(900, ld(4000))[0] == "some"        # loja já corrigiu
    assert verdict(900, ld(900, "OutOfStock"))[0] == "some"
    assert verdict(900, "<html>nada</html>")[0] == "?"


class FakeResp:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status


class FakeHttp:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url):
        self.calls.append(url)
        p = self.pages[url]
        if isinstance(p, Exception):
            raise p
        return p


def alert(sku, price, kind="erro", conf="alta"):
    return Alert(of(price, sku, f"Produto {sku} 1TB"), price * 3, 0.66, "teste", conf, kind=kind)


def test_reconferir_filtra_e_avisa():
    ok, fixed, broken, blocked, promo = (alert("1", 900), alert("2", 900), alert("3", 900),
                                         alert("4", 900), alert("5", 900, kind="promo", conf="promo"))
    http = FakeHttp({"https://x/1": FakeResp(ld(950)), "https://x/2": FakeResp(ld(2700)),
                     "https://x/3": TimeoutError(), "https://x/4": FakeResp("captcha", 403)})
    keep, drop = recheck(http, [ok, fixed, broken, blocked, promo])
    assert [a.offer.sku for a in keep] == ["1", "3", "4", "5"]
    assert [a.offer.sku for a, _ in drop] == ["2"]
    assert ok.extras[0].startswith("✅") and broken.extras[0].startswith("⚠️")
    assert "https://x/5" not in http.calls            # promo não gasta requisição


def test_reconferir_respeita_limite():
    alerts = [alert(str(i), 900) for i in range(5)]
    http = FakeHttp({f"https://x/{i}": FakeResp(ld(900)) for i in range(5)})
    keep, _ = recheck(http, alerts, limit=2)
    assert len(http.calls) == 2 and len(keep) == 5


def test_queda_real_com_1_dia_de_historico():
    from datetime import datetime, timedelta
    from cacador.match import PriceIndex
    from tests.test_core import offer
    db = DB(":memory:")
    y = TODAY - timedelta(days=1)
    db.record(offer(2399, title="Caixa JBL Boombox 3 180W Preta"), y, datetime.combine(y, datetime.min.time()))
    a = detect(db, offer(1499, title="Caixa JBL Boombox 3 180W Preta"), CFG, TODAY, NOW)
    assert a and a.kind == "promo" and "ontem" in a.reason
    assert detect(db, offer(2000, title="Caixa JBL Boombox 3 180W Preta"), CFG, TODAY, NOW) is None   # só -17%
    # outra loja vende mais barato: não é oferta boa
    db.record(offer(1290, sku="9", store="fastshop", title="Caixa JBL Boombox 3 180W Preta"), y,
              datetime.combine(y, datetime.min.time()))
    assert detect(db, offer(1499, title="Caixa JBL Boombox 3 180W Preta"), CFG, TODAY, NOW,
                  prices=PriceIndex(db, TODAY)) is None


def test_queda_real_barata_nao_entra():
    from datetime import datetime, timedelta
    from tests.test_core import offer
    db = DB(":memory:")
    y = TODAY - timedelta(days=1)
    db.record(offer(22.9, title="Hub USB 4 portas"), y, datetime.combine(y, datetime.min.time()))
    assert detect(db, offer(13.65, title="Hub USB 4 portas"), CFG, TODAY, NOW) is None
