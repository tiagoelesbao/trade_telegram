# Instalação em um PC novo

Do zero até o motor rodando. Tempo estimado: 20-30 min, a maior parte esperando
download.

---

## 0. Pré-requisitos

| item | detalhe |
|---|---|
| **Windows** | obrigatório — o pacote `MetaTrader5` só existe para Windows. Não roda em Linux/Mac, nem em WSL. |
| **Python 3.11+** | testado em **3.13.0**. Na instalação, marque **"Add Python to PATH"**. |
| **MetaTrader 5** | instalado e **logado na conta** que vai operar. |
| **Conta Telegram** | uma conta de verdade (não bot) que seja **membro dos canais** que você quer ler. |
| **Git** | só se for clonar do GitHub. |

⚠️ **Use uma conta MT5 separada da do motor ICT.** Os dois motores se distinguem
por *magic number* (778899 aqui, 123456 lá), mas separar as contas é o que torna
o resultado de cada estratégia legível sem reconciliação.

---

## 1. Baixar o projeto

```bash
git clone <url-do-repo> trade_telegram
cd trade_telegram
```

Ou baixe o ZIP e extraia.

---

## 2. Ambiente Python

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

O prompt deve passar a mostrar `(.venv)`. Se `python` não for reconhecido,
o "Add Python to PATH" não foi marcado — reinstale o Python marcando a opção.

---

## 3. Credenciais do Telegram

O motor usa a **Client API**, não a Bot API. Bots não conseguem ler canais de
terceiros; por isso é preciso o par `api_id`/`api_hash` de uma **conta**.

1. Acesse **https://my.telegram.org** e entre com seu número
2. **API development tools**
3. Preencha *App title* e *Short name* (qualquer coisa — "motor-sinais" serve)
4. Anote o **App api_id** e o **App api_hash**

```bash
copy .env.example .env
notepad .env
```

Preencha:

```
TELEGRAM_API_ID=<seu-api-id-numerico>
TELEGRAM_API_HASH=<seu-api-hash-de-32-caracteres>
```

⚠️ O `.env` é gitignored. **Nunca** faça commit dele nem mande por chat — esse
par dá acesso de leitura à sua conta.

---

## 4. Primeira autenticação

Na primeira execução o Telethon pede o login **uma única vez** e grava a sessão
em `telegram_engine/data/telegram_reader.session`.

```bash
python -m telegram_engine.engine
```

Vai pedir:
1. Seu número com DDI (ex.: `+5511999999999`)
2. O código que chega **no app do Telegram** (não é SMS)
3. Senha de duas etapas, se você tiver

Depois disso o arquivo `.session` autentica sozinho. Ele **também é gitignored**:
quem tiver esse arquivo lê seu Telegram sem precisar de senha. Se o PC for
comprometido, revogue em *Telegram → Configurações → Dispositivos*.

---

## 5. Configurar canais e risco

Abra `telegram_engine/config_telegram.yaml`:

```yaml
canais:
  - anabelsignals            # sem o @
  - elitetrading_signals

magic_number: 778899         # separa estas ordens de qualquer outro motor

risco:
  lot_fixo: 0.01
  max_perda_dia_usd: 50      # stop diário — o motor para ao atingir

filtros:
  exigir_sinal_completo: true   # só entra com entry + SL + TP do autor
  rr_minimo: 0.0
```

Sua conta **precisa ser membro** de cada canal listado, senão o Telethon não
recebe as mensagens.

---

## 6. Rodar em DRY-RUN primeiro

```bash
START.bat
```

Ou direto:

```bash
python -m telegram_engine.engine
```

O banner confirma o modo. Deixe rodando algumas horas e confira:

- `telegram_engine/data/sinais_YYYYMMDD.jsonl` — o que foi parseado
- `telegram_engine/data/ordens_YYYYMMDD.jsonl` — o que teria virado ordem
- `data/terminal_logs/TG_ENGINE_YYYYMMDD.log` — tudo, incluindo erros

**Não pule esta etapa.** O parser lida com texto livre escrito por humanos; cada
canal tem seu jeito de escrever. O dry-run é onde você descobre que um canal usa
um formato que o parser ainda não entende — sem custo.

---

## 7. Operar ao vivo

Quando os `ordens_*.jsonl` do dry-run estiverem coerentes:

```bash
python -m telegram_engine.engine --ao-vivo --confirmo-risco-real
```

As **duas** flags são obrigatórias de propósito.

> ⚠️ **Leia antes de ligar:** o backtest de 90 sinais destes canais deu
> **E[R] ≈ 0 antes de spread** (n=76, IC95 cruzando zero). Não há evidência de
> que a estratégia ganhe dinheiro. Ligar o modo real é uma decisão consciente
> sobre um sistema que ainda não provou edge — e o spread come exatamente a
> margem que o backtest não encontrou.

Para deixar fixo, edite o `START.bat` (o bloco AO VIVO está comentado no fim).

---

## 8. Verificar que está tudo certo

```bash
python -m telegram_engine.sim_telegram_parser      # 16/16 PASSED
python -m telegram_engine.sim_v8251_resiliencia    # 14/14 PASSED
```

Os dois têm que passar. Se algum falhar depois de você mudar config ou subir uma
dependência, **resolva antes de operar**.

---

## 9. Indicadores no MetaTrader (opcional)

Plotam nos gráficos os sinais que o motor recebeu.

1. Copie `mql5\TelegramSinais.mq5` e `mql5\LimparTelegramSinais.mq5` para
   `<pasta de dados do MT5>\MQL5\Indicators\`
   (no MT5: **Arquivo → Abrir Pasta de Dados**)
2. Gere o CSV: `python -m telegram_engine.exportar_para_mt5`
3. No MetaEditor, abra cada `.mq5` e compile com **F7**
4. Arraste o indicador para o gráfico

⚠️ O MT5 **não recarrega** indicador com o gráfico aberto — depois de recompilar,
remova e reaplique.

---

## Problemas comuns

| sintoma | causa | solução |
|---|---|---|
| `MT5 nao inicializou` | terminal fechado ou não logado | abra o MT5 e faça login antes do motor |
| `retcode 10030` | filling mode não suportado | já tratado: o executor negocia FOK/IOC/RETURN por símbolo. Se persistir, o símbolo pode estar indisponível na conta |
| `simbolo_ausente_no_broker` | nome diferente na corretora (ex.: `EURUSD.m`) | ajuste `simbolos_permitidos` no config |
| Não chega mensagem nenhuma | conta não é membro do canal, ou nome errado | entre no canal; use o username **sem** `@` |
| `sinal_incompleto` no log | o autor não mandou entry, SL ou TP | é o comportamento correto — `exigir_sinal_completo: true` |
| Processo caía sozinho | resolvido na v8.25.1 (supervisor + reconexão) | se voltar a acontecer, o traceback está em `TG_ENGINE_*.log` |
| `python` não reconhecido | PATH | reinstale o Python marcando "Add Python to PATH" |

---

## Migrar para outro PC depois

Só três coisas não vêm do Git:

1. **`.env`** — recrie a partir do `.env.example` (o api_id/api_hash é o mesmo)
2. **`.session`** — **não copie**. Refaça o login (passo 4); é mais seguro e leva
   1 minuto. Copiar arquivo de sessão entre máquinas costuma disparar
   invalidação do lado do Telegram.
3. **`data/*.jsonl`** — histórico. Copie se quiser preservar; o motor não precisa.
