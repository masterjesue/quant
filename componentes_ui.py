"""
Kit de componentes visuais compartilhado entre `dashboard.py` e
`diario_app_classico.py` (Fase 3 do upgrade de UX/Design, 2026-08-26).

Por que um módulo novo em vez de duplicar helper nos 2 arquivos, que é o
padrão histórico deste projeto: aqui os componentes NÃO dependem de estado
do app (não leem `dt.*`, não montam callback, não têm id). São funções puras
de apresentação — exatamente o tipo de coisa que sofre quando existe em duas
cópias, porque a divergência é silenciosa e só aparece quando alguém compara
as duas telas lado a lado. Onde o helper precisa de dado ou de id, ele
continua morando no arquivo do app.

Os quatro padrões abaixo vieram do levantamento da KTrader — não são cópia
visual dela, são resoluções pros mesmos problemas que o Super Quant tinha:

  estado_vazio()      -> as 24 mensagens "linha cinza de 12px" sem ícone,
                         sem orientação e sem ação
  cabecalho_card()    -> cards que só tinham um título solto, sem hierarquia
                         nem lugar canônico pra status
  subtiles()          -> métricas secundárias soltas dentro do card, sem
                         agrupamento nem cor semântica
  barra_comparativa() -> "está melhor ou pior que antes?", que hoje só
                         Saldo e Fator de Lucro respondem
"""
import itertools

from dash import html
import dash_mantine_components as dmc
from dash_iconify import DashIconify

import design_tokens as dtok

C = dtok.C
FONTS = dtok.FONTS
_T = dtok.ESCALA_TIPO
_E = dtok.ESCALA_ESPACO
_R = dtok.ESCALA_RAIO

# Tom semântico -> (cor do texto/borda, opacidade do fundo tintado).
# `neutro` é o único sem cor própria: usa cinza do tema.
_TONS = {
    'positivo': (C['green'], 0.12),
    'negativo': (C['red'], 0.12),
    'atencao': (C['yellow'], 0.14),
    'destaque': (C['gold'], 0.12),
    'info': (C['blue'], 0.12),
    'neutro': (C['text2'], 0.06),
}


def _tinta(tom: str, opacidade: float | None = None) -> str:
    """Fundo tintado a partir de um token de cor. Usa `color-mix`, e não um
    rgba pré-calculado, justamente porque a cor de origem é `var(--x)`: o
    tingimento acompanha a troca de tema sozinho, sem o Python saber qual
    tema está ativo."""
    cor, padrao = _TONS.get(tom, _TONS['neutro'])
    pct = round((opacidade if opacidade is not None else padrao) * 100)
    return f'color-mix(in srgb, {cor} {pct}%, transparent)'


def icone(nome: str, tamanho: int = 14, cor: str | None = None, **kwargs):
    """Único primitivo de ícone do sistema (Tabler, via dash-iconify).

    Regra permanente do projeto: nada de emoji na UI — só ícones. A KTrader
    usa emoji como linguagem (os sentimentos são emoji lá); aqui é o
    contrário, de propósito."""
    return DashIconify(icon=nome, width=tamanho,
                       style={'color': cor} if cor else None, **kwargs)


# ---------------------------------------------------------------------------
# 3.2 — Estado vazio de primeira classe
# ---------------------------------------------------------------------------

def estado_vazio(icone_tabler: str, titulo: str, dica: str | None = None,
                 acao=None, compacto: bool = False) -> html.Div:
    """Substitui a linha cinza de 12px que servia de "sem dados" em ~24
    lugares do sistema.

    O padrão que a KTrader acerta e que o Super Quant não tinha: um estado
    vazio precisa responder três perguntas, não uma. O que é isto (ícone +
    título), por que está vazio, e o que fazer a respeito (`dica`). Exemplo
    real dela: "Índice de consistência não configurado. / Defina o índice em
    Carteiras > Minhas Carteiras."

    `dica` é onde mora o valor de verdade — resista a escrever "nenhum dado
    encontrado" e pare por aí. Diga ONDE cadastrar, ou o que precisa
    acontecer pro card se preencher.

    `compacto=True` pra quando o card é pequeno (mini-card de coluna); tira
    o ícone grande e reduz o respiro.
    """
    filhos = []
    if not compacto:
        filhos.append(html.Div(
            icone(icone_tabler, 28, C['text2']),
            style={'opacity': '0.45', 'marginBottom': _E['sm']},
        ))
    filhos.append(dmc.Text(titulo, size='sm', fw=600, c='dimmed', ta='center'))
    if dica:
        filhos.append(dmc.Text(dica, size='xs', c='dimmed', ta='center',
                               style={'maxWidth': '380px', 'marginTop': _E['xs'],
                                      'lineHeight': '1.5', 'opacity': '0.8'}))
    if acao is not None:
        filhos.append(html.Div(acao, style={'marginTop': _E['md']}))

    return html.Div(filhos, style={
        'display': 'flex', 'flexDirection': 'column', 'alignItems': 'center',
        'justifyContent': 'center', 'textAlign': 'center',
        'padding': f"{_E['md']} {_E['sm']}" if compacto else f"{_E['xl']} {_E['md']}",
        'minHeight': '0' if compacto else '150px',
    })


