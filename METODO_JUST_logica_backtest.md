# Método Anticovardia® / JUST — Lógica para backtesting

> Especificação para implementar o backtest do zero em qualquer linguagem.
>
> - **JUST** (Paulinho Lima) = origem. `%` fixo do fechamento/POC do dia
>   anterior. **Validado na B3** (WDO com fechamento, WIN com POC — o preço
>   respeita bem os níveis). Fonte: PDF *"Método JUST — Aplicações Técnicas"*.
> - **Anticovardia® (Jesué Solara)** = evolução. Mesma estrutura, mas a
>   distância dos níveis pode ser `%` fixo **(Modo 0)** ou `k × volatilidade`
>   **(Modo 1)**, e a âncora pode vir de sessões (POC / Mid / Fechamento).
>   Para levar o método a mercado 24h (XAUUSD, MNQ…).
> - Implementações de referência nesta pasta:
>   `Anticovardia_WDO_ProfitPro.src`, `Anticovardia_WIN_ProfitPro.src`
>   (NTSL), `Anticovardia_TradingView.pine`, `Anticovardia_cTrader.cs`.
> - Ativos do backtest: **WDO, WIN, XAUUSD, MNQ**.

---

## 0. O que já sabemos (não precisa re-descobrir no backtest)

1. **O "1%" do JUST não é volatilidade — é um limiar fixo.** Testado na tela:
   a amplitude diária real do WDO na B3 hoje é ~0,5%, mas o `%` fixo de 1%
   crava os pontos de reversão. Nenhuma fórmula de ADR/ATR/excursão reproduz
   o 1% (com `k≈0,9` a banda sai na metade). Ver §12.3.
2. **Âncora ≠ banda.** São escolhas independentes. Âncora = 1 sessão anterior
   (fechamento OU POC OU mid do range). Banda = Modo 0 (`%`) ou Modo 1
   (`k × vol` de N dias).
3. **B3:** WDO → fechamento anterior; WIN → POC do pregão anterior. Ambos com
   `%` fixo 1,00 / 0,20 / 0,40. Isso é a **referência-ouro** — o backtest
   compara tudo contra isso.
4. **Payoff 2:1 fixo** (stop 0,20% / alvo 0,40% da entrada). O stop é curto —
   `MAE/MFE` é a métrica que diz se ele é curto demais.
5. **Pergunta central do backtest:** o Modo 1 (dinâmico) OU o Mid-do-range
   melhoram a expectativa contra o `%` fixo em ALGUM ativo? Se só empatam →
   `%` fixo vence por simplicidade. E: o método funciona fora da B3?

O backtest **não** para nas versões V1–V7: deve **refinar** e achar o melhor
setup possível por ativo (§14), e entregar um relatório completo (§13) + um
arquivo `BACKTEST_feedback.md` (§13.7) que eu leio depois para alterar o código.

---

## 1. Visão geral

O JUST é um sistema de **volatilidade por variação percentual**. Uma vez por
sessão (dia, por padrão) define-se um preço de **referência** e projetam-se
faixas de **±1%**. O trader deixa ordens pendentes:

- **Venda** na faixa **acima** da referência (região "cara").
- **Compra** na faixa **abaixo** da referência (região "barata").

Não há leitura de padrão gráfico. Só se opera se o preço **chegar** às regiões
pré-definidas. Pode ser 100% automatizado com ordens OCO deixadas antes da
abertura.

---

## 2. Referência (base) — a "linha JUST"

Calculada **uma vez por sessão** e válida para a sessão inteira.

### 2.1 Variante FECHAMENTO (1ª variação)
```
base = fechamento (close) da sessão anterior
```

### 2.2 Variante POC (2ª variação — "Acúmulo")
```
base = POC da sessão anterior
     = preço de maior volume negociado na sessão anterior
       (Point of Control do Volume Profile)
```

**Aproximação do POC** (quando não há Volume Profile nativo / dados de tick):
```
tick   = incremento mínimo de preço do ativo
passo  = tick * AgrupamentoTicks           (padrão: 2)
buckets = mapa preço->volume, iniciado zerado

para cada barra b da sessão anterior:
    n = round((b.high - b.low) / passo)            # nº de faixas na barra
    se n < 1: n = 1
    vol_por_faixa = b.volume / n                    # distribui uniforme
    para k de 0 até n:
        preco_faixa = b.low + k * passo
        buckets[bucketIndex(preco_faixa)] += vol_por_faixa

POC = preço central do bucket de maior volume acumulado
```
- `b.volume` = **contratos** (`Quantity`) por padrão, ou **financeiro**
  (`Volume`) — parâmetro `PocTipoVolume`.
- Precisão aumenta com timeframe menor (mais barras) ou dados tick a tick.
- Se não houver 1 sessão anterior completa → **fallback** para o fechamento
  anterior.

