# Backtest — Price Levels Anticovardia®

> **Especificação para rodar num motor de backtest.** Autocontida: tudo o que
> o motor precisa está aqui. Não depende de nenhum outro arquivo.

---

## 1. Objetivo

O indicador **Price Levels Anticovardia®** é **neutro**: traça uma **baseline**
(referência de valor justo do período anterior) e, a partir dela, **linhas
horizontais em percentuais fixos** (`±0,60%`, `±1,00%`, `±1,20%` …) onde o
preço costuma reagir. Não marca entrada, stop nem alvo.

Este backtest **não simula trades**. Ele responde a uma pergunta:

> **Em quais variações percentuais da baseline o preço mais reage — e como
> (rejeição, reteste, impulsão, consolidação)?**

Saída: um **relatório em linguagem simples** (`BACKTEST_resultados.md`) e um
**feedback acionável** (`BACKTEST_feedback.md`) dizendo **quais níveis o
indicador não pode deixar de marcar** em cada ativo.

---

## 2. As duas baselines (só estas duas)

A baseline é calculada **uma vez por período** (dia de pregão, por padrão) a
partir do período **anterior**, e vale para o período inteiro.

### Baseline A — FECHAMENTO (padrão)
```
baselineA(dia D) = fechamento (último negócio) do pregão D-1
```
Dado universal — existe para qualquer ativo e qualquer feed.

### Baseline B — AJUSTE (settlement / preço de ajuste)
```
baselineB(dia D) = preço de ajuste diário do pregão D-1
```
Preço oficial que a bolsa/clearing calcula no fim do pregão (é a base do
ajuste diário / mark-to-market). **≠ último negócio** — costuma diferir alguns
ticks, mais em dias voláteis.

- **B3:** média ponderada da janela de fechamento (WDO 1º vencimento); WIN
  herda o ajuste do IND; vencimentos seguintes arbitrados pela curva de DI.
- **CME e outras bolsas de futuros:** *daily settlement* (VWAP da janela de
  settlement definida pela bolsa).
- **CFD / spot:** **não existe** ajuste. Nesses ativos, rodar só a Baseline A.

O motor precisa, portanto, de **duas séries diárias** por ativo (quando
houver): fechamento e settlement.

### O que comparar
Rodar **todo o estudo (§4 em diante) duas vezes** — uma com a Baseline A,
outra com a Baseline B — e, por ativo, dizer:
- com qual baseline os níveis `%` produzem reações **mais fortes e mais
  consistentes** (maior taxa de rejeição/reteste, menor ruído);
- se a diferença é **relevante** ou **desprezível** (se for desprezível, o
  padrão fica no Fechamento por ser universal).

---

## 3. Dados de entrada

| Item | Especificação |
|---|---|
| **Ativos** | Todos os que o operador usa. Início: **WDO, WIN, XAUUSD, MNQ**. Acrescentar os demais da lista fornecida. |
| **Histórico** | O **maior disponível** por ativo (alvo ≥ 5 anos; mínimo 2). Registrar no relatório o intervalo efetivo de cada ativo. |
| **Barras intradiárias** | 1 min para B3; 1–5 min para XAUUSD/MNQ. Timeframe menor = "toque" e excursão mais precisos. |
| **Séries diárias** | fechamento diário **e** settlement diário (este último quando existir). |
| **Período da baseline** | Diário (padrão). Opcional: repetir com Semanal (baseline = fech./ajuste da semana anterior) num bloco separado — não misturar com o diário. |
| **Fuso** | Normalizar tudo ao fuso da bolsa do ativo. Registrar o horário de virada de período (ex.: WDO/WIN viram às 09:00 BRT; MNQ RTH às 09:30 ET). |
| **Contrato** | Usar série **contínua ajustada** (roll por volume/OI) OU o 1º vencimento com roll documentado — manter o mesmo critério para as duas baselines. |

---

## 4. Grid de níveis

