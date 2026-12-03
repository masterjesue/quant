# Price Levels Anticovardia® (por Jesué Solara)

> **Existe uma v2** — `README_v2.md`. Ela troca a régua de `%` fixo pela
> **amplitude típica (ADR)** e rotula cada faixa com a **frequência de toque**,
> a partir dos estudos em `estudos/perfil_regioes.py`. Esta v1 continua
> funcionando e vale manter no gráfico para comparar.


Nome do indicador nas plataformas:
- **TradingView:** `Price Levels by @anticovardia`
- **cTrader / Profit:** `Price Levels Anticovardia®`

## O que é

Indicador **neutro** de níveis de reação, do **Método Anticovardia®**. Traça uma
**baseline de valor justo** (fechamento do período anterior) e, a partir dela,
**níveis simétricos em % fixo** (`±0,60 / 1,00 / 1,20 / 1,60 / 1,80 / 2,00%`)
onde o preço costuma reagir. **Não** marca entrada, stop ou alvo — isso fica a
critério do operador. (Na tela, a linha central aparece com o texto "BASELINE".)

**Um só indicador para qualquer ativo** — não há mais versão de WIN ou de WDO.
A base é sempre o fechamento do período anterior; o que muda entre ativos é
*em qual nível %* o preço ancora, por isso a lista de níveis é ampla.

- **Baseline** = **fechamento** do período anterior (diário por padrão; semanal /
  mensal para estudo). Validado em **WDO, WIN, XAUUSD e MNQ**.
  Opção de usar o **preço de ajuste (settlement)** no lugar do fechamento:
  **TradingView** (`settlement_as_close`) e **Profit/NTSL** (`PriorCote(4)` =
  "ajuste anterior") têm o dado nativo. O **cTrader** não expõe o ajuste no
  feed (spot/CFD) — fica só com o fechamento. Ver seções abaixo.
- **Níveis** = `%` fixo da baseline, cada um liga/desliga nas configurações.
  Padrão ligado: 0,60 · 1,00 · 1,20 · 1,60 · 1,80 · 2,00%.
  Extras desligados: 0,80 · 2,20 · 2,60% (2,20 e 2,60 só no TradingView).
- Dias de alta volatilidade: os níveis 1,60–2,00%+ cobrem as esticadas maiores.
- O "1%" **não** é volatilidade — é um limiar fixo (a amplitude diária real do
  WDO na B3 hoje é ~0,5%). Nenhum ADR o reproduz. Ver
  `BACKTEST_Price_Levels_Anticovardia.md` §13.

Origem: adaptação do **Método JUST** (Paulinho Lima). A lógica original (B3,
terminologia entrada/stop/alvo, POC) está no `just v1.pdf`.

---

## Arquivos

