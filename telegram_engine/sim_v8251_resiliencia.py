"""
sim v8.25.1 — Resiliencia do motor Telegram
============================================
Origem: 14/08/2026. O operador ligou o modo AO VIVO e relatou tres sintomas:
"algumas vezes deu erro", "outras crashou encerrando o terminal", e
"nao sei se registros estao ficando nos logs".

Eram tres defeitos distintos:

1. FILLING MODE FIXO. `type_filling: ORDER_FILLING_IOC` hardcoded. O modo
   aceito varia POR SIMBOLO e `symbol_info.filling_mode` e' MASCARA DE BITS.
   Medido na conta: AUDNZD/AUDJPY/EURUSD tem mask=1 (so FOK) -> `retcode 10030
   Unsupported filling mode`; NZDUSD/GBPAUD tem mask=3 (FOK+IOC) -> passavam.
   Isso explica exatamente quais sinais executaram e quais nao.

2. SEM SUPERVISOR. `asyncio.run(_loop())` era chamado UMA vez; qualquer excecao
   em `run_until_disconnected` (rede, reset do Telegram, sqlite da .session)
   subia e matava o processo.

3. SEM LOG EM DISCO. Tudo ia so para o console — quando a janela morria, a
   evidencia morria junto. Por isso nao havia o que investigar.

Rodar: python -m telegram_engine.sim_v8251_resiliencia
"""

import ast
import os
import sys

_AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_AQUI))


def _src(nome):
    with open(os.path.join(_AQUI, nome), encoding="utf-8") as fh:
        return fh.read()


class _FakeMT5:
    """So as constantes — os testes de ordenacao nao precisam do terminal."""
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2


class _Info:
    def __init__(self, mask):
        self.filling_mode = mask


def test_1_mask_1_tenta_fok_primeiro():
    """
    O caso real: AUDNZD e AUDJPY tem mask=1 (so FOK) e o executor mandava IOC.
    Dois sinais perdidos com retcode 10030.
    """
    from telegram_engine.executor import _modos_de_filling
    ordem = _modos_de_filling(_FakeMT5, _Info(1))
    assert ordem[0] == _FakeMT5.ORDER_FILLING_FOK, \
        "mask=1 (so FOK) tem de tentar FOK primeiro"


def test_2_mask_2_tenta_ioc_primeiro():
    from telegram_engine.executor import _modos_de_filling
    ordem = _modos_de_filling(_FakeMT5, _Info(2))
    assert ordem[0] == _FakeMT5.ORDER_FILLING_IOC, \
        "mask=2 (so IOC) tem de tentar IOC primeiro"


def test_3_modos_nao_anunciados_viram_fallback_e_nao_sumem():
    """
    A mascara nem sempre reflete o que a conta aceita. Descartar o modo nao
    anunciado transformaria um 10030 recuperavel em sinal perdido.
    """
    from telegram_engine.executor import _modos_de_filling
    ordem = _modos_de_filling(_FakeMT5, _Info(1))
    assert _FakeMT5.ORDER_FILLING_IOC in ordem, "IOC sumiu da lista de fallback"
    assert _FakeMT5.ORDER_FILLING_RETURN in ordem, "RETURN sumiu"
    assert len(set(ordem)) == 3, f"todos os modos devem aparecer 1x: {ordem}"


def test_4_mask_degenerada_nao_explode():
    from telegram_engine.executor import _modos_de_filling
    for mask in (0, None, "lixo", -1):
        ordem = _modos_de_filling(_FakeMT5, _Info(mask))
        assert len(ordem) >= 3, f"mask={mask!r} deixou a lista curta: {ordem}"


def test_5_so_o_10030_faz_retentar():
    """
    Retentar com outro filling apos recusa de MERITO (margem, mercado fechado,
    preco invalido) so repetiria o mesmo erro — e, pior, poderia duplicar ordem
    se o retcode fosse ambiguo.
    """
    src = _src("executor.py")
    ini = src.index("ultimo = None")
    fim = src.index("def _modos_de_filling")
    corpo = src[ini:fim]
    assert "10030" in corpo, "o loop nao distingue 10030 de recusa de merito"
    assert "if r.retcode != 10030" in corpo, \
        "falta o early-return para retcodes que nao sejam filling"


def test_6_supervisor_reconecta_em_vez_de_morrer():
    src = _src("engine.py")
    ini = src.index("def main(")
    corpo = src[ini:]
    assert "while True" in corpo, "sem laco de supervisao — o processo ainda morre"
    assert "except Exception" in corpo, "excecao generica nao capturada no main"
    assert "log_excecao" in corpo, "crash sem traceback em disco"


def test_7_backoff_tem_teto():
    """Backoff sem teto viraria uma espera de horas apos varias quedas."""
    src = _src("engine.py")
    assert "min(espera * 2" in src, "backoff sem teto"