Para cada baseline `B` de cada dia, gerar as linhas:
```
nivel(sinal, p) = B * (1 + sinal * p/100)        sinal ∈ {+1, -1}
```

- **`p`:** de **0,20% a 3,00%**, passo **0,10%** → **30 níveis por lado**, 60 no total.
- Os dois lados são medidos **separadamente** (`+p` acima da baseline, `-p`
  abaixo) — a reação pode ser assimétrica (o ativo sobe diferente de como cai).
- Cada `p` é só uma linha. Não há papel (entrada/stop/alvo).

---

## 5. Classificação da reação em cada nível

Percorrer as barras do **dia de operação** em ordem cronológica. Para cada
nível `L = nivel(sinal, p)`, no **primeiro toque** do dia:

### 5.1 Eventos

| Evento | Definição operacional |
|---|---|
| **Toque** | `high` (para `-p`, `low`) da barra alcança `L` dentro da tolerância `T`. Pré-condição de tudo abaixo. Registrar a barra e o horário do toque. |
| **Rejeição** | depois do toque, o preço se afasta **≥ `X`** na direção da baseline **sem que nenhuma barra feche além de `L`** dentro da janela `Z`. O nível segurou (S/R). |
| **Impulsão** | uma barra **fecha além de `L`** (na direção contrária à baseline) **e** o preço avança mais **≥ `Y`** na mesma direção dentro de `Z`, sem voltar a tocar `L`. O nível funcionou como gatilho de expansão. |
| **Reteste** | rompe (fecha além de `L`), depois **volta e toca `L`** de novo dentro de `Z` e, a partir daí, se afasta **≥ `X`** na direção do rompimento. O nível "virou de mão". |
| **Rompimento falso** | fecha além de `L`, mas o preço volta para o lado da baseline e **cruza `L` de volta** em ≤ `Z`, sem ter confirmado impulsão. (Rejeição atrasada.) |
| **Consolidação** | depois do toque o preço fica **lateral em torno de `L`** — toda barra dentro de `±X` de `L` — por **≥ `C` barras** consecutivas. O nível age como ímã / zona de absorção. |
| **Neutro** | toca e atravessa `L` sem rejeição, sem impulsão e sem consolidação mensuráveis dentro de `Z`. Ruído. |

### 5.2 Classificação primária e flags

Um toque recebe **uma** classe primária, por esta prioridade:

```
Impulsão  >  Reteste  >  Rompimento falso  >  Rejeição  >  Consolidação  >  Neutro
```

Além da classe primária, registrar **flags secundários** que também
ocorreram na janela `Z` (ex.: `impulsao + retestou_depois`,
`rejeicao + consolidou_antes`). Servem para o relatório detalhado.

### 5.3 Toques subsequentes

O 1º toque do dia define a classe primária do nível naquele dia. Toques
seguintes do mesmo nível no mesmo dia são contados à parte
(`n_toques_extra`, e a classe de cada um) — um nível muito re-tocado no
mesmo dia é informação útil.

### 5.4 Direção de aproximação

Registrar se o preço chegou ao nível **vindo da baseline** (afastando-se) ou
**voltando em direção à baseline** (aproximando-se) — a reação costuma
diferir.

---

## 6. Parâmetros de sensibilidade

| Par. | Significado | Conjunto central | Varredura de robustez |
|---|---|---|---|
| `T` | tolerância do toque | ±1 tick | ±1, ±2 ticks |
| `X` | afastamento que conta como reação | 0,25% | 0,10% · 0,15% · 0,25% · 0,40% · 0,25·ATR · 0,50·ATR |
| `Y` | continuação que confirma impulsão | 0,25% | 0,15% · 0,25% · 0,40% |
| `Z` | janela de observação após o toque | 60 min | 15 · 30 · 60 · 120 min · "resto do dia" |
| `C` | barras mínimas p/ consolidação | 20 | 10 · 20 · 30 |

