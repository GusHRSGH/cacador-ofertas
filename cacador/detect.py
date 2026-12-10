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


def detect(db: DB, o: Offer, cfg: dict, today: date, now: datetime, market=None) -> Alert | None:
    """`market`: MarketIndex (preços da Zoom) pra comparar por título; opcional."""
    th = float(cfg.get("desconto_minimo", 0.5))
    if o.price < float(cfg.get("preco_minimo", 0)):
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

    # Trava de mercado: se a Zoom conhece o produto e o preço NÃO está bem abaixo
    # do menor preço de lá, os sinais fracos (outras lojas, "de") são descartados.
    zoom_hit = market.find(o.title) if market is not None and o.store != "zoom" else None
    if zoom_hit and 1 - o.price / zoom_hit[1] < th:
        candidates = [a for a in candidates if a.reason.startswith("mediana")]
        market_says_normal = True
    else:
        market_says_normal = False

    # 3) sem histórico: só o "de" da loja
    if not has_history and not candidates and not market_says_normal and o.list_price and o.list_price > o.price:
        th_nh = float(cfg.get("desconto_sem_historico", 0.75))
        drop = 1 - o.price / o.list_price
        if drop >= th_nh:
            candidates.append(Alert(o, o.list_price, drop, "só o preço 'de' da loja (sem histórico ainda)", "baixa"))

    # 4) PROMOÇÃO BOA (não é erro): menor preço da janela e 25%+ abaixo da mediana
    if not candidates and has_history:
        ref = median(hist)
        drop = 1 - o.price / ref
        if drop >= float(cfg.get("promo_desconto", 0.25)) and o.price < min(hist):
            candidates.append(Alert(o, ref, drop, f"menor preço em {len(hist)} dias (mediana {ref:,.0f})".replace(",", "."),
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
