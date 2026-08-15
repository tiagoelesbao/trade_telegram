"""
exportar_para_mt5 — gera o CSV que o script MQL5 desenha nos charts
====================================================================
Le os sinais capturados e escreve um CSV unico em MQL5/Files/ do terminal.
O script `TelegramSinais.mq5` (arrastar no chart) le esse arquivo, filtra pelo
simbolo do grafico e desenha entrada, SL, TP e o desfecho de cada sinal.

⚠️ FUSO — o ponto que mais quebra plot no MT5:
Os timestamps chegam em UTC (Telethon). O CHART usa hora do SERVIDOR (UTC+3).
Sem converter, cada seta cai 3 horas fora do lugar. A conversao acontece aqui,
uma vez, e o MQL5 recebe o valor pronto.

⚠️ ENCODING: o CSV sai em ANSI, como os demais CSVs lidos por MQL5 no projeto.

Uso:
    python -m telegram_engine.exportar_para_mt5
    python -m telegram_engine.exportar_para_mt5 --dias 14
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

DIR_SINAIS = os.path.join(_PKG_PAI, "data", "telegram")

# Mesmo terminal usado por bot_liquidez.MT5_DATA_PATH
MT5_DATA_PATH = r"C:\Users\Pichau\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075"
SAIDA = os.path.join(MT5_DATA_PATH, "MQL5", "Files", "telegram_sinais.csv")

MT5_SERVER_OFFSET = 3     # UTC -> hora do servidor (o eixo do chart)


def carrega(dias: int):
    corte = datetime.now(timezone.utc) - timedelta(days=dias)
    out = []
    for f in sorted(glob.glob(os.path.join(DIR_SINAIS, "sinais_*.jsonl"))):
        for l in open(f, encoding="utf-8"):
            try:
                r = json.loads(l)
            except json.JSONDecodeError:
                continue
            q = datetime.fromisoformat(r["quando_utc"].replace("Z", "+00:00"))
            if q >= corte:
                out.append((q, r))
    out.sort(key=lambda x: x[0])
    return out


def desfecho(mt5, sym, side, quando_utc, entry_mkt, sl, tp, dias=5):
    """Replay simples p/ colorir o sinal no chart (TP verde / SL vermelho)."""
    ini = quando_utc.astimezone(timezone.utc).replace(tzinfo=None)   # UTC puro
    r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M5, ini, ini + timedelta(days=dias))
    if r is None or len(r) < 2:
        return "SEM_DADOS", 0.0
    entrada = float(r[0]["close"])
    risco = abs(entrada - sl)
    if risco <= 0:
        return "SEM_DADOS", 0.0
    for c in r[1:]:
        hi, lo = float(c["high"]), float(c["low"])
        if (side == "BUY" and lo <= sl) or (side == "SELL" and hi >= sl):
            return "SL", -1.0
        if (side == "BUY" and hi >= tp) or (side == "SELL" and lo <= tp):
            return "TP", round(abs(tp - entrada) / risco, 2)
    ult = float(r[-1]["close"])
    rr = ((ult - entrada) if side == "BUY" else (entrada - ult)) / risco
    return "ABERTO", round(rr, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=14)
    args = ap.parse_args()

    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 nao instalado"); return 2
    if not mt5.initialize():
        print("MT5 nao inicializou:", mt5.last_error()); return 2

    regs = carrega(args.dias)
    print(f"{len(regs)} sinais nos ultimos {args.dias} dias")

    linhas = []
    for q, r in regs:
        s = r["sinal"]
        sym = s["symbol"]
        if mt5.symbol_info(sym) is None:
            continue
        sl, tp = float(s["sl"]), float(s["tps"][0])
        d, rr = desfecho(mt5, sym, s["side"], q, s.get("entry"), sl, tp)
        # hora do SERVIDOR — e' o eixo X do chart
        t_serv = (q.astimezone(timezone.utc)
                  + timedelta(hours=MT5_SERVER_OFFSET)).replace(tzinfo=None)
        linhas.append(";".join([
            sym,
            t_serv.strftime("%Y.%m.%d %H:%M"),
            s["side"],
            f"{(s.get('entry') or 0):.5f}",
            f"{sl:.5f}",
            f"{tp:.5f}",
            r["canal"][:14],
            "1" if s.get("sl_estimado") else "0",
            "1" if s.get("tp_estimado") else "0",
            d,
            f"{rr:.2f}",
        ]))
    mt5.shutdown()

    if not linhas:
        print("nada a exportar."); return 1

    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    cab = ("symbol;datetime;side;entry;sl;tp;canal;sl_est;tp_est;desfecho;R")
    tmp = SAIDA + ".tmp"
    # ANSI + escrita atomica (padrao dos CSVs MQL5 do projeto)
    with open(tmp, "w", encoding="ansi", errors="replace", newline="\n") as fh:
        fh.write(cab + "\n")
        fh.write("\n".join(linhas) + "\n")
    os.replace(tmp, SAIDA)

    print(f"exportado: {SAIDA}")
    print(f"  {len(linhas)} sinais | timestamps em hora do SERVIDOR (UTC+{MT5_SERVER_OFFSET})")
    from collections import Counter
    for sym, n in Counter(l.split(";")[0] for l in linhas).most_common(10):
        print(f"    {sym:<9}{n:>3}")
    print("\nAgora arraste o script 'TelegramSinais' no chart do par desejado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
