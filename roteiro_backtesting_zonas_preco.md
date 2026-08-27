# Roteiro de Backtesting — Validação da Tese de Zonas de Preço (Região Caro/Barato por Bissecção de Range)

**Projeto:** SuperQuant
**Módulo relacionado:** Backtesting Estatístico (Trade Journal) + Mentor (potencial fator de confluência futuro)
**Autor da spec:** Jesué (arquitetura/definição) — roteiro redigido com apoio de Claude
**Responsável pela implementação:** Cláudio Códigos (Claude Code)
**Versão:** 1.0
**Status:** Proposto — depende de validação estatística antes de qualquer uso ao vivo

---

## 1. Objetivo

Testar, de forma estatisticamente rigorosa e usando **todos os trades registrados** (não uma amostra selecionada), a hipótese informal:

> "Um padrão de reversão tem mais chance de funcionar quando ocorre em uma região **extrema** do range de preço (muito caro ou muito barato) do que quando ocorre em uma região **neutra/central** do range."

Essa hipótese nasceu da observação de 2 trades reais (ver Seção 14 — Anexo A): um Topo Duplo vencedor perto do nível 0,75 do range, e um OCO perdedor entre 0,5 e 0,75 (região classificada como "meio"). O objetivo deste roteiro é descobrir se esse padrão se sustenta estatisticamente em toda a base de trades, ou se foi coincidência.

**⚠️ Aviso de viés embutido na origem da hipótese:** a observação inicial foi feita *depois* de saber o resultado dos 2 trades (viés de confirmação retrospectivo). Isso não invalida a hipótese, mas significa que ela deve ser tratada como **não comprovada** até este backtesting rodar. O relatório final (Seção 12) deve declarar explicitamente se a tese foi validada, parcialmente validada, refutada, ou se a amostra ainda é insuficiente para concluir qualquer coisa — nunca forçar uma conclusão positiva.

---

## 2. Escopo

**Dentro do escopo:**
- Construir um módulo de classificação de "zona de preço" para qualquer trade histórico, dado seu instrumento, timeframe e timestamp de entrada.
- Reconstruir contexto de mercado no momento de cada trade via MT5 (candles/ticks) quando os dados registrados no journal forem incompletos.
- Rodar múltiplos cenários "E se" comparando o resultado real da carteira de trades com o resultado hipotético caso a tese de zonas fosse aplicada como filtro de decisão.
- Produzir métricas segmentadas (win rate, profit factor, expectância, tamanho de amostra) por zona, com alertas estatísticos de significância e tamanho mínimo de amostra.

**Fora do escopo (por enquanto):**
- Não é para virar sinal ao vivo do Mentor nesta etapa. Só deve ser promovido a fator de confluência do Mentor depois de atender aos critérios de aceite da Seção 13.
- Não substitui a spec de suporte/resistência forte (`spec_suporte_resistencia_forte.md`) — é um estudo complementar e independente, mas a Seção 9 (Cenário 6) testa a interação entre os dois.

---

## 3. Parâmetros Padrão (Configuráveis)

Todos os valores abaixo devem ser parâmetros de configuração do módulo, não valores fixos no código — isso é necessário porque a Seção 9 exige testar variações desses mesmos parâmetros.

| Parâmetro | Valor padrão sugerido | Descrição |
|---|---|---|
| `grid_depth` | `3` (oitavos) | Profundidade da bissecção binária (ver Seção 4.2) |
| `lookback_pregoes` | `21` (~1 mês) | Janela retroativa de pregões para calcular high/low do range |
| `atualizacao_grid` | `"a_cada_candle"` | Quando o range/grid é recalculado (alternativa: `"a_cada_pregao"`) |
| `zona_neutra_bounds` | `[0.375, 0.625]` | Faixa considerada "meio do range" |
| `zona_extrema_threshold` | `0.75` / `0.25` | A partir daqui a zona é considerada "forte/extrema" |
| `swing_fractal_k` | `2` | Nº de candles à esquerda/direita para validar topo/fundo estrutural (Seção 6.4) |
| `n_swings_tendencia` | `4` | Nº de swings recentes usados para classificar tendência maior |
| `min_amostra_indicativo` | `20` | Abaixo disso, resultado é rotulado "indicativo, não conclusivo" |
| `min_amostra_confiavel` | `20` | Abaixo disso, relatório não deve declarar validação/refutação definitiva — **alterado de 30 para 20 em 2026-08-25** a pedido do Jesué, para que o estudo pudesse fechar uma conclusão. Ver nota na Seção 10. |

