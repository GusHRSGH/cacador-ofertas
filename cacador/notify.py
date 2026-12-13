"""Mensagens do Telegram (estilo "zoeira", pedido do Gustavo) e envio."""
from __future__ import annotations

import html
import os
import json
import re
import unicodedata

import httpx

from .models import Alert

STORE_NAMES = {
    "amazon": "Amazon", "mercadolivre": "Mercado Livre", "kabum": "KaBuM", "pichau": "Pichau",
    "terabyte": "Terabyte", "magalu": "Magalu", "casasbahia": "Casas Bahia",
    "americanas": "Americanas", "carrefour": "Carrefour", "fastshop": "Fast Shop",
    "colombo": "Colombo", "zoom": "Zoom", "havan": "Havan", "kalunga": "Kalunga",
    "efacil": "eFácil", "chipart": "ChipArt", "dell": "Dell", "samsung": "Samsung",
    "waz": "WAZ", "fujioka": "Fujioka", "samsclub": "Sam's Club", "motorola": "Motorola", "lojasmm": "Lojas MM",
}

# Abertura da mensagem por nível de confiança. {loja} vira o nome da loja.
HEADLINES = {
    "alta": "🚨🚨 CORRE QUE A {loja} DORMIU 🚨🚨",
    "média": "🔥 A {loja} tá de brincadeira com esse preço",
    "baixa": "👀 Pode ser só o \"de\" inflado da {loja}, mas olha isso",
    "conferir": "⚠️ OU É ERRO DE PREÇO OU EU LI ERRADO, CONFERE AÍ",
    "promo": "💡 Não é erro, mas é o menor preço que vi na {loja}",
}
FOOTERS = {
    "alta": "confiança: ALTA, comparei com o histórico, não é golpe (eu acho) 🙏",
    "média": "confiança: MÉDIA, comparei com outra loja 🤔",
    "baixa": "confiança: BAIXA, só tenho o \"de\" da loja como referência 🧂",
    "conferir": "confiança: CONFERIR, queda de 95%+ costuma ser erro meu, abre e vê 🔍",
    "promo": "promoção boa de verdade (comparei com o histórico, não com o \"de\") 🛍️",
}


def loja(store: str) -> str:
    return STORE_NAMES.get(store, store)


def brl(v: float) -> str:
    s = f"{v:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def e(s) -> str:
    return html.escape(str(s), quote=False)


def format_alert(a: Alert) -> str:
    o = a.offer
    nome = loja(o.store)
    lines = []
    if a.kind == "desejo":
        lines.append(f"🎯 <b>ACHEI SEU DESEJO</b> na {e(nome)}!")
    elif a.kind == "seguido":
        lines.append(f"👁️ <b>CAIU O PREÇO</b> do que você tá seguindo na {e(nome)}!")
    else:
        head = HEADLINES.get(a.confidence, HEADLINES["média"]).format(loja=nome.upper())
        lines.append(f"<b>{e(head)}</b>")
    if a.priority:
        lines.append("🔥 <b>PRIORIDADE</b> (tá na sua lista)")
    lines += ["", f"<b>{e(o.title[:180])}</b>", ""]
    if a.kind == "desejo":
        # o ref do desejo é o SEU teto, não o preço normal do produto
        lines.append(f"💰 <b>{brl(o.price)}</b>  (seu teto: {brl(a.ref_price)})")
    else:
        lines.append(f"💰 <b>{brl(o.price)}</b>" + (f"  (normal: {brl(a.ref_price)})" if a.ref_price > o.price else ""))
    if a.ref_price > o.price and a.kind != "desejo":
        lines.append(f"📉 <b>-{a.drop:.0%}</b> · economiza {brl(a.ref_price - o.price)}")
    if a.hist_days:
        partes = []
        if a.hist_min:
            partes.append(f"menor {brl(a.hist_min)}")
        if a.hist_max:
            partes.append(f"maior {brl(a.hist_max)}")
        dias = "1 dia" if a.hist_days == 1 else f"{a.hist_days} dias"
        lines.append(f"📊 Histórico: {' · '.join(partes + [f'de olho há {dias}'])}")
    else:
        lines.append("📊 Histórico: produto novo pra mim, primeira vez que vejo")
    if o.seller:
        lines.append(f"🏪 Vendido por: {e(o.seller)}")
    if a.others:
        outras = ", ".join(f"{e(loja(s))} {brl(p)}" for s, p in sorted(a.others, key=lambda x: x[1])[:4])
        lines.append(f"🔎 Em outras lojas: {outras}")
    lines.append(f"🧾 Referência: {e(a.reason)}")
    for x in a.extras[:3]:
        lines.append(f"• {e(x)}")
    foot = {"desejo": "lista de desejos ✅", "seguido": "produto que você mandou seguir 👁️"}.get(a.kind)
    lines += ["", f"<i>{e(foot or FOOTERS.get(a.confidence, ''))}</i>"]
    return "\n".join(lines)


