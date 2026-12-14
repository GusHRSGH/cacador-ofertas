"""Comandos do Telegram, lista de desejos, pausa e "acabou".

O robô roda de tempos em tempos (GitHub Actions), não fica ligado. Então os
comandos que você manda pro bot ficam guardados no Telegram e são lidos no
começo da próxima rodada (getUpdates). A resposta chega com esse atraso.

Segurança: só obedece mensagens do TELEGRAM_CHAT_ID configurado. Qualquer
outra pessoa que achar o bot e mandar comando é ignorada.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from .db import DB
from .models import Alert, Offer
from .notify import _api, brl, e, format_end, loja, normalize, send
from .stores import REGISTRY

AJUDA = """🤖 <b>Comandos do Caçador</b>
/desejo rtx 4070 3000  → me avisa se achar "rtx 4070" por até R$ 3.000
   (todas as palavras precisam estar no título; use poucas: "console ps5", não "console video game ps5")
/lista  → seus desejos e se tô pausado
/remover 2  → apaga o desejo nº 2
/status  → tô vivo? última rodada, quantos produtos li, lojas fora
/pausar 3h  → silêncio por 3h (aceita 30m, 3h, 2d)
/voltar  → acaba a pausa
/preco iphone 17  → menor preço que eu já vi disso (+ gráfico)
/top  → as 10 maiores quedas de hoje
/seguir &lt;link&gt;  → vigio esse produto e aviso QUALQUER queda
/parar 1  → para de seguir o nº 1 (número no /lista)
/ignorar soundbar  → nunca mais me avisa de soundbar (/ignorar sozinho lista)
/liberar soundbar  → desfaz o /ignorar
/minimo 300  → só alerta produto acima de R$ 300 (/minimo 0 desliga)
/maximo 500  → só alerta produto até R$ 500 (/maximo 0 desliga)
/usado ps5 2500  → vigia USADO no Facebook/OLX de Maringá até R$ 2.500 (roda no seu PC)
/usado  → lista · /usado apagar 2  → apaga o nº 2