# ---------------------------------------------------------------------------
# 3.1 — Anatomia de cabeçalho de card
# ---------------------------------------------------------------------------

def cabecalho_card(titulo: str, icone_tabler: str | None = None,
                   tom: str = 'neutro', ajuda: str | None = None,
                   badge=None) -> html.Div:
    """Cabeçalho canônico: [ícone tintado] Título [ⓘ] ......... [badge].

    Hoje `_bloco_tradezella`/`_bloco_diario` rendem só um `dmc.Text` solto
    como título — não há hierarquia visual nem um lugar previsível pra
    status. O efeito colateral é que cada card resolveu isso à sua maneira,
    ou não resolveu.

    `ajuda` vira o `title` nativo do navegador num ícone de interrogação.
    Deliberadamente não é um `dmc.Tooltip`: dentro do iframe do Diário
    qualquer coisa com `position:fixed` renderiza fora da tela (o iframe
    cresce pra caber todo o conteúdo e nunca rola), e tooltip do Mantine é
    fixed. O `title` nativo é imune a isso e funciona nos dois apps.

    `badge` aceita qualquer componente — normalmente um `dmc.Badge` de
    status ("Excelente", "Informativo", "Continue operando").
    """
    esquerda = []
    if icone_tabler:
        cor, _ = _TONS.get(tom, _TONS['neutro'])
        esquerda.append(html.Div(
            icone(icone_tabler, 15, cor),
            style={
                'background': _tinta(tom), 'borderRadius': _R['md'],
                'width': '28px', 'height': '28px', 'display': 'flex',
                'alignItems': 'center', 'justifyContent': 'center',
                'flexShrink': '0',
            },
        ))
    esquerda.append(dmc.Text(titulo, size='sm', fw=600))
    if ajuda:
        esquerda.append(html.Span(
            icone('tabler:help-circle', 13, C['text2']),
            title=ajuda, className='tz-ajuda',
            style={'opacity': '0.6', 'display': 'inline-flex'},
        ))

    return html.Div([
        html.Div(esquerda, style={'display': 'flex', 'alignItems': 'center',
                                  'gap': _E['sm'], 'minWidth': '0'}),
        html.Div(badge if badge is not None else None,
                 style={'marginLeft': 'auto', 'flexShrink': '0'}),
    ], style={'display': 'flex', 'alignItems': 'center', 'gap': _E['sm'],
              'marginBottom': _E['md'], 'width': '100%'})


def badge_status(texto: str, tom: str = 'neutro') -> html.Span:
    """Pílula de status pro canto direito do `cabecalho_card`. Mesmo papel
    do "Excelente"/"Informativo" da KTrader: um veredito de uma palavra que
    poupa o usuário de interpretar o número sozinho."""
    cor, _ = _TONS.get(tom, _TONS['neutro'])
    return html.Span(texto, style={
        'background': _tinta(tom), 'color': cor,
        'fontSize': _T['xs'], 'fontWeight': '600',
        'padding': f"2px {_E['sm']}", 'borderRadius': '1000px',
        'whiteSpace': 'nowrap',
    })


# ---------------------------------------------------------------------------
# 3.4 — Sub-tiles tintados
# ---------------------------------------------------------------------------

def subtile(rotulo: str, valor: str, tom: str = 'neutro',
            legenda: str | None = None) -> html.Div:
    """Uma caixinha aninhada dentro do card: rótulo pequeno em cima, valor
    grande no meio, legenda opcional embaixo — com o fundo tintado pelo tom
    semântico.

    É o padrão que a KTrader usa pra Ops Win / Ops Loss / Relação G/P: em
    vez de três números soltos na mesma linha, três blocos com peso visual
    próprio, onde a cor já diz se é bom ou ruim antes da leitura."""
    cor, _ = _TONS.get(tom, _TONS['neutro'])
    filhos = [
        dmc.Text(rotulo, size='xs', c='dimmed'),
        html.Div(valor, style={'fontSize': _T['xl'], 'fontWeight': '700',
                               'color': cor, 'fontFamily': FONTS['display'],
                               'lineHeight': '1.25', 'marginTop': '2px'}),
    ]
    if legenda:
        filhos.append(dmc.Text(legenda, size='xs', c='dimmed',
                               style={'marginTop': '2px'}))
    return html.Div(filhos, style={
        'background': _tinta(tom), 'border': f'1px solid {_tinta(tom, 0.22)}',
        'borderRadius': _R['md'], 'padding': f"{_E['md']} {_E['md']}",
        'flex': '1', 'minWidth': '110px',
    })


