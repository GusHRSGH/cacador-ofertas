"""Decide se uma oferta é "quase erro de publicação".

Três sinais, do mais confiável pro menos:
1. Histórico próprio: preço de hoje vs mediana dos dias anteriores na mesma loja.
2. Outras lojas: mesmo EAN bem mais caro nas outras lojas.
3. Sem histórico: só o "de" que a própria loja mostra (fácil de ser inflado,
   por isso exige um desconto maior).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from statistics import median

from .db import DB
from .models import Alert, Offer
from .notify import normalize


def _excluded(title: str, words: list[str], prefixes: list[str] = ()) -> bool:
    """Palavra INTEIRA, sem acento e sem maiúscula.

    `words` vale em qualquer lugar do título ("usado"); `prefixes` só se o
    título COMEÇAR com ela ("capa para iphone" sai, "notebook com cabo" fica).
    Comparar pedaço de palavra dava ruim: "capa" pegava "capacidade".
    """
    t = normalize(title)
    if any(re.search(rf"\b{re.escape(normalize(w))}\b", t) for w in words):
        return True
    return any(re.match(rf"(?:kit\s+(?:com\s+)?\d*\s*)?{re.escape(normalize(p))}s?\b", t) for p in prefixes)


def habito_de(offers) -> dict[str, float]:
    """Quanto desconto no "de" cada loja costuma mostrar: percentil 99 da rodada.
    Loja com menos de 30 produtos com "de" fica de fora (amostra pequena)."""
    from statistics import quantiles
    by: dict[str, list[float]] = {}
    for o in offers:
        if o.list_price and o.list_price > o.price:
            by.setdefault(o.store, []).append(1 - o.price / o.list_price)
    return {s: quantiles(v, n=100)[98] for s, v in by.items() if len(v) >= 30}


def detect(db: DB, o: Offer, cfg: dict, today: date, now: datetime, market=None, prices=None,
           siblings=None) -> Alert | None:
    """`market`: MarketIndex (preços da Zoom) pra comparar por título; opcional.
    `prices`: PriceIndex (todas as lojas) pra vetar o que alguém vende por preço parecido; opcional."""
    th = float(cfg.get("desconto_minimo", 0.5))
    if o.price < float(cfg.get("preco_minimo", 0)) or o.price > float(cfg.get("preco_maximo") or 1e12):
        return None
    if _excluded(o.title, cfg.get("excluir_palavras", []), cfg.get("excluir_se_comecar_com", [])):
        return None

    candidates: list[Alert] = []

    # 1) histórico próprio
    hist = db.history(o.key, today, int(cfg.get("janela_dias", 30)))
    has_history = len(hist) >= int(cfg.get("min_dias_historico", 2))
    if has_history:
        ref = median(hist)
        drop = 1 - o.price / ref
        if drop >= th:
            candidates.append(Alert(o, ref, drop, f"mediana de {len(hist)} dias nessa loja", "alta"))

    # 2) outras lojas (precisa de EAN). Regras duras, porque UMA loja cara
    #    (ex.: marketplace cobrando o triplo) fazia produto normal parecer erro:
    #    - precisa de 2+ outras lojas;
    #    - a referência é a MAIS BARATA delas (erro é estar muito abaixo de
    #      quem vende mais barato, não da média);
    #    - se o histórico da própria loja diz que o preço é normal, ele manda.
    own_says_normal = has_history and 1 - o.price / median(hist) < th
    if o.gtin and not own_says_normal:
        others = db.other_store_prices(o.gtin, o.store, today)
        if len({s for s, _ in others}) >= 2:
            ref = min(p for _, p in others)
            drop = 1 - o.price / ref
            if drop >= th:
                lojas = ", ".join(sorted({s for s, _ in others}))
                candidates.append(Alert(o, ref, drop, f"mais barato nas outras lojas ({lojas})",
                                        "alta" if len(others) >= 3 else "média"))

    # 2b) preço de mercado na Zoom, casando pelo título (quando não tem EAN)
    if market is not None and o.store != "zoom" and not candidates:
        hit = market.find(o.title)
        if hit:
            ztitle, zprice = hit
            drop = 1 - o.price / zprice
            if drop >= th:
                candidates.append(Alert(o, zprice, drop, f"menor preço do mercado na Zoom ({ztitle[:60]})", "média",
                                        others=[("zoom", zprice)]))

    # 2c) IRMÃS na mesma loja (outra cor/anúncio do mesmo produto): preço real,
    #     não o "de". Referência = a irmã MAIS BARATA (erro é ficar muito abaixo de todas).
    if siblings is not None and not candidates and o.price >= cfg.get("irmas_preco_minimo", 300):
        sib = siblings.prices(o)
        if sib:
            stitle, sprice = min(sib, key=lambda x: x[1])
            drop = 1 - o.price / sprice
            if drop >= th:
                candidates.append(Alert(o, sprice, drop, f"outra versão na mesma loja ({stitle[:60]})", "média",
                                        extras=[f"{len(sib)} outra(s) versão(ões) desse produto nessa loja, a mais barata {sprice:,.2f}"
                                                .replace(",", "X").replace(".", ",").replace("X", ".")]))

    # TRAVA DE REALIDADE: erro de preço tem que estar muito abaixo de TODO MUNDO
    # que vende o mesmo produto. Se a Zoom (com 2+ lojas) ou QUALQUER outra loja
    # vende por um preço parecido, os sinais fracos (outras lojas, Zoom, "de")
    # caem. Só o histórico da própria loja passa por cima disso.
    market_says_normal = False
    zoom_hit = market.find(o.title) if market is not None and o.store != "zoom" else None
    if zoom_hit and 1 - o.price / zoom_hit[1] < th:
        market_says_normal = True
    other = prices.cheapest_other(o.title, o.gtin, o.store) if prices is not None else None
    if other and 1 - o.price / other[2] < th:
        market_says_normal = True
    if market_says_normal:
        candidates = [a for a in candidates if a.reason.startswith("mediana")]

    # 3) sem histórico: só o "de" da loja. É o sinal mais mentiroso (na
    #    Americanas 98% dos produtos têm "de", com desconto mediano de 32%), então:
    #    - produto barato não entra (todo 75%+ medido era capa, película, mouse de R$ 40);
    #    - o desconto tem que passar BEM do que essa loja costuma mostrar
    #      (`_habito_de`: percentil 99 do desconto do "de" na loja, na rodada).
    if (not has_history and not candidates and not market_says_normal and o.list_price and o.list_price > o.price
            and o.price >= float(cfg.get("sem_historico_preco_minimo", 300))):
        habito = (cfg.get("_habito_de") or {}).get(o.store, 0.0)
        th_nh = max(float(cfg.get("desconto_sem_historico", 0.75)), habito + float(cfg.get("margem_habito_de", 0.10)))
        drop = 1 - o.price / o.list_price
        if drop >= th_nh:
            candidates.append(Alert(o, o.list_price, drop, "só o preço 'de' da loja (sem histórico ainda)", "baixa",
                                    extras=[f"essa loja costuma mostrar até {habito:.0%} de desconto no 'de'"] if habito else []))

    # 4) QUEDA REAL (não é erro): a própria loja cobrava mais e baixou. Preço
    #    real contra preço real, sem "de". Vale já com 1 dia de histórico (antes
    #    exigia 2 e o bot ficou 2 dias cego). Condições:
    #    - 15%+ (config promo_desconto) abaixo da mediana E menor preço já visto nessa loja;
    #    - produto de R$ 30 pra cima (jack de R$ 13 não é oferta);
    #    - nenhuma outra loja vendendo mais barato (aí não é oferta boa).
    #    - até `promo_preco_maximo` (promo de R$ 6.000 não é o que você quer ver toda hora);
    #    - Zoom fora: o "preço" lá é o menor do mercado e oscila sozinho.
    if (not candidates and len(hist) >= int(cfg.get("promo_min_dias", 1)) and o.store != "zoom"
            and float(cfg.get("promo_preco_minimo", 30)) <= o.price <= float(cfg.get("promo_preco_maximo", 1e12))):
        ref = median(hist)
        drop = 1 - o.price / ref
        cheaper_elsewhere = other is not None and other[2] < o.price * 0.97
        if drop >= float(cfg.get("promo_desconto", 0.25)) and o.price < min(hist) and not cheaper_elsewhere:
            quando = "ontem" if len(hist) == 1 else f"nos últimos {len(hist)} dias"
            candidates.append(Alert(o, ref, drop, f"essa loja cobrava {ref:,.0f} {quando}".replace(",", "."),
                                    "promo", kind="promo"))

    if not candidates:
        return None

    best = max(candidates, key=lambda a: (a.confidence == "alta", a.drop))
    if len(candidates) > 1:
        best.extras = [f"também {a.drop:.0%} abaixo do {a.reason}" for a in candidates if a is not best]
    if best.drop >= 0.95:
        best.confidence = "conferir"
        best.extras.append("queda de 95%+: pode ser erro de leitura do robô, confere antes")

    # não repete alerta à toa
    last_price, last_ts = db.last_alert(o.key)
    if last_ts is not None:
        recent = now - last_ts < timedelta(hours=float(cfg.get("realertar_apos_horas", 24)))
        if recent and last_price is not None and o.price >= last_price * 0.97:
            return None

    return best