---

## 4. Definições e Terminologia

### 4.1 Range de referência

Para um dado instrumento, timeframe e timestamp de referência `t`, o **range** é definido por:

```
range_high = max(high) das últimas N candles de pregão terminando estritamente antes de t
range_low  = min(low)  das últimas N candles de pregão terminando estritamente antes de t
```

Onde `N` corresponde a `lookback_pregoes` convertido em candles do timeframe operado (ex.: para M5 em um ativo com ~9h de pregão/dia, 21 pregões ≈ 2.268 candles — o cálculo exato deve considerar o calendário real de pregões do ativo, não um número fixo de candles).

### 4.2 Grade de bissecção binária (correção do método original)

**Importante — correção conceitual:** o método usado nos prints (níveis 0,75 e 0,625) **não é Fibonacci**. Fibonacci usaria 0,618 e 0,786 (razão áurea). O que foi de fato desenhado é uma **bissecção binária recursiva** (metade da metade), que gera níveis em frações com denominador potência de 2. É importante que o código implemente exatamente isso, e não uma tabela de Fibonacci.

Fórmula geral, para profundidade `n` e `k = 0, 1, ..., 2^n`:

```
nivel(k, n) = range_low + (k / 2^n) * (range_high - range_low)
```

- `n = 1` → 3 níveis: 0, 0,5, 1 (só o ponto médio)
- `n = 2` → 5 níveis: 0, 0,25, 0,5, 0,75, 1 (quartis)
- `n = 3` → 9 níveis: 0, 0,125, 0,25, 0,375, 0,5, 0,625, 0,75, 0,875, 1 (oitavos) ← **padrão desta spec, bate com o que foi desenhado manualmente (0,5 → 0,75 → 0,625)**

O parâmetro `grid_depth` controla `n`. A Seção 9 (Cenário 6) testa `n = 2, 3, 4` para ver se a granularidade importa ou se está apenas gerando ruído (overfitting de grade).

### 4.3 Zonas finas (grid_depth = 3, padrão)

Cada zona `i` (de 1 a 8) cobre o intervalo `[ (i-1)/8 , i/8 )` da posição relativa do preço dentro do range:

```
posicao_relativa = (preco - range_low) / (range_high - range_low)
```

| Zona | Intervalo | Rótulo |
|---|---|---|
| 1 | [0,000 – 0,125) | Extremo Discount |
| 2 | [0,125 – 0,250) | Discount Forte |
| 3 | [0,250 – 0,375) | Discount |
| 4 | [0,375 – 0,500) | Discount Neutro |
| 5 | [0,500 – 0,625) | Premium Neutro |
| 6 | [0,625 – 0,750) | Premium |
| 7 | [0,750 – 0,875) | Premium Forte |
| 8 | [0,875 – 1,000] | Extremo Premium |

### 4.4 Macro-regiões (agrupamento para o teste da hipótese principal)

| Macro-região | Zonas finas | Intervalo |
|---|---|---|
| Discount Forte | 1–2 | < 0,25 |
| Discount | 3 | 0,25 – 0,375 |
| **Neutra** | 4–5 | 0,375 – 0,625 |
| Premium | 6 | 0,625 – 0,75 |
| Premium Forte | 7–8 | > 0,75 |

Essa tabela reproduz exatamente a distinção intuitiva que motivou a hipótese: o OCO perdedor caiu na faixa "Premium Neutro" (zona 5, entre 0,5 e 0,625 conforme o print), que aqui é classificada como **Neutra**, não como "caro de verdade". O Topo Duplo vencedor ficou na fronteira da zona 7/8 ("Premium Forte/Extremo").

