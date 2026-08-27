# =============================================================================
# replay_tick.py — payload puro pro Replay de trade/dia do Diário
# (diario_app_classico.py). Ver plano de implementação (Replay de Trade +
# Replay do Dia) pro desenho completo.
#
# Sibling de backtesting_tick.py (não o altera): aquele módulo é o motor de
# VEREDITO (qualidade de fill, violino, estopado) usado pela aba Backtesting
# de dashboard.py; este módulo é o motor de PLAYBACK usado pelo Diário —
# reaproveita `alinhar_trade_tick`/`carregar_tick_para_trade` de lá, mas não
# depende de mais nada específico daquele fluxo.
#
# Decisão central: candles FECHADOS nunca vêm de tick — vêm direto do
# parquet de candle M5 já persistido (mesma fonte que assets/lwchart.js já
# desenha, via metricas.candles_para_grafico). Só o candle EM FORMAÇÃO é
# calculado no cliente (assets/lwchart_replay.js) a partir da fatia de tick
# do bucket M5 corrente. Isso mantém todo setData() no navegador sempre
# ≤ ~116 barras/dia — bem abaixo do teto empírico de ~166-184 barras do
# bundle vendorizado da Lightweight Charts (ver lwchart_backtest.js).
# =============================================================================

import pandas as pd

import config_backtest as cfg
import persistencia
import diario_trade as dt
import backtesting_tick as backtest
import metricas


# O Diário grava tipo_operacao como 'long'/'short' (COLUNAS_DIARIO); o
# alinhamento MT5-exato (backtest.alinhar_trade_tick, via
# mt5_loader.agrupar_posicoes) usa 'compra'/'venda'. `_alinhamento_com_
# fallback` sempre normaliza pro 2º padrão, único consumido a partir daqui
# (sinal de resultado em `_marcadores_trade`, direção da seta em
# assets/lwchart_replay.js).
_NORMALIZAR_TIPO_OPERACAO = {'long': 'compra', 'short': 'venda', 'compra': 'compra', 'venda': 'venda'}


def elegivel_replay(ativo: str, dia) -> tuple[bool, str]:
    """(elegivel, motivo_label). Só WIN/WDO têm pipeline de tick
    (ATIVOS_COM_TICK_PERSISTENCIA); mesmo dentro desses, só dias já
    backfilled (`ticks_dia_existe`) são elegíveis — Replay nunca dispara
    backfill sob demanda."""
    if ativo not in cfg.ATIVOS_COM_TICK_PERSISTENCIA:
        return False, 'Ativo sem pipeline de tick (cTrader/BIT).'
    if not persistencia.ticks_dia_existe(ativo, dia):
        return False, 'Sem tick baixado para este dia — rode `run_backtest.py --backfill-ticks`.'
    return True, 'Tick disponível'


# Resultados possíveis de `avaliar_pos_breakeven` — Item D do pacote de
# vitórias rápidas vs. KTrader (2026-08-21): pra um trade fechado em
# breakeven, o preço teria batido o stop original ou o alvo original se o
# stop tivesse ficado aberto? Na KTrader isso é replay manual do usuário;
# aqui reaproveita o mesmo motor "e se" de `backtest.simular_stop_
# alternativo` (já usado pela aba Backtesting), só que andando a partir do
# horário de SAÍDA do BE em vez da entrada, com o MESMO par stop/alvo
# original — dá exatamente o "e se eu tivesse deixado o stop aberto?".
POS_BE_SL = 'BE_SL'
POS_BE_TP = 'BE_TP'
POS_BE_INDEFINIDO = 'indefinido'


