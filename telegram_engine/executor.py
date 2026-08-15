"""
telegram_engine.executor — envia as ordens do motor Telegram para o MT5
=======================================================================
Motor SEPARADO. Nao importa nada de scripts/ e usa MAGIC PROPRIO — e' o magic
que faz o exit_war_room do ICT ignorar estas posicoes e o P&L sair separado.

DESENHO (decisoes do operador, 07/08/2026):
  - entrada A MERCADO no instante do sinal
  - SL e TP nativos na ordem; SEM gestao ativa nossa (o MT5 fecha)
  - sem teto de posicoes simultaneas
  - whitelist de pares propria

O que este modulo NAO faz: nao move SL, nao faz parcial, nao faz trailing.
Isso e' proposital — testar a estrategia DELES exige nao misturar a nossa saida.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

import yaml

CONFIG_PATH = os.path.join(_AQUI, "config_telegram.yaml")


def carrega_config(caminho: str = None) -> dict:
    with open(caminho or CONFIG_PATH, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


class ResultadoOrdem:
    def __init__(self, ok: bool, motivo: str = "", detalhe: str = "",
                 ticket: int = None, preco: float = None, lote: float = None):
        self.ok = ok
        self.motivo = motivo
        self.detalhe = detalhe
        self.ticket = ticket
        self.preco = preco
        self.lote = lote

    def to_dict(self):
        return {"ok": self.ok, "motivo": self.motivo, "detalhe": self.detalhe,
                "ticket": self.ticket, "preco": self.preco, "lote": self.lote}

    def __repr__(self):
        return (f"OK ticket={self.ticket} @ {self.preco}" if self.ok
                else f"REJEITADO {self.motivo}: {self.detalhe}")


def _pip(info) -> float:
    """Tamanho do pip. XAUUSD tem 2 digits, pares JPY tem 3 — nao assumir 5."""
    return info.point * (10 if info.digits in (3, 5) else 1)


def pnl_do_dia(mt5, magic: int) -> float:
    """P&L realizado hoje das posicoes DESTE motor (isola pelo magic)."""
    ini = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    deals = mt5.history_deals_get(ini, datetime.now())
    if not deals:
        return 0.0
    return sum(d.profit + d.swap + d.commission
               for d in deals if d.magic == magic)


def valida(mt5, sinal: dict, cfg: dict) -> ResultadoOrdem:
    """Checagens ANTES de mandar ordem. Devolve ok=True se pode executar."""
    ex = cfg.get("execucao", {}) or {}
    fil = cfg.get("filtros", {}) or {}
    risco = cfg.get("risco", {}) or {}

    symbol = sinal["symbol"]
    side = sinal["side"]

    permitidos = set(cfg.get("simbolos_permitidos") or [])
    if permitidos and symbol not in permitidos:
        return ResultadoOrdem(False, "simbolo_nao_permitido", symbol)

    # v8.25.2 (2026-08-14) — EXIGIR SINAL COMPLETO.
    # Diretiva do operador: so entra de fato quando o autor mandou entry, SL e TP.
    # Estimar SL ou TP e' NOSSA aposta sobre a intencao de outra pessoa: o autor
    # que omite o stop nao concordou com o que inferimos dele, e o backtest ja
    # tinha dado E[R] ~ 0 ANTES de spread mesmo com os sinais completos.
    #
    # ⚠️ O gate fica AQUI, na execucao, e nao no parser de proposito. O sinal
    # incompleto continua sendo parseado e registrado em ordens_*.jsonl com o
    # motivo — assim da para medir depois o que deixamos de operar. Bloquear no
    # parser jogaria fora justamente a amostra que responderia se a diretiva
    # esta certa.
    if fil.get("exigir_sinal_completo", True):
        faltando = [k for k, flag in (("SL", sinal.get("sl_estimado")),
                                      ("TP", sinal.get("tp_estimado"))) if flag]
        if not sinal.get("entry"):
            faltando.append("entry")
        if faltando:
            return ResultadoOrdem(False, "sinal_incompleto",
                                  f"estimado/ausente: {', '.join(faltando)}")
    elif fil.get("rejeitar_sl_estimado") and sinal.get("sl_estimado"):
        return ResultadoOrdem(False, "sl_estimado_rejeitado")  # modo legado

    info = mt5.symbol_info(symbol)
    if info is None:
        return ResultadoOrdem(False, "simbolo_ausente_no_broker", symbol)
    if not info.visible and not mt5.symbol_select(symbol, True):
        return ResultadoOrdem(False, "simbolo_nao_selecionavel", symbol)

    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        return ResultadoOrdem(False, "sem_tick", symbol)
    preco = tick.ask if side == "BUY" else tick.bid

    sl = float(sinal["sl"])
    tps = [float(t) for t in sinal["tps"]]
    tp = tps[-1] if (ex.get("usar_tp") == "ultimo") else tps[0]

    # stale-guard: o preco ja passou do SL -> o trade nasceria perdido
    if ex.get("stale_guard", True):
        if (side == "BUY" and preco <= sl) or (side == "SELL" and preco >= sl):
            return ResultadoOrdem(False, "stale_preco_alem_do_sl",
                                  f"preco={preco} sl={sl}")
        if (side == "BUY" and preco >= tp) or (side == "SELL" and preco <= tp):
            return ResultadoOrdem(False, "stale_preco_alem_do_tp",
                                  f"preco={preco} tp={tp}")

    # drift do nivel publicado (os autores publicam NIVEL, nao cotacao)
    lim = float(ex.get("max_drift_do_entry_pips") or 0)
    if lim > 0 and sinal.get("entry"):
        drift = abs(preco - float(sinal["entry"])) / _pip(info)
        if drift > lim:
            return ResultadoOrdem(False, "drift_do_entry",
                                  f"{drift:.1f}p > {lim:.0f}p")

    rr_min = float(fil.get("rr_minimo") or 0)
    if rr_min > 0:
        risco_pts = abs(preco - sl)
        if risco_pts <= 0:
            return ResultadoOrdem(False, "risco_zero")
        if abs(tp - preco) / risco_pts < rr_min:
            return ResultadoOrdem(False, "rr_abaixo_do_minimo")

    teto = int(risco.get("max_posicoes_simultaneas") or 0)
    if teto > 0:
        abertas = [p for p in (mt5.positions_get() or [])
                   if p.magic == int(cfg["magic_number"])]
        if len(abertas) >= teto:
            return ResultadoOrdem(False, "teto_de_posicoes", str(len(abertas)))

    lim_perda = float(risco.get("max_perda_dia_usd") or 0)
    if lim_perda > 0:
        pnl = pnl_do_dia(mt5, int(cfg["magic_number"]))
        if pnl <= -abs(lim_perda):
            return ResultadoOrdem(False, "stop_diario", f"P&L {pnl:.2f}")

    return ResultadoOrdem(True, preco=preco)


def executa(mt5, sinal: dict, cfg: dict, dry_run: bool = False) -> ResultadoOrdem:
    """Valida e envia a ordem a mercado. `dry_run` valida sem enviar."""
    v = valida(mt5, sinal, cfg)
    if not v.ok:
        return v

    symbol, side = sinal["symbol"], sinal["side"]
    ex = cfg.get("execucao", {}) or {}
    info = mt5.symbol_info(symbol)
    tick = mt5.symbol_info_tick(symbol)
    preco = tick.ask if side == "BUY" else tick.bid

    tps = [float(t) for t in sinal["tps"]]
    tp = tps[-1] if (ex.get("usar_tp") == "ultimo") else tps[0]
    sl = float(sinal["sl"])
    lote = float((cfg.get("risco") or {}).get("lot_fixo", 0.01))
    lote = max(info.volume_min, min(lote, info.volume_max))

    if dry_run:
        return ResultadoOrdem(True, "dry_run", preco=preco, lote=lote)

    req = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": lote,
        "type": mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL,
        "price": preco,
        "sl": sl,
        "tp": tp,
        "deviation": int(ex.get("desvio_maximo_points", 20)),
        "magic": int(cfg["magic_number"]),
        "comment": f"{cfg.get('order_comment','TG')}-{sinal.get('canal','')[:8]}",
        "type_time": mt5.ORDER_TIME_GTC,
    }

    # v8.25.1 — o filling mode era IOC FIXO e o broker recusava com
    # `retcode 10030 Unsupported filling mode` (AUDNZD 12/08, AUDJPY 13/08 —
    # dois sinais perdidos). O modo permitido varia POR SIMBOLO; o `filling_mode`
    # do symbol_info e' uma mascara de bits, nao um valor.
    ultimo = None
    for modo in _modos_de_filling(mt5, info):
        req["type_filling"] = modo
        r = mt5.order_send(req)
        if r is None:
            ultimo = ResultadoOrdem(False, "order_send_none", str(mt5.last_error()))
            continue
        if r.retcode == mt5.TRADE_RETCODE_DONE:
            return ResultadoOrdem(True, ticket=r.order, preco=r.price, lote=r.volume)
        ultimo = ResultadoOrdem(False, "retcode", f"{r.retcode} {r.comment}")
        # 10030 = filling nao suportado -> vale tentar o proximo modo.
        # Qualquer outro retcode e' recusa de MERITO (preco, margem, mercado
        # fechado): insistir com outro filling so repetiria o mesmo erro.
        if r.retcode != 10030:
            return ultimo
    return ultimo or ResultadoOrdem(False, "sem_filling_suportado", symbol)


def _modos_de_filling(mt5, info):
    """
    Ordem de tentativa dos filling modes para este simbolo.

    `info.filling_mode` e' MASCARA DE BITS (bit0=FOK, bit1=IOC), nao um valor —
    ler como valor foi o que produziu o 10030. Alem disso a mascara nem sempre
    reflete o que a conta aceita, entao os modos NAO anunciados vao no fim como
    fallback em vez de serem descartados.

    RETURN fica por ultimo: em conta netting ele e' o menos previsivel.
    """
    try:
        mask = int(getattr(info, "filling_mode", 0) or 0)
    except (TypeError, ValueError):
        mask = 0
    anunciados, resto = [], []
    for bit, modo in ((1, mt5.ORDER_FILLING_FOK), (2, mt5.ORDER_FILLING_IOC)):
        (anunciados if mask & bit else resto).append(modo)
    return anunciados + resto + [mt5.ORDER_FILLING_RETURN]


def registra_ordem(evento: dict, log_dir: str):
    """Append em ordens_YYYYMMDD.jsonl. Fail-open."""
    try:
        os.makedirs(log_dir, exist_ok=True)
        dia = datetime.now(timezone.utc).strftime("%Y%m%d")
        with open(os.path.join(log_dir, f"ordens_{dia}.jsonl"),
                  "a", encoding="utf-8") as fh:
            fh.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass
