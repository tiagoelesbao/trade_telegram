//+------------------------------------------------------------------+
//|  TelegramSinais.mq5                                              |
//|  Desenha no chart os sinais capturados dos canais de Telegram.   |
//|                                                                  |
//|  SCRIPT (nao indicador): arraste no grafico, ele desenha e sai.  |
//|  Os objetos PERMANECEM depois que o script termina.              |
//|                                                                  |
//|  Fonte: MQL5/Files/telegram_sinais.csv                           |
//|  Gerado por: python -m telegram_engine.exportar_para_mt5         |
//|                                                                  |
//|  Os timestamps do CSV JA vem em hora do SERVIDOR — a conversao   |
//|  de UTC acontece no Python. Nao converter de novo aqui.          |
//+------------------------------------------------------------------+
#property copyright "Trade Liquidez"
#property version   "1.00"
#property script_show_inputs
#property strict

input string ARQUIVO        = "telegram_sinais.csv"; // CSV em MQL5/Files
input bool   SO_ESTE_SIMBOLO = true;   // apenas sinais do simbolo do chart
input bool   LIMPAR_ANTES    = true;   // apaga o desenho anterior
input bool   MOSTRAR_SL_TP   = true;   // linhas de SL e TP
input int    LARGURA_NIVEL   = 1;      // espessura das linhas
input color  COR_TP          = clrLimeGreen;
input color  COR_SL          = clrTomato;
input color  COR_BUY         = clrDodgerBlue;
input color  COR_SELL        = clrOrange;
input bool   COR_POR_CANAL   = true;   // distingue os 2 grupos por cor
input color  COR_ANABEL      = clrMediumOrchid;
input color  COR_ELITE       = clrGold;
input bool   SO_DESTA_SEMANA = true;   // ignora sinais anteriores a segunda

// Prefixo UNICO — os indicadores do projeto usam LIQ_*; nao colidir com eles.
#define PFX "TGS_"

//+------------------------------------------------------------------+
void LimparObjetos()
  {
   int total = ObjectsTotal(0, -1, -1);
   for(int i = total - 1; i >= 0; i--)
     {
      string nome = ObjectName(0, i, -1, -1);
      if(StringFind(nome, PFX) == 0)
         ObjectDelete(0, nome);
     }
  }

//+------------------------------------------------------------------+
void Seta(string nome, datetime t, double preco, bool ehBuy, color cor)
  {
   if(!ObjectCreate(0, nome, ehBuy ? OBJ_ARROW_BUY : OBJ_ARROW_SELL, 0, t, preco))
      return;
   ObjectSetInteger(0, nome, OBJPROP_COLOR, cor);
   ObjectSetInteger(0, nome, OBJPROP_WIDTH, 2);
   ObjectSetInteger(0, nome, OBJPROP_SELECTABLE, false);
  }

//+------------------------------------------------------------------+
void Nivel(string nome, datetime t1, datetime t2, double preco,
           color cor, ENUM_LINE_STYLE estilo)
  {
   if(!ObjectCreate(0, nome, OBJ_TREND, 0, t1, preco, t2, preco))
      return;
   ObjectSetInteger(0, nome, OBJPROP_COLOR, cor);
   ObjectSetInteger(0, nome, OBJPROP_STYLE, estilo);
   ObjectSetInteger(0, nome, OBJPROP_WIDTH, LARGURA_NIVEL);
   ObjectSetInteger(0, nome, OBJPROP_RAY_RIGHT, false);
   ObjectSetInteger(0, nome, OBJPROP_SELECTABLE, false);
  }

//+------------------------------------------------------------------+
void Rotulo(string nome, datetime t, double preco, string texto, color cor)
  {
   if(!ObjectCreate(0, nome, OBJ_TEXT, 0, t, preco))
      return;
   ObjectSetString(0, nome, OBJPROP_TEXT, texto);
   ObjectSetInteger(0, nome, OBJPROP_COLOR, cor);
   ObjectSetInteger(0, nome, OBJPROP_FONTSIZE, 8);
   ObjectSetInteger(0, nome, OBJPROP_ANCHOR, ANCHOR_LEFT);
   ObjectSetInteger(0, nome, OBJPROP_SELECTABLE, false);
  }