⏳ Eu leio os comandos no começo de cada rodada, então a resposta pode demorar um pouco."""

WISH_SCHEMA = """
create table if not exists wishes(
    id integer primary key autoincrement,
    terms text not null,
    max_price real not null,
    created text not null
);
create table if not exists follows(
    id integer primary key autoincrement,
    url text not null,
    store text not null,
    title text,
    last_price real,
    created text not null
);
"""


# Menu que aparece no Telegram quando você digita "/". Mantenha igual ao COMANDOS.md.
MENU = [
    ("desejo", "avisa quando achar algo até um preço: /desejo ps5 2500"),
    ("lista", "desejos, seguidos, ignorados, mínimo e pausa"),
    ("remover", "apaga um desejo: /remover 2"),
    ("seguir", "vigia um link e avisa qualquer queda"),
    ("parar", "para de seguir: /parar 1"),
    ("preco", "menor preço já visto + gráfico: /preco iphone 17"),
    ("top", "as 10 maiores quedas de hoje"),
    ("ignorar", "nunca mais alerta essa palavra: /ignorar soundbar"),
    ("liberar", "desfaz o /ignorar"),
    ("minimo", "só alerta acima de um valor: /minimo 300"),
    ("maximo", "só alerta até um valor: /maximo 500"),
    ("usado", "vigia usado em Maringá (Facebook/OLX): /usado ps5 2500"),
    ("pausar", "silêncio por um tempo: /pausar 3h"),
    ("voltar", "acaba a pausa"),
    ("status", "tô vivo? última rodada, produtos lidos, lojas"),
    ("ajuda", "mostra todos os comandos"),
]


def sync_menu(db: DB) -> bool:
    """Manda o MENU pro Telegram (setMyCommands), só quando ele muda."""
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        return False
    sig = json.dumps(MENU, ensure_ascii=False)
    if db.get_meta("menu_telegram") == sig:
        return False
    if _api("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in MENU]}):
        db.set_meta("menu_telegram", sig)
        return True
    return False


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


# Apelidos: o título pode usar um nome e o desejo outro. Vale nos dois sentidos.
ALIASES = [("ps5", "playstation 5"), ("ps4", "playstation 4"), ("xbox series x", "xsx"),
           ("nintendo switch 2", "switch 2"), ("iphone", "apple iphone"), ("notebook", "laptop"),
           ("tv", "televisao"), ("tv", "smart tv"), ("celular", "smartphone"), ("fone", "headphone"),
           ("placa de video", "gpu")]


def expand(title_norm: str) -> str:
    """Título + os apelidos que ele contém, pra "ps5" achar "Console PlayStation 5"."""
    extra = []
    for a, b in ALIASES:
        if re.search(rf"\b{re.escape(a)}\b", title_norm):
            extra.append(b)
        if re.search(rf"\b{re.escape(b)}\b", title_norm):
            extra.append(a)
    return title_norm + (" | " + " | ".join(extra) if extra else "")


def match_wishes(db: DB, o: Offer, today: date, now: datetime, acfg: dict | None = None) -> Alert | None:
    """Oferta bate com algum desejo? Não repete o mesmo produto por 24h, a não ser que caia mais.

    O filtro de acessório/usado do config vale aqui também ("iphone 17" não
    pega "Capa para iPhone 17"), a não ser que a palavra esteja no próprio desejo."""
    from .detect import _excluded
    acfg = acfg or {}
    title = expand(normalize(o.title))
    for wid, terms, max_price in wishes(db):
        if o.price > max_price or not all(t in title for t in terms.split()):
            continue
        words = [w for w in acfg.get("excluir_palavras", []) if normalize(w) not in terms]
        prefixes = [w for w in acfg.get("excluir_se_comecar_com", []) if normalize(w) not in terms]
        if _excluded(o.title, words, prefixes):
            continue
        k = f"desejo:{wid}:{o.key}"
        last = db.get_meta(k)
        if last:
            lp, lts = last.split("|")
            if now - datetime.fromisoformat(lts) < timedelta(hours=24) and o.price >= float(lp) * 0.97:
                continue
        db.set_meta(k, f"{o.price}|{now.isoformat(timespec='seconds')}")
        return Alert(o, max_price, max(0.0, 1 - o.price / max_price), f"seu desejo #{wid}: \"{terms}\" até {brl(max_price)}",
                     "alta", kind="desejo", wish_id=wid)
    return None


# ---------------------------------------------------------------- preferências (/ignorar, /minimo)
def user_ignore(db: DB) -> list[str]:
    return json.loads(db.get_meta("user_ignorar") or "[]")


def user_min(db: DB) -> float | None:
    v = db.get_meta("user_minimo")
    return float(v) if v else None


def usados(db: DB) -> list[dict]:
    """Buscas de usado (Facebook Marketplace / OLX), quem executa é o usados.py no PC."""
    return json.loads(db.get_meta("usados") or "[]")


def user_max(db: DB) -> float | None:
    v = db.get_meta("user_maximo")
    return float(v) if v else None


def apply_prefs(db: DB, acfg: dict) -> dict:
    """Junta o que você mandou pelo Telegram por cima do config.yaml."""
    out = dict(acfg)
    out["excluir_palavras"] = list(acfg.get("excluir_palavras", [])) + user_ignore(db)
    m = user_min(db)
    if m is not None:
        out["preco_minimo"] = m
    mx = user_max(db)
    if mx is not None:
        out["preco_maximo"] = mx
    return out


# ---------------------------------------------------------------- /seguir
def store_for_url(url: str) -> str | None:
    """Qual loja é esse link? Compara o domínio com o `base` de cada loja."""
    host = (urlparse(url).hostname or "").lower()
    for name, cls in REGISTRY.items():
        bhost = urlparse(cls.base).hostname or ""
        root = bhost.removeprefix("www.").removeprefix("site.")
        if root and (host == root or host.endswith("." + root)):
            return name
    return None


def url_id(url: str) -> str:
    """Link sem https, www, ?query e #: pra comparar o link que você mandou com o da listagem."""
    u = urlparse(url.strip())
    return ((u.hostname or "").removeprefix("www.") + u.path).rstrip("/").lower()