### 4.5 Alinhamento tese × direção do trade

| Direção do trade | Zona | Alinhamento |
|---|---|---|
| Venda | Premium ou Premium Forte | **Alinhado** (tese prevê força vendedora) |
| Compra | Discount ou Discount Forte | **Alinhado** |
| Venda | Discount ou Discount Forte | **Contra-tese** |
| Compra | Premium ou Premium Forte | **Contra-tese** |
| Qualquer | Neutra | **Neutro** (tese não prevê edge nem a favor nem contra) |

### 4.6 Tendência maior (variável de controle — sem indicador)

Para isolar se o resultado do trade veio da zona de preço ou de uma tendência de fundo (ex.: o caso do OCO que lutou contra uma alta ainda ativa — ver Seção 14), classificar a tendência maior no momento do trade usando **estrutura pura de candles**, sem indicador:

1. Em timeframe H1 (ou o timeframe imediatamente superior ao operado), detectar topos e fundos estruturais: uma candle `i` é topo estrutural se `high[i] > high[i-k..i-1]` e `high[i] > high[i+1..i+k]`, com `k = swing_fractal_k`. Mesma lógica invertida para fundo estrutural.
2. Pegar os últimos `n_swings_tendencia` swings antes do timestamp do trade.
3. Classificar:
 - **Alta**: topos e fundos em sequência ascendente
 - **Baixa**: topos e fundos em sequência descendente
 - **Lateral**: sem sequência clara (topos/fundos misturados)

---

## 5. Dados de Entrada Necessários

### 5.1 Schema mínimo por trade (journal)

| Campo | Tipo | Obrigatório | Observação |
|---|---|---|---|
| `trade_id` | string | Sim | Identificador único |
| `ativo` | string | Sim | Ex.: WIN, WDO, MNQ (ver nota de instrumento abaixo) |
| `timeframe_operado` | string | Sim | Ex.: M5 |
| `direcao` | enum(compra, venda) | Sim | |
| `datahora_entrada` | datetime (com timezone) | Sim | |
| `preco_entrada` | float | Sim | |
| `datahora_saida` | datetime (com timezone) | Sim | |
| `preco_saida` | float | Sim | |
| `resultado_pontos` | float | Sim | |
| `resultado_financeiro` | float | Não | Se disponível |
| `risco_inicial_pontos` | float | Não | Distância do stop inicial — permite calcular R-múltiplo |
| `tipo_setup` | string (tag livre) | Não | Ex.: "Topo Duplo M", "OCO" |
| `notas_livres` | texto | Não | Contexto anotado manualmente (ex.: "LTB forte", "neck line") |
| `fonte` | enum(mt5_ticket, manual, print_reconstruido) | Sim | Rastreabilidade da origem do dado |

**Nota de instrumento:** os prints enviados usam MNQ (CME) como ativo de estudo/prototipagem, mas o mercado-alvo do SuperQuant é B3 (WIN/WDO). O módulo deve ser **agnóstico de ativo** (parametrizado por símbolo, tamanho de tick e timezone de pregão), e a validação de produção deve ser refeita com dados reais de WIN/WDO via MT5 antes de qualquer decisão operacional.

### 5.2 Quando os dados estruturados não existirem

Como o módulo de Trade Journal ainda está em desenho, é esperado que parte do histórico exista apenas como prints anotados manualmente (como os 2 casos enviados). Para esses casos:

1. Preencher manualmente um CSV/JSON seguindo o schema da Seção 5.1, com os valores lidos do print.
2. Marcar `fonte = "print_reconstruido"` para esses registros, para que o relatório final possa (opcionalmente) segmentar/excluir esses casos de conclusões mais rígidas, já que os valores não vêm de fonte primária (MT5/corretora).
3. O Anexo A (Seção 14) já traz os 2 casos dos prints enviados como exemplo de preenchimento.

### 5.3 Reconstrução de contexto via MT5

Para cada trade, buscar dados históricos via MT5 para (a) calcular o range/grid vigente na entrada, e (b) classificar a tendência maior:

