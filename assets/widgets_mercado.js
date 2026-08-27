// assets/widgets_mercado.js — Calendário econômico (TradingView) +
// manchetes em destaque (FinancialJuice), dentro do Quant Lab
// (2026-08-07). Os dois são widgets OFICIAIS e gratuitos de terceiro —
// pesquisa confirmou que nem investing.com nem financialjuice.com têm API
// própria (só scraping arriscado); TradingView cobre a tabela com valor
// "Atual" que o motor Forex Factory não tem, e o widget de manchetes do
// FinancialJuice fica em inglês mesmo (tradução exigiria ler o conteúdo
// de dentro de um iframe/script de outra origem, o que não dá).
//
// Os dois se auto-injetam via <script> dinâmico — script tag criado via
// innerHTML não executa em React, então isso só funciona via
// document.createElement('script') puro, mesmo truque que os próprios
// snippets oficiais deles já usam. `dataset.wired` evita reinjeção caso o
// MutationObserver dispare de novo (container é estático, nunca
// recriado pelo tick de 1s — mesmo raciocínio de lw-chart-tracados).
(function () {
  'use strict';

  function temaAtual() {
    return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
  }

  function iniciarTradingView() {
    var container = document.getElementById('tradingview-calendar-container');
    if (!container || container.dataset.wired) return;
    container.dataset.wired = '1';

    var wrapper = document.createElement('div');
    wrapper.className = 'tradingview-widget-container__widget';
    container.appendChild(wrapper);

    var script = document.createElement('script');
    script.type = 'text/javascript';
    script.src = 'https://s3.tradingview.com/external-embedding/embed-widget-events.js';
    script.async = true;
    script.innerHTML = JSON.stringify({
      colorTheme: temaAtual(),
      isTransparent: true,
      locale: 'pt',
      // Só EUA e Brasil (pedido do Jesué, 2026-08-07) — o padrão do
      // widget é "top 20 economias", ruído demais pro que interessa aqui.
      countryFilter: 'us,br',
      importanceFilter: '-1,0,1',
      width: '100%',
      height: 550,
    });
    container.appendChild(script);
  }

  function iniciarFinancialJuice() {
    var container = document.getElementById('financialjuice-news-widget-container');
    if (!container || container.dataset.wired) return;
    container.dataset.wired = '1';

    var tema = temaAtual();
    var jo = document.createElement('script');
    jo.type = 'text/javascript';
    jo.id = 'FJ-Widgets';
    var r = Math.floor(Math.random() * 9999);
    jo.src = 'https://feed.financialjuice.com/widgets/widgets.js?r=' + r;
    jo.onload = function () {
      if (!window.FJWidgets) return;
      // A lib do FJ não aceita '100%' de largura/altura (precisa de px
      // fixo) — mede o container DEPOIS do grid/flex já ter esticado ele
      // até a altura da coluna esquerda (ver `_construir_secao_mercado_
      // externo`/`_bloco_manchetes_financialjuice` em dashboard.py,
      // 2026-08-12: "estenda o bloco das manchetes para fechar o espaço
      // vazio") — o widget nasce já do tamanho certo em vez de deixar vão
      // vazio embaixo dele dentro do card.
      //
      // Bug real 2026-08-13 (reportado com print: card bem mais alto que
      // o conteúdo, vão branco enorme embaixo das manchetes): este
      // `onload` dispara assim que o SCRIPT do FJ termina de carregar da
      // rede — não tem nenhuma relação com o painel Quant Lab estar
      // visível. Como o Quant Lab nasce `display:none` (só fica visível
      // quando o usuário clica lá), a medição quase sempre pegava o
      // container ainda escondido (rect 0×0), caía nos mínimos
      // hardcoded (320×400) e ficava PRESA nesse tamanho pra sempre — a
      // lib do FJ não expõe um jeito de redimensionar depois de criado.
      // Mesmo princípio de `lwchart_backtest.js`/`lwchart_replay.js`
      // (`_tentarRenderizar`): espera em loop até o container ter um
      // tamanho REAL antes de criar o widget, em vez de medir cedo demais
      // e nunca mais corrigir.
      // Bug real #2 encontrado testando o fix acima (mesmo dia): a coluna
      // direita (este container) fica dentro de uma cadeia `flex:1`
      // (Card > container > CSS Grid `align-items:stretch` da coluna) —
      // no instante exato em que a largura/altura cruza o limiar de
      // "visível" (>10px), o layout pode ainda estar se resolvendo
      // (browser ainda recalculando a altura da coluna esquerda), e uma
      // medição PREMATURA vira um valor absurdo (5000px+ observado ao
      // vivo) — que, criado o widget com esse height fixo, infla a
      // altura do próprio container (o iframe passa a exigir aquele
      // espaço), a coluna esquerda estica junto (`align-items:stretch`)
      // e o vão vazio reaparece, só que do lado esquerdo. Como a lib do
      // FJ não deixa redimensionar depois, exige DUAS blindagens: (1) só
      // aceita a medição depois de bater a MESMA altura em 3 leituras
      // seguidas (garante que o layout parou de se mexer, não é só "não
      // é mais zero"); (2) um teto de sanidade — nenhuma coluna de
      // cards deste painel deveria legitimamente passar de ~1600px.
      var tentativas = 0;
      var MAX_TENTATIVAS = 200;   // ~60s — cobre o usuário demorar pra visitar o Quant Lab
      var INTERVALO_MS = 300;
      var ALTURA_MAXIMA_SANA = 1600;
      var leiturasEstaveis = 0;
      var alturaAnterior = null;
      function tentarCriar() {
        var rect = container.getBoundingClientRect();
        if (rect.width < 10 || rect.height < 10) {
          leiturasEstaveis = 0;
          alturaAnterior = null;
          if (tentativas < MAX_TENTATIVAS) { tentativas += 1; setTimeout(tentarCriar, INTERVALO_MS); }
          return;
        }
        var alturaAtual = Math.round(rect.height);
        if (alturaAnterior !== null && Math.abs(alturaAtual - alturaAnterior) <= 2) {
          leiturasEstaveis += 1;
        } else {
          leiturasEstaveis = 0;
        }
        alturaAnterior = alturaAtual;
        if (leiturasEstaveis < 3) {
          if (tentativas < MAX_TENTATIVAS) { tentativas += 1; setTimeout(tentarCriar, INTERVALO_MS); }
          return;
        }
        var largura = Math.max(Math.round(rect.width), 320);
        var altura = Math.min(Math.max(alturaAtual, 400), ALTURA_MAXIMA_SANA);
        new window.FJWidgets.createWidget({
          container: 'financialjuice-news-widget-container',
          mode: tema === 'dark' ? 'Dark' : 'Light',
          width: largura + 'px',
          height: altura + 'px',
          backColor: tema === 'dark' ? '1e222d' : 'ffffff',
          fontColor: tema === 'dark' ? 'b2b5be' : '131722',
          widgetType: 'NEWS',
        });
      }
      tentarCriar();
    };
    document.getElementsByTagName('head')[0].appendChild(jo);
  }

  function iniciar() {
    iniciarTradingView();
    iniciarFinancialJuice();
  }

  // Mesmo padrão de espera segura de assets/lwchart.js: o container só
  // existe depois do 1º render do Dash — o observer continua vivo até
  // os dois estarem montados.
  var observer = new MutationObserver(function () {
    iniciar();
    var tv = document.getElementById('tradingview-calendar-container');
    var fj = document.getElementById('financialjuice-news-widget-container');
    if (tv && tv.dataset.wired && fj && fj.dataset.wired) observer.disconnect();
  });
  observer.observe(document.body, { childList: true, subtree: true });
  iniciar();
})();
