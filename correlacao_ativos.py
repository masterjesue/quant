# =============================================================================
# correlacao_ativos.py — DI1FUT × WINFUT × WDOFUT: leitura de direcionamento
# =============================================================================
# 2026-07-15: primeira versão — substitui o botão "WIN × WDO" do hero (puro
# placeholder, nunca calculou nada) por um velocímetro de correlação de
# Pearson WIN×WDO + um painel manual de ativos correlacionados (2 vencimentos
# de DI + DOLFUT + INDFUT).
#
# 2026-07-16 (Jesué, a partir de uso real): simplificado pra só 3 ativos —
# DI1FUT, WINFUT, WDOFUT (ver `config_backtest.SIMBOLO_DI1FUT`) — e a leitura
# de correlação deixou de ser só o Pearson bruto WIN×WDO isolado pra virar a
# verificação real da tese de mercado do Jesué: "o DI segue o WDO e é
# inverso ao WIN; quanto mais próximo dessa configuração, mais
# correlacionados os ativos estão e mais claro é o direcionamento pra
# operar". Ver `calcular_correlacao_di` abaixo — o velocímetro do hero
# mostra esse alinhamento composto agora, não mais o Pearson WIN×WDO
# isolado (esse número sozinho não capturava a tese, que é sobre os 3
# ativos juntos).
# =============================================================================

import pandas as pd

import config_backtest as cfg
import mt5_loader


def _fechamentos_diarios(df: pd.DataFrame) -> pd.Series:
    """Resample de candles M5 pra fechamento diário — mesmo cálculo de
    `indice_medo_ganancia._fechamentos_diarios`, duplicado aqui (1 linha)
    pra não acoplar aos internos privados daquele módulo."""
    return df.set_index('datetime')['close'].resample('D').last().dropna()


def _classificar_alinhamento(valor: float) -> tuple[str, str]:
    """Faixas de leitura do alinhamento DI×WDO×WIN. Diferente de uma
    correlação pura (onde não existe polo "certo" — força e direção, só
    isso), aqui EXISTE uma configuração esperada pela tese do Jesué: DI
    acompanha WDO (correlação positiva) e é inverso ao WIN (correlação
    negativa). Por isso perto de +1 é deliberadamente "melhor" (leitura de
    mercado mais confiável pra operar), não é só uma questão de força —
    perto de -1 significa que os 3 ativos estão se comportando ao
    contrário do esperado (sinal de que o contexto não está claro hoje).
    `cor` é uma chave de `estilo_win98.C`/paleta do dashboard clássico."""
    if valor >= 0.6:
        return 'Direcionamento Claro', 'green'
    if valor >= 0.2:
        return 'Direcionamento Parcial', 'yellow'
    if valor > -0.2:
        return 'Configuração Neutra', 'text2'
    return 'Configuração Invertida', 'red'


