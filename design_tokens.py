"""
Fonte ÚNICA de verdade do sistema visual do Super Quant.

Motivo (Fase 2.1 do upgrade de UX/Design/Performance, 2026-08-26): as
mesmas 10 cores semânticas viviam declaradas em TRÊS lugares mantidos em
sincronia na mão —

  1. `C` em dashboard.py/diario_app_classico.py  (strings 'var(--x)')
  2. `PALETA_GAUGE` nos mesmos arquivos           (hex literal por tema, p/ Plotly)
  3. o bloco `:root` de assets/style.css          (o CSS de verdade)

...e ainda faltavam dois consumidores que nunca foram atendidos: o tema do
Mantine (que rodava 100% no default de fábrica — azul #228be6 ao lado do
nosso ouro) e o AG Grid (que rodava no tema Quartz claro, com IBM Plex Sans
e acento #2196f3, em ambos os temas).

Agora este módulo é a origem; todo o resto é derivado:

  TOKENS          -> hex literal por tema (o que o Plotly precisa)
  C               -> {'gold': 'var(--gold)', ...} (o que os estilos inline usam)
  PALETA_GAUGE    -> alias de TOKENS, mantido pelo nome antigo (0 call-sites mudam)
  css_tokens()    -> o bloco <style> com :root / :root[data-theme=dark] + --ag-*
  tema_mantine()  -> o dict `theme=` do MantineProvider
  registrar_template_plotly() -> template 'superquant_light'/'superquant_dark'

Nada aqui lê disco nem depende de Dash — de propósito, pra poder ser
importado por qualquer processo (dashboard, diário, scripts de teste) sem
efeito colateral.
"""

# =============================================================================
# CORES
# =============================================================================
# Os valores abaixo são EXATAMENTE os que estavam em assets/style.css até
# 2026-08-26 — esta fase unifica a origem, não repinta o sistema. Qualquer
# mudança de paleta é decisão à parte, feita aqui e em nenhum outro lugar.
#
# Histórico que NÃO pode se perder (custou um retrabalho real): a 1ª versão
# da paleta clara calculava contraste de TEXTO (WCAG) mas não contraste
# ESTRUTURAL — bg-vs-panel era só 255->243, e o feedback do Jesué foi
# "perdeu os blocos, as bordas e todo o desenho do layout". Em fundo claro,
# contraste de painel se apoia em sombra + borda, não só em delta de
# luminosidade; daí `--shadow-card` existir no claro e ser `none` no escuro.
TOKENS = {
    'light': {
        'bg': '#E4E7F0', 'panel': '#FFFFFF', 'border': '#C7CCDC',
        'gold': '#A87C2E', 'green': '#128A55', 'red': '#B33A3A',
        'text': '#14141C', 'text2': '#5B5B78', 'blue': '#3573B5', 'yellow': '#8A6508',
        'text-disabled': '#9A9AB2', 'stroke-strong': '#AEB4C9',
        'bolha-neutra': '#EEF0F6', 'bolha-atencao': '#FBF3DE', 'bolha-erro': '#FBEAEA',
        'mme21': '#0F6E82',
        'shadow-card': '0 1px 2px rgba(23, 28, 55, 0.06), 0 6px 16px rgba(23, 28, 55, 0.08)',
        # Elevacao de hover (Fase 3.5). No claro a sombra aprofunda; no escuro
        # ela nao existe (ver 'shadow-card': none) e quem sinaliza o hover e a
        # borda, via --stroke-strong em tradezella_ux.css.
        'shadow-card-hover': '0 2px 4px rgba(23, 28, 55, 0.08), 0 10px 24px rgba(23, 28, 55, 0.12)',
    },
    'dark': {
        'bg': '#0A0A0F', 'panel': '#12121A', 'border': '#1C1C28',
        'gold': '#C8A96E', 'green': '#2ECC8A', 'red': '#E05C5C',
        'text': '#E8E8F0', 'text2': '#8888AA', 'blue': '#4A90D9', 'yellow': '#F0C040',
        'text-disabled': '#55556A', 'stroke-strong': '#2A2A3A',
        'bolha-neutra': '#1A1A28', 'bolha-atencao': '#1A1A14', 'bolha-erro': '#1A1414',
        'mme21': '#1B4F5C',
        'shadow-card': 'none',
        'shadow-card-hover': 'none',
    },
}

