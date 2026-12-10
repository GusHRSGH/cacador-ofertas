"""Uso:
    python -m cacador                       # roda tudo e manda alertas
    python -m cacador --dry-run             # só imprime, não manda Telegram
    python -m cacador --store kabum --pages 1 --debug   # testa uma loja e salva o HTML em debug/
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from .db import DB
from .detect import detect
from .http import Blocked, Http, looks_blocked
from .notify import format_alert, send
from .stores import Store, build_stores

TZ = ZoneInfo("America/Sao_Paulo")


def collect(store: Store, http: Http, pages: int, debug_dir: Path | None) -> list:
    out = []
    for url in store.urls:
        for p in range(1, pages + 1):
            purl = store.page_url(url, p)
            if not purl:
                break
            resp = http.get(purl)
            html = resp.text
            if debug_dir:
                debug_dir.mkdir(parents=True, exist_ok=True)
                fname = f"{store.name}_{abs(hash(purl)) % 10**8}_p{p}.html"
                (debug_dir / fname).write_text(html, encoding="utf-8")
                print(f"  [debug] {purl} -> {resp.status_code}, {len(html)} bytes, salvo em {fname}")
            offers = store.parse(html, purl) if resp.status_code < 400 else []
            if not offers:
                if looks_blocked(resp.status_code, html):
                    raise Blocked(f"HTTP {resp.status_code} em {purl}")
                print(f"  [aviso] {store.name}: 0 produtos em {purl} (HTTP {resp.status_code}). Parser precisa de ajuste?")
                break
            print(f"  {store.name}: {len(offers)} produtos em {purl}")
            out.extend(offers)
    return out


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
    http = Http(timeout=ccfg.get("timeout", 25), pause=tuple(ccfg.get("pausa_segundos", [2.0, 5.0])))
    pages = args.pages or int(ccfg.get("paginas_por_url", 2))
    debug_dir = Path("debug") if args.debug else None

    alerts, report, total = [], {}, 0
    for store in build_stores(cfg, args.store):
        print(f"== {store.name}")
        try:
            offers = collect(store, http, pages, debug_dir)
        except Blocked as e:
            report[store.name] = f"BLOQUEADA ({e})"
            continue
        except Exception as e:  # uma loja quebrada não derruba as outras
            report[store.name] = f"ERRO {e!r}"
            continue
        seen = set()
        for o in offers:
            if o.key in seen:
                continue
            seen.add(o.key)
            a = detect(db, o, acfg, today, now)
            if a:
                alerts.append(a)
            db.record(o, today, now)
        report[store.name] = f"{len(seen)} produtos"
        total += len(seen)
        db.commit()

    alerts.sort(key=lambda a: (a.confidence != "alta", -a.drop))
    limit = int(acfg.get("max_alertas_por_execucao", 25))
    for a in alerts[:limit]:
        if args.dry_run:
            print("\n" + format_alert(a))
        elif send(format_alert(a)):
            db.mark_alert(a.offer.key, a.offer.price, now)
    if len(alerts) > limit and not args.dry_run:
        send(f"(+{len(alerts) - limit} alertas cortados nessa rodada)")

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
