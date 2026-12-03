# Price Levels Anticovardia® **v2** (por Jesué Solara)

Versão fundamentada nos estudos de `estudos/` (2026-09-01/02). A v1 continua
na pasta e funcionando — a v2 não a substitui automaticamente, roda em paralelo
para comparação no gráfico.

| Arquivo | Plataforma |
|---|---|
| `PriceLevels_Anticovardia_v2_TradingView.pine` | TradingView (Pine v6) |
| `PriceLevels_Anticovardia_v2_cTrader.cs` | cTrader (cAlgo / C#) |
| `PriceLevels_Anticovardia_v2_ProfitPro.src` | Profit Pro/Ultra (NTSL) |

---

## O que mudou, e por quê

### 1. A régua deixou de ser % fixo e passou a ser a amplitude típica (ADR)

**Achado:** normalizado por ADR, o perfil de onde o preço passa o tempo é
**o mesmo** em WIN, WDO, XAUUSD, EURUSD, USDJPY e US100 — correlação média
**+0,953** entre pares (WIN×WDO +0,989; XAUUSD×USDJPY +0,997), e **+0,96 a
+0,98** entre anos dentro de cada ativo.

Em % fixo isso não acontece: `1,00%` é meio dia de amplitude no ouro e quase um
dia inteiro no dólar. A régua de ADR faz um único conjunto de faixas servir para
qualquer ativo — e é por isso que a v2 tem 6 slots em vez de 9.

O modo `% fixo (legado v1)` continua disponível, para comparar lado a lado.

### 2. Nenhum número redondo é especial

Testei as faixas redondas (0,50 / 1,00 / 1,50 / 2,00%) contra **as mesmas
deslocadas em 0,05%**, com bandas estreitas, nos 6 ativos. **Empatam em todos**
(WIN 0,033 vs 0,035; US100 0,054 vs 0,054). A curva também é lisa — sem degrau
em 1,00% nem em nenhum outro valor.

Consequência prática: não vale gastar precisão. O passo de 0,10% da v1 não
separava nada.

### 3. O rótulo passou a ser a frequência de toque

`−0,65 ADR · 29%` quer dizer: **o preço alcança essa faixa em 29% dos pregões.**

É o número que responde à pergunta operacional — *"vale deixar ordem aqui?"* — e
que você pode conferir contando no gráfico. Ele te vende o **preço da paciência**:

| faixa | toca em | leitura |
|---|---|---|
| ±0,45 ADR | **43%** | desconto/prêmio leve, quase todo dia |
| ±0,65 ADR | **29%** | região de interesse |
| ±0,95 ADR | **16%** | desconto/prêmio real |
| ±1,25 ADR | **8%** | extremo |

Desvio entre os 6 ativos: **±1 ponto** na maior parte da curva. A curva completa
está embutida nos três arquivos e é interpolada — se você mover uma faixa para
0,80 ADR, o rótulo mostra a frequência daquela distância.

### 4. Caixa de valor justo

A faixa onde o preço passa **~50% do pregão**. Meia-largura medida por ativo:

| ativo | meia-largura (×ADR) |
|---|---|
| WIN | 0,37 |
| WDO | 0,35 |
| XAUUSD | 0,23 |
| EURUSD | 0,23 |
| USDJPY | 0,22 |
| US100 | 0,17 |

**A B3 tem valor justo duas vezes mais largo que o Nasdaq**, relativo à própria
amplitude — por isso é parâmetro, não constante. Padrão 0,35 no Pine e no NTSL
(perfil B3); 0,22 no cTrader (perfil FX). Ajuste conforme o ativo.

No Profit a caixa vira **duas linhas** (NTSL não tem retângulo).

---

## Continua sendo um indicador NEUTRO

Não marca entrada, stop nem alvo. E **não diz direção** — isso foi testado e
rejeitado, não é omissão:

| o que foi testado | resultado |
|---|---|
| A região dá vantagem operacional? | **Não.** Medindo do fechamento da barra que chega na região, a vantagem é negativa nos 6 ativos. O positivo da 1ª medição era artefato de medir a partir do centro da banda — um preço que não se consegue. |
| Dá pra dizer se o preço vai subir ou cair pela posição dele? | **Não.** Só 23 de 178 células com viés de IC fora do zero (acaso daria ~5%), e as significativas se **contradizem entre ativos**. |
| Dá pra projetar quanto o dia ainda estende? | **Não.** Estabilidade entre anos de +0,39 (WIN) a +0,54 (WDO) — fraco demais. Quem manda é o relógio, não o estado do dia. |
| O preço tende a reverter na região? | **Só na B3, e pouco.** P(ser o fundo do dia \| chegou lá) sobe de ~15% no miolo para ~25% nas faixas fundas no WIN/WDO; em XAU/US100/JPY é plano. Ou seja: mesmo na faixa mais funda, **3 em 4 vezes o preço ainda vai mais fundo.** |

O que sobreviveu foi só a descrição: **onde o mercado aceita negociar e onde ele
só atravessa.** É isso que a v2 desenha.

---

## Parâmetros

Comuns às três plataformas:

- **Regua** — `ADR (recomendado)` ou `% fixo (legado v1)`
- **AdrPeriodos** — pregões da amplitude típica (padrão 14). Anti-lookahead:
  começa em D−1, nunca usa o pregão em formação.
- **Baseline** — fechamento do período anterior. Opção de **ajuste/settlement**
  no TradingView (`settlement_as_close`) e no Profit (`PriorCote(4)`); o cTrader
  não expõe esse dado (feed spot/CFD).
- **Faixas 1–6** — em ADR (padrão `0,45 / 0,65 / 0,95 / 1,25`, com `1,55` e
  `1,95` desligadas) ou em % no modo legado.
- **ValorJusto** — liga/desliga + meia-largura em ADR.
- **MostrarFrequencia** — o `· 29%` no rótulo.

### Instalação

Igual à v1 (ver `README.md`):
- **TradingView:** Pine Editor → colar → adicionar ao gráfico.
- **cTrader:** Novo Indicador → colar → Build. Nomeie
  "Price Levels Anticovardia v2".
- **Profit:** Editor de Estratégias → Novo Indicador → colar → F7 → inserir.
  Salvar config: botão direito → Editar Indicador → "Salvar como padrão".
  Ao recompilar depois de mudar defaults, **remova e reinsira** o indicador.

---

## Base do estudo

| | |
|---|---|
| Ativos | WIN, WDO (B3) · XAUUSD, EURUSD, USDJPY, US100 (Dukascopy/cTrader) |
| Pregões | 299 a 925 por ativo, M5 |
| Método | `estudos/perfil_regioes.py` — tempo no preço, visitas, onde caem os extremos do dia, percentil empírico |
| Rigor | anti-lookahead por construção; IC por bootstrap em **blocos por dia** (barras do mesmo dia não são independentes); validação por **estabilidade** entre anos e entre ativos, não por backtest de lucro |
| Relatório | https://claude.ai/code/artifact/0f3e83bf-e438-4ced-89f4-a5f914b3fa7d |

Documentos relacionados no repositório: `ROTEIRO_ESTUDOS_REGIOES.md`,
`FONTES_DADOS_BACKTEST_PriceLevels.md`, `CHANGELOG.md` (entradas de 2026-09-01/02).
