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
    n_lojas: int | None = None       # só Zoom: em quantas lojas o produto aparece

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
    # contexto pra mensagem (preenchido por enrich() antes de enviar)
    hist_min: float | None = None     # menor preço visto ANTES de hoje
    hist_max: float | None = None
    hist_days: int = 0                # há quantos dias o robô acompanha o produto
    others: list[tuple[str, float]] = field(default_factory=list)  # mesmo EAN em outras lojas
    priority: bool = False            # bateu com a lista de prioridades do config
    wish_id: int | None = None        # qual desejo bateu (pra agrupar)
    kind: str = "erro"                # "erro", "promo", "desejo" (lista de desejos) ou "seguido" (/seguir)