# As 10 chaves "de negócio" que o dicionário `C` sempre expôs. `text-disabled`/
# `stroke-strong`/`bolha-*`/`mme21` existem no CSS mas nunca fizeram parte de
# `C` — mantido assim pra não mudar o contrato de ~435 call-sites.
_CHAVES_C = ('bg', 'panel', 'border', 'gold', 'green', 'red', 'text', 'text2', 'blue', 'yellow')

C = {chave: f'var(--{chave})' for chave in _CHAVES_C}

# Nome antigo, preservado: `PALETA_GAUGE` é lido em 15 lugares p/ Plotly
# (que não resolve `var()`). É o MESMO objeto que TOKENS agora.
PALETA_GAUGE = TOKENS


# =============================================================================
# TIPOGRAFIA
# =============================================================================
FONTS = {
    'display': 'Space Grotesk, system-ui, sans-serif',
    'mono': 'JetBrains Mono, ui-monospace, monospace',
    'body': 'Inter, system-ui, sans-serif',
}

# Escala de tipo (Fase 2.3). Substitui os 13 tamanhos ad-hoc medidos ao vivo
# (9/10/11/12/13/14/15/16/18/20/22/26/32 px), onde havia quatro degraus de 1px
# seguidos na faixa 9-14 fazendo trabalho semântico — diferença que ninguém
# enxerga, mas que impede qualquer consistência.
#
# APLICADA em 2026-08-26 sobre as 225 declarações `fontSize` inline dos 2
# apps (133 alteradas). Histórico que vale registrar: esta escala foi
# DEFINIDA na Fase 2.3 e a aplicação ficou adiada "pra ser oportunista" —
# até o Jesué olhar a tela e dizer "não vi nenhuma melhoria de UI". Ele
# estava certo: era o item mais visível do plano inteiro, e era o que estava
# na gaveta.
#
# O que mudou de fato: 9px e 10px (51 declarações) subiram pro piso de 11px
# — pequenos demais pra corpo de dashboard em qualquer largura de tela —, e
# 13px virou 14px, que era o tamanho mais usado em valor de card. Resultado
# medido: dashboard.py caiu de 12 tamanhos distintos pra 8; o Diário, de 10
# pra 6.
#
# `tema_mantine()` continua NÃO mexendo em `fontSizes`, e isso é deliberado:
# os defaults do Mantine (xs=12, sm=14, md=16) já são MAIORES que esta
# escala, então sobrescrever encolheria texto em ~120 componentes — o oposto
# do problema. Esta escala serve os estilos inline; o Mantine serve os
# componentes dele.
ESCALA_TIPO = {
    'xs': '11px',    # PISO — rótulo de campo, caption, legenda de eixo
    'sm': '12px',    # texto secundário
    'md': '14px',    # CORPO — subiu de 13px, é a leitura padrão
    'lg': '16px',    # valor de card
    'xl': '20px',    # valor de destaque
    '2xl': '26px',   # número herói
    '3xl': '32px',   # maior número da tela
}

# =============================================================================
# ESPAÇO E RAIO
# =============================================================================
# Grade de 4px. Hoje existem 40 strings distintas de padding e 10 de gap, com
# 2/3/5/6/10/14 no meio — ou seja, nenhuma grade.
ESCALA_ESPACO = {
    '2xs': '2px', 'xs': '4px', 'sm': '8px', 'md': '12px',
    'lg': '16px', 'xl': '24px', '2xl': '32px',
}

# Três degraus, unificando os 10+ raios medidos ao vivo. `lg` = 14px é
# deliberadamente o valor que `TZ_RAIO_CARD` já usava, e `md` = 8px o de
# `TZ_RAIO_CELULA` — assim o Mantine (que hoje resolve radius='lg' como 16px
# de fábrica) passa a concordar com os cards pintados à mão, com um degrau de
# 2px que ninguém percebe.
ESCALA_RAIO = {
    'xs': '4px', 'sm': '6px', 'md': '8px', 'lg': '14px', 'xl': '20px',
}


# =============================================================================
# DERIVAÇÕES
# =============================================================================

