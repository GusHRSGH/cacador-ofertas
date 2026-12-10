"""Ouvinte do PC: responde na hora, grava o estado, lê preço do painel."""
import json

from cacador import bot, ouvinte
from cacador.db import DB

CFG = {"alerta": {"excluir_se_comecar_com": ["capa"]}, "lojas": {"kabum": {"ativo": True}},
       "telegram": {"chat_id": 42}}


class FakePainel:
    def __init__(self, prods=None):
        self.prods = prods

    def produtos(self):
        return self.prods

    def hist(self, p):
        return []


PRODS = [
    {"key": "kabum:1", "loja": "kabum", "titulo": "Console PlayStation 5 Slim", "url": "https://k/1",
     "preco": 3899.0, "min": 3799.0, "queda24": 0.10, "shard": 1},
    {"key": "kabum:2", "loja": "kabum", "titulo": "Capa para controle PS5", "url": "https://k/2",
     "preco": 20.0, "min": 20.0, "queda24": 0.50, "shard": 1},
    {"key": "kabum:3", "loja": "kabum", "titulo": "Monitor LG 27", "url": "https://k/3",
     "preco": 999.0, "min": 950.0, "queda24": None, "shard": 2},
]


def test_preco_e_top_pelo_painel():
    p = FakePainel(PRODS)
    assert "menor R$ 3.799,00" in ouvinte.preco_painel(p, "playstation")
    top = ouvinte.top_painel(p, CFG["alerta"])
    assert "PlayStation" in top and "Capa" not in top and "-10%" in top
    assert "Pages" in ouvinte.preco_painel(FakePainel(None), "ps5")


def test_loop_responde_e_grava_estado(tmp_path, monkeypatch):
    state = tmp_path / "usuario.json"
    monkeypatch.setattr(ouvinte, "STATE", state)
    monkeypatch.setattr(ouvinte, "ROOT", tmp_path)
    (tmp_path / "config.yaml").write_text(json.dumps(CFG))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    updates = [{"update_id": 7, "message": {"chat": {"id": 42}, "text": "/desejo console ps5 4000"}},
               {"update_id": 8, "message": {"chat": {"id": 999}, "text": "/desejo hacker 1"}}]
    calls, sent = [], []

    def fake_api(method, data, timeout=25):
        calls.append((method, data.get("offset")))
        return {"ok": True, "result": updates if data.get("offset") is None else []}

    monkeypatch.setattr(ouvinte, "_api", fake_api)
    monkeypatch.setattr(ouvinte, "send", lambda t, **k: sent.append(t))
    assert ouvinte.main(["--uma-vez", "--sem-git"]) == 0
    assert len(sent) == 1 and "Anotado" in sent[0]               # o estranho (chat 999) foi ignorado
    st = json.loads(state.read_text())
    assert st["desejos"] == [{"id": 1, "termos": "console ps5", "ate": 4000.0}]
    assert ("getUpdates", 8) in calls and ("getUpdates", 9) in calls   # confirmou na hora


def test_plantao_usa_banco_real_e_para_no_horario(tmp_path, monkeypatch):
    import time
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from cacador.models import Offer
    monkeypatch.setattr(ouvinte, "STATE", tmp_path / "usuario.json")
    monkeypatch.setattr(ouvinte, "ROOT", tmp_path)
    (tmp_path / "config.yaml").write_text(json.dumps(CFG))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    dbp = tmp_path / "cacador.db"
    db = DB(dbp)
    now = datetime.now(ZoneInfo("America/Sao_Paulo"))
    db.record(Offer("kabum", "1", "Console PlayStation 5 Slim", 3900, "https://k/1"), now.date() - timedelta(days=1), now)
    db.close()
    sent, waits = [], []
    clock = [1000.0]
    monkeypatch.setattr(ouvinte.time, "time", lambda: clock[0])
    monkeypatch.setattr(ouvinte.time, "sleep", lambda s: None)

    def fake_api(method, data, timeout=25):
        if data.get("timeout"):
            waits.append((data["timeout"], timeout))
            clock[0] += 60
        res = [{"update_id": 1, "message": {"chat": {"id": 42}, "text": "/preco playstation"}}] if data.get("offset") is None else []
        return {"ok": True, "result": res}

    monkeypatch.setattr(ouvinte, "_api", fake_api)
    monkeypatch.setattr(ouvinte, "send", lambda t, **k: sent.append(t))
    monkeypatch.setattr(ouvinte.bot, "send", lambda t, **k: sent.append(t))
    monkeypatch.setattr("cacador.chart.send_price_chart", lambda *a: False)
    assert ouvinte.main(["--sem-git", "--plantao-ate", "1200", "--db", str(dbp)]) == 0
    assert any("R$ 3.900,00" in t for t in sent)            # /preco veio do banco de verdade
    assert waits and all(http > wait for wait, http in waits), waits
    assert clock[0] <= 1260                                   # parou no horário
