"""Gráfico de preço (30 dias) pro /preco. matplotlib só é importado aqui dentro,
então se faltar a biblioteca o /preco continua funcionando, só sem gráfico."""
from __future__ import annotations

import io
from datetime import date, timedelta

from .db import DB
from .notify import brl, e, loja, normalize, send_png

# cores do tema escuro (mesmas do painel)
SURFACE, TEXT, MUTED, GRID, SERIES = "#191919", "#efefef", "#9c9c9c", "#2e2e2e", "#338ced"


def best_hit(db: DB, query: str):
    """O mesmo produto que aparece primeiro na lista do /preco (menor preço já visto)."""
    terms = normalize(query).split()
    if not terms:
        return None
    rows = db.con.execute(
        """select p.key, p.store, p.title, min(d.price_min) from products p
           join daily d on d.key = p.key group by p.key""").fetchall()
    hits = [r for r in rows if all(t in normalize(r[2] or "") for t in terms)]
    return min(hits, key=lambda r: r[3]) if hits else None


def price_png(points: list[tuple[date, float]], title: str) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    days = [d for d, _ in points]
    prices = [p for _, p in points]
    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=110)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    ax.plot(days, prices, color=SERIES, linewidth=2, marker="o", markersize=5,
            markeredgecolor=SURFACE, markeredgewidth=1.5, solid_capstyle="round")
    # rótulos só no que importa: menor preço e preço atual
    i_min = prices.index(min(prices))
    last = len(prices) - 1
    marks = {i_min: f"menor {brl(prices[i_min])}"}
    marks[last] = f"agora {brl(prices[-1])}" + (" (o menor!)" if i_min == last else "")
    for i, label in marks.items():
        ax.annotate(label, (days[i], prices[i]), textcoords="offset points",
                    xytext=(0, -16 if i == i_min else 10), ha="right" if i == last else "center",
                    color=TEXT, fontsize=9)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: brl(v).replace(",00", "")))
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    for s in ax.spines.values():
        s.set_visible(False)
    lo, hi = min(prices), max(prices)
    pad = (hi - lo) * 0.25 or hi * 0.05
    ax.set_ylim(lo - pad, hi + pad)
    fig.autofmt_xdate(rotation=0, ha="center")
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d/%m"))
    ax.set_title(f"Menor preço por dia, últimos 30 dias\n{title[:70]}", color=TEXT, fontsize=10, loc="left")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=SURFACE)
    plt.close(fig)
    return buf.getvalue()


def send_price_chart(db: DB, query: str, today: date) -> bool:
    hit = best_hit(db, query)
    if not hit:
        return False
    key, store, title, _ = hit
    since = (today - timedelta(days=30)).isoformat()
    rows = db.con.execute("select day, price_min from daily where key=? and day>=? order by day",
                          (key, since)).fetchall()
    if len(rows) < 2:
        return False   # 1 ponto não é gráfico
    try:
        png = price_png([(date.fromisoformat(d), p) for d, p in rows], title)
    except Exception as ex:  # sem matplotlib, ou algo estranho: segue sem gráfico
        print(f"[chart] não deu pra gerar o gráfico: {ex!r}")
        return False
    return send_png(png, f"📈 {e(title[:120])} ({e(loja(store))})")