def _hex_para_rgb(cor: str):
    cor = cor.lstrip('#')
    return tuple(int(cor[i:i + 2], 16) for i in (0, 2, 4))


def _rgb_para_hex(rgb) -> str:
    return '#' + ''.join(f'{max(0, min(255, round(c))):02X}' for c in rgb)


def _misturar(cor_a: str, cor_b: str, peso: float) -> str:
    """Interpola linearmente em sRGB. Suficiente pra gerar rampa de UI — não
    é OKLCH, e não precisa ser: as rampas abaixo só alimentam estados de
    hover/light do Mantine, nunca a cor semântica em si (essa vem literal de
    TOKENS)."""
    a, b = _hex_para_rgb(cor_a), _hex_para_rgb(cor_b)
    return _rgb_para_hex(x + (y - x) * peso for x, y in zip(a, b))


def _rampa_mantine(base: str) -> list:
    """Os 10 tons que o Mantine exige por cor nomeada, com a cor real do
    Super Quant no índice 6 — que é o `primaryShade` padrão do Mantine no
    tema claro. Ou seja: `color='gold'` sem shade entrega exatamente o nosso
    ouro, não uma aproximação.

    0-5 clareiam em direção ao branco, 7-9 escurecem em direção ao preto."""
    claros = [_misturar(base, '#FFFFFF', p) for p in (0.92, 0.82, 0.68, 0.50, 0.32, 0.16)]
    escuros = [_misturar(base, '#000000', p) for p in (0.15, 0.30, 0.45)]
    return claros + [base.upper()] + escuros


_AG_GRID_CSS = """:root {
  --ag-background-color: var(--panel);
  --ag-foreground-color: var(--text);
  --ag-border-color: var(--border);
  --ag-header-background-color: var(--bg);
  --ag-header-foreground-color: var(--text2);
  --ag-odd-row-background-color: transparent;
  --ag-row-hover-color: color-mix(in srgb, var(--gold) 10%%, transparent);
  --ag-selected-row-background-color: color-mix(in srgb, var(--gold) 18%%, transparent);
  --ag-accent-color: var(--gold);
  --ag-font-family: %(fonte)s;
  --ag-font-size: %(tamanho)s;
  --ag-border-radius: %(raio)s;
  --ag-wrapper-border-radius: %(raio)s;
}"""


def css_tokens() -> str:
    """Bloco de CSS com todos os tokens, pra injetar no <head> do
    `index_string` dos 2 apps.

    Vai no <head> (e não em assets/style.css) por 3 motivos: chega antes de
    qualquer folha de estilo, então não existe um frame com a cor errada;
    não depende da ordem alfabética com que o Dash serve o assets/; e deixa
    explícito que quem manda é o Python — o bloco `:root` foi REMOVIDO de
    style.css pra não haver duas declarações brigando.

    O bloco do AG Grid (Fase 2.5) resolve um achado desta investigação: o
    `className='ag-theme-alpine'` que passamos nos 3 grids é INERTE — o AG
    Grid 33+ roda a Theming API e ignora as classes de tema legadas.
    Verificado ao vivo injetando estas variáveis na página real: o grid
    repintou e trocou de fonte na hora. Como todas apontam pra `var(--x)`,
    UM bloco só serve os DOIS temas — não precisa duplicar por tema."""
    def bloco(seletor: str, tema: str) -> str:
        linhas = '\n'.join(f'  --{chave}: {valor};' for chave, valor in TOKENS[tema].items())
        return f'{seletor} {{\n{linhas}\n}}'

    ag = _AG_GRID_CSS % {
        'fonte': FONTS['body'],
        'tamanho': ESCALA_TIPO['sm'],
        'raio': ESCALA_RAIO['md'],
    }
    return '\n'.join([
        '/* GERADO por design_tokens.css_tokens() — nao editar aqui nem em',
        '   assets/style.css. A origem e design_tokens.py. */',
        bloco(':root', 'light'),
        bloco(':root[data-theme="dark"]', 'dark'),
        ag,
    ])


