# trade_telegram

Motor autônomo que lê sinais de canais do Telegram, valida e executa no
MetaTrader 5.

**➡️ Para instalar em um PC novo: [`docs/INSTALACAO.md`](docs/INSTALACAO.md)**

---

## O que é

```
canais Telegram → parser → validação → MT5 (magic 778899)
```

Estratégia **independente**, extraída de um sistema de trading ICT maior para
rodar isolada, com conta própria. Não compartilha código, estado nem posições com
aquele sistema.

A **saída** é o SL/TP nativo da própria ordem, que veio do sinal. Não há gestão
ativa: sem parcial, sem trailing, sem breakeven. Um estudo dedicado mediu MFE
mediano de **0,75R** nestes sinais — não há dinheiro na mesa que justifique
gestão, ao contrário da estratégia ICT (MFE +4,25R), onde ela paga.

## Status honesto

> O backtest de 90 sinais destes canais deu **E[R] ≈ 0 antes de spread**
> (n=76, IC95 cruzando zero). **Não há evidência de edge.**

O modo padrão é **dry-run** por causa disso. `--ao-vivo` exige uma segunda flag,
`--confirmo-risco-real`, deliberadamente incômoda.

Um viés vale registro: uma primeira versão do backtest deu **+0,161** de E[R] e o
resultado se inverteu para **−0,023** quando se descobriu que `copy_rates_range`
do MT5 **pergunta em UTC e responde em UTC+3** — o teste lia o preço 3 horas
depois de cada sinal. Se for mexer no backtest, use `copy_rates_from_pos`.

## Estrutura

```
telegram_engine/
  engine.py       loop principal + supervisor de reconexão + log em disco
  reader.py       cliente Telethon
  parser.py       texto livre → sinal estruturado (rejeição-primeiro)
  executor.py     validação + envio ao MT5
  config_telegram.yaml
  sim_*.py        audits (rodar antes de operar)
  backtest_sinais.py, testar_gestao.py, exportar_*.py
mql5/             indicadores que plotam os sinais no gráfico
docs/INSTALACAO.md
```

## Uso rápido

```bash
python -m telegram_engine.engine                            # dry-run
python -m telegram_engine.engine --ao-vivo --confirmo-risco-real
python -m telegram_engine.sim_telegram_parser               # 16/16
python -m telegram_engine.sim_v8251_resiliencia             # 14/14
```

## Decisões de projeto que não são óbvias

- **Parser rejeição-primeiro.** Só aceita o que entende sem ambiguidade. Um guard
  de risco relativo (5%) pega números absurdos — apareceu um sinal com entrada
  2,2859 e SL 1,4066, 38,5% de distância.
- **Só executa sinal completo.** Entry, SL e TP têm que vir do autor. Estimar
  qualquer um é apostar sobre a intenção de outra pessoa. No histórico, 77% dos
  sinais são completos.
- **O gate de completude fica na execução, não no parser.** O sinal incompleto
  continua sendo registrado em `ordens_*.jsonl` com o motivo — é o que permite
  medir depois o que se deixou de operar. Barrar no parser jogaria fora a amostra.
- **Filling mode negociado por símbolo.** `symbol_info.filling_mode` é máscara de
  bits, não valor. IOC fixo custou dois sinais com `retcode 10030` em símbolos
  que só aceitam FOK.
- **XAUUSD/XAGUSD fora.** Spread medido de 41 pips no ouro contra alvos de 8-30.
  O custo de entrada supera o alvo.
- **O motor não chama `mt5.shutdown()`.** Se rodar ao lado de outro processo no
  mesmo terminal MT5, derrubar a conexão na saída afetaria os dois.

## Segurança

`.env` e `*.session` são gitignored e **nunca** devem ser versionados. O
`.session` autentica sua conta Telegram sem senha — trate como credencial. Para
revogar: *Telegram → Configurações → Dispositivos*.
