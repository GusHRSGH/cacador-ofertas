from cacador.usados import JS_CARDS, DEFAULTS, bate, buscar, parse_card

FB_HTML = """<html><head><title>Marketplace</title></head><body>
<div><a href="/marketplace/item/123456789012345/?ref=search"><img src="x.jpg">
<div><div>R$ 2.100</div><div>R$ 2.400</div></div><div>PS5 Slim com 2 controles</div><div>Maringá, PR</div></a></div>
<div><a href="/marketplace/item/223456789012345/"><div>R$ 150</div><div>Capa para controle PS5</div><div>Sarandi, PR</div></a></div>
<div><a href="/marketplace/item/323456789012345/"><div>R$ 1</div><div>PS5 troco em celular</div><div>Maringá, PR</div></a></div>
<a href="/marketplace/category/games">Games</a>
</body></html>"""

OLX_HTML = """<html><head><title>PS5 em Maringá | OLX</title></head><body>
<section><a href="https://pr.olx.com.br/regiao-de-maringa/videogames/playstation-5-slim-1-tb-1412345678" title="Playstation 5 Slim 1TB">
<h2>Playstation 5 Slim 1TB</h2></a><div><span>R$ 2.350</span><span>Maringá - 13 de dez</span></div></section>
<section><a href="https://pr.olx.com.br/regiao-de-maringa/videogames/ps5-fat-com-defeito-1498765432"><h2>PS5 fat com defeito</h2></a>
<div><span>R$ 900</span></div></section>
</body></html>"""


def test_parse_card_facebook():
    ad = parse_card("facebook", "/marketplace/item/123456789012345/?ref=search",
                    "R$ 2.100R$ 2.400\nPS5 Slim com 2 controles\nMaringá, PR")
    assert ad == {"id": "facebook:123456789012345", "url": "https://www.facebook.com/marketplace/item/123456789012345/",
                  "titulo": "PS5 Slim com 2 controles", "preco": 2100.0, "local": "Maringá, PR"}
    assert parse_card("facebook", "/marketplace/category/games", "Games") is None
    # preço e título na mesma linha, sem cortar dígito do preço
    ad = parse_card("facebook", "/marketplace/item/9/", "R$ 2.100 PS5 Slim\nMaringá, PR")
    assert ad["preco"] == 2100.0 and ad["titulo"] == "PS5 Slim"
    assert parse_card("facebook", "/marketplace/item/9/", "R$ 2.100\nPS5")["preco"] == 2100.0


def test_bate():
    busca = {"id": 1, "termos": "ps5", "ate": 2500}
    ok = {"titulo": "PS5 Slim com 2 controles", "preco": 2100}
    assert bate(busca, ok, DEFAULTS)
    assert not bate(busca, {**ok, "preco": 2600}, DEFAULTS)                      # acima do teto
    assert not bate(busca, {**ok, "preco": 1}, DEFAULTS)                          # isca de R$ 1
    assert not bate(busca, {"titulo": "Capa para controle PS5", "preco": 150}, DEFAULTS)
    assert not bate(busca, {"titulo": "PS5 com defeito", "preco": 900}, DEFAULTS)
    assert bate(busca, {"titulo": "Console PlayStation 5 mídia física", "preco": 2300}, DEFAULTS)  # apelido


def test_leitura_no_navegador(tmp_path):
    import os
    import pytest
    pytest.importorskip("playwright")
    from playwright.sync_api import sync_playwright
    exe = os.environ.get("PW_CHROMIUM") or ("/opt/pw-browsers/chromium" if os.path.exists("/opt/pw-browsers/chromium") else None)
    out = {}
    with sync_playwright() as pw:
        b = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        page = b.new_page()
        for site, html in (("facebook", FB_HTML), ("olx", OLX_HTML)):
            f = tmp_path / f"{site}.html"
            f.write_text(html, encoding="utf-8")
            out[site] = buscar(page, site, f.as_uri())
        # página de login = para, não insiste
        f = tmp_path / "login.html"
        f.write_text("<html><head><title>Entrar no Facebook | Log in</title></head><body>captcha</body></html>")
        page.goto(f.as_uri())
        out["login"] = page.evaluate(JS_CARDS["facebook"])
        b.close()
    fb, err = out["facebook"]
    assert err is None and [a["preco"] for a in fb] == [2100.0, 150.0, 1.0]
    olx, err = out["olx"]
    assert err is None
    assert olx[0]["titulo"] == "Playstation 5 Slim 1TB" and olx[0]["preco"] == 2350.0
    assert olx[0]["id"] == "olx:1412345678"
    busca = {"id": 1, "termos": "ps5", "ate": 2500}
    assert [a["titulo"] for a in fb + olx if bate(busca, a, DEFAULTS)] == ["PS5 Slim com 2 controles", "Playstation 5 Slim 1TB"]
    assert out["login"] == []
