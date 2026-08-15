"""
exportar_lista_operador — plota EXATAMENTE a lista verificada pelo operador
============================================================================
Fonte de verdade: `data/telegram/verificacao_<canal>.md`, escrito a mao pelo
operador a partir do que ele viu nos canais. Este exportador NAO usa o parser
nem os jsonl — le o .md e gera o CSV que o script MQL5 desenha.

Existe porque o operador precisa ver no chart exatamente os sinais que ele
anotou, sem nada a mais e sem nada a menos.

⚠️ FUSO: a lista esta em SAO PAULO (UTC-3). O chart usa hora do SERVIDOR
(UTC+3). Diferenca de SEIS horas — e' a conversao mais importante deste arquivo.

Formato esperado no .md:

    07/08

     - 15:45(UTC -3) -> entry BUY EURCAD in 1.6110
        - TP -> 1.6197
        - SL -> A definir pelo BOT
        - Timeframe -> 4H

Uso:
    python -m telegram_engine.exportar_lista_operador
    python -m telegram_engine.exportar_lista_operador --ano 2026
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys
from datetime import datetime, timedelta

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

DIR = os.path.join(_PKG_PAI, "data", "telegram")
MT5_DATA_PATH = r"C:\Users\Pichau\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075"
SAIDA = os.path.join(MT5_DATA_PATH, "MQL5", "Files", "telegram_sinais.csv")

SP_PARA_SERVIDOR = 6      # UTC-3 -> UTC+3

_ALIAS = {"GOLD": "XAUUSD", "SILVER": "XAGUSD"}


def parse_md(caminho: str, ano: int, canal: str):
    """Extrai os sinais do .md. Preserva a ordem e nao 'corrige' nada."""
    sinais = []
    dia = None
    atual = None

    def fecha():
        if atual and atual.get("entry") is not None:
            sinais.append(atual)

    for linha in open(caminho, encoding="utf-8").read().splitlines():
        t = linha.strip()

        m = re.match(r"^(\d{2})/(\d{2})$", t)
        if m:
            fecha()
            atual = None
            dia = (int(m.group(1)), int(m.group(2)))
            continue

        m = re.match(r"^-\s*(\d{1,2}):(\d{2})\s*\(?UTC\s*-?3\)?\s*->\s*entry\s+"
                     r"(BUY|SELL)\s+([A-Za-z]+)\s+in\s+([\d.]+)", t, re.I)
        if m and dia:
            fecha()
            hh, mm = int(m.group(1)), int(m.group(2))
            sym = m.group(4).upper()
            atual = {
                "quando_sp": datetime(ano, dia[1], dia[0], hh, mm),
                "side": m.group(3).upper(),
                "symbol": _ALIAS.get(sym, sym),
                "entry": float(m.group(5)),
                "tp": None, "sl": None, "tf": "", "canal": canal,
            }
            continue

        if atual is None:
            continue

        m = re.match(r"^-\s*TP\s*->\s*([\d.]+)", t, re.I)
        if m:
            atual["tp"] = float(m.group(1)); continue
        m = re.match(r"^-\s*SL\s*->\s*([\d.]+)", t, re.I)
        if m:
            atual["sl"] = float(m.group(1)); continue
        m = re.match(r"^-\s*SL\s*->\s*(.+)$", t, re.I)
        if m:
            atual["sl"] = None; continue          # "A definir pelo BOT"
        m = re.match(r"^-\s*Timeframe\s*->\s*(\S+)", t, re.I)
        if m:
            atual["tf"] = m.group(1); continue

    fecha()
    return sinais


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ano", type=int, default=datetime.now().year)
    ap.add_argument("--rr-sl-estimado", type=float, default=1.0,
                    help="SL estimado = rr x distancia do TP")
    args = ap.parse_args()

    arquivos = sorted(glob.glob(os.path.join(DIR, "verificacao_*.md")))
    if not arquivos:
        print(f"nenhum verificacao_*.md em {DIR}")
        return 1

    try:
        import MetaTrader5 as mt5
        mt5.initialize()
    except Exception:
        mt5 = None

    linhas, avisos = [], []
    total = 0
    for caminho in arquivos:
        canal = os.path.basename(caminho)[len("verificacao_"):-len(".md")]
        sinais = parse_md(caminho, args.ano, canal)
        total += len(sinais)
        print(f"@{canal}: {len(sinais)} sinais na lista")

        for s in sinais:
            sym, side, entry = s["symbol"], s["side"], s["entry"]

            if s["tp"] is None:
                avisos.append(f"{s['quando_sp']:%d/%m %H:%M} {sym}: sem TP — pulado")
                continue

            sl_est = 0
            sl = s["sl"]
            if sl is None:                        # "A definir pelo BOT"
                dist = abs(s["tp"] - entry) * args.rr_sl_estimado
                sl = entry - dist if side == "BUY" else entry + dist
                sl_est = 1

            # sanidade: preco do sinal x cotacao real do simbolo
            if mt5 is not None:
                info = mt5.symbol_info(sym)
                if info is None:
                    avisos.append(f"{s['quando_sp']:%d/%m %H:%M} {sym}: "
                                  f"simbolo inexistente no broker")
                else:
                    tick = mt5.symbol_info_tick(sym)
                    if tick and tick.bid > 0:
                        desvio = abs(entry - tick.bid) / tick.bid
                        if desvio > 0.20:
                            avisos.append(
                                f"{s['quando_sp']:%d/%m %H:%M} {sym}: entry {entry} "
                                f"esta {100*desvio:.0f}% fora da cotacao atual "
                                f"({tick.bid}) — par provavelmente trocado")
                    if abs(entry - sl) / max(entry, 1e-9) > 0.05:
                        avisos.append(
                            f"{s['quando_sp']:%d/%m %H:%M} {sym}: SL a "
                            f"{100*abs(entry-sl)/entry:.0f}% do entry — erro no sinal")

            t_serv = s["quando_sp"] + timedelta(hours=SP_PARA_SERVIDOR)
            linhas.append(";".join([
                sym, t_serv.strftime("%Y.%m.%d %H:%M"), side,
                f"{entry:.5f}", f"{sl:.5f}", f"{s['tp']:.5f}",
                f"{canal[:10]}/{s['tf']}", str(sl_est), "0", "LISTA", "0.00",
            ]))

    if mt5 is not None:
        mt5.shutdown()

    if not linhas:
        print("nada a exportar."); return 1

    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    tmp = SAIDA + ".tmp"
    with open(tmp, "w", encoding="ansi", errors="replace", newline="\n") as fh:
        fh.write("symbol;datetime;side;entry;sl;tp;canal;sl_est;tp_est;desfecho;R\n")
        fh.write("\n".join(linhas) + "\n")
    os.replace(tmp, SAIDA)

    print(f"\nexportado: {SAIDA}")
    print(f"  {len(linhas)} sinais (de {total} na lista) | "
          f"horarios convertidos SP -> servidor (+{SP_PARA_SERVIDOR}h)")

    if avisos:
        print("\n*** AVISOS (plotados assim mesmo - sao dados da SUA lista):")
        for a in avisos:
            print(f"  - {a}")

    print("\nArraste o script 'TelegramSinais' no chart do par.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
