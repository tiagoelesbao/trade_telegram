"""
telegram_engine.engine — motor paralelo de sinais do Telegram
==============================================================
Terminal PROPRIO. Roda ao lado do motor ICT sem tocar nele:

    canais Telegram --> parser --> validacao --> MT5 (magic 778899)

O motor ICT (magic 123456) e este nao se enxergam. O exit_war_room filtra pelo
magic dele, entao NAO gerencia estas posicoes — quem fecha e' o SL/TP nativo da
ordem, que veio do proprio sinal.

MODOS
    --dry-run   (DEFAULT) le, valida e registra, mas NAO envia ordem.
    --ao-vivo   envia ordem de verdade. Exige --confirmo-risco-real.

⚠️ O default e' dry-run de proposito. O backtest de 90 sinais deu E[R] ~ 0
   antes de spread; ligar o modo real e' decisao consciente do operador.

Uso:
    python -m telegram_engine.engine                      # dry-run
    python -m telegram_engine.engine --ao-vivo --confirmo-risco-real
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

from dotenv import load_dotenv

_ROOT = os.path.dirname(os.path.dirname(_PKG_PAI))
load_dotenv(os.path.join(_ROOT, ".env"))

from telegram_engine import executor as ex
from telegram_engine.parser import Rejeicao, parse
from telegram_engine.reader import _cliente, _registra

CFG = ex.carrega_config()
LOG_DIR = os.path.join(_PKG_PAI, (CFG.get("log") or {}).get("dir", "data/telegram"))


def _ts():
    return datetime.now().strftime("%H:%M:%S")


# ── v8.25.1 — LOG PERSISTENTE ────────────────────────────────────────────
# Antes, TUDO ia so para o console. Quando o processo morria, a janela levava
# junto a unica evidencia do que aconteceu — e' por isso que nao havia o que
# investigar. Agora todo print tambem cai em disco, e crash grava traceback.
_LOG_PROC = os.path.join(_PKG_PAI, "data", "terminal_logs")


def _arquivo_log():
    os.makedirs(_LOG_PROC, exist_ok=True)
    return os.path.join(_LOG_PROC, f"TG_ENGINE_{datetime.now():%Y%m%d}.log")


def log(msg: str, tambem_no_console: bool = True):
    """Print + append em disco. Fail-open: log nunca derruba o motor."""
    linha = f"[{_ts()}] {msg}"
    if tambem_no_console:
        try:
            print(linha, flush=True)
        except Exception:
            pass
    try:
        with open(_arquivo_log(), "a", encoding="utf-8") as fh:
            fh.write(linha + "\n")
    except Exception:
        pass


def log_excecao(contexto: str, e: BaseException):
    """Grava o traceback INTEIRO. O resumo de uma linha nunca bastou para
    diagnosticar um crash — e crash e' exatamente quando a janela some."""
    import traceback
    log(f"ERRO em {contexto}: {type(e).__name__}: {str(e)[:200]}")
    try:
        with open(_arquivo_log(), "a", encoding="utf-8") as fh:
            fh.write(traceback.format_exc() + "\n")
    except Exception:
        pass


def _banner(ao_vivo: bool):
    risco = CFG.get("risco", {}) or {}
    fil = CFG.get("filtros", {}) or {}
    print("=" * 74)
    print(f"  MOTOR TELEGRAM  |  magic {CFG['magic_number']}  |  "
          f"{'AO VIVO (ordem real)' if ao_vivo else 'DRY-RUN (nao envia ordem)'}")
    print("=" * 74)
    print(f"  canais    : {', '.join(CFG.get('canais', []))}")
    print(f"  simbolos  : {len(CFG.get('simbolos_permitidos', []))} permitidos "
          f"(XAUUSD/XAGUSD FORA — spread 41p vs alvos de 8-30p)")
    print(f"  entrada   : {(CFG.get('execucao') or {}).get('entrada')} | "
          f"lote {risco.get('lot_fixo')} | stop-dia ${risco.get('max_perda_dia_usd')}")
    print(f"  stale-guard {(CFG.get('execucao') or {}).get('stale_guard')} | "
          f"drift max {(CFG.get('execucao') or {}).get('max_drift_do_entry_pips')}p | "
          f"rr_min {fil.get('rr_minimo')}")
    print(f"  SAIDA     : SL/TP do proprio sinal — sem gestao ativa nossa")
    print("=" * 74 + "\n")