### 2.3 Sessão
- Padrão: **dia de pregão** (Diário).
- Variante Fechamento também aceita **Semanal** e **Mensal** (para testes).
  Semanal: base = fechamento da semana anterior. Mensal: mês anterior.
- POC: só Diário faz sentido (a aproximação reinicia por dia).
- "Sessão anterior" = último dia/semana/mês de pregão com dados (pula fim de
  semana e feriado).

---

## 3. Níveis (linhas)

Níveis **simétricos**: o mesmo `k` para os dois lados.
`lado`: `+1` = venda (acima da âncora), `−1` = compra (abaixo).

```
preco_nivel = base + lado * k * u        # u = unidade da banda (§6, passo 2)
```

### 3.1 Configuração padrão (validada — Modo 0, `u = base/100`)

| Papel | Venda (`+`) | Compra (`−`) | `k` (= % da âncora) |
|---|---|---|---|
| **Entrada** | `base × 1,0100` | `base × 0,9900` | 1,00 |
| **Stop**    | `base × 1,0120` | `base × 0,9880` | 0,20 da entrada (= 1,20 da âncora) |
| **Alvo**    | `base × 1,0060` | `base × 0,9940` | 0,40 da entrada (= 0,60 da âncora) |

Até 3 alvos (A2 = 0,60 e A3 = 0,80 vêm desligados). Payoff Alvo1:Stop = **2:1**.

### 3.2 Modo "medir da entrada" (`MedirDaEntrada = true`)

Fiel ao texto do PDF (STOP 0,20% e GANHO 0,40% **a partir do preço de
entrada**):

```
entrada_venda = base * 1.01
stop_venda    = entrada_venda * (1 + 0.20/100)   = entrada_venda * 1.002
alvo_venda    = entrada_venda * (1 - 0.40/100)   = entrada_venda * 0.996

entrada_compra = base * 0.99
stop_compra    = entrada_compra * (1 - 0.20/100) = entrada_compra * 0.998
alvo_compra    = entrada_compra * (1 + 0.40/100) = entrada_compra * 1.004
```

Diferença para o modo "do JUST" = só o efeito de composição
(`1.01 * 1.002 = 1.01202` vs `1.012`), **≈ 0,002%** — desprezível para
trade, mas relevante se o backtest exigir precisão de tick.

### 3.3 Exemplos numéricos (do PDF)

**Fechamento 5.597,50:**
- JUST+ = 5.597,50 × 1,01 = **5.653,48**
- JUST− = 5.597,50 × 0,99 = **5.541,53**
  *(o PDF escreve 5.551,50 — é erro de digitação; 1% de 5.597,50 ≈ 56)*

**POC/Acúmulo 5.583,00:**
- JUSTa+ = 5.583,00 × 1,01 = **5.638,83** (≈ 5.639)
- JUSTa− = 5.583,00 × 0,99 = **5.527,17** (≈ 5.528)

**Stop/Ganho de uma compra em 5.528,00 (modo "da entrada"):**
- STOP = 5.528,00 × 0,998 = **5.516,94** (≈ 5.517)
- GANHO = 5.528,00 × 1,004 = **5.550,11** (≈ 5.550)

---

## 4. Regras de operação (seção "EXECUÇÃO" do PDF)

1. Ao **início da sessão** (ou antes da abertura), com a base já calculada,
   coloca-se:
   - **SELL LIMIT** em `entrada_venda`
   - **BUY LIMIT** em `entrada_compra`
2. Quando o preço **atinge** um limite → posição aberta naquele preço.
3. Posição **vendida** (entrou em `entrada_venda`):
   - **Stop** em `stop_venda` (acima) → prejuízo
   - **Alvo** em `alvo_venda` (abaixo) → lucro
4. Posição **comprada** (entrou em `entrada_compra`):
   - **Stop** em `stop_compra` (abaixo) → prejuízo
   - **Alvo** em `alvo_compra` (acima) → lucro
5. Sai no que for tocado primeiro (stop ou alvo).

O método é **intradiário**: as ordens/valores valem para a sessão corrente e
são recalculados na sessão seguinte.

---

## 5. Parâmetros de backtest (NÃO definidos pelo método — decidir)

Estes pontos o PDF não especifica. Escolher e documentar no backtest:

