"""Extração genérica de produtos de uma página HTML.

Muito site de loja já entrega os produtos prontos em JSON dentro do HTML
(JSON-LD pra SEO, __NEXT_DATA__ do Next.js, estado pré-carregado...). Ler isso
é bem mais estável do que caçar classe CSS, que muda toda hora.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterator
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

_NUM = re.compile(r"\d[\d.,]*")


def parse_brl(value: Any) -> float | None:
    """'R$ 1.299,90' -> 1299.9 | '1299.90' -> 1299.9 | 1299 -> 1299.0"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v if v > 0 else None
    m = _NUM.search(str(value).replace("\xa0", " "))
    if not m:
        return None
    n = m.group(0).rstrip(".,")
    if "," in n and "." in n:
        if n.rfind(",") > n.rfind("."):
            n = n.replace(".", "").replace(",", ".")   # 1.299,90
        else:
            n = n.replace(",", "")                      # 1,299.90
    elif "," in n:
        n = n.replace(",", ".") if len(n.split(",")[-1]) <= 2 else n.replace(",", "")
    elif n.count(".") > 1 or (n.count(".") == 1 and len(n.split(".")[-1]) == 3):
        n = n.replace(".", "")                          # 1.299 (milhar)
    try:
        v = float(n)
    except ValueError:
        return None
    return v if v > 0 else None


