//+------------------------------------------------------------------+
//|  LimparTelegramSinais.mq5                                        |
//|  Apaga do chart os objetos desenhados pelo script TelegramSinais.|
//|                                                                  |
//|  Arraste no grafico para limpar. So remove objetos com prefixo   |
//|  TGS_ — NAO toca em nada dos indicadores do bot (LIQ_*) nem em   |
//|  desenhos manuais do operador.                                   |
//+------------------------------------------------------------------+
#property copyright "Trade Liquidez"
#property version   "1.00"
#property script_show_inputs
#property strict

input bool TODOS_OS_CHARTS = false;  // limpar em todos os graficos abertos
input bool MOSTRAR_ALERTA  = true;   // avisar quantos foram removidos

#define PFX "TGS_"

//+------------------------------------------------------------------+
int LimparChart(long chart_id)
  {
   int removidos = 0;
   // de tras para frente: remover reindexa a lista
   for(int i = ObjectsTotal(chart_id, -1, -1) - 1; i >= 0; i--)
     {
      string nome = ObjectName(chart_id, i, -1, -1);
      if(StringFind(nome, PFX) == 0)
        {
         if(ObjectDelete(chart_id, nome))
            removidos++;
        }
     }
   ChartRedraw(chart_id);
   return removidos;
  }

//+------------------------------------------------------------------+
void OnStart()
  {
   int total = 0;
   int charts = 0;

   if(TODOS_OS_CHARTS)
     {
      long id = ChartFirst();
      while(id >= 0)
        {
         total += LimparChart(id);
         charts++;
         id = ChartNext(id);
        }
     }
   else
     {
      total = LimparChart(0);
      charts = 1;
     }

   PrintFormat("TGS: %d objetos removidos em %d chart(s)", total, charts);
   if(MOSTRAR_ALERTA)
     {
      if(total > 0)
         Alert(StringFormat("Limpeza: %d sinais removidos de %d chart(s).",
                            total, charts));
      else
         Alert("Nenhum sinal do Telegram encontrado neste chart.");
     }
  }
//+------------------------------------------------------------------+
