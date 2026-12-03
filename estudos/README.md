# `estudos/` — testes estatísticos de hipótese sobre o journal

Modelo para testar uma tese de trading contra os trades reais antes de
implementar qualquer coisa no sistema vivo. Nasceu do estudo de zonas de
preço (2026-08-25) e existe para que o próximo teste não precise redescobrir
as mesmas armadilhas.

**Regra de ouro:** um estudo aqui NÃO implementa nada. Ele responde
"vale a pena implementar?". Só depois de o estudo fechar positivo é que o
código entra em `features.py`/`ai_analyst.py`/dashboard.

## Três invariantes que não se negociam

1. **READ-ONLY.** Estudo lê `persistencia.py` e nunca escreve. Saída vai
   para `estudos/saida/`, nunca para `data/base_processada/`.
2. **Nenhuma exclusão silenciosa.** Todo trade descartado entra no ledger de
   exclusões, com o motivo. Sem isso não dá para saber que fração do
   histórico a conclusão cobre — e uma conclusão sobre 40% da base
   apresentada como se fosse sobre 100% é pior que nenhuma conclusão.
3. **Anti-lookahead por assert, não por convenção.** Toda janela de contexto
   passa por `comum.afirmar_sem_lookahead()`. É o erro mais fácil de cometer,
   o mais silencioso, e o que infla artificialmente qualquer correlação.
   Chame o assert mesmo quando "obviamente" está certo.

## Como montar um estudo novo

```
estudos/
  comum.py            <- núcleo agnóstico à hipótese (não mexer sem motivo)
  <hipotese>.py       <- pipeline específico do estudo
  lab_template.html   <- shell do laboratório (copiar e adaptar as seções)
  saida/              <- dataset + laboratório gerados (não versionar dados)
```

O `<hipotese>.py` faz só o que é da hipótese: classificar, segmentar, definir
os cenários "e se". Tudo que é de rigor estatístico vem de `comum.py`:

| De `comum.py` | Para quê |
|---|---|
| `carregar_trades_elegiveis()` | journal + ledger de exclusões |
| `descobrir_offset_fuso()` | fuso **descoberto**, nunca assumido |
| `janela_fechada_antes()` / `afirmar_sem_lookahead()` | anti-lookahead |
| `pregoes_ate()` | calendário real de pregões, tirado dos próprios dados |
| `detectar_swings()` / `classificar_tendencia()` / `resample_h1()` | tendência maior sem indicador |
| `metricas()` / `wilson()` / `selo_amostra()` / `ic_sobrepoe()` | métricas + IC + rótulo de amostra |
| `gerar_lab()` | injeta o dataset no template do laboratório |

**Divisão Python/JS:** o pipeline pesado (reconstruir contexto de mercado a
partir de candles, com anti-lookahead) roda em Python e sai num JSON. As
métricas e segmentações rodam no laboratório, em JS, sobre esse JSON. Assim
os filtros são livres em vez de pré-cozidos, e mudar de parâmetro é instantâneo
em vez de exigir re-rodar o pipeline.

## Checklist de rigor

Antes de acreditar em qualquer resultado:

- [ ] **Fuso validado empiricamente.** O preço de entrada tem que cair dentro
      do [low, high] da candle que contém o horário. Se bater menos de ~85%,
      pare — a base está desalinhada. *(XAUUSD estava +3h: candles em UTC,
      journal em Brasília. Sem esse teste o estudo sairia errado em silêncio.)*
- [ ] **Confundidor procurado antes de comemorar.** Todo efeito aparente tem
      que ser testado DENTRO de cada nível da variável concorrente óbvia
      (direção, tendência, ativo, período). Se o efeito some quando você
      controla, o efeito era da outra variável. *(Na tese de zonas, a zona
      sumiu inteira dentro do regime de tendência.)*
- [ ] **Robustez a parâmetro.** Rode a mesma pergunta sob todas as definições
      plausíveis do parâmetro (janela, modo, profundidade). Se o SINAL
      inverte, é artefato de parâmetro — e isso não melhora coletando mais
      trades sob a mesma definição.