def calcular_correlacao_di(df_win: pd.DataFrame | None, df_wdo: pd.DataFrame | None,
                            fechamentos_di: pd.Series | None, janela_dias: int = None) -> dict | None:
    """
    Verifica a tese de mercado do Jesué: DI1FUT deveria correlacionar
    POSITIVO com WDO (juro futuro sobe junto com o dólar, típico de fuga
    pra segurança) e NEGATIVO com WIN (juro alto pressiona bolsa pra
    baixo). `alinhamento = (corr_di_wdo - corr_di_win) / 2` vai de -1
    (configuração invertida: DI cai com WDO e sobe com WIN) a +1
    (configuração clássica perfeita) — é essa métrica composta que o
    velocímetro do hero mostra. Os dois números isolados (`corr_di_wdo`/
    `corr_di_win`) também são retornados, pra nunca virar black box.

    Retorna `None` se não houver histórico suficiente em qualquer uma das
    3 séries — nunca inventa um valor sem base estatística (mesma doutrina
    de `indice_medo_ganancia._zscore_para_0_100`).
    """
    janela_dias = janela_dias or cfg.JANELA_CORRELACAO_DIAS
    if df_win is None or df_win.empty or df_wdo is None or df_wdo.empty:
        return None
    if fechamentos_di is None or len(fechamentos_di) < 2:
        return None

    ret_win = _fechamentos_diarios(df_win).pct_change().dropna()
    ret_wdo = _fechamentos_diarios(df_wdo).pct_change().dropna()
    ret_di = fechamentos_di.pct_change().dropna()

    # Alinha as 3 séries pelas datas em comum — bases independentes (candle
    # M5 local pra WIN/WDO, D1 direto do MT5 pra DI) podem ter dias
    # faltando diferentes entre si.
    conjunto = pd.concat([
        ret_win.rename('win'), ret_wdo.rename('wdo'), ret_di.rename('di'),
    ], axis=1).dropna().tail(janela_dias)
    if len(conjunto) < 5:
        return None

    corr_di_wdo = conjunto['di'].corr(conjunto['wdo'])
    corr_di_win = conjunto['di'].corr(conjunto['win'])
    corr_wdo_win = conjunto['wdo'].corr(conjunto['win'])
    if pd.isna(corr_di_wdo) or pd.isna(corr_di_win) or pd.isna(corr_wdo_win):
        return None

    alinhamento = (corr_di_wdo - corr_di_win) / 2
    nome, cor = _classificar_alinhamento(alinhamento)
    return {
        'alinhamento': round(float(alinhamento), 3),
        'corr_di_wdo': round(float(corr_di_wdo), 3),
        'corr_di_win': round(float(corr_di_win), 3),
        # Terceira perna da tese (CORRELAÇÕES.md, professor Igor,
        # 2026-08-03): "Dólar × Índice: inversamente proporcional" — dólar
        # sobe -> saída de capital -> bolsa cai. Já era implícito no
        # alinhamento DI-WDO/DI-WIN, mas agora é conferido também
        # DIRETAMENTE (WDO×WIN), porque as duas relações podem divergir na
        # prática: a nota do professor Igor lista uma exceção real (rally
        # de commodities — minério/petróleo puxando Vale/Petro, que pesam
        # muito no índice — pode fazer o índice subir MESMO com juros e
        # dólar subindo). Não modelamos essa exceção numericamente (não
        # temos feed de commodities integrado) — só é citada aqui e na UI
        # como um alerta de leitura, não um número.
        'corr_wdo_win': round(float(corr_wdo_win), 3),
        'nivel_nome': nome, 'cor': cor, 'janela_dias': len(conjunto),
    }


def obter_fechamentos_di(n_dias: int = None) -> pd.Series | None:
    """Histórico de fechamentos diários do DI1FUT (proxy real:
    `cfg.SIMBOLO_DI1FUT`, ver comentário lá) — chamado só no ciclo de 30s
    (`carregar_bases`, nunca no tick de 1s), cacheado em
    `estado['fechamentos_di']` e reaproveitado a cada tick por
    `calcular_correlacao_di` (cálculo puro sobre a série já cacheada, sem
    nova chamada MT5). Pede uma folga de dias extra sobre
    `cfg.JANELA_CORRELACAO_DIAS` porque o alinhamento por data em
    `calcular_correlacao_di` (3 calendários independentes) sempre perde
    algumas linhas."""
    n_dias = n_dias or (cfg.JANELA_CORRELACAO_DIAS + 15)
    return mt5_loader.buscar_fechamentos_diarios(cfg.SIMBOLO_DI1FUT, n_dias)


def obter_cotacoes_correlacionadas(df_win: pd.DataFrame | None = None,
                                    df_wdo: pd.DataFrame | None = None) -> list[dict]:
    """
    Painel 'CORRELACIONADOS' do hero: variação % do dia de DI1FUT, WINFUT e
    WDOFUT lado a lado — chamado só no ciclo de 30s (`carregar_bases`, nunca
    no tick de 1s). WINFUT/WDOFUT vêm das bases já carregadas em memória
    (sem chamada MT5 extra — o dado já existe); só DI1FUT precisa de uma
    chamada MT5 real. Item que falhar é simplesmente omitido — o painel
    degrada mostrando só o que respondeu, nunca quebra.
    """
    resultado = []

    variacao_di = mt5_loader.buscar_variacao_dia(cfg.SIMBOLO_DI1FUT)
    if variacao_di is not None:
        resultado.append({'label': 'DI1FUT', 'ticker': cfg.SIMBOLO_DI1FUT, 'variacao_pct': round(variacao_di, 2)})

    for label, df in (('WINFUT', df_win), ('WDOFUT', df_wdo)):
        if df is None or df.empty:
            continue
        fech = _fechamentos_diarios(df)
        if len(fech) < 2:
            continue
        anterior, atual = float(fech.iloc[-2]), float(fech.iloc[-1])
        if anterior == 0:
            continue
        resultado.append({'label': label, 'ticker': label, 'variacao_pct': round((atual - anterior) / anterior * 100, 2)})

    return resultado


