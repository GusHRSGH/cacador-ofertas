"""Ouvinte: roda no SEU PC e responde os comandos do Telegram na hora.

    python -m cacador.ouvinte            (ou dois cliques no ouvir.bat)

Como funciona:
- Fica numa "pergunta longa" ao Telegram (getUpdates com timeout de 50s): se
  chega comando, responde em ~1 segundo.
- O que você configura (desejos, seguidos, /ignorar, /minimo, /pausar) é gravado
  em estado/usuario.json e enviado pro GitHub (git push). A caçada no GitHub lê
  esse arquivo no começo de toda rodada.
- /preco e /top leem os dados do painel (GitHub Pages), porque o histórico de
  preços mora no GitHub, não no seu PC.
- Com o PC desligado, o GitHub responde os comandos como antes (com atraso).

O token vem da variável TELEGRAM_BOT_TOKEN ou do arquivo .env na pasta do
projeto (linha TELEGRAM_BOT_TOKEN=...). O .env NÃO vai pro GitHub (.gitignore).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import yaml

from . import bot
from .db import DB
from .notify import _api, brl, e, loja, normalize, send, send_png

TZ = ZoneInfo("America/Sao_Paulo")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "estado" / "usuario.json"


def log(msg: str) -> None:
    print(f"[{datetime.now(TZ):%d/%m %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- config / token
def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k and not k.startswith("#") and not os.environ.get(k):
                os.environ[k] = v.strip().strip('"').strip("'")


# ---------------------------------------------------------------- git
def git(*args: str) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as ex:   # git não instalado, rede travada...
        return 1, repr(ex)
    return r.returncode, (r.stdout + r.stderr).strip()


def pull() -> None:
    code, out = git("pull", "--rebase", "--autostash", "-q")
    if code:
        log(f"git pull falhou (sigo com o que tenho): {out[:200]}")


def push_state() -> None:
    git("add", "estado/usuario.json")
    if git("diff", "--cached", "--quiet")[0] == 0:
        return
    git("commit", "-q", "-m", "estado: comando pelo Telegram (ouvinte no PC)")
    for _ in range(3):
        if git("push", "-q")[0] == 0:
            log("estado enviado pro GitHub ✅")
            return
        pull()
        time.sleep(3)
    log("⚠️ não consegui enviar o estado pro GitHub; tento de novo no próximo comando")


# ---------------------------------------------------------------- dados do painel
class Painel:
    """Lê os JSONs que o GitHub publica no Pages. Guarda 10 min em memória."""

    def __init__(self, url: str):
        self.url = url.rstrip("/") + "/"
        self._prod, self._ts = None, 0.0

    def produtos(self) -> list[dict] | None:
        if self._prod is None or time.time() - self._ts > 600:
            try:
                r = httpx.get(self.url + "dados/produtos.json", timeout=30, follow_redirects=True)
                r.raise_for_status()
                d = r.json()
                self._prod = [dict(zip(d["cols"], row)) for row in d["linhas"]]
                self._ts = time.time()
            except Exception as ex:
                log(f"painel indisponível: {ex!r}")
                return self._prod
        return self._prod

    def hist(self, p: dict) -> list:
        try:
            r = httpx.get(self.url + f"dados/hist/{p['shard']:02d}.json", timeout=30, follow_redirects=True)
            return r.json().get(p["key"], [])
        except Exception:
            return []


SEM_PAINEL = ("📡 Não consegui ler o painel, e é dele que eu tiro os preços quando tô rodando no PC.\n"
              "Se o Pages ainda não tá ligado: Settings > Pages > Source: GitHub Actions.")


def preco_painel(painel: Painel, query: str) -> str:
    terms = normalize(query).split()
    if not terms:
        return "Manda assim: /preco iphone 17"
    prods = painel.produtos()
    if prods is None:
        return SEM_PAINEL
    hits = [p for p in prods if all(t in normalize(p["titulo"]) for t in terms)]
    if not hits:
        return f"Nunca vi nada com \"{e(query)}\" 🤷"
    hits.sort(key=lambda p: p["min"])
    out = [f"🔎 Menores preços que já vi pra \"{e(query)}\" ({len(hits)} produtos):"]
    for p in hits[:5]:
        out.append(f"• <a href=\"{e(p['url'])}\">{e(p['titulo'][:70])}</a>\n"
                   f"   {e(loja(p['loja']))}: menor {brl(p['min'])} · hoje/último {brl(p['preco'])}")
    best = hits[0]
    pts = painel.hist(best)
    if len(pts) >= 2:
        from .chart import price_png
        try:
            send("\n".join(out))
            send_png(price_png([(date.fromisoformat(d), v) for d, v in pts], best["titulo"]),
                     f"📈 {e(best['titulo'][:120])} ({e(loja(best['loja']))})")
            return ""
        except Exception as ex:
            log(f"gráfico falhou: {ex!r}")
    return "\n".join(out)


def top_painel(painel: Painel, acfg: dict) -> str:
    from .detect import _excluded
    prods = painel.produtos()
    if prods is None:
        return SEM_PAINEL
    minimo = float(acfg.get("preco_minimo", 0))
    rows = [p for p in prods if (p.get("queda24") or 0) > 0 and p["preco"] >= minimo
            and not _excluded(p["titulo"], acfg.get("excluir_palavras", []), acfg.get("excluir_se_comecar_com", []))]
    rows.sort(key=lambda p: -p["queda24"])
    if not rows:
        return "Nada caiu de preço hoje (ainda) 😴"
    out = ["📉 <b>Maiores quedas</b> (vs. o dia anterior)"]
    for i, p in enumerate(rows[:10], 1):
        antes = p["preco"] / (1 - p["queda24"])
        out.append(f"{i}. <a href=\"{e(p['url'])}\">{e(p['titulo'][:60])}</a>\n"
                   f"   {e(loja(p['loja']))}: {brl(antes)} → <b>{brl(p['preco'])}</b> (-{p['queda24']:.0%})")
    return "\n".join(out)


# ---------------------------------------------------------------- loop
def responder(db: DB, text: str, cfg: dict, painel: Painel | None) -> str | None:
    """painel=None: modo plantão (no GitHub), com o banco de preços de verdade à mão."""
    now = datetime.now(TZ)
    acfg = bot.apply_prefs(db, cfg.get("alerta", {}))
    active = {n for n, sc in (cfg.get("lojas") or {}).items() if sc.get("ativo", True)}
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    if painel is None:
        return bot.handle(db, text, now, {"active": active, "acfg": acfg})
    if cmd == "/preco":
        return preco_painel(painel, arg.strip()) or None
    if cmd == "/top":
        return top_painel(painel, acfg)
    return bot.handle(db, text, now, {"active": active, "acfg": acfg})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cacador.ouvinte")
    ap.add_argument("--uma-vez", action="store_true", help="lê o que tiver e sai (pra testar)")
    ap.add_argument("--sem-git", action="store_true", help="não faz pull/push (teste)")
    ap.add_argument("--plantao-ate", type=float,
                    help="modo plantão (GitHub): escuta até esse horário (epoch) e sai; usa --db como banco")
    ap.add_argument("--db", help="banco a usar (padrão: data/ouvinte.db)")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # emoji no terminal do Windows
    except Exception:
        pass

    load_env()
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    tg = cfg.get("telegram") or {}
    if tg.get("chat_id") and not os.environ.get("TELEGRAM_CHAT_ID"):
        os.environ["TELEGRAM_CHAT_ID"] = str(tg["chat_id"])
    if not os.environ.get("TELEGRAM_BOT_TOKEN") or not os.environ.get("TELEGRAM_CHAT_ID"):
        print("Falta o token. Crie o arquivo .env na pasta do projeto com a linha:\n"
              "TELEGRAM_BOT_TOKEN=123456:ABC...")
        return 1
    chat = os.environ["TELEGRAM_CHAT_ID"]
    plantao = args.plantao_ate is not None
    painel = None if plantao else Painel(tg.get("painel_url") or "https://gushrsgh.github.io/cacador-ofertas/")

    db = DB(Path(args.db) if args.db else ROOT / "data" / "ouvinte.db")
    bot.ensure_schema(db)
    if plantao:
        mins = max(0, (args.plantao_ate - time.time()) / 60)
        log(f"🫡 Plantão no GitHub: escutando o Telegram por {mins:.0f} min")
    else:
        log("👂 Ouvinte ligado. Pode mandar comando no Telegram. (Ctrl+C pra parar)")
    offset = None
    while True:
        if plantao:
            left = args.plantao_ate - time.time()
            if left < 5:
                db.close()
                log("plantão encerrado, até a próxima rodada")
                return 0
            args.timeout = int(min(50, left - 3))
        try:
            offset = rodada(db, cfg, painel, chat, offset, args)
        except Exception as ex:   # nada derruba o ouvinte: loga, espera e continua
            log(f"erro inesperado, continuo em 10s: {ex!r}")
            time.sleep(10)
            continue
        if offset == "fim":
            return 0


def rodada(db: DB, cfg: dict, painel: Painel, chat: str, offset, args):
    """Uma volta do loop. Devolve o novo offset, ou "fim" no modo --uma-vez."""
    if not args.sem_git:
        pull()
    bot.sync_state(db, STATE, datetime.now(TZ))
    wait = 0 if args.uma_vez else getattr(args, "timeout", 50)
    r = _api("getUpdates", {"offset": offset, "timeout": wait, "allowed_updates": ["message"]},
             timeout=wait + 15)   # a conexão tem que esperar MAIS que a pergunta longa
    if r is None:   # sem internet, ou o GitHub perguntou ao mesmo tempo (409): espera e tenta de novo
        if args.uma_vez:
            return "fim"
        time.sleep(5)
        return offset
    for upd in r.get("result", []):
        offset = upd["update_id"] + 1
        _api("getUpdates", {"offset": offset, "timeout": 0})   # confirma JÁ, pro GitHub não responder de novo
        msg = upd.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue
        text = (msg.get("text") or "").strip()
        if not text.startswith("/"):
            continue
        log(f"comando: {text[:60]}")
        try:
            reply = responder(db, text, cfg, painel)
        except Exception as ex:
            log(f"erro respondendo {text!r}: {ex!r}")
            reply = "😵 Deu erro aqui no PC respondendo isso. Manda de novo? Se repetir, me mostra o que apareceu na janela do ouvinte."
        if reply:
            send(reply)
        db.commit()
        if bot.save_state(db, STATE) and not args.sem_git:
            push_state()
    return "fim" if args.uma_vez else offset


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("ouvinte desligado 👋")
