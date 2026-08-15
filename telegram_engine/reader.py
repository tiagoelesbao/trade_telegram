"""
telegram_engine.reader — le mensagens dos canais via Telethon
==============================================================
Usa a Client API (conta de usuario), nao a Bot API: bots nao leem mensagens de
canais de terceiros. Por isso e' necessario o par api_id/api_hash de
my.telegram.org e um login unico que gera o arquivo de sessao.

⚠️ SEGURANCA
  - `.session` guarda a autorizacao da SUA conta. Ele e' gitignored e NAO deve
    ser copiado para lugar nenhum. Quem tem o arquivo age como voce no Telegram.
  - Este modulo so LE. Nao envia, nao entra em canal, nao reage, nao apaga.

⚠️ PRIMEIRO LOGIN — precisa ser feito PELO OPERADOR, uma unica vez:
      python -m telegram_engine.reader --login
  O Telegram manda um codigo no app; digite no proprio terminal. O codigo nao
  passa por aqui e nao deve ser colado em chat.

Depois disso:
      python -m telegram_engine.reader --tail        # escuta ao vivo
      python -m telegram_engine.reader --historico 200
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone

_AQUI = os.path.dirname(os.path.abspath(__file__))
_PKG_PAI = os.path.dirname(_AQUI)
sys.path.insert(0, _PKG_PAI)

from dotenv import load_dotenv

_ROOT = os.path.dirname(os.path.dirname(_PKG_PAI))
load_dotenv(os.path.join(_ROOT, ".env"))

from telegram_engine.parser import Rejeicao, parse

API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")

SESSION = os.path.join(_AQUI, "data", "telegram_reader.session")
SAIDA_DIR = os.path.join(_PKG_PAI, "data", "telegram")

CANAIS = ["anabelsignals", "elitetrading_signals"]


def _garante_dirs():
    os.makedirs(os.path.dirname(SESSION), exist_ok=True)
    os.makedirs(SAIDA_DIR, exist_ok=True)


def _cliente():
    from telethon import TelegramClient
    if not API_ID or not API_HASH:
        print("TELEGRAM_API_ID / TELEGRAM_API_HASH ausentes no .env")
        print("Gere em https://my.telegram.org -> API development tools")
        sys.exit(2)
    _garante_dirs()
    return TelegramClient(SESSION, int(API_ID), API_HASH)


def _registra(evento: dict, arquivo: str):
    """Append JSONL em data/telegram/. Fail-open: log nunca derruba o reader."""
    try:
        _garante_dirs()
        caminho = os.path.join(SAIDA_DIR, arquivo)
        with open(caminho, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def processa(texto: str, canal: str, msg_id: int, quando: datetime,
             tem_midia: bool = False, **kw) -> dict:
    """
    Roda o parser e registra o resultado — inclusive as REJEICOES.

    Registrar rejeicao e' tao importante quanto registrar sinal: e' assim que se
    descobre, depois, quanto o parser esta deixando passar por engano e quais
    formatos novos apareceram.
    """
    dia = datetime.now(timezone.utc).strftime("%Y%m%d")
    base = {
        "canal": canal, "msg_id": msg_id,
        "quando_utc": quando.isoformat() if quando else None,
        "recebido_utc": datetime.now(timezone.utc).isoformat(),
        "tem_midia": tem_midia,
        "texto": texto,
    }
    try:
        s = parse(texto, canal=canal, msg_id=msg_id, **kw)
    except Rejeicao as e:
        base.update({"aceito": False, "motivo": e.motivo, "detalhe": e.detalhe})
        _registra(base, f"rejeitados_{dia}.jsonl")
        return base

    base.update({"aceito": True, "sinal": s.to_dict()})
    _registra(base, f"sinais_{dia}.jsonl")
    return base


async def _login():
    cli = _cliente()
    print("Conectando... o Telegram vai enviar um codigo para o seu app.")
    print("Digite o codigo AQUI NESTE TERMINAL (nao cole em chat nenhum).\n")
    await cli.start()
    eu = await cli.get_me()
    print(f"\nAutenticado como: {eu.first_name} (@{eu.username})")
    print(f"Sessao salva em: {SESSION}")
    print("\nCanais acessiveis:")
    for c in CANAIS:
        try:
            ent = await cli.get_entity(c)
            print(f"  OK  @{c:<26} {getattr(ent, 'title', '')}")
        except Exception as e:
            print(f"  ERRO @{c:<26} {type(e).__name__}: {str(e)[:60]}")
    await cli.disconnect()


async def _historico(limite: int, **kw):
    cli = _cliente()
    await cli.start()
    print(f"Lendo ate {limite} mensagens de cada canal...\n")
    tot = ok = 0
    motivos = {}
    for canal in CANAIS:
        n_canal = ok_canal = 0
        try:
            async for msg in cli.iter_messages(canal, limit=limite):
                texto = msg.message or ""
                if not texto.strip():
                    continue
                r = processa(texto, canal, msg.id, msg.date,
                             tem_midia=bool(msg.media), **kw)
                n_canal += 1
                if r.get("aceito"):
                    ok_canal += 1
                else:
                    motivos[r["motivo"]] = motivos.get(r["motivo"], 0) + 1
        except Exception as e:
            print(f"  @{canal}: ERRO {type(e).__name__}: {str(e)[:70]}")
            continue
        tot += n_canal
        ok += ok_canal
        pct = (100 * ok_canal / n_canal) if n_canal else 0
        print(f"  @{canal:<24} {n_canal:>4} msgs -> {ok_canal:>3} sinais ({pct:.0f}%)")

    print(f"\nTOTAL: {tot} mensagens -> {ok} sinais acionaveis "
          f"({100*ok/max(tot,1):.0f}%)")
    if motivos:
        print("\nmotivos de rejeicao:")
        for m, n in sorted(motivos.items(), key=lambda x: -x[1]):
            print(f"  {m:<26}{n:>5}")
    print(f"\nsaida: {SAIDA_DIR}")
    await cli.disconnect()


async def _tail(**kw):
    from telethon import events
    cli = _cliente()
    await cli.start()
    print(f"Escutando {len(CANAIS)} canais. Ctrl+C para sair.\n")

    @cli.on(events.NewMessage(chats=CANAIS))
    async def _handler(ev):
        texto = ev.message.message or ""
        if not texto.strip():
            return
        # `username` EXISTE mas pode ser None (canal sem @publico). getattr com
        # default so cobre atributo AUSENTE — dai o `or "?"`, senao o
        # f-string {canal:<22} levanta TypeError e derruba o handler.
        canal = getattr(ev.chat, "username", None) or "?"
        r = processa(texto, canal, ev.message.id, ev.message.date,
                     tem_midia=bool(ev.message.media), **kw)
        ts = datetime.now().strftime("%H:%M:%S")
        if r.get("aceito"):
            s = r["sinal"]
            marca = " [SL estimado]" if s["sl_estimado"] else ""
            print(f"[{ts}] SINAL  @{canal} {s['symbol']} {s['side']} "
                  f"entry={s['entry']} sl={s['sl']} tp={s['tps'][:2]} "
                  f"rr={s['rr']}{marca}")
        else:
            print(f"[{ts}] skip   @{canal} {r['motivo']}"
                  f"{' (' + r['detalhe'] + ')' if r.get('detalhe') else ''}")

    await cli.run_until_disconnected()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="autenticacao inicial")
    ap.add_argument("--tail", action="store_true", help="escuta ao vivo")
    ap.add_argument("--historico", type=int, metavar="N",
                    help="le as ultimas N mensagens de cada canal")
    ap.add_argument("--rr-sl-estimado", type=float, default=1.0)
    ap.add_argument("--sem-sl-estimado", action="store_true",
                    help="descarta sinal sem SL em vez de estimar")
    args = ap.parse_args()

    kw = {"rr_sl_estimado": args.rr_sl_estimado,
          "permitir_sl_estimado": not args.sem_sl_estimado}

    if args.login:
        asyncio.run(_login())
    elif args.historico:
        asyncio.run(_historico(args.historico, **kw))
    elif args.tail:
        asyncio.run(_tail(**kw))
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