def subtiles(itens: list) -> html.Div:
    """Linha de `subtile`. `itens` é uma lista de dicts com as chaves de
    `subtile` (rotulo/valor/tom/legenda)."""
    return html.Div([subtile(**item) for item in itens],
                    style={'display': 'flex', 'gap': _E['sm'],
                           'flexWrap': 'wrap', 'width': '100%'})


# ---------------------------------------------------------------------------
# 3.3 — Comparação com o período anterior
# ---------------------------------------------------------------------------

def barra_comparativa(rotulo: str, atual: float, anterior: float,
                      formatar=None, maior_e_melhor: bool = True) -> html.Div:
    """Barra "vs período anterior", com Anterior/Atual nas pontas.

    Responde a pergunta que o dashboard hoje só responde pra Saldo Líquido e
    Fator de Lucro: o número está melhor ou pior do que estava? Sem isso,
    uma taxa de acerto de 54%% não diz nada sozinha — pode ser a melhor marca
    do ano ou uma queda feia.

    `maior_e_melhor=False` inverte a leitura de cor, pra métricas onde subir
    é ruim (drawdown, nº de erros, saídas antecipadas).
    """
    fmt = formatar or (lambda v: f'{v:,.2f}')
    delta = (atual or 0) - (anterior or 0)
    melhorou = (delta >= 0) if maior_e_melhor else (delta <= 0)
    tom = 'positivo' if melhorou else 'negativo'
    cor, _ = _TONS.get(tom, _TONS['neutro'])

    # Proporção da barra: quanto do "melhor dos dois" o atual representa.
    # Escala pelo maior valor absoluto pra funcionar com negativos também.
    escala = max(abs(atual or 0), abs(anterior or 0)) or 1
    pct = max(0.0, min(1.0, abs(atual or 0) / escala))

    return html.Div([
        html.Div([
            dmc.Text(rotulo, size='xs', c='dimmed'),
            html.Span(('+' if delta >= 0 else '') + fmt(delta),
                      style={'marginLeft': 'auto', 'fontSize': _T['xs'],
                             'fontWeight': '600', 'color': cor}),
        ], style={'display': 'flex', 'alignItems': 'baseline', 'gap': _E['sm']}),
        html.Div(
            html.Div(style={'width': f'{pct * 100:.1f}%', 'height': '100%',
                            'background': cor, 'borderRadius': '1000px',
                            'transition': 'width 240ms ease'}),
            style={'height': '6px', 'background': _tinta('neutro', 0.14),
                   'borderRadius': '1000px', 'overflow': 'hidden',
                   'margin': f"{_E['xs']} 0 2px 0"},
        ),
        html.Div([
            dmc.Text(f'Anterior: {fmt(anterior or 0)}', size='xs', c='dimmed'),
            html.Span(f'Atual: {fmt(atual or 0)}',
                      style={'marginLeft': 'auto', 'fontSize': _T['xs'],
                             'color': C['text2']}),
        ], style={'display': 'flex', 'gap': _E['sm']}),
    ], style={'width': '100%'})


# ---------------------------------------------------------------------------
# 4.2 — Estado de carregamento sem piscada
# ---------------------------------------------------------------------------

# Props padrão de `dcc.Loading`, aplicadas aos 15 usos dos 2 apps
# (Fase 4.2, 2026-08-26). Nenhum deles usava nada disto, e o efeito era
# duplo e contraditório:
#
#   - a mediana de callback deste sistema é 7 ms, então o spinner PISCAVA
#     em quase toda interação — ruído puro, e a impressão de instabilidade;
#   - quando a callback era mesmo lenta, o `dcc.Loading` APAGAVA o conteúdo
#     antigo e deixava um buraco branco, que foi exatamente a queixa que
#     originou os spinners de marca em 2026-08-15 ("parecia travado").
#
# `delay_show` resolve o 1º caso (nada aparece antes de 400 ms). O
# `overlay_style` resolve o 2º: em vez de sumir, o conteúdo anterior fica
# visível e esmaecido — o usuário continua lendo o número velho enquanto o
# novo chega, que é o comportamento certo pra um painel de operação.
PROPS_CARREGAMENTO = {
    'delay_show': 400,
    'delay_hide': 200,
    'overlay_style': {'visibility': 'visible', 'opacity': 0.35,
                      'transition': 'opacity 150ms ease'},
}


