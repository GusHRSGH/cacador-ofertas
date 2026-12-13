"""Uso:
    python -m cacador                       # roda tudo e manda alertas
    python -m cacador --dry-run             # só imprime, não manda Telegram
    python -m cacador --store kabum --pages 1 --debug   # testa uma loja e salva o HTML em debug/
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .db import DB
from .detect import detect, habito_de
from .extract import offers_from_json_ld
from .http import Blocked, Http, looks_blocked
from .recheck import recheck
from .variedade import diversify
from . import bot
from .match import MarketIndex, PriceIndex, SiblingIndex
from .models import Offer
from .notify import format_alert, format_digest, format_promo_digest, format_wish_digest, send_promo_digest, is_loud, normalize, send, send_alert
from .stores import REGISTRY, Store, build_stores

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


def follow_offer(url: str, store: str, by_url: dict, http_cfg: dict) -> Offer | None:
    """Preço atual de um produto seguido. Primeiro procura no que a rodada já
    coletou (mesmo link na listagem); se não achar, abre a página do produto."""
    o = by_url.get(bot.url_id(url))
    if o is not None:
        return o
    cls = REGISTRY[store]
    http = Http(timeout=http_cfg.get("timeout", 25), pause=tuple(http_cfg.get("pausa_segundos", [2.0, 5.0])))
    try:
        resp = http.get(url)
    except Exception as ex:
        print(f"  [seguir] {url}: {ex!r}")
        return None
    if resp.status_code >= 400 or looks_blocked(resp.status_code, resp.text):
        print(f"  [seguir] {url}: HTTP {resp.status_code} / bloqueio, tento na próxima")
        return None
    # a página do produto costuma ter JSON-LD do próprio produto (e às vezes de outros, relacionados)
    raws = offers_from_json_ld(store, resp.text, cls.base) or [o.__dict__ for o in cls([]).parse(resp.text, url)]
    want = bot.url_id(url)
    pick = next((r for r in raws if bot.url_id(r["url"]) == want), raws[0] if raws else None)
    if not pick:
        print(f"  [seguir] {url}: não achei o preço na página")
        return None
    o = Offer(**pick)
    o.url = url
    return o


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cacador")
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--db", default="data/cacador.db")
    ap.add_argument("--store", action="append", help="roda só essa loja (pode repetir)")
    ap.add_argument("--pages", type=int, help="sobrescreve paginas_por_url")
    ap.add_argument("--dry-run", action="store_true", help="não manda Telegram nem marca alertas")
    ap.add_argument("--debug", action="store_true", help="salva o HTML baixado em debug/")
    ap.add_argument("--painel", help="gera o painel (site estático) nessa pasta")
    ap.add_argument("--estado", default="estado/usuario.json", help="backup dos seus desejos/seguidos")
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
    state_path = Path(args.estado)
    if bot.sync_state(db, state_path, now):
        print(f"[estado] desejos/seguidos/config sincronizados de {state_path}")
    active = {n for n, sc in (cfg.get("lojas") or {}).items() if sc.get("ativo", True)}
    if not args.dry_run:
        if bot.sync_menu(db):
            print("[bot] menu de comandos atualizado no Telegram")
        n = bot.process_commands(db, now, {"active": active, "acfg": bot.apply_prefs(db, acfg)})
        if n:
            print(f"[bot] {n} comando(s) respondido(s)")
    acfg = bot.apply_prefs(db, acfg)   # /ignorar e /minimo por cima do config
    cards = bool((cfg.get("telegram") or {}).get("cards", True))   # alertas como imagem estilo post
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

    # Preço de mercado (Zoom) por título. Montado ANTES de gravar a rodada de
    # hoje, com os últimos 3 dias: suficiente e não depende da ordem das lojas.
    market = MarketIndex(db, today)
    prices = PriceIndex(db, today)
    print(f"[mercado] {len(market)} preços da Zoom pra comparar por título, {len(prices)} de todas as lojas pra trava")
    habitos = habito_de(o for _, offers, err in results if offers for o in offers)
    acfg = {**acfg, "_habito_de": habitos}
    print("[de] desconto que cada loja costuma mostrar (p99): "
          + ", ".join(f"{k} {v:.0%}" for k, v in sorted(habitos.items())))
    # irmãs (outra cor do mesmo produto, mesma loja) da rodada de agora
    siblings = SiblingIndex(o for _, offers, err in results if offers for o in offers)
    by_url = {}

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
            by_url[bot.url_id(o.url)] = o
            a = detect(db, o, acfg, today, now, market=market, prices=prices, siblings=siblings)
            if a is None and not paused:
                a = bot.match_wishes(db, o, today, now, acfg)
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

    # /seguir: qualquer queda vira alerta (fora da regra dos 50%)
    notices = []
    if not args.store:
        for fid, url, st, title, last in bot.follows(db):
            o = follow_offer(url, st, by_url, ccfg)
            fa, notice = bot.check_follow(db, fid, url, st, title, last, o, now)
            if fa:
                enrich(db, fa, today, acfg, prio_words)
                alerts.append(fa)
            if notice:
                notices.append(notice)
        db.commit()

    # prioridade, desejos e seguidos primeiro, depois confiança, depois maior queda.
    # Promo (não é erro) fica por último.
    rank = {"alta": 0, "conferir": 1, "média": 2, "baixa": 3, "promo": 4}
    alerts.sort(key=lambda a: (not a.priority, a.kind not in ("desejo", "seguido"),
                               rank.get(a.confidence, 5), -a.drop))
    # Reconfere a página do produto antes de mandar erro (alta/média/conferir)
    rcfg = acfg.get("reconferir", {}) or {}
    if rcfg.get("ativo", True) and not paused:
        alerts, dropped = recheck(Http(timeout=ccfg.get("timeout", 25), pause=pause), alerts, limit=int(rcfg.get("max_paginas", 12)),
                                  margem=float(rcfg.get("margem", 0.25)))
        if dropped:
            print(f"[reconferir] {len(dropped)} alerta(s) descartado(s): a página já não confirma")
    # variedade: nada de 8 memórias RAM seguidas (só corta promo/"de"; erro e desejo passam)
    vcfg = acfg.get("variedade", {}) or {}
    alerts, cortados = diversify(alerts, db, now, int(vcfg.get("por_rodada", 2)), int(vcfg.get("por_dia", 4)))
    if cortados:
        print(f"[variedade] {len(cortados)} promo(s) repetida(s) cortada(s)")
    limit = int(acfg.get("max_alertas_por_execucao", 25))
    # "baixa" sem prioridade vira UMA mensagem resumida (sem foto, sem som)
    digest = [a for a in alerts if a.confidence == "baixa" and not is_loud(a)]
    # desejo que bateu com 3+ produtos vira UMA mensagem por desejo (senão entope o chat)
    by_wish: dict[int, list] = {}
    for a in alerts:
        if a.kind == "desejo":
            by_wish.setdefault(a.wish_id, []).append(a)
    wish_groups = {w: g for w, g in by_wish.items() if len(g) >= 3}
    grouped = {id(a) for g in wish_groups.values() for a in g}
    # promoções (quedas reais) com 3+ na rodada viram UMA mensagem
    promos = [a for a in alerts if a.kind == "promo" and not a.priority and id(a) not in grouped]
    promos = promos if len(promos) >= 3 else []
    grouped |= {id(a) for a in promos}
    single = [a for a in alerts if a not in digest and id(a) not in grouped]
    sent = 0
    if paused and not args.dry_run:
        print(f"[bot] pausado: {len(alerts)} alerta(s) segurados (voltam na próxima rodada se ainda valerem)")
    else:
        for msg in notices:
            print("\n" + msg) if args.dry_run else send(msg, silent=True)
        terms = {wid: t for wid, t, _ in bot.wishes(db)}
        for wid, group in wish_groups.items():
            msg = format_wish_digest(terms.get(wid, "?"), wid, group)
            if args.dry_run:
                print("\n" + msg)
            elif send(msg):
                sent += 1
                for a in group:
                    db.mark_alert(a.offer.key, a.offer.price, now)
                    db.log_alert(a, now)
        for a in single[:limit]:
            if args.dry_run:
                print("\n" + format_alert(a))
            elif send_alert(a, cards):
                sent += 1
                db.mark_alert(a.offer.key, a.offer.price, now)
                db.log_alert(a, now)
        if len(single) > limit and not args.dry_run:
            send(f"(+{len(single) - limit} alertas cortados nessa rodada)", silent=True)
        if promos:
            if args.dry_run:
                print("\n" + format_promo_digest(promos))
            elif send_promo_digest(promos, cards):
                sent += 1
                for a in sorted(promos, key=lambda a: -a.drop)[:15]:  # o resto pode voltar na próxima
                    db.mark_alert(a.offer.key, a.offer.price, now)
                    db.log_alert(a, now)
        if digest:
            chunk = digest[:15]
            if args.dry_run:
                print("\n" + format_digest(chunk))
            elif send(format_digest(chunk), silent=True):
                sent += 1
                for a in chunk:
                    db.mark_alert(a.offer.key, a.offer.price, now)
                    db.log_alert(a, now)
        for msg in ended[:10]:
            if args.dry_run:
                print("\n" + msg)
            elif send(msg):
                sent += 1

    # robô cego: avisa no máximo 1x a cada 12h
    if total == 0 and not args.dry_run and not args.store:
        last = db.get_meta("last_blind_warning")
        if not last or now - datetime.fromisoformat(last) > timedelta(hours=12):
            send("⚠️ Caçador de ofertas não conseguiu ler nenhuma loja nessa rodada:\n"
                 + "\n".join(f"• {k}: {v}" for k, v in report.items()))
            db.set_meta("last_blind_warning", now.isoformat())

    # status das lojas pro painel (e pra você ver quando cada uma funcionou pela última vez)
    if not args.store:
        status = json.loads(db.get_meta("status_lojas") or "{}")
        for name, msg in report.items():
            ok = msg.endswith("produtos") and not msg.startswith("0 ")
            prev = status.get(name, {})
            status[name] = {"msg": msg, "ok": ok, "ts": now.isoformat(timespec="seconds"),
                            "ultimo_ok": now.isoformat(timespec="seconds") if ok else prev.get("ultimo_ok")}
        db.set_meta("status_lojas", json.dumps(status, ensure_ascii=False))

    if not args.store and not args.dry_run:
        bot.record_run(db, now, total, report, sent)
        b = bot.boletim(db, now, float((cfg.get("telegram") or {}).get("boletim_horas", 3)))
        if b and not paused:
            send(b, silent=True)
            print("[bot] boletim 'tô vivo' enviado")

    db.prune(today, int(ccfg.get("reter_dias", 45)))
    db.commit()
    if not args.dry_run and not args.store and bot.save_state(db, state_path):
        print(f"[estado] backup atualizado em {state_path}")
    if args.painel:
        from .painel import export
        n = export(db, Path(args.painel), cfg, now)
        print(f"[painel] {n} produtos exportados pra {args.painel}")
    db.close()

    print("\n== Resumo")
    for k, v in report.items():
        print(f"  {k}: {v}")
    print(f"  alertas: {len(alerts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
