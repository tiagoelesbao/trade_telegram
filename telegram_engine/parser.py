"""
telegram_engine.parser — extrai sinais acionaveis de mensagens de canais
=========================================================================
Motor SEPARADO do pipeline ICT. Nao importa nem altera nada de scripts/.

DOUTRINA: o parser e' RIGOROSO A PONTO DE REJEITAR, nunca adivinha.
Uma mensagem ambigua vira `None` + motivo. E' melhor perder sinal do que
mandar ordem errada — o custo dos dois erros nao e' simetrico.

Formatos reais observados em 07/08/2026 (@anabelsignals, @elitetrading_signals):

  ESTRUTURADO (Elite):
      AUD/USD SIGNAL
      Entry Level: 0.703
      Target Level: 0.704
      Stop Loss: 0.702

  NARRATIVO com SL (Anabel):
      AUDJPY Trading Opportunity! BUY!
      The price is coiling around a solid key level - 111.15
      Bias - Bullish
      Goal - 111.27
      My Stop Loss - 111.07
      #AUDJPY

  NARRATIVO sem SL (Anabel) -> SL estimado a partir do TP:
      USDCAD My Opinion! BUY!
      The instrument tests an important psychological level 1.4012
      Target - 1.4038
      #USDCAD

  MULTI-TP (formato "NOW"):
      XAUUSD BUY NOW 3352
      Sl : 3344
      Tp : 3360 / Tp : 3380 / ...

ARMADILHA REAL ENCONTRADA: uma mensagem trazia "EURUSD" no texto e "#EURNZD"
na hashtag (erro de copy-paste do autor). Operar o par errado e' o pior erro
possivel, entao conflito texto-vs-hashtag REJEITA a mensagem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

# ── Simbolos ───────────────────────────────────────────────────────────────────
# Confirmados no broker (07/08/2026). digits/contract diferem: XAUUSD tem 2
# digits e contract 100; pares JPY tem 3 digits. O sizing NAO pode assumir 5.
SIMBOLOS_CONHECIDOS = {
    "EURUSD", "GBPUSD", "USDCAD", "USDCHF", "NZDUSD", "USDJPY", "AUDUSD",
    "AUDJPY", "EURAUD", "CHFJPY", "EURNZD", "GBPJPY", "EURJPY", "AUDNZD",
    "AUDCAD", "CADJPY", "NZDJPY", "GBPAUD", "GBPCAD", "GBPCHF", "EURGBP",
    "EURCAD", "EURCHF", "NZDCAD", "NZDCHF", "AUDCHF", "CADCHF", "USDSGD",
    "GBPNZD", "AUDNZD", "NZDCHF", "CADCHF", "GBPSGD", "EURSGD", "USDMXN",
    "USDZAR", "USDTRY", "USDSEK", "USDNOK", "NZDJPY", "SGDJPY",
    "XAUUSD", "XAGUSD",
}

# "AUD/USD" -> "AUDUSD"; "GOLD" -> "XAUUSD"
_ALIASES = {"GOLD": "XAUUSD", "XAU": "XAUUSD", "SILVER": "XAGUSD", "XAG": "XAGUSD"}

# Frases que marcam a mensagem como NAO acionavel (marketing / relato de
# resultado). Precisam ser ESPECIFICAS: a 1a versao continha "subscribe" solto
# e rejeitava sinais legitimos, porque o Anabel abre toda mensagem com
# "My dear subscribers". Palavra solta e' frágil — usar a frase inteira.
_NAO_ACIONAVEL = (
    "net pips", "you would make", "would have made", "making real cash",
    "join vip", "vip results", "pips with", "profit with", "past free signals",
    "start making money", "moved as i", "check the result",
)

# "(forecast)" / "My Opinion" — o proprio autor marca como opiniao, nao ordem.
_MARCADORES_FORECAST = ("forecast", "my opinion", "opinion!")

# Teto de sanidade: distancia SL/TP como fracao do proprio preco. Forex
# intraday raramente passa de 2-3%; 5% ja e' folga larga. Serve para pegar
# erro de digitacao do autor (ver caso GBPNZD 07/08/2026).
MAX_RISCO_RELATIVO = 0.05
MAX_ALVO_RELATIVO = 0.10

_DIR_BUY = ("buy", "long", "bullish", "compra")
_DIR_SELL = ("sell", "short", "bearish", "venda")


@dataclass
class SinalTelegram:
    """Sinal acionavel extraido de uma mensagem."""
    symbol: str
    side: str                     # 'BUY' | 'SELL'
    entry: Optional[float]        # None = a mercado
    sl: float
    tps: list                     # ordenados na direcao do trade
    canal: str = ""
    msg_id: Optional[int] = None
    sl_estimado: bool = False     # True => SL NAO veio do autor (ver estimar_sl)
    tp_estimado: bool = False     # True => alvo NAO veio do autor
    rr: Optional[float] = None    # RR do 1o TP (telemetria; nao e' gate aqui)
    bruto: str = ""
    avisos: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol, "side": self.side, "entry": self.entry,
            "sl": self.sl, "tps": list(self.tps), "canal": self.canal,
            "msg_id": self.msg_id, "sl_estimado": self.sl_estimado,
            "tp_estimado": self.tp_estimado,
            "rr": self.rr, "avisos": list(self.avisos),
        }


class Rejeicao(Exception):
    """Mensagem nao vira ordem. `motivo` e' o rotulo para telemetria."""

    def __init__(self, motivo: str, detalhe: str = ""):
        self.motivo = motivo
        self.detalhe = detalhe
        super().__init__(f"{motivo}: {detalhe}" if detalhe else motivo)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _normaliza_symbol(bruto: str) -> Optional[str]:
    s = re.sub(r"[^A-Z]", "", (bruto or "").upper())
    s = _ALIASES.get(s, s)
    return s if s in SIMBOLOS_CONHECIDOS else None


