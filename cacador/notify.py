from __future__ import annotations

import html
import os

import httpx

from .models import Alert

STORE_NAMES = {
    "amazon": "Amazon",
    "mercadolivre": "Mercado Livre",
    "kabum": "KaBuM",
    "pichau": "Pichau",
    "terabyte": "Terabyte",
    "magalu": "Magalu",
    "casasbahia": "Casas Bahia",
    "americanas": "Americanas",
    "carrefour": "Carrefour",
    "fastshop": "Fast Shop",
}

CONF_EMOJI = {"alta": "🚨", "média": "🔥", "baixa": "👀", "conferir": "⚠️"}


def brl(v: float) -> str:
    s = f"{v:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def format_alert(a: Alert) -> str:
    o = a.offer
    loja = STORE_NAMES.get(o.store, o.store)
    lines = [
        f"{CONF_EMOJI.get(a.confidence, '🔥')} <b>-{a.drop:.0%}</b> na {html.escape(loja)} (confiança: {a.confidence})",
        f"<b>{html.escape(o.title[:200])}</b>",
        f"💰 <b>{brl(o.price)}</b>  |  normal: {brl(a.ref_price)}",
        f"📊 Referência: {html.escape(a.reason)}",
    ]
    for e in a.extras:
        lines.append(f"• {html.escape(e)}")
    lines.append(f'<a href="{html.escape(o.url, quote=True)}">Abrir oferta</a>')
    return "\n".join(lines)


def send(text: str) -> bool:
    """Manda pro Telegram. Sem token configurado, só imprime no terminal."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("---- (Telegram não configurado, imprimindo) ----")
        print(text)
        return False
    r = httpx.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": "false"},
        timeout=20,
    )
    if r.status_code != 200:
        print(f"[telegram] falhou {r.status_code}: {r.text[:300]}")
        return False
    return True