def follows(db: DB) -> list[tuple[int, str, str, str | None, float | None]]:
    return db.con.execute("select id, url, store, title, last_price from follows order by id").fetchall()


def add_follow(db: DB, url: str, active: set[str], now: datetime) -> str:
    url = url.strip().strip("<>")
    if not re.match(r"^https?://", url):
        return "Manda o link inteiro: /seguir https://www.kabum.com.br/produto/..."
    store = store_for_url(url)
    if store is None:
        return "Não conheço essa loja 😅 Sigo só as que eu já leio (manda /lista pra ver o que tô seguindo)."
    if store not in active:
        return f"A {e(loja(store))} me bloqueia, então não consigo vigiar esse link 🥀"
    if any(url_id(u) == url_id(url) for _, u, *_ in follows(db)):
        return "Já tô seguindo esse 👁️"
    cur = db.con.execute("insert into follows(url, store, created) values(?,?,?)",
                         (url, store, now.isoformat(timespec="seconds")))
    return (f"👁️ Seguindo (#{cur.lastrowid}) na {e(loja(store))}. Na próxima rodada eu pego o preço atual "
            "e a partir daí aviso QUALQUER queda.")


def check_follow(db: DB, fid: int, url: str, store: str, title: str | None, last: float | None,
                 offer: Offer | None, now: datetime) -> tuple[Alert | None, str | None]:
    """Compara o preço de agora com o último visto. Devolve (alerta de queda, aviso de início)."""
    if offer is None:
        return None, None
    db.con.execute("update follows set title=?, last_price=? where id=?", (offer.title, offer.price, fid))
    if last is None:
        return None, (f"👁️ Comecei a seguir #{fid}: {e(offer.title[:90])}\n"
                      f"{e(loja(store))} agora: <b>{brl(offer.price)}</b>. Qualquer queda eu aviso.")
    if offer.price < last - 0.005:
        return Alert(offer, last, 1 - offer.price / last, f"último preço que eu vi: {brl(last)}", "alta",
                     kind="seguido"), None
    return None, None


# ---------------------------------------------------------------- backup (estado/usuario.json)
def export_state(db: DB) -> dict:
    """Só o que VOCÊ configurou (desejos, seguidos, ignorados, mínimo, pausa). O histórico de preços não.
    Leva os números (#id) junto, pra /remover 2 ser o mesmo desejo no PC e no GitHub."""
    return {
        "desejos": [{"id": i, "termos": t, "ate": p} for i, t, p in wishes(db)],
        "seguindo": [{"id": i, "url": u, "loja": s} for i, u, s, _, _ in follows(db)],
        "ignorar": user_ignore(db),
        "minimo": user_min(db),
        "maximo": user_max(db),
        "usados": usados(db),
        "pausa_ate": db.get_meta("pausa_ate") or None,
    }