def _simbolos_no_texto(texto: str) -> list:
    """Simbolos citados no corpo (fora de hashtags), em ordem de aparicao."""
    sem_tags = re.sub(r"#\w+", " ", texto)
    achados = []
    # "AUD/USD" e "AUDUSD"
    for m in re.finditer(r"\b([A-Z]{3})\s*/\s*([A-Z]{3})\b|\b([A-Z]{6})\b|\b(GOLD|SILVER|XAU|XAG)\b",
                         sem_tags.upper()):
        bruto = (m.group(1) or "") + (m.group(2) or "") if m.group(1) else (m.group(3) or m.group(4))
        s = _normaliza_symbol(bruto)
        if s and s not in achados:
            achados.append(s)
    return achados


def _simbolos_nas_hashtags(texto: str) -> list:
    achados = []
    for m in re.finditer(r"#(\w+)", texto):
        s = _normaliza_symbol(m.group(1))
        if s and s not in achados:
            achados.append(s)
    return achados


def _numeros_apos(texto: str, rotulos: tuple) -> list:
    """
    Numeros que aparecem depois de um dos rotulos, na MESMA linha.
    Ancorar por rotulo (e nao varrer numeros soltos) evita capturar
    "1%", "4H", "+302 pips" e outros ruidos.
    """
    # Percorre TODOS os rotulos presentes na linha, sem parar no primeiro.
    # Motivo: um rotulo pode aparecer DEPOIS do numero — em "the market is
    # trading on 1.1500 pivot level", parar em "pivot level" nao acha nada,
    # porque o valor esta antes dele. Colher de todos e' mais robusto do que
    # depender da ordem da tupla.
    saida = []
    for linha in texto.splitlines():
        baixa = linha.lower()
        for rot in rotulos:
            if rot not in baixa:
                continue
            trecho = baixa.split(rot, 1)[1]
            for m in re.finditer(r"(\d+(?:[.,]\d+)?)", trecho):
                try:
                    v = float(m.group(1).replace(",", "."))
                except ValueError:
                    continue
                if v not in saida:
                    saida.append(v)
    return saida


def _detecta_lado(texto: str) -> Optional[str]:
    baixa = texto.lower()
    # prioriza a forma imperativa ("BUY!", "SELL!", "BUY NOW")
    for pat, lado in ((r"\bbuy\b", "BUY"), (r"\bsell\b", "SELL"),
                      (r"\blong\b", "BUY"), (r"\bshort\b", "SELL")):
        if re.search(pat, baixa):
            return lado
    if any(p in baixa for p in _DIR_BUY):
        return "BUY"
    if any(p in baixa for p in _DIR_SELL):
        return "SELL"
    return None


def estimar_sl(entry: float, tp: float, side: str, rr_alvo: float = 1.0) -> float:
    """
    SL estimado quando o autor NAO informou.

    ⚠️ Isto NAO e' o sinal do autor — e' uma suposicao nossa com o nome dele.
    Por isso o sinal sai marcado com `sl_estimado=True`: permite medir depois,
    separadamente, se os sinais COM SL proprio pagaram melhor que os estimados.

    Regra: espelha a distancia do TP na direcao oposta (rr_alvo=1.0 => 1:1).
    """
    dist = abs(tp - entry) * rr_alvo
    return entry - dist if side == "BUY" else entry + dist


def estimar_tp(entry: float, sl: float, side: str, rr_alvo: float = 1.5) -> float:
    """
    TP estimado quando o autor informou SL mas nao o alvo.
    Projeta `rr_alvo` vezes o risco na direcao do trade.
    """
    dist = abs(entry - sl) * rr_alvo
    return entry + dist if side == "BUY" else entry - dist


