/* =============================================================================
   preloader.js — some com o #sq-preloader (markup injetado via app.index_string
   em dashboard.py/diario_app_classico.py) assim que o layout real do Dash
   monta. Duração mínima pra não cortar a animação de entrada; timeout de
   segurança pra NUNCA deixar a tela travada atrás do splash, mesmo se a
   detecção de hidratação falhar por algum motivo -- isto roda numa
   ferramenta de trading ao vivo, um preloader preso seria pior que nenhum.
   ============================================================================= */
(function () {
    var DURACAO_MINIMA_MS = 900;
    var TIMEOUT_SEGURANCA_MS = 8000;
    var inicio = Date.now();
    var escondido = false;

    // Candles em marca d'água atrás da logo -- removidos (2026-08-19,
    // pedido do Jesué: "remova esses candles no fundo como marca d'água").
    // Passaram por 3 formatos (escada subindo -> pivô em N em destaque ->
    // marca d'água) e nenhum convenceu; splash volta a ser só a marca +
    // rótulo, sem elemento extra atrás. CSS órfão (.sq-pre-candles e
    // afins) removido junto em assets/preloader.css.

    function esconder() {
        if (escondido) return;
        escondido = true;
        var el = document.getElementById('sq-preloader');
        if (!el) return;
        el.classList.add('sq-preloader--oculto');
        setTimeout(function () {
            if (el.parentNode) el.parentNode.removeChild(el);
        }, 550);
    }

    function agendarEsconder() {
        var faltam = Math.max(0, DURACAO_MINIMA_MS - (Date.now() - inicio));
        setTimeout(esconder, faltam);
    }

    var alvo = document.getElementById('react-entry-point');
    if (alvo) {
        var observer = new MutationObserver(function () {
            observer.disconnect();
            agendarEsconder();
        });
        observer.observe(alvo, { childList: true, subtree: true });
    }

    window.addEventListener('load', agendarEsconder);
    setTimeout(esconder, TIMEOUT_SEGURANCA_MS);
})();