```python
# Pseudocódigo — usar o wrapper MT5 já existente no projeto

def buscar_candles_para_range(simbolo, timeframe, datahora_entrada, lookback_pregoes):
    inicio = calcular_inicio_janela(datahora_entrada, lookback_pregoes, calendario_pregoes(simbolo))
    candles = mt5.copy_rates_range(simbolo, timeframe, inicio, datahora_entrada)
    # CRÍTICO: datahora_entrada é o limite superior EXCLUSIVO — nunca incluir a própria
    # candle de entrada ou candles futuras no cálculo do range (ver Seção 6).
    return candles

def buscar_candles_para_tendencia(simbolo, timeframe_maior, datahora_entrada, n_swings_tendencia):
    candles_h1 = mt5.copy_rates_range(simbolo, timeframe_maior,
                                       datahora_entrada - janela_suficiente, datahora_entrada)
    return candles_h1
```

**Atenção de fuso horário (flag arquitetural para Cláudio Códigos):** o MT5 retorna timestamps no fuso do servidor da corretora, que normalmente **não é** o horário de Brasília. Todo o pipeline deve normalizar para um único fuso (sugestão: America/Sao_Paulo) antes de qualquer comparação ou corte de janela, e isso deve ser testado explicitamente — um erro de fuso aqui invalida silenciosamente todo o estudo (ex.: candles do range podem "vazar" para depois da entrada, ou vice-versa).

---

## 6. Regra Anti-Lookahead (Crítica)

Este é o ponto mais fácil de errar e mais perigoso de errar silenciosamente:

> **Para classificar a zona de um trade, o range (high/low) usado deve ser calculado usando apenas candles fechadas ESTRITAMENTE ANTES do timestamp de entrada daquele trade.**

Se isso não for respeitado, o backtesting estará usando informação do futuro (candles que só existiram depois da entrada) para "explicar" o resultado do trade — o que infla artificialmente qualquer correlação encontrada e invalida o estudo inteiro. Isso deve ser um teste automatizado (unit test) do pipeline, não só uma diretriz de código: para cada trade, validar programaticamente que `max(timestamp das candles usadas no range) < datahora_entrada`.

---

## 7. Pipeline de Processamento (passo a passo)

```python
# Pseudocódigo de alto nível do pipeline completo

def montar_dataset_enriquecido(trades_registrados, config):
    dataset = []
    for trade in trades_registrados:
        # 1. Range e grid vigentes no momento da entrada (anti-lookahead)
        candles_range = buscar_candles_para_range(
            trade.ativo, trade.timeframe_operado, trade.datahora_entrada,
            config.lookback_pregoes
        )
        range_low, range_high = min(c.low for c in candles_range), max(c.high for c in candles_range)
        grid = calcular_grid_binario(range_low, range_high, config.grid_depth)

        # 2. Classificação de zona da entrada
        posicao_relativa = (trade.preco_entrada - range_low) / (range_high - range_low)
        zona_fina = classificar_zona_fina(posicao_relativa)          # 1 a 8
        macro_regiao = classificar_macro_regiao(zona_fina)           # Discount Forte..Premium Forte

        # 3. Alinhamento tese x direção
        alinhamento = classificar_alinhamento(trade.direcao, macro_regiao)

        # 4. Tendência maior (variável de controle)
        candles_tendencia = buscar_candles_para_tendencia(
            trade.ativo, timeframe_maior(trade.timeframe_operado),
            trade.datahora_entrada, config.n_swings_tendencia
        )
        tendencia_maior = classificar_tendencia(candles_tendencia, config.swing_fractal_k,
                                                 config.n_swings_tendencia)

        # 5. Validação anti-lookahead (assert obrigatório)
        assert max(c.time for c in candles_range) < trade.datahora_entrada

        dataset.append({
            **trade.__dict__,
            "range_low": range_low, "range_high": range_high,
            "posicao_relativa": posicao_relativa,
            "zona_fina": zona_fina, "macro_regiao": macro_regiao,
            "alinhamento": alinhamento, "tendencia_maior": tendencia_maior,
        })
    return dataset
```

