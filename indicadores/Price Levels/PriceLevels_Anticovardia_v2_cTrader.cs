// ===================================================================
//  PRICE LEVELS ANTICOVARDIA(R)  v2  ·  por Jesué Solara
//  Método Anticovardia(R).  cTrader (cAlgo) - Indicador C#     2026-09-02
// -------------------------------------------------------------------
//  O QUE MUDOU DA v1, E POR QUÊ
//
//  A v1 marcava % FIXO da baseline (0,60 / 1,00 / 1,20 ...). O estudo
//  `estudos/perfil_regioes.py` (6 ativos, 2 mercados, até 925 pregões)
//  mostrou:
//
//   1. Nenhum % redondo é especial — os mesmos níveis deslocados em
//      0,05% empatam com os redondos nos 6 ativos.
//   2. A régua certa é a AMPLITUDE TÍPICA (ADR de N pregões). Normalizado
//      por ADR, o perfil de WIN, WDO, XAUUSD, EURUSD, USDJPY e US100 é o
//      MESMO: correlação média +0,953 entre pares; +0,96 a +0,98 entre
//      anos dentro de cada ativo.
//   3. O número útil na tela é a FREQUÊNCIA DE TOQUE — em quantos % dos
//      pregões o preço alcança a faixa. Conferível e estável (±1 ponto
//      entre ativos na maior parte da curva).
//
//  CONTINUA NEUTRO: não marca entrada, stop nem alvo, e não diz direção.
//
//  O cTrader não expõe o preço de ajuste (feed spot/CFD) — baseline aqui
//  é sempre o fechamento do período anterior. Para ancorar no ajuste, use
//  a versão TradingView.
// ===================================================================
using System;
using System.Collections.Generic;
using cAlgo.API;
using cAlgo.API.Internals;

namespace cAlgo
{
    public enum AncPeriodo { Diario, Semanal, Mensal }
    public enum ReguaFaixa { ADR_recomendado, PercentualFixo_legado }

    // Nomeie o indicador "Price Levels Anticovardia v2" ao criar.
    [Indicator(IsOverlay = true, AccessRights = AccessRights.None, AutoRescale = false)]
    public class PriceLevelsAnticovardiaV2 : Indicator
    {
        // ---------------- Base ----------------
        [Parameter("Periodo", DefaultValue = AncPeriodo.Diario, Group = "Base")]
        public AncPeriodo Periodo { get; set; }

        [Parameter("Regua das faixas", DefaultValue = ReguaFaixa.ADR_recomendado, Group = "Base")]
        public ReguaFaixa Regua { get; set; }

        [Parameter("Pregoes p/ a amplitude tipica (ADR)", DefaultValue = 14, MinValue = 3, MaxValue = 60, Group = "Base")]
        public int AdrPeriodos { get; set; }

        // ---------------- Textos ----------------
        [Parameter("Mostrar linhas", DefaultValue = true, Group = "Textos")]
        public bool MostrarLinhas { get; set; }

        [Parameter("Mostrar textos", DefaultValue = true, Group = "Textos")]
        public bool MostrarTextos { get; set; }

        [Parameter("Mostrar frequencia de toque", DefaultValue = true, Group = "Textos")]
        public bool MostrarFreq { get; set; }

        [Parameter("Mostrar preco no texto", DefaultValue = false, Group = "Textos")]
        public bool MostrarPreco { get; set; }

        // ---------------- Valor justo ----------------
        [Parameter("Mostrar caixa de valor justo", DefaultValue = true, Group = "Valor justo (miolo)")]
        public bool ValorJustoOn { get; set; }

        // B3 (WIN/WDO) ~0,36 · XAU/EUR/JPY ~0,22 · US100 ~0,17
        [Parameter("Meia-largura (x ADR)", DefaultValue = 0.22, MinValue = 0.05, MaxValue = 1.0, Step = 0.01, Group = "Valor justo (miolo)")]
        public double ValorJustoLargura { get; set; }

