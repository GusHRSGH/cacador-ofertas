"""Comandos do bot, lista de desejos, pausa, "acabou" e formato da mensagem."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from cacador import bot
from cacador.db import DB
from cacador.models import Alert, Offer
from cacador.notify import format_alert, format_end

TZ = ZoneInfo("America/Sao_Paulo")
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=TZ)
TODAY = NOW.date()


def mkdb():
    db = DB(":memory:")
    bot.ensure_schema(db)
    return db


def offer(title="Placa de Vídeo RTX 4070 Super 12GB", price=2999.0, store="kabum", sku="1", **kw):
    return Offer(store=store, sku=sku, title=title, price=price, url="https://x/p", **kw)


def test_desejo_lista_remover():
    db = mkdb()
    assert "Anotado" in bot.handle(db, "/desejo RTX 4070 3.000", NOW)
    assert "Anotado" in bot.handle(db, "/desejo ps5 slim R$ 2500", NOW)
    lista = bot.handle(db, "/lista", NOW)
    assert '#1 "rtx 4070" até R$ 3.000,00' in lista and '#2 "ps5 slim"' in lista
    assert "Removido" in bot.handle(db, "/remover 1", NOW)
    assert "#1" not in bot.handle(db, "/lista", NOW)
    assert "Manda assim" in bot.handle(db, "/desejo sem preco", NOW)


def test_wish_matches_ignoring_accents_and_dedupes():
    db = mkdb()
    bot.handle(db, "/desejo placa de video 4070 3000", NOW)
    a = bot.match_wishes(db, offer(), TODAY, NOW)
    assert a and a.kind == "desejo" and "ACHEI SEU DESEJO" in format_alert(a)
    assert bot.match_wishes(db, offer(), TODAY, NOW + timedelta(hours=1)) is None       # já avisou
    assert bot.match_wishes(db, offer(price=2500), TODAY, NOW + timedelta(hours=1))     # caiu mais: avisa
    assert bot.match_wishes(db, offer(price=3500, sku="2"), TODAY, NOW) is None          # acima do teto


def test_pausar_e_voltar():
    db = mkdb()
    bot.handle(db, "/pausar 2h", NOW)
    assert bot.is_paused(db, NOW + timedelta(hours=1))
    assert not bot.is_paused(db, NOW + timedelta(hours=3))
    bot.handle(db, "/voltar", NOW)
    assert not bot.is_paused(db, NOW)
    assert bot.parse_duration("30m") == timedelta(minutes=30) and bot.parse_duration("2d") == timedelta(days=2)


def test_preco_lookup():
    db = mkdb()
    for i, p in enumerate((3500, 3100, 3300)):
        d = TODAY - timedelta(days=3 - i)
        db.record(offer(price=p), d, datetime.combine(d, datetime.min.time(), TZ))
    txt = bot.price_lookup(db, "rtx 4070")
    assert "menor R$ 3.100,00" in txt and "último R$ 3.300,00" in txt
    assert "Nunca vi" in bot.price_lookup(db, "geladeira")
    from cacador.chart import best_hit
    assert best_hit(db, "rtx 4070")[3] == 3100


def test_unknown_command_shows_help():
    assert "/desejo" in bot.handle(mkdb(), "/start", NOW)


def test_ended_notice_once():
    db = mkdb()
    o = offer(price=999)
    db.record(o, TODAY, NOW)
    db.mark_alert(o.key, 999, NOW)
    assert bot.check_ended(db, offer(price=1050), NOW + timedelta(hours=1)) is None      # subiu pouco
    msg = bot.check_ended(db, offer(price=2999), NOW + timedelta(hours=2))
    assert "Acabou" in msg and "R$ 2.999,00" in msg and "R$ 999,00" in msg
    assert bot.check_ended(db, offer(price=2999), NOW + timedelta(hours=3)) is None      # só 1 vez


def test_format_alert_zoeira_with_context():
    o = offer(price=1299.9, seller="KaBuM!", image="https://img/x.jpg")
    a = Alert(o, 4099.0, 1 - 1299.9 / 4099, "mediana de 14 dias nessa loja", "alta",
              hist_min=3899.0, hist_max=4299.0, hist_days=14, others=[("zoom", 3999.0)], priority=True)
    t = format_alert(a)
    for s in ("CORRE QUE A KABUM DORMIU", "PRIORIDADE", "R$ 1.299,90", "-68%", "economiza R$ 2.799,10",
              "menor R$ 3.899,00", "de olho há 14 dias", "Vendido por: KaBuM!", "Zoom R$ 3.999,00", "confiança: ALTA"):
        assert s in t, s
    assert len(t) <= 1024   # cabe na legenda da foto


def test_format_end():
    assert "Acabou" in format_end("RTX", "kabum", 999, 2999)


def test_menu_bate_com_handle():
    """Todo comando do menu do Telegram precisa ter resposta própria (não cair na ajuda)."""
    db = mkdb()
    for cmd, _ in bot.MENU:
        if cmd == "ajuda":
            continue
        r = bot.handle(db, f"/{cmd}", NOW)
        assert r is None or not r.startswith("🤖"), cmd


def test_desejo_ignora_acessorio_e_mostra_teto():
    db = mkdb()
    bot.handle(db, "/desejo iphone 17 6000", NOW)
    acfg = {"excluir_se_comecar_com": ["capa"], "excluir_palavras": ["usado"]}
    assert bot.match_wishes(db, offer("Capa para iPhone 17", 50, sku="c"), TODAY, NOW, acfg) is None
    a = bot.match_wishes(db, offer("Apple iPhone 17 256GB", 5000, sku="i"), TODAY, NOW, acfg)
    assert a and a.wish_id == 1
    txt = format_alert(a)
    assert "seu teto: R$ 6.000,00" in txt and "normal" not in txt and "📉" not in txt
    bot.handle(db, "/desejo capa iphone 17 100", NOW)      # pediu capa: aí pode
    assert bot.match_wishes(db, offer("Capa para iPhone 17", 50, sku="c2"), TODAY, NOW, acfg)


def test_resumo_de_desejo():
    from cacador.notify import format_wish_digest
    alerts = [Alert(offer(f"Jogo {i} PS5", 100 + i, sku=str(i)), 2500, .9, "x", "alta", kind="desejo", wish_id=1)
              for i in range(14)]
    txt = format_wish_digest("ps5", 1, alerts)
    assert "bateu com 14 produtos" in txt and txt.count("• <a") == 10 and "mais 4" in txt
    assert txt.index("Jogo 0 PS5") < txt.index("Jogo 9 PS5")


def test_desejo_entende_apelido():
    db = mkdb()
    bot.handle(db, "/desejo console ps5 5000", NOW)
    assert bot.match_wishes(db, offer("Console PlayStation 5 Slim Digital 825GB", 4500, sku="p"), TODAY, NOW)
    bot.handle(db, "/desejo playstation 5 5000", NOW)
    assert bot.match_wishes(db, offer("Console PS5 Slim 1TB", 4500, sku="q"), TODAY, NOW)
    assert bot.match_wishes(db, offer("Console PlayStation 4 Slim", 1500, sku="r"), TODAY, NOW) is None


def test_status_e_boletim():
    import json
    db = mkdb()
    assert "Ainda não" in bot.handle(db, "/status", NOW)
    bot.record_run(db, NOW, 8900, {"kabum": "2200 produtos", "dell": "BLOQUEADA (403)"}, 0)
    st = bot.handle(db, "/status", NOW + timedelta(minutes=5))
    assert "Tô vivo" in st and "8.900 produtos" in st and "1 de 2 lojas" in st and "Dell" in st
    assert bot.boletim(db, NOW + timedelta(hours=1), 3) is None              # cedo demais
    for h in (1, 2):
        bot.record_run(db, NOW + timedelta(hours=h), 8900, {"kabum": "2200 produtos"}, 0)
    b = bot.boletim(db, NOW + timedelta(hours=3), 3)
    assert b and "3 rodadas" in b and "0 alerta" in b
    assert bot.boletim(db, NOW + timedelta(hours=4), 3) is None              # acabou de mandar
    bot.record_run(db, NOW + timedelta(hours=5), 8900, {"kabum": "2200 produtos"}, 2)   # mandou alerta
    assert bot.boletim(db, NOW + timedelta(hours=7), 3) is None              # falou há 2h: quieto
    assert bot.boletim(db, NOW + timedelta(hours=8, minutes=1), 3)