---

## 8. Métricas e Segmentações

**Métricas por segmento** (reaproveitar as definições já usadas no módulo de Backtesting Estatístico):
- Win rate
- Profit factor (lucro bruto / perda bruta, absoluto)
- Expectância (média de R-múltiplo, ou média ponderada de ganho/perda)
- Tamanho de amostra (N)

**Segmentações obrigatórias** (cada uma gera uma tabela no relatório):

1. Por zona fina (1 a 8)
2. Por macro-região (Discount Forte / Discount / Neutra / Premium / Premium Forte)
3. Por alinhamento tese (Alinhado / Contra-tese / Neutro)
4. Cruzamento alinhamento × tendência maior (matriz 3×3: Alinhado/Contra-tese/Neutro × Alta/Baixa/Lateral) — **essencial** para isolar se o efeito é da zona ou da tendência de fundo
5. Por tipo de setup (`tipo_setup`) cruzado com macro-região

---

## 9. Estudo de Cenários "E Se" (What-If)

Cada cenário deve gerar uma linha comparável na tabela final (N, win rate, profit factor, expectância, delta vs. baseline).

### Cenário 0 — Baseline
Resultado real de todos os trades registrados, sem nenhum filtro. Ponto de referência para todos os outros cenários.

### Cenário 1 — Só operar trades alinhados com a tese em zona extrema
Simular: "e se eu só tivesse executado os trades cuja direção estava alinhada com a tese E a entrada estava em Premium Forte (venda) ou Discount Forte (compra)?" Reportar quantos trades reais teriam sido filtrados/mantidos, e a métrica resultante desse subconjunto.

### Cenário 2 — Evitar trades na Zona Neutra
Simular: "e se eu tivesse evitado todo trade cuja entrada caiu na Zona Neutra (0,375–0,625), independente da direção?" Reportar a métrica do subconjunto restante e, separadamente, a métrica isolada dos trades que teriam sido descartados (para ver se eles de fato performam pior).

### Cenário 3 — Isolar zona vs. tendência maior
Usar a matriz da Seção 8 (item 4) para responder: o efeito observado (se houver) desaparece quando controlado por tendência? Ex.: um trade "Contra-tese, mas a favor da tendência maior" pode performar bem mesmo estando na zona "errada" — isso indicaria que tendência, não zona, é a variável real.

### Cenário 4 — Sensibilidade da janela de range
Repetir o pipeline completo com `lookback_pregoes` = 10, 20, 30 e 60. Se a conclusão mudar drasticamente entre essas janelas, isso é sinal de que o efeito é frágil/artefato da escolha específica de "1 mês", não um padrão robusto.

### Cenário 5 — Range estrutural vs. range calendário fixo
Alternativa ao range de N pregões fixos: calcular o range a partir da última perna de swing relevante (ex.: do último fundo estrutural ao último topo estrutural, ou vice-versa, usando a mesma lógica de swings da Seção 4.6). Comparar se essa definição de range produz classificações de zona mais estáveis (menos "grid desatualizado", problema notado no Print 4) e se muda o resultado do teste da hipótese.

### Cenário 6 — Profundidade do grid
Repetir com `grid_depth` = 2 (quartis), 3 (oitavos, padrão) e 4 (16-avos). Verificar se mais granularidade refina o sinal ou só fragmenta a amostra em segmentos pequenos demais para conclusão (ver Seção 10).

### Cenário 7 (bônus) — Confluência com zonas de S/R forte
Cruzar a classificação de zona deste estudo com as zonas de suporte/resistência forte já especificadas em `spec_suporte_resistencia_forte.md`. Testar se trades que coincidem **simultaneamente** com zona extrema do range E uma zona de S/R forte (confluência) performam melhor do que qualquer um dos dois fatores isolado.

---

## 10. Rigor Estatístico e Alertas Metodológicos

