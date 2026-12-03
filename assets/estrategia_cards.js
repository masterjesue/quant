// Clique nos cards do grid de Estratégias abre o Drawer de edição, e a
// paginação do grid troca de página — 100% client-side (2026-08-29, bug
// real: "a página fica alternando entre Estratégias e o Diário" ao
// paginar). Causa raiz REAL encontrada por eliminação ao vivo (lendo a
// resposta de rede via `fetch` monkey-patchado, não só teoria): não era
// sobre ids em padrão (2ª tentativa já tinha tirado TODOS eles e o bug
// persistiu) — o Output do grid (`diario-tabela-estrategias.children`)
// era um DESCENDENTE do Output da sub-aba inteira
// (`diario-sub-aba-conteudo.children`, de `montar_sub_aba_diario`), e
// aplicar uma resposta de callback num Output aninhado dentro de outro
// corrompia a árvore do cliente ("React error #31: object with keys
// {props, type, namespace}"), derrubando a página inteira de volta pro
// layout estático (por isso "vira Histórico" — é literalmente isso).
// Única correção real: a paginação não dispara MAIS NENHUM callback do
// Dash — todas as páginas já nascem no DOM (`.diario-estrategia-pagina-
// bloco`, uma por página, escondidas via `display:none` menos a
// primeira) e a troca é só mostrar/esconder + atualizar o rótulo aqui.
document.addEventListener('click', function (e) {
  var card = e.target.closest('.diario-estrategia-card-capa');
  if (card) {
    var id = card.getAttribute('data-estrategia-id');
    if (id) dash_clientside.set_props('store-diario-estrategia-editando', { data: { id: parseInt(id, 10) } });
    return;
  }
  var pagBotao = e.target.closest('.diario-estrategia-pag-botao');
  if (!pagBotao) return;
  var nav = pagBotao.closest('.diario-estrategia-pag-nav');
  if (!nav) return;
  var total = parseInt(nav.getAttribute('data-total-paginas'), 10) || 1;
  var totalItens = nav.getAttribute('data-total-itens') || '0';
  var atual = parseInt(nav.getAttribute('data-pagina-atual'), 10) || 0;
  var direcao = parseInt(pagBotao.getAttribute('data-direcao'), 10) || 0;
  var novaPagina = Math.max(0, Math.min(total - 1, atual + direcao));
  if (novaPagina === atual) return;
  nav.setAttribute('data-pagina-atual', String(novaPagina));

  var wrapper = nav.parentElement;
  if (wrapper) {
    var blocos = wrapper.querySelectorAll('.diario-estrategia-pagina-bloco');
    blocos.forEach(function (bloco) {
      var p = parseInt(bloco.getAttribute('data-pagina'), 10);
      bloco.style.display = (p === novaPagina) ? 'grid' : 'none';
    });
  }

  var label = nav.querySelector('.diario-estrategia-pag-label');
  if (label) label.textContent = 'Página ' + (novaPagina + 1) + ' de ' + total + ' (' + totalItens + ' estratégias)';

  var anterior = nav.querySelector('[data-direcao="-1"]');
  var proxima = nav.querySelector('[data-direcao="1"]');
  if (anterior) {
    anterior.style.opacity = novaPagina > 0 ? '' : '0.35';
    anterior.style.pointerEvents = novaPagina > 0 ? '' : 'none';
  }
  if (proxima) {
    proxima.style.opacity = novaPagina < total - 1 ? '' : '0.35';
    proxima.style.pointerEvents = novaPagina < total - 1 ? '' : 'none';
  }
});
