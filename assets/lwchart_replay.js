// assets/lwchart_replay.js
// Player de Replay (trade único e "Replay do Dia") do Diário de Trade —
// diario_app_classico.py, Drawer `drawer-replay-trade`. Instância
// INDEPENDENTE da Lightweight Charts, sem relação com window.SQ_CHART (o
// gráfico "ao vivo" do Quant Lab) nem window.SQ_CHART_BACK (o gráfico de
// tick do Drawer de Backtesting) — mesmo princípio de isolamento dos dois.
//
// Candles FECHADOS vêm sempre prontos do payload (assados em replay_tick.py
// a partir do parquet de candle M5 já persistido) — nunca recomputados de
// tick aqui. Só o candle EM FORMAÇÃO (o "vivo") é calculado no cliente a
// partir da fatia de tick do bucket M5 corrente, conforme o playback avança.
// Isso garante que TODO `series.setData()` fica sempre <= ~116 barras
// (1 sessão B3 em M5 + 1 barra viva), bem abaixo do teto empírico de
// ~166-184 barras já documentado em lwchart_backtest.js pro build
// vendorizado da Lightweight Charts — por isso este arquivo nunca chama
// fitContent() sobre um conjunto não-limitado.
//
// Toda interação de playback (play/pause/step/velocidade/scrub) é JS puro,
// sem round-trip Dash — só o carregamento inicial do payload (1 trade ou
// 1 dia+ativo) passa por callback Python. Mesma disciplina de
// `.btn-reset-zoom`/toolbar de traçados em assets/lwchart.js.
(function () {
  'use strict';

  window.SQ_CHART_REPLAY = { chart: null, series: null, estado: null };

  var COR_ENTRADA = '#C8A96E';       // dourado — mesma cor de destaque do resto do clássico
  var COR_ENTRADA_APROX = '#8888AA'; // cinza — marca "aproximado" (sem ticket MT5 exato)
  var COR_GANHO = '#2ECC8A';
  var COR_PERDA = '#E05C5C';
  var COR_NEUTRO = '#8888AA';

  function corTema(nome, fallback) {
    var val = getComputedStyle(document.documentElement).getPropertyValue(nome).trim();
    return val || fallback;
  }

  function limpar() {
    if (window.SQ_CHART_REPLAY.chart) {
      try { window.SQ_CHART_REPLAY.chart.remove(); } catch (e) { /* já destruído */ }
    }
    window.SQ_CHART_REPLAY.chart = null;
    window.SQ_CHART_REPLAY.series = null;
    window.SQ_CHART_REPLAY.estado = null;
  }

  // =========================================================================
  // Entrada pública — chamada pelo clientside_callback em
  // diario_app_classico.py, reagindo a store-replay-payload. `payload` vem
  // `null` quando o backend recusou o replay (motivo já mostrado em
  // replay-titulo pela própria callback Python) — só limpa e sai.
  // =========================================================================
  var _geracaoAtual = 0;

  window.SQ_CHART_REPLAY.renderizar = function (payload) {
    limpar();
    _geracaoAtual += 1;
    if (!payload || !payload.ok || !payload.ticks || !payload.ticks.length) return;
    _tentarRenderizar(payload, 0, _geracaoAtual);
  };

  var MAX_TENTATIVAS = 30;   // ~1.5s no total — cobre a transição de 220ms do Drawer com folga
  var INTERVALO_MS = 50;

  function _tentarRenderizar(payload, tentativa, geracao) {
    if (geracao !== _geracaoAtual) return;  // usuário já trocou de trade/dia — descarta
    var el = document.getElementById('lw-chart-replay');
    if (!el || el.clientWidth === 0 || el.clientHeight === 0) {
      if (tentativa < MAX_TENTATIVAS) {
        setTimeout(function () { _tentarRenderizar(payload, tentativa + 1, geracao); }, INTERVALO_MS);
      }
      return;
    }
    _construirChart(el, payload);
  }

  // =========================================================================
  // Construção do chart + estado de playback
  // =========================================================================

  function _construirChart(el, payload) {
    // Mesma blindagem de lwchart_backtest.js: zera o container antes de
    // criar o chart novo, evita <canvas> duplicado acumulando entre
    // aberturas sucessivas do Drawer.
    el.innerHTML = '';

    var chart = LightweightCharts.createChart(el, {
      width: el.clientWidth,
      height: el.clientHeight,
      layout: {
        background: { color: corTema('--bg', '#0A0A0F') },
        textColor: corTema('--text2', '#8888AA'),
        fontFamily: 'JetBrains Mono, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: corTema('--border', '#1C1C28') },
        horzLines: { color: corTema('--border', '#1C1C28') },
      },
      crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
      rightPriceScale: { borderColor: corTema('--border', '#1C1C28') },
      timeScale: { borderColor: corTema('--border', '#1C1C28'), timeVisible: true, secondsVisible: true },
    });

    var series = chart.addCandlestickSeries({
      upColor: corTema('--green', '#2ECC8A'), downColor: corTema('--red', '#E05C5C'),
      borderUpColor: corTema('--green', '#2ECC8A'), borderDownColor: corTema('--red', '#E05C5C'),
      wickUpColor: corTema('--green', '#2ECC8A'), wickDownColor: corTema('--red', '#E05C5C'),
    });

    var ro = new ResizeObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        var r = entries[i].contentRect;
        chart.resize(Math.max(50, r.width), Math.max(50, r.height));
      }
    });
    ro.observe(el);

    window.SQ_CHART_REPLAY.chart = chart;
    window.SQ_CHART_REPLAY.series = series;

    var estado = _montarEstado(payload, chart, series);
    window.SQ_CHART_REPLAY.estado = estado;

    // Range inicial explícito (NUNCA fitContent() com o dia inteiro — ver
    // cabeçalho do arquivo). Fallback pro fitContent só se o range vier
    // inválido (mesmo idioma de lwchart_backtest.js).
    try {
      chart.timeScale().setVisibleRange(payload.range_inicial);
    } catch (e) {
      try { chart.timeScale().fitContent(); } catch (e2) { /* chart ainda não pronto */ }
    }

    _configurarControles(estado);
    estado._seek(0);
  }

  function _montarEstado(payload, chart, series) {
    var estado = {
      bars: payload.bars || [],
      ticks: payload.ticks || [],           // [[epoch, price], ...], já ordenado
      trades: payload.trades || [],
      bucketSegundos: payload.bucket_segundos || 300,
      velocidades: payload.velocidades && payload.velocidades.length ? payload.velocidades : [1, 2, 5, 10, 25, 50],
      idx: 0,
      velocidade: 1,
      tocando: false,
      timerId: null,
      _bucketCache: null,   // { bucketTime, startIdx } — acelera avanço sequencial
      _barraCache: null,    // { bucketTime, lastIdx, open, high, low, close } — idem
    };

    function bucketDoTempo(t) {
      return Math.floor(t / estado.bucketSegundos) * estado.bucketSegundos;
    }

    function acharInicioBucket(bucketTime, idx) {
      var cache = estado._bucketCache;
      if (cache && cache.bucketTime === bucketTime && cache.startIdx <= idx) {
        return cache.startIdx;
      }
      var i = idx;
      while (i > 0 && estado.ticks[i - 1][0] >= bucketTime) i--;
      estado._bucketCache = { bucketTime: bucketTime, startIdx: i };
      return i;
    }

    function construirBarraViva(bucketTime, idx) {
      var cache = estado._barraCache;
      var precoAtual = estado.ticks[idx][1];
      if (cache && cache.bucketTime === bucketTime && cache.lastIdx === idx - 1) {
        cache.high = Math.max(cache.high, precoAtual);
        cache.low = Math.min(cache.low, precoAtual);
        cache.close = precoAtual;
        cache.lastIdx = idx;
        return { time: bucketTime, open: cache.open, high: cache.high, low: cache.low, close: cache.close };
      }
      var startIdx = acharInicioBucket(bucketTime, idx);
      var open = estado.ticks[startIdx][1];
      var high = open, low = open;
      for (var i = startIdx; i <= idx; i++) {
        var p = estado.ticks[i][1];
        if (p > high) high = p;
        if (p < low) low = p;
      }
      var close = estado.ticks[idx][1];
      estado._barraCache = { bucketTime: bucketTime, lastIdx: idx, open: open, high: high, low: low, close: close };
      return { time: bucketTime, open: open, high: high, low: low, close: close };
    }

    function marcadoresAte(t) {
      var marcadores = [];
      estado.trades.forEach(function (tr) {
        var compra = tr.tipo_operacao === 'compra';
        if (tr.entrada_time <= t) {
          marcadores.push({
            time: bucketDoTempo(tr.entrada_time),
            position: compra ? 'belowBar' : 'aboveBar',
            color: tr.aproximado ? COR_ENTRADA_APROX : COR_ENTRADA,
            shape: compra ? 'arrowUp' : 'arrowDown',
            text: tr.aproximado ? 'Entrada (aprox.)' : 'Entrada',
          });
        }
        if (tr.saida_time !== null && tr.saida_time !== undefined && tr.saida_time <= t) {
          var corSaida = tr.cor === 'green' ? COR_GANHO : (tr.cor === 'red' ? COR_PERDA : COR_NEUTRO);
          marcadores.push({
            time: bucketDoTempo(tr.saida_time),
            position: compra ? 'aboveBar' : 'belowBar',
            color: corSaida,
            shape: compra ? 'arrowDown' : 'arrowUp',
            text: tr.aproximado ? 'Saída (aprox.)' : 'Saída',
          });
        }
      });
      marcadores.sort(function (a, b) { return a.time - b.time; });
      return marcadores;
    }

    // Toda ação de playback (play-tick, step, scrub) passa por aqui — único
    // caminho de redesenho, sem assimetria forward/backward: sempre
    // setData() do zero (barato, porque barsFechadas é sempre <= ~115 e a
    // barra viva é O(1) amortizado no caso sequencial).
    estado._seek = function (idx) {
      if (idx < 0) idx = 0;
      if (idx > estado.ticks.length - 1) idx = estado.ticks.length - 1;
      estado.idx = idx;
      var t = estado.ticks[idx][0];
      var bucketTime = bucketDoTempo(t);

      var barsFechadas = estado.bars.filter(function (b) { return b.time < bucketTime; });
      var barraViva = construirBarraViva(bucketTime, idx);
      series.setData(barsFechadas.concat([barraViva]));
      series.setMarkers(marcadoresAte(t));

      _atualizarBarraDeProgresso(estado, t);
    };

    estado.play = function () {
      if (estado.tocando) return;
      if (estado.idx >= estado.ticks.length - 1) estado.idx = 0;  // fim -> replay do começo
      estado.tocando = true;
      _atualizarBotaoPlay(true);
      _agendarProximoTick(estado);
    };
    estado.pause = function () {
      estado.tocando = false;
      if (estado.timerId) { clearTimeout(estado.timerId); estado.timerId = null; }
      _atualizarBotaoPlay(false);
    };
    estado.stepForward = function () { estado.pause(); estado._seek(estado.idx + 1); };
    estado.stepBack = function () { estado.pause(); estado._seek(estado.idx - 1); };
    estado.jumpToStart = function () { estado.pause(); estado._seek(0); };
    estado.jumpToEnd = function () { estado.pause(); estado._seek(estado.ticks.length - 1); };
    estado.setSpeed = function (mult) { estado.velocidade = mult > 0 ? mult : 1; };
    estado.seekPercentual = function (idx) { estado.pause(); estado._seek(idx); };

    return estado;
  }

  // Recursão setTimeout (não setInterval) — evita acúmulo de atraso se um
  // frame demorar mais que o nominal. Delay = delta REAL entre os 2
  // próximos ticks / velocidade, clampado — preserva o ritmo do mercado
  // (rápido em notícia, lento no almoço) sem travar nem congelar a aba.
  function _agendarProximoTick(estado) {
    if (!estado.tocando || estado.idx >= estado.ticks.length - 1) {
      estado.tocando = false;
      _atualizarBotaoPlay(false);
      return;
    }
    var deltaRealMs = (estado.ticks[estado.idx + 1][0] - estado.ticks[estado.idx][0]) * 1000;
    var delayMs = Math.min(400, Math.max(4, deltaRealMs / estado.velocidade));
    estado.timerId = setTimeout(function () {
      estado._seek(estado.idx + 1);
      _agendarProximoTick(estado);
    }, delayMs);
  }

  function _formatarHora(epochSeg) {
    var d = new Date(epochSeg * 1000);
    function pad(n) { return String(n).padStart(2, '0'); }
    return pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds());
  }

  function _atualizarBarraDeProgresso(estado, tempoAtual) {
    var slider = document.getElementById('replay-slider-scrub');
    if (slider && Number(slider.value) !== estado.idx) slider.value = String(estado.idx);
    var label = document.getElementById('replay-progress-label');
    if (label) {
      label.textContent = _formatarHora(tempoAtual) + ' · tick ' + (estado.idx + 1) + '/' + estado.ticks.length;
    }
  }

  function _atualizarBotaoPlay(tocando) {
    var iconePlay = document.getElementById('replay-icon-play');
    var iconePause = document.getElementById('replay-icon-pause');
    if (iconePlay) iconePlay.style.display = tocando ? 'none' : '';
    if (iconePause) iconePause.style.display = tocando ? '' : 'none';
  }

  // =========================================================================
  // Barra de controle — wiring ÚNICO (idempotente), sempre despacha pro
  // estado CORRENTE (window.SQ_CHART_REPLAY.estado), nunca captura um
  // closure de uma abertura de Drawer anterior — essencial porque os
  // elementos da barra são estáticos (declarados 1x no layout) mas o
  // `estado` é recriado a cada renderizar().
  // =========================================================================

  // Wiring dos listeners é feito 1x só (guard `dataset.wired` — os
  // elementos são estáticos, nunca recriados pelo Dash). Cada chamada
  // subsequente (novo trade/dia aberto) só reajusta min/max/value do
  // slider e o rótulo de velocidade pro tamanho da série nova — o `estado`
  // em si é sempre lido em tempo de clique via `window.SQ_CHART_REPLAY.estado`,
  // nunca capturado por closure, então o wiring único continua válido
  // depois de qualquer reabertura do Drawer.
  function _wireControlesUmaVez() {
    var barra = document.getElementById('replay-barra-controle');
    if (!barra || barra.dataset.wired) return;
    barra.dataset.wired = '1';

    function atual() { return window.SQ_CHART_REPLAY.estado; }
    function wire(id, handler) {
      var el = document.getElementById(id);
      if (el) el.addEventListener('click', handler);
    }

    wire('replay-btn-inicio', function () { var e = atual(); if (e) e.jumpToStart(); });
    wire('replay-btn-step-back', function () { var e = atual(); if (e) e.stepBack(); });
    wire('replay-btn-play', function () {
      var e = atual(); if (!e) return;
      if (e.tocando) e.pause(); else e.play();
    });
    wire('replay-btn-step-fwd', function () { var e = atual(); if (e) e.stepForward(); });
    wire('replay-btn-fim', function () { var e = atual(); if (e) e.jumpToEnd(); });

    var selectSpeed = document.getElementById('replay-select-speed');
    if (selectSpeed) {
      selectSpeed.addEventListener('change', function (ev) {
        var e = atual(); if (e) e.setSpeed(Number(ev.target.value));
      });
    }

    var slider = document.getElementById('replay-slider-scrub');
    if (slider) {
      slider.addEventListener('input', function (ev) {
        var e = atual(); if (e) e.seekPercentual(Number(ev.target.value));
      });
    }
  }

  function _configurarControles(estado) {
    _wireControlesUmaVez();
    var slider = document.getElementById('replay-slider-scrub');
    if (slider) {
      slider.min = '0';
      slider.max = String(Math.max(0, estado.ticks.length - 1));
      slider.value = '0';
    }
    var selectSpeed = document.getElementById('replay-select-speed');
    if (selectSpeed) selectSpeed.value = '1';
    _atualizarBotaoPlay(false);
  }
})();