- [ ] **IC de Wilson em toda proporção.** IC normal mente em amostra pequena,
      e aqui a amostra é sempre pequena. Se os IC se sobrepõem, não afirme
      diferença.
- [ ] **Selo de amostra em toda métrica.** `< 20` insuficiente · `20–30`
      indicativo · `> 30` utilizável.
- [ ] **Comparações múltiplas declaradas.** Separe a hipótese primária
      pré-definida do que é exploratório. Com dezenas de cortes sobre ~100
      trades, achar um recorte dramático é o resultado esperado do acaso.
- [ ] **Teste operacional, não só estatístico.** "As médias empatam" e "usar
      isso como regra teria custado dinheiro" são afirmações diferentes. A
      segunda é a que decide se a tese vira regra.

## Armadilhas específicas desta base

Descobertas custando tempo real — não redescubra:

- **Só ~145 dos 287 trades têm hora e preço de entrada.** Os 142 restantes
  vêm do import antigo `.xlsm`, que só gravou a data. É o gargalo de amostra
  de qualquer estudo que precise reconstruir contexto de mercado.
- **A base de candles atrasa.** Vai até 2026-08-12 (WIN/WDO) e 08-11
  (XAU/EUR), enquanto há trades até 08-24. Rode `python run_backtest.py
  --atualizar` antes se precisar da cobertura completa.
- **Breakeven é ~20% da base.** Entra no denominador da taxa de acerto e não
  conta como win nem loss (convenção de `diario_trade.calcular_estatisticas`).
  Tratar diferente muda toda comparação.
- **`resultado_pontos` não é comparável entre ativos.** WIN, WDO e XAUUSD têm
  escalas diferentes. Para métrica agregada use `saldo_operacao_reais`, que
  já está em moeda única; ou R-múltiplo — mas `stop_pontos` só existe em ~1/3
  da base.
- **Campos de S/R do journal estão vazios.** `nivel_sr_tipo` e
  `nivel_sr_forte` são 100% nulos. Qualquer estudo de confluência com S/R
  está bloqueado até isso ser preenchido.
- **`datetime` da candle é a ABERTURA.** A candle só está disponível a partir
  de `datetime + timeframe`. Usar `datetime < entrada` vaza a candle em
  formação.
- **Windows/cp1252 mata print de caractere não-latino1.** Chame
  `sys.stdout.reconfigure(encoding="utf-8")` no `__main__`.

## O laboratório

`lab_template.html` é o shell: tokens de tema (herdados de `assets/style.css`,
com os três estados claro/escuro), trilha de parâmetros fixa, barras de IC,
tabelas, matriz de confundidor, faixa de robustez e o bloco de método. Um
estudo novo copia o template e troca as seções específicas da hipótese
(cards, macro-região, zona fina) — a mecânica de controles, métricas e
veredito é reaproveitável como está.

O JSON entra por `<script id="dados" type="application/json">__DADOS__</script>`,
substituído por `comum.gerar_lab()`.

**O veredito é escalonado de propósito**, e a ordem importa:
`inconclusiva por amostra` → `não sustentada` (IC sobrepõe) →
`refutada como filtro` (IC sobrepõe **e** aplicar a regra piora a carteira) →
`indício a favor` / `refutada` (IC separados). Nunca force conclusão positiva.

## Estudos rodados