- **Amostra mínima:** segmentos com N < 20 devem ser rotulados no relatório como **"amostra insuficiente — não usar para decisão"**. De 20 em diante o relatório pode declarar uma conclusão, mas a faixa 20–30 continua rotulada **"indicativo, não conclusivo"**; só acima de 30 cabe linguagem mais assertiva — e ainda assim com ressalvas.

  **Nota de alteração (2026-08-25):** `min_amostra_confiavel` foi baixado de
  30 para 20 a pedido do Jesué, para destravar uma conclusão do estudo.
  Registrar explicitamente o que essa mudança faz e o que não faz: ela altera
  **o que se pode declarar**, não a força da evidência. Neste estudo ela foi
  aceitável porque a conclusão destravada é **negativa** (a tese não se
  sustenta) — declarar "refutada" com amostra apertada erra para o lado
  conservador. Se em algum recorte futuro o limiar de 20 destravar uma
  conclusão **positiva** (validação da tese) sobre N entre 20 e 30, isso
  **não** deve ser tratado como validação: é exatamente o erro contra o qual
  o resto desta seção existe. Nesse caso, voltar a exigir 30 e replicar em
  dados novos antes de qualquer uso operacional.
- **Teste de significância:** para cada segmento comparado contra o baseline (ex.: win rate em Premium Forte vs. win rate geral), calcular um intervalo de confiança (ex.: Wilson score interval) para a proporção de acertos, e reportar se os intervalos se sobrepõem. Isso evita interpretar uma diferença de 10 pontos percentuais em cima de 8 trades como se fosse um padrão real.
- **Comparações múltiplas:** este roteiro testa muitos cortes e cenários. Isso aumenta a chance de achar "algum" padrão por puro acaso. Por isso, o **Cenário 1/2 (zona extrema alinhada vs. zona neutra)** deve ser tratado como a **hipótese primária pré-definida** — a pergunta original que motivou o estudo. Todos os demais cenários (3 a 7) são **exploratórios**: podem gerar hipóteses novas, mas não "provam" nada sozinhos, e devem ser testados de novo com dados futuros antes de virarem regra.
- **Anti-lookahead:** reforçar a regra da Seção 6 — é o erro mais silencioso e mais destrutivo para a validade do estudo.
- **Viés de seleção:** o dataset de entrada (Seção 5) deve conter **100% dos trades registrados**, não uma seleção dos "mais lembrados" ou "mais interessantes". Se o journal ainda não tiver todos os trades digitalizados, o relatório deve declarar explicitamente qual fração do histórico total foi coberta.

---

## 11. Saídas Esperadas (Deliverables)

1. **Dataset enriquecido** (CSV ou JSON): um registro por trade, com todas as colunas calculadas na Seção 7 (zona, macro-região, alinhamento, tendência, etc.), pronto para reuso em análises futuras.
2. **Relatório final** (Markdown ou JSON), contendo:
 - Tabela comparativa de todos os cenários (Seção 9), com N, win rate, profit factor, expectância e delta vs. baseline.
 - Tabelas de todas as segmentações da Seção 8.
 - Para cada resultado, o rótulo de confiabilidade da amostra (Seção 10).
 - Conclusão objetiva e explícita sobre a hipótese primária: **validada / parcialmente validada / refutada / inconclusiva por amostra insuficiente**.
 - Recomendação de próximo passo: (a) incluir como fator de confluência no Mentor com peso a definir, (b) descartar a hipótese, ou (c) continuar coletando dados até atingir amostra mínima confiável.

---

## 12. Critérios de Aceite (Definition of Done)

- [ ] Pipeline processa 100% dos trades registrados, sem exclusões silenciosas.
- [ ] Regra anti-lookahead validada por teste automatizado (assert por trade).
- [ ] Fuso horário normalizado e testado (MT5 server time → America/Sao_Paulo).
- [ ] Todos os 8 cenários da Seção 9 implementados e reportados.
- [ ] Todas as segmentações da Seção 8 presentes no relatório.
- [ ] Alertas de amostra mínima e intervalo de confiança aplicados em cada métrica reportada.
- [ ] Os 2 casos do Anexo A (Seção 14) batem com a classificação manual feita nos prints (sanity check do pipeline).
- [ ] Relatório final não afirma validação/refutação definitiva se a amostra total for menor que `min_amostra_confiavel`.

