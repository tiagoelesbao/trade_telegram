"""
gerar_csv_verificacao — planilha por canal para o operador CONFERIR no chart
============================================================================
Gera um CSV POR CANAL com cada sinal e o desfecho simulado, para verificacao
manual independente. Existe porque o backtest ja mudou de resultado uma vez
(bug de fuso) e numero sem verificacao do operador nao vale.

Horarios em SAO PAULO (UTC-3) — o fuso do chart do operador.

⚠️ O replay pergunta ao MT5 em **UTC puro**. `copy_rates_range` responde com
timestamps em hora do servidor (UTC+3), mas espera a pergunta em UTC. Somar o
offset aqui foi o bug que inverteu o veredito em 07/08/2026.

Uso:
    python -m telegram_engine.gerar_csv_verificacao            # 7 dias
    python -m telegram_engine.gerar_csv_verificacao --dias 14
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

DIR = os.path.join(_PKG_PAI, "data", "telegram")
SP = timezone(timedelta(hours=-3))          # Sao Paulo


def carrega():
    out = []
    for f in sorted(glob.glob(os.path.join(DIR, "sinais_*.jsonl"))):
        for l in open(f, encoding="utf-8"):
            try:
                out.append(json.loads(l))
            except json.JSONDecodeError:
                pass
    return out


def replay(mt5, reg, dias_janela: int):
    s = reg["sinal"]
    sym, side = s["symbol"], s["side"]
    if mt5.symbol_info(sym) is None:
        return None
    q = datetime.fromisoformat(reg["quando_utc"].replace("Z", "+00:00"))
    ini = q.astimezone(timezone.utc).replace(tzinfo=None)     # UTC puro
    r = mt5.copy_rates_range(sym, mt5.TIMEFRAME_M5, ini,
                             ini + timedelta(days=dias_janela))
    if r is None or len(r) < 2:
        return None

    entrada = float(r[0]["close"])
    sl, tp = float(s["sl"]), float(s["tps"][0])
    risco = abs(entrada - sl)
    if risco <= 0:
        return None

    if (side == "BUY" and sl >= entrada) or (side == "SELL" and sl <= entrada):
        desf, R = "JA_INVALIDO", None
    else:
        desf, R = "TIMEOUT", None
        for c in r[1:]:
            hi, lo = float(c["high"]), float(c["low"])
            if (side == "BUY" and lo <= sl) or (side == "SELL" and hi >= sl):
                desf, R = "SL", -1.0
                break
            if (side == "BUY" and hi >= tp) or (side == "SELL" and lo <= tp):
                desf, R = "TP", round(abs(tp - entrada) / risco, 2)
                break
        if desf == "TIMEOUT":
            ult = float(r[-1]["close"])
            R = round(((ult - entrada) if side == "BUY" else (entrada - ult)) / risco, 2)

    info = mt5.symbol_info(sym)
    pip = info.point * (10 if info.digits in (3, 5) else 1)
    drift = (abs(entrada - float(s["entry"])) / pip) if s.get("entry") else None

    return {
        "data_hora_SP": q.astimezone(SP).strftime("%d/%m/%Y %H:%M"),
        "symbol": sym,
        "side": side,
        "entry_publicado": s.get("entry"),
        "preco_na_chegada": round(entrada, info.digits),
        "drift_pips": round(drift, 1) if drift is not None else "",
        "sl": sl,
        "tp1": tp,
        "sl_estimado_por_nos": "SIM" if s.get("sl_estimado") else "nao",
        "rr_publicado": s.get("rr"),
        "desfecho": desf,
        "R": R if R is not None else "",
        "msg_id": reg.get("msg_id"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=7,
                    help="janela de mensagens a incluir (default 7 = esta semana)")
    ap.add_argument("--janela-replay", type=int, default=5,
                    help="dias de preco a percorrer por sinal")
    args = ap.parse_args()

    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 nao instalado"); return 2
    if not mt5.initialize():
        print("MT5 nao inicializou:", mt5.last_error()); return 2

    corte = datetime.now(timezone.utc) - timedelta(days=args.dias)
    regs = [r for r in carrega()
            if datetime.fromisoformat(r["quando_utc"].replace("Z", "+00:00")) >= corte]

    print(f"janela: ultimos {args.dias} dias  (desde "
          f"{corte.astimezone(SP).strftime('%d/%m %H:%M')} SP)")
    print(f"sinais na janela: {len(regs)}\n")

    por_canal = defaultdict(list)
    for reg in regs:
        linha = replay(mt5, reg, args.janela_replay)
        if linha:
            por_canal[reg["canal"]].append(linha)
    mt5.shutdown()

    if not por_canal:
        print("nenhum sinal avaliavel na janela.")
        return 1

    for canal, linhas in sorted(por_canal.items()):
        linhas.sort(key=lambda x: x["data_hora_SP"])
        caminho = os.path.join(DIR, f"verificacao_{canal}.csv")
        with open(caminho, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(linhas[0].keys()), delimiter=";")
            w.writeheader()
            w.writerows(linhas)

        avaliados = [l for l in linhas if l["R"] != ""]
        soma = sum(float(l["R"]) for l in avaliados)
        wins = sum(1 for l in avaliados if float(l["R"]) > 0)
        inval = sum(1 for l in linhas if l["desfecho"] == "JA_INVALIDO")
        drifts = [float(l["drift_pips"]) for l in linhas if l["drift_pips"] != ""]

        print(f"@{canal}")
        print(f"  arquivo   : {caminho}")
        print(f"  sinais    : {len(linhas)}  (avaliados {len(avaliados)}, "
              f"ja invalidos {inval})")
        if avaliados:
            print(f"  win rate  : {100*wins/len(avaliados):.0f}%   "
                  f"R total {soma:+.2f}   E[R] {soma/len(avaliados):+.3f}")
        if drifts:
            drifts.sort()
            print(f"  drift do entry publicado: mediana "
                  f"{drifts[len(drifts)//2]:.1f} pips")
        print()

    print("Abra no Excel (separador ';') e confira algumas linhas no chart.")
    print("Se algum desfecho nao bater, me diga a data/hora e o par.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