async def _loop(ao_vivo: bool):
    from telethon import events
    try:
        import MetaTrader5 as mt5
    except ImportError:
        print("MetaTrader5 nao instalado"); return
    if not mt5.initialize():
        log(f"MT5 nao inicializou: {mt5.last_error()}"); raise RuntimeError("mt5_init")

    _banner(ao_vivo)
    cli = _cliente()
    await cli.start()
    canais = CFG.get("canais", [])
    log(f"conectado | modo={'AO VIVO' if ao_vivo else 'dry-run'} | "
        f"magic={CFG['magic_number']} | escutando {len(canais)} canais")

    @cli.on(events.NewMessage(chats=canais))
    async def _handler(ev):
        # Blindagem: NENHUM erro aqui pode derrubar o handler. Em 08/08/2026 um
        # `canal` None quebrou o f-string do log de rejeicao e a mensagem foi
        # perdida inteira — um erro de IMPRESSAO custou o processamento.
        # O parser ja tem contrato proprio (Rejeicao); o que sobra aqui e'
        # defeito nosso, e defeito nosso nao pode cegar o motor.
        try:
            await _processa_msg(ev, mt5, ao_vivo)
        except Exception as e:
            log_excecao("handler", e)

    async def _processa_msg(ev, mt5, ao_vivo):
        texto = ev.message.message or ""
        if not texto.strip():
            return
        # `username` EXISTE mas pode ser None (canal sem @publico). getattr com
        # default so cobre atributo AUSENTE — dai o `or "?"`, senao o
        # f-string {canal:<22} levanta TypeError e derruba o handler.
        canal = getattr(ev.chat, "username", None) or "?"
        base = {
            "canal": canal, "msg_id": ev.message.id,
            "quando_utc": ev.message.date.isoformat(),
            "recebido_utc": datetime.now(timezone.utc).isoformat(),
            "tem_midia": bool(ev.message.media), "texto": texto,
        }
        fil = CFG.get("filtros", {}) or {}
        try:
            # v8.25.2 — quando `exigir_sinal_completo` esta ligado, o parser
            # segue PERMISSIVO de proposito: quem barra e' o executor, para que
            # o sinal incompleto ainda apareca em ordens_*.jsonl com o motivo.
            # Barrar aqui jogaria fora a amostra que mede se a diretiva acerta.
            _completo = fil.get("exigir_sinal_completo", True)
            s = parse(texto, canal=canal, msg_id=ev.message.id,
                      permitir_sl_estimado=(
                          True if _completo
                          else not fil.get("rejeitar_sl_estimado", False)),
                      simbolos_permitidos=set(CFG.get("simbolos_permitidos") or []))
        except Rejeicao as e:
            base.update({"aceito": False, "motivo": e.motivo, "detalhe": e.detalhe})
            _registra(base, f"rejeitados_{datetime.now(timezone.utc):%Y%m%d}.jsonl")
            log(f"skip   @{canal:<22} {e.motivo}"
                f"{' (' + e.detalhe + ')' if e.detalhe else ''}")
            return

        sinal = s.to_dict()
        base.update({"aceito": True, "sinal": sinal})
        _registra(base, f"sinais_{datetime.now(timezone.utc):%Y%m%d}.jsonl")

        marca = " [SL est]" if sinal["sl_estimado"] else ""
        log(f"SINAL  @{canal:<22} {sinal['symbol']} {sinal['side']} "
            f"sl={sinal['sl']} tp={sinal['tps'][0]} rr={sinal['rr']}{marca}")

        res = ex.executa(mt5, sinal, CFG, dry_run=not ao_vivo)
        ex.registra_ordem({**base, "execucao": res.to_dict(),
                           "ao_vivo": ao_vivo}, LOG_DIR)
        if res.ok:
            if ao_vivo:
                log(f"  -> ORDEM ticket={res.ticket} @ {res.preco} lote={res.lote}")
            else:
                log(f"  -> passaria (dry-run) @ {res.preco} lote={res.lote}")
        else:
            log(f"  -> nao executa: {res.motivo}"
                f"{' (' + res.detalhe + ')' if res.detalhe else ''}")

    try:
        await cli.run_until_disconnected()
    finally:
        # ⚠️ NAO chamar mt5.shutdown() aqui. Este processo compartilha o terminal
        # MT5 com bot/war_room/exit. Derrubar a conexao na saida deste motor e'
        # risco desnecessario — o SO limpa o handle quando o processo morre.
        log("desconectado do Telegram")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ao-vivo", action="store_true",
                    help="envia ordens REAIS (exige --confirmo-risco-real)")
    ap.add_argument("--confirmo-risco-real", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="default")
    args = ap.parse_args()

    ao_vivo = bool(args.ao_vivo)
    if ao_vivo and not args.confirmo_risco_real:
        print("--ao-vivo exige tambem --confirmo-risco-real.")
        print("Motivo: o backtest de 90 sinais deu E[R] ~ 0 ANTES de spread.")
        print("Rode em dry-run primeiro e confira ordens_*.jsonl.")
        return 2
    if not CFG.get("enabled", False):
        print("motor desabilitado em config_telegram.yaml (enabled: false)")
        return 1

    # v8.25.1 — SUPERVISOR. Antes, `asyncio.run(_loop())` era chamado UMA vez:
    # qualquer excecao dentro de `run_until_disconnected` (queda de rede, reset
    # do Telegram, sqlite da .session travado) subia ate aqui e MATAVA o
    # processo. Era esse o crash que fechava o terminal.
    #
    # Agora o motor reconecta sozinho com backoff. So sai de vez por Ctrl+C ou
    # por erro de CONFIGURACAO (que reconectar nao resolve).
    espera = 5
    tentativa = 0
    while True:
        try:
            log(f"iniciando motor (tentativa {tentativa + 1})")
            asyncio.run(_loop(ao_vivo))
            log("loop terminou sem excecao — encerrando")
            return 0
        except KeyboardInterrupt:
            log("encerrado pelo operador (Ctrl+C)")
            return 0
        except Exception as e:
            tentativa += 1
            log_excecao("loop principal", e)
            log(f"reconectando em {espera}s (queda #{tentativa})")
            try:
                import time
                time.sleep(espera)
            except KeyboardInterrupt:
                log("encerrado pelo operador durante a espera")
                return 0
            espera = min(espera * 2, 300)  # teto de 5 min


if __name__ == "__main__":
    sys.exit(main())
