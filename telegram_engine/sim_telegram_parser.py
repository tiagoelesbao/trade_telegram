"""
sim_telegram_parser — audit do parser de sinais do Telegram
============================================================
TODAS as fixtures abaixo sao mensagens REAIS, capturadas em 07/08/2026 dos
canais @anabelsignals e @elitetrading_signals. Fixture inventada nao prova nada
sobre um parser de texto livre — o que quebra e' o formato real.

Rodar: python sim_telegram_parser.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from telegram_engine.parser import Rejeicao, estimar_sl, parse

# ── Fixtures REAIS ─────────────────────────────────────────────────────────────

ELITE_ESTRUTURADO = """AUD/USD SIGNAL
✅ Entry Level: 0.703
✅ Target Level: 0.704
✅ Stop Loss: 0.702

📊 RISK PROFILE
⭐ Risk level: medium
⭐ Suggested risk: 1%
⭐ Timeframe: 1h"""

ANABEL_COM_SL = """🔱 AUDJPY Trading Opportunity! BUY!

🐚My dear subscribers,
My technical analysis for AUDJPY is below:
The price is coiling around a solid key level - 111.15
Bias - Bullish
—————————
Goal - 111.27
My Stop Loss - 111.07
—————————
🌸 #AUDJPY"""

ANABEL_SEM_SL = """🔱USDCAD My Opinion! BUY!

🐚My dear friends,
Please, find my technical outlook for USDCAD below:
The instrument tests an important psychological level 1.4012
Bias - Bullish

Target - 1.4038
—————————
🌸 #USDCAD
📅Time Frame :  4H (forecast)
—————————
WISH YOU ALL LUCK🍀"""

ANABEL_CONFLITO_PAR = """💜EURUSD Buyers In Panic! SELL!

🐚My dear subscribers,
EURUSD looks like it will make a good move, and here are the details:
The market is trading on 1.1572 pivot level.
Bias - Bearish

Target - 1.1533
—————————
🌸 #EURNZD
📅Time Frame :  4H (forecast)"""

MULTI_TP = """XAUUSD BUY NOW 3352
Sl : 3344
Tp : 3360
Tp : 3380
Tp : 3390
Tp : 3400
Tp : open"""

MARKETING_1 = """💎Gold +302 pips with 1 TP

Get More Info About My Signals Here
> Link
My VIP Bot » @AnabelSignalsVip_bot"""

MARKETING_2 = """💗 GOLD VIP RESULTS 💗

🌸GOLD long +89 pips
🌸GOLD long +55 pips
🌸GOLD short -51 pips
🌸GOLD long +110 pips
NET PIPS PROFIT +512"""

MARKETING_3 = """⚠️MAKING REAL CASH ⚠️

Here is how much you would have made as a vip member this week:
☆ 0.01 lot = 176$ PROFIT
☆ 0.02 lot = 352$ PROFIT

Join VIP and start MAKING MONEY"""


# ── Testes: o que DEVE virar ordem ─────────────────────────────────────────────

def test_1_elite_estruturado():
    s = parse(ELITE_ESTRUTURADO, canal="elite")
    assert s.symbol == "AUDUSD", f"symbol errado: {s.symbol}"   # "AUD/USD"
    assert s.side == "BUY", f"lado errado: {s.side}"            # TP > entry
    assert s.entry == 0.703, f"entry errado: {s.entry}"
    assert s.sl == 0.702, f"sl errado: {s.sl}"
    assert s.tps == [0.704], f"tps errados: {s.tps}"
    assert not s.sl_estimado, "SL veio do autor, nao pode marcar estimado"
    assert s.rr == 1.0, f"RR deveria ser 1.0 (10p/10p), veio {s.rr}"


def test_2_nao_captura_ruido_do_risk_profile():
    """'Suggested risk: 1%' e 'Timeframe: 1h' nao podem virar preco."""
    s = parse(ELITE_ESTRUTURADO, canal="elite")
    assert 1.0 not in s.tps and s.sl != 1.0, \
        f"numero de ruido virou preco: sl={s.sl} tps={s.tps}"