def is_loud(a: Alert) -> bool:
    """Toca o celular? Só pro que vale largar tudo: alta/média/conferir, prioridade e desejo.
    "baixa" (só o "de" da loja) e "promo" chegam no silêncio."""
    return a.priority or a.kind == "desejo" or a.confidence not in ("baixa", "promo")


def format_digest(alerts: list[Alert]) -> str:
    """Vários alertas fracos (confiança baixa) numa mensagem só, sem foto."""
    lines = [f"🧂 <b>{len(alerts)} descontos com cara de \"de\" inflado</b>",
             "<i>Só tenho o preço \"de\" da loja como referência. Vale olhar, não vale correr.</i>", ""]
    for a in alerts:
        o = a.offer
        lines.append(f"• <a href=\"{e(o.url)}\">{e(o.title[:70])}</a>\n"
                     f"   {e(loja(o.store))}: <b>{brl(o.price)}</b> (de {brl(a.ref_price)}, -{a.drop:.0%})")
    return "\n".join(lines)


def format_promo_digest(alerts: list[Alert], show: int = 15) -> str:
    """Quedas reais (a loja cobrava mais e baixou) numa mensagem só, maior queda primeiro."""
    alerts = sorted(alerts, key=lambda a: -a.drop)
    lines = [f"💡 <b>{len(alerts)} quedas de preço de verdade</b>",
             "<i>A própria loja cobrava mais e baixou. Não é erro, é promoção, e nenhuma outra loja que eu vejo tá mais barata.</i>", ""]
    for a in alerts[:show]:
        o = a.offer
        lines.append(f"• <a href=\"{e(o.url)}\">{e(o.title[:70])}</a>\n"
                     f"   {e(loja(o.store))}: <b>{brl(o.price)}</b> (era {brl(a.ref_price)}, -{a.drop:.0%})")
    if len(alerts) > show:
        lines.append(f"\n…e mais {len(alerts) - show}. Tudo no painel.")
    return "\n".join(lines)


def format_wish_digest(terms: str, wid: int, alerts: list[Alert], show: int = 10) -> str:
    """Desejo que bateu com MUITA coisa: uma mensagem só, do mais barato pro mais caro."""
    alerts = sorted(alerts, key=lambda a: a.offer.price)
    lines = [f"🎯 <b>Seu desejo #{wid} \"{e(terms)}\" bateu com {len(alerts)} produtos</b>",
             f"<i>Os {min(show, len(alerts))} mais baratos. Desejo muito genérico? Refina com /remover {wid} e um /desejo mais específico.</i>", ""]
    for a in alerts[:show]:
        o = a.offer
        lines.append(f"• <a href=\"{e(o.url)}\">{e(o.title[:70])}</a>\n   {e(loja(o.store))}: <b>{brl(o.price)}</b>")
    if len(alerts) > show:
        lines.append(f"\n…e mais {len(alerts) - show}.")
    return "\n".join(lines)


def format_end(title: str, store: str, alert_price: float, now_price: float) -> str:
    return (f"❌ <b>Acabou</b> na {e(loja(store))}: {e(title[:120])}\n"
            f"Voltou pra {brl(now_price)} (no alerta tava {brl(alert_price)}) 🥀")


