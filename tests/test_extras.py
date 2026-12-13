"""/seguir, /top, /ignorar, /minimo, silêncio, agrupamento, backup e painel."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from cacador import bot
from cacador.db import DB
from cacador.models import Alert, Offer
from cacador.notify import format_digest, is_loud
from cacador.painel import export

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=TZ)
TODAY = NOW.date()


def mkdb():
    db = DB(":memory:")
    bot.ensure_schema(db)
    return db


def offer(price=1000.0, sku="1", store="kabum", title="Monitor LG 27 pol 144Hz 27GR75Q", **kw):
    return Offer(store=store, sku=sku, title=title, price=price,
                 url=f"https://www.kabum.com.br/produto/{sku}/monitor", **kw)


def test_som_so_pro_que_importa():
    o = offer()
    assert is_loud(Alert(o, 2000, .5, "x", "alta"))
    assert is_loud(Alert(o, 2000, .5, "x", "média"))
    assert not is_loud(Alert(o, 2000, .5, "x", "baixa"))
    assert not is_loud(Alert(o, 2000, .3, "x", "promo", kind="promo"))
    assert is_loud(Alert(o, 2000, .3, "x", "promo", kind="promo", priority=True))
    assert is_loud(Alert(o, 2000, .3, "x", "alta", kind="desejo"))


def test_digest_lista_todos():
    txt = format_digest([Alert(offer(sku=str(i)), 4000, .75, "x", "baixa") for i in range(3)])
    assert txt.count("• <a href") == 3 and "-75%" in txt


def test_ignorar_e_minimo_valem_no_config():
    db = mkdb()
    assert "soundbar" in bot.handle(db, "/ignorar Soundbar", NOW)
    assert "Ignorando: soundbar" in bot.handle(db, "/ignorar", NOW)
    bot.handle(db, "/minimo 300", NOW)
    cfg = bot.apply_prefs(db, {"excluir_palavras": ["usado"], "preco_minimo": 0})
    assert cfg["excluir_palavras"] == ["usado", "soundbar"] and cfg["preco_minimo"] == 300
    bot.handle(db, "/liberar soundbar", NOW)
    bot.handle(db, "/minimo 0", NOW)
    cfg = bot.apply_prefs(db, {"excluir_palavras": ["usado"], "preco_minimo": 0})
    assert cfg["excluir_palavras"] == ["usado"] and cfg["preco_minimo"] == 0


def test_seguir_link():
    db = mkdb()
    active = {"kabum", "americanas"}
    assert bot.store_for_url("https://site.fastshop.com.br/x") == "fastshop"
    assert bot.store_for_url("https://www.americanas.com.br/produto/123") == "americanas"
    assert "Seguindo (#1)" in bot.add_follow(db, "https://www.kabum.com.br/produto/1/monitor?utm=x", active, NOW)
    assert "Já tô seguindo" in bot.add_follow(db, "https://kabum.com.br/produto/1/monitor/", active, NOW)
    assert "bloqueia" in bot.add_follow(db, "https://www.pichau.com.br/x", active, NOW)
    assert "Não conheço" in bot.add_follow(db, "https://exemplo.com/x", active, NOW)
    fid, url, st, title, last = bot.follows(db)[0]
    a, notice = bot.check_follow(db, fid, url, st, title, last, offer(1000), NOW)
    assert a is None and "Comecei a seguir" in notice
    fid, url, st, title, last = bot.follows(db)[0]
    a, _ = bot.check_follow(db, fid, url, st, title, last, offer(990), NOW)   # qualquer queda
    assert a and a.kind == "seguido" and a.ref_price == 1000
    fid, url, st, title, last = bot.follows(db)[0]
    assert bot.check_follow(db, fid, url, st, title, last, offer(995), NOW) == (None, None)  # subiu: quieto
    assert "Parei" in bot.handle(db, "/parar 1", NOW)


def test_top_quedas():
    db = mkdb()
    y = TODAY - timedelta(days=1)
    db.record(offer(1000, sku="1"), y, NOW - timedelta(days=1))
    db.record(offer(700, sku="1"), TODAY, NOW)
    db.record(offer(500, sku="2", title="Capa para iPhone 17"), y, NOW - timedelta(days=1))
    db.record(offer(100, sku="2", title="Capa para iPhone 17"), TODAY, NOW)
    txt = bot.top_text(db, TODAY, {"excluir_se_comecar_com": ["capa"]})
    assert "-30%" in txt and "Capa" not in txt


def test_backup_e_restauracao(tmp_path):
    path = tmp_path / "estado" / "usuario.json"
    db = mkdb()
    bot.handle(db, "/desejo ps5 slim 2500", NOW)
    bot.handle(db, "/desejo rtx 4070 3000", NOW)
    bot.handle(db, "/remover 1", NOW)
    bot.add_follow(db, "https://www.kabum.com.br/produto/1/x", {"kabum"}, NOW)
    bot.handle(db, "/ignorar soundbar", NOW)
    bot.handle(db, "/pausar 2h", NOW)
    assert bot.save_state(db, path) and not bot.save_state(db, path)   # 2ª vez não muda nada
    st = json.loads(path.read_text())
    assert st["desejos"] == [{"id": 2, "termos": "rtx 4070", "ate": 3000.0}] and st["ignorar"] == ["soundbar"]

    novo = mkdb()                      # cache do Actions sumiu
    assert bot.sync_state(novo, path, NOW)
    assert bot.wishes(novo) == [(2, "rtx 4070", 3000.0)]          # mesmo número #2
    assert len(bot.follows(novo)) == 1 and bot.is_paused(novo, NOW)
    assert not bot.sync_state(novo, path, NOW)                     # já igual: nada muda


def test_sync_segue_o_arquivo_e_mantem_ultimo_preco(tmp_path):
    """O ouvinte do PC mudou o arquivo: a rodada do GitHub passa a valer o arquivo."""
    path = tmp_path / "usuario.json"
    db = mkdb()
    bot.add_follow(db, "https://www.kabum.com.br/produto/1/x", {"kabum"}, NOW)
    db.con.execute("update follows set last_price=999")
    bot.save_state(db, path)
    pc = mkdb()
    bot.sync_state(pc, path, NOW)
    bot.handle(pc, "/desejo iphone 17 4000", NOW)
    bot.handle(pc, "/minimo 300", NOW)
    bot.save_state(pc, path)
    assert bot.sync_state(db, path, NOW)
    assert bot.wishes(db)[0][1] == "iphone 17" and bot.user_min(db) == 300
    assert bot.follows(db)[0][4] == 999                             # último preço continua
    bot.handle(pc, "/remover 1", NOW)
    bot.handle(pc, "/parar 1", NOW)
    bot.save_state(pc, path)
    bot.sync_state(db, path, NOW)
    assert bot.wishes(db) == [] and bot.follows(db) == []


def test_migracao_banco_antigo(tmp_path):
    import sqlite3
    p = tmp_path / "velho.db"
    con = sqlite3.connect(p)
    con.executescript("""create table products(key text primary key, store text not null, sku text not null,
        title text, url text, gtin text, first_seen text, last_seen text, last_alert_price real, last_alert_ts text);""")
    con.close()
    db = DB(p)
    db.record(offer(image="https://img/x.jpg", seller="KaBuM!"), TODAY, NOW)
    assert db.con.execute("select image, seller from products").fetchone() == ("https://img/x.jpg", "KaBuM!")


def test_painel_exporta(tmp_path):
    db = mkdb()
    for i, p in enumerate((1200, 1100, 1150, 800)):
        d = TODAY - timedelta(days=3 - i)
        db.record(offer(p, image="https://img/x.jpg"), d, NOW - timedelta(days=3 - i))
    db.record(offer(50, sku="9", title="Capa para iPhone"), TODAY, NOW)
    a = Alert(offer(800), 1150, .3, "mediana", "alta")
    db.log_alert(a, NOW)
    db.set_meta("status_lojas", json.dumps({"kabum": {"msg": "2 produtos", "ok": True, "ts": NOW.isoformat()}}))
    n = export(db, tmp_path, {"alerta": {"excluir_se_comecar_com": ["capa"]}}, NOW)
    assert n == 1
    prod = json.loads((tmp_path / "dados" / "produtos.json").read_text())
    row = dict(zip(prod["cols"], prod["linhas"][0]))
    assert row["preco"] == 800 and row["mediana"] == 1150 and row["min"] == 800 and row["dias"] == 4
    hist = json.loads((tmp_path / "dados" / "hist" / f"{row['shard']:02d}.json").read_text())
    assert len(hist[row["key"]]) == 4
    resumo = json.loads((tmp_path / "dados" / "resumo.json").read_text())
    assert resumo["alertas"][0]["preco"] == 800 and resumo["quedas"][0]["queda"] > .3
    assert (tmp_path / "index.html").exists() and (tmp_path / "app.js").exists()


def test_sync_formato_antigo_sem_numero(tmp_path):
    path = tmp_path / "usuario.json"
    path.write_text(json.dumps({"desejos": [{"ate": 2500.0, "termos": "ps5"}, {"ate": 2500.0, "termos": "ps5"},
                                            {"ate": 2500.0, "termos": "console video game ps5"}],
                                "ignorar": [], "minimo": None, "seguindo": []}))
    db = mkdb()
    bot.sync_state(db, path, NOW)
    assert [w[0] for w in bot.wishes(db)] == [1, 2, 3]


def test_maximo_e_teto_da_promo(tmp_path):
    from datetime import date, timedelta
    from cacador.detect import detect
    db = mkdb()
    assert "até" in bot.handle(db, "/maximo 500", NOW)
    assert "Máximo" in bot.handle(db, "/lista", NOW)
    cfg = bot.apply_prefs(db, {"excluir_palavras": [], "desconto_minimo": 0.5, "promo_desconto": 0.15})
    assert cfg["preco_maximo"] == 500
    today = date(2026, 12, 10)
    y = today - timedelta(days=1)
    yt = datetime.combine(y, datetime.min.time())
    for sku, price in (("1", 400), ("2", 4000)):
        db.record(offer(price, sku=sku), y, yt)
    assert detect(db, offer(300, sku="1"), cfg, today, NOW) is not None       # R$ 300: dentro do teto
    assert detect(db, offer(1000, sku="2"), cfg, today, NOW) is None          # R$ 1.000 (até erro de 75%): acima
    # sem /maximo: promo acima do promo_preco_maximo não vem, erro vem
    bot.handle(db, "/maximo 0", NOW)
    cfg = bot.apply_prefs(db, {"excluir_palavras": [], "desconto_minimo": 0.5, "promo_desconto": 0.15,
                               "promo_preco_maximo": 1500, "min_dias_historico": 1})
    db.record(offer(2000, sku="3"), y, yt)
    assert detect(db, offer(1600, sku="3"), cfg, today, NOW) is None          # promo de R$ 1.600: fora
    assert detect(db, offer(500, sku="2"), cfg, today, NOW).kind == "erro"   # erro de R$ 500 (era 4.000): vem
    # Zoom não vira promo
    db.record(offer(400, sku="9", store="zoom"), y, yt)
    assert detect(db, offer(300, sku="9", store="zoom"), cfg, today, NOW) is None