def pip_de(preco: float) -> float:
    """
    Tamanho do pip inferido da ORDEM DE GRANDEZA do preco.

    Heuristica usada apenas quando o sinal nao traz NEM SL NEM TP e nao ha
    instancia do MT5 a mao (o executor, que tem `symbol_info`, refina depois).
      >= 1000  -> ouro/indices   (XAUUSD ~3352)   pip 0.1
      >= 50    -> pares JPY, prata (111.15, 58.6) pip 0.01
      senao    -> majors          (1.4012)        pip 0.0001
    """
    p = abs(preco)
    if p >= 1000:
        return 0.1
    if p >= 50:
        return 0.01
    return 0.0001


def estimar_sl_e_tp(entry: float, side: str, sl_pips: float = 20.0,
                    rr_alvo: float = 1.5, pip: float = None) -> tuple:
    """
    Ambos estimados: o autor deu so a direcao e o nivel de entrada.

    ⚠️ E' a estimativa MAIS FRACA das tres — nada aqui vem do autor, so o par,
    o lado e o nivel. Sai com `sl_estimado=True` e aviso proprio.
    Decisao do operador (07/08/2026): preferir estimar a descartar o sinal.
    """
    pip = pip or pip_de(entry)
    dist_sl = sl_pips * pip
    sl = entry - dist_sl if side == "BUY" else entry + dist_sl
    return sl, estimar_tp(entry, sl, side, rr_alvo)


# ── Parser ─────────────────────────────────────────────────────────────────────