| Estudo | Data | Amostra | Veredito |
|---|---|---|---|
| [Zonas de preço](../roteiro_backtesting_zonas_preco.md) — reversão funciona melhor em região extrema do range? | 2026-08-25 | 115 de 287 | **Refutada como filtro.** IC sobrepõem; evitar a zona neutra piora o saldo de −R$257 para −R$350; sinal inverte em 3 das 6 definições de range; o efeito some ao controlar por tendência. Achado lateral (exploratório, N=16): venda em tendência de alta no H1 rende −R$399 com 6% de acerto. |
| [Método JUST — motor mecânico](../METODO_JUST_logica_backtest.md) (`metodo_just.py`, % como gatilho isolado) | 2026-08-30 | WIN/WDO ~2 anos, XAU/EUR ~1 ano; MNQ sem dados | **Lead de pesquisa, não estratégia.** O "1%" fixo perde nos 4 ativos em M5. Entrada 0,6–0,9% vira positivo in-sample (WIN +0,16R) mas walk-forward não sustenta (WDO 0/4; WIN/XAU 2/4). Modo 1 (k×vol) não bate o % fixo. Saída: `BACKTEST_resultados.md` + `BACKTEST_feedback.md` + `BACKTEST_operacional.md` + lab. |
| [Perfil de regiões](../ROTEIRO_ESTUDOS_REGIOES.md) (`perfil_regioes.py`) — **onde o preço é aceito × onde é atravessado**. Estudo de CONTEXTO, não de sinal | 2026-09-01 | 6 ativos, 299 a 925 pregões | **POSITIVO, e é o achado mais forte.** Barato/caro é DESCRIÇÃO (onde o preço está na distribuição), não previsão de retorno — foi o erro de alvo dos 3 estudos anteriores. Perfil de tempo-no-preço por faixa de 0,1×ADR: **estável entre anos (corr +0,96 a +0,98) e IGUAL entre ativos (corr média +0,953; WIN×WDO +0,989, XAU×JPY +0,997)** — regularidade de estrutura de mercado. Miolo (50% do tempo) em −0,3 a +0,25 ADR; 50% dos fundos do dia acima de −0,43; 90% acima de −1,19. Dá 4 zonas marcáveis e um percentil de tempo como lastro. |
| [Confluência + decomposição incremental](../ROTEIRO_ESTUDOS_REGIOES.md) (`confluencia.py`) — a região vira operável junto com o que o motor de features já calcula? | 2026-09-01 | 6 ativos, 3.031 a 9.262 chegadas em região por ativo | **Corrige o `price_regions` e fecha o arco.** Medindo do FECHAMENTO da barra que chega (e não do centro da região), a vantagem **inverte de sinal**: WIN +0,112→−0,048, US100 +0,151→−0,020. Só a referência de entrada faz isso. O nulo de permutação do estudo anterior não pegou porque embaralhava a baseline (o *onde*), não a mecânica de entrada (o *como*). **Base negativa nos 6** — operar a região no escuro perde. Única condição com acordo entre ativos: **gatilho de pin, 5/6 positivos, +0,026 ATR** (bate com o `just_confluencia`); S/R junto e dia esticado dão 3/6 (inconsistente); exaustão e 1º toque, 1/6. |
| [Mapa de extremo do dia](../ROTEIRO_ESTUDOS_REGIOES.md) (`mapa_extremo.py`) — dá pra dizer se o preço está barato/caro pela posição dele? | 2026-09-01 | WIN/WDO ~520 pregões · XAU/US100/JPY ~920 · EUR 299 (56k a 215k barras por ativo) | **Negativo na pergunta principal, e separa duas coisas.** (a) *Quanto* o preço vai se mexer é PREVISÍVEL — taxa-base estável por ativo (B3 ~50%, FX 60–64%) e calibra fora da amostra (US100 previu 0,308 de amplitude e realizou 0,286). (b) *Para que lado* NÃO é: só **23/178 células (12,9%)** com viés direcional de IC fora do zero — contra ~5% do acaso, sem correção pra 178 comparações — e as significativas **se contradizem entre ativos** (`−1,0 a −0,6 | fundo do dia` = caro no WIN, barato no EUR). → geometria sozinha não diz barato/caro. Sobe a prioridade da confluência com o motor de features. IC por bootstrap em blocos por dia; validação por ano. |
| [Regiões de preço](../BACKTEST_Price_Levels_Anticovardia.md) (`price_regions.py`) — onde comprar/vender a partir do fechamento anterior; **substitui `price_levels.py`** | 2026-09-01 | WIN/WDO ~520 pregões; XAU/US100/JPY ~920 (Dukascopy); EUR 299 | **Indício a favor, com ressalva.** Mede VANTAGEM (excursão de volta − de continuação, em ATR), não taxonomia. Existe reversão real: excesso sobre o nulo de permutação de **+0,11 a +0,19 ATR em 5 de 6 ativos** (XAU o fraco, +0,05). **Nenhum número redondo é especial** — redondo empata com deslocado 0,05% nos 6. **A distância não discrimina**: em % fixo a curva sobe (seleção de dia grande), em ADR fica plana ~0,10–0,18. → o filtro não é o nível, é o CONTEXTO. Vantagem é potencial (MFE−MAE), não P&L. |
| [Price Levels Anticovardia](../BACKTEST_Price_Levels_Anticovardia.md) (`price_levels.py`) — em quais % fixos da baseline (fech. anterior) o preço mais reage? NÃO simula trade | 2026-09-01 | WIN/WDO M5 ~2 anos e M1 ~6-9 meses; XAU/EUR/US100 pendentes (backfill Dukascopy) | **Premissa não sustentada (WIN/WDO M5).** O preço IMPULSA através dos % fixos ~2× mais do que os respeita (impulsão ~40% vs reação útil ~20%); nenhum % se destaca (scores dos confiáveis todos parecidos); walk-forward instável (1/3 anos). Baseline B (ajuste) fora — sem série. Bate com o JUST mecânico. Saída: `PRICE_LEVELS_resultados_M{tf}.md` + `_feedback_M{tf}.md` + CSV por ativo. Reação útil idêntica nos 3 regimes de tendência H1 (não é artefato de tendência — mas também não há sinal). |
| [Método JUST — confluência + gatilho, LÓGICA EM 3 ETAPAS](../referencia/5-estrategias-mercado-internacional.pdf) (`just_confluencia_3etapas.py`) | 2026-08-31 | idem; M1 bloqueado (MT5 sem auth); tick ~13-21 dias | **XAUUSD é o mais robusto de todo o estudo.** Sequência: (A) catalogar toda ativação de gatilho → (B) quais foram à favor (MFE vs MAE, ranqueia por edge não volume) → (C) só então stop/alvo, anti-loteria. XAUUSD: engolfo na máx/mín do dia em exaustão, alvo 1,5:1 → E[R] +0,205R, **n 199, walk-forward 3/4**. WIN: pin num topo/fundo forte, mercado lateral, alvo 4:1 → +0,240R mas n só 104. WDO/EUR n<45 (sem validar). Etapa B confirma: "só região" = borda ZERO (MFE≈MAE); o edge é o candle + confluência. Tick (só WIN, 4 trades): M5 SUPERESTIMA ~0,5R. Saída: `BACKTEST_3etapas_resultados.md` + `BACKTEST_3etapas_setups.html` (passo-a-passo). |
| [Método JUST — confluência + gatilho de PA](../referencia/5-estrategias-mercado-internacional.pdf) (`just_confluencia.py`, varredura greedy — SUPERSEDIDA pela de 3 etapas) | 2026-08-30 | idem | **Indício a favor no WIN.** % do JUST = região; só entra com **região extrema + confluência S/R + candle de confirmação** (features `tipo_candle`/`pivo_imediato`/`fase_tendencia`). WIN: **E[R] +0,198 R / 387 trades / PF 1,43 / walk-forward 3/4 folds positivos** (config: região ±0,5% da POC, gatilho forte\|pin\|engolfo\|exaustão, entrada no rompimento, stop +0,5·ATR, alvo 3:1). Só a favor da tendência do dia → +0,37R. XAU +0,40R mas loteria (WR 21%, alvo 12:1); WDO/EUR amostra pequena. **Confirma que o gatilho de PA era o que faltava.** Saída: `BACKTEST_confluencia_resultados.md` + `BACKTEST_confluencia_operacional.md` + `lab_just_confluencia.html`. |