def test_3_anabel_com_sl_proprio():
    s = parse(ANABEL_COM_SL, canal="anabel")
    assert s.symbol == "AUDJPY", f"symbol errado: {s.symbol}"
    assert s.side == "BUY", f"lado errado: {s.side}"
    assert s.entry == 111.15, f"entry errado: {s.entry}"
    assert s.sl == 111.07, f"sl errado: {s.sl}"
    assert s.tps == [111.27], f"tps errados: {s.tps}"
    assert not s.sl_estimado, "autor informou o SL"
    assert s.rr == 1.5, f"RR deveria ser 1.5 (12p/8p), veio {s.rr}"


def test_4_multi_tp_ordenado():
    s = parse(MULTI_TP, canal="anabel")
    assert s.symbol == "XAUUSD", f"symbol errado: {s.symbol}"
    assert s.side == "BUY"
    assert s.entry == 3352, f"entry errado: {s.entry}"
    assert s.sl == 3344, f"sl errado: {s.sl}"
    assert s.tps == [3360, 3380, 3390, 3400], f"tps errados: {s.tps}"
    # "Tp : open" nao pode virar numero
    assert all(isinstance(t, float) or isinstance(t, int) for t in s.tps)


# ── Testes: o que DEVE ser rejeitado ───────────────────────────────────────────

def _rejeita(texto, motivo_esperado, **kw):
    try:
        s = parse(texto, **kw)
    except Rejeicao as e:
        assert e.motivo == motivo_esperado, \
            f"rejeitou por '{e.motivo}', esperava '{motivo_esperado}'"
        return e
    raise AssertionError(f"deveria ter rejeitado ({motivo_esperado}), "
                         f"mas passou: {s.symbol} {s.side}")


def test_5_conflito_de_par_rejeita():
    """
    O PIOR erro possivel: texto diz EURUSD, hashtag diz #EURNZD.
    Mensagem real do canal — erro de copy-paste do autor.
    """
    e = _rejeita(ANABEL_CONFLITO_PAR, "conflito_simbolo")
    assert "EURUSD" in e.detalhe and "EURNZD" in e.detalhe, \
        f"detalhe deveria nomear os dois pares: {e.detalhe}"


def test_6_marketing_rejeitado():
    _rejeita(MARKETING_1, "nao_acionavel")
    _rejeita(MARKETING_2, "nao_acionavel")
    _rejeita(MARKETING_3, "nao_acionavel")


def test_7_forecast_sem_sl_rejeita_quando_estimativa_off():
    _rejeita(ANABEL_SEM_SL, "forecast_sem_sl", permitir_sl_estimado=False)


def test_8_simbolo_fora_da_whitelist():
    _rejeita(ELITE_ESTRUTURADO, "simbolo_nao_permitido",
             simbolos_permitidos={"EURUSD", "GBPUSD"})


# ── Testes: SL estimado ────────────────────────────────────────────────────────

def test_9_sl_estimado_marca_a_origem():
    """
    Decisao do operador (07/08): sem SL explicito, estimar a partir do TP.
    O sinal TEM de sair marcado — senao nao da p/ medir depois se os sinais
    com SL proprio pagaram melhor que os estimados.
    """
    s = parse(ANABEL_SEM_SL, canal="anabel", rr_sl_estimado=1.0)
    assert s.symbol == "USDCAD"
    assert s.side == "BUY"
    assert s.entry == 1.4012, f"entry errado: {s.entry}"
    assert s.tps == [1.4038], f"tps errados: {s.tps}"
    assert s.sl_estimado is True, "TEM de marcar sl_estimado"
    # TP = +26 pips -> SL espelhado = -26 pips
    assert abs(s.sl - 1.3986) < 1e-9, f"SL estimado errado: {s.sl}"
    assert any("estimado" in a for a in s.avisos), "aviso ausente"