- `ATR` = ATR(14) diário do ativo, em % do preço, no dia do toque.
- O **ranking de níveis** do relatório usa o **conjunto central**.
- Rodar as varreduras e **confirmar que o top-N de níveis por ativo se mantém**
  nas outras combinações. Marcar como *frágil* todo nível cujo score bom só
  aparece num ajuste específico de `X/Y/Z/C`.

---

## 7. Métricas por nível

Chave = `(ativo, baseline, lado, p)`. Agregar sobre todo o histórico:

- **n_toques** e **taxa_de_toque** = % de dias em que o preço alcança o nível.
- **% rejeição · % impulsão · % reteste · % rompimento_falso · % consolidação · % neutro** (soma = 100% dos toques).
- **excursão_além** — o quanto o preço "fura" o nível depois de tocar
  (média e mediana, em % e em ticks/pontos).
- **excursão_de_volta** — o quanto o preço anda de volta em direção à
  baseline depois do toque (MFE de um fade hipotético entrando no nível),
  em % e em múltiplos de ATR.
- **tempo_até_reação** — barras/minutos do toque até o afastamento `X`
  (média e mediana).
- **segmentações:** por **horário** (faixas), **dia da semana**,
  **mês/trimestre**, **regime de volatilidade** (dia com ATR% acima/abaixo
  da mediana), **direção de aproximação** (§5.4).
- **consistência_temporal:** repetir `% rejeição + % reteste` por **ano** (ou
  semestre) e reportar o desvio. Nível bom = estável ao longo dos anos.

---

## 8. Score de qualidade do nível (0–100)

Por `(ativo, baseline, lado, p)`:

| Componente | Definição | Peso |
|---|---|---|
| `reacao_util` | `% rejeição + % reteste + % consolidação` (o preço "respeita" o nível) | 0,35 |
| `nitidez` | `(% rejeição + % reteste) / (% neutro + % rompimento_falso + ε)` | 0,25 |
| `relevancia` | função da `taxa_de_toque`: penaliza `< ~15%` (quase nunca tocado) **e** `> ~90%` (perto demais, qualquer coisa toca) | 0,15 |
| `consistencia` | `1 − desvio_normalizado(reacao_util por ano)` | 0,15 |
| `retorno` | `excursão_de_volta` média, normalizada entre os níveis do ativo | 0,10 |

Normalizar cada componente para `[0,1]` **dentro de cada ativo** (min–max ou
percentil) e:
```
score = 100 * (0,35*reacao_util_n + 0,25*nitidez_n + 0,15*relevancia_n
             + 0,15*consistencia_n + 0,10*retorno_n)
```
Documentar no relatório a fórmula e a normalização usadas. Pesos são
ajustáveis — se mudar, registrar.

---

## 9. Pseudocódigo