def avaliar_pos_breakeven(trade) -> dict:
    """Pra 1 trade fechado em breakeven, calcula se o preço teria batido o
    stop original (`POS_BE_SL` — fechar no BE foi a decisão certa) ou o
    alvo original (`POS_BE_TP` — fechou cedo demais) depois do horário de
    saída, usando tick real. `POS_BE_INDEFINIDO` quando falta qualquer
    pré-requisito: não é breakeven, sem stop/alvo original salvo (~30% da
    base, ver `r_multiple_trade`), ativo sem pipeline de tick, dia sem
    backfill, ou o preço não bateu nenhum dos dois níveis até o fim do tick
    disponível naquele dia."""
    def _get(chave):
        return trade.get(chave) if hasattr(trade, 'get') else trade[chave]

    if _get('tipo_saida') != 'breakeven':
        return {'resultado': POS_BE_INDEFINIDO, 'motivo': 'trade não é breakeven'}

    stop_pontos, alvo_pontos = _get('stop_pontos'), _get('alvo_pontos')
    if stop_pontos is None or alvo_pontos is None or pd.isna(stop_pontos) or pd.isna(alvo_pontos):
        return {'resultado': POS_BE_INDEFINIDO, 'motivo': 'sem stop/alvo original salvo'}

    ativo, dia = _get('ativo'), _get('data_op')
    elegivel, motivo_tick = elegivel_replay(ativo, dia)
    if not elegivel:
        return {'resultado': POS_BE_INDEFINIDO, 'motivo': motivo_tick}

    preco_entrada, datetime_saida = _get('preco_entrada'), _get('datetime_saida')
    if preco_entrada is None or datetime_saida is None or pd.isna(preco_entrada) or pd.isna(datetime_saida):
        return {'resultado': POS_BE_INDEFINIDO, 'motivo': 'sem preço de entrada/horário de saída salvo'}

    ticks = persistencia.carregar_ticks_dia(ativo, dia)
    if ticks is None or ticks.empty:
        return {'resultado': POS_BE_INDEFINIDO, 'motivo': 'sem tick carregado'}

    tipo_normalizado = _NORMALIZAR_TIPO_OPERACAO.get(_get('tipo_operacao'), 'compra')
    simulacao = backtest.simular_stop_alternativo(
        ticks, datetime_entrada=pd.Timestamp(datetime_saida), preco_entrada=float(preco_entrada),
        tipo_operacao=tipo_normalizado, novo_stop_pontos=float(stop_pontos), novo_alvo_pontos=float(alvo_pontos),
    )
    if simulacao['saida'] == 'stop':
        return {'resultado': POS_BE_SL, 'motivo': 'bateria o stop original'}
    if simulacao['saida'] == 'alvo':
        return {'resultado': POS_BE_TP, 'motivo': 'bateria o alvo original'}
    return {'resultado': POS_BE_INDEFINIDO, 'motivo': 'nenhum nível batido no tick disponível'}


def avaliar_pos_breakeven_carteira(df: pd.DataFrame | None = None,
                                    ano: int | None = None, mes: int | None = None,
                                    ativos: list[str] | None = None) -> dict:
    """Agregado do card "Pós-Breakeven" (Item D, 2026-08-21) — conta quantos
    BE teriam virado stop (`n_be_sl`) vs. alvo (`n_be_tp`), e um veredito
    'positiva'/'negativa' pela maioria (mesmo raciocínio do dashboard da
    KTrader: "continue fechando no BE" quando a maioria seria stop mesmo se
    tivesse ficado aberto)."""
    if df is None:
        df = dt.listar_trades()
    reais = df[~df['is_simulated'].astype(bool)].copy()
    if ano is not None or mes is not None:
        data_op_dt = pd.to_datetime(reais['data_op'], errors='coerce')
        mascara = pd.Series(True, index=reais.index)
        if ano is not None:
            mascara &= data_op_dt.dt.year == ano
        if mes is not None:
            mascara &= data_op_dt.dt.month == mes
        reais = reais[mascara]
    if ativos:
        reais = reais[reais['ativo'].isin(ativos)]

    be = reais[reais['tipo_saida'] == 'breakeven']
    total_be = len(be)
    if total_be == 0:
        return {'total_be': 0, 'n_be_sl': 0, 'n_be_tp': 0, 'n_indefinido': 0, 'veredito': None}

    # Automático sempre tem prioridade; o fallback manual (`resultado_pos_be`,
    # digitado no Editar Trade) só entra quando o automático não conseguiu
    # concluir (sem tick disponível pro dia/ativo, por exemplo).
    resultados = []
    for _, linha in be.iterrows():
        auto = avaliar_pos_breakeven(linha)['resultado']
        if auto == POS_BE_INDEFINIDO:
            manual = linha.get('resultado_pos_be')
            if manual in (POS_BE_SL, POS_BE_TP):
                auto = manual
        resultados.append(auto)
    n_be_sl = resultados.count(POS_BE_SL)
    n_be_tp = resultados.count(POS_BE_TP)
    n_indefinido = resultados.count(POS_BE_INDEFINIDO)
    veredito = ('positiva' if n_be_sl >= n_be_tp else 'negativa') if (n_be_sl + n_be_tp) > 0 else None
    return {'total_be': total_be, 'n_be_sl': n_be_sl, 'n_be_tp': n_be_tp,
            'n_indefinido': n_indefinido, 'veredito': veredito}


