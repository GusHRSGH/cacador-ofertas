"""Gera o painel (site estático pro GitHub Pages) a partir do banco.

Saída em `out/`:
  index.html, app.js, style.css   (copiados de painel/)
  dados/produtos.json   um array por produto (formato compacto, ver COLS)
  dados/resumo.json     maiores quedas, alertas recentes, status das lojas
  dados/hist/NN.json    histórico de 30 dias, dividido em 32 pedaços pra
                        o navegador baixar só o pedaço do produto que você abriu
"""
from __future__ import annotations

import json
import shutil
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

from .db import DB
from .detect import _excluded
from .notify import STORE_NAMES

SHARDS = 32
COLS = ["key", "loja", "titulo", "url", "img", "preco", "mediana", "min", "max", "dias", "de", "vendedor",
        "queda24", "shard"]
TEMPLATE = Path(__file__).resolve().parent.parent / "painel"


def shard_of(key: str) -> int:
    return zlib.crc32(key.encode()) % SHARDS


def _dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def export(db: DB, out: Path, cfg: dict, now: datetime, window: int = 30, fresh_days: int = 2) -> int:
    today = now.date()
    acfg = cfg.get("alerta", {})
    since = (today - timedelta(days=window)).isoformat()
    fresh = (now - timedelta(days=fresh_days)).isoformat(timespec="seconds")

    hist: dict[str, list] = {}
    for key, day, pmin, plast, lp in db.con.execute(
            "select key, day, price_min, price_last, list_price from daily where day>=? order by day", (since,)):
        hist.setdefault(key, []).append((day, pmin, plast, lp))

    produtos, shards = [], [dict() for _ in range(SHARDS)]
    for key, store, title, url, img, seller, last_seen in db.con.execute(
            "select key, store, title, url, image, seller, last_seen from products where last_seen>=?", (fresh,)):
        h = hist.get(key)
        if not h or not title:
            continue
        # acessório/usado não aparece no painel também (mesmo filtro dos alertas)
        if _excluded(title, acfg.get("excluir_palavras", []), acfg.get("excluir_se_comecar_com", [])):
            continue
        price = h[-1][2]
        mins = [x[1] for x in h]
        prev = [x[1] for x in h if x[0] < h[-1][0]]
        q24 = None
        if len(h) >= 2 and h[-2][2]:
            q24 = round(1 - price / h[-2][2], 4)
        s = shard_of(key)
        produtos.append([key, store, title, url, img, price, round(median(prev), 2) if prev else None,
                         min(mins), max(x[2] for x in h), len(h), h[-1][3], seller, q24, s])
        shards[s][key] = [[d, m] for d, m, *_ in h]

    out.mkdir(parents=True, exist_ok=True)
    for f in ("index.html", "app.js", "style.css"):
        shutil.copy(TEMPLATE / f, out / f)
    _dump(out / "dados" / "produtos.json", {"cols": COLS, "linhas": produtos})
    for i, sh in enumerate(shards):
        _dump(out / "dados" / "hist" / f"{i:02d}.json", sh)

    alertas = [dict(zip(("ts", "key", "loja", "titulo", "url", "img", "preco", "ref", "queda", "confianca", "tipo",
                         "motivo"), r))
               for r in db.con.execute("select * from alerts_log order by ts desc limit 40")]
    quedas = [dict(zip(("key", "loja", "titulo", "url", "img", "antes", "agora", "queda"), r))
              for r in db.top_drops(today, 80)
              if not _excluded(r[2] or "", acfg.get("excluir_palavras", []), acfg.get("excluir_se_comecar_com", []))]
    _dump(out / "dados" / "resumo.json", {
        "gerado": now.isoformat(timespec="seconds"),
        "lojas_nomes": STORE_NAMES,
        "status": json.loads(db.get_meta("status_lojas") or "{}"),
        "quedas": quedas[:24],
        "alertas": alertas,
        "total": len(produtos),
    })
    return len(produtos)