def parse(texto: str, canal: str = "", msg_id: int = None,
          rr_sl_estimado: float = 1.0, permitir_sl_estimado: bool = True,
          simbolos_permitidos: set = None, rr_tp_estimado: float = 1.5,
          sl_pips_estimado: float = 20.0) -> SinalTelegram:
    """
    Extrai um SinalTelegram do texto. Levanta `Rejeicao` quando nao e' acionavel.

    `simbolos_permitidos`: whitelist do motor Telegram (independente do
    `symbols` do config ICT — sao duas estrategias distintas).
    `rr_sl_estimado`  : ao faltar SL, distancia = rr x |TP - entry|.
    `rr_tp_estimado`  : ao faltar TP, distancia = rr x |entry - SL|.
    `sl_pips_estimado`: ao faltar SL E TP, SL a N pips do entry.
    """
    if not texto or not texto.strip():
        raise Rejeicao("vazio")

    baixa = texto.lower()

    # 1) marketing / resultados
    for frase in _NAO_ACIONAVEL:
        if frase in baixa:
            raise Rejeicao("nao_acionavel", frase)

    # 2) simbolo — texto vs hashtag (a armadilha do EURUSD/#EURNZD)
    no_texto = _simbolos_no_texto(texto)
    nas_tags = _simbolos_nas_hashtags(texto)
    if not no_texto and not nas_tags:
        raise Rejeicao("sem_simbolo")
    if no_texto and nas_tags and no_texto[0] != nas_tags[0]:
        raise Rejeicao("conflito_simbolo", f"texto={no_texto[0]} hashtag={nas_tags[0]}")
    symbol = no_texto[0] if no_texto else nas_tags[0]

    if simbolos_permitidos is not None and symbol not in simbolos_permitidos:
        raise Rejeicao("simbolo_nao_permitido", symbol)

    # 3) niveis (ANTES do lado: o Elite nao escreve BUY/SELL — a direcao esta
    #    implicita na geometria, e so da p/ inferir com os numeros na mao)
    sls = _numeros_apos(texto, ("stop loss", "stoploss", "sl :", "sl:", "my stop"))
    tps = _numeros_apos(texto, ("target level", "target -", "target:", "target :",
                                "goal -", "goal:", "goal :", "tp :", "tp:", "take profit"))
    entradas = _numeros_apos(texto, ("entry level", "entry:", "entry :", "entry -",
                                     "buy now", "sell now", "key level -",
                                     "psychological level", "pivot level",
                                     "trading on", "coiling around"))

    entry = entradas[0] if entradas else None
    eh_forecast = any(m in baixa for m in _MARCADORES_FORECAST)

    # 4) lado — explicito, ou inferido da geometria.
    # Caso real (@elitetrading_signals): "AUD/USD SIGNAL / Entry 0.703 /
    # Target 0.704 / Stop Loss 0.702" nao traz BUY nem SELL. A direcao e'
    # inequivoca pelos niveis: TP acima e SL abaixo da entrada => BUY.
    side = _detecta_lado(texto)
    if side is None:
        if entry is None or not sls or not tps:
            raise Rejeicao("sem_direcao")
        if tps[0] > entry and sls[0] < entry:
            side = "BUY"
        elif tps[0] < entry and sls[0] > entry:
            side = "SELL"
        else:
            raise Rejeicao("sem_direcao", "geometria ambigua")

    # 5) COMPLETAR NIVEIS FALTANTES
    # Decisao do operador (07/08/2026): "sinais que vierem sem SL ou TP, o
    # engine devera resolver isso definindo SL e TP condizentes ao entry".
    # Tres casos, em ordem crescente de "quanto e' suposicao nossa":
    #   a) falta SL      -> espelha o TP           (sl_estimado)
    #   b) falta TP      -> projeta rr do risco    (tp_estimado)
    #   c) faltam os 2   -> SL por pips + TP por rr (os dois marcados)
    # Tudo fica MARCADO: e' o que permite medir depois se os sinais completos
    # do autor pagaram melhor que os que nos completamos.
    # `permitir_sl_estimado=False` volta ao modo conservador (descarta).
    sl_estimado = tp_estimado = False

    if sls and tps:
        sl = sls[0]
    elif not permitir_sl_estimado:
        raise Rejeicao("forecast_sem_sl" if eh_forecast else
                       ("sem_sl" if not sls else "sem_tp"))
    elif entry is None:
        raise Rejeicao("sem_entry_para_estimar")
    elif sls and not tps:                       # (b) tem SL, falta alvo
        sl = sls[0]
        tps = [estimar_tp(entry, sl, side, rr_tp_estimado)]
        tp_estimado = True
    elif tps and not sls:                       # (a) tem alvo, falta SL
        sl = estimar_sl(entry, tps[0], side, rr_sl_estimado)
        sl_estimado = True
    else:                                       # (c) so entry + direcao
        sl, tp = estimar_sl_e_tp(entry, side, sl_pips_estimado, rr_tp_estimado)
        tps = [tp]
        sl_estimado = tp_estimado = True

    # 6) coerencia geometrica — pega numero capturado do lugar errado
    ref = entry if entry is not None else (sl + tps[0]) / 2.0
    if side == "BUY":
        if sl >= ref:
            raise Rejeicao("geometria_invalida", f"BUY com SL {sl} >= entry {ref}")
        tps = sorted(t for t in tps if t > ref)
    else:
        if sl <= ref:
            raise Rejeicao("geometria_invalida", f"SELL com SL {sl} <= entry {ref}")
        tps = sorted((t for t in tps if t < ref), reverse=True)
    if not tps:
        raise Rejeicao("tp_do_lado_errado")

    # 6b) SANIDADE DO RISCO — achado na verificacao do operador (07/08/2026):
    # um sinal real trazia "GBPNZD BUY entry 2.2859 / TP 2.2920 / SL 1.4066".
    # A geometria e' formalmente valida (SL abaixo do entry num BUY), entao a
    # checagem anterior deixava passar — mas o risco seria ~385x o alvo.
    # Erro de digitacao do autor produz numero coerente em forma e absurdo em
    # magnitude; a defesa e' comparar a distancia com o proprio preco.
    if entry is not None and entry > 0:
        risco_rel = abs(entry - sl) / entry
        if risco_rel > MAX_RISCO_RELATIVO:
            raise Rejeicao("sl_absurdo",
                           f"SL a {100*risco_rel:.1f}% do entry "
                           f"(entry={entry} sl={sl}) — provavel erro do autor")
        alvo_rel = abs(tps[0] - entry) / entry
        if alvo_rel > MAX_ALVO_RELATIVO:
            raise Rejeicao("tp_absurdo",
                           f"TP a {100*alvo_rel:.1f}% do entry")

    rr = None
    if entry is not None and abs(entry - sl) > 0:
        rr = round(abs(tps[0] - entry) / abs(entry - sl), 2)

    avisos = []
    if sl_estimado and tp_estimado:
        avisos.append(f"SL e TP AMBOS estimados (sl={sl_pips_estimado}p, "
                      f"rr={rr_tp_estimado}) — autor deu so entry e direcao")
    elif sl_estimado:
        avisos.append(f"SL estimado (rr={rr_sl_estimado}) — autor nao informou")
    elif tp_estimado:
        avisos.append(f"TP estimado (rr={rr_tp_estimado}) — autor nao informou alvo")
    if eh_forecast:
        avisos.append("autor marcou como forecast/opiniao")
    if len(nas_tags) > 1 or len(no_texto) > 1:
        avisos.append(f"varios simbolos citados: texto={no_texto} tags={nas_tags}")

    return SinalTelegram(
        symbol=symbol, side=side, entry=entry, sl=sl, tps=tps,
        canal=canal, msg_id=msg_id, sl_estimado=sl_estimado,
        tp_estimado=tp_estimado, rr=rr,
        bruto=texto, avisos=avisos,
    )