//+------------------------------------------------------------------+
void OnStart()
  {
   if(LIMPAR_ANTES)
      LimparObjetos();

   int h = FileOpen(ARQUIVO, FILE_READ | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE)
     {
      Print("TGS: nao abriu ", ARQUIVO, " (erro ", GetLastError(), "). ",
            "Rode antes: python -m telegram_engine.exportar_para_mt5");
      Alert("TelegramSinais: CSV nao encontrado em MQL5/Files/", ARQUIVO);
      return;
     }

   string simbChart = Symbol();
   int    desenhados = 0, pulados = 0, linha = 0;
   // largura do "corredor" de SL/TP: 20 barras do timeframe atual
   int    largura_seg = PeriodSeconds(_Period) * 20;

   while(!FileIsEnding(h))
     {
      string s = FileReadString(h);
      linha++;
      if(linha == 1 || StringLen(s) < 10)
         continue;                                  // cabecalho / linha vazia

      string c[];
      if(StringSplit(s, ';', c) < 11)
         continue;

      string sym    = c[0];
      if(SO_ESTE_SIMBOLO && sym != simbChart)
        {
         pulados++;
         continue;
        }

      datetime t    = StringToTime(c[1]);           // JA em hora do servidor
      string side   = c[2];
      double entry  = StringToDouble(c[3]);
      double sl     = StringToDouble(c[4]);
      double tp     = StringToDouble(c[5]);
      string canal  = c[6];
      bool   slEst  = (c[7] == "1");
      bool   tpEst  = (c[8] == "1");
      string desf   = c[9];
      double rr     = StringToDouble(c[10]);

      if(t <= 0)
         continue;

      // SO_DESTA_SEMANA: corta o que for anterior a segunda-feira corrente
      if(SO_DESTA_SEMANA)
        {
         MqlDateTime agora; TimeToStruct(TimeCurrent(), agora);
         int dow = (agora.day_of_week == 0) ? 7 : agora.day_of_week;
         datetime segunda = TimeCurrent() - (dow - 1) * 86400;
         MqlDateTime s2; TimeToStruct(segunda, s2);
         s2.hour = 0; s2.min = 0; s2.sec = 0;
         if(t < StructToTime(s2)) { pulados++; continue; }
        }

      bool ehBuy = (side == "BUY");
      // se o autor nao publicou entry, ancora o desenho no proprio SL/TP
      double precoRef = (entry > 0) ? entry : (sl + tp) / 2.0;

      // cor da seta pelo DESFECHO (verde bateu TP, vermelho bateu SL)
      color corSeta = ehBuy ? COR_BUY : COR_SELL;
      if(COR_POR_CANAL)
        {
         if(StringFind(canal, "anabel") >= 0)     corSeta = COR_ANABEL;
         else if(StringFind(canal, "elite") >= 0) corSeta = COR_ELITE;
        }
      // desfecho conhecido sobrepoe a cor do canal
      if(desf == "TP")      corSeta = COR_TP;
      else if(desf == "SL") corSeta = COR_SL;

      string base = PFX + IntegerToString(linha) + "_";
      Seta(base + "e", t, precoRef, ehBuy, corSeta);

      if(MOSTRAR_SL_TP)
        {
         datetime t2 = t + largura_seg;
         // SL/TP estimados por NOS saem tracejados — nao vieram do autor
         Nivel(base + "sl", t, t2, sl, COR_SL,
               slEst ? STYLE_DOT : STYLE_SOLID);
         Nivel(base + "tp", t, t2, tp, COR_TP,
               tpEst ? STYLE_DOT : STYLE_SOLID);
        }

      string marca = "";
      if(slEst && tpEst)  marca = " [SL+TP est]";
      else if(slEst)      marca = " [SL est]";
      else if(tpEst)      marca = " [TP est]";

      string txt = StringFormat("%s %s%s  %s %s",
                                side, canal, marca, desf,
                                (desf == "TP" || desf == "SL" || desf == "ABERTO")
                                ? StringFormat("%.2fR", rr) : "");
      Rotulo(base + "t", t, precoRef, txt, corSeta);

      desenhados++;
     }
   FileClose(h);
   ChartRedraw(0);

   PrintFormat("TGS: %d sinais desenhados em %s (%d de outros simbolos)",
               desenhados, simbChart, pulados);
   if(desenhados == 0)
      Alert("TelegramSinais: nenhum sinal para ", simbChart,
            ". Desmarque 'SO_ESTE_SIMBOLO' ou exporte mais dias.");
  }
//+------------------------------------------------------------------+