```
ENTRADAS:
  barras_intraday[ativo]      # OHLCV, timeframe do §3
  fechamento_diario[ativo]    # série diária
  settlement_diario[ativo]    # série diária (pode não existir)
  T, X, Y, Z, C               # §6 (conjunto central + varreduras)

PARA cada ativo:
  PARA baseline_tipo EM {FECHAMENTO, AJUSTE}:
    SE baseline_tipo == AJUSTE E não há settlement_diario[ativo]: PULA

    PARA cada dia de pregão D (a partir do 2º com dados):
      Dprev = último pregão com dados antes de D
      B = (baseline_tipo == FECHAMENTO) ? fechamento_diario[Dprev]
                                        : settlement_diario[Dprev]
      SE B inválido ou <= 0: continua

      # gera os 60 níveis
      PARA sinal EM {+1, -1}:
        PARA p DE 0.20 ATÉ 3.00 PASSO 0.10:
          L = B * (1 + sinal * p/100)
          estado[sinal,p] = { tocado:false }

      bars = barras_intraday do dia D (cronológico)
      PARA i, b EM enumerate(bars):
        PARA cada (sinal, p) com estado não-tocado:
          L = B * (1 + sinal*p/100)
          preco_extremo = (sinal == +1) ? b.high : b.low
          SE alcançou(preco_extremo, L, T):
            estado[sinal,p].tocado = true
            janela = bars[i : i + Z_em_barras]        # ou até fim do dia
            classe, flags, métricas = classifica(L, sinal, B, janela, X, Y, C)
            registra(ativo, baseline_tipo, D, sinal, p, classe, flags, métricas,
                     horário=b.time, aprox=direção_de_aproximação(bars, i, L, B),
                     gap = (i == 0 e abriu além de L))
        # toques subsequentes de níveis já tocados: registra à parte

  # agrega tudo
  PARA cada (ativo, baseline, lado, p):
    calcula métricas §7
    calcula score §8
  gera BACKTEST_resultados.md  (§10)
  gera BACKTEST_feedback.md    (§11)


função classifica(L, sinal, B, janela, X, Y, C):
  dir_afastar = sinal            # +1: acima da baseline, afastar = subir
  dir_baseline = -sinal          # voltar para a baseline
  fechou_alem = existe barra na janela com close além de L (na direção dir_afastar)

  SE fechou_alem:
    avançou_Y = preço foi >= Y além de L (dir_afastar) sem retocar L
    voltou_L  = preço cruzou L de volta (dir_baseline) dentro da janela
    SE voltou_L e depois afastou >= X na dir_afastar de novo: return RETESTE
    SE avançou_Y e não voltou_L: return IMPULSAO
    SE voltou_L: return ROMPIMENTO_FALSO
  SENÃO:
    afastou_baseline = preço foi >= X na dir_baseline sem nenhum close além de L
    SE afastou_baseline: return REJEICAO
    SE todas as barras da janela ficaram dentro de ±X de L por >= C barras:
      return CONSOLIDACAO
  return NEUTRO
  # (registrar flags secundários mesmo quando a classe primária já foi decidida)
```

---

## 10. Cuidados metodológicos

- **Sem look-ahead.** A baseline de D usa só dados fechados até o fim de
  D-1. O settlement de D-1 é publicado após o fechamento de D-1 → é válido
  usar em D.
- **Feriado / fim de semana:** "pregão anterior" = último pregão com dados.
- **Gap de abertura:** se o dia abre já além de um nível, esse nível conta
  como **tocado no `open`** — marcar com flag `gap` e reportar essas
  ocorrências separadamente (a reação a um nível "aberto em cima" é diferente).
- **Roll de contrato:** no dia do roll, pular o cálculo (ou usar a série
  contínua ajustada). Documentar o critério.
- **Ativo sem settlement:** roda só a Baseline A; deixar isso explícito no
  relatório.
- **Mesmos `T/X/Y/Z/C`** para todos os ativos na comparação principal.
- **Walk-forward leve:** dividir o histórico em blocos anuais; verificar se o
  **top-N de níveis por ativo** se mantém de bloco para bloco. Reportar a
  degradação.
- **Robustez:** o bom nível é um **platô** — os vizinhos (`p ± 0,10 / 0,20%`)
  têm score parecido. Nível "bom" isolado entre vizinhos ruins = suspeito.
- **Custos:** irrelevantes aqui (não há trade simulado, só medição de reação).

---

## 11. Saída 1 — `BACKTEST_resultados.md` (relatório, linguagem simples)

Para o operador ler. **Regras de redação:** frases curtas; **o número sempre
junto da afirmação** ("rejeita em 64% dos toques", nunca "rejeita bastante");
zero recomendação de entrada/stop/alvo (o indicador é neutro).