# =============================================================================
# Regime de Correlação (renomeado 2026-08-19 — nomenclatura de mercado
# genérica, sem vínculo a curso/professor específico; nome anterior
# "Método Prime") — classificador de REGIME por SINAL (positivo/negativo)
# da variação diária de DI1FUT/WINFUT/WDOFUT. Conceitualmente DIFERENTE de
# `calcular_correlacao_di` acima: aquele é uma correlação estatística de
# Pearson contínua (força de 2 séries de retornos ao longo de N pregões);
# este é uma tabela de 8 combinações de sinal → 6 regimes NOMEADOS (mais 2
# combinações fora da tabela — nunca inventamos um nível pra elas, viram
# "não classificado"). A tese: quando os 3 ativos concordam entre si de um
# jeito "coerente" (direta) ou "hedge" (trava), dá pra prever o
# comportamento do dia (pernada vs scalp); quando a combinação foge dessas
# 6, é o regime historicamente mais propenso a stop ("quebra-conta").
# =============================================================================

_NIVEIS_REGIME_CORRELACAO = {
    # (sinal_indice, sinal_dolar, sinal_juro): (nível, nome, % lote sugerido, estilo de entrada)
    (1, -1, -1): (1, 'Correlação Direta', 100, 'lote_cheio'),
    (-1, 1, 1):  (2, 'Correlação Direta', 100, 'lote_cheio'),
    (1, 1, 1):   (3, 'Trava de Alta', 50, 'pullback'),
    (-1, -1, -1): (4, 'Trava de Baixa', 50, 'pullback'),
    (1, 1, -1):  (5, 'Quebra-Conta', 10, 'evitar'),
    (-1, -1, 1): (6, 'Quebra-Conta', 10, 'evitar'),
}

_COR_ESTILO_REGIME_CORRELACAO = {'lote_cheio': 'green', 'pullback': 'yellow', 'evitar': 'red', 'sem_leitura': 'text2'}

_LABEL_ESTILO_REGIME_CORRELACAO = {
    'lote_cheio': 'Lote cheio — entrada na máxima do candle-gatilho (sem esperar pullback)',
    'pullback': '50% do lote — só entrada no 1º pullback, nunca na máxima; alvo curto (1º Fibo)',
    'evitar': 'Evitar operar — se insistir, no máximo 10% do lote',
    'sem_leitura': 'Sem leitura confiável agora',
}

_EXPLICACAO_NIVEL_REGIME_CORRELACAO = {
    1: ('Índice positivo, Dólar negativo, Juro negativo — leitura: dinheiro estrangeiro entrando '
        'no Brasil (país emergente), saindo do dólar como reserva e precificando juro menor. Os 3 ativos '
        'concordam ("correlação direta") — mercado tende a correr (pernada), qualquer estratégia de tendência '
        'tende a funcionar melhor.'),
    2: ('Índice negativo, Dólar positivo, Juro positivo — dinheiro saindo do Brasil pra segurança (dólar) e '
        'juro precificado pra cima por medo. Ainda é "correlação direta" (os 3 coerentes entre si, só que '
        'no sentido vendedor) — mercado tende a correr na venda.'),
    3: ('Índice, Dólar e Juro todos positivos — "trava de alta" (hedge). Leitura: instituições travadas/'
        'com medo, tipicamente aguardando algum gatilho (abertura do mercado à vista, Nova York, dado '
        'econômico). Mercado tende a lateralizar — só scalp, tiro curto.'),
    4: ('Índice, Dólar e Juro todos negativos — "trava de baixa" (hedge), mesmo raciocínio do nível 3 espelhado '
        'pro lado vendedor. Mercado de scalp, tiro curto.'),
    5: ('Índice positivo, Dólar positivo, Juro negativo — combinação inconsistente ("quebra-conta"/"trava da '
        'trava"). Leitura: é onde mais se toma stop — rompimento falso nos dois lados, "estopa na ida, '
        'estopa na volta". Recomendação: evitar operar.'),
    6: ('Índice negativo, Dólar negativo, Juro positivo — mesma leitura do nível 5, espelhada. '
        'Recomendação: evitar operar.'),
}


