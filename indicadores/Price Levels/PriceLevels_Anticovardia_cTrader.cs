// ===================================================================
//  PRICE LEVELS ANTICOVARDIA(R)  ·  por Jesué Solara
//  Método Anticovardia(R).  cTrader (cAlgo) - Indicador C#      2026-09-01
// -------------------------------------------------------------------
//  Baseline = FECHAMENTO do período anterior (validado: WDO, XAUUSD, MNQ).
//  Diário por padrão; Semanal/Mensal para testes. Desenha o período atual.
//
//  Indicador NEUTRO: marca apenas os níveis (% da baseline) onde o preço
//  costuma reagir. Entrada, stop e alvo ficam a critério do operador.
//  O % do texto é sempre medido a partir da baseline.
//  Padrão: 0,60 / 1,00 / 1,20 / 1,60 / 1,80 / 2,00% (cada lado).
//  Extras desmarcados: 0,80 / 2,20 / 2,60%.
//
//  Origem: adaptação do Método JUST (Paulinho Lima).
// ===================================================================
using System;
using System.Collections.Generic;
using cAlgo.API;
using cAlgo.API.Internals;

namespace cAlgo
{
    public enum AncPeriodo { Diario, Semanal, Mensal }

    // O nome exibido no cTrader vem do nome do indicador ao criar
    // (janela "New Indicator") / do nome da classe. Use "Price Levels Anticovardia".
    [Indicator(IsOverlay = true, AccessRights = AccessRights.None, AutoRescale = false)]
    public class PriceLevelsAnticovardia : Indicator
    {
        // ---------------- Base ----------------
        [Parameter("Periodo", DefaultValue = AncPeriodo.Diario, Group = "Base")]
        public AncPeriodo Periodo { get; set; }

        [Parameter("Mostrar textos", DefaultValue = true, Group = "Base")]
        public bool MostrarTextos { get; set; }