| Tema | Opções | Sugestão inicial |
|---|---|---|
| Momento de colocar as ordens | pré-abertura / na abertura / avaliar intrabar | na abertura da sessão |
| Gatilho de execução | toque (high/low da barra) / fechamento da barra | toque |
| Preço de preenchimento | preço exato do nível / pior entre nível e open (gap) | preço do nível; em gap, `open` |
| Re-entrada no mesmo lado após stop/alvo | sim / não | **não** (1 trade por lado por sessão) |
| Os dois lados podem operar no mesmo dia | sim / não | sim |
| Se stop e alvo caem na mesma barra | assume stop / assume alvo / usar timeframe menor | **assume stop** (conservador) |
| Fim de sessão com posição aberta | fecha no close / mantém / stop-and-reverse | **fecha no close da sessão** |
| Vários alvos ativos | saída total no 1º / parciais | saída total no alvo mais próximo |
| Custos | spread + corretagem + slippage | incluir (ex.: 1 tick de slippage por perna) |
| Gap além do stop na abertura | preenche no open / registra pior caso | preenche no `open` |

---

## 6. Pseudocódigo do backtest (uma sessão de operação)

```
PARAMETROS DA CONFIG:
  ancora_modo  : FECHAMENTO | POC | MID_RANGE
  sessao_ref   : janela HH:MM-HH:MM + timezone (de onde vem a ancora)
  banda_modo   : PERC_FIXO | K_VOL | FRACAO_RANGE
  k_ent, k_stop, k_alvo   (interpretados conforme banda_modo)
  vol_medida, vol_N       (só K_VOL: RANGE | EXCURSAO | TRUE_RANGE ; N dias)
  medir_da_entrada        (bool)
  + decisoes da §5

para cada sessao de operacao S (a partir da 2ª com dados):

    # --- 1. ancora (da sessao de referencia ANTERIOR a S) ---
    R = ultima instancia completa de sessao_ref antes de S
    se ancora_modo == FECHAMENTO : base = close(ultima barra de R)
    se ancora_modo == POC        : base = poc_aprox(barras de R)   # §2.2
    se ancora_modo == MID_RANGE  : base = (max(R) + min(R)) / 2
    w = max(R) - min(R)                                 # largura do range de R
    se base <= 0: continua

    # --- 2. unidade da banda ---
    se banda_modo == PERC_FIXO    : u = base / 100          # k vira %
    se banda_modo == K_VOL        : u = media(vol_medida, vol_N) dias
    se banda_modo == FRACAO_RANGE : u = w

    # --- 3. niveis (simetricos) ---
    ev = base + k_ent * u ;  ec = base - k_ent * u
    se medir_da_entrada:
        sv = ev + k_stop*u ; av = ev - k_alvo*u
        sc = ec - k_stop*u ; ac = ec + k_alvo*u
    senao:  # medido da ancora
        sv = base + k_stop*u ; av = base + k_alvo*u
        sc = base - k_stop*u ; ac = base - k_alvo*u

    pos = FLAT ; lado_feito = {venda:false, compra:false}

    # --- 4. varre as barras de S (ordem cronologica) ---
    para cada barra b em S:
        se pos == FLAT:
            se not lado_feito.venda and b.high >= ev:
                pos = SHORT ; entry = ev ; lado_feito.venda = true
            senao se not lado_feito.compra and b.low <= ec:
                pos = LONG ; entry = ec ; lado_feito.compra = true

        se pos == SHORT:
            hit_stop = b.high >= sv ; hit_alvo = b.low <= av
            resultado = hit_stop ? STOP : hit_alvo ? ALVO : nenhum   # stop tem prioridade
            se saiu: registra_trade(SHORT, entry, exit, resultado, MAE, MFE); pos = FLAT

        se pos == LONG:  # espelhado

    # --- 5. fim de sessao ---
    se pos != FLAT:
        fecha no close da ultima barra de S ; registra_trade(..., EOD)
```

**Reproduzir o `%` fixo validado:** `banda_modo = PERC_FIXO`,
`medir_da_entrada = true`, `k_ent = 1.00 · k_stop = 0.20 · k_alvo = 0.40`.

---

## 7. Variantes = âncora × banda

| Âncora | Banda | Nome / uso |
|---|---|---|
| Fechamento anterior | `%` fixo | **JUST Fechamento** — WDO (validado) |
| POC do pregão anterior | `%` fixo | **JUST POC** — WIN (validado) |
| Fechamento / POC | `k × vol` | Anticovardia Modo 1 — teste / internacional |
| Mid do range (máx+mín)/2 | `%` fixo / `k × vol` / fração do range | Anticovardia Mid-Range — o "sweep & revert" |

- **Níveis, regras de execução e saídas são IDÊNTICOS** em todas — só muda a
  âncora e a unidade da banda.
- POC e Mid-Range exigem dados intradiários da sessão de referência.
- `k × vol` exige ≥ 25 pregões de OHLC diário.

---

## 8. Casos de borda

