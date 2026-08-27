# Escopo da sessão — 2026-08-07

Registro do que foi feito, decidido e ainda está pendente nesta sessão
longa, a pedido do Jesué (pausa pra registrar antes de investigar um
problema de estabilidade). Não é changelog formal (isso já está em
`CHANGELOG.md`) — é um resumo de navegação pra retomar o contexto rápido.

## 1. Gatilho da sessão

Jesué deixou uma ordem pendurada e foi estopado em segundos quando o
payroll (NFP) dos EUA saiu em 07/08/2026 — ele não sabia que havia
divulgação de alto impacto naquele horário.

## 2. Calendário econômico — Fase 2 (CONCLUÍDA)

- Pesquisa: investing.com e financialjuice.com **não têm API oficial** —
  só scraping de terceiros (risco de ToS, quebra sem aviso). Descartados
  como fonte de dado estruturado.
- Fonte escolhida: feed público do **Forex Factory**
  (`nfs.faireconomy.media/ff_calendar_thisweek.json` +
  `ff_calendar_nextweek.json`) — sem chave, cobre USD/EUR/GBP/etc, NÃO
  cobre BRL. Lado Brasil (IPCA/PIB) virou lista estática a partir do
  calendário oficial do IBGE.
- Implementado em `calendario_economico.py`: `obter_eventos_dinamicos()`
  com cache em disco (TTL 3h) + cache em memória (TTL 60s, necessário
  porque `dashboard.py` chama isso a cada 1s).
- **Bug real corrigido nesta sessão** (achado tarde, ao investigar o
  painel novo): o endpoint `nextweek.json` retorna 404 quando o CDN ainda
  não publicou (comportamento normal, não erro) — mas o código tratava
  isso como falha total do fetch. Corrigido em `_buscar_feed_ff_da_rede()`
  pra tratar 404 como "ainda não publicado" e continuar só com
  `thisweek`. Testado com mock (sem abusar do rate-limit real deles).
- Confirmado ao vivo que o feed traz exatamente o payroll do incidente
  real (Non-Farm Employment Change/Unemployment Rate/Average Hourly
  Earnings, USD/High, 08:30 ET).

## 3. Sino de notificações (CONCLUÍDO)

- Jesué apontou que o aviso só aparecia no painel Quant Lab, mas ele
  opera na aba **Posição** — nunca veria.
- Descoberto sistema de notificações já parcialmente construído (sino
  global no rodapé do menu, visível em qualquer aba): toggles em
  `config_operacional.py` (`_NOTIFICACOES_PADRAO`), badge calculado em
  `dashboard.py::atualizar_badges_menu`.
