"""Variedade no chat: nada de 8 memórias RAM seguidas.

Vale só pras promoções/quedas (e o "de" fraco). Erro de preço de verdade,
desejo, produto seguido e prioridade passam sempre.

  1. mesmo produto em anúncios quase iguais (mesma assinatura de modelo): fica o mais barato;
  2. no máximo `por_rodada` do mesmo TIPO (memória, ssd, monitor...) por rodada;
  3. no máximo `por_dia` do mesmo tipo nas últimas 24h (conta o que já foi mandado).
Ordem: maior queda primeiro, então o que sobra é o melhor de cada tipo.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from .match import signature, tokens
from .notify import normalize

# palavras que não dizem o tipo do produto
_VAZIAS = {"kit", "combo", "novo", "nova", "oferta", "promocao", "super", "mega", "jogo", "de", "para",
           "com", "o", "a", "1", "2", "3", "4"}
_SINONIMOS = {"memoria": "memoria", "ram": "memoria", "pente": "memoria", "ssd": "ssd", "hd": "hd",
              "smart": "tv", "tv": "tv", "televisor": "tv", "celular": "celular", "smartphone": "celular",
              "notebook": "notebook", "monitor": "monitor", "headset": "fone", "fone": "fone",
              "placa": None, "cadeira": "cadeira", "teclado": "teclado", "mouse": "mouse"}


def tipo(title: str) -> str:
    words = [w for w in re.split(r"[^a-z0-9]+", normalize(title)) if w and w not in _VAZIAS]
    for i, w in enumerate(words[:4]):
        if w in _SINONIMOS:
            if _SINONIMOS[w] is None and i + 2 < len(words):     # "placa de video" x "placa mae"
                return f"placa {words[i + 1] if words[i + 1] not in _VAZIAS else words[i + 2]}"
            if _SINONIMOS[w]:
                return _SINONIMOS[w]
    return words[0] if words else "?"


def _livre(a) -> bool:
    """Esses nunca são cortados."""
    return a.priority or a.kind in ("desejo", "seguido") or (a.kind == "erro" and a.confidence != "baixa")


def diversify(alerts, db, now: datetime, por_rodada: int = 2, por_dia: int = 4):
    """Devolve (mantidos, cortados). Mantém a ordem original dos mantidos."""
    since = (now - timedelta(hours=24)).isoformat(timespec="seconds")
    sent_today: dict[str, int] = {}
    for (title,) in db.con.execute(
            "select title from alerts_log where ts >= ? and kind != 'desejo' and kind != 'seguido'", (since,)):
        t = tipo(title or "")
        sent_today[t] = sent_today.get(t, 0) + 1
    cheapest: dict[frozenset, object] = {}
    for a in alerts:
        if _livre(a):
            continue
        sig = signature(a.offer.title) | {tipo(a.offer.title)}
        if len(sig) < 3:      # assinatura pobre demais pra dizer que é o "mesmo": usa o título todo
            sig = frozenset(tokens(a.offer.title))
        cur = cheapest.get(sig)
        if cur is None or a.offer.price < cur.offer.price:
            cheapest[sig] = a
    winners = {id(a) for a in cheapest.values()}
    keep, cut, round_count = [], [], {}
    for a in sorted(alerts, key=lambda a: -a.drop):
        if _livre(a):
            continue
        t = tipo(a.offer.title)
        n = round_count.get(t, 0)
        if id(a) not in winners or n >= por_rodada or sent_today.get(t, 0) + n >= por_dia:
            cut.append(a)
        else:
            round_count[t] = n + 1
    cutset = {id(a) for a in cut}
    keep = [a for a in alerts if id(a) not in cutset]
    return keep, cut