- **Histórico insuficiente** (sem sessão anterior) → sem base → sem sinais.
- **Fim de semana / feriado** → "sessão anterior" = último pregão.
- **Gap de abertura** além de um nível → decidir preenchimento (ver §5).
- **POC** em TF alto (ex.: diário) → aproximação ruim; usar ≤ 5 min.
- **Preço nunca toca** as entradas no dia → sem trade nesse dia.
- **Ativo diferente de WDO/WIN** → o método é calibrado para índice/dólar
  futuro; 1% em ações pode ser pequeno/grande demais.

---

## 9. Parâmetros (nomes da implementação Anticovardia)

| Parâmetro | Default | Descrição |
|---|---|---|
| `Modo` | 0 = % fixo | 0 = `%` da âncora · 1 = `k × volatilidade` |
| âncora | Fechamento (WDO) / POC (WIN) | fechamento · POC · mid do range da sessão ref |
| `MedirDaEntrada` | 1 | 1 = stop/alvo medidos da entrada · 0 = da âncora |
| `Ent_K` | 1,00 | Modo 0: % · Modo 1: multiplicador da vol |
| `Stop_K` | 0,20 | idem |
| `A1_K` / `A2_K` / `A3_K` | 0,40 / 0,60(off) / 0,80(off) | até 3 alvos, simétricos aos 2 lados |
| `ADRPeriodo` | 20 | (Modo 1) nº de pregões da média de vol |
| `MedidaVol` | 2 = true range | (Modo 1) 0 range · 1 excursão do fech. · 2 true range |
| `PocTipoVolume` | quantidade | contratos ou financeiro (só POC) |
| `PocAgruparTicks` | 1–2 | bucket do POC, em ticks |

Níveis são **simétricos** (o mesmo `k` para venda `+` e compra `−`). Não há
mais o modelo antigo de 6 slots independentes por lado.

---

## 10. Notas da implementação NTSL (não afetam o backtest, mas explicam o código)

- `HorizontalLineCustom` não pode ser chamada dentro de loop (identifica a
  linha pela posição no código) → desenho "desenrolado", 1 chamada por linha.
- Array de `String` na NTSL não guarda valor por posição → texto montado na
  hora de cada chamada.
- Filtro de "dia atual" usa `LastCalcDate` (data da última barra), não
  `CurrentDate` (data do sistema) — senão quebra em fim de semana.
- `VolumeAtPrice` (POC nativo) é exclusivo do Profit Ultra → a versão POC usa
  a aproximação por barras descrita na §2.2.
- Os indicadores só **desenham** as linhas do dia atual; não geram ordens.
  A lógica de trade da §4/§6 é para o backtest.

---

# 11. MATRIZ DE BACKTEST  (a rodar em outra sessão)

Objetivo: comparar as variantes e decidir a config por ativo. Âncora sempre
da sessão **anterior** (nunca média de N sessões — o N só aparece no `k × vol`
do Modo 1, como régua de volatilidade).

## 11.1 Referências de volatilidade (Barchart, ~ago/2026)

Só como ponto de partida para o `k` do Modo 1 — a volatilidade real do ativo
na plataforma/sessão do backtest pode ser bem diferente (o WDO na B3, p.ex.,
mede ~0,5%/dia intradiário vs 1,1% no USD/BRL 24h).

| Ativo | ADR%(20) 24h | ATR%(20) 24h | Obs. |
|---|---|---|---|
| WDO (USD/BRL) | 1,11% | 1,21% | intradiário B3 ~0,5% (só ~9h de pregão) |
| WIN (Ibovespa) | ~1,4% (confirmar) | — | medir ADR20÷preço no Profit |
| XAUUSD (ouro) | 2,31% | 2,27% | — |
| MNQ / NQ (Nasdaq) | ~1,5% ADR | ~1,8% ATR | gap forte globex→RTH: ATR ≫ ADR |

`k` inicial do Modo 1: `0,90 / 0,18 / 0,36` (payoff 2:1). **Não é universal** —
é calibração por ativo; o backtest varre e acha o valor real.

## 11.2 Versões a testar

| # | Âncora | Banda | Parâmetros base |
|---|---|---|---|
| **V1** | Fechamento anterior | Modo 0 (% fixo) | Ent 1,00 · Stop 0,20 · Alvo 0,40 (da entrada) |
| **V2** | POC do pregão anterior | Modo 0 (% fixo) | idem V1 |
| **V3** | Fechamento anterior | Modo 1 (`k × vol`) | k 0,90 / 0,18 / 0,36 · varrer |
| **V4** | POC do pregão anterior | Modo 1 (`k × vol`) | idem V3 |
| **V5** | Mid do range da sessão ref | Modo 0 (% fixo) | idem V1 |
| **V6** | Mid do range da sessão ref | Modo 1 (`k × vol`) | idem V3 |
| **V7** | Mid do range da sessão ref | fração da largura `w = máxRef−mínRef` | entrada `mid ± 0,5·w` (extremo) · stop `± 0,65·w` · alvo `± 0,25·w` |

