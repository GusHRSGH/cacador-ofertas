"""Usados em Maringá/Sarandi: Facebook Marketplace e OLX, pelo SEU navegador, no SEU PC.

    python -m cacador.usados --login     (1ª vez: abre o navegador pra você entrar nas contas)
    python -m cacador.usados             (fica rodando; ou dois cliques no usados.bat)

Por que no PC e não no GitHub: Facebook e OLX só mostram os anúncios pra quem
está logado / parece gente. Aqui o robô usa um perfil de Chrome SÓ DELE (pasta
data/navegador), onde você entrou nas suas contas uma vez, e olha as buscas
devagar, como você olharia.

Regras (iguais às do resto do projeto):
  * NADA de resolver captcha, rodar proxy ou disfarçar o robô. Se aparecer
    login, checagem de segurança ou captcha, aquele site PARA e você recebe um
    aviso no Telegram pra resolver na mão (python -m cacador.usados --login).
  * Devagar: uma busca por vez, 20 a 45 s entre buscas, rodada a cada ~30 min.
  * Risco: é a sua conta. Automatizar o Facebook vai contra os termos deles e
    eles podem bloquear a conta. Volume baixo reduz, não zera esse risco.

O que vigiar vem do Telegram: /usado ps5 2500 (lista em estado/usuario.json,
sincronizado pelo git, igual aos desejos).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import yaml

from .bot import expand
from .extract import parse_brl
from .notify import brl, e, normalize, send

TZ = ZoneInfo("America/Sao_Paulo")
ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "estado" / "usuario.json"

DEFAULTS = {
    "ativo": True,
    "intervalo_minutos": 30,
    "pausa_entre_buscas": [20, 45],
    # Facebook: a cidade é a que você escolher no próprio Marketplace (no --login,
    # clique em "Localização" e ponha Maringá, raio 10 km, que pega Sarandi).
    "facebook": True,
    # OLX: região de Maringá (inclui Sarandi). sf=1 = mais recentes primeiro.
    "olx": True,
    "olx_url": "https://www.olx.com.br/estado-pr/regiao-de-maringa?q={q}&sf=1",
    "facebook_url": "https://www.facebook.com/marketplace/search?query={q}&sortBy=creation_time_descend&exact=false",
    # preço abaixo dessa fração do teto é ignorado (anúncio de "R$ 1", "troco", isca)
    "piso_fracao": 0.15,
    # palavra no título que descarta (vale menos se estiver na sua busca)
    "excluir": ["troco", "troca", "compro", "procuro", "defeito", "peças", "pecas", "conserto",
                "capa", "case", "pelicula", "película", "caixa vazia", "somente caixa", "aluguel", "alugo"],
    "headless": False,   # janela de verdade (minimizada); navegador "fantasma" é o que eles mais barram
}

BLOQUEIO = re.compile(r"/login|/checkpoint|captcha|recaptcha|two_step|/confirmemail|security check|"
                      r"verifique se você é humano|confirme que você é humano|just a moment", re.I)


def log(msg: str) -> None:
    print(f"[{datetime.now(TZ):%d/%m %H:%M:%S}] {msg}", flush=True)


# ---------------------------------------------------------------- dados
def item_id(site: str, url: str) -> str | None:
    if site == "facebook":
        m = re.search(r"/marketplace/item/(\d+)", url)
    else:
        m = re.search(r"-(\d{7,})(?:[/?#]|$)", url)
    return f"{site}:{m.group(1)}" if m else None


def parse_card(site: str, url: str, text: str) -> dict | None:
    """Texto visível de um card de anúncio -> {id, url, titulo, preco, local}."""
    iid = item_id(site, url)
    if not iid:
        return None
    lines = []
    for ln in (text or "").splitlines():
        # "R$ 150 Capa pra controle" numa linha só: separa preço e resto
        m = re.match(r"^\s*((?:R\$\s*[\d.]+(?:,\d{2})?\s*)+)([^\d\s.,].*)$", ln)
        lines += [m.group(1), m.group(2)] if m else [ln]
    lines = [ln.strip() for ln in lines if ln.strip()]
    price, title, local = None, None, None
    for ln in lines:
        if price is None and re.search(r"R\$\s*\d", ln):
            # Facebook às vezes mostra "R$ 1.800R$ 2.000" (preço novo + antigo riscado): pega o 1º
            price = parse_brl(re.search(r"R\$\s*[\d.]+(?:,\d{2})?", ln).group(0))
            continue
        if re.fullmatch(r"(gr[aá]tis|free)", ln, re.I):
            price = 0.0
            continue
        if title is None and not re.search(r"R\$", ln) and len(ln) >= 3:
            title = ln
        elif title is not None and local is None and not re.search(r"R\$", ln):
            local = ln
    if not title or price is None:
        return None
    if url.startswith("/"):
        url = ("https://www.facebook.com" if site == "facebook" else "https://www.olx.com.br") + url
    url = url.split("?")[0] if site == "facebook" else url
    return {"id": iid, "url": url, "titulo": title, "preco": price, "local": local or ""}


def bate(busca: dict, ad: dict, cfg: dict) -> bool:
    termos = normalize(busca["termos"])
    title = expand(normalize(ad["titulo"]))
    if not all(t in title for t in termos.split()):
        return False
    if not (busca["ate"] * float(cfg["piso_fracao"]) <= ad["preco"] <= busca["ate"]):
        return False
    bad = [w for w in cfg["excluir"] if normalize(w) not in termos]
    return not any(re.search(rf"\b{re.escape(normalize(w))}\b", normalize(ad["titulo"])) for w in bad)


class Vistos:
    """Anúncio já avisado não volta (a não ser que baixe 5%+)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(path)
        self.con.execute("create table if not exists vistos(id text primary key, preco real, ts text)")
        self.con.execute("create table if not exists meta(k text primary key, v text)")

    def novo(self, ad: dict) -> bool:
        r = self.con.execute("select preco from vistos where id=?", (ad["id"],)).fetchone()
        return r is None or ad["preco"] < r[0] * 0.95

    def marca(self, ad: dict) -> None:
        self.con.execute("insert or replace into vistos values(?,?,?)",
                         (ad["id"], ad["preco"], datetime.now(TZ).isoformat(timespec="seconds")))
        self.con.commit()

    def get(self, k: str) -> str | None:
        r = self.con.execute("select v from meta where k=?", (k,)).fetchone()
        return r[0] if r else None

    def set(self, k: str, v: str) -> None:
        self.con.execute("insert or replace into meta values(?,?)", (k, v))
        self.con.commit()