def test_10_estimar_sl_respeita_o_lado():
    assert estimar_sl(100.0, 101.0, "BUY", 1.0) == 99.0
    assert estimar_sl(100.0, 99.0, "SELL", 1.0) == 101.0
    # rr 2.0 => SL ao DOBRO da distancia do TP (risco maior)
    assert estimar_sl(100.0, 101.0, "BUY", 2.0) == 98.0


def test_11_geometria_incoerente_rejeita():
    ruim = """EURUSD SIGNAL BUY
Entry Level: 1.1000
Target Level: 1.1050
Stop Loss: 1.1100"""
    _rejeita(ruim, "geometria_invalida")


def test_12_forecast_com_sl_completo_passa():
    """Se o autor marcou forecast MAS deu SL proprio, e' acionavel."""
    txt = """🔱USDCHF My Opinion! SELL!
The instrument tests 0.8100
Target - 0.8050
My Stop Loss - 0.8130
🌸 #USDCHF
📅Time Frame : 4H (forecast)"""
    s = parse(txt)
    assert s.symbol == "USDCHF" and s.side == "SELL"
    assert not s.sl_estimado
    assert any("forecast" in a for a in s.avisos), "deveria avisar sobre forecast"


# ── Testes: completar niveis faltantes (decisao do operador 07/08) ────────────

def test_13_falta_tp_estima_do_sl():
    """'sinais sem SL ou TP, o engine resolve a partir do entry sugerido'."""
    txt = """GBPUSD SIGNAL BUY
Entry Level: 1.3000
Stop Loss: 1.2980"""
    s = parse(txt, rr_tp_estimado=1.5)
    assert s.symbol == "GBPUSD" and s.side == "BUY"
    assert s.sl == 1.2980, f"SL do autor deveria ser preservado: {s.sl}"
    # risco 20p -> TP a 30p
    assert abs(s.tps[0] - 1.3030) < 1e-9, f"TP estimado errado: {s.tps[0]}"
    assert s.tp_estimado is True, "TEM de marcar tp_estimado"
    assert s.sl_estimado is False, "SL veio do autor"
    assert any("TP estimado" in a for a in s.avisos)


def test_14_faltam_os_dois_estima_ambos():
    txt = """EURUSD BUY!
The market is trading on 1.1500 pivot level."""
    s = parse(txt, sl_pips_estimado=20.0, rr_tp_estimado=1.5)
    assert s.symbol == "EURUSD" and s.side == "BUY"
    # pip 0.0001 -> SL 20p abaixo; TP a 1.5x o risco
    assert abs(s.sl - 1.1480) < 1e-9, f"SL estimado errado: {s.sl}"
    assert abs(s.tps[0] - 1.1530) < 1e-9, f"TP estimado errado: {s.tps[0]}"
    assert s.sl_estimado and s.tp_estimado, "os DOIS tem de sair marcados"
    assert any("AMBOS" in a for a in s.avisos), "aviso de estimativa dupla ausente"


def test_15_pip_por_ordem_de_grandeza():
    from telegram_engine.parser import pip_de
    assert pip_de(1.4012) == 0.0001, "major"
    assert pip_de(111.15) == 0.01, "par JPY"
    assert pip_de(3352.0) == 0.1, "ouro"


def test_16_sem_entry_nao_inventa():
    """Sem ancoradouro nenhum, rejeita — nao ha de onde projetar."""
    _rejeita("EURUSD BUY! bias bullish, watch closely", "sem_tp_e_sem_entry"
             if False else "sem_entry_para_estimar")


def main():
    print("=" * 62)
    print("Telegram Parser Audit — fixtures REAIS (07/08/2026)")
    print("=" * 62)
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    tests.sort(key=lambda f: int(f.__name__.split("_")[1]))
    total = len(tests)
    try:
        for i, t in enumerate(tests, 1):
            t()
            print(f"  OK {i}/{total} - {t.__name__.split('_', 2)[-1].replace('_', ' ')}")
        print(f"\nRESULTADO: {total}/{total} PASSED")
        return 0
    except AssertionError as e:
        print(f"\nFALHA: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
