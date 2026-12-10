"""Comandos do Telegram, lista de desejos, pausa e "acabou".

O robô roda de tempos em tempos (GitHub Actions), não fica ligado. Então os
comandos que você manda pro bot ficam guardados no Telegram e são lidos no
começo da próxima rodada (getUpdates). A resposta chega com esse atraso.

Segurança: só obedece mensagens do TELEGRAM_CHAT_ID configurado. Qualquer
outra pessoa que achar o bot e mandar comando é ignorada.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta

from .db import DB
from .models import Alert, Offer
from .notify import _api, brl, e, format_end, loja, normalize, send

AJUDA = """🤖 <b>Comandos do Caçador</b>
/desejo rtx 4070 3000  → me avisa se achar "rtx 4070" por até R$ 3.000
/lista  → seus desejos e se tô pausado
/remover 2  → apaga o desejo nº 2
/pausar 3h  → silêncio por 3h (aceita 30m, 3h, 2d)
/voltar  → acaba a pausa
/preco iphone 17  → menor preço que eu já vi disso

⏳ Eu leio os comandos no começo de cada rodada, então a resposta pode demorar um pouco."""

WISH_SCHEMA = """
create table if not exists wishes(
    id integer primary key autoincrement,
    terms text not null,
    max_price real not null,
    created text not null
);
"""


def ensure_schema(db: DB) -> None:
    db.con.executescript(WISH_SCHEMA)


# ---------------------------------------------------------------- pausa
def paused_until(db: DB) -> datetime | None:
    v = db.get_meta("pausa_ate")
    return datetime.fromisoformat(v) if v else None


def is_paused(db: DB, now: datetime) -> bool:
    until = paused_until(db)
    return until is not None and now < until


_DUR = re.compile(r"^(\d+)\s*(m|min|h|d)?$")


def parse_duration(s: str) -> timedelta | None:
    m = _DUR.match(s.strip().lower())
    if not m:
        return None
    n, unit = int(m.group(1)), (m.group(2) or "h")
    return timedelta(minutes=n) if unit in ("m", "min") else timedelta(days=n) if unit == "d" else timedelta(hours=n)


# ---------------------------------------------------------------- desejos
def add_wish(db: DB, terms: str, max_price: float, now: datetime) -> int:
    cur = db.con.execute("insert into wishes(terms, max_price, created) values(?,?,?)",
                         (normalize(terms), max_price, now.isoformat(timespec="seconds")))
    return cur.lastrowid


def wishes(db: DB) -> list[tuple[int, str, float]]:
    return db.con.execute("select id, terms, max_price from wishes order by id").fetchall()


def match_wishes(db: DB, o: Offer, today: date, now: datetime) -> Alert | None:
    """Oferta bate com algum desejo? Não repete o mesmo produto por 24h, a não ser que caia mais."""
    title = normalize(o.title)
    for wid, terms, max_price in wishes(db):
        if o.price > max_price or not all(t in title for t in terms.split()):
            continue
        k = f"desejo:{wid}:{o.key}"
        last = db.get_meta(k)
        if last:
            lp, lts = last.split("|")
            if now - datetime.fromisoformat(lts) < timedelta(hours=24) and o.price >= float(lp) * 0.97:
                continue
        db.set_meta(k, f"{o.price}|{now.isoformat(timespec='seconds')}")
        return Alert(o, max_price, max(0.0, 1 - o.price / max_price), f"seu desejo #{wid}: \"{terms}\" até {brl(max_price)}",
                     "alta", kind="desejo")
    return None


# ---------------------------------------------------------------- /preco
def price_lookup(db: DB, query: str, limit: int = 5) -> str:
    terms = normalize(query).split()
    if not terms:
        return "Manda assim: /preco iphone 17"
    rows = db.con.execute(
        """select p.key, p.store, p.title, p.url, min(d.price_min), max(d.day)
           from products p join daily d on d.key = p.key group by p.key""").fetchall()
    hits = [r for r in rows if all(t in normalize(r[2] or "") for t in terms)]
    if not hits:
        return f"Nunca vi nada com \"{e(query)}\" 🤷"
    hits.sort(key=lambda r: r[4])
    out = [f"🔎 Menores preços que já vi pra \"{e(query)}\" ({len(hits)} produtos):"]
    for key, store, title, url, lo, day in hits[:limit]:
        last = db.con.execute("select price_last from daily where key=? order by day desc limit 1", (key,)).fetchone()[0]
        out.append(f"• <a href=\"{e(url)}\">{e(title[:70])}</a>\n   {e(loja(store))}: menor {brl(lo)} · hoje/último {brl(last)}")
    return "\n".join(out)


# ---------------------------------------------------------------- comandos
def process_commands(db: DB, now: datetime) -> int:
    """Lê comandos novos do Telegram e responde. Devolve quantos processou."""
    if not os.environ.get("TELEGRAM_BOT_TOKEN") or not os.environ.get("TELEGRAM_CHAT_ID"):
        return 0
    chat = str(os.environ["TELEGRAM_CHAT_ID"])
    offset = int(db.get_meta("tg_offset") or 0)
    r = _api("getUpdates", {"offset": offset, "timeout": 0, "allowed_updates": ["message"]})
    if not r:
        return 0
    n = 0
    for upd in r.get("result", []):
        db.set_meta("tg_offset", str(upd["update_id"] + 1))
        msg = upd.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue  # não é você: ignora
        text = (msg.get("text") or "").strip()
        if text.startswith("/"):
            send(handle(db, text, now))
            n += 1
    db.commit()
    return n


def handle(db: DB, text: str, now: datetime) -> str:
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    arg = arg.strip()
    if cmd == "/desejo":
        m = re.match(r"^(.*?\S)\s+(?:r\$\s*)?([\d.,]+)$", arg, re.I)
        if not m:
            return "Manda assim: /desejo rtx 4070 3000  (termos e depois o preço máximo)"
        from .extract import parse_brl
        price = parse_brl(m.group(2))
        if not price:
            return "Não entendi o preço 😅 Ex.: /desejo ps5 slim 2500"
        wid = add_wish(db, m.group(1), price, now)
        return f"Anotado ✅ desejo #{wid}: \"{e(normalize(m.group(1)))}\" até {brl(price)}. Te aviso quando aparecer."
    if cmd == "/lista":
        ws = wishes(db)
        out = ["📝 <b>Seus desejos</b>"] + [f"#{i} \"{e(t)}\" até {brl(p)}" for i, t, p in ws] if ws else ["📝 Nenhum desejo ainda. Ex.: /desejo iphone 17 4000"]
        until = paused_until(db)
        if until and now < until:
            out.append(f"\n😴 Pausado até {until:%d/%m %H:%M}")
        return "\n".join(out)
    if cmd == "/remover":
        if not arg.lstrip("#").isdigit():
            return "Manda assim: /remover 2  (o número tá no /lista)"
        cur = db.con.execute("delete from wishes where id=?", (int(arg.lstrip("#")),))
        return "Removido 🗑️" if cur.rowcount else "Não achei esse número. Confere no /lista"
    if cmd == "/pausar":
        d = parse_duration(arg or "3h")
        if not d:
            return "Manda assim: /pausar 3h  (ou 30m, 2d)"
        until = now + d
        db.set_meta("pausa_ate", until.isoformat(timespec="seconds"))
        return f"😴 Beleza, silêncio até {until:%d/%m %H:%M}. Erro de preço que aparecer nesse meio tempo eu aviso depois, se ainda tiver valendo."
    if cmd == "/voltar":
        db.set_meta("pausa_ate", "")
        return "🔔 Voltei! Alertas ligados."
    if cmd == "/preco":
        return price_lookup(db, arg)
    return AJUDA


# ---------------------------------------------------------------- "acabou"
def check_ended(db: DB, o: Offer, now: datetime, rise: float = 1.15, days: int = 7) -> str | None:
    """Produto que deu alerta nos últimos dias voltou a subir 15%+? Avisa 1 vez."""
    lp, lts = db.last_alert(o.key)
    if lp is None or lts is None or now - lts > timedelta(days=days) or o.price < lp * rise:
        return None
    k = f"fim:{o.key}"
    if db.get_meta(k) == lts.isoformat():
        return None
    db.set_meta(k, lts.isoformat())
    return format_end(o.title, o.store, lp, o.price)