def tema_mantine() -> dict:
    """O `theme=` do MantineProvider dos 2 apps.

    Até 2026-08-26 os dois eram instanciados SEM `theme=` nenhum — o Mantine
    rodava 100% no default de fábrica. Confirmado ao vivo:
    `--mantine-font-family` resolvia pra `-apple-system, BlinkMacSystemFont,
    Segoe UI...` e `--mantine-primary-color-filled` pra `#228be6`. Ou seja,
    todo dmc.Button/Badge/Progress/Switch renderizava em azul e fonte de
    sistema, ao lado do ouro #A87C2E e da Inter do resto do app.

    O que NÃO está aqui, de propósito:
      - `fontSizes`: ver a nota em ESCALA_TIPO. Aplicar agora encolheria
        texto em ~120 componentes de uma vez, no sentido errado — o problema
        real é que o corpo do texto hoje é PEQUENO demais.
      - `components.defaultProps`: maior surpresa por unidade de ganho; fica
        pra Fase 3, onde dá pra conferir tela a tela."""
    return {
        'fontFamily': FONTS['body'],
        'fontFamilyMonospace': FONTS['mono'],
        'headings': {'fontFamily': FONTS['display']},
        'primaryColor': 'gold',
        'primaryShade': 6,
        'defaultRadius': 'md',
        'radius': dict(ESCALA_RAIO),
        'spacing': {k: v for k, v in ESCALA_ESPACO.items()
                    if k in ('xs', 'sm', 'md', 'lg', 'xl')},
        'colors': {
            'gold': _rampa_mantine(TOKENS['light']['gold']),
            'sqverde': _rampa_mantine(TOKENS['light']['green']),
            'sqvermelho': _rampa_mantine(TOKENS['light']['red']),
            'sqazul': _rampa_mantine(TOKENS['light']['blue']),
        },
    }


def registrar_template_plotly() -> None:
    """Registra 'superquant_light'/'superquant_dark' em `plotly.io.templates`.

    Substitui 7 blocos `update_layout` independentes que discordavam entre si
    em TRÊS convenções de fundo (hex opaco do painel / `rgba(0,0,0,0)` /
    strings `var(--panel)` que o Plotly nem resolve) e usavam `template=` em
    exatamente 1 dos 7. Também conserta a fonte: sem isto todo gráfico
    renderiza na Open Sans (default do Plotly), que era a 2ª família mais
    presente na página inteira — 972 nós — sem ninguém ter escolhido isso.

    Fundo transparente de propósito: deixa o card (`--panel`) aparecer por
    baixo, então o gráfico acompanha o tema sem precisar ser reconstruído.
    Onde um fundo opaco for mesmo necessário, sobrescreva no `update_layout`
    da figura específica.

    Idempotente: pode ser chamado por qualquer processo, quantas vezes for."""
    import plotly.io as pio
    import plotly.graph_objects as go

    for tema, tok in TOKENS.items():
        nome = f'superquant_{tema}'
        if nome in pio.templates:
            continue
        pio.templates[nome] = go.layout.Template(layout=go.Layout(
            paper_bgcolor='rgba(0,0,0,0)',
            plot_bgcolor='rgba(0,0,0,0)',
            font=dict(family=FONTS['body'], color=tok['text2'], size=11),
            title=dict(font=dict(family=FONTS['display'], color=tok['text'], size=13)),
            colorway=[tok['gold'], tok['blue'], tok['green'], tok['red'],
                      tok['yellow'], tok['mme21'], tok['text2']],
            xaxis=dict(gridcolor=tok['border'], zerolinecolor=tok['border'],
                       linecolor=tok['border'], tickfont=dict(color=tok['text2'], size=10)),
            yaxis=dict(gridcolor=tok['border'], zerolinecolor=tok['border'],
                       linecolor=tok['border'], tickfont=dict(color=tok['text2'], size=10)),
            legend=dict(font=dict(color=tok['text2'], size=10)),
            hoverlabel=dict(bgcolor=tok['panel'], bordercolor=tok['border'],
                            font=dict(family=FONTS['body'], color=tok['text'], size=11)),
            margin=dict(l=40, r=16, t=16, b=32),
        ))


def template_plotly(tema: str = 'light') -> str:
    """Nome do template pra passar em `fig.update_layout(template=...)`."""
    registrar_template_plotly()
    return 'superquant_dark' if tema == 'dark' else 'superquant_light'