def _alinhamento_com_fallback(id_trade: int, linha: pd.Series) -> dict:
    """Tenta `backtest.alinhar_trade_tick` primeiro (deals exatos do MT5).
    Se None (trade sem ticket vinculado — trade importado/antigo, "cobertura
    desigual da base" já documentada em backtesting_tick.py), monta o MESMO
    formato de dict direto dos campos crus do Diário, marcado como
    aproximado nos dois lados (entrada e saída). Nunca retorna None — o
    chamador já filtrou trades sem `datetime_entrada`/`preco_entrada` antes
    de chegar aqui."""
    try:
        alinhamento = backtest.alinhar_trade_tick(id_trade)
    except Exception:
        alinhamento = None
    if alinhamento is not None:
        return alinhamento

    datetime_saida = linha.get('datetime_saida')
    preco_saida = linha.get('preco_saida')
    return {
        'id_trade': id_trade,
        'ativo': str(linha['ativo']),
        'contrato': str(linha.get('contrato') or ''),
        # linha['tipo_operacao'] vem do Diário na convenção 'long'/'short'
        # (COLUNAS_DIARIO) — backtest.alinhar_trade_tick (via
        # mt5_loader.agrupar_posicoes) usa 'compra'/'venda'. Normaliza aqui
        # pra sempre devolver 'compra'/'venda', a convenção que
        # `_marcadores_trade`/assets/lwchart_replay.js já esperam,
        # independente de qual dos 2 caminhos gerou o alinhamento.
        'tipo_operacao': _NORMALIZAR_TIPO_OPERACAO.get(str(linha['tipo_operacao']).lower(), str(linha['tipo_operacao'])),
        'tickets': [],
        'preco_entrada': float(linha['preco_entrada']),
        'datetime_entrada': pd.Timestamp(linha['datetime_entrada']),
        'preco_saida': float(preco_saida) if pd.notna(preco_saida) else None,
        'datetime_saida': pd.Timestamp(datetime_saida) if pd.notna(datetime_saida) else None,
        'entry_fonte': 'diario_aproximado',
        'exit_fonte': 'diario_aproximado',
    }


