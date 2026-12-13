"""Cards de oferta em imagem (PNG 1080x1350, o formato de post do Instagram).

Estilo: fundo azul-marinho, foto do produto num card branco, selo verde
"R$ X a menos" e o preço gigante em verde. A comparação é SEMPRE do mesmo
produto (quanto a loja cobrava x quanto cobra agora): economia de verdade, não
"troca o mouse sem fio de R$ 135 por um com fio de R$ 65".

Fonte: Inter Display (licença SIL OFL, em cacador/fontes/).
"""
from __future__ import annotations

import io
import re
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageFont

from .http import HEADERS

W, H = 1080, 1350
PAD = 64
BG = (11, 20, 36)
CARD = (255, 255, 255)
WHITE = (245, 247, 250)
GRAY = (148, 160, 178)
LINE = (38, 52, 74)
GREEN = (70, 222, 128)
BADGE = (52, 199, 105)
BADGE_TXT = (6, 36, 18)
BLUE = (96, 156, 255)
YELLOW = (255, 210, 70)

FONTES = Path(__file__).parent / "fontes"
_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(peso: str, size: int) -> ImageFont.FreeTypeFont:
    k = (peso, size)
    if k not in _cache:
        _cache[k] = ImageFont.truetype(str(FONTES / f"InterDisplay-{peso}.otf"), size)
    return _cache[k]


def reais(v: float, cents: bool = False) -> str:
    """1234.5 -> '1.234' (ou '1.234,50')."""
    s = f"{v:,.2f}" if cents else f"{round(v):,}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def short_name(title: str, limit: int = 60) -> str:
    """Nome enxuto: o pedaço antes da 1ª vírgula/traço, se não ficar curto demais."""
    t = re.sub(r"\s+", " ", title).strip()
    head = re.split(r"\s*,(?!\d)\s*|\s*\|\s*|\s+[-–]\s+", t)[0]   # "0,5ms" não corta
    if len(head) >= 18:
        t = head
    return t if len(t) <= limit else t[:limit - 1].rstrip() + "…"


def wrap(draw: ImageDraw.ImageDraw, text: str, f, width: int, max_lines: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=f) <= width:
            cur = test
            continue
        if cur:
            lines.append(cur)
        cur = w
        if len(lines) == max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and " ".join(lines) != " ".join(words):
        last = lines[-1]
        while last and draw.textlength(last + "…", font=f) > width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def bigger(url: str) -> str:
    """A listagem da KaBuM traz a foto miúda; a grande fica no mesmo lugar."""
    if "images.kabum.com.br" in url:
        url = re.sub(r"_m\.jpg$", "_gg.jpg", url).replace("/medium/", "/xlarge/")
    return url


def fetch_image(url: str | None, timeout: float = 15) -> Image.Image | None:
    if not url:
        return None
    for u in dict.fromkeys((bigger(url), url)):
        try:
            r = httpx.get(u, headers=HEADERS, timeout=timeout, follow_redirects=True)
            r.raise_for_status()
            return Image.open(io.BytesIO(r.content)).convert("RGBA")
        except Exception as ex:  # noqa: BLE001 - sem foto o card sai mesmo assim
            print(f"[card] foto falhou ({u[:60]}): {ex!r}")
    return None


def fit(ph: Image.Image, w: int, h: int) -> Image.Image:
    """Cabe em w x h, ampliando também (até 3x) quando a foto é pequena."""
    k = min(w / ph.width, h / ph.height, 3.0)
    return ph.resize((max(1, int(ph.width * k)), max(1, int(ph.height * k))), Image.LANCZOS)