def formatar(busca: dict, ad: dict, site: str) -> str:
    nome = "Facebook Marketplace" if site == "facebook" else "OLX"
    lines = [f"🔁 <b>USADO</b> no {nome}" + (f" · {e(ad['local'])}" if ad["local"] else ""),
             "", f"<b>{e(ad['titulo'][:150])}</b>", "",
             f"💰 <b>{brl(ad['preco'])}</b>  (seu teto: {brl(busca['ate'])})",
             f"🔎 Busca #{busca['id']}: \"{e(busca['termos'])}\"",
             "", f"<a href=\"{e(ad['url'])}\">Abrir anúncio</a>",
             "<i>Usado: combine retirada em mão, teste na hora e nunca pague adiantado. "
             "Preço bom demais costuma ser golpe.</i>"]
    return "\n".join(lines)


# ---------------------------------------------------------------- navegador
JS_CARDS = {
    # todo link de anúncio + o texto visível do card em volta dele
    "facebook": """() => [...document.querySelectorAll('a[href*="/marketplace/item/"]')]
        .map(a => ({url: a.getAttribute('href'), text: a.innerText}))""",
    "olx": """() => [...document.querySelectorAll('a[href]')]
        .filter(a => /olx\\.com\\.br\\/.+-\\d{7,}/.test(a.href))
        .map(a => {
            let el = a; for (let i = 0; i < 6 && el.parentElement && !/R\\$/.test(el.innerText); i++) el = el.parentElement;
            const t = a.getAttribute('title') || (a.querySelector('h2,h3') || {}).innerText || '';
            return {url: a.href, text: (t ? t + '\\n' : '') + el.innerText};
        })""",
}


def abrir_navegador(pw, headless: bool):
    perfil = ROOT / "data" / "navegador"
    perfil.mkdir(parents=True, exist_ok=True)
    kw = dict(user_data_dir=str(perfil), headless=headless, locale="pt-BR",
              timezone_id="America/Sao_Paulo", viewport={"width": 1280, "height": 900},
              args=["--start-minimized"] if not headless else [])
    try:   # o Chrome instalado no PC (não precisa baixar nada)
        return pw.chromium.launch_persistent_context(channel="chrome", **kw)
    except Exception:  # noqa: BLE001 - sem Chrome: tenta o Edge, que todo Windows tem
        return pw.chromium.launch_persistent_context(channel="msedge", **kw)


def buscar(page, site: str, url: str) -> tuple[list[dict], str | None]:
    """Abre a busca e lê os cards. Devolve (anúncios, motivo_do_bloqueio)."""
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(random.randint(4000, 7000))
    if BLOQUEIO.search(page.url) or BLOQUEIO.search((page.title() or "")):
        return [], f"pediu login/verificação ({page.url[:80]})"
    page.mouse.wheel(0, random.randint(1500, 2500))      # carrega mais uns cards, como você faria
    page.wait_for_timeout(random.randint(2500, 4000))
    raw = page.evaluate(JS_CARDS[site])
    if not raw and BLOQUEIO.search(page.content()[:200000]):
        return [], "captcha/verificação na página"
    ads, seen = [], set()
    for r in raw:
        ad = parse_card(site, r.get("url") or "", r.get("text") or "")
        if ad and ad["id"] not in seen:
            seen.add(ad["id"])
            ads.append(ad)
    return ads, None