def classificar_regime_correlacao(cotacoes_correlacionadas: list[dict] | None) -> dict | None:
    """
    Classificador de Regime de Correlação (ver `_NIVEIS_REGIME_CORRELACAO`
    acima) — reaproveita `cotacoes_correlacionadas`, o MESMO dado já
    buscado a cada 30s pro painel CORRELACIONADOS do hero
    (`obter_cotacoes_correlacionadas`), nenhuma chamada MT5 nova.

    Retorna `None` se faltar variação de qualquer um dos 3 ativos (nunca
    classifica com dado incompleto — mesma doutrina de
    `calcular_correlacao_di`). Combinação de sinal sem variação (0.00%
    exato, ex: pré-abertura) ou fora das 6 cobertas retorna um dict com
    `nivel=None` e `estilo='sem_leitura'`, nunca inventa um nível.
    """
    if not cotacoes_correlacionadas:
        return None
    por_ticker = {c['ticker']: c['variacao_pct'] for c in cotacoes_correlacionadas}
    v_win, v_wdo, v_di = por_ticker.get('WINFUT'), por_ticker.get('WDOFUT'), por_ticker.get('DI1FUT')
    if v_win is None or v_wdo is None or v_di is None:
        return None

    def _sinal(x: float) -> int:
        return 1 if x > 0 else (-1 if x < 0 else 0)

    s_ind, s_wdo, s_di = _sinal(v_win), _sinal(v_wdo), _sinal(v_di)
    sinais = {'indice': (v_win, s_ind), 'dolar': (v_wdo, s_wdo), 'juro': (v_di, s_di)}

    if 0 in (s_ind, s_wdo, s_di):
        return {
            'nivel': None, 'nome': 'Sem leitura', 'pct_lote': None, 'estilo': 'sem_leitura',
            'cor': _COR_ESTILO_REGIME_CORRELACAO['sem_leitura'], 'label_estilo': _LABEL_ESTILO_REGIME_CORRELACAO['sem_leitura'],
            'explicacao': 'Um dos 3 ativos ainda está com variação de 0,00% hoje (mercado recém-aberto ou '
                          'sem dado) — aguarde antes de classificar.',
            'sinais': sinais,
        }

    achado = _NIVEIS_REGIME_CORRELACAO.get((s_ind, s_wdo, s_di))
    if achado is None:
        return {
            'nivel': None, 'nome': 'Não classificado', 'pct_lote': None, 'estilo': 'sem_leitura',
            'cor': _COR_ESTILO_REGIME_CORRELACAO['sem_leitura'], 'label_estilo': _LABEL_ESTILO_REGIME_CORRELACAO['sem_leitura'],
            'explicacao': 'Essa combinação de sinais fica fora dos 6 níveis cobertos (existem outras combinações '
                          'possíveis sem classificação definida) — sem recomendação daqui, use critério próprio.',
            'sinais': sinais,
        }
    nivel, nome, pct_lote, estilo = achado
    return {
        'nivel': nivel, 'nome': nome, 'pct_lote': pct_lote, 'estilo': estilo,
        'cor': _COR_ESTILO_REGIME_CORRELACAO[estilo], 'label_estilo': _LABEL_ESTILO_REGIME_CORRELACAO[estilo],
        'explicacao': _EXPLICACAO_NIVEL_REGIME_CORRELACAO[nivel],
        'sinais': sinais,
    }
