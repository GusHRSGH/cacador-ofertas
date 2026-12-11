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


class PriceIndex:
    """Preço atual de TODAS as lojas (últimos dias), pra perguntar:
    "alguém vende o mesmo produto por um preço parecido com esse?"

    Se sim, não é erro de preço, por mais "de" que a loja mostre. Casa pelo EAN
    (quando tem) ou pelo título (mesma regra exigente do MarketIndex). Aqui
    vale até item de uma loja só na Zoom: é um preço REAL que alguém cobra.
    """

    def __init__(self, db, today: date, days: int = 3):
        since = (today - timedelta(days=days)).isoformat()
        rows = db.con.execute(
            """select p.store, p.title, p.gtin, d.price_last, max(d.day) from products p
               join daily d on d.key = p.key where d.day >= ? group by p.key""", (since,)).fetchall()
        self.by_sig: dict[frozenset, list[tuple[str, str, float]]] = {}
        self.by_gtin: dict[str, list[tuple[str, str, float]]] = {}
        for store, title, gtin, price, _ in rows:
            if not title or not price:
                continue
            rec = (store, title, price)
            self.by_sig.setdefault(signature(title), []).append(rec)
            if gtin:
                self.by_gtin.setdefault(gtin, []).append(rec)

    def __len__(self):
        return sum(len(v) for v in self.by_sig.values())

    def cheapest_other(self, title: str, gtin: str | None, store: str) -> tuple[str, str, float] | None:
        """(loja, título, preço) mais barato do MESMO produto em OUTRA loja; senão None."""
        cands = [r for r in self.by_gtin.get(gtin, []) if r[0] != store] if gtin else []
        cands += [r for r in self.by_sig.get(signature(title), []) if r[0] != store and same_product(title, r[1])]
        return min(cands, key=lambda r: r[2]) if cands else None


# cores que não estão em STOP (lá só ficam as que nunca nomeiam modelo)
CORES = {"black", "white", "blue", "red", "green", "gold", "silver", "pink", "purple", "gray", "grey",
         "vermelho", "vermelha", "roxo", "roxa", "amarelo", "amarela", "lilas", "bege", "laranja",
         "marrom", "violeta", "bronze", "champagne", "creme", "vinho", "coral", "turquesa", "menta",
         "meia", "noite", "estelar", "midnight", "starlight", "space", "espacial", "grafite", "chumbo",
         "graphite", "cobre", "areia", "lavanda", "jade", "oceano", "titanium"}
VARIANTE_SUSPEITA = {"usado", "usada", "recondicionado", "recondicionada", "seminovo", "vitrine",
                     "par", "kit", "combo", "refil", "capa", "pelicula", "case"}


def _corpo(title: str) -> frozenset[str]:
    c = {w for w in tokens(title) if w not in CORES}
    if re.search(r"\w\+", title):  # Galaxy S26 x S26+: o "+" some em tokens()
        c.add("+plus")
    return frozenset(c)


class SiblingIndex:
    """Variantes do MESMO produto na MESMA loja, na rodada (cores, sobretudo).

    "iPhone 17 256GB Preto" a R$ 5.699 e "iPhone 17 256GB Azul" a R$ 2.999 na
    mesma loja é o cheiro clássico de erro de cadastro, e funciona desde o
    primeiro dia: as duas são preços REAIS que a loja cobra agora (ao contrário
    do "de"). Regra bem mais dura que same_product: tirando as cores, o título
    tem que ter EXATAMENTE as mesmas palavras. No replay, a regra frouxa casava
    "Realme Note 70 256GB" com "Razr 70 256GB" e "Monitor" com "Par de Monitores".
    Zoom fica de fora (não é loja: lá "irmã" é produto de outra marca).
    """

    def __init__(self, offers):
        self.by: dict[tuple[str, frozenset], list] = {}
        for o in offers:
            if o.store == "zoom":
                continue
            c = _corpo(o.title)
            if c & VARIANTE_SUSPEITA or sum(any(ch.isdigit() for ch in w) for w in c) < 1:
                continue
            self.by.setdefault((o.store, c), []).append(o)

    def prices(self, o) -> list[tuple[str, float]]:
        """(título, preço) das irmãs de `o`: mesma loja, mesmas palavras fora a cor."""
        # título idêntico não conta: aí a loja não diz o que muda (Dell "Pro 16"
        # i3 x i9 com o mesmo nome). Irmã de verdade difere só na cor.
        me = normalize(o.title)
        return [(x.title, x.price) for x in self.by.get((o.store, _corpo(o.title)), [])
                if x.key != o.key and normalize(x.title) != me]