# ---------------------------------------------------------------- rodada
def ler_buscas() -> list[dict]:
    try:
        return json.loads(STATE.read_text(encoding="utf-8")).get("usados") or []
    except (OSError, ValueError):
        return []


def rodada(ctx, cfg: dict, vistos: Vistos) -> int:
    from .ouvinte import git
    git("pull", "-q", "--rebase", "--autostash")   # pega os /usado novos
    buscas = ler_buscas()
    if not buscas:
        log("nenhum /usado cadastrado; nada a fazer")
        return 0
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    enviados = 0
    for site in ("facebook", "olx"):
        if not cfg.get(site):
            continue
        parado = vistos.get(f"parado:{site}")
        if parado and datetime.fromisoformat(parado) > datetime.now(TZ):
            log(f"{site}: parado até {parado[11:16]} (pediu verificação)")
            continue
        for b in buscas:
            url = cfg[f"{site}_url"].format(q=quote_plus(b["termos"]))
            try:
                ads, bloq = buscar(page, site, url)
            except Exception as ex:  # noqa: BLE001 - site lento/fora do ar: tenta na próxima rodada
                log(f"{site} \"{b['termos']}\": erro {ex!r}")
                continue
            if bloq:
                ate = datetime.now(TZ) + timedelta(hours=6)
                vistos.set(f"parado:{site}", ate.isoformat(timespec="seconds"))
                nome = "Facebook" if site == "facebook" else "OLX"
                log(f"{site}: {bloq}. Parando 6h.")
                send(f"⚠️ O {nome} {e(bloq)}.\nNão vou tentar contornar: parei o {nome} por 6h.\n"
                     f"Pra voltar: no PC, rode <code>python -m cacador.usados --login</code>, resolva lá na janela e feche.",
                     silent=True)
                break
            novos = [a for a in ads if bate(b, a, cfg) and vistos.novo(a)]
            log(f"{site} \"{b['termos']}\": {len(ads)} anúncios lidos, {len(novos)} novos que batem")
            for a in sorted(novos, key=lambda a: a["preco"])[:5]:
                if send(formatar(b, a, site)):
                    vistos.marca(a)
                    enviados += 1
            time.sleep(random.uniform(*cfg["pausa_entre_buscas"]))
    return enviados


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Usados no Facebook Marketplace e OLX (Maringá), pelo seu navegador.")
    ap.add_argument("--login", action="store_true", help="abre o navegador pra você entrar nas contas e escolher Maringá")
    ap.add_argument("--uma", action="store_true", help="faz uma rodada só e sai")
    args = ap.parse_args(argv)

    from .ouvinte import load_env
    load_env()
    raw = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8")) or {}
    cfg = {**DEFAULTS, **(raw.get("usados") or {})}
    tg = raw.get("telegram") or {}
    if tg.get("chat_id") and not os.environ.get("TELEGRAM_CHAT_ID"):
        os.environ["TELEGRAM_CHAT_ID"] = str(tg["chat_id"])
    if not cfg.get("ativo"):
        log("usados desligado no config.yaml (usados.ativo: false)")
        return 0
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Falta o Playwright. Rode:  pip install playwright")
        return 1

    with sync_playwright() as pw:
        if args.login:
            ctx = abrir_navegador(pw, headless=False)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto("https://www.facebook.com/marketplace/")
            ctx.new_page().goto("https://www.olx.com.br/")
            print("\nNa janela que abriu:\n"
                  "  1. Entre no Facebook e, no Marketplace, clique em Localização: Maringá, raio 10 km.\n"
                  "  2. Na outra aba, entre na OLX (se ela pedir).\n"
                  "  3. Feche o navegador quando terminar. O login fica salvo em data/navegador.\n")
            try:
                while ctx.pages:
                    time.sleep(1)
            except Exception:  # noqa: BLE001 - janela fechada
                pass
            Vistos(ROOT / "data" / "usados.db").set("parado:facebook", "")
            Vistos(ROOT / "data" / "usados.db").set("parado:olx", "")
            print("Login salvo. Agora rode: python -m cacador.usados")
            return 0

        vistos = Vistos(ROOT / "data" / "usados.db")
        log("vigiando usados (Ctrl+C pra parar)")
        while True:
            ctx = abrir_navegador(pw, headless=bool(cfg["headless"]))
            try:
                n = rodada(ctx, cfg, vistos)
                log(f"rodada ok: {n} aviso(s)")
            except Exception as ex:  # noqa: BLE001 - nunca cai; tenta de novo na próxima
                log(f"rodada falhou: {ex!r}")
            finally:
                ctx.close()   # fecha entre rodadas: não fica janela aberta o tempo todo
            if args.uma:
                return 0
            espera = float(cfg["intervalo_minutos"]) * 60 * random.uniform(0.85, 1.15)
            log(f"próxima rodada em {espera / 60:.0f} min")
            time.sleep(espera)


if __name__ == "__main__":
    sys.exit(main())
