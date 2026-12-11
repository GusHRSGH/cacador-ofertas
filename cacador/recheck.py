"""Reconferência da página do produto antes de mandar um alerta de erro.

Entre a varredura da categoria e o envio pode passar minuto(s), e a listagem
às vezes mostra preço velho de cache. Abrimos a página do produto UMA vez e:

  * se ela diz que acabou (schema.org OutOfStock em todas as ofertas): não manda;
  * se o preço da página está bem acima do que vimos (> margem, padrão 25%):
    a loja já corrigiu, não manda;
  * se não deu pra ler (bloqueio, timeout, página sem JSON-LD): manda assim
    mesmo, com o aviso "não reconferido". Falhar fechado aqui perderia erro bom.

A margem é larga de propósito: o JSON-LD costuma trazer o preço no cartão e a
gente guarda o à vista/Pix (até ~15% menor). Erro corrigido volta pro preço
cheio, que fica MUITO acima disso.

Bloqueio/captcha: não contornamos. Uma tentativa, com a pausa normal do Http.
"""
from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .extract import _ld_price, _ld_products, iter_json_ld
from .http import looks_blocked


def page_state(html: str) -> tuple[float | None, bool | None]:
    """(menor preço da página, em_estoque) pelo JSON-LD; None quando não dá pra saber."""
    best, stock = None, None
    for data in iter_json_ld(HTMLParser(html)):
        for p in _ld_products(data):
            offers = p.get("offers")
            price, _ = _ld_price(offers)
            if price and (best is None or price < best):
                best = price
            ofs = offers if isinstance(offers, list) else [offers]
            av = [str(o.get("availability", "")) for o in ofs if isinstance(o, dict) and o.get("availability")]
            if av:
                has = any("InStock" in a or "LimitedAvailability" in a or "PreOrder" in a for a in av)
                stock = has if stock is None else (stock or has)
    return best, stock


def verdict(seen: float, html: str, margem: float = 0.25) -> tuple[str, str]:
    """('ok'|'some'|'?', explicação)."""
    price, stock = page_state(html)
    if stock is False:
        return "some", "página diz que esgotou"
    if price is None:
        return "?", "página sem preço legível"
    if price > seen * (1 + margem):
        return "some", f"página já mostra {price:.2f} (vimos {seen:.2f})"
    return "ok", f"página confirma {price:.2f}"


def recheck(http, alerts, store_names: set[str] | None = None, limit: int = 12, margem: float = 0.25):
    """Filtra a lista de alertas. Só reconfere erro (não promo/baixa/desejo/seguido),
    no máximo `limit` páginas por rodada. Devolve (mantidos, descartados)."""
    keep, drop, n = [], [], 0
    for a in alerts:
        o = a.offer
        if (a.kind != "erro" or a.confidence in ("baixa", "promo") or n >= limit
                or o.store == "zoom" or (store_names is not None and o.store not in store_names)):
            keep.append(a)
            continue
        n += 1
        try:
            resp = http.get(o.url)
            html = resp.text
            if resp.status_code >= 400 or looks_blocked(resp.status_code, html):
                raise RuntimeError(f"HTTP {resp.status_code}")
            v, why = verdict(o.price, html, margem)
        except Exception as e:  # noqa: BLE001 - qualquer falha = não reconferido
            v, why = "?", f"não deu pra abrir ({type(e).__name__})"
        print(f"[reconferir] {o.store} {o.price:.2f} {o.title[:50]!r}: {v} ({why})")
        if v == "some":
            drop.append((a, why))
            continue
        if v == "?":
            a.extras.insert(0, "⚠️ não consegui reconferir a página, confira antes de comprar")
        else:
            a.extras.insert(0, "✅ reconferi a página agora há pouco")
        keep.append(a)
    return keep, drop