# ---------------------------------------------------------------------------
# 4.1 — Toasts
# ---------------------------------------------------------------------------

ID_TOASTS = 'sq-toasts'

_ICONE_TOM = {
    'positivo': 'tabler:check',
    'negativo': 'tabler:alert-circle',
    'atencao': 'tabler:alert-triangle',
    'info': 'tabler:info-circle',
    'destaque': 'tabler:sparkles',
    'neutro': 'tabler:info-circle',
}

# Tom semântico -> cor nomeada do tema Mantine (registradas em
# design_tokens.tema_mantine). Não dá pra passar `var(--x)` aqui: o
# `color` do Notification vira `theme.colors[...]` do lado do React.
_COR_MANTINE = {
    'positivo': 'sqverde',
    'negativo': 'sqvermelho',
    'atencao': 'yellow',
    'info': 'sqazul',
    'destaque': 'gold',
    'neutro': 'gray',
}


def container_toasts():
    """O container de notificações. Um por app, no layout.

    ATENÇÃO no Diário: o Mantine posiciona isto com `position: fixed`, que
    é justamente o que NÃO funciona dentro do iframe (o iframe cresce pra
    caber todo o conteúdo e nunca rola, então `fixed` resolve contra a
    altura TOTAL — o toast renderizaria a milhares de pixels da tela).
    A correção reaproveita o mecanismo `--sq-vp-topo`/`--sq-vp-altura` que
    já conserta Drawer e Modal em assets/style.css — ver a regra
    `.diario-embutido .mantine-Notifications` lá.

    `zIndex` acima do Modal (que já usa 1000 pra vencer os Drawers em 200):
    um aviso de "salvo"/"falhou" precisa aparecer mesmo com um drawer
    aberto por cima, que é exatamente quando o auto-save roda.

    SEM `position=`: a posição é ancorada por CSS em assets/style.css
    (`.mantine-Notifications-root`). Duas razões — uma boa, uma histórica.

    A boa: o Diário já PRECISA sobrescrever esse mesmo seletor por CSS (o
    `position:fixed` do Mantine é inútil dentro do iframe, ver a regra
    `.diario-embutido` lá). Ter a posição num lugar só, em CSS, evita duas
    fontes de verdade brigando.

    A histórica, registrada pra ninguém repetir a investigação: eu cheguei a
    concluir que `position='bottom-right'` estava quebrado, porque o toast
    aparecia parado a 400px FORA da tela em 4 amostras seguidas ao longo de
    3,6 s. Estava errado — o navegador de teste roda com o painel oculto e
    NÃO compõe frames, então `requestAnimationFrame` nunca dispara e a
    transição de entrada do Mantine fica congelada no ponto inicial (que é
    exatamente a largura do container à direita). Não é bug do Mantine e
    provavelmente nunca foi visível pro usuário.

    Consequência prática pra quem for mexer aqui: **posicionamento e
    animação de toast não são verificáveis neste ambiente de teste** — só
    com um navegador visível de verdade."""
    return dmc.NotificationContainer(
        id=ID_TOASTS, autoClose=4000, limit=3, zIndex=2000,
    )


_SEQ_TOAST = itertools.count(1)


def toast(mensagem: str, tom: str = 'positivo', titulo: str | None = None,
          duracao: int | None = None) -> dict:
    """Um dict de notificação pro `sendNotifications` do container.

    O id é um CONTADOR, não um hash do conteúdo (como era até 2026-08-29).
    O hash parecia mais limpo, mas fazia a coisa errada exatamente no caso
    que mais importa: dois saves seguidos do mesmo campo produzem a mesma
    mensagem, logo o mesmo id — e o Mantine trata id repetido como
    ATUALIZAÇÃO de uma notificação existente, não como uma nova. Resultado:
    o 2º "Salvo" dentro da janela de 4 s não aparecia. Com o auto-save da
    Fase 4.6 disparando por campo, isso viraria silêncio justo onde o
    usuário precisa da confirmação. `limit=3` no container já impede a
    pilha de crescer sem fim."""
    return {
        'id': f'toast-{next(_SEQ_TOAST)}',
        'action': 'show',
        'title': titulo,
        'message': mensagem,
        'color': _COR_MANTINE.get(tom, 'gray'),
        'icon': icone(_ICONE_TOM.get(tom, 'tabler:info-circle'), 16),
        'autoClose': duracao if duracao is not None else 4000,
        'withBorder': True,
        'radius': 'md',
    }