def test_8_ctrl_c_ainda_encerra():
    """
    O supervisor NAO pode sequestrar o Ctrl+C — inclusive durante a espera do
    backoff, que e' onde o operador mais tenta sair.
    """
    src = _src("engine.py")
    ini = src.index("def main(")
    corpo = src[ini:]
    assert corpo.count("KeyboardInterrupt") >= 2, \
        "Ctrl+C tem de encerrar no loop E durante a espera do backoff"


def test_9_log_em_disco_existe_e_e_fail_open():
    src = _src("engine.py")
    assert "def log(" in src and "def log_excecao(" in src, "helpers de log ausentes"
    ini = src.index("def log(")
    fim = src.index("def _banner")
    corpo = src[ini:fim]
    assert corpo.count("except Exception") >= 2, \
        "log tem de ser fail-open — logar nunca pode derrubar o motor"
    assert "traceback" in src, "crash sem traceback nao e' investigavel"


def test_10_fluxo_de_sinais_vai_para_disco():
    """
    O sintoma relatado foi 'nao sei se registros estao ficando nos logs'.
    Sinal, skip e resultado de ordem TEM de ir para arquivo, nao so console.
    """
    src = _src("engine.py")
    ini = src.index("async def _processa_msg")
    fim = src.index("await cli.run_until_disconnected")
    corpo = src[ini:fim]
    assert "log(f\"SINAL" in corpo, "SINAL nao vai para o log em disco"
    assert "log(f\"skip" in corpo, "skip nao vai para o log em disco"
    assert "print(" not in corpo, \
        "ainda ha print() cru no fluxo — some quando a janela morre"


def test_11_nao_derruba_o_mt5_dos_outros_processos():
    """
    Este motor divide o terminal MT5 com bot/war_room/exit. `mt5.shutdown()`
    na saida dele e' risco desnecessario para os outros tres.
    """
    # Por AST, nao por texto: a versao textual casava com o proprio comentario
    # que explica por que a chamada foi removida.
    tree = ast.parse(_src("engine.py"))
    chamadas = [n for n in ast.walk(tree)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "shutdown"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "mt5"]
    assert not chamadas, \
        "mt5.shutdown() de volta no motor Telegram — risco para bot/WR/exit"


def test_12_dry_run_continua_sendo_o_default():
    """
    O operador ligou o AO VIVO conscientemente via FULL_START. O default do
    codigo continua dry-run, e --ao-vivo segue exigindo a segunda flag.
    """
    src = _src("engine.py")
    tree = ast.parse(src)
    assert "confirmo_risco_real" in src, "guarda de duas chaves removida"
    assert "if ao_vivo and not args.confirmo_risco_real" in src, \
        "--ao-vivo deixou de exigir --confirmo-risco-real"
    assert tree is not None


def test_13_so_executa_sinal_completo():
    """
    v8.25.2 — diretiva do operador: entry, SL e TP tem de vir DO AUTOR.
    Estimar qualquer um e' nossa aposta sobre a intencao de outra pessoa.
    """
    import yaml
    with open(os.path.join(_AQUI, "config_telegram.yaml"), encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh) or {}
    assert (cfg.get("filtros") or {}).get("exigir_sinal_completo") is True, \
        "exigir_sinal_completo desligado"

    src = _src("executor.py")
    # o gate vive em valida(), nao em executa() — executa() so a chama
    corpo = src[src.index("def valida("):src.index("def executa(")]
    assert "sl_estimado" in corpo and "tp_estimado" in corpo, \
        "o gate tem de checar SL E TP estimados, nao so o SL"
    assert "sinal_incompleto" in corpo, "falta o motivo nomeado para o log"
    assert "exigir_sinal_completo" in corpo, "gate sem a flag de config"
    # e executa() precisa mesmo passar por valida(), senao o gate e' decorativo
    assert "valida(" in src[src.index("def executa("):], \
        "executa() nao chama valida() — o gate ficaria decorativo"


def test_14_sinal_incompleto_ainda_e_registrado():
    """
    O gate fica na EXECUCAO, nao no parser. Se o parser barrasse, o sinal
    incompleto sumiria de ordens_*.jsonl e perderiamos exatamente a amostra
    que dira, daqui a um mes, se a diretiva esta certa.
    """
    src = _src("engine.py")
    ini = src.index("s = parse(")
    fim = src.index("except Rejeicao")
    corpo = src[ini:fim]
    assert "exigir_sinal_completo" in _src("engine.py"), \
        "engine nao conhece a flag — parser continuaria barrando antes"
    assert "True if _completo" in corpo, \
        "com exigir_sinal_completo ligado, o parser tem de ficar permissivo"


def main():
    print("=" * 64)
    print("v8.25.1 - Resiliencia do motor Telegram")
    print("=" * 64)
    tests = [v for k, v in globals().items() if k.startswith("test_")]
    tests.sort(key=lambda f: int(f.__name__.split("_")[1]))
    total = len(tests)
    try:
        for i, t in enumerate(tests, 1):
            t()
            print(f"  OK {i:2d}/{total} - {t.__name__.split('_', 2)[-1].replace('_', ' ')}")
        print(f"\nRESULTADO: {total}/{total} PASSED")
        return 0
    except AssertionError as e:
        print(f"\nFALHA: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