def save_state(db: DB, path: Path) -> bool:
    """Grava o estado se mudou. Devolve True se escreveu."""
    text = json.dumps(export_state(db), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def sync_state(db: DB, path: Path, now: datetime) -> bool:
    """Deixa o banco IGUAL ao estado/usuario.json (a fonte da verdade).

    O arquivo pode ter sido mudado por outro lugar (o ouvinte no seu PC, ou uma
    rodada anterior). Roda no começo de toda rodada. O que é só do banco (último
    preço de um seguido, anti-repetição de alerta) é mantido."""
    if not path.exists():
        return False
    st = json.loads(path.read_text(encoding="utf-8"))
    ts = now.isoformat(timespec="seconds")
    changed = False
    have = {i: (t, p) for i, t, p in wishes(db)}
    ds = st.get("desejos", [])
    # formato antigo (sem número): numera pela ordem, 1, 2, 3...
    want = {(w.get("id") if all("id" in x for x in ds) else n): (w["termos"], float(w["ate"]))
            for n, w in enumerate(ds, 1)}
    if have != want:
        db.con.execute("delete from wishes")
        for wid, (t, p) in want.items():
            db.con.execute("insert into wishes(id, terms, max_price, created) values(?,?,?,?)", (wid, t, p, ts))
        changed = True
    fhave = {i: (u, s) for i, u, s, _, _ in follows(db)}
    fs = st.get("seguindo", [])
    fwant = {(f.get("id") if all("id" in x for x in fs) else n): (f["url"], f["loja"]) for n, f in enumerate(fs, 1)}
    if fhave != fwant:
        for fid, (u, s_) in fhave.items():
            if fwant.get(fid) != (u, s_):
                db.con.execute("delete from follows where id=?", (fid,))
        for fid, (u, s_) in fwant.items():
            if fhave.get(fid) != (u, s_):
                db.con.execute("insert into follows(id, url, store, created) values(?,?,?,?)", (fid, u, s_, ts))
        changed = True
    for k, v in (("user_ignorar", json.dumps(st.get("ignorar") or [], ensure_ascii=False)),
                 ("user_minimo", "" if st.get("minimo") is None else str(st["minimo"])),
                 ("user_maximo", "" if st.get("maximo") is None else str(st["maximo"])),
                 ("usados", json.dumps(st.get("usados") or [], ensure_ascii=False)),
                 ("pausa_ate", st.get("pausa_ate") or "")):
        if (db.get_meta(k) or "") != v and not (k == "user_ignorar" and v == "[]" and not db.get_meta(k)):
            db.set_meta(k, v)
            changed = True
    db.commit()
    return changed


# ---------------------------------------------------------------- /status e boletim
def _ago(ts: str, now: datetime) -> str:
    m = int((now - datetime.fromisoformat(ts)).total_seconds() // 60)
    return "agora" if m < 1 else f"há {m} min" if m < 60 else f"há {m // 60}h{m % 60:02d}"


def record_run(db: DB, now: datetime, total: int, report: dict, sent: int) -> None:
    """Guarda o resumo da rodada (pro /status) e acumula pro boletim."""
    falhas = sorted(k for k, v in report.items() if not v.endswith("produtos") or v.startswith("0 "))
    db.set_meta("ultima_rodada", json.dumps({"ts": now.isoformat(timespec="seconds"), "produtos": total,
                                             "lojas": len(report), "falhas": falhas, "alertas": sent}))
    acc = json.loads(db.get_meta("boletim_acum") or "{}")
    acc = {"desde": acc.get("desde") or now.isoformat(timespec="seconds"),
           "rodadas": acc.get("rodadas", 0) + 1, "alertas": acc.get("alertas", 0) + sent}
    db.set_meta("boletim_acum", json.dumps(acc))
    if sent:
        db.set_meta("ultimo_envio", now.isoformat(timespec="seconds"))


def status_text(db: DB, now: datetime) -> str:
    r = json.loads(db.get_meta("ultima_rodada") or "{}")
    if not r:
        return "Ainda não terminei nenhuma rodada desde que ganhei o /status. Já já 🫡"
    out = [f"🟢 <b>Tô vivo!</b> Última rodada {_ago(r['ts'], now)} ({r['ts'][11:16]})",
           f"📦 {r['produtos']:,} produtos lidos em {r['lojas'] - len(r['falhas'])} de {r['lojas']} lojas".replace(",", "."),
           f"🚨 {r['alertas']} alerta(s) nessa rodada"]
    if r["falhas"]:
        out.append("⚠️ Fora nessa rodada: " + ", ".join(e(loja(x)) for x in r["falhas"]))
    last = db.get_meta("ultimo_envio")
    if last:
        out.append(f"📨 Último alerta {_ago(last, now)}")
    if is_paused(db, now):
        out.append(f"😴 Pausado até {paused_until(db):%d/%m %H:%M}")
    out.append("\n<i>Silêncio = nada passou nos filtros. Melhor que alerta furado.</i>")
    return "\n".join(out)


def boletim(db: DB, now: datetime, horas: float) -> str | None:
    """Se faz `horas` que eu não falo nada, um "tô vivo" SEM SOM com o resumo do período."""
    if horas <= 0:
        return None
    marks = [v for v in (db.get_meta("ultimo_envio"), db.get_meta("ultimo_boletim")) if v]
    acc = json.loads(db.get_meta("boletim_acum") or "{}")
    start = max(marks) if marks else acc.get("desde")
    if not start or now - datetime.fromisoformat(start) < timedelta(hours=horas):
        return None
    r = json.loads(db.get_meta("ultima_rodada") or "{}")
    db.set_meta("ultimo_boletim", now.isoformat(timespec="seconds"))
    db.set_meta("boletim_acum", "{}")
    txt = (f"🟢 Tô vivo. Nas últimas {horas:g}h: {acc.get('rodadas', 0)} rodadas, "
           f"~{r.get('produtos', 0):,} produtos por rodada, {acc.get('alertas', 0)} alerta(s).".replace(",", "."))
    if r.get("falhas"):
        txt += "\n⚠️ Fora agora: " + ", ".join(e(loja(x)) for x in r["falhas"])
    return txt + "\n<i>Nada valia o seu tempo. Sigo de olho 👀</i>"


# ---------------------------------------------------------------- /top
def top_text(db: DB, today: date, acfg: dict) -> str:
    from .detect import _excluded
    rows = [r for r in db.top_drops(today, 60)
            if not _excluded(r[2] or "", acfg.get("excluir_palavras", []), acfg.get("excluir_se_comecar_com", []))
            and r[6] >= float(acfg.get("preco_minimo", 0))][:10]
    if not rows:
        return "Nada caiu de preço hoje (ainda) 😴"
    out = ["📉 <b>Maiores quedas de hoje</b> (vs. o dia anterior)"]
    for i, (key, store, title, url, _img, prev, now_p, drop) in enumerate(rows, 1):
        out.append(f"{i}. <a href=\"{e(url)}\">{e((title or '')[:60])}</a>\n"
                   f"   {e(loja(store))}: {brl(prev)} → <b>{brl(now_p)}</b> (-{drop:.0%})")
    return "\n".join(out)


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
def process_commands(db: DB, now: datetime, ctx: dict | None = None) -> int:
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
            reply = handle(db, text, now, ctx)
            if reply:
                send(reply)
            n += 1
    db.commit()
    return n


def handle(db: DB, text: str, now: datetime, ctx: dict | None = None) -> str | None:
    """`ctx`: {"active": lojas ativas, "acfg": config de alerta} (vem do main)."""
    ctx = ctx or {}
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
    if cmd == "/usado":
        us = usados(db)
        m_del = re.match(r"^(?:apagar|remover|parar)\s+#?(\d+)$", arg.strip(), re.I)
        if m_del:
            n = int(m_del.group(1))
            if not any(u["id"] == n for u in us):
                return f"Não achei o usado #{n}. Manda /usado pra ver a lista."
            db.set_meta("usados", json.dumps([u for u in us if u["id"] != n], ensure_ascii=False))
            return f"🗑️ Parei de vigiar o usado #{n}."
        if not arg.strip():
            if not us:
                return ("🔁 Nenhum usado sendo vigiado. Ex.: /usado ps5 2500\n"
                        "<i>Quem procura é o usados.py no SEU PC, logado na sua conta (Maringá e região).</i>")
            return "🔁 <b>Usados que eu vigio (Facebook/OLX)</b>\n" + "\n".join(
                f"#{u['id']} \"{e(u['termos'])}\" até {brl(u['ate'])}" for u in us)
        m = re.match(r"^(.*?\S)\s+(?:r\$\s*)?([\d.,]+)$", arg, re.I)
        from .extract import parse_brl
        price = parse_brl(m.group(2)) if m else None
        if not m or not price:
            return "Manda assim: /usado ps5 2500  (o que procura e o preço máximo)"
        uid = max([u["id"] for u in us] + [0]) + 1
        us.append({"id": uid, "termos": normalize(m.group(1)), "ate": price})
        db.set_meta("usados", json.dumps(us, ensure_ascii=False))
        return (f"Anotado ✅ usado #{uid}: \"{e(normalize(m.group(1)))}\" até {brl(price)}.\n"
                "<i>Procuro no Facebook e na OLX de Maringá quando o usados.py estiver rodando no seu PC.</i>")
    if cmd == "/status":
        return status_text(db, now)
    if cmd == "/lista":
        ws = wishes(db)
        out = ["📝 <b>Seus desejos</b>"] + [f"#{i} \"{e(t)}\" até {brl(p)}" for i, t, p in ws] if ws else ["📝 Nenhum desejo ainda. Ex.: /desejo iphone 17 4000"]
        fs = follows(db)
        if fs:
            out.append("\n👁️ <b>Seguindo</b>")
            out += [f"#{i} {e((t or u)[:60])} ({e(loja(st))}{', ' + brl(lp) if lp else ', esperando a 1ª leitura'})"
                    for i, u, st, t, lp in fs]
        ign, mn = user_ignore(db), user_min(db)
        if ign:
            out.append("\n🙈 Ignorando: " + ", ".join(e(w) for w in ign))
        if mn:
            out.append(f"💸 Mínimo: {brl(mn)}")
        mx = user_max(db)
        if mx:
            out.append(f"💰 Máximo: {brl(mx)}")
        us = usados(db)
        if us:
            out.append("\n🔁 <b>Usados (Facebook/OLX)</b>")
            out += [f"#{u['id']} \"{e(u['termos'])}\" até {brl(u['ate'])}" for u in us]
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
        from .chart import send_price_chart
        send(price_lookup(db, arg))           # texto primeiro, gráfico logo depois
        send_price_chart(db, arg, now.date())
        return None
    if cmd == "/top":
        return top_text(db, now.date(), ctx.get("acfg", {}))
    if cmd == "/seguir":
        return add_follow(db, arg, ctx.get("active", set(REGISTRY)), now)
    if cmd == "/parar":
        if not arg.lstrip("#").isdigit():
            return "Manda assim: /parar 1  (o número tá no /lista)"
        cur = db.con.execute("delete from follows where id=?", (int(arg.lstrip("#")),))
        return "Parei de seguir 🫡" if cur.rowcount else "Não achei esse número. Confere no /lista"
    if cmd in ("/ignorar", "/liberar"):
        ign = user_ignore(db)
        w = normalize(arg)
        if not w:
            return ("🙈 Ignorando: " + ", ".join(e(x) for x in ign)) if ign else "Não tô ignorando nada. Ex.: /ignorar soundbar"
        if cmd == "/ignorar":
            if w not in ign:
                ign.append(w)
            msg = f"🙈 Beleza, nada com \"{e(w)}\" no título vai me fazer apitar."
        else:
            if w not in ign:
                return f"Eu nem tava ignorando \"{e(w)}\" 🤔"
            ign.remove(w)
            msg = f"✅ \"{e(w)}\" liberado de novo."
        db.set_meta("user_ignorar", json.dumps(ign, ensure_ascii=False))
        return msg
    if cmd == "/minimo":
        from .extract import parse_brl
        v = parse_brl(arg) if arg.strip() not in ("0", "0,00") else 0.0
        if v is None:
            return "Manda assim: /minimo 300  (ou /minimo 0 pra desligar)"
        db.set_meta("user_minimo", "" if v == 0 else str(v))
        return "💸 Mínimo desligado, alerto qualquer preço." if v == 0 else f"💸 Só alerto produto de {brl(v)} pra cima."
    if cmd == "/maximo":
        from .extract import parse_brl
        v = parse_brl(arg) if arg.strip() not in ("0", "0,00") else 0.0
        if v is None:
            return "Manda assim: /maximo 500  (ou /maximo 0 pra desligar)"
        db.set_meta("user_maximo", "" if v == 0 else str(v))
        return ("💰 Máximo desligado, alerto qualquer preço." if v == 0
                else f"💰 Só alerto produto até {brl(v)} (seus /desejo e /seguir continuam valendo).")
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