---

## 13. Observações para Cláudio Códigos (notas de arquitetura)

- Reaproveitar a infraestrutura do módulo de **Backtesting Estatístico** (já priorizado no roadmap) em vez de criar um pipeline paralelo isolado — este estudo é um caso de uso adicional sobre a mesma base.
- Nomenclatura dos campos deve seguir a mesma convenção já usada na spec de suporte/resistência, para manter consistência entre módulos.
- Sugestão de localização do módulo: algo como `superquant/analytics/zonas_preco/`.
- Este é um estudo **offline/analítico**. Não deve ser exposto como sinal ao vivo do Mentor nesta fase — só após atender aos critérios da Seção 12 e, idealmente, após replicação com dados de WIN/WDO (não só MNQ).
- Se o journal ainda não tiver os campos da Seção 5.1 estruturados para todos os trades históricos, esse é um bloqueador a ser resolvido antes (ou em paralelo) — sinalizar de volta se for o caso.

---

## 14. Anexo A — Casos-semente extraídos dos prints (para validar o pipeline)

**⚠️ Valores aproximados, lidos visualmente dos prints enviados. Devem ser confirmados/substituídos pelos dados reais do journal ou do MT5 antes do backtesting oficial — servem aqui apenas como caso de teste (sanity check) do pipeline.**

### Trade 1 — Topo Duplo "M" (vencedor)

| Campo | Valor |
|---|---|
| `ativo` | MNQ1! |
| `timeframe_operado` | M5 |
| `direcao` | venda |
| `datahora_entrada` | sexta-feira, 21/08/2026, próximo das 10:30 (horário do rompimento da neckline) |
| `preco_entrada` | ≈ 29.480 (região da neckline) |
| `preco_saida` | ≈ 29.363–29.371 (fundo do impulso de queda) |
| `resultado_pontos` | ≈ +110 a +120 pontos (vencedor) |
| `tipo_setup` | "Topo Duplo M" |
| `notas_livres` | "Neck line", topo duplo formado ≈ 29.530–29.540 |
| `fonte` | print_reconstruido |
| **Nível de grid relevante** | 0,75 = 29.561,75 — topo do "M" ficou logo abaixo, na fronteira da zona 7/8 (Premium Forte/Extremo) |
| **Classificação esperada** | macro_regiao = Premium Forte; alinhamento = Alinhado |

### Trade 2 — Ombro-Cabeça-Ombro / OCO (perdedor)

| Campo | Valor |
|---|---|
| `ativo` | MNQ1! |
| `timeframe_operado` | M5 |
| `direcao` | venda |
| `datahora_entrada` | segunda-feira, 24/08/2026, próximo das 14:30–15:00 (rompimento após proteção da LTB) |
| `preco_entrada` | ≈ 29.220–29.230 |
| `preco_saida` | perda — preço rompeu a LTB e seguiu para ≈ 29.230–29.280+ |
| `resultado_pontos` | negativo (perdedor) |
| `tipo_setup` | "OCO" |
| `notas_livres` | "LTB forte 23/08", "neck line" ≈ 29.140–29.150, stop acima da cabeça |
| `fonte` | print_reconstruido |
| **Nível de grid relevante** | 0,625 = 29.172,00 — entrada ficou entre 0,5 e 0,75 |
| **Classificação esperada** | macro_regiao = Neutra (zona 5, Premium Neutro); alinhamento = Neutro |
| **Contexto adicional relevante** | O painel de 1H (Print 2) mostra a tendência maior ainda em alta ativa após o Trade 1 — ou seja, este OCO (venda) provavelmente também estava **contra a tendência maior**, o que a Seção 8 (item 4) e o Cenário 3 devem conseguir isolar como variável separada da zona.

Esses dois casos servem como teste de regressão do pipeline: se o código classificar o Trade 1 como Premium Forte/Alinhado e o Trade 2 como Neutro, a lógica de classificação de zona está implementada corretamente.