| Arquivo | Plataforma | Baseline | Status |
|---|---|---|---|
| `PriceLevels_Anticovardia_TradingView.pine` | TradingView (Pine v6) | Fechamento / Ajuste (D/W/M) | compila OK; conferir modo Ajuste |
| `PriceLevels_Anticovardia_cTrader.cs` | cTrader (cAlgo/C#) | Fechamento (D/W/M) | testar na plataforma |
| `PriceLevels_Anticovardia_ProfitPro.src` | Profit Pro/Ultra (NTSL) | Fechamento / Ajuste (`PriorCote(4)`) | testar |
| `BACKTEST_Price_Levels_Anticovardia.md` | — | — | spec p/ o motor de backtest |
| `just v1.pdf` | — | — | material original (Método JUST) |
| `5-estrategias-mercado-internacional.pdf` | — | — | referência externa |

Documentos:
- **`BACKTEST_Price_Levels_Anticovardia.md`** — spec autocontida do backtest.
  Não simula trades: mede **em quais `%` da baseline o preço reage** (grid de
  0,20 a 3,00%, passo 0,10, os dois lados), classifica cada toque
  (rejeição / impulsão / reteste / rompimento falso / consolidação / neutro),
  dá um score 0-100 por nível e roda tudo 2× (baseline Fechamento vs Ajuste).
  Gera `BACKTEST_resultados.md` (relatório em linguagem simples) +
  `BACKTEST_feedback.md` (quais níveis o indicador tem de marcar por ativo).

---

## Aparência (todas as plataformas)

| Linha | Cor | Traço |
|---|---|---|
| Baseline | cinza | pontilhado, texto "BASELINE" |
| Níveis **acima** da baseline | rosa | tracejado, texto "+X%" |
| Níveis **abaixo** da baseline | verde-azulado | tracejado, texto "-X%" |

Texto = distância do nível em `%` da baseline. Cores fixas no código;
espessura / estilo / fonte nos parâmetros. Desenha só o período atual, da
abertura até a borda direita.

---

## TradingView (`PriceLevels_Anticovardia_TradingView.pine`)

Pine Editor → colar → adicionar ao gráfico.
- `Periodo`: Diário (padrão) / Semanal / Mensal.
- `Baseline`: **Fechamento** (padrão) ou **Ajuste (settlement)**. No modo Ajuste o
  indicador usa `ticker.modify(..., settlement_as_close.on)` → a baseline passa a
  ser o **preço de ajuste diário da B3** (ou o *settlement* da bolsa). Só tem
  efeito onde o TradingView tem esse dado — **B3 WDO/WIN** e futuros **CME** têm;
  CFD/spot não têm e o valor volta a ser o fechamento. O texto da linha central
  vira "BASELINE (ajuste)". *Obs.: o ajuste só existe no diário/semanal/mensal,
  não no intradiário — o que não afeta aqui, pois a baseline é sempre `[1]`.*
- 9 níveis liga/desliga (`Nivel 1..9`), cada um com o seu `%`.
- Fonte do texto: **Grande** por padrão.
- **Painel fixo na tela** (checkbox, desligado por padrão): mostra os níveis
  num quadro ancorado na tela que **não some ao dar zoom / rolar** o gráfico
  (posição, tamanho e coluna de preço configuráveis). As linhas continuam
  no gráfico; o painel é um extra. `Mostrar linhas` desliga as linhas.
- Baseline = `request.security(tickerid, tf, close[1], lookahead_on)`.

## cTrader (`PriceLevels_Anticovardia_cTrader.cs`)

Novo Indicador → colar → Build.
- `Periodo`: Diario / Semanal / Mensal.
- 9 níveis liga/desliga.
- Baseline = fechamento da penúltima barra de `MarketData.GetBars(TimeFrame...)`;
  desenho `Chart.DrawTrendLine`/`DrawText`, redesenha em `IsLastBar`.
- O cTrader **não** expõe o preço de ajuste / settlement (feed spot/CFD), então
  esta versão usa só o fechamento. Para ancorar no ajuste, use o TradingView.
- O nome exibido vem do **nome dado ao criar o indicador** (janela "New
  Indicator") — passar o nome no `[Indicator("...")]` é obsoleto (CS0612).
  Ao criar, nomeie "Price Levels Anticovardia".

---

## Profit / NTSL — instalação e notas

Editor de Estratégias → Novo Indicador → colar `.src` → Compilar (F7) →
inserir no gráfico. **Salvar config:** clique direito → Editar Indicador →
"Salvar como padrão". Ao recompilar depois de mudar defaults, **remova e
reinsira** o indicador.

### `PriceLevels_Anticovardia_ProfitPro.src`

- Um indicador para qualquer ativo B3. Baseline = `CloseD(1)` (fechamento do
  pregão anterior).
- **`BaselineAjuste`** (0 padrão / 1): com `1`, a baseline passa a ser o
  **preço de ajuste do pregão anterior** via `PriorCote(4)` (o "ajuste
  anterior" do estudo Cotação Anterior — disponível no Pro e no Ultra). Se a
  bolsa do ativo não publica ajuste, `PriorCote(4)` volta ao fechamento. A
  linha central mostra "BASELINE (ajuste)".
- 9 níveis liga/desliga (`N1..N9_On` / `N1..N9_Pc`), simétricos.
- Desenha só o pregão atual; filtro de "dia atual" via `LastCalcDate`.
- Ao salvar no Profit, nomeie **"Price Levels Anticovardia"**.

### Limitações NTSL (por design da linguagem)
- `input` só número/booleano; sem texto; 5 estilos de linha (2 = "pontilhado").
- `HorizontalLineCustom` **não funciona dentro de `for`** → desenho desenrolado.
- Array de `String` não guarda valor por posição → texto montado na hora.
- Strings em NTSL usam **aspas duplas**.