        // ---------------- Níveis (% da âncora) ----------------
        // Simétrico: o mesmo % vale para os dois lados da âncora.
        [Parameter("Nivel 1 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N1On { get; set; }
        [Parameter("Nivel 1 - %",     DefaultValue = 0.60,  Group = "Niveis (% da ancora)")] public double N1Pc { get; set; }
        [Parameter("Nivel 2 - ligar", DefaultValue = false, Group = "Niveis (% da ancora)")] public bool N2On { get; set; }
        [Parameter("Nivel 2 - %",     DefaultValue = 0.80,  Group = "Niveis (% da ancora)")] public double N2Pc { get; set; }
        [Parameter("Nivel 3 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N3On { get; set; }
        [Parameter("Nivel 3 - %",     DefaultValue = 1.00,  Group = "Niveis (% da ancora)")] public double N3Pc { get; set; }
        [Parameter("Nivel 4 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N4On { get; set; }
        [Parameter("Nivel 4 - %",     DefaultValue = 1.20,  Group = "Niveis (% da ancora)")] public double N4Pc { get; set; }
        [Parameter("Nivel 5 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N5On { get; set; }
        [Parameter("Nivel 5 - %",     DefaultValue = 1.60,  Group = "Niveis (% da ancora)")] public double N5Pc { get; set; }
        [Parameter("Nivel 6 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N6On { get; set; }
        [Parameter("Nivel 6 - %",     DefaultValue = 1.80,  Group = "Niveis (% da ancora)")] public double N6Pc { get; set; }
        [Parameter("Nivel 7 - ligar", DefaultValue = true,  Group = "Niveis (% da ancora)")] public bool N7On { get; set; }
        [Parameter("Nivel 7 - %",     DefaultValue = 2.00,  Group = "Niveis (% da ancora)")] public double N7Pc { get; set; }
        [Parameter("Nivel 8 - ligar", DefaultValue = false, Group = "Niveis (% da ancora)")] public bool N8On { get; set; }
        [Parameter("Nivel 8 - %",     DefaultValue = 2.20,  Group = "Niveis (% da ancora)")] public double N8Pc { get; set; }
        [Parameter("Nivel 9 - ligar", DefaultValue = false, Group = "Niveis (% da ancora)")] public bool N9On { get; set; }
        [Parameter("Nivel 9 - %",     DefaultValue = 2.60,  Group = "Niveis (% da ancora)")] public double N9Pc { get; set; }

        // ---------------- Estilo ----------------
        [Parameter("Espessura", DefaultValue = 1, MinValue = 1, MaxValue = 5, Group = "Estilo")]
        public int Espessura { get; set; }

        [Parameter("Estilo linhas (niveis)", DefaultValue = LineStyle.Lines, Group = "Estilo")]
        public LineStyle EstiloNiveis { get; set; }

        [Parameter("Estilo linha baseline", DefaultValue = LineStyle.Dots, Group = "Estilo")]
        public LineStyle EstiloAncora { get; set; }

        [Parameter("Tamanho do texto", DefaultValue = 12, MinValue = 6, MaxValue = 24, Group = "Estilo")]
        public int TamanhoFonte { get; set; }

        // ---------------- CORES (fixas) ----------------
        private readonly Color _corAncora = Color.FromHex("#FF919191"); // cinza
        private readonly Color _corAcima  = Color.FromHex("#FFE61E78"); // rosa  (acima da ancora)
        private readonly Color _corAbaixo = Color.FromHex("#FF14A087"); // teal  (abaixo da ancora)

        private Bars _hi;
        private readonly List<string> _drawn = new List<string>();

        protected override void Initialize()
        {
            var tf = Periodo == AncPeriodo.Semanal ? TimeFrame.Weekly
                   : Periodo == AncPeriodo.Mensal  ? TimeFrame.Monthly
                   : TimeFrame.Daily;
            _hi = MarketData.GetBars(tf);
        }

        public override void Calculate(int index)
        {
            if (!IsLastBar) return;

            foreach (var n in _drawn) Chart.RemoveObject(n);
            _drawn.Clear();

            if (_hi == null || _hi.Count < 2 || index < 1) return;

            // barra do periodo anterior = penultima (a ultima esta em formacao)
            double anchor = _hi.ClosePrices[_hi.Count - 2];
            if (double.IsNaN(anchor) || anchor <= 0) return;

            // inicio do periodo atual, mapeado para o timeframe do grafico
            DateTime curStart = _hi.OpenTimes[_hi.Count - 1];
            int startIdx = index;
            while (startIdx > 0 && Bars.OpenTimes[startIdx - 1] >= curStart) startIdx--;

            DateTime t1 = Bars.OpenTimes[startIdx];
            var barDur = Bars.OpenTimes[index] - Bars.OpenTimes[index - 1];
            DateTime t2 = Bars.OpenTimes[index] + TimeSpan.FromTicks(barDur.Ticks * 60);

            AddLine("anc", t1, t2, anchor, _corAncora, EstiloAncora, "BASELINE");

            Nivel(1, t1, t2, anchor, N1On, N1Pc);
            Nivel(2, t1, t2, anchor, N2On, N2Pc);
            Nivel(3, t1, t2, anchor, N3On, N3Pc);
            Nivel(4, t1, t2, anchor, N4On, N4Pc);
            Nivel(5, t1, t2, anchor, N5On, N5Pc);
            Nivel(6, t1, t2, anchor, N6On, N6Pc);
            Nivel(7, t1, t2, anchor, N7On, N7Pc);
            Nivel(8, t1, t2, anchor, N8On, N8Pc);
            Nivel(9, t1, t2, anchor, N9On, N9Pc);
        }

        private void Nivel(int id, DateTime t1, DateTime t2, double anchor, bool on, double pc)
        {
            if (!on || pc <= 0) return;
            AddLine("n" + id + "p", t1, t2, anchor * (1 + pc / 100.0), _corAcima,  EstiloNiveis, "+" + Fmt(pc) + "%");
            AddLine("n" + id + "m", t1, t2, anchor * (1 - pc / 100.0), _corAbaixo, EstiloNiveis, "-" + Fmt(pc) + "%");
        }

        private void AddLine(string name, DateTime t1, DateTime t2, double price, Color col,
                             LineStyle style, string txt)
        {
            var key = "ANTC_" + name;
            var tl = Chart.DrawTrendLine(key, t1, price, t2, price, col, Espessura, style);
            tl.IsInteractive = false;
            _drawn.Add(key);

            if (MostrarTextos && !string.IsNullOrEmpty(txt))
            {
                var tx = Chart.DrawText(key + "_t", txt, t2, price, col);
                tx.FontSize = TamanhoFonte;
                tx.VerticalAlignment = VerticalAlignment.Center;
                tx.HorizontalAlignment = HorizontalAlignment.Left;
                _drawn.Add(key + "_t");
            }
        }

        private static string Fmt(double p)
        {
            return Math.Abs(p - Math.Round(p)) < 0.005
                ? Math.Round(p).ToString("0")
                : p.ToString("0.00").Replace('.', ',');
        }
    }
}
