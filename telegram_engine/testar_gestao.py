"""
testar_gestao — a gestao ativa melhora os sinais do Telegram?
==============================================================
Replay dos MESMOS sinais sob varias regras de saida, para responder com numero
se vale conectar o Exit War Room ao motor Telegram.

Motivacao: com SL/TP puros o E[R] medido ficou ~0. O historico do projeto mostra
que a SAIDA ja foi o gargalo antes (estudo let-winners-run: MFE +4,25R contra
realizado -0,14R). Se a gestao virar o sinal, vale conectar; se piorar, evitou-se
o trabalho.

PREMISSAS (iguais as do backtest, para a comparacao ser justa):
  - entrada a mercado no fechamento do candle M5 da mensagem
  - avaliacao candle a candle em M5
  - empate no mesmo candle (toca SL e TP) conta como SL — conservador
  - SEM spread e SEM comissao — otimista para TODAS as variantes por igual
  - R medido contra o risco ORIGINAL (entrada -> SL do sinal)

⚠️ `copy_rates_range` pergunta em UTC puro (ver feedback_mt5_copy_rates_timezone).

Uso:
    python -m telegram_engine.testar_gestao
    python -m telegram_engine.testar_gestao --canal anabelsignals
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from datetime import datetime, timedelta, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

DIR = os.path.join(_PKG_PAI, "data", "telegram")


# ── Variantes de gestao ────────────────────────────────────────────────────────
# be_em_R      : ao atingir X R, move o SL para a entrada (breakeven)
# parcial_em_R : ao atingir X R, realiza `parcial_frac` da posicao
# trail_apos_R : apos X R, arrasta o SL mantendo `trail_dist_R` de distancia
VARIANTES = {
    "puro (SL/TP do sinal)":        {},
    "BE em 1R":                     {"be_em_R": 1.0},
    "BE em 0.5R":                   {"be_em_R": 0.5},
    "parcial 50% em 1R + BE":       {"be_em_R": 1.0, "parcial_em_R": 1.0,
                                     "parcial_frac": 0.5},
    "parcial 50% em 0.5R + BE":     {"be_em_R": 0.5, "parcial_em_R": 0.5,
                                     "parcial_frac": 0.5},
    "trailing 1R (dist 1R)":        {"trail_apos_R": 1.0, "trail_dist_R": 1.0},
    "parcial 50% 1R + trailing":    {"parcial_em_R": 1.0, "parcial_frac": 0.5,
                                     "trail_apos_R": 1.0, "trail_dist_R": 1.0},
}


def simula(rates, side, entrada, sl0, tp, regras):
    """
    Devolve o R total do trade sob as `regras`.

    Detalhe que muda o resultado: a parcial trava lucro mas reduz o que resta
    para correr ate o TP. O ganho da parcial e' contabilizado com o peso da
    fracao fechada, e o restante segue com o peso complementar.
    """
    risco = abs(entrada - sl0)
    if risco <= 0:
        return None

    sl = sl0
    restante = 1.0
    r_realizado = 0.0
    parcial_feita = False
    be_feito = False

    def r_em(preco):
        return ((preco - entrada) if side == "BUY" else (entrada - preco)) / risco

    for c in rates[1:]:
        hi, lo = float(c["high"]), float(c["low"])
        # extremo favoravel e desfavoravel deste candle
        fav = hi if side == "BUY" else lo
        des = lo if side == "BUY" else hi

        # 1) SL primeiro (conservador: nao da p/ saber a ordem intra-candle)
        if (side == "BUY" and des <= sl) or (side == "SELL" and des >= sl):
            return r_realizado + restante * r_em(sl)

        # 2) TP
        if (side == "BUY" and fav >= tp) or (side == "SELL" and fav <= tp):
            return r_realizado + restante * r_em(tp)

        r_fav = r_em(fav)

        # 3) parcial
        p_em = regras.get("parcial_em_R")
        if p_em and not parcial_feita and r_fav >= p_em:
            frac = regras.get("parcial_frac", 0.5)
            r_realizado += frac * p_em
            restante -= frac
            parcial_feita = True

        # 4) breakeven
        be = regras.get("be_em_R")
        if be and not be_feito and r_fav >= be:
            sl = entrada
            be_feito = True

        # 5) trailing
        tr = regras.get("trail_apos_R")
        if tr and r_fav >= tr:
            dist = regras.get("trail_dist_R", 1.0) * risco
            novo = (fav - dist) if side == "BUY" else (fav + dist)
            sl = max(sl, novo) if side == "BUY" else min(sl, novo)

    # sem toque: fecha a mercado no fim da janela
    return r_realizado + restante * r_em(float(rates[-1]["close"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias-janela", type=int, default=5)
    ap.add_argument("--canal", default=None)
    args = ap.parse_args()

    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 nao instalado"); return 2
    if not mt5.initialize():
        print("MT5 nao inicializou:", mt5.last_error()); return 2

    regs = []
    for f in sorted(glob.glob(os.path.join(DIR, "sinais_*.jsonl"))):
        for l in open(f, encoding="utf-8"):
            try:
                r = json.loads(l)
            except json.JSONDecodeError:
                continue
            if args.canal and r["canal"] != args.canal:
                continue
            regs.append(r)

    # pre-carrega os candles uma vez por sinal (a rede e' o gargalo)
    casos = []
    for r in regs:
        s = r["sinal"]
        sym = s["symbol"]
        if mt5.symbol_info(sym) is None:
            continue
        q = datetime.fromisoformat(r["quando_utc"].replace("Z", "+00:00"))
        ini = q.astimezone(timezone.utc).replace(tzinfo=None)      # UTC puro
        rates = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M5, ini,
                                     ini + timedelta(days=args.dias_janela))
        if rates is None or len(rates) < 2:
            continue
        entrada = float(rates[0]["close"])
        sl, tp = float(s["sl"]), float(s["tps"][0])
        side = s["side"]
        if (side == "BUY" and sl >= entrada) or (side == "SELL" and sl <= entrada):
            continue                                  # ja invalido na chegada
        casos.append({"rates": rates, "side": side, "entrada": entrada,
                      "sl": sl, "tp": tp, "canal": r["canal"],
                      "sl_est": s.get("sl_estimado", False)})
    mt5.shutdown()

    if not casos:
        print("nenhum caso avaliavel."); return 1

    print("=" * 72)
    print(f"TESTE DE GESTAO — {len(casos)} sinais"
          f"{' | canal ' + args.canal if args.canal else ''}")
    print("sem spread | empate no candle = SL | R contra o risco ORIGINAL")
    print("=" * 72)
    print(f"{'variante':<30}{'E[R]':>9}{'R total':>10}{'win%':>8}{'vs puro':>10}")
    print("-" * 72)

    base = None
    for nome, regras in VARIANTES.items():
        rs = [simula(c["rates"], c["side"], c["entrada"], c["sl"], c["tp"], regras)
              for c in casos]
        rs = [x for x in rs if x is not None]
        if not rs:
            continue
        er = sum(rs) / len(rs)
        win = 100 * sum(1 for x in rs if x > 0) / len(rs)
        if base is None:
            base = er
            delta = ""
        else:
            delta = f"{er - base:+.3f}"
        print(f"{nome:<30}{er:>+9.3f}{sum(rs):>+10.2f}{win:>7.0f}%{delta:>10}")

    print("-" * 72)
    print("\nleitura: 'vs puro' positivo = a gestao MELHOROU o resultado.")
    print("BE corta perdas mas tambem mata winners que voltariam ao alvo —")
    print("o saldo dos dois efeitos e' o que a coluna mostra.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