def _price(draw, x_right: int, y: int, value: float, size: int, color=GREEN) -> int:
    """'R$' pequeno + valor gigante, alinhado à direita em x_right. Devolve o x inicial."""
    big, small = font("Black", size), font("Bold", size // 3)
    txt = reais(value, cents=value < 100 and value != round(value))
    wb = draw.textlength(txt, font=big)
    ws = draw.textlength("R$", font=small)
    x = x_right - wb
    draw.text((x, y), txt, font=big, fill=color)
    draw.text((x - ws - 14, y + size * 0.16), "R$", font=small, fill=color)
    return int(x - ws - 14)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG", optimize=True)
    return buf.getvalue()


LABELS = {  # (etiqueta no topo, cor, chamada acima do nome)
    "erro": ("ERRO DE PREÇO", YELLOW, "corre:"),
    "conferir": ("CONFERE ANTES", YELLOW, "pode ser erro:"),
    "promo": ("QUEDA REAL", GREEN, "pega este:"),
    "desejo": ("SEU DESEJO", BLUE, "achei:"),
    "seguido": ("VOCÊ SEGUE", BLUE, "baixou:"),
}


def offer_card(a, store_name: str, photo: Image.Image | None = None) -> bytes:
    """Card de UM alerta."""
    o = a.offer
    kind = "conferir" if a.confidence == "conferir" else a.kind
    label, lcolor, chamada = LABELS.get(kind, LABELS["erro"])
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    # topo: loja à esquerda, etiqueta à direita
    d.text((PAD, 56), store_name.upper(), font=font("Bold", 34), fill=GRAY)
    lw = d.textlength(label, font=font("Black", 34))
    d.rounded_rectangle((W - PAD - lw - 40, 46, W - PAD, 100), radius=27, outline=lcolor, width=3)
    d.text((W - PAD - lw - 20, 53), label, font=font("Black", 34), fill=lcolor)

    # card branco com a foto
    top, bottom = 128, 128 + 600
    d.rounded_rectangle((PAD, top, W - PAD, bottom), radius=36, fill=CARD)
    if photo is not None:
        ph = fit(photo, W - 2 * PAD - 120, bottom - top - 130)
        x = (W - ph.width) // 2
        y = top + 70 + (bottom - top - 70 - ph.height) // 2
        img.paste(ph, (x, y), ph)
    else:
        f = font("Bold", 40)
        t = "sem foto"
        d.text(((W - d.textlength(t, font=f)) / 2, (top + bottom) / 2 - 20), t, font=f, fill=GRAY)

    # selo "R$ X a menos"
    economia = a.ref_price - o.price
    if economia > 0 and a.kind != "desejo":
        sel = f"R$ {reais(economia)} a menos"
    elif a.kind == "desejo":
        sel = f"teto R$ {reais(a.ref_price)}"
    else:
        sel = None
    if sel:
        f = font("Black", 40)
        sw = d.textlength(sel, font=f)
        d.rounded_rectangle((PAD + 26, top + 26, PAD + 26 + sw + 44, top + 26 + 66), radius=16, fill=BADGE)
        d.text((PAD + 48, top + 33), sel, font=f, fill=BADGE_TXT)

    # chamada + nome
    y = bottom + 44
    d.text((PAD, y), chamada, font=font("Bold", 36), fill=BLUE)
    y += 52
    f = font("Black", 54)
    for line in wrap(d, short_name(o.title, 90), f, W - 2 * PAD, 2):
        d.text((PAD, y), line, font=f, fill=WHITE)
        y += 64

    # preço gigante à direita, "em vez de" à esquerda
    py = max(y + 20, 1010)
    x0 = _price(d, W - PAD, py, o.price, 168)
    if a.ref_price > o.price and a.kind != "desejo":
        f1, f2 = font("Medium", 34), font("Black", 52)
        d.text((PAD, py + 22), "em vez de", font=f1, fill=GRAY)
        old = f"R$ {reais(a.ref_price)}"
        d.text((PAD, py + 66), old, font=f2, fill=GRAY)
        ow = d.textlength(old, font=f2)
        d.line((PAD, py + 98, PAD + ow, py + 98), fill=GRAY, width=4)
        if PAD + ow + 20 < x0:
            d.text((PAD, py + 132), f"-{a.drop:.0%}", font=font("Black", 44), fill=GREEN)

    # rodapé: de onde veio a referência
    d.line((PAD, H - 118, W - PAD, H - 118), fill=LINE, width=2)
    f = font("Medium", 30)
    why = wrap(d, a.reason, f, W - 2 * PAD, 1)
    d.text((PAD, H - 92), why[0] if why else "", font=f, fill=GRAY)
    return _png(img)


def summary_card(alerts, show: int = 5) -> bytes:
    """Resumo de várias quedas: 'Os N achados saem por R$ X em vez de R$ Y'."""
    alerts = sorted(alerts, key=lambda a: -(a.ref_price - a.offer.price))[:show]
    agora = sum(a.offer.price for a in alerts)
    antes = sum(a.ref_price for a in alerts)
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    f = font("Black", 84)
    y = 90
    for line in wrap(d, f"Os {len(alerts)} achados saem por", f, W - 2 * PAD, 2):
        d.text((PAD, y), line, font=f, fill=WHITE)
        y += 96
    # "R$" + total gigante à esquerda
    big, small = font("Black", 230), font("Bold", 76)
    d.text((PAD, y + 40), "R$", font=small, fill=GREEN)
    d.text((PAD + d.textlength("R$", font=small) + 18, y - 10), reais(agora), font=big, fill=GREEN)
    y += 270
    f1, f2 = font("Medium", 40), font("Bold", 40)
    t1 = f"em vez de R$ {reais(antes)}. "
    d.text((PAD, y), t1, font=f1, fill=GRAY)
    t2 = f"R$ {reais(antes - agora)} ficam com você."
    x2 = PAD + d.textlength(t1, font=f1)
    if x2 + d.textlength(t2, font=f2) > W - PAD:
        y += 52
        x2 = PAD
    d.text((x2, y), t2, font=f2, fill=WHITE)
    y += 110

    # tabela
    row_h = max(96, min(118, (H - 60 - y) // (len(alerts) + 1)))
    fn, fo, fa = font("Bold", 33), font("Medium", 36), font("Black", 40)
    col_new = W - PAD
    col_old = W - PAD - 290
    d.line((PAD, y, W - PAD, y), fill=LINE, width=2)
    for a in alerts:
        name = wrap(d, short_name(a.offer.title, 70), fn, col_old - PAD - 170, 2)
        cy = y + (row_h - 46) // 2
        ny = y + (row_h - 40 * len(name)) // 2 - 2
        for ln in name:
            d.text((PAD, ny), ln, font=fn, fill=WHITE)
            ny += 40
        old = f"R$ {reais(a.ref_price)}"
        d.text((col_old - d.textlength(old, font=fo), cy), old, font=fo, fill=GRAY)
        d.text((col_old + 26, cy), "→", font=fo, fill=GRAY)
        new = f"R$ {reais(a.offer.price)}"
        d.text((col_new - d.textlength(new, font=fa), cy - 2), new, font=fa, fill=GREEN)
        y += row_h
        d.line((PAD, y, W - PAD, y), fill=LINE, width=2)
    cy = y + (row_h - 46) // 2
    d.line((PAD, y, W - PAD, y), fill=(70, 86, 110), width=3)
    d.text((PAD, cy), "Total", font=font("Black", 42), fill=WHITE)
    old = f"R$ {reais(antes)}"
    d.text((col_old - d.textlength(old, font=fo), cy), old, font=fo, fill=GRAY)
    d.text((col_old + 26, cy), "→", font=fo, fill=GRAY)
    new = f"R$ {reais(agora)}"
    d.text((col_new - d.textlength(new, font=fa), cy - 2), new, font=fa, fill=GREEN)
    return _png(img)