- **V1/V2** = a referência-ouro (o que já funciona na B3).
- **V3/V4/V6** = o teste do Modo 1 — só interessa se **bater V1/V2** em algum
  ativo.
- **V5–V7** = o backtest do **Mid-Range** pedido (o "sweep & revert").
- Sessão de referência para V5–V7: B3 = pregão anterior; internacional =
  varrer {sessão asiática, sessão anterior completa, Initial Balance 60min}.

## 11.3 Ativos e sessões

| Ativo | Plataforma-fonte | Sessão de referência | Janela de operação | TF do teste |
|---|---|---|---|---|
| WDO | B3 | pregão anterior (09:00–18:00 BRT) | pregão atual | 1–5 min |
| WIN | B3 | pregão anterior | pregão atual | 1–5 min |
| XAUUSD | FX/CFD 24h | testar: {dia 17h ET, sessão Londres, sessão asiática} | testar: {Londres, Londres+NY} | 5–15 min |
| MNQ | CME 23h | testar: {RTH 09:30–16:00 ET, dia globex, sessão asiática} | RTH | 5–15 min |

Para o POC e para o range (máx-mín) é **obrigatório** ter dados intradiários
da sessão de referência. Para o ADR, ≥ 25 dias de OHLC diário.

## 11.4 Grids de varredura (por ativo)

- **k_ent:** 0,5 · 0,6 · 0,7 · 0,8 · 0,9 · 1,0 · 1,1 · 1,2
  (Modo 0 = %; Modo 1 = × vol)
- **k_stop:** 0,12 · 0,15 · 0,18 · 0,20 · 0,25 · 0,35 · 0,50
- **k_alvo:** manter payoff 2:1 (`= 2 × k_stop`); também testar 1,5:1 e 3:1
- **MedirDaEntrada:** on / off
- **(Modo 1) MedidaVol:** range · excursão · true range   ·   **vol_N:** 5 · 10 · 20 · 60
- **Janela de horário de entrada:** sem filtro · não entrar após 60% da sessão
- **Filtro single-break IB:** on / off (ver `ANALISE_JUST_mercado_internacional.md`)
- **Fim de sessão:** fecha no close · mantém overnight
- **Gap:** preenche no `open` · descarta o trade

## 11.5 O que cada hipótese confirma / refuta

| Pergunta | Confirmada se… |
|---|---|
| **O `%` fixo funciona na B3** | V1 no WDO e V2 no WIN têm expectativa positiva com custos. (Já indicado na tela — o backtest quantifica.) |
| **Fechamento > POC no WDO** | V1 supera V2 no WDO (expectativa e/ou PF). |
| **POC > Fechamento no WIN** | V2 supera V1 no WIN. |
| **O Modo 1 (dinâmico) VALE A PENA** | V3/V4/V6 **superam** V1/V2/V5 no mesmo ativo. Se só empatam → descartar Modo 1 (complexidade sem ganho). |
| **O método funciona fora da B3** | V1–V4 no XAUUSD e MNQ têm expectativa positiva com algum `k` na faixa testada. Se não → o método é B3-específico. |
| **Mid-Range é melhor âncora** | V5/V6/V7 superam V1–V4 em ≥ 2 dos 4 ativos. |
| **Reversão do range asiático (estat. 93–97%)** | V7 no MNQ, sessão ref = asiática: win rate alto e MFE ≥ alvo na maioria dos dias. |

## 11.6 Métricas (todas segmentadas)

Por **ativo × versão × lado (venda/compra) × horário de entrada × dia da semana**:

- **taxa de toque da entrada** (% de dias em que o preço chega lá) — se for
  muito baixa, poucas oportunidades; se for ~100%, a banda é curta demais.
- win rate · payoff (ganho médio ÷ perda média) · expectativa/trade · profit factor
- max drawdown · sequência máxima de perdas
- **MAE / MFE por trade** — *a métrica-chave*. Se MFE ≥ alvo com frequência
  mas o resultado é STOP → o stop está curto demais (afrouxar, mantendo o alvo
  proporcional ou aceitando payoff menor).
- nº de trades/dia · % de dias sem trade
- resultado **com custos** (spread + corretagem + 1 tick de slippage/perna) vs sem

## 11.7 Entregável

Ver **§13 — Devolutiva esperada** (especificação completa do relatório) e
**§14 — Escopo de refino** (o que testar além das versões V1–V7).

