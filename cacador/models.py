from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Offer:
    store: str
    sku: str
    title: str
    price: float
    url: str
    list_price: float | None = None  # o "de" que a loja mostra
    gtin: str | None = None          # EAN, usado pra comparar entre lojas
    image: str | None = None
    seller: str | None = None        # quem vende (a própria loja ou um parceiro de marketplace)

    @property
    def key(self) -> str:
        return f"{self.store}:{self.sku}"


@dataclass
class Alert:
    offer: Offer
    ref_price: float
    drop: float          # 0.63 = 63% abaixo da referência
    reason: str
    confidence: str      # "alta", "média", "baixa" ou "conferir"
    extras: list[str] = field(default_factory=list)