```
# Resultados do backtest — Price Levels Anticovardia

## Resumo (5 linhas)
- <quais % marcar, qual baseline, por ativo — o essencial>

## Como foi medido (1 parágrafo)
- <baseline, grid de %, o que conta como rejeição / impulsão / reteste /
   consolidação, janela de observação — em linguagem simples>

## Por ativo

### WDO
- Período analisado: <início> a <fim>  (<N> pregões)
- Baseline recomendada: <Fechamento | Ajuste>  — <motivo em 1 frase>
- Níveis que o preço MAIS respeita (do melhor para o pior):
    +1,00%   score 87   rejeita 64% · reteste 12% · fura em média 0,18%
    -1,00%   score 83   ...
    +1,20%   score 79   ...
- Níveis que são só ruído (não marcar): <lista>
- Diferença entre subir e cair: <assimetria, se houver>
- Quando os níveis funcionam melhor: <horário / regime de volatilidade>
- Tabela completa (todos os % de 0,20 a 3,00, os dois lados): anexo <arquivo>

### WIN / XAUUSD / MNQ / ...   (mesmo formato)

## Fechamento vs Ajuste
- <por ativo: com qual baseline os níveis ficaram mais nítidos, e o quanto>

## Anexos
- CSV por ativo: (ativo, baseline, lado, p, n_toques, taxa_toque,
  %rejeição, %impulsão, %reteste, %romp_falso, %consolidação, %neutro,
  excursão_além, excursão_volta, tempo_reação, score, frágil?)
- Gráfico score × p (curva por lado, por baseline) de cada ativo
```

---

## 12. Saída 2 — `BACKTEST_feedback.md` (o que mudar no indicador)

Curto e acionável — para o Claude aplicar no código numa próxima sessão.

```
# Feedback do backtest → configuração do indicador

## Baseline padrão por ativo
- WDO:  <Fechamento | Ajuste>  — motivo
- WIN:  ...
- XAUUSD: ...   (se só Fechamento por falta de settlement, dizer)
- MNQ:  ...

## Níveis que o indicador NÃO PODE deixar de marcar (ligados por padrão)
- WDO:   ±0,60 ; ±1,00 ; ±1,20 ; ...    (score de cada)
- WIN:   ...
- XAUUSD: ...
- MNQ:   ...
- (se um lado for assimétrico, listar + e − separados)

## Níveis a deixar DESLIGADOS por padrão (existem como opção, mas são ruído)
- <por ativo>

## Níveis novos a acrescentar aos slots do indicador
- <ex.: "XAUUSD reage forte em 2,40% — hoje não há slot; adicionar">
- <ex.: "MNQ: 0,30% e 0,45% aparecem muito — o menor slot hoje é 0,60">

## Ajustes de default sugeridos
- <ex.: "permitir passo de 0,10 no % dos slots"; "nº de slots">

## Divergências dado × plataforma
- <ex.: "o PriorCote(4) do Profit difere do settlement do provedor em X ticks">

## Veredito
- Baseline por Ajuste vale a pena? <sim | não | depende do ativo> — 1 linha
- Assimetria + / − é relevante? <sim | não> — 1 linha
```

---

## 13. Contexto (o que já se sabe, não precisa re-descobrir)

1. **O "1%" do método não é volatilidade — é um limiar fixo.** Na tela, a
   amplitude diária real do WDO na B3 hoje é ~0,5%, mas o `%` fixo de 1% (e
   múltiplos) crava os pontos de reação. Nenhuma fórmula de ADR/ATR/excursão
   reproduz isso. Por isso o indicador é `%` fixo e o backtest estuda **quais
   `%`**, não fórmulas de banda dinâmica.
2. **Ponto de partida (B3):** o preço respeita bem `±1,00 / 1,20%`, e estica a
   `1,60–2,00%+` em dias de alta volatilidade. O backtest confirma/ajusta e diz
   **o que ligar por padrão em cada ativo**.
3. **Baseline ≠ nível.** Baseline = referência de valor justo do dia anterior;
   níveis = `%` fixos dela.
4. **Origem:** Método JUST (Paulinho Lima), `%` fixo do fechamento anterior,
   validado na B3. Detalhe do método original em `just v1.pdf`.