## Fontes de volatilidade
- USD/BRL, XAU/USD: [Barchart forex technicals](https://www.barchart.com/forex)
- NQ: [Barchart futures technicals](https://www.barchart.com/futures/quotes/NQ*0/technical-analysis)

---

# 12. OS DOIS MODOS DO INDICADOR  (Modo 0 vs Modo 1)

Os indicadores (`Anticovardia_*`) desenham sempre a mesma estrutura — âncora
+ entrada + stop + alvo, espelhados para os dois lados. A **única** diferença
entre os modos é **como se calcula a distância** de cada nível até a âncora.

## 12.1 Modo 0 — % FIXO  (padrão; método validado)

Distância = **percentual fixo da âncora**. Não usa volatilidade nem histórico.

| Parâmetro | Significado (Modo 0) | Padrão |
|---|---|---|
| `Ent_K` | entrada a **X % da âncora** | `1,00` → 1 % |
| `Stop_K` | stop a **X %** além da entrada | `0,20` |
| `A1_K` (`A2_K`, `A3_K`) | alvo a **X %** da entrada, voltando | `0,40` |

Implementação: `volMed = âncora / 100` → `k × volMed = k %` da âncora.
`ADRPeriodo` e `MedidaVol` são ignorados.

**Exemplo (WDO, âncora 5.167):**
entrada venda `5.167 × 1,01 = 5.218,67` · stop `+0,20 % = 5.229,10` ·
alvo `−0,40 % = 5.197,80`. (= 1,20 % e 0,60 % da âncora.)

**Usar em:** WDO e WIN na B3 — o "1 %" já é validado.

## 12.2 Modo 1 — k × VOLATILIDADE  (experimental / internacional)

Distância = **múltiplo de quanto o ativo costuma andar por dia**.

| Parâmetro | Significado (Modo 1) | Padrão / faixa |
|---|---|---|
| `ADRPeriodo` | nº de pregões na média de volatilidade | `20` |
| `MedidaVol` | 0 = range (máx−mín) · 1 = excursão do fech. anterior · 2 = true range | `2` |
| `Ent_K` | entrada a **k × vol_média** | `~0,90` |
| `Stop_K` | stop a **k × vol_média** além da entrada | `~0,18` |
| `A1_K` | alvo a **k × vol_média** da entrada | `~0,36` |

A banda **encolhe/expande sozinha** conforme a volatilidade muda.

## 12.3 Por que o padrão é o Modo 0

Testado na tela (WDO/WIN 1 min, ago/2026): a volatilidade real do WDO na B3
é ~0,5 %/dia. Qualquer `MedidaVol` × `k≈0,9` dá bandas de ~0,45 % — **metade**
do 1 % que funciona.

**O "1 %" do método não é uma medida de volatilidade — é um limiar fixo**,
redondo e deliberadamente largo, que filtra os dias mornos. Nenhuma fórmula
de ADR/ATR/excursão o reproduz.

→ O `k` do Modo 1 **não** é "o 1 % disfarçado". É uma **constante de
calibragem por ativo**, a ser encontrada no backtest, útil só onde não há um
`%` já validado (ativos internacionais).

## 12.4 No backtest

- V1/V2/V5 (%Fixo) = **Modo 0** com `Ent_K 1,00 · Stop_K 0,20 · A1_K 0,40`.
- V3/V4/V6 (ADR)  = **Modo 1**, varrendo `Ent_K` (0,5–1,2), `MedidaVol`
  (0/1/2) e `ADRPeriodo` (5/10/20/60).
- Comparar Modo 0 vs Modo 1 **no mesmo ativo, mesmo período** — a pergunta
  central: o Modo 1 (dinâmico) melhora a expectativa em relação ao `%` fixo
  em ALGUM ativo? Se só empata → o `%` fixo vence por simplicidade.

---

# 13. DEVOLUTIVA ESPERADA DO BACKTEST

O backtest deve produzir **um relatório em Markdown** (`BACKTEST_resultados.md`)
e **um arquivo de feedback** (`BACKTEST_feedback.md`, formato na §13.7). Abaixo,
tudo que o relatório precisa conter.

## 13.1 Por ativo (WIN, WDO, XAUUSD, MNQ) — a config vencedora

Para cada ativo, **a configuração de setup mais eficiente e lucrativa
encontrada** (não só entre V1–V7, mas em todo o espaço de refino da §14):

```
ATIVO: <>
  Ancora ............ <fechamento | POC | mid range | POC sessao X | ...>
  Sessao de referencia <janela + timezone>
  Modo da banda ..... <% fixo | k x vol (medida, N) | fracao do range>
  Entrada ........... <% ou k>   -> distancia efetiva media: <%>
  Stop .............. <% ou k>   -> <pts / $ medios>
  Alvo 1 ............ <% ou k>   -> payoff <x:1>
  Alvo 2 ............ <>
  Filtros ........... <horario / single-break IB / confluencia HVN / regime>
  Medir da entrada .. <sim/nao>
  Fim de sessao ..... <fecha no close | mantem>
```

## 13.2 Relatório de performance completo (por config, por ativo)

Tabela com, no mínimo:

| Métrica | |
|---|---|
| Nº de trades · trades/dia · % dias sem trade | |
| **Taxa de acerto** (win rate) — total, venda, compra | |
| **Expectativa matemática** por trade — em R (múltiplo do risco), em % e em R$/US$ | |
| Payoff (ganho médio ÷ perda médio) | |
| Profit factor | |
| **Ganho máximo** (melhor trade) · **Perda máxima** (pior trade) | |
| Ganho médio · Perda média | |
| **Max drawdown** (% e valor) · duração do DD · tempo de recuperação | |
| Sequência máxima de perdas · de ganhos | |
| Retorno total · retorno anualizado · Sharpe · Sortino · CAGR/MaxDD (Calmar) | |
| **MAE médio / máximo** · **MFE médio / máximo** (por trade) | |
| % de trades que atingiram o alvo antes de encostar no stop | |
| Resultado **com custos** (spread + corretagem + 1 tick slippage/perna) vs sem | |

Segmentar tudo por: **lado** (venda/compra), **horário de entrada** (faixas),
**dia da semana**, **mês**, **regime de volatilidade** (dias acima/abaixo do
ADR médio), **com/sem confluência HVN**.

Anexar: **curva de capital** (equity) e **distribuição dos resultados**
(histograma de R por trade) das 3–4 melhores configs por ativo.

## 13.3 Reação do preço em cada nível de porcentagem

Para **cada nível traçado** (`0,40% · 0,50% · 0,60% · 0,80% · 1,00% · 1,20% ·
1,40%`, dos dois lados) medir, sempre que o preço **alcança** o nível:

| Evento | Definição operacional |
|---|---|
| **Toque** | high/low da barra encosta no nível (± 1 tick) |
| **Rejeição** | após o toque, o preço se afasta ≥ `X` na direção da âncora **sem** fechar além do nível (candidato a `X`: 0,15% / 0,25% / 0,50 ADR) |
| **Rompimento** | fecha além do nível e continua ≥ `Y` (ex.: 0,20%) sem voltar |
| **Reteste** | rompe, volta e toca o nível de novo dentro de `Z` barras/minutos |
| **Rompimento falso** | rompe, mas volta para dentro em ≤ `Z` (= rejeição atrasada) |
| **Neutro** | toca e fica de lado (sem rejeição nem rompimento em `Z`) |

Reportar, por nível e por ativo:
- nº de toques · **% rejeição · % rompimento · % rompimento falso · % reteste · % neutro**
- excursão média **para além** do nível após o toque (o quanto "fura")
- excursão média **de volta** (MFE de um fade entrando ali)
- tempo médio até a reação (barras/min)
- distribuição por horário (o nível "segura" mais em certas horas?)
- o mesmo com o preço **vindo de baixo** vs **vindo de cima**

## 13.4 Stop e alvo ótimos POR NÍVEL

Para cada nível de entrada (§13.3), varrer stop e alvo de forma independente e
reportar a combinação que **maximiza a expectativa** daquele nível:

- grid de stop: 0,10% · 0,15% · 0,20% · 0,25% · 0,30% · 0,40% · 0,50% ·
  (e em ADR: 0,15 · 0,25 · 0,35 · 0,50 ADR)
- grid de alvo: 0,20% · 0,30% · 0,40% · 0,50% · 0,60% · 0,80% ·
  (e "alvo = âncora" / "alvo = nível oposto")
- para cada (nível × stop × alvo): win rate, expectativa (R), profit factor,
  MAE/MFE
- **saída:** por nível, o par `(stop*, alvo*)` ótimo e a expectativa dele;
  e uma tabela `nível → (stop, alvo) recomendados`

## 13.5 Grid fixo pedido (comparação direta)

Rodar explicitamente e reportar, para cada ativo e cada nível de entrada:

- **stop 0,20% · alvo1 0,40% · alvo2 0,60%** (payoff 2:1 / 3:1)
- variações de stop **0,20%** e gain **0,40%** (alvo 1) e **0,60%** (alvo 2)
- métricas completas (§13.2) desse cenário específico, para servir de
  baseline contra o "ótimo" da §13.4

## 13.6 Qualidade / eficiência de cada nível

Ranking dos níveis por ativo, com um **score de qualidade** (0–100) baseado em:
- expectativa de fazer o fade naquele nível (peso maior)
- taxa de rejeição / (rejeição + rompimento)
- consistência (a borda se mantém ao longo do período? por trimestre)
- taxa de toque (nível que quase nunca é tocado = pouca utilidade prática)

Saída: "no WDO, o melhor nível de entrada é X% (score N); o Y% é ruído
(score M)". E: **quais níveis ligar/desligar por padrão em cada ativo.**

## 13.7 O arquivo de feedback (`BACKTEST_feedback.md`)

Arquivo curto e acionável, para eu (Claude) ler numa próxima sessão e
**alterar os indicadores**. Formato:

```
# Feedback do backtest -> alteracoes de codigo

## Defaults recomendados por ativo
- WIN:  ancora=<>, Modo=<>, Ent_K=<>, Stop_K=<>, A1_K=<>, A2_K=<>, niveis on=<>, filtros=<>
- WDO:  ...
- XAUUSD: ...
- MNQ:  ...

## Logicas novas que bateram as atuais (implementar)
- <ex: "ancora = POC da sessao asiatica superou fechamento anterior no MNQ
   (+X% expectativa) -> adicionar como opcao de ancora">
- <ex: "banda por percentil 70 da excursao de 60d bateu % fixo no XAUUSD">

## Bugs / divergencias indicador vs backtest
- <ex: "o POC aproximado do indicador difere do POC real em ~N ticks porque
   distribui volume uniforme; usar TPO/ultimo preco da barra">

## Parametros a expor que hoje sao fixos
- <ex: "expor 'fracao do range' como Modo 2">

## Niveis a ligar/desligar por padrao
- <por ativo>

## Veredito
- Modo 1 (k x vol): <vale a pena / descartar> - motivo
- Mid-Range: <entra / nao> - motivo
- Metodo fora da B3 (XAUUSD, MNQ): <funciona / nao> - motivo
```

---

# 14. ESCOPO DE REFINO  (achar o melhor setup, não só testar V1–V7)

O backtest deve **explorar** o espaço abaixo por ativo e reportar o ótimo.

## 14.1 Formas de ancoragem do "preço justo" (testar todas)

| Âncora | Observação |
|---|---|
| Fechamento do pregão/dia anterior | baseline |
| POC do pregão anterior (aprox. §2.2) | baseline |
| Mid do range `(máx+mín)/2` do pregão anterior | |
| VWAP do pregão anterior (fechado) | *benchmark* — o usuário já opera VWAP à parte |
| POC / mid de **sessão específica** anterior: Ásia · Londres · NY · RTH | p/ 24h |
| Mid do **Initial Balance** (1ª hora da sessão de operação) | |
| VAH / VAL (bordas da área de valor) do dia anterior | além do POC |
| POC **composto** de 5 / 10 / 20 dias (HVN estrutural) | usar como âncora e como **filtro de confluência** |
| Abertura do dia · abertura semanal | |
| POC semanal | versão swing |

## 14.2 Formas de calcular a variação (banda) — testar todas

| Lógica | Parâmetros a varrer |
|---|---|
| **% fixo** | 0,4 – 1,4% (passo 0,1) |
| `k × ADR` (range) | N ∈ {5,10,20,60}, k ∈ {0,4–1,2} |
| `k × ATR` (true range) | idem |
| `k × excursão` do fech. anterior | idem |
| **Fração do range** da sessão de referência | 0,3 – 0,8 da largura |
| **Fração do ADR** | idem % fixo mas escalado |
| Bandas de **desvio-padrão** (σ, 2σ) do retorno intradiário | N dias |
| **Percentil** da distribuição histórica de excursões (ex.: p60, p70, p80 de 60d) | percentil |
| Híbrido: `max(% mínimo, k × vol)` — piso fixo + teto dinâmico | |

## 14.3 Por característica de mercado do ativo (usar para escolher a lógica)

Medir e reportar, por ativo:
- **Tendência vs reversão intradia** (Hurst, ou razão |close-open| / range) —
  ativo que tende → entrada mais longe; que reverte → mais perto.
- **Comportamento de gap** (|open − prevClose| médio) — alto → true range;
  baixo → range simples serve.
- **Estrutura de sessão** (onde está o volume: RTH vs overnight) — define a
  sessão de referência.
- **Regime de volatilidade** (vol atual vs média longa) — testar se o `k`
  ótimo muda entre regimes (→ talvez `k` adaptativo).
- **Horário de melhor reversão** (do §13.3 por horário).

## 14.4 Combinatória e robustez

- Grade completa: **âncora × lógica-de-banda × k × filtros**, por ativo.
- **Walk-forward** (treino/teste deslizante) — o ótimo in-sample tem que
  segurar out-of-sample. Reportar degradação.
- **Robustez:** o ótimo deve ser um *platô* (vizinhos com métrica parecida),
  não um pico isolado. Marcar configs "frágeis".
- Período mínimo: ≥ 2 anos de dados intradiários por ativo (ou o máximo
  disponível), cobrindo regimes diferentes.
- Mesmo período e mesmos custos para todos os ativos e todas as configs.
