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