- Adicionado 5º tipo `aviso_noticia`, ligado a
  `cal_eco.janela_de_noticia_ativa()`. Também populado o conteúdo REAL do
  popover do sino (antes era um placeholder fixo "Nenhuma notificação do
  Quant Lab ainda.", mesmo com pendência real).
- Confirmado ao vivo pelo Jesué: "sino funciona".

## 4. Bug corrigido: `parar_super_quant.py` (CONCLUÍDO)

- O script de parada só reconhecia processos com "dashboard.py"/
  "diario_app_classico.py" na `CommandLine`. Mas o launcher headless
  (`iniciar_headless.pyw`, chamado por `Iniciar Super Quant.vbs`) roda
  `dashboard.py` via `runpy.run_path` DENTRO do próprio `pythonw.exe` —
  nunca aparece "dashboard.py" na linha de comando, então o script nunca
  matava o processo real (só o filho do Diário).
- Corrigido: `ALVOS` ganhou `"iniciar_headless.pyw"`. Validado via
  dry-run (sem matar o processo de verdade) e depois usado de verdade
  vários restarts nesta sessão, funcionando.

## 5. Reforma do Quant Lab — padrão TradeZella (CONCLUÍDA, 4 fases)

Jesué pediu ("puxa o fio") pra modernizar o Quant Lab (Hero/gauges,
Market View, Rastreador de Tendência, Price Action+Traçados em
`dashboard.py`) pro mesmo padrão DMC (`dash-mantine-components`) + Tabler
icons já usado no Diário desde julho (`spec_redesenho_tradezella.md`).

**Decisão arquitetural central**: `atualizar_dashboard` reconstruía
`hero-conteudo`/`market-view-conteudo`/`rastreador-conteudo` a cada 1s
(via `interval-live`). Componentes DMC animados recriados a cada tick
"piscariam"/perderiam a transição. Resolvido separando CASCA (montada 1x,
ids estáveis, nunca alvo do tick) de VALOR (callback próprio, só troca
leaf props — nunca `children` do wrapper). Confirmado empiricamente
(marcador `data-marca-teste` via JS sobrevivendo a múltiplos ticks) que
funciona.

Plano completo aprovado via EnterPlanMode em
`C:\Users\jesue\.claude\plans\frolicking-jumping-pascal.md`.

- **Fase 1** — Toolbar de Traçados: glifos (`⟲`, sem ícone em "Nível
  S/R") → `DashIconify`. "+ Criar linha" → `dmc.Button`.
- **Fase 2** — Market View (5 cards) + Rastreador (5 tiers + MME21) →
  `dmc.Card`, padrão casca/valor. Setas `▲`/`▼`/`—` → `DashIconify`.
- **Fase 3** — Hero: os 5 gauges (`gauge_cockpit()`, arco Plotly
  desenhado à mão) → `dmc.RingProgress` (decisão confirmada com Jesué —
  perde a agulha/arco cockpit, ganha transição de preenchimento real).
  Clique delegado (`_gauge_clicavel`/`assets/hero_gauges.js`) preservado
  **sem nenhuma mudança de JS** — testado ao vivo em gauge estático
  ("Força") e dinâmico ("Correlação"), balão explicativo abriu certo nos
  dois. `_POSICAO_TAIL_GAUGE` recalculada pro novo tamanho (200px→150px),
  conferida via `getBoundingClientRect`.
- **Fase 4** — Limpeza: badges do ESTUDOS → `dmc.Badge`, toggle `▾`/`▸`
  de "Ver histórico de toques" → `DashIconify`.

Cada fase: implementada → `testes/auditoria_ids_callbacks.py` (0
acoplamentos) → restart real (`parar_super_quant.py` + `Iniciar Super
Quant.vbs`) → verificado ao vivo no navegador com dado real de produção
(não simulado) antes de avançar pra próxima.

Único arquivo tocado: `dashboard.py` (zero mudança em `assets/*.js`/
`assets/*.css` — as animações `.tz-card` já existiam do redesenho do
Diário).

`gauge_cockpit()` removida (órfã). `_seta()` (helper não usado, `▲`/`▼`
em texto puro) permanece — dead code pré-existente, fora do escopo desta
reforma (não é ícone de botão, é texto solto — e nem é chamado em lugar
nenhum).

## 6. Painel visual de calendário/notícias — EM ANDAMENTO, PAUSADO AQUI

Depois da reforma do Quant Lab, Jesué confirmou ("siga") continuar pro
painel visual que ele queria desde o início: tabela de calendário estilo
investing.com + manchetes em destaque do FinancialJuice.

**Decisões já tomadas com o Jesué (AskUserQuestion)**:
1. **Tabela de calendário**: usar o widget oficial gratuito do
   **TradingView** (`tradingview.com/widget-docs/widgets/calendars/
   economic-calendar/`) em vez do motor Forex Factory já construído —
   porque o feed do FF não traz o valor "Atual" (só previsão/anterior),
   e o TradingView mostra tudo (hora/moeda/evento/importância/atual/
   projeção/anterior) igual ao investing.com, sem risco de ToS (widget
   oficial, iframe).
   - Embed code JÁ EXTRAÍDO com sucesso (via Browser pane, sem
     problema): é um `<div>` + `<script src="https://s3.tradingview.com/
     external-embedding/embed-widget-events.js">` com um JSON de config
     (`colorTheme`, `isTransparent`, `locale`, `countryFilter`,
     `importanceFilter`, `width`, `height`).
2. **Manchetes**: usar o widget oficial do **FinancialJuice** (Headlines)
   **em inglês mesmo, sem tradução** — porque tradução exigiria ler o
   conteúdo de dentro de um iframe de outra origem, o que não dá (e
   reintroduziria risco de scraping).
   - Embed code do widget "Headlines" do FinancialJuice também **já foi
     extraído com sucesso** antes do problema começar (ver seção 7
     abaixo, o valor real está registrado lá):
     ```html
     <!-- FinancialJuice Widget-->
     <div id="financialjuice-news-widget-container"></div>
     <!--Place this script after </body> -->
     <script type="text/javascript">
         var jo = document.createElement("script");
         jo.type = "text/javascript";
         jo.id= "FJ-Widgets";
         var r = Math.floor(Math.random() * (9999 - 0 + 1) + 0);
         jo.src = "https://feed.financialjuice.com/widgets/widgets.js?r=" + r + "";
         jo.onload = function(){
         var options = {};
          options.container = "financialjuice-news-widget-container";
         options.mode = "Dark";
         options.width= "500px";
         options.height= "600px";
         options.backColor= "1e222d";
         options.fontColor= "b2b5be";
         options.widgetType= "NEWS";
        new window.FJWidgets.createWidget(options);
             }
          document.getElementsByTagName("head")[0].appendChild(jo);
     </script>
     ```

**ATUALIZAÇÃO — IMPLEMENTADO e verificado ao vivo, com cautela, depois da
investigação do crash (seção 7)**: `_construir_secao_mercado_externo()`
em `dashboard.py` (nova seção "CALENDÁRIO & NOTÍCIAS", no fim do Quant
Lab, depois de ESTUDOS) + `assets/widgets_mercado.js` (novo arquivo) —
os dois containers ficam vazios no Python, preenchidos 100% client-side
(mesmo padrão de `lw-chart-tracados`, nunca tocados pelo tick de 1s).
Testado com 1 aba só, monitorando memória de processo Chrome antes/depois
de cada widget carregar (2382→2407→2328→2208 MB, estável, sem pico) —
os dois widgets renderizaram corretamente (iframe real do TradingView com
`locale=pt`/tema certo; iframe real do FinancialJuice com `mode=Light`/
dimensões certas), sem erro de console.

## 7. Problema reportado pelo Jesué — INVESTIGAR (esta é a tarefa atual)

Ao tentar extrair o embed code do widget "Headlines" do financialjuice.com
via Browser pane, a sessão de preview ficou instável: várias chamadas
`preview_start`/`navigate`/`get_page_text` retornaram erro "No preview is
open", exigindo reabrir o preview repetidamente (pelo menos 4x seguidas)
antes de conseguir interagir com a página de verdade. Jesué reporta que
isso coincidiu com o app do Claude travando/quebrando, a ponto de
precisar reinstalar 3 vezes.

Ver arquivo de investigação separado (a ser escrito a seguir).

## Pendências gerais, em ordem

Itens 1-3 originais (investigar crash, decidir posição do painel,
implementar os embeds) — **todos concluídos nesta sessão**. Único item
que sobra:

1. Relógio de sessões de mercado — "perfumaria", cotado por último
   (market24hclock.com sem widget oficial; alternativa seria componente
   nativo com as 4 sessões de horário fixo).