def notificar(mensagem: str, tom: str = 'positivo', titulo: str | None = None,
              duracao: int | None = None) -> None:
    """Dispara um toast de DENTRO de qualquer callback, sem que ela precise
    declarar um `Output` novo.

    Esse detalhe é o que torna isto seguro de espalhar pelo sistema: um
    `Output` a mais significa mais uma chance de referenciar um id que não
    está montado — e nesse caso o Dash derruba a callback INTEIRA, em
    silêncio, que é a causa nº1 de bug documentada no CLAUDE.md. `set_props`
    é efeito colateral puro: não muda assinatura, não entra na auditoria de
    acoplamento, e se o container não existir não quebra nada.

    Falha fechada de propósito: notificação é feedback, nunca pode derrubar
    a operação que ela estava anunciando."""
    try:
        from dash import set_props
        set_props(ID_TOASTS, {'sendNotifications': [toast(mensagem, tom, titulo, duracao)]})
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Hierarquia de KPI (2026-08-27) — a reforma visual de verdade
# ---------------------------------------------------------------------------

def valor_heroi(texto, tom: str = 'neutro', animar: bool = False):
    """O número principal de um card de KPI.

    Antes estes valores eram `dmc.Text(size='xl')` — 20px, mesmo peso
    tipográfico de um subtítulo qualquer. Num painel onde tudo já era
    pequeno, o número que importa não se distinguia do rótulo que o
    descreve, e o resultado era a tela "chapada" que o Jesué viu.

    Agora: 32px na fonte de display, `tabular-nums` (dígito de largura fixa,
    pra o número não dançar quando muda) e cor semântica. É a diferença
    entre ler o saldo de relance e ter que procurá-lo."""
    cor, _ = _TONS.get(tom, _TONS['neutro'])
    return html.Div(texto, className='tz-numero-animado' if animar else None, style={
        'fontSize': _T['3xl'], 'fontWeight': '700', 'fontFamily': FONTS['display'],
        'color': cor if tom != 'neutro' else C['text'],
        'lineHeight': '1.1', 'letterSpacing': '-0.02em',
        'fontVariantNumeric': 'tabular-nums',
    })


def rotulo_kpi(texto: str):
    """Sobrancelha do card: maiúsculas, pequena, espaçada. Serve pra tirar
    peso do rótulo e devolver ao número — sem isso os dois competem."""
    return html.Div(texto, style={
        'fontSize': _T['xs'], 'fontWeight': '600', 'color': C['text2'],
        'textTransform': 'uppercase', 'letterSpacing': '0.07em',
        'marginBottom': '6px', 'whiteSpace': 'nowrap',
    })


def delta(pct: float | None, direcao: str | None, sufixo: str = '') -> html.Div:
    """Variação vs. período anterior, com ícone Tabler em vez dos glifos
    Unicode ▲/▼ que estavam no código.

    Os glifos eram exatamente o que a regra do projeto proíbe ("nada de
    emoji/glifo cru como ícone") e, pior, renderizam em fonte de sistema —
    destoando de todo o resto. Passaram despercebidos na varredura porque
    ▲/▼ estão no bloco Geometric Shapes, fora das faixas de emoji."""
    if pct is None or direcao not in ('up', 'down'):
        return html.Div([icone('tabler:minus', 12, C['text2']),
                          html.Span('sem base de comparação',
                                    style={'fontSize': _T['xs'], 'color': C['text2']})],
                         style={'display': 'flex', 'alignItems': 'center', 'gap': '4px',
                                'marginTop': '6px'})
    subiu = direcao == 'up'
    cor, _ = _TONS['positivo' if subiu else 'negativo']
    return html.Div([
        icone('tabler:caret-up-filled' if subiu else 'tabler:caret-down-filled', 13, cor),
        html.Span(f'{abs(pct):.1f}%{sufixo}',
                  style={'fontSize': _T['xs'], 'fontWeight': '700', 'color': cor}),
    ], style={'display': 'flex', 'alignItems': 'center', 'gap': '3px', 'marginTop': '6px'})


def barra_acento(tom: str) -> dict:
    """Faixa de cor na borda esquerda do card — o recurso que a KTrader usa
    pra dar identidade a cada card sem poluir com mais texto. Devolve um
    dict de estilo pra mesclar no card."""
    cor, _ = _TONS.get(tom, _TONS['neutro'])
    return {'borderLeft': f'3px solid {cor}'}
