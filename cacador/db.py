"""Histórico de preços em SQLite.

Guarda só um resumo por produto por dia (menor preço e último preço), pra o
banco continuar pequeno mesmo rodando de hora em hora.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from .models import Offer

SCHEMA = """
create table if not exists products(
    key text primary key,
    store text not null,
    sku text not null,
    title text,
    url text,
    gtin text,
    first_seen text,
    last_seen text,
    last_alert_price real,
    last_alert_ts text
);
create table if not exists daily(
    key text not null,
    day text not null,
    price_min real not null,
    price_last real not null,
    list_price real,
    n integer not null default 1,
    primary key(key, day)
);
create index if not exists idx_products_gtin on products(gtin);
create table if not exists meta(k text primary key, v text);
"""


class DB:
    def __init__(self, path: str | Path = "data/cacador.db"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path))
        self.con.executescript(SCHEMA)

    # ---------- escrita ----------
    def record(self, o: Offer, day: date, now: datetime) -> None:
        ts = now.isoformat(timespec="seconds")
        self.con.execute(
            """insert into products(key, store, sku, title, url, gtin, first_seen, last_seen)
               values(?,?,?,?,?,?,?,?)
               on conflict(key) do update set
                 title=excluded.title, url=excluded.url,
                 gtin=coalesce(excluded.gtin, products.gtin),
                 last_seen=excluded.last_seen""",
            (o.key, o.store, o.sku, o.title, o.url, o.gtin, ts, ts),
        )
        self.con.execute(
            """insert into daily(key, day, price_min, price_last, list_price, n)
               values(?,?,?,?,?,1)
               on conflict(key, day) do update set
                 price_min=min(daily.price_min, excluded.price_min),
                 price_last=excluded.price_last,
                 list_price=coalesce(excluded.list_price, daily.list_price),
                 n=daily.n + 1""",
            (o.key, day.isoformat(), o.price, o.price, o.list_price),
        )

    def mark_alert(self, key: str, price: float, now: datetime) -> None:
        self.con.execute(
            "update products set last_alert_price=?, last_alert_ts=? where key=?",
            (price, now.isoformat(timespec="seconds"), key),
        )

    def prune(self, today: date, keep_days: int) -> None:
        cutoff = (today - timedelta(days=keep_days)).isoformat()
        self.con.execute("delete from daily where day < ?", (cutoff,))
        self.con.execute("delete from products where key not in (select distinct key from daily)")

    def commit(self) -> None:
        self.con.commit()

    def close(self) -> None:
        self.con.commit()
        self.con.close()

    # ---------- leitura ----------
    def history(self, key: str, today: date, window_days: int) -> list[float]:
        """Menor preço de cada dia ANTERIOR a hoje dentro da janela."""
        since = (today - timedelta(days=window_days)).isoformat()
        rows = self.con.execute(
            "select price_min from daily where key=? and day<? and day>=? order by day",
            (key, today.isoformat(), since),
        ).fetchall()
        return [r[0] for r in rows]

    def other_store_prices(self, gtin: str, store: str, today: date, days: int = 3) -> list[tuple[str, float]]:
        """Último preço do mesmo EAN em outras lojas (últimos dias)."""
        since = (today - timedelta(days=days)).isoformat()
        rows = self.con.execute(
            """select p.store, d.price_last, max(d.day)
               from products p join daily d on d.key = p.key
               where p.gtin=? and p.store != ? and d.day >= ?
               group by p.key""",
            (gtin, store, since),
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def price_stats(self, key: str, today: date, window_days: int) -> tuple[float | None, float | None, int]:
        """(menor, maior) antes de hoje e quantos dias o produto já foi visto."""
        since = (today - timedelta(days=window_days)).isoformat()
        lo, hi = self.con.execute(
            "select min(price_min), max(price_last) from daily where key=? and day<? and day>=?",
            (key, today.isoformat(), since),
        ).fetchone()
        n = self.con.execute("select count(*) from daily where key=?", (key,)).fetchone()[0]
        return lo, hi, n

    def last_alert(self, key: str) -> tuple[float | None, datetime | None]:
        row = self.con.execute(
            "select last_alert_price, last_alert_ts from products where key=?", (key,)
        ).fetchone()
        if not row or row[1] is None:
            return None, None
        return row[0], datetime.fromisoformat(row[1])

    def get_meta(self, k: str) -> str | None:
        row = self.con.execute("select v from meta where k=?", (k,)).fetchone()
        return row[0] if row else None

    def set_meta(self, k: str, v: str) -> None:
        self.con.execute(
            "insert into meta(k, v) values(?,?) on conflict(k) do update set v=excluded.v", (k, v)
        )
