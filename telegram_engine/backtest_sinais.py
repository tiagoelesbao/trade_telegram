"""
backtest_sinais — mede o R REAL dos sinais capturados do Telegram
==================================================================
Pega os sinais de data/telegram/sinais_*.jsonl e replay contra os dados de preco
do MT5: para cada sinal, o preco bateu o TP1 ou o SL primeiro?

PREMISSAS (declaradas — mudam o resultado, entao ficam explicitas):
  1. ENTRADA a mercado no fechamento do candle M5 da mensagem. Nao espera o
     preco voltar ao `entry` do autor: e' assim que um motor automatizado
     entraria de fato, e evita o vies de so contar sinais cuja entrada foi
     tocada.
  2. SAIDA no primeiro toque de TP1 ou SL, avaliado candle a candle em M5.
     Quando o MESMO candle toca os dois, conta como SL (conservador — nao da
     p/ saber a ordem intra-candle).
  3. SEM spread e SEM comissao. Isto e' OTIMISTA: o resultado real e' pior,
     e mais ainda em XAUUSD, onde o spread e' largo.
  4. Janela maxima de `--dias` (default 5). Sem toque -> fecha a mercado no fim
     da janela e contabiliza o R parcial.
  5. R = (saida - entrada) / |entrada - SL|, com sinal conforme o lado.

⚠️ Timestamps: as mensagens vem em UTC; o MT5 devolve hora do SERVIDOR (UTC+3).
A conversao esta em _para_mt5() — errar isso desalinha tudo em 3 horas.

Uso:
    python -m telegram_engine.backtest_sinais
    python -m telegram_engine.backtest_sinais --dias 3 --so-sl-proprio
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

DIR_SINAIS = os.path.join(_PKG_PAI, "data", "telegram")
MT5_UTC_OFFSET = 3          # so p/ LER os timestamps que o MT5 devolve


def _para_mt5(dt_utc: datetime) -> datetime:
    """
    UTC -> o que `copy_rates_range` espera: **UTC puro, naive**.

    ⚠️ BUG CORRIGIDO EM 07/08/2026 — a 1a versao somava +3h aqui, "convertendo
    para hora do servidor". Isso fazia o backtest ler o preco TRES HORAS DEPOIS
    do sinal, e produziu o falso achado de que "30% dos sinais chegam com o
    preco alem do SL" (mediana de 52 pips). Nao era latencia dos canais: era a
    janela errada.

    Verificado empiricamente contra o broker:
      copy_rates_range(..., <UTC puro>)      -> devolve candles  ✓
      copy_rates_range(..., <UTC+3 servidor>) -> devolve VAZIO   ✗
    Os timestamps DE RETORNO seguem em hora do servidor (UTC+3) — a assimetria
    e' justamente o que confunde: le-se em UTC+3, mas pergunta-se em UTC.
    """
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    return dt_utc.astimezone(timezone.utc).replace(tzinfo=None)


def carrega_sinais():
    saida = []
    for f in sorted(glob.glob(os.path.join(DIR_SINAIS, "sinais_*.jsonl"))):
        for linha in open(f, encoding="utf-8"):
            try:
                saida.append(json.loads(linha))
            except json.JSONDecodeError:
                pass
    return saida


def avalia(mt5, reg, dias: int):
    """Devolve dict com o desfecho, ou None se nao der p/ avaliar."""
    s = reg["sinal"]
    symbol, side = s["symbol"], s["side"]
    sl, tps = float(s["sl"]), [float(t) for t in s["tps"]]
    if not tps:
        return None
    tp1 = tps[0]

    quando = datetime.fromisoformat(reg["quando_utc"].replace("Z", "+00:00"))
    ini = _para_mt5(quando)
    fim = ini + timedelta(days=dias)

    if mt5.symbol_info(symbol) is None:
        return {"motivo": "simbolo_ausente"}
    rates = mt5.copy_rates_range(symbol, mt5.TIMEFRAME_M5, ini, fim)
    if rates is None or len(rates) < 2:
        return {"motivo": "sem_dados"}

    entrada = float(rates[0]["close"])       # premissa 1
    risco = abs(entrada - sl)
    if risco <= 0:
        return {"motivo": "risco_zero"}

    # sanidade: o SL do autor tem de estar do lado certo da NOSSA entrada
    if (side == "BUY" and sl >= entrada) or (side == "SELL" and sl <= entrada):
        return {"motivo": "sl_do_lado_errado_na_entrada"}

    # ⚠️ BUG CORRIGIDO 07/08/2026 — faltava o guard simetrico para o TP.
    # Quando o preco ja passou do alvo na nossa entrada, o loop abaixo encontra
    # `bateu_tp` no primeiro candle e credita R positivo INSTANTANEO. Sao 11 dos
    # 85 sinais, +6.2R de lucro que nao existe: ninguem entra num trade que ja
    # esta no alvo. O executor real (`executor.py::valida`) sempre teve esse
    # guard (`stale_preco_alem_do_tp`) — era o BACKTEST que estava mais otimista
    # que o motor que vai operar de verdade.
    if (side == "BUY" and tp1 <= entrada) or (side == "SELL" and tp1 >= entrada):
        return {"motivo": "tp_ja_atingido_na_entrada"}

    for r in rates[1:]:
        hi, lo = float(r["high"]), float(r["low"])
        if side == "BUY":
            bateu_sl, bateu_tp = lo <= sl, hi >= tp1
        else:
            bateu_sl, bateu_tp = hi >= sl, lo <= tp1
        if bateu_sl:                          # premissa 2: empate = SL
            return {"desfecho": "SL", "R": -1.0, "saida": sl}
        if bateu_tp:
            r_val = abs(tp1 - entrada) / risco
            return {"desfecho": "TP", "R": round(r_val, 3), "saida": tp1}

    ult = float(rates[-1]["close"])
    r_val = (ult - entrada) / risco if side == "BUY" else (entrada - ult) / risco
    return {"desfecho": "TIMEOUT", "R": round(r_val, 3), "saida": ult}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=5)
    ap.add_argument("--so-sl-proprio", action="store_true",
                    help="ignora sinais cujo SL foi estimado por nos")
    args = ap.parse_args()

    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 nao instalado"); return 2
    if not mt5.initialize():
        print("MT5 nao inicializou:", mt5.last_error()); return 2

    sinais = carrega_sinais()
    print("=" * 70)
    print(f"BACKTEST — {len(sinais)} sinais | janela {args.dias}d | "
          f"{'so SL proprio' if args.so_sl_proprio else 'todos'}")
    print("SEM spread/comissao (otimista) | empate no candle = SL (conservador)")
    print("=" * 70)

    res, ignorados = [], defaultdict(int)
    for reg in sinais:
        if args.so_sl_proprio and reg["sinal"].get("sl_estimado"):
            ignorados["sl_estimado"] += 1
            continue
        out = avalia(mt5, reg, args.dias)
        if out is None or "R" not in out:
            ignorados[(out or {}).get("motivo", "erro")] += 1
            continue
        out.update({"symbol": reg["sinal"]["symbol"], "canal": reg["canal"],
                    "sl_estimado": reg["sinal"].get("sl_estimado", False),
                    "rr": reg["sinal"].get("rr")})
        res.append(out)
    mt5.shutdown()

    if not res:
        print("\nnenhum sinal avaliavel.")
        for k, v in ignorados.items():
            print(f"  {k}: {v}")
        return 1

    def bloco(titulo, rs):
        if not rs:
            return
        n = len(rs)
        soma = sum(r["R"] for r in rs)
        wins = sum(1 for r in rs if r["R"] > 0)
        tp = sum(1 for r in rs if r["desfecho"] == "TP")
        slc = sum(1 for r in rs if r["desfecho"] == "SL")
        to = sum(1 for r in rs if r["desfecho"] == "TIMEOUT")
        print(f"\n{titulo}")
        print(f"  n={n}  |  TP {tp}  SL {slc}  TIMEOUT {to}")
        print(f"  win rate: {100*wins/n:.1f}%")
        print(f"  R total: {soma:+.2f}   |   E[R] por trade: {soma/n:+.3f}")

    bloco("=== TODOS ===", res)
    bloco("--- SL do autor ---", [r for r in res if not r["sl_estimado"]])
    bloco("--- SL estimado por nos ---", [r for r in res if r["sl_estimado"]])
    for canal in sorted({r["canal"] for r in res}):
        bloco(f"--- @{canal} ---", [r for r in res if r["canal"] == canal])

    print("\npor simbolo (top 8 por volume):")
    por_sym = defaultdict(list)
    for r in res:
        por_sym[r["symbol"]].append(r["R"])
    for sym, rs in sorted(por_sym.items(), key=lambda x: -len(x[1]))[:8]:
        print(f"  {sym:<9} n={len(rs):>3}  E[R]={sum(rs)/len(rs):+.3f}  "
              f"total={sum(rs):+.2f}")

    if ignorados:
        print("\nnao avaliados:")
        for k, v in sorted(ignorados.items(), key=lambda x: -x[1]):
            print(f"  {k:<32}{v:>4}")

    print("\n" + "=" * 70)
    er = sum(r["R"] for r in res) / len(res)
    print(f"VEREDITO: E[R] = {er:+.3f} por trade em {len(res)} sinais")
    print("Referencia: o setup cru do motor ICT tem E[R] ~ 0,00 (n=3.993).")
    print("Lembre: sem spread. Em XAUUSD o spread costuma pesar bastante.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
