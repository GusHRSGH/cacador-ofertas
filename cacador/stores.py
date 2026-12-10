"""Uma classe por loja.

Cada loja tenta primeiro o parser específico (CSS), e se não achar nada cai no
genérico (JSON embutido e JSON-LD). Os seletores marcados com VALIDAR foram
escritos sem acesso às páginas reais: o Claude Code deve conferir cada um.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .extract import offers_from_embedded, offers_from_json_ld, parse_brl, short_hash
from .models import Offer


def add_query(url: str, **params) -> str:
    u = urlparse(url)
    q = dict(parse_qsl(u.query))
    q.update({k: str(v) for k, v in params.items()})
    return urlunparse(u._replace(query=urlencode(q)))


def _text(node) -> str:
    return node.text(deep=True, strip=True) if node is not None else ""


class Store:
    name = ""
    base = ""
    cents = False  # True se a loja manda preço em centavos no JSON
    # False quando a loja já tem parser calibrado: se ele quebrar, melhor 0
    # produtos (e o aviso "parser precisa de ajuste") do que lixo do genérico.
    fallback = True

    def __init__(self, urls: list[str]):
        self.urls = urls

    def page_url(self, url: str, page: int) -> str | None:
        return url if page == 1 else add_query(url, page=page)

    def url_from(self, d: dict) -> str | None:
        return None

    def total_pages(self, html: str) -> int | None:
        """Quantas páginas a listagem tem (usado na rotação). None = não sabe."""
        return None

    def parse_specific(self, html: str, page_url: str) -> list[dict]:
        return []

    def parse(self, html: str, page_url: str) -> list[Offer]:
        raw = self.parse_specific(html, page_url)
        if not raw and self.fallback:
            raw = offers_from_embedded(self.name, html, self.base, cents=self.cents, url_from=self.url_from)
        if not raw and self.fallback:
            raw = offers_from_json_ld(self.name, html, self.base)
        seen, out = set(), []
        for r in raw:
            o = Offer(**r)
            if o.key in seen or o.price <= 0:
                continue
            seen.add(o.key)
            out.append(o)
        return out


class Amazon(Store):
    name, base = "amazon", "https://www.amazon.com.br"

    def parse_specific(self, html, page_url):
        tree = HTMLParser(html)
        out = []
        for card in tree.css('div[data-component-type="s-search-result"]'):
            asin = card.attributes.get("data-asin")
            if not asin:
                continue
            title = _text(card.css_first("h2"))
            price = old = None
            for p in card.css("span.a-price"):
                cls = p.attributes.get("class") or ""
                val = parse_brl(_text(p.css_first("span.a-offscreen")))
                if "a-text-price" in cls:
                    old = old or val
                elif price is None:
                    price = val
            if not title or not price:
                continue
            out.append(dict(store=self.name, sku=asin, title=title, price=price,
                            list_price=old if old and old > price else None,
                            url=f"{self.base}/dp/{asin}"))
        return out


class MercadoLivre(Store):
    name, base = "mercadolivre", "https://www.mercadolivre.com.br"
    _id = re.compile(r"(MLB-?\d+)")

    def page_url(self, url, page):
        if page == 1:
            return url
        return url.rstrip("/") + f"/_Desde_{(page - 1) * 48 + 1}_NoIndex_True"

    @staticmethod
    def _money(node) -> float | None:
        if node is None:
            return None
        frac = _text(node.css_first("span.andes-money-amount__fraction")).replace(".", "")
        cents = _text(node.css_first("span.andes-money-amount__cents")) or "0"
        try:
            return float(f"{frac}.{cents}") if frac else None
        except ValueError:
            return None

    def parse_specific(self, html, page_url):
        # VALIDAR: layout "poly-card" do ML (2024-2026)
        tree = HTMLParser(html)
        out = []
        for card in tree.css("li.ui-search-layout__item, div.poly-card"):
            a = card.css_first("a.poly-component__title, h2 a, h3 a, a.ui-search-link")
            if a is None:
                continue
            href = a.attributes.get("href") or ""
            title = _text(a)
            price = self._money(card.css_first("div.poly-price__current, div.ui-search-price__second-line"))
            old = self._money(card.css_first("s.andes-money-amount--previous"))
            if not title or not price:
                continue
            m = self._id.search(href)
            sku = m.group(1).replace("-", "") if m else short_hash(href or title)
            out.append(dict(store=self.name, sku=sku, title=title, price=price,
                            list_price=old if old and old > price else None,
                            url=href.split("#")[0] or page_url))
        return out


class KaBuM(Store):
    """Calibrado em 10/12/2026.

    A listagem é Next.js: __NEXT_DATA__ -> props.pageProps.data (uma STRING com
    JSON dentro) -> catalogServer.data (lista com até page_size produtos).

    Preço: o que o site mostra no Pix é `priceWithDiscount`. Mas quando o
    produto está numa campanha relâmpago, existe um `offer` com o próprio
    `priceWithDiscount`, menor, e é esse que aparece na página do produto
    (conferido: fonte 907602 -> offer 649,99 vs. 699,99 fora da campanha).
    Preço "Prime" é ignorado: exige assinatura e quebraria o histórico.
    """
    name, base = "kabum", "https://www.kabum.com.br"
    fallback = False

    def page_url(self, url, page):
        return add_query(url, page_number=page, page_size=100)

    @staticmethod
    def _catalog(html: str) -> dict | None:
        import json
        from .extract import iter_embedded_json
        for blob in iter_embedded_json(html):
            try:
                data = blob["props"]["pageProps"]["data"]
                if isinstance(data, str):
                    data = json.loads(data)
                cat = data["catalogServer"]
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(cat, dict):
                return cat
        return None

    @classmethod
    def _catalog_items(cls, html: str) -> list[dict] | None:
        items = (cls._catalog(html) or {}).get("data")
        return items if isinstance(items, list) else None

    def total_pages(self, html):
        try:
            return int((self._catalog(html) or {})["pagination"]["total"])
        except (KeyError, TypeError, ValueError):
            return None

    def parse_specific(self, html, page_url):
        import time
        items = self._catalog_items(html)
        if not items:
            return []
        now = time.time()
        out = []
        for it in items:
            code, title = it.get("code"), it.get("name")
            if not code or not isinstance(title, str) or it.get("available") is False:
                continue
            price = parse_brl(it.get("priceWithDiscount")) or parse_brl(it.get("price"))
            offer = it.get("offer")
            if isinstance(offer, dict):
                starts, ends = offer.get("startsAt") or 0, offer.get("endsAt") or 0
                op = parse_brl(offer.get("priceWithDiscount"))
                if op and starts <= now <= (ends or now) and (not price or op < price):
                    price = op
            if not price:
                continue
            old = parse_brl(it.get("oldPrice"))
            out.append(dict(store=self.name, sku=str(code), title=title.strip(), price=price,
                            list_price=old if old and old > price else None,
                            url=self.url_from(it) or page_url,
                            image=it.get("thumbnail") if isinstance(it.get("thumbnail"), str) else None,
                            seller=it.get("sellerName") or None))
        return out

    def url_from(self, d):
        code, friendly = d.get("code"), d.get("friendlyName")
        if code and friendly:
            return f"{self.base}/produto/{code}/{friendly}"
        if code:
            return f"{self.base}/produto/{code}"
        return None


class Vtex(Store):
    """Lojas na plataforma VTEX, lidas pela API de vitrine (Intelligent Search).

    É a mesma API que o próprio site usa pra montar a listagem, documentada pela
    VTEX (developers.vtex.com, "Intelligent Search API"). JSON limpo: nada de CSS.

    URL no config: https://LOJA/api/io/_v/api/intelligent-search/product_search/
    category-1/<categoria>?sort=orders:desc   (mais vendidos primeiro)

    Preço: `spotPrice` é o preço à vista/Pix já com desconto (conferido na
    Americanas: Galaxy A17 spotPrice 1245 = site R$ 1.245). Sem ele, `Price`.
    """
    fallback = False
    page_size = 50
    max_pages = 50   # a API não passa da página 50 (2.500 itens)
    # Esconde esgotado já na API. Na WAZ, 1.893 de 1.961 notebooks estavam
    # esgotados: sem isso a rotação gasta páginas lendo só produto indisponível.
    # NÃO ligar na Americanas: lá o filtro corta produto disponível também.
    hide_unavailable = False

    def page_url(self, url, page):
        if self.hide_unavailable:
            return add_query(url, page=page, count=self.page_size, hideUnavailableItems="true")
        return add_query(url, page=page, count=self.page_size)

    @staticmethod
    def _json(html):
        import json
        try:
            d = json.loads(html)
        except ValueError:
            return None
        return d if isinstance(d, dict) else None

    def total_pages(self, html):
        d = self._json(html) or {}
        try:
            n = int(d.get("recordsFiltered") or 0)
        except (TypeError, ValueError):
            return None
        return min(self.max_pages, -(-n // self.page_size)) if n else None

    def parse_specific(self, html, page_url):
        d = self._json(html)
        if not d:
            return []
        out = []
        for p in d.get("products") or []:
            items = p.get("items") or []
            if not items:
                continue
            it = items[0]
            sellers = it.get("sellers") or []
            s = next((x for x in sellers if x.get("sellerDefault")), sellers[0] if sellers else None)
            co = (s or {}).get("commertialOffer") or {}
            avail = co.get("IsAvailable")          # às vezes ausente, às vezes null
            if avail is None:
                avail = (co.get("AvailableQuantity") or 0) > 0
            if not avail:
                continue
            price = parse_brl(co.get("spotPrice")) or parse_brl(co.get("Price"))
            title = p.get("productName")
            if not price or not isinstance(title, str):
                continue
            old = max(parse_brl(co.get("ListPrice")) or 0, parse_brl(co.get("PriceWithoutDiscount")) or 0)
            link = p.get("link") or (f"/{p['linkText']}/p" if p.get("linkText") else None)
            imgs = it.get("images") or []
            out.append(dict(store=self.name, sku=str(p.get("productId") or it.get("itemId")),
                            title=title.strip(), price=price,
                            list_price=old if old > price else None,
                            url=urljoin(self.base + "/", link) if link else page_url,
                            gtin=it.get("ean") or None,
                            image=imgs[0].get("imageUrl") if imgs else None,
                            seller=(s or {}).get("sellerName")))
        return out


class Americanas(Vtex):
    name, base = "americanas", "https://www.americanas.com.br"   # Submarino e Shoptime viraram Americanas


class Carrefour(Vtex):
    name, base = "carrefour", "https://www.carrefour.com.br"


class FastShop(Vtex):
    name, base = "fastshop", "https://site.fastshop.com.br"


# Calibradas em 10/12/2026: spotPrice e Price da API conferidos na página do produto.
class Waz(Vtex):
    name, base = "waz", "https://www.waz.com.br"          # informática/hardware, Pix ~15% off
    hide_unavailable = True


class Fujioka(Vtex):
    name, base = "fujioka", "https://www.fujioka.com.br"  # Pix ~7% off
    hide_unavailable = True


class SamsClub(Vtex):
    name, base = "samsclub", "https://www.samsclub.com.br"  # preço de sócio (precisa ser membro pra comprar)
    hide_unavailable = True


class Motorola(Vtex):
    name, base = "motorola", "https://www.motorola.com.br"  # loja oficial
    hide_unavailable = True


class LojasMM(Vtex):
    name, base = "lojasmm", "https://www.lojasmm.com"
    hide_unavailable = True


class Colombo(Store):
    """Calibrado em 10/12/2026. Busca (Next.js) com JSON-LD de 40 produtos/página.

    O JSON-LD vem codificado 2x (string com JSON dentro): o extrator já trata.
    Cada produto tem várias ofertas (Pix/boleto, cartão...): usamos a menor,
    que é a do Pix/boleto. Paginação: `pagina=N`. Total em __NEXT_DATA__.
    """
    name, base = "colombo", "https://www.colombo.com.br"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else add_query(url, pagina=page)

    def parse_specific(self, html, page_url):
        return offers_from_json_ld(self.name, html, self.base)

    def total_pages(self, html):
        from .extract import iter_embedded_json
        for blob in iter_embedded_json(html):
            try:
                return int(blob["props"]["pageProps"]["initialData"]["pagination"]["totalPages"])
            except (KeyError, TypeError, ValueError):
                continue
        return None


class Zoom(Store):
    """Comparador de preços. Calibrado em 10/12/2026.

    Página de categoria (Next.js + Redux): props.initialReduxState.hits.hits,
    ~30 produtos/página. Cada produto é AGREGADO: `price` é o menor preço entre
    as lojas e `bestOffer.merchantName` diz qual loja (Amazon, Magalu, KaBuM...).
    Conferido: listagem == "lowPrice" da página do produto.
    """
    name, base = "zoom", "https://www.zoom.com.br"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else add_query(url, page=page)

    @staticmethod
    def _hits(html):
        from .extract import iter_embedded_json
        for blob in iter_embedded_json(html):
            try:
                return blob["props"]["initialReduxState"]["hits"]
            except (KeyError, TypeError):
                continue
        return None

    def total_pages(self, html):
        try:
            return int((self._hits(html) or {})["pagination"]["nbPages"])
        except (KeyError, TypeError, ValueError):
            return None

    def parse_specific(self, html, page_url):
        out = []
        for x in (self._hits(html) or {}).get("hits") or []:
            title, price, url = x.get("name"), parse_brl(x.get("price")), x.get("url")
            if not isinstance(title, str) or not price or not url:
                continue
            best = x.get("bestOffer") or {}
            out.append(dict(store=self.name, sku=str(x.get("objectId") or url), title=title.strip(),
                            price=price, url=urljoin(self.base, url),
                            image=x.get("image") if isinstance(x.get("image"), str) else None,
                            seller=best.get("merchantName") or x.get("merchantName"),
                            n_lojas=int(x["storeCount"]) if str(x.get("storeCount") or "").isdigit() else None))
        return out


class Havan(Store):
    """Magento. Calibrado em 10/12/2026: 40 cards/página, `?p=N`.

    Preço: span[data-price-type=finalPrice] (data-price-amount); "de" em oldPrice.
    A Havan não mostra preço Pix separado na listagem nem no produto.
    """
    name, base = "havan", "https://www.havan.com.br"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else add_query(url, p=page)

    def total_pages(self, html):
        nums = re.findall(r'toolbar-number">(\d+)', html)
        return -(-int(nums[-1]) // 40) if nums else None

    def parse_specific(self, html, page_url):
        out = []
        for card in HTMLParser(html).css("li.product-item"):
            a = card.css_first("a.product-item-link")
            box = card.css_first("div.price-box")
            fin = card.css_first('[data-price-type="finalPrice"]')
            if a is None or fin is None:
                continue
            price = parse_brl(fin.attributes.get("data-price-amount"))
            oldn = card.css_first('[data-price-type="oldPrice"]')
            old = parse_brl(oldn.attributes.get("data-price-amount")) if oldn is not None else None
            href, title = a.attributes.get("href") or "", _text(a)
            if not price or not title or not href:
                continue
            img = card.css_first("img.img-default")
            out.append(dict(store=self.name, sku=(box.attributes.get("data-product-id") if box is not None else None) or short_hash(href),
                            title=title, price=price, list_price=old if old and old > price else None,
                            url=href, image=img.attributes.get("src") if img is not None else None))
        return out


class Kalunga(Store):
    """Calibrado em 10/12/2026. Cards `div.blocoproduto` na busca.

    Preço: o texto "R$ X à vista" do card. CUIDADO: o JSON de analytics da
    página traz o preço de cartão (maior), não usar. Paginação é via JS:
    só a página 1 de cada busca, então o config usa várias buscas.
    """
    name, base = "kalunga", "https://www.kalunga.com.br"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else None

    def parse_specific(self, html, page_url):
        out = []
        for card in HTMLParser(html).css("div.blocoproduto"):
            a = card.css_first("a.blocoproduto__link")
            pn = card.css_first(".blocoproduto__price")
            if a is None or pn is None:
                continue
            href = a.attributes.get("href") or ""
            title = a.attributes.get("title") or ""
            price = parse_brl(_text(pn))
            old = parse_brl(_text(card.css_first(".blocoproduto__oldprice")))
            m = re.search(r"/(\d+)$", href)
            if not price or not title or not m:
                continue
            out.append(dict(store=self.name, sku=m.group(1), title=title.strip(), price=price,
                            list_price=old if old and old > price else None, url=urljoin(self.base, href),
                            image=f"https://img.kalunga.com.br/fotosdeprodutos/{m.group(1)}.webp"))
        return out


class Efacil(Store):
    """Calibrado em 10/12/2026. Busca Next.js: pageProps.searchData.produtos (18/pág).

    Preço: preco.precoPor (à vista; parcelado é maior). Paginação `page=N`.
    """
    name, base = "efacil", "https://www.efacil.com.br"
    fallback = False
    per_page = 18

    def page_url(self, url, page):
        return url if page == 1 else add_query(url, page=page)

    @staticmethod
    def _search(html):
        from .extract import iter_embedded_json
        for blob in iter_embedded_json(html):
            try:
                return blob["props"]["pageProps"]["searchData"]
            except (KeyError, TypeError):
                continue
        return None

    def total_pages(self, html):
        try:
            return -(-int((self._search(html) or {})["TotalResult"]) // self.per_page)
        except (KeyError, TypeError, ValueError):
            return None

    def parse_specific(self, html, page_url):
        out = []
        for p in (self._search(html) or {}).get("produtos") or []:
            pr = p.get("preco") or {}
            price, title = parse_brl(pr.get("precoPor")), p.get("nome")
            if not price or not isinstance(title, str) or p.get("disponivel") is False:
                continue
            old = parse_brl(pr.get("precoDe"))
            url = p.get("url") or ""
            out.append(dict(store=self.name, sku=str(p.get("idProduto") or p.get("sku")), title=title.strip(),
                            price=price, list_price=old if old and old > price else None,
                            url=("https:" + url) if url.startswith("//") else urljoin(self.base, url),
                            image=p.get("thumbnail") if isinstance(p.get("thumbnail"), str) else None))
        return out


class ChipArt(Store):
    """Calibrado em 10/12/2026. Categoria Next.js: pageProps.data.search.produtos (24/pág).

    Preço: `precoVenda` = "à vista no PIX" (conferido na página do produto:
    R$ 37,52 Pix vs. precoVendaBoleto 40,15). Paginação: /categoria/pagina/N.
    """
    name, base = "chipart", "https://www.chipart.com.br"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else url.rstrip("/") + f"/pagina/{page}"

    @staticmethod
    def _search(html):
        from .extract import iter_embedded_json
        for blob in iter_embedded_json(html):
            try:
                return blob["props"]["pageProps"]["data"]["search"]
            except (KeyError, TypeError):
                continue
        return None

    def total_pages(self, html):
        try:
            return int((self._search(html) or {})["quantidade_paginas"]) or None
        except (KeyError, TypeError, ValueError):
            return None

    def parse_specific(self, html, page_url):
        out = []
        for p in (self._search(html) or {}).get("produtos") or []:
            price, title, link = parse_brl(p.get("precoVenda")), p.get("nomeProduto"), p.get("linkProduto")
            if not price or not isinstance(title, str) or not link or p.get("comEstoque") is False:
                continue
            old = parse_brl(p.get("precoDe"))
            out.append(dict(store=self.name, sku=str(p.get("codigoSku") or link), title=title.strip(), price=price,
                            list_price=old if old and old > price else None, url=urljoin(self.base, link),
                            image=p.get("imagemProduto") if isinstance(p.get("imagemProduto"), str) else None))
        return out


class Dell(Store):
    """Calibrado em 10/12/2026. Cada card tem um JSON em `data-product-detail`
    (productId, title, dellPrice, marketPrice, pdUrl). 12 por página, `?page=N`.
    """
    name, base = "dell", "https://www.dell.com"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else add_query(url, page=page)

    def parse_specific(self, html, page_url):
        import json
        out = []
        for node in HTMLParser(html).css("[data-product-detail]"):
            try:
                det = json.loads(node.attributes.get("data-product-detail") or "")
            except ValueError:
                continue
            for entry in det if isinstance(det, list) else [det]:
                v = entry.get("Value") if isinstance(entry, dict) else None
                if not isinstance(v, dict):
                    continue
                price, title, url = parse_brl(v.get("dellPrice")), v.get("title"), v.get("pdUrl")
                if not price or not title or not url:
                    continue
                old = parse_brl(v.get("marketPrice"))
                img = v.get("image")
                out.append(dict(store=self.name, sku=str(v.get("productId") or url), title=title.strip(), price=price,
                                list_price=old if old and old > price else None, url=url,
                                image=("https:" + img) if isinstance(img, str) and img.startswith("//") else img))
        return out


class Samsung(Store):
    """Calibrado em 10/12/2026. Página "all-*" com JSON-LD de todos os modelos.

    Uma página só por categoria (o resto carrega por JS). id = URL do modelo
    (tem ?modelCode=), estável. Conferido: Tab S12+ 9.659,08 == página.
    """
    name, base = "samsung", "https://www.samsung.com"
    fallback = False

    def page_url(self, url, page):
        return url if page == 1 else None

    def parse_specific(self, html, page_url):
        out = offers_from_json_ld(self.name, html, self.base)
        for o in out:
            o["sku"] = short_hash(o["url"])
        return out


class Pichau(Store):
    name, base = "pichau", "https://www.pichau.com.br"

    def url_from(self, d):
        key = d.get("url_key")
        return f"{self.base}/{key}" if key else None

    def parse_specific(self, html, page_url):
        # VALIDAR: Pichau costuma expor "pichau_prices" (avista) e "price_range" no JSON
        from .extract import iter_embedded_json, walk
        out = []
        for blob in iter_embedded_json(html):
            for d in walk(blob):
                if not isinstance(d.get("name"), str) or "url_key" not in d:
                    continue
                pp = d.get("pichau_prices") or {}
                price = parse_brl(pp.get("avista")) if isinstance(pp, dict) else None
                if not price:
                    try:
                        price = parse_brl(d["price_range"]["minimum_price"]["final_price"]["value"])
                    except (KeyError, TypeError):
                        price = None
                if not price:
                    continue
                old = parse_brl(pp.get("final_price")) if isinstance(pp, dict) else None
                out.append(dict(store=self.name, sku=str(d.get("sku") or d.get("id") or d["url_key"]),
                                title=d["name"], price=price,
                                list_price=old if old and old > price else None,
                                url=self.url_from(d) or page_url))
        return out


class Terabyte(Store):
    name, base = "terabyte", "https://www.terabyteshop.com.br"

    def page_url(self, url, page):
        return url if page == 1 else None  # paginação é via AJAX; VALIDAR se dá pra pegar mais

    def parse_specific(self, html, page_url):
        # VALIDAR: seletores da Terabyte
        tree = HTMLParser(html)
        out = []
        for card in tree.css("div.product-item, div.pbox"):
            a = card.css_first("a.prod-name, a.product-item__name, h2 a")
            if a is None:
                continue
            href = urljoin(self.base, a.attributes.get("href") or "")
            title = a.attributes.get("title") or _text(a)
            price = parse_brl(_text(card.css_first("div.prod-new-price span, div.product-item__new-price span")))
            old = parse_brl(_text(card.css_first("div.prod-old-price del, div.product-item__old-price del")))
            if not title or not price:
                continue
            m = re.search(r"/produto/(\d+)", href)
            out.append(dict(store=self.name, sku=m.group(1) if m else short_hash(href), title=title,
                            price=price, list_price=old if old and old > price else None, url=href))
        return out


class Magalu(Store):
    name, base = "magalu", "https://www.magazineluiza.com.br"

    def url_from(self, d):
        path = d.get("path") or d.get("url")
        return urljoin(self.base + "/", path) if isinstance(path, str) else None


class CasasBahia(Store):
    name, base = "casasbahia", "https://www.casasbahia.com.br"


REGISTRY = {cls.name: cls for cls in (Amazon, MercadoLivre, KaBuM, Pichau, Terabyte, Magalu, CasasBahia,
                                       Americanas, Carrefour, FastShop, Colombo, Zoom,
                                       Havan, Kalunga, Efacil, ChipArt, Dell, Samsung,
                                       Waz, Fujioka, SamsClub, Motorola, LojasMM)}


def build_stores(cfg: dict, only: list[str] | None = None) -> list[Store]:
    out = []
    for name, sc in (cfg.get("lojas") or {}).items():
        if only and name not in only:
            continue
        if not sc.get("ativo", True) and not only:
            continue
        cls = REGISTRY.get(name)
        if cls is None:
            print(f"[aviso] loja desconhecida no config: {name}")
            continue
        out.append(cls(sc.get("urls", [])))
    return out