def _bucket_epoch(ts, largura_segundos: int | None = None) -> int:
    """floor(epoch/largura)*largura — mesma lógica de bucketing que
    assets/lwchart_replay.js replica no cliente (candle em formação).
    Exposta aqui pra diagnóstico/verificação manual: confirmar que cai nos
    mesmos boundaries (:00/:05/:10...) dos candles M5 persistidos antes de
    confiar (ver plano, Riscos item 2/3) — os payload builders abaixo não
    precisam chamar isso, o bucketing de exibição acontece 100% no cliente."""
    largura = largura_segundos if largura_segundos is not None else cfg.REPLAY_BUCKET_SEGUNDOS
    epoch = int(pd.Timestamp(ts).timestamp())
    return (epoch // largura) * largura


def montar_bars_dia(ativo: str, dia) -> list[dict]:
    """Barras M5 FECHADAS de 1 dia de sessão, direto do candle já
    persistido (nunca de tick) — `metricas.candles_para_grafico` já produz
    o formato {time,open,high,low,close} que a Lightweight Charts espera."""
    df = persistencia.carregar_candles(ativo)
    if df is None or df.empty:
        return []
    dia_data = pd.Timestamp(dia).date()
    df_dia = df[df['datetime'].dt.date == dia_data].sort_values('datetime')
    if df_dia.empty:
        return []
    bars = metricas.candles_para_grafico(df_dia, n=len(df_dia))
    if len(bars) > cfg.REPLAY_MAX_BARS_SEGURANCA:
        print(f"[replay_tick] aviso: {ativo} {dia_data} tem {len(bars)} barras "
              f"(> {cfg.REPLAY_MAX_BARS_SEGURANCA} esperado pra 1 sessão M5)")
    return bars


def _ticks_para_payload(ticks_df: pd.DataFrame, ini: pd.Timestamp, fim: pd.Timestamp) -> list[list]:
    """[[epoch_float, price], ...] — par, não dict (payload menor). epoch só
    precisa ser monotônico crescente: nunca vira chave de série no LWC, só
    alimenta o cálculo do candle vivo e o cursor de playback no cliente."""
    if ticks_df is None or ticks_df.empty:
        return []
    janela = ticks_df[(ticks_df['datetime'] >= ini) & (ticks_df['datetime'] <= fim)].sort_values('datetime')
    return [
        [float(pd.Timestamp(t).timestamp()), float(p)]
        for t, p in zip(janela['datetime'], janela['price'])
    ]


def _marcadores_trade(alinhamento: dict, id_trade: int, aproximado: bool) -> dict:
    """1 trade -> marcador de entrada/saída pro gráfico (seta + cor). Mesmo
    tratamento visual de "Saída aproximada" já usado em
    dashboard.py:5437-5439 quando `aproximado=True`."""
    entrada = alinhamento['datetime_entrada']
    saida = alinhamento.get('datetime_saida')
    preco_saida = alinhamento.get('preco_saida')
    tem_saida = saida is not None and pd.notna(saida) and preco_saida is not None

    resultado = None
    if tem_saida:
        sinal = 1 if alinhamento['tipo_operacao'] == 'compra' else -1
        resultado = (float(preco_saida) - float(alinhamento['preco_entrada'])) * sinal

    cor = 'gray'
    if resultado is not None:
        cor = 'green' if resultado > 0 else ('red' if resultado < 0 else 'gray')

    return {
        'id_trade': int(id_trade),
        'entrada_time': float(pd.Timestamp(entrada).timestamp()),
        'entrada_preco': float(alinhamento['preco_entrada']),
        'saida_time': float(pd.Timestamp(saida).timestamp()) if tem_saida else None,
        'saida_preco': float(preco_saida) if tem_saida else None,
        'tipo_operacao': alinhamento['tipo_operacao'],
        'resultado_pontos': float(resultado) if resultado is not None else None,
        'cor': cor,
        'aproximado': bool(aproximado),
    }


def _eh_aproximado(alinhamento: dict) -> bool:
    return (alinhamento.get('exit_fonte') == 'diario_aproximado'
            or alinhamento.get('entry_fonte') == 'diario_aproximado')


def payload_replay_trade(id_trade: int) -> dict:
    """Payload de replay pra 1 trade — janela recortada em torno de
    entrada/saída (± REPLAY_PADDING_TRADE_MINUTOS), barras do DIA INTEIRO
    como scaffold."""
    trades = dt.listar_trades()
    linha_df = trades[trades['id_trade'] == id_trade]
    if linha_df.empty:
        return {'ok': False, 'motivo': 'Trade não encontrado.'}
    linha = linha_df.iloc[0]

    ativo = linha.get('ativo')
    dia = linha.get('data_op')
    if ativo is None or pd.isna(dia):
        return {'ok': False, 'motivo': 'Trade sem ativo/data registrados.'}

    ok, motivo = elegivel_replay(ativo, dia)
    if not ok:
        return {'ok': False, 'motivo': motivo}

    if pd.isna(linha.get('datetime_entrada')) or pd.isna(linha.get('preco_entrada')):
        return {'ok': False, 'motivo': 'Trade sem horário/preço de entrada registrado — não é possível reconstruir.'}

    alinhamento = _alinhamento_com_fallback(id_trade, linha)
    aproximado = _eh_aproximado(alinhamento)

    ticks_dia = backtest.carregar_tick_para_trade(alinhamento)
    if ticks_dia is None or ticks_dia.empty:
        return {'ok': False, 'motivo': f"tick do dia {dia} ainda não foi baixado — "
                                        "rode `python run_backtest.py --backfill-ticks`."}

    entrada = pd.Timestamp(alinhamento['datetime_entrada'])
    saida = alinhamento.get('datetime_saida')
    saida = pd.Timestamp(saida) if saida is not None and pd.notna(saida) else None
    fim_base = saida if saida is not None else entrada

    padding = pd.Timedelta(minutes=cfg.REPLAY_PADDING_TRADE_MINUTOS)
    janela_ini = entrada - padding
    janela_fim = fim_base + padding

    bars = montar_bars_dia(ativo, dia)
    ticks = _ticks_para_payload(ticks_dia, janela_ini, janela_fim)
    if not ticks:
        return {'ok': False, 'motivo': 'Nenhum tick encontrado na janela do trade.'}

    marcador = _marcadores_trade(alinhamento, id_trade, aproximado)

    return {
        'ok': True,
        'ativo': str(ativo),
        'dia': str(dia),
        'bars': bars,
        'ticks': ticks,
        'trades': [marcador],
        'range_inicial': {'from': int(janela_ini.timestamp()), 'to': int(janela_fim.timestamp())},
        'bucket_segundos': cfg.REPLAY_BUCKET_SEGUNDOS,
        'velocidades': cfg.REPLAY_VELOCIDADES,
    }


def payload_replay_dia(ativo: str, dia: str) -> dict:
    """Payload de replay pro dia INTEIRO de 1 ativo — todos os trades
    daquele dia+ativo viram marcadores no mesmo gráfico. Trade sem
    horário/preço de entrada é pulado (não derruba o dia inteiro)."""
    ok, motivo = elegivel_replay(ativo, dia)
    if not ok:
        return {'ok': False, 'motivo': motivo}

    ticks_dia = persistencia.carregar_ticks_dia(ativo, dia)
    if ticks_dia is None or ticks_dia.empty:
        return {'ok': False, 'motivo': f"tick do dia {dia} ainda não foi baixado — "
                                        "rode `python run_backtest.py --backfill-ticks`."}
    ticks_dia = ticks_dia.sort_values('datetime')

    bars = montar_bars_dia(ativo, dia)

    trades_dia = dt.listar_trades(ativo=ativo, data_ini=dia, data_fim=dia)
    marcadores = []
    if not trades_dia.empty:
        trades_dia = trades_dia.assign(
            _ordem=trades_dia['datetime_entrada'].fillna(pd.Timestamp(dia))
        ).sort_values('_ordem')
        for _, linha in trades_dia.iterrows():
            if pd.isna(linha.get('datetime_entrada')) or pd.isna(linha.get('preco_entrada')):
                continue
            id_trade = int(linha['id_trade'])
            alinhamento = _alinhamento_com_fallback(id_trade, linha)
            marcadores.append(_marcadores_trade(alinhamento, id_trade, _eh_aproximado(alinhamento)))

    ini = ticks_dia['datetime'].iloc[0]
    fim = ticks_dia['datetime'].iloc[-1]
    ticks = _ticks_para_payload(ticks_dia, ini, fim)

    return {
        'ok': True,
        'ativo': str(ativo),
        'dia': str(dia),
        'bars': bars,
        'ticks': ticks,
        'trades': marcadores,
        'range_inicial': {'from': int(pd.Timestamp(ini).timestamp()), 'to': int(pd.Timestamp(fim).timestamp())},
        'bucket_segundos': cfg.REPLAY_BUCKET_SEGUNDOS,
        'velocidades': cfg.REPLAY_VELOCIDADES,
    }