        // ---------------- Faixas ----------------
        [Parameter("Faixa 1 - ligar", DefaultValue = true,  Group = "Faixas (x ADR, ou % no legado)")] public bool N1On { get; set; }
        [Parameter("Faixa 1",         DefaultValue = 0.45,  Group = "Faixas (x ADR, ou % no legado)")] public double N1K { get; set; }
        [Parameter("Faixa 2 - ligar", DefaultValue = true,  Group = "Faixas (x ADR, ou % no legado)")] public bool N2On { get; set; }
        [Parameter("Faixa 2",         DefaultValue = 0.65,  Group = "Faixas (x ADR, ou % no legado)")] public double N2K { get; set; }
        [Parameter("Faixa 3 - ligar", DefaultValue = true,  Group = "Faixas (x ADR, ou % no legado)")] public bool N3On { get; set; }
        [Parameter("Faixa 3",         DefaultValue = 0.95,  Group = "Faixas (x ADR, ou % no legado)")] public double N3K { get; set; }
        [Parameter("Faixa 4 - ligar", DefaultValue = true,  Group = "Faixas (x ADR, ou % no legado)")] public bool N4On { get; set; }
        [Parameter("Faixa 4",         DefaultValue = 1.25,  Group = "Faixas (x ADR, ou % no legado)")] public double N4K { get; set; }
        [Parameter("Faixa 5 - ligar", DefaultValue = false, Group = "Faixas (x ADR, ou % no legado)")] public bool N5On { get; set; }
        [Parameter("Faixa 5",         DefaultValue = 1.55,  Group = "Faixas (x ADR, ou % no legado)")] public double N5K { get; set; }
        [Parameter("Faixa 6 - ligar", DefaultValue = false, Group = "Faixas (x ADR, ou % no legado)")] public bool N6On { get; set; }
        [Parameter("Faixa 6",         DefaultValue = 1.95,  Group = "Faixas (x ADR, ou % no legado)")] public double N6K { get; set; }

        // ---------------- Estilo ----------------
        [Parameter("Espessura", DefaultValue = 1, MinValue = 1, MaxValue = 5, Group = "Estilo")]
        public int Espessura { get; set; }

        [Parameter("Estilo linhas (faixas)", DefaultValue = LineStyle.Lines, Group = "Estilo")]
        public LineStyle EstiloFaixas { get; set; }

        [Parameter("Estilo linha baseline", DefaultValue = LineStyle.Dots, Group = "Estilo")]
        public LineStyle EstiloAncora { get; set; }

        [Parameter("Tamanho do texto", DefaultValue = 11, MinValue = 6, MaxValue = 24, Group = "Estilo")]
        public int TamanhoFonte { get; set; }

        // ---------------- Cores (fixas) ----------------
        private readonly Color _corAncora = Color.FromHex("#FF919191"); // cinza
        private readonly Color _corAcima  = Color.FromHex("#FFE61E78"); // rosa
        private readonly Color _corAbaixo = Color.FromHex("#FF14A087"); // teal
        private readonly Color _corVJ     = Color.FromHex("#22808080"); // cinza translucido

        // ===================================================================
        //  CURVA DE FREQUÊNCIA MEDIDA
        //  |distancia em ADR| -> % dos pregoes em que o preco ALCANCA a faixa.
        //  Media de 6 ativos (WIN, WDO, XAUUSD, EURUSD, USDJPY, US100),
        //  299 a 925 pregoes cada, M5. Desvio entre ativos ~+-1 ponto na
        //  maior parte da curva.  Fonte: estudos/perfil_regioes.py
        // ===================================================================
        private static readonly double[] FqX = { 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.85, 0.95, 1.05, 1.15, 1.25, 1.35, 1.45, 1.55, 1.75, 1.95, 2.25 };
        private static readonly double[] FqY = { 71.0, 61.0, 51.0, 43.0, 35.0, 29.0, 24.0, 20.0, 16.0, 12.0, 10.0,  8.0,  6.0,  5.0,  4.0,  2.4,  1.7,  0.9 };

        private static double Frequencia(double k)
        {
            double kk = Math.Abs(k);
            if (kk <= FqX[0]) return FqY[0];
            if (kk >= FqX[FqX.Length - 1]) return FqY[FqY.Length - 1];
            for (int i = 0; i < FqX.Length - 1; i++)
            {
                if (kk >= FqX[i] && kk <= FqX[i + 1])
                    return FqY[i] + (FqY[i + 1] - FqY[i]) * (kk - FqX[i]) / (FqX[i + 1] - FqX[i]);
            }
            return double.NaN;
        }

        private Bars _hi;
        private readonly List<string> _drawn = new List<string>();

        protected override void Initialize()
        {
            var tf = Periodo == AncPeriodo.Semanal ? TimeFrame.Weekly
                   : Periodo == AncPeriodo.Mensal  ? TimeFrame.Monthly
                   : TimeFrame.Daily;
            _hi = MarketData.GetBars(tf);
        }

        // Amplitude media dos `AdrPeriodos` periodos ANTERIORES (anti-lookahead:
        // exclui a barra em formacao, que e' a ultima).
        private double CalcularAdr()
        {
            if (_hi == null || _hi.Count < AdrPeriodos + 2) return double.NaN;
            double soma = 0;
            int n = 0;
            for (int i = _hi.Count - 2; i >= 0 && n < AdrPeriodos; i--, n++)
                soma += _hi.HighPrices[i] - _hi.LowPrices[i];
            return n == AdrPeriodos ? soma / n : double.NaN;
        }

