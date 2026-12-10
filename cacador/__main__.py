"""Uso:
    python -m cacador                       # roda tudo e manda alertas
    python -m cacador --dry-run             # só imprime, não manda Telegram
    python -m cacador --store kabum --pages 1 --debug   # testa uma loja e salva o HTML em debug/
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .db import DB
from .detect import detect
from .http import Blocked, Http, looks_blocked
from . import bot
from .notify import format_alert, normalize, send, send_alert
from .stores import Store, build_stores

TZ = ZoneInfo("America/Sao_Paulo")


class Meta:
    """Cópia em memória da tabela meta, segura pra usar de várias threads.

    O SQLite não gosta de ser usado por várias threads ao mesmo tempo, então as
    coletas (paralelas) leem/escrevem aqui e o main grava tudo no banco no fim.
    """

    def __init__(self, db: DB):
        self._d = dict(db.con.execute("select k, v from meta").fetchall())
        self._changed: set[str] = set()
        self._lock = threading.Lock()

    def get_meta(self, k):
        with self._lock:
            return self._d.get(k)

    def set_meta(self, k, v):
        with self._lock:
            self._d[k] = v
            self._changed.add(k)

    def flush(self, db: DB):
        for k in self._changed:
            db.set_meta(k, self._d[k])


def fetch_page(store: Store, http: Http, purl: str, debug_dir: Path | None, tag: str):
    resp = http.get(purl)
    html = resp.text
    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{store.name}_{abs(hash(purl)) % 10**8}_{tag}.html"
        (debug_dir / fname).write_text(html, encoding="utf-8")
        print(f"  [debug] {purl} -> {resp.status_code}, {len(html)} bytes, salvo em {fname}")
    offers = store.parse(html, purl) if resp.status_code < 400 else []
    return resp, html, offers


def collect(store: Store, http: Http, pages: int, debug_dir: Path | None,
            db=None, rotating: int = 0) -> list:
    """Páginas 1..pages de cada URL toda rodada ("quentes": os mais buscados).

    Se rotating > 0, lê também `rotating` páginas fundas em rodízio: cada rodada
    continua de onde a anterior parou, e assim o catálogo inteiro é varrido aos
    poucos sem estourar o tempo de uma rodada.
    """
    out = []
    for url in store.urls:
        for p in range(1, pages + 1):
            purl = store.page_url(url, p)
            if not purl:
                break
            resp, html, offers = fetch_page(store, http, purl, debug_dir, f"p{p}")
            if p == 1 and db is not None:
                tp = store.total_pages(html)
                if tp:
                    db.set_meta(f"paginas:{store.name}:{url}", str(tp))
            if not offers:
                if looks_blocked(resp.status_code, html):
                    if not out:
                        raise Blocked(f"HTTP {resp.status_code} em {purl}")
                    # já coletou algo: aproveita o que tem e para (sem insistir no site)
                    print(f"  [aviso] {store.name}: bloqueio em {purl} depois de {len(out)} produtos, parando a loja")
                    return out
                print(f"  [aviso] {store.name}: 0 produtos em {purl} (HTTP {resp.status_code}). Página vazia, tudo indisponível, ou parser precisa de ajuste?")
                break
            print(f"  {store.name}: {len(offers)} produtos em {purl}")
            out.extend(offers)

    if rotating <= 0 or db is None:
        return out
    deep = []
    for url in store.urls:
        total = int(db.get_meta(f"paginas:{store.name}:{url}") or 0)
        deep.extend((url, p) for p in range(pages + 1, total + 1))
    if not deep:
        return out
    cursor = int(db.get_meta(f"rotacao:{store.name}") or 0) % len(deep)
    batch = [deep[(cursor + i) % len(deep)] for i in range(min(rotating, len(deep)))]
    print(f"  {store.name}: rotação {cursor + 1}-{cursor + len(batch)} de {len(deep)} páginas fundas")
    for url, p in batch:
        purl = store.page_url(url, p)
        if not purl:
            continue
        resp, html, offers = fetch_page(store, http, purl, debug_dir, f"r{p}")
        if not offers:
            if looks_blocked(resp.status_code, html):
                print(f"  [aviso] {store.name}: bloqueio na rotação ({purl}), parando a rotação")
                break
            continue  # página que deixou de existir (catálogo encolheu): segue
        out.extend(offers)
    db.set_meta(f"rotacao:{store.name}", str((cursor + len(batch)) % len(deep)))
    return out


def enrich(db: DB, a, today, acfg: dict, prio_words: list[str]) -> None:
    """Junta o contexto que vai na mensagem: histórico, outras lojas, prioridade."""
    o = a.offer
    a.hist_min, a.hist_max, a.hist_days = db.price_stats(o.key, today, int(acfg.get("janela_dias", 30)))
    if o.gtin:
        a.others = db.other_store_prices(o.gtin, o.store, today)
    title = normalize(o.title)
    a.priority = any(w in title for w in prio_words)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cacador")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--db", default="data/cacador.db")
    ap.add_argument("--store", action="append", help="roda só essa loja (pode repetir)")
    ap.add_argument("--pages", type=int, help="sobrescreve paginas_por_url")
    ap.add_argument("--dry-run", action="store_true", help="não manda Telegram nem marca alertas")
    ap.add_argument("--debug", action="store_true", help="salva o HTML baixado em debug/")
    args = ap.parse_args(argv)

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    acfg, ccfg = cfg.get("alerta", {}), cfg.get("coleta", {})
    # chat id não é segredo: pode ficar no config. O token, nunca (só em secret/env).
    chat_cfg = (cfg.get("telegram") or {}).get("chat_id")
    if chat_cfg and not os.environ.get("TELEGRAM_CHAT_ID"):
        os.environ["TELEGRAM_CHAT_ID"] = str(chat_cfg)
    now = datetime.now(TZ)
    today = now.date()

    db = DB(args.db)
    bot.ensure_schema(db)
    if not args.dry_run:
        n = bot.process_commands(db, now)
        if n:
            print(f"[bot] {n} comando(s) respondido(s)")
    paused = bot.is_paused(db, now)
    prio_words = [normalize(w) for w in (cfg.get("prioridade") or [])]
    pages = args.pages or int(ccfg.get("paginas_por_url", 2))
    # --pages é pra teste: desliga a rotação
    rotating = 0 if args.pages else int(ccfg.get("paginas_rotativas_por_rodada", 0))
    debug_dir = Path("debug") if args.debug else None

    alerts, ended, report, total = [], [], {}, 0
    stores = build_stores(cfg, args.store)
    pause = tuple(ccfg.get("pausa_segundos", [2.0, 5.0]))
    meta = Meta(db)

    # Uma thread por loja: a pausa entre requisições continua valendo DENTRO de
    # cada site (é ela que evita sobrecarregar a loja), mas as lojas rodam ao
    # mesmo tempo. Tempo total ~= o da loja mais lenta, não a soma de todas.
    def run(store):
        http = Http(timeout=ccfg.get("timeout", 25), pause=pause)
        try:
            return store, collect(store, http, pages, debug_dir, meta, rotating), None
        except Exception as e:  # Blocked ou erro: uma loja quebrada não derruba as outras
            return store, None, e

    with ThreadPoolExecutor(max_workers=max(1, len(stores))) as pool:
        results = list(pool.map(run, stores))
    meta.flush(db)

    for store, offers, err in results:
        if isinstance(err, Blocked):
            report[store.name] = f"BLOQUEADA ({err})"
            continue
        if err is not None:
            report[store.name] = f"ERRO {err!r}"
            continue
        seen = set()
        for o in offers:
            if o.key in seen:
                continue
            seen.add(o.key)
            a = detect(db, o, acfg, today, now)
            if a is None and not paused:
                a = bot.match_wishes(db, o, today, now)
            if a:
                enrich(db, a, today, acfg, prio_words)
                alerts.append(a)
            else:
                end = bot.check_ended(db, o, now)
                if end:
                    ended.append(end)
            db.record(o, today, now)
        report[store.name] = f"{len(seen)} produtos"
        total += len(seen)
    db.commit()

    # prioridade primeiro, depois desejos, depois confiança alta, depois maior queda
    alerts.sort(key=lambda a: (not a.priority, a.kind != "desejo", a.confidence != "alta", -a.drop))
    limit = int(acfg.get("max_alertas_por_execucao", 25))
    if paused and not args.dry_run:
        print(f"[bot] pausado: {len(alerts)} alerta(s) segurados (voltam na próxima rodada se ainda valerem)")
    else:
        for a in alerts[:limit]:
            if args.dry_run:
                print("\n" + format_alert(a))
            elif send_alert(a):
                db.mark_alert(a.offer.key, a.offer.price, now)
        if len(alerts) > limit and not args.dry_run:
            send(f"(+{len(alerts) - limit} alertas cortados nessa rodada)")
        for msg in ended[:10]:
            print("\n" + msg) if args.dry_run else send(msg)

    # robô cego: avisa no máximo 1x a cada 12h
    if total == 0 and not args.dry_run and not args.store:
        last = db.get_meta("last_blind_warning")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=12):
            send("⚠️ Caçador de ofertas não conseguiu ler nenhuma loja nessa rodada:\n"
                 + "\n".join(f"• {k}: {v}" for k, v in report.items()))
            db.set_meta("last_blind_warning", now.isoformat())

    db.prune(today, int(ccfg.get("reter_dias", 45)))
    db.close()

    print("\n== Resumo")
    for k, v in report.items():
        print(f"  {k}: {v}")
    print(f"  alertas: {len(alerts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