def short_hash(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()[:12]


# ---------------------------------------------------------------- JSON-LD
def iter_json_ld(tree: HTMLParser) -> Iterator[Any]:
    for node in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(node.text(deep=True) or "")
            if isinstance(data, str):   # algumas lojas (Colombo) codificam 2x
                data = json.loads(data)
            yield data
        except ValueError:
            continue


def _ld_products(obj: Any) -> Iterator[dict]:
    if isinstance(obj, list):
        for x in obj:
            yield from _ld_products(x)
    elif isinstance(obj, dict):
        t = obj.get("@type")
        types = t if isinstance(t, list) else [t]
        if "Product" in types:
            yield obj
        for k in ("@graph", "itemListElement", "item", "mainEntity"):
            if k in obj:
                yield from _ld_products(obj[k])


def _ld_price(offers: Any) -> tuple[float | None, float | None]:
    """Retorna (preço, preço 'de' se houver)."""
    if isinstance(offers, list):
        prices = [p for p in (_ld_price(o)[0] for o in offers) if p]
        return (min(prices) if prices else None), None
    if not isinstance(offers, dict):
        return None, None
    price = parse_brl(offers.get("price") or offers.get("lowPrice"))
    spec = offers.get("priceSpecification")
    list_price = None
    if isinstance(spec, list):
        for s in spec:
            if isinstance(s, dict) and "ListPrice" in str(s.get("priceType", "")):
                list_price = parse_brl(s.get("price"))
    return price, list_price


def offers_from_json_ld(store: str, html: str, base_url: str) -> list[dict]:
    tree = HTMLParser(html)
    out = []
    for data in iter_json_ld(tree):
        for p in _ld_products(data):
            name = p.get("name")
            price, list_price = _ld_price(p.get("offers"))
            if not name or not price:
                continue
            offers = p.get("offers")
            url = p.get("url") or (offers.get("url") if isinstance(offers, dict) else None)
            gtin = p.get("gtin13") or p.get("gtin") or p.get("gtin14") or p.get("gtin12") or p.get("gtin8")
            if not gtin:  # algumas lojas põem o EAN dentro da oferta
                for of in (offers if isinstance(offers, list) else [offers]):
                    if isinstance(of, dict) and (of.get("gtin13") or of.get("gtin")):
                        gtin = of.get("gtin13") or of.get("gtin")
                        break
            sku = str(p.get("sku") or p.get("productID") or p.get("mpn") or short_hash(str(url or name)))
            img = p.get("image")
            if isinstance(img, list):
                img = img[0] if img else None
            out.append(dict(store=store, sku=sku, title=str(name).strip(), price=price,
                            list_price=list_price, url=urljoin(base_url, url) if url else base_url,
                            gtin=str(gtin) if gtin else None, image=img if isinstance(img, str) else None))
    return out


# ---------------------------------------------------------------- JSON embutido
_EMBED_PATTERNS = [
    re.compile(r"window\.__PRELOADED_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S),
    re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S),
    re.compile(r"window\.__APOLLO_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S),
]


def iter_embedded_json(html: str) -> Iterator[Any]:
    tree = HTMLParser(html)
    for node in tree.css("script"):
        attrs = node.attributes
        if attrs.get("id") != "__NEXT_DATA__" and attrs.get("type") != "application/json":
            continue
        try:
            yield json.loads(node.text(deep=True) or "")
        except ValueError:
            continue
    for pat in _EMBED_PATTERNS:
        for m in pat.finditer(html):
            try:
                yield json.loads(m.group(1))
            except ValueError:
                continue


def walk(obj: Any, depth: int = 0) -> Iterator[dict]:
    """Percorre o JSON inteiro, inclusive strings que são JSON dentro de JSON."""
    if depth > 40:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from walk(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v, depth + 1)
    elif isinstance(obj, str) and len(obj) > 50 and obj[:1] in "{[":
        try:
            yield from walk(json.loads(obj), depth + 1)
        except ValueError:
            pass


NAME_KEYS = ("name", "title", "productName", "nome", "titulo")
# Ordem importa: preço à vista/Pix primeiro. NUNCA incluir chave de parcela.
PRICE_KEYS = ("priceWithDiscount", "pixPrice", "priceInPix", "avista", "bestPrice", "salePrice",
              "sellingPrice", "specialPrice", "finalPrice", "price", "preco")
LIST_KEYS = ("oldPrice", "listPrice", "priceFrom", "originalPrice", "fullPrice", "regularPrice", "precoDe")
ID_KEYS = ("sku", "code", "productId", "itemId", "id", "codigo")
URL_KEYS = ("url", "permalink", "link", "productUrl", "href")
GTIN_KEYS = ("gtin", "ean", "gtin13", "eanCode")
_BAD = ("install", "parcel", "month", "mensal")


def pick_price(d: dict, keys: tuple[str, ...], depth: int = 0) -> float | None:
    for k in keys:
        if k not in d or any(b in k.lower() for b in _BAD):
            continue
        v = d[k]
        if isinstance(v, dict) and depth < 3:
            p = pick_price(v, keys + ("value", "amount", "current"), depth + 1)
        else:
            p = parse_brl(v) if isinstance(v, (int, float, str)) else None
        if p:
            return p
    return None


def product_dicts(obj: Any) -> Iterator[dict]:
    for d in walk(obj):
        name = next((d[k] for k in NAME_KEYS if isinstance(d.get(k), str)), None)
        if not name or len(name) < 5:
            continue
        if pick_price(d, PRICE_KEYS) is None:
            continue
        yield d


def dict_to_offer(store: str, d: dict, base_url: str, cents: bool = False, url_from=None) -> dict | None:
    name = next((d[k] for k in NAME_KEYS if isinstance(d.get(k), str)), None)
    price = pick_price(d, PRICE_KEYS)
    if not name or not price:
        return None
    list_price = pick_price(d, LIST_KEYS)
    if cents:
        price /= 100
        list_price = list_price / 100 if list_price else None
    url = url_from(d) if url_from else None
    if not url:
        url = next((d[k] for k in URL_KEYS if isinstance(d.get(k), str)), None)
    sku = next((str(d[k]) for k in ID_KEYS if d.get(k) not in (None, "")), None) or short_hash(name)
    gtin = next((str(d[k]) for k in GTIN_KEYS if d.get(k)), None)
    img = d.get("image") or d.get("thumbnail") or d.get("imageUrl")
    return dict(store=store, sku=sku, title=name.strip(), price=price,
                list_price=list_price if list_price and list_price > price else None,
                url=urljoin(base_url, url) if url else base_url, gtin=gtin,
                image=img if isinstance(img, str) else None)


def offers_from_embedded(store: str, html: str, base_url: str, cents: bool = False, url_from=None) -> list[dict]:
    out = []
    for blob in iter_embedded_json(html):
        for d in product_dicts(blob):
            o = dict_to_offer(store, d, base_url, cents=cents, url_from=url_from)
            if o:
                out.append(o)
    return out