# ---------------------------------------------------------------- envio
def _creds():
    return os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")


def _api(method: str, data: dict, timeout: float = 25) -> dict | None:
    token, _ = _creds()
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=data, timeout=timeout)
    except httpx.HTTPError as ex:
        print(f"[telegram] {method} falhou: {ex!r}")
        return None
    if r.status_code != 200:
        print(f"[telegram] {method} falhou {r.status_code}: {r.text[:300]}")
        return None
    return r.json()


def send(text: str, silent: bool = False) -> bool:
    """Mensagem de texto simples. Sem token configurado, só imprime."""
    token, chat = _creds()
    if not token or not chat:
        print("---- (Telegram não configurado, imprimindo) ----")
        print(text)
        return False
    return _api("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                                "disable_web_page_preview": True,
                                "disable_notification": silent}) is not None


def send_png(png: bytes, caption: str, silent: bool = True, kb: dict | None = None) -> bool:
    """Manda uma imagem gerada aqui (gráfico do /preco, cards de oferta). Upload multipart."""
    token, chat = _creds()
    if not token or not chat:
        print(f"---- (Telegram não configurado: imagem de {len(png)} bytes não enviada) ----")
        return False
    data = {"chat_id": chat, "caption": caption[:1024], "parse_mode": "HTML",
            "disable_notification": str(silent).lower()}
    if kb:
        data["reply_markup"] = json.dumps(kb)
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendPhoto",
                       data=data, files={"photo": ("oferta.png", png, "image/png")}, timeout=40)
    except httpx.HTTPError as ex:
        print(f"[telegram] sendPhoto (upload) falhou: {ex!r}")
        return False
    if r.status_code != 200:
        print(f"[telegram] sendPhoto (upload) falhou {r.status_code}: {r.text[:300]}")
    return r.status_code == 200


def send_promo_digest(alerts: list[Alert], cards: bool = True) -> bool:
    """Resumo das quedas: card "Os N achados saem por R$ X" + a lista com os links."""
    if cards and len(alerts) >= 2:
        try:
            from .card import summary_card
            send_png(summary_card(alerts), "💡 <b>Achados dessa rodada</b> (lista com os links logo abaixo)")
        except Exception as ex:  # noqa: BLE001 - o card é enfeite, a lista é o que importa
            print(f"[card] resumo falhou: {ex!r}")
    return send(format_promo_digest(alerts), silent=True)


def send_alert(a: Alert, cards: bool = True) -> bool:
    """Alerta com o CARD (imagem no estilo post: foto, preço gigante, "R$ X a menos")
    + texto completo na legenda + botão "Abrir oferta". Se o card falhar, vai a foto
    da loja; se a foto falhar, vai só o texto. Fracos (baixa/promo) sem som."""
    text = format_alert(a)
    token, chat = _creds()
    if not token or not chat:
        print("---- (Telegram não configurado, imprimindo) ----")
        print(text)
        return False
    silent = not is_loud(a)
    kb = {"inline_keyboard": [[{"text": "🛒 Abrir oferta", "url": a.offer.url}]]}
    if cards and len(text) <= 1024:
        try:
            from .card import fetch_image, offer_card
            png = offer_card(a, loja(a.offer.store), fetch_image(a.offer.image))
        except Exception as ex:  # noqa: BLE001 - card é enfeite, alerta não pode morrer por ele
            print(f"[card] falhou: {ex!r}")
            png = None
        if png and send_png(png, text, silent=silent, kb=kb):
            return True
    if a.offer.image and len(text) <= 1024:   # legenda de foto tem limite de 1024
        if _api("sendPhoto", {"chat_id": chat, "photo": a.offer.image, "caption": text,
                              "parse_mode": "HTML", "reply_markup": kb, "disable_notification": silent}):
            return True
    return _api("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML",
                                "disable_web_page_preview": False, "reply_markup": kb,
                                "disable_notification": silent}) is not None


def normalize(s: str) -> str:
    """minúsculo e sem acento, pra comparar títulos e palavras."""
    s = unicodedata.normalize("NFKD", s.lower())
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c)))
