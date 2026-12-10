"""Casamento de produtos entre lojas pelo TÍTULO (quando não tem EAN).

Ideia: a Zoom mostra o menor preço do mercado pra cada produto. Se a gente
reconhece que "Apple iPhone 17 256GB Preto" da Fast Shop é o mesmo "iPhone 17
256GB" da Zoom, o produto já nasce com uma referência de preço real, sem
esperar dias de histórico.

O perigo é casar coisa parecida mas diferente (128GB x 256GB, Pro x Pro Max,
RTX 4060 x 4060 Ti). Por isso a regra é exigente:

1. "Assinatura" = tokens com número (17, 256gb, 4070, s24) + palavras de
   modelo (pro, max, ultra, plus, mini, ti, super...). As duas assinaturas
   precisam ser IGUAIS, não só parecidas.
2. Pelo menos 2 tokens com número na assinatura (senão é vago demais).
3. Palavras em comum (Jaccard) >= 0,5.

Na dúvida, não casa. Perder um alerta é melhor que inventar um.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from .notify import normalize

MODEL_WORDS = {"pro", "max", "ultra", "plus", "mini", "lite", "slim", "ti", "super", "fe", "air",
               "se", "xl", "oled", "digital", "edge", "fold", "flip", "neo"}
STOP = {"de", "da", "do", "com", "para", "e", "o", "a", "em", "cor", "novo", "nova", "original",
        "lacrado", "garantia", "preto", "preta", "branco", "branca", "azul", "cinza", "prata",
        "grafite", "rosa", "verde", "dourado", "titanio", "natural", "-", "+", "/", "|"}
# "256 gb" -> "256gb", "6,7"" -> "6.7"
_UNIT = re.compile(r"(\d+)\s*(gb|tb|mb|hz|w|mah|pol|\")\b")


def tokens(title: str) -> list[str]:
    t = normalize(title)
    t = _UNIT.sub(lambda m: m.group(1) + m.group(2).replace('"', "pol"), t)
    t = re.sub(r"(\d),(\d)", r"\1.\2", t)
    return [w for w in re.split(r"[^a-z0-9.]+", t) if w and w not in STOP]


def signature(title: str) -> frozenset[str]:
    return frozenset(w for w in tokens(title) if any(c.isdigit() for c in w) or w in MODEL_WORDS)


def same_product(a: str, b: str) -> bool:
    sa, sb = signature(a), signature(b)
    if sa != sb or sum(any(c.isdigit() for c in w) for w in sa) < 2:
        return False
    wa, wb = set(tokens(a)), set(tokens(b))
    return len(wa & wb) / len(wa | wb) >= 0.5


class MarketIndex:
    """Preços da Zoom dos últimos dias, indexados pela assinatura do título."""

    def __init__(self, db, today: date, days: int = 3, store: str = "zoom", min_lojas: int = 2):
        # Só produto que a Zoom acha em 2+ lojas: com 1 loja só, o "menor preço
        # do mercado" é o preço de um vendedor qualquer (já veio Redmi de R$ 2.400
        # "valendo" R$ 4.999 assim). Item sem essa informação também fica de fora.
        since = (today - timedelta(days=days)).isoformat()
        rows = db.con.execute(
            """select p.title, d.price_last, max(d.day) from products p join daily d on d.key = p.key
               where p.store=? and d.day >= ? and coalesce(p.n_lojas, 0) >= ? group by p.key""",
            (store, since, min_lojas)).fetchall()
        self.by_sig: dict[frozenset, list[tuple[str, float]]] = {}
        for title, price, _ in rows:
            if title and price:
                self.by_sig.setdefault(signature(title), []).append((title, price))

    def __len__(self):
        return sum(len(v) for v in self.by_sig.values())

    def find(self, title: str) -> tuple[str, float] | None:
        """(título da Zoom, preço de mercado) se achar o MESMO produto; senão None."""
        cands = [c for c in self.by_sig.get(signature(title), []) if same_product(title, c[0])]
        return min(cands, key=lambda c: c[1]) if cands else None
