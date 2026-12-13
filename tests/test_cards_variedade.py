from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from PIL import Image

from cacador.card import offer_card, short_name, summary_card
from cacador.db import DB
from cacador.models import Alert, Offer
from cacador.variedade import diversify, tipo

NOW = datetime(2026, 12, 12, 23, 33, tzinfo=ZoneInfo("America/Sao_Paulo"))


def al(title, price, ref, kind="promo", conf="promo", sku=None):
    o = Offer(store="kabum", sku=sku or title, title=title, price=price, url="https://x/" + (sku or title))
    return Alert(o, ref, 1 - price / ref, "teste", conf, kind=kind)


def test_tipo():
    assert tipo("Memória, ADATA, 8GB, 2666MHz, DDR4") == "memoria"
    assert tipo("Memória Gamer Dale7 4GB DDR3") == "memoria"
    assert tipo("Placa Mãe Asus Prime A620") == "placa mae"
    assert tipo("Placa de Vídeo RTX 5060") == "placa video"
    assert tipo("Smart TV LG 43 4K") == "tv"
    assert tipo("SSD Kingston 1TB NV3") == "ssd"


def test_variedade_corta_enxurrada_de_memoria():
    a = [al(f"Memória Dale7 {g}GB {mhz}MHz DDR4", 100 + i, 200, sku=str(i))
         for i, (g, mhz) in enumerate([(4, 2133), (8, 2666), (16, 3200), (4, 2400), (8, 3200)])]
    ssd = al("SSD Kingston NV3 1TB M.2", 300, 500)
    erro = al("Memória Corsair 32GB 6000MHz DDR5", 100, 900, kind="erro", conf="alta")
    keep, cut = diversify(a + [ssd, erro], DB(":memory:"), NOW)
    assert sum(tipo(k.offer.title) == "memoria" and k.kind == "promo" for k in keep) == 2
    assert ssd in keep and erro in keep      # outro tipo e erro de verdade passam


def test_variedade_mesmo_produto_fica_o_mais_barato():
    a, b = al("Memória Dale7 4GB 1866MHz DDR3", 114, 200, sku="1"), al("Memória Dale7 4GB 1866MHz DDR3", 110, 200, sku="2")
    keep, _ = diversify([a, b], DB(":memory:"), NOW)
    assert keep == [b]


def test_variedade_limite_do_dia():
    db = DB(":memory:")
    for i in range(4):
        db.log_alert(al(f"Mouse Gamer X{i} 1000DPI", 50, 100, sku=f"m{i}"), NOW - timedelta(hours=2))
    keep, cut = diversify([al("Mouse Gamer Y9 2000DPI", 40, 100)], db, NOW)
    assert keep == [] and len(cut) == 1


def test_short_name_nao_corta_no_decimal():
    assert short_name("Monitor Gamer Aoc Agon G50 24” 144hz 0,5ms Ips, Full Hd") == "Monitor Gamer Aoc Agon G50 24” 144hz 0,5ms Ips"


def test_cards_renderizam_sem_foto(tmp_path):
    import io
    png = offer_card(al("Controle Advantage Wired Para Nintendo Switch 2", 245.93, 406.18), "KaBuM", None)
    assert Image.open(io.BytesIO(png)).size == (1080, 1350)
    foto = Image.new("RGBA", (120, 80), (200, 0, 0, 255))     # foto pequena é ampliada
    offer_card(al("Teclado Razer Huntsman V3 Pro", 1499.99, 2999.99, kind="erro", conf="alta"), "KaBuM", foto)
    s = summary_card([al(f"Produto {i} 1TB", 100 * i, 150 * i, sku=str(i)) for i in range(1, 8)])
    assert Image.open(io.BytesIO(s)).size == (1080, 1350)