        public override void Calculate(int index)
        {
            if (!IsLastBar) return;

            foreach (var n in _drawn) Chart.RemoveObject(n);
            _drawn.Clear();

            if (_hi == null || _hi.Count < 2 || index < 1) return;

            double baseVal = _hi.ClosePrices[_hi.Count - 2];
            if (double.IsNaN(baseVal) || baseVal <= 0) return;

            bool usaAdr = Regua == ReguaFaixa.ADR_recomendado;
            double adr = CalcularAdr();
            if (usaAdr && (double.IsNaN(adr) || adr <= 0)) return;

            DateTime curStart = _hi.OpenTimes[_hi.Count - 1];
            int startIdx = index;
            while (startIdx > 0 && Bars.OpenTimes[startIdx - 1] >= curStart) startIdx--;

            DateTime t1 = Bars.OpenTimes[startIdx];
            var barDur = Bars.OpenTimes[index] - Bars.OpenTimes[index - 1];
            DateTime t2 = Bars.OpenTimes[index] + TimeSpan.FromTicks(barDur.Ticks * 60);

            // caixa de valor justo (so na regua de ADR)
            if (ValorJustoOn && usaAdr)
            {
                var key = "ANTC2_vj";
                var rect = Chart.DrawRectangle(key, t1, baseVal + adr * ValorJustoLargura,
                                                     t2, baseVal - adr * ValorJustoLargura, _corVJ);
                rect.IsFilled = true;
                rect.IsInteractive = false;
                _drawn.Add(key);
                if (MostrarTextos)
                {
                    var tx = Chart.DrawText(key + "_t", "VALOR JUSTO  ·  ~50% do tempo",
                                            t1, baseVal + adr * ValorJustoLargura, _corAncora);
                    tx.FontSize = TamanhoFonte;
                    tx.VerticalAlignment = VerticalAlignment.Top;
                    tx.HorizontalAlignment = HorizontalAlignment.Right;
                    _drawn.Add(key + "_t");
                }
            }

            AddLine("anc", t1, t2, baseVal, _corAncora, EstiloAncora, "BASELINE");

            Faixa(1, t1, t2, baseVal, adr, usaAdr, N1On, N1K);
            Faixa(2, t1, t2, baseVal, adr, usaAdr, N2On, N2K);
            Faixa(3, t1, t2, baseVal, adr, usaAdr, N3On, N3K);
            Faixa(4, t1, t2, baseVal, adr, usaAdr, N4On, N4K);
            Faixa(5, t1, t2, baseVal, adr, usaAdr, N5On, N5K);
            Faixa(6, t1, t2, baseVal, adr, usaAdr, N6On, N6K);
        }

        private void Faixa(int id, DateTime t1, DateTime t2, double baseVal, double adr,
                           bool usaAdr, bool on, double k)
        {
            if (!on || k <= 0) return;
            double d = usaAdr ? adr * k : baseVal * k / 100.0;
            if (double.IsNaN(d) || d <= 0) return;
            double kAdr = (!double.IsNaN(adr) && adr > 0) ? d / adr : double.NaN;

            AddLine("f" + id + "p", t1, t2, baseVal + d, _corAcima,  EstiloFaixas, Rotulo(k, kAdr, usaAdr,  1));
            AddLine("f" + id + "m", t1, t2, baseVal - d, _corAbaixo, EstiloFaixas, Rotulo(k, kAdr, usaAdr, -1));
        }

        private string Rotulo(double k, double kAdr, bool usaAdr, int sinal)
        {
            string sig = sinal > 0 ? "+" : "-";
            string txt = usaAdr
                ? sig + k.ToString("0.00").Replace('.', ',') + " ADR"
                : sig + k.ToString("0.00").Replace('.', ',') + "%";
            if (MostrarFreq && !double.IsNaN(kAdr))
            {
                double fr = Frequencia(kAdr);
                if (!double.IsNaN(fr)) txt += "  ·  " + Math.Round(fr).ToString("0") + "%";
            }
            return txt;
        }

        private void AddLine(string name, DateTime t1, DateTime t2, double price, Color col,
                             LineStyle style, string txt)
        {
            if (!MostrarLinhas) return;
            var key = "ANTC2_" + name;
            var tl = Chart.DrawTrendLine(key, t1, price, t2, price, col, Espessura, style);
            tl.IsInteractive = false;
            _drawn.Add(key);

            if (MostrarTextos && !string.IsNullOrEmpty(txt))
            {
                var t = txt;
                if (MostrarPreco) t += "  " + price.ToString("0.#####");
                var tx = Chart.DrawText(key + "_t", t, t2, price, col);
                tx.FontSize = TamanhoFonte;
                tx.VerticalAlignment = VerticalAlignment.Center;
                tx.HorizontalAlignment = HorizontalAlignment.Left;
                _drawn.Add(key + "_t");
            }
        }
    }
}
