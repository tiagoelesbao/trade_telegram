@echo off
REM ===================================================================
REM   MOTOR TELEGRAM — inicializacao
REM
REM   O modo padrao e' DRY-RUN: le, valida e registra, mas NAO envia
REM   ordem. Para operar de verdade, veja o bloco AO VIVO abaixo.
REM ===================================================================
cd /d "%~dp0"

if not exist ".env" (
  echo.
  echo   [ERRO] Arquivo .env nao encontrado.
  echo   Copie .env.example para .env e preencha TELEGRAM_API_ID / API_HASH.
  echo   Passo a passo completo: docs\INSTALACAO.md
  echo.
  pause
  exit /b 1
)

echo.
echo   Iniciando Motor Telegram em DRY-RUN...
echo   (nenhuma ordem sera enviada)
echo.
start "Motor Telegram (dry-run)" cmd /k "python -m telegram_engine.engine"

REM -------------------------------------------------------------------
REM   AO VIVO — envia ordens REAIS.
REM
REM   Comente a linha do dry-run acima e descomente a de baixo.
REM   As DUAS flags sao obrigatorias de proposito: o backtest de 90
REM   sinais deu E[R] ~ 0 ANTES de spread. Operar de verdade e' decisao
REM   consciente, nao default.
REM -------------------------------------------------------------------
REM start "Motor Telegram (AO VIVO)" cmd /k "python -m telegram_engine.engine --ao-vivo --confirmo-risco-real"
