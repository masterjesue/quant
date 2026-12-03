# =============================================================================
# dashboard.py — Super Quant Dashboard
# =============================================================================
# Ponto de entrada visual do sistema. Roda com: python dashboard.py
# Abre no browser em: http://127.0.0.1:8050
#
# Ao abrir, executa automaticamente a atualização incremental (busca candles
# e ticks novos desde a última sessão) — sem nenhuma ação manual do usuário.
# =============================================================================

import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from dash import _dash_renderer
_dash_renderer._set_react_version('18.2.0')
import dash
from dash import dcc, html, Input, Output, State, callback_context, no_update, ALL
import dash_mantine_components as dmc
import dash_ag_grid as dag
from dash_iconify import DashIconify
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import pandas as pd
import numpy as np
import threading
import time
import json
import calendar
import logging
from datetime import date, datetime, timedelta

# Log de erros de sincronização em arquivo dedicado (nunca console — evita
# o UnicodeEncodeError já documentado quando a mensagem de erro carrega
# caractere fora do cp1252 do console do Windows). Logger NOMEADO e
# separado do root de propósito: `logging.basicConfig` configura o root e
# também capturava (poluindo o arquivo com) o log de rotina do Werkzeug/
# Flask a cada request — achado ao testar de verdade depois de subir os
# processos. `diario_trade.py` pega o MESMO logger pelo nome (compartilha
# o handler já anexado aqui, mesmo processo).
#
# 2026-09-06 (achado 05 da varredura): este arquivo tinha chegado a
# **244,4 MB** sem nenhuma rotação, e era escrito por DOIS processos ao
# mesmo tempo — `ctrader_sync_worker.py` abria exatamente o mesmo caminho.
# Além do risco de linha entrelaçada, arquivo compartilhado é intratável
# pra rotacionar no Windows (o rename falha enquanto o outro processo
# mantém o handle aberto). Cada processo passou a ter o seu, com teto.
import log_execucao

log_sync_posicoes = logging.getLogger('sync_posicoes')
log_sync_posicoes.setLevel(logging.ERROR)
log_sync_posicoes.propagate = False
if not log_sync_posicoes.handlers:
    log_sync_posicoes.addHandler(
        log_execucao.handler_rotativo(Path(__file__).parent / 'log_sync_posicoes.log'))

# Log de acesso do Werkzeug (só requisição bem-sucedida) e avisos repetidos
# — as duas famílias que respondiam por 94% do `dashboard_stderr.log`.
log_execucao.configurar_processo()

import config_backtest as cfg
import contas_ativos
import config_operacional
import persistencia
import run_backtest
import mt5_loader
import diario_trade
import design_tokens as dtok
import componentes_ui as ui
import diario_trade as dt
import replay_tick
import simulador_monte_carlo as smc
import aprendizagem
import tracados
import indice_medo_ganancia
import indice_vix
import correlacao_ativos
import calendario_economico as cal_eco
import fred_dados
import ai_analyst
import metricas
import backtesting_tick as backtest
import gerenciador_processos as gp

# Flag: MT5 disponível
try:
    import MetaTrader5 as mt5
    MT5_OK = True
except ImportError:
    MT5_OK = False

# Flag: cTrader Open API disponível (Fase 3, 2026-08-11) — mesmo espírito
# do MT5_OK: pacotes (twisted/ctrader-open-api) ou `credenciais_ctrader.py`
# (gitignored, contém segredo — pode não existir em outra máquina) ausentes
# degradam pra "sem sync cTrader", nunca derrubam o processo inteiro.
try:
    import ctrader_openapi_loader
    import credenciais_ctrader
    # Troca de conta Real/Demo via UI (2026-08-18) — resolve qual conta
    # cTrader está ATIVA agora em `contas_ativos` e reatribui
    # `credenciais_ctrader.CTRADER_OPENAPI` pra apontar pra ela, antes de
    # qualquer classe de sessão (`_SessaoHistorico`/`_ClientePersistente`
    # etc.) ler o módulo — todo o resto de `ctrader_openapi_loader.py`
    # continua lendo `cred.CTRADER_OPENAPI["..."]` sem saber que a conta
    # mudou, então basta reatribuir aqui uma vez. `None` (Demo sem
    # credenciais Sandbox geradas ainda, ou nenhuma conta cTrader ativa)
    # mantém o default (Real) sem quebrar nada.
    _cred_ctrader_ativa = ctrader_openapi_loader.resolver_credenciais_ativas()
    if _cred_ctrader_ativa:
        credenciais_ctrader.CTRADER_OPENAPI = _cred_ctrader_ativa
    CTRADER_OK = bool(credenciais_ctrader.CTRADER_OPENAPI.get("access_token"))
except ImportError:
    CTRADER_OK = False

# Porta marcadora do processo filho `ctrader_sync_worker.py` (Troca de
# conta via UI, 2026-08-18) — mesmo valor de `ctrader_sync_worker.
# PORTA_MARCADOR`, usado só por `gp.garantir_processo_filho` (o worker não
# fala HTTP, então isso nunca é um endereço real, só o "está vivo?" que
# `porta_ocupada()` já sabe checar).
CTRADER_SYNC_WORKER_PORTA = 8090

# Flag: NinjaTrader ATI disponível (treino Apex, 2026-08-12) — mesmo
# espírito do MT5_OK/CTRADER_OK: `pythonnet` ausente ou o NinjaTrader não
# instalado nesta máquina degradam pra "sem sync NinjaTrader", nunca
# derrubam o processo. Não importa `pythonnet`/`clr` aqui de propósito —
# só isso já carregaria o runtime CLR pro processo (`pythonnet.load()`,
# ver `ninjatrader_loader.py`), que só pode acontecer 1x e só deve
# acontecer dentro da thread de sync dedicada, nunca no import do módulo.
try:
    import ninjatrader_loader
    NINJATRADER_OK = ninjatrader_loader.dll_disponivel()
except ImportError:
    NINJATRADER_OK = False

# =============================================================================
# PALETA E TOKENS
# =============================================================================

# 2026-07-17: os valores viraram `var(--x)` (definidas em assets/style.css,
# com override em `:root[data-theme="light"]`) pro modo claro/escuro do
# SQ Padrão — o navegador resolve sozinho, ao vivo, sem tocar em nenhum dos
# ~300 usos de `C['x']` espalhados pelo arquivo. EXCEÇÃO: Plotly
# (`gauge_cockpit`) não entende `var(...)` — usa `PALETA_GAUGE` abaixo, que
# mantém os hex literais de verdade por tema.
# Fonte unica: design_tokens.py (Fase 2.1, 2026-08-26). `C`, `PALETA_GAUGE`
# e `FONTS` continuam existindo com os MESMOS nomes e o MESMO conteudo — os
# ~435 call-sites de `C[...]` e os 15 de `PALETA_GAUGE` nao mudam uma linha.
# O que mudou e de onde vem: antes as 10 cores estavam declaradas 3x (aqui em
# `var(--x)`, aqui de novo em hex por tema, e no :root de assets/style.css),
# sincronizadas na mao. Agora o modulo gera as tres formas + o tema do Mantine
# + as variaveis do AG Grid + o template do Plotly a partir de UMA tabela.
C = dtok.C
PALETA_GAUGE = dtok.PALETA_GAUGE
FONTS = dtok.FONTS

# =============================================================================
# ESTADO GLOBAL
# =============================================================================

estado = {
    'bases':        {},    # {'WIN': df_win, 'WDO': df_wdo}
    'ativo':        'WIN',
    'atualizando':  False,
    'ultima_atualizacao': None,
    'erro':         None,
    'analise_ia':   '',
    'contrato_win': '—',
    'contrato_wdo': '—',
    'cotacoes_correlacionadas': [],     # ver correlacao_ativos.obter_cotacoes_correlacionadas
    'fechamentos_di': None,            # Series — ver correlacao_ativos.obter_fechamentos_di
    'posicoes_abertas': None,          # DataFrame — ver sincronizar_posicoes
    'sincronizando_posicoes': False,
    'reconciliando': False,            # ver _reconciliar_background
    # Fase 4 (2026-08-11) — cotação ao vivo (bid/ask) por ativo cTrader,
    # {'XAUUSD': {'bid':..., 'ask':..., 'atualizado_em':...}, ...}. Vazio
    # até a primeira cotação chegar. Desde 2026-08-18 (Troca de conta via
    # UI), quem povoa isto é `sincronizar_ctrader` (poll do relay JSON que
    # `ctrader_sync_worker.py`, processo separado, escreve) — não mais
    # populado direto por uma callback da conexão neste processo.
    'ultimo_preco_ctrader': {},
    # Integração NinjaTrader (treino Apex, 2026-08-12) — flag PRÓPRIA, mesmo
    # espírito de 'sincronizando_ctrader'. A ATI não empurra evento (é
    # síncrona, chamada-a-chamada — ver ninjatrader_loader.py), então o
    # próprio ciclo de sync precisa lembrar o que já viu pra detectar
    # fechamento por DELTA: 'ninjatrader_pedidos_conhecidos' (ids de ordem
    # já processados, nunca reprocessa o mesmo), 'ninjatrader_pnl_
    # realizado_anterior' (último RealizedPnL(conta) lido — a diferença pro
    # valor atual é o PnL de qualquer fechamento, parcial ou total, desde o
    # ciclo anterior; None só na primeira leitura, pra nunca confundir o
    # saldo JÁ realizado antes do sync ligar com um fechamento novo).
    # Gerenciamento de Contas e Carteiras (2026-08-14) — os 2 abaixo viraram
    # dict POR CONTA (chave = `slug` da Conta em `contas_ativos.py`), não
    # mais escalares — o loop de sync agora itera N contas NinjaTrader
    # ativas (hoje sempre 1, `ninjatrader_sim101`), cada uma com seu
    # próprio estado de correlação, nunca cruzando dado entre contas.
    'sincronizando_ninjatrader': False,
    'ninjatrader_pedidos_conhecidos': {},
    'ninjatrader_pnl_realizado_anterior': {},
    # Backfill de tick manual disparado pela UI de Configurações (Fase 2 do
    # Replay, 2026-08-11) — substitui o comando de terminal
    # `run_backtest.py --backfill-ticks`. `tick_backfill_status` é texto
    # livre lido por `interval-slow` (30s de granularidade é suficiente,
    # backfill real leva minutos).
    'tick_backfill_rodando': False,
    'tick_backfill_status': None,
}
lock = threading.Lock()

# Filas thread-safe de deal/tick ao vivo do cTrader (Fase 3, 2026-08-11)
# viviam aqui até 2026-08-18 — a conexão persistente que as populava
# (`ao_receber_evento`/`ao_receber_tick`) mudou de processo (ver
# `ctrader_sync_worker.py`, que mantém sua PRÓPRIA fila local), então este
# processo não precisa mais delas.

# =============================================================================
# CARREGAMENTO INICIAL (ao abrir o dashboard)
# =============================================================================

def carregar_bases():
    """Carrega bases salvas e roda atualização incremental em background."""
    with lock:
        estado['atualizando'] = True
        estado['erro'] = None

    try:
        # Carrega o que já está salvo (instantâneo)
        for ativo in contas_ativos.ativos_motor():
            df = persistencia.carregar_candles(ativo)
            if df is not None:
                with lock:
                    estado['bases'][ativo] = df

        # Ativos cTrader (Fase 4, 2026-08-11) — só carga estática (o que
        # `run_backtest.py --setup-ctrader`/`--atualizar-ctrader` já
        # calculou e salvou); SEM equivalente do loop incremental MT5
        # acima (candle M5 novo pra XAUUSD/EURUSD não é recalculado
        # automaticamente aqui — limitação conhecida, "preço ao vivo" no
        # Quant Lab pra esses ativos vem da cotação bid/ask ao vivo via
        # `estado['ultimo_preco_ctrader']`, não de candle novo fechando).
        for ativo in contas_ativos.ativos_por_corretora("cTrader"):
            df = persistencia.carregar_candles(ativo)
            if df is not None:
                with lock:
                    estado['bases'][ativo] = df

        # Ativos forex Dukascopy (2026-09-01) — mesma carga estática do bloco
        # cTrader acima: o que `run_backtest.py --setup-dukascopy` já baixou e
        # salvou. Sem loop incremental aqui (Dukascopy publica com lag de
        # dias; a atualização é o `--atualizar-dukascopy` manual/agendado).
        for ativo in contas_ativos.ativos_por_corretora("Dukascopy"):
            df = persistencia.carregar_candles(ativo)
            if df is not None:
                with lock:
                    estado['bases'][ativo] = df

        # Atualização incremental em background (busca candles novos).
        # Trava entre PROCESSOS (não só threads) — dashboard.py e
        # dashboard_98.py rodam em paralelo, cada um seu próprio processo,
        # e escrever o mesmo Parquet ao mesmo tempo dos dois já corrompeu
        # WIN_candles.parquet de verdade (2026-07-08). Se outro processo já
        # estiver atualizando, pula este ciclo — os dados já carregados
        # (linhas acima) continuam servindo, só ficam sem os candles mais
        # recentes por até 30s (o próximo ciclo tenta de novo).
        if MT5_OK:
            with persistencia.lock_atualizacao() as adquiriu_lock:
                if not adquiriu_lock:
                    with lock:
                        estado['erro'] = None
                else:
                    try:
                        # `respeitar_breaker=True` (2026-09-06, achado 01/02 da
                        # varredura de performance): este ciclo roda a cada 30s
                        # e `conectar()` congela o processo INTEIRO enquanto o
                        # `initialize()` espera (extensão C, sem liberar o GIL).
                        # Com o IPC caído isso reaparecia como pico de ~5,7s nas
                        # callbacks do Quant Lab mesmo depois do breaker entrar
                        # em `_com_retry`. Em pausa, levanta ConnectionError e o
                        # `except` abaixo trata como qualquer falha de conexão —
                        # o ciclo é pulado, os dados já carregados seguem
                        # servindo, e a sonda do breaker religa sozinha.
                        mt5_loader.conectar(respeitar_breaker=True)
                        for ativo in contas_ativos.ativos_motor():
                            if persistencia.base_existe(ativo):
                                df_novo = run_backtest.atualizar_incremental_silencioso(ativo)
                                if df_novo is not None:
                                    with lock:
                                        estado['bases'][ativo] = df_novo

                        # Detecta contratos vigentes para exibição no status.
                        # 2026-08-02, bug real encontrado após relato de "SQ
                        # muito lento/travado": estas 4 chamadas (MT5 direto
                        # + rede pro DI) ficavam DENTRO do `with lock:` —
                        # `detectar_contrato_mais_recente` faz várias
                        # chamadas `mt5.copy_rates_from_pos` em loop, e a
                        # IPC do MT5 é documentadamente instável (ver
                        # CLAUDE.md). Se qualquer uma travasse, o `lock`
                        # (compartilhado por TODO o resto do app pra ler
                        # `estado`) ficava preso indefinidamente, congelando
                        # a navegação inteira do painel pai — o processo
                        # filho do Diário (porta 8053) continuava respondendo
                        # normal, já que é outro processo/lock, confirmando o
                        # diagnóstico. Corrigido no mesmo padrão já usado em
                        # `_sincronizar_posicoes_background`: chamadas
                        # bloqueantes rodam FORA do lock, só a escrita no
                        # `estado` (rápida, nunca trava) roda dentro.
                        bases_atuais = estado['bases']
                        try:
                            t = mt5_loader.detectar_contrato_mais_recente('WIN')
                        except Exception:
                            t = None
                        try:
                            w = mt5_loader.detectar_contrato_mais_recente('WDO')
                        except Exception:
                            w = None
                        # Ativos correlacionados (DI1FUT/WINFUT/WDOFUT) pro
                        # painel do hero — mesma cadência de 30s, nunca no
                        # tick de 1s (evita chamadas MT5 extras por segundo).
                        # Ver correlacao_ativos.py.
                        try:
                            cotacoes_correlacionadas = correlacao_ativos.obter_cotacoes_correlacionadas(
                                bases_atuais.get('WIN'), bases_atuais.get('WDO'))
                        except Exception:
                            cotacoes_correlacionadas = None
                        try:
                            fechamentos_di = correlacao_ativos.obter_fechamentos_di()
                        except Exception:
                            fechamentos_di = None

                        with lock:
                            estado['contrato_win'] = t or '—'
                            estado['contrato_wdo'] = w or '—'
                            estado['cotacoes_correlacionadas'] = cotacoes_correlacionadas
                            estado['fechamentos_di'] = fechamentos_di

                        # Detecção automática de conta real/simulador
                        # (Gerenciamento de Contas, 2026-08-14) — roda
                        # ANTES do bloco de status abaixo (Fase 7) porque
                        # o `id_conta` que ela resolve/cria é o mesmo que
                        # o status de conexão agora precisa pra saber em
                        # qual linha do `diario_status_conexao.parquet`
                        # gravar. `trade_mode` é fato direto do terminal,
                        # não palpite, então sempre confia (`forcar_tipo_
                        # conta=True`). Falha aqui nunca derruba o resto
                        # do ciclo de atualização (best-effort).
                        try:
                            conectividade = mt5_loader.checar_conectividade()
                            conta = mt5_loader.obter_info_conta()
                        except Exception:
                            conectividade, conta = {}, None

                        id_conta_mt5 = None
                        try:
                            tipo_conta_mt5 = mt5_loader.tipo_conta_atual()
                            if conta and tipo_conta_mt5 is not None:
                                id_conta_mt5 = contas_ativos.resolver_ou_registrar_conta_ativa(
                                    corretora="MT5",
                                    identificador_login=str(conta.get('login')),
                                    tipo_conta_detectado=tipo_conta_mt5,
                                    tipo_execucao=contas_ativos.TIPO_EXECUCAO_HEDGING,
                                    nome_exibicao_sugerido=f"MT5 {conta.get('login')} ({conta.get('servidor')})",
                                    forcar_tipo_conta=True,
                                )
                        except Exception:
                            log_sync_posicoes.exception('Falha ao detectar tipo de conta MT5')
                        if id_conta_mt5 is None:
                            # Fallback: detecção não rodou neste ciclo
                            # (ex: `conta` veio None) — resolve pra
                            # "a conta MT5 ativa" mesmo assim, senão o
                            # status de conexão fica sem lugar pra gravar.
                            id_conta_mt5 = contas_ativos.resolver_conta_legado("MT5")

                        # Cabeçalho de conexão em Posição (Playbook,
                        # 2026-08-03) — capturado aqui (única thread que
                        # fala com o MT5 de verdade) e persistido pro
                        # processo FILHO (diario_app_classico.py) ler,
                        # mesmo padrão de `posicoes_abertas.parquet`.
                        try:
                            if id_conta_mt5 is not None:
                                persistencia.salvar_status_conexao_conta(id_conta_mt5, {
                                    'conectado': conectividade.get('status') == 'ok',
                                    'status': conectividade.get('status'),
                                    'latencia_ms': conectividade.get('latencia_ms'),
                                    'login': conta.get('login') if conta else None,
                                    'servidor': conta.get('servidor') if conta else None,
                                    'saldo': conta.get('saldo') if conta else None,
                                    'patrimonio': conta.get('patrimonio') if conta else None,
                                    'margem_livre': conta.get('margem_livre') if conta else None,
                                    'moeda': conta.get('moeda') if conta else None,
                                    'atualizado_em': datetime.now(),
                                })
                        except Exception:
                            pass

                        mt5_loader.desconectar()
                    except Exception as e:
                        with lock:
                            estado['erro'] = f"MT5: {str(e)[:60]}"
                        try:
                            id_conta_mt5_erro = contas_ativos.resolver_conta_legado("MT5")
                            if id_conta_mt5_erro is not None:
                                persistencia.salvar_status_conexao_conta(id_conta_mt5_erro, {
                                    'conectado': False, 'status': 'erro_conexao', 'latencia_ms': None,
                                    'login': None, 'servidor': None, 'saldo': None, 'patrimonio': None,
                                    'margem_livre': None, 'moeda': None, 'atualizado_em': datetime.now(),
                                })
                        except Exception:
                            pass

        # Mentor de IA — Notícias do Dia: geração automática 1x/dia
        # (2026-08-21, pedido do Jesué: "ele precisa gerar automaticamente
        # no dia, e se eu achar necessário clico no botão pra gerar de
        # novo" — antes só gerava sob clique manual, cache ficava velho
        # por dias inteiros se ninguém clicasse). FORA do `if MT5_OK:`
        # acima de propósito — não depende do MT5, só do calendário
        # econômico + API do Gemini/OpenRouter. Roda neste mesmo ciclo de
        # 30s de sempre (`carregar_bases`, via interval-slow) — na
        # prática só dispara a chamada de API 1x por dia: a checagem em
        # si (`carregar_analise_noticias`) é uma leitura de JSON em disco
        # barata, e só segue pra geração de verdade quando `data` do
        # cache ainda não é hoje. Só sucesso é cacheado (mesmo contrato
        # de `ai_analyst.gerar_analise_noticias_dia`) — erro/429 tenta de
        # novo no próximo ciclo, sem travar "gerado hoje" com uma falha.
        # Lock de arquivo próprio (`ai_analyst._lock_analise_noticias`)
        # evita corrida com um clique manual simultâneo no botão.
        try:
            cache_noticias = ai_analyst.carregar_analise_noticias()
            hoje_str = date.today().isoformat()
            if not cache_noticias or cache_noticias.get('data') != hoje_str:
                resumo_calendario = cal_eco.montar_resumo_para_mentor_ia()
                ai_analyst.gerar_analise_noticias_dia(resumo_calendario)
        except Exception:
            pass

    except Exception as e:
        with lock:
            estado['erro'] = str(e)[:80]
    finally:
        with lock:
            estado['atualizando'] = False
            estado['ultima_atualizacao'] = datetime.now().strftime('%H:%M:%S')


# Inicia carregamento em background quando o app sobe
threading.Thread(target=carregar_bases, daemon=True).start()

# =============================================================================
# HELPERS DE VISUALIZAÇÃO
# =============================================================================

def _cor_delta(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return C['text2']
    return C['green'] if val >= 0 else C['red']

def _seta(val):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return '—'
    return '▲' if val >= 0 else '▼'

def _fmt(val, decimais=0):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return '—'
    return f"{val:,.{decimais}f}"

def _fmt_ts(iso_str) -> str:
    """Formata um timestamp ISO (de metricas.montar_regime/_info_bipolar)
    como 'dd/mm HH:MM' pra leitura humana nos cards de regime/bipolaridade."""
    if not iso_str:
        return '—'
    try:
        return pd.Timestamp(iso_str).strftime('%d/%m %H:%M')
    except (ValueError, TypeError):
        return '—'


# `gauge_cockpit` (arco Plotly desenhado à mão, cockpit aeronáutico com
# agulha) foi removida na reforma TradeZella (Fase 3, 2026-08-07) —
# substituída por `dmc.RingProgress` (ver `_gauge_shell`/
# `calcular_hero_gauges_valores`), órfã depois da troca.


def grafico_candles(df: pd.DataFrame, n: int = 60) -> go.Figure:
    """Gráfico de candles M5 com pivôs marcados e volume com delta."""
    if df is None or df.empty:
        fig = go.Figure()
        fig.update_layout(paper_bgcolor=C['panel'], plot_bgcolor=C['bg'],
                          font=dict(color=C['text']))
        return fig

    d = df.tail(n).copy().reset_index(drop=True)

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.75, 0.25],
        vertical_spacing=0.02,
    )

    # Candles
    fig.add_trace(go.Candlestick(
        x=d['datetime'],
        open=d['open'], high=d['high'],
        low=d['low'], close=d['close'],
        increasing_line_color=C['green'],
        decreasing_line_color=C['red'],
        increasing_fillcolor=C['green'],
        decreasing_fillcolor=C['red'],
        name='Price', showlegend=False,
        line=dict(width=1),
    ), row=1, col=1)

    # Pivôs fortes
    if 'topo_forte' in d.columns:
        topos_f = d[d['topo_forte'] == True]
        if not topos_f.empty:
            fig.add_trace(go.Scatter(
                x=topos_f['datetime'], y=topos_f['preco_topo'],
                mode='markers', marker=dict(symbol='triangle-down', color=C['red'], size=10),
                name='Topo forte', showlegend=False,
            ), row=1, col=1)

    if 'fundo_forte' in d.columns:
        fundos_f = d[d['fundo_forte'] == True]
        if not fundos_f.empty:
            fig.add_trace(go.Scatter(
                x=fundos_f['datetime'], y=fundos_f['preco_fundo'],
                mode='markers', marker=dict(symbol='triangle-up', color=C['green'], size=10),
                name='Fundo forte', showlegend=False,
            ), row=1, col=1)

    # S/R mais próximo
    if 'sr_acima' in d.columns:
        sr_ac = d['sr_acima'].dropna()
        if not sr_ac.empty:
            fig.add_hline(y=sr_ac.iloc[-1], line=dict(color=C['red'], width=1, dash='dot'),
                          opacity=0.5, row=1, col=1)
    if 'sr_abaixo' in d.columns:
        sr_ab = d['sr_abaixo'].dropna()
        if not sr_ab.empty:
            fig.add_hline(y=sr_ab.iloc[-1], line=dict(color=C['green'], width=1, dash='dot'),
                          opacity=0.5, row=1, col=1)

    # Volume colorido por direção + delta
    if 'amplitude_abs' in d.columns:
        cores_vol = [C['green'] if c >= o else C['red']
                     for c, o in zip(d['close'], d['open'])]
        col_vol = 'amplitude_abs'
        if 'delta' in d.columns:
            delta_num = pd.to_numeric(d['delta'], errors='coerce').fillna(0)
            fig.add_trace(go.Bar(
                x=d['datetime'], y=delta_num.abs(),
                marker_color=[C['green'] if v >= 0 else C['red'] for v in delta_num],
                opacity=0.7, name='Delta', showlegend=False,
            ), row=2, col=1)
        else:
            fig.add_trace(go.Bar(
                x=d['datetime'], y=[1]*len(d),
                marker_color=cores_vol, opacity=0.5,
                showlegend=False,
            ), row=2, col=1)

    fig.update_layout(
        paper_bgcolor=C['panel'],
        plot_bgcolor=C['bg'],
        font=dict(family=FONTS['mono'], color=C['text'], size=11),
        margin=dict(l=50, r=10, t=10, b=10),
        xaxis_rangeslider_visible=False,
        xaxis2=dict(showgrid=False),
        yaxis=dict(gridcolor=C['border'], gridwidth=0.5),
        yaxis2=dict(gridcolor=C['border'], gridwidth=0.5, title='Delta'),
        hovermode='x unified',
    )
    return fig


# =============================================================================
# COMPONENTES DE CARD
# =============================================================================

def card(titulo: str, valor: str, sub: str = '', cor: str = None,
         largura: str = '160px', altura: str = 'auto') -> html.Div:
    cor = cor or C['text']
    return html.Div([
        html.Div(titulo, style={
            'fontSize': '11px', 'color': C['text2'],
            'textTransform': 'uppercase', 'letterSpacing': '0.08em',
            'fontFamily': FONTS['display'], 'marginBottom': '6px',
        }),
        html.Div(valor, style={
            'fontSize': '20px', 'fontWeight': '700',
            'fontFamily': FONTS['mono'], 'color': cor,
            'lineHeight': '1.1',
        }),
        html.Div(sub, style={
            'fontSize': '11px', 'color': C['text2'],
            'fontFamily': FONTS['display'], 'marginTop': '4px',
        }) if sub else None,
    ], style={
        'background': C['panel'],
        'border': f'1px solid {C["border"]}',
        'boxShadow': 'var(--shadow-card)',
        'borderRadius': '10px',
        'padding': '14px 16px',
        'minWidth': largura,
        'height': altura,
    })


def secao(titulo: str, cor_titulo: str = None, id: str = None) -> html.Div:
    cor = cor_titulo or C['gold']
    # Dash rejeita `id=None` explícito (`TypeError: id prop must be a
    # string or dict, not None`) — diferente de simplesmente omitir o
    # kwarg. Só passa `id` quando o chamador de fato pediu um (2026-08-11,
    # bug real achado no restart logo após o título dinâmico do Diário).
    kwargs_span = {'id': id} if id else {}
    return html.Div([
        html.Span(titulo, style={
            'fontSize': '11px', 'fontFamily': FONTS['display'],
            'fontWeight': '600', 'color': cor,
            'textTransform': 'uppercase', 'letterSpacing': '0.1em',
        }, **kwargs_span),
        html.Div(style={
            'flex': '1', 'height': '1px',
            'background': C['border'], 'marginLeft': '12px',
        }),
    ], style={
        'display': 'flex', 'alignItems': 'center',
        'marginBottom': '16px', 'marginTop': '8px',
    })


# =============================================================================
# MÉTRICAS CALCULADAS A PARTIR DA BASE (compartilhado — ver metricas.py)
# =============================================================================

from metricas import (
    extrair_metricas, candles_para_grafico, niveis_sr_para_grafico,
    mme21_para_grafico, mme21_ponto_live, analisar_tracados,
    analisar_rastreador_tendencia, alinhamento_medias_para_grafico,
)


# =============================================================================
# CONSTRUÇÃO DOS BLOCOS DO DASHBOARD
# =============================================================================

# Balão explicativo dos velocímetros do hero (2026-07-16, pedido do Jesué:
# "o que indica e o que fazer com isso", num balão que aponta pro
# velocímetro clicado). Os gauges vivem dentro de `construir_hero()`
# (reconstruído a cada 1s) — clicá-los com `n_clicks` do Dash sofreria o
# MESMO bug já documentado acima (contador zerado a cada recriação), então
# o clique é 100% client-side (`assets/hero_gauges.js`, delegação de evento
# em `document` + `dash_clientside.set_props` direto no
# `store-gauge-selecionado`) — o balão em si (`balao-gauge-explicacao`)
# mora FORA de `hero-conteudo` no layout estático, então nunca é recriado
# pelo tick de 1s, só pelo callback `renderizar_balao_gauge` abaixo.
_EXPLICACAO_GAUGES = {
    'forca': {
        'titulo': 'Força — quem domina agora',
        'indica': 'Compara volume/delta dos candles recentes pra ver quem pesa mais no fluxo: comprador, vendedor ou nenhum dos dois (neutro).',
        'fazer': 'Puxado pra um lado = o fluxo imediato favorece essa direção, evite operar contra ele. Em NEUTRO, não force — espere o fluxo definir um lado.',
    },
    'contexto': {
        'titulo': 'Contexto — o cenário estrutural favorece?',
        'indica': 'Olha a estrutura de fundo (tendência, posição em relação aos níveis de S/R) pra dizer se o momento estrutural favorece continuar a favor do movimento.',
        'fazer': 'FAVORÁVEL reforça manter o viés atual; DESFAVORÁVEL pede cautela mesmo se a Força parecer boa; NEUTRO = sem viés estrutural, decida mais pelo price action do momento.',
    },
    'medo_ganancia': {
        'titulo': 'Medo/Ganância — o humor do mercado',
        'indica': 'Índice adaptado (3 fatores: momentum, volatilidade, dólar x ações) — não é o oficial da CNN, é um primeiro palpite não calibrado do clima emocional do mercado.',
        'fazer': 'Extremos de medo ou ganância costumam preceder reversões — não é sinal de entrada isolado, é contexto pra calibrar risco e desconfiar de euforia/pânico.',
    },
    'correlacao': {
        'titulo': 'Correlação — DI1FUT×WINFUT×WDOFUT batem com a tese?',
        'indica': 'Mede se o DI está seguindo o WDO (correlação positiva) e inverso ao WIN (negativa) nos últimos 20 pregões — a leitura de que isso indica direcionamento mais confiável.',
        'fazer': 'Direcionamento Claro reforça confiança pra operar a favor do fluxo; Parcial/Neutra pedem mais cautela; Invertida é alerta — os 3 ativos se comportando ao contrário do esperado, considere reduzir tamanho ou ficar de fora.',
    },
    'vix': {
        'titulo': 'VIX — o "índice do medo" (CBOE, oficial)',
        'indica': 'Mede a volatilidade implícita de 30 dias do S&P 500 (opções, metodologia CBOE) — direto do FRED, sem adaptação, é o número real do mercado. Quanto MAIS ALTO, mais volatilidade e medo o mercado está precificando; abaixo de ~15-20 é calmaria, acima de ~30 é medo alto/pânico (nas crises de 2008 e mar/2020 passou de 80).',
        'fazer': 'VIX subindo rápido = mercado global mais nervoso, cuidado redobrado com tamanho de posição mesmo em WIN/WDO (risco global contamina B3). VIX muito baixo por muito tempo também é alerta — complacência costuma preceder choques.',
    },
}
# Posição horizontal (px) do centro de cada gauge DENTRO DA SUA PRÓPRIA
# LINHA, pra posicionar a "seta" do balão apontando pro velocímetro certo.
# Duas fileiras de 3 desde 2026-08-19 (VIX entrou, o gauge de regime de
# correlação saiu da fileira — tem seção própria em "Alinhamento de
# Médias") — cada linha reinicia a
# contagem em 75 (RingProgress 150px + gap 8px = +158 por item, mesmo
# valor medido ao vivo via `getBoundingClientRect` desde a reforma
# TradeZella Fase 3, 2026-08-07). O balão em si sempre fica ABAIXO das 2
# linhas (ver _construir_hero_gauges_estatico) — pra gauges da linha 1 a
# setinha não alcança visualmente o círculo (fica ~1 linha de distância),
# limitação cosmética conhecida e aceita, não afeta o clique/conteúdo.
_POSICAO_TAIL_GAUGE = {
    'forca': 75, 'contexto': 233, 'medo_ganancia': 391,
    'correlacao': 75, 'big_players': 233, 'vix': 391,
}


def _gauge_clicavel(chave: str, grafico: dcc.Graph) -> html.Div:
    """Envolve um gauge num `html.Div` com `data-gauge` — o clique é
    capturado por delegação de evento em `assets/hero_gauges.js`, não por
    `n_clicks` do Dash (ver comentário acima sobre por que)."""
    return html.Div(grafico, className='gauge-clicavel', **{'data-gauge': chave},
                     style={'cursor': 'pointer'})


# GAUGES DO HERO — reforma TradeZella (Fase 3, 2026-08-07): `gauge_cockpit`
# (arco Plotly desenhado à mão) → `dmc.RingProgress` (anel Mantine nativo,
# transição de preenchimento suave entre valores — o que o Plotly NUNCA
# teve, mesmo antes; era um arco redesenhado do zero a cada tick). Casca
# estática (`_construir_hero_gauges_estatico`) com os slots SEMPRE
# presentes no DOM — visibilidade (gauge tem dado ainda ou não) vira
# `style.display`, nunca add/remove de `children`, então o wrapper nunca é
# recriado e o clique delegado (`.gauge-clicavel`/`assets/hero_gauges.js`,
# ZERO mudança de JS) e a transição do anel sobrevivem ao tick de 1s. Só
# valores (seções do anel + texto central) trocam via
# `atualizar_hero_gauges_valores`. Ver plano
# `C:\Users\jesue\.claude\plans\frolicking-jumping-pascal.md`.
#
# 2026-08-19: VIX entrou como 6º gauge (`indice_vix.py`); o gauge de
# regime de correlação (que já tinha sido o 6º antes) SAIU da fileira a
# pedido do Jesué — o Alinhamento de Médias já tem seção própria dedicada
# (`_construir_alinhamento_medias_estatico`), o gauge redundante aqui só
# confundia (raramente visível, "não tem [esse gauge], veja o print"). A
# lógica de classificação (`correlacao_ativos.classificar_regime_
# correlacao`) continua viva, só não alimenta mais um velocímetro do
# Hero. 2 fileiras de 3 (LINHA1/LINHA2) em vez de 1 fileira de 6, mesmo
# motivo — a fileira única ficava larga demais.
_GAUGE_SLUGS_LINHA1 = ('forca', 'contexto', 'medo_ganancia')
_GAUGE_SLUGS_LINHA2 = ('correlacao', 'big_players', 'vix')
_GAUGE_SLUGS = _GAUGE_SLUGS_LINHA1 + _GAUGE_SLUGS_LINHA2
_NOME_GAUGE = {
    'forca': 'FORÇA', 'contexto': 'CONTEXTO', 'medo_ganancia': 'MEDO/GANÂNCIA',
    'correlacao': 'CORRELAÇÃO', 'big_players': 'BIG PLAYERS', 'vix': 'VIX',
}
_GAUGES_SEMPRE_VISIVEIS = ('forca', 'contexto')  # os outros 4 dependem de dado disponível


def _gauge_shell(chave: str) -> html.Div:
    """Casca estática de 1 gauge — `dmc.RingProgress` com id estável
    (`gauge-{chave}` pras seções, `gauge-{chave}-sub` pro texto central),
    preenchidos por `atualizar_hero_gauges_valores`. Mantém EXATAMENTE o
    wrapper que `assets/hero_gauges.js` já espera (`className=
    'gauge-clicavel'`, `data-gauge`).

    Fix de fonte não encaixando (2026-08-19, bug real reportado com print:
    textos longos como 'C 52% · V 48%' ou 'Configuração Invertida'
    estouravam o círculo — não havia NENHUMA proteção de largura/quebra no
    label). `maxWidth` trava a largura útil do anel (150px - 2×14px de
    thickness ≈ 122px, com folga), `whiteSpace:'normal'`+`wordBreak`
    permite quebrar em 2 linhas em vez de vazar, fonte um pouco menor
    (13px→12px). Corrigido UMA VEZ aqui (não por gauge) porque todos os
    gauges compartilham exatamente este mesmo componente."""
    visivel = chave in _GAUGES_SEMPRE_VISIVEIS
    return html.Div(
        dmc.RingProgress(
            id=f'gauge-{chave}', size=150, thickness=14, roundCaps=True,
            sections=[{'value': 50, 'color': 'var(--border)'}],
            label=html.Div([
                html.Div('—', id=f'gauge-{chave}-sub', style={
                    'fontSize': '12px', 'fontWeight': '700', 'fontFamily': FONTS['mono'],
                    'textAlign': 'center', 'lineHeight': '1.15',
                    'whiteSpace': 'normal', 'wordBreak': 'break-word', 'overflowWrap': 'anywhere',
                }),
                html.Div(_NOME_GAUGE[chave], style={
                    'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
                    'textAlign': 'center', 'marginTop': '2px',
                }),
            ], style={
                'display': 'flex', 'flexDirection': 'column', 'alignItems': 'center',
                'justifyContent': 'center', 'maxWidth': '104px', 'margin': '0 auto',
            }),
        ),
        id=f'gauge-wrap-{chave}', className='gauge-clicavel', **{'data-gauge': chave},
        style={'cursor': 'pointer', 'display': 'block' if visivel else 'none'},
    )


def _construir_hero_gauges_estatico() -> html.Div:
    """Casca dos 6 gauges (2 fileiras de 3, ver comentário acima de
    `_GAUGE_SLUGS_LINHA1`/`LINHA2`) + placeholder do painel CORRELACIONADOS
    — montada 1x no layout, nunca alvo do tick de 1s. O painel
    CORRELACIONADOS (`hero-correlacionados-conteudo`) fica na fileira 2,
    junto de correlação/big players/vix (os 3 mais "de mercado")— seu
    `children` continua trocando a cada tick, é texto puro sem
    `RingProgress`/animação, recriar é inofensivo (mesmo padrão já usado
    em `price-action-conteudo`)."""
    linha_estilo = {'display': 'flex', 'gap': '8px', 'alignItems': 'center', 'flexWrap': 'wrap'}
    return html.Div([
        html.Div([_gauge_shell(chave) for chave in _GAUGE_SLUGS_LINHA1], style=linha_estilo),
        html.Div(
            [_gauge_shell(chave) for chave in _GAUGE_SLUGS_LINHA2] + [html.Div(id='hero-correlacionados-conteudo')],
            style=linha_estilo,
        ),
    ], style={'display': 'flex', 'flexDirection': 'column', 'gap': '8px'})


def calcular_hero_gauges_valores(m_ativo: dict, ativo: str, indice_mg: dict | None,
                                  correlacao: dict | None, big_players: dict | None,
                                  vix: dict | None = None) -> dict[str, tuple]:
    """Só o CÁLCULO dos 6 gauges (sem componente) — retorna
    `{chave: (sections, sub_texto, visivel)}`, consumido por
    `atualizar_hero_gauges_valores`. `sections` já é a lista PRONTA pro
    `dmc.RingProgress` (normalmente 1 item — `[{'value':pct,'color':cor}]`
    — mas 'big_players' usa 2, ver abaixo). Cores usam `C[...]` (CSS var,
    reativo a tema de graça) em vez do hex literal de `PALETA_GAUGE` — só
    o Plotly antigo precisava de hex resolvido em Python; `dmc.RingProgress`
    aceita `var(--x)` normalmente.

    `m_ativo` já vem calculado pro ativo REALMENTE selecionado (Fase 4,
    2026-08-11 — bug real corrigido: antes recebia `m_win`/`m_wdo` e
    escolhia com `if ativo=='WIN' else m_wdo`, então XAUUSD/EURUSD
    calculava Força/Contexto em cima do WDO por engano). `medo_ganancia`/
    `correlacao`/`big_players` continuam B3-específicos por natureza
    (índice medo/ganância e correlação DI1×WIN×WDO não fazem sentido fora
    de B3) — escondidos (`visivel=False`) quando o ativo selecionado não é
    WIN/WDO, decisão do Jesué. `vix` (2026-08-19) é a EXCEÇÃO: NÃO é
    gateado por `eh_b3` — é um índice global (S&P 500/CBOE), relevante
    pra qualquer ativo selecionado, WIN/WDO ou XAUUSD/EURUSD."""
    eh_b3 = ativo in contas_ativos.ativos_motor()
    sf = m_ativo.get('score_forca', 0.5)
    sc = m_ativo.get('score_contexto', 0.5)
    cor_forca = C['green'] if sf > 0.6 else (C['red'] if sf < 0.4 else C['yellow'])
    cor_ctx   = C['green'] if sc > 0.6 else (C['red'] if sc < 0.4 else C['yellow'])
    label_forca = 'COMPRADORES' if sf > 0.6 else ('VENDEDORES' if sf < 0.4 else 'NEUTRO')
    label_ctx   = 'FAVORÁVEL' if sc > 0.6 else ('DESFAVORÁVEL' if sc < 0.4 else 'NEUTRO')

    vazio = [{'value': 50.0, 'color': C['border']}]
    valores = {
        'forca':    ([{'value': sf * 100, 'color': cor_forca}], label_forca, True),
        'contexto': ([{'value': sc * 100, 'color': cor_ctx}], label_ctx, True),
        'medo_ganancia': (vazio, '—', False),
        'correlacao':    (vazio, '—', False),
        'big_players':   (vazio, '—', False),
        'vix':           (vazio, '—', False),
    }
    if eh_b3 and indice_mg is not None:
        cor_mg = C.get(indice_mg['cor'], C['yellow'])
        valores['medo_ganancia'] = ([{'value': indice_mg['valor'], 'color': cor_mg}], indice_mg['nivel_nome'], True)
    if eh_b3 and correlacao is not None:
        cor_corr = C.get(correlacao['cor'], C['yellow'])
        pct_corr = ((correlacao['alinhamento'] + 1) / 2) * 100
        valores['correlacao'] = ([{'value': pct_corr, 'color': cor_corr}], correlacao['nivel_nome'], True)
        if big_players is not None and big_players.get('tem_dado'):
            # Anel dividido em 2 fatias PROPORCIONAIS — verde=compradores,
            # vermelho=vendedores — em vez de 1 arco só numa cor fixa por
            # limiar de 60% (2026-08-19, pedido do Jesué: "as cores devem
            # ser verde e vermelho representando a proporção e o
            # equilíbrio de forças"). O anel agora É o gráfico de
            # equilíbrio (tipo pizza 2 fatias), não só "quem passou de
            # 60%" — mesmo 52/48 já aparece visualmente como quase-metade
            # verde/quase-metade vermelho, não mais um arco amarelo neutro.
            pct_c = big_players['pct_c']
            pct_v = max(0.0, 100.0 - pct_c)
            valores['big_players'] = (
                [{'value': pct_c, 'color': C['green']}, {'value': pct_v, 'color': C['red']}],
                big_players['lado_dominante'], True,
            )
    if vix is not None:
        cor_vix = C.get(vix['cor'], C['text2'])
        variacao = vix['variacao'] or 0
        seta = '▲' if variacao > 0 else ('▼' if variacao < 0 else '—')
        # Variação % do dia (2026-08-19, pedido do Jesué com print de
        # referência do próprio cTrader: valor + seta + variação %, não só
        # a seta) — `variacao_pct` já vem com o sinal certo de
        # `indice_vix.obter_vix_atual`, ':+.1f' só garante o '+' explícito
        # pro lado positivo (negativo já mostra '-' sozinho).
        pct_variacao_txt = f" {vix['variacao_pct']:+.1f}%" if vix.get('variacao_pct') is not None else ''
        sub_vix = f"{vix['valor']:.1f}% {seta}{pct_variacao_txt}"
        valores['vix'] = ([{'value': vix['pct_gauge'], 'color': cor_vix}], sub_vix, True)
    return valores


def _balao_explicacao_gauge(gauge_selecionado: str) -> html.Div:
    """Balão com "o que indica" / "o que fazer" do velocímetro selecionado,
    com uma seta (2 triângulos CSS empilhados) apontando pro gauge de
    origem. Renderizado pelo callback `renderizar_balao_gauge` — nunca por
    `construir_hero`, ver comentário acima."""
    info = _EXPLICACAO_GAUGES.get(gauge_selecionado) or _EXPLICACAO_GAUGES['forca']
    left_px = _POSICAO_TAIL_GAUGE.get(gauge_selecionado, 100)
    return html.Div([
        html.Div(style={
            'position': 'absolute', 'top': '-8px', 'left': f'{left_px}px', 'transform': 'translateX(-50%)',
            'width': '0', 'height': '0', 'borderLeft': '8px solid transparent',
            'borderRight': '8px solid transparent', 'borderBottom': f'8px solid {C["border"]}',
        }),
        html.Div(style={
            'position': 'absolute', 'top': '-6px', 'left': f'{left_px}px', 'transform': 'translateX(-50%)',
            'width': '0', 'height': '0', 'borderLeft': '7px solid transparent',
            'borderRight': '7px solid transparent', 'borderBottom': f'7px solid {C["bg"]}',
        }),
        html.Div(info['titulo'], style={
            'fontFamily': FONTS['display'], 'fontSize': '12px', 'fontWeight': '700',
            'color': C['gold'], 'marginBottom': '8px',
        }),
        html.Div([
            html.Span('O que indica: ', style={'fontWeight': '700', 'color': C['text']}),
            html.Span(info['indica'], style={'color': C['text2']}),
        ], style={'fontSize': '11px', 'fontFamily': FONTS['body'], 'lineHeight': '1.5', 'marginBottom': '8px'}),
        html.Div([
            html.Span('O que fazer: ', style={'fontWeight': '700', 'color': C['text']}),
            html.Span(info['fazer'], style={'color': C['text2']}),
        ], style={'fontSize': '11px', 'fontFamily': FONTS['body'], 'lineHeight': '1.5'}),
    ], style={
        'position': 'relative', 'marginTop': '24px', 'padding': '16px 20px',
        'background': C['bg'], 'border': f'1px solid {C["border"]}', 'borderRadius': '10px',
    })


def _balao_big_players(resumo: dict | None) -> html.Div:
    """Balão do velocímetro 'Big Players' (Fase 4, 2026-07-21) — ÚNICO
    dinâmico entre os gauges (os outros usam texto estático de
    `_EXPLICACAO_GAUGES`): mostra os 3 fatos + a ação que antes eram 4
    cards numa seção própria (lado dominante/absorção/volume anômalo/o
    que fazer). Mesma moldura visual de `_balao_explicacao_gauge` (seta +
    fundo), conteúdo calculado fresco no clique (ver
    `renderizar_balao_gauge`)."""
    left_px = _POSICAO_TAIL_GAUGE.get('big_players', 233)
    seta = [
        html.Div(style={
            'position': 'absolute', 'top': '-8px', 'left': f'{left_px}px', 'transform': 'translateX(-50%)',
            'width': '0', 'height': '0', 'borderLeft': '8px solid transparent',
            'borderRight': '8px solid transparent', 'borderBottom': f'8px solid {C["border"]}',
        }),
        html.Div(style={
            'position': 'absolute', 'top': '-6px', 'left': f'{left_px}px', 'transform': 'translateX(-50%)',
            'width': '0', 'height': '0', 'borderLeft': '7px solid transparent',
            'borderRight': '7px solid transparent', 'borderBottom': f'7px solid {C["bg"]}',
        }),
    ]
    titulo = html.Div('Big Players — resumo institucional', style={
        'fontFamily': FONTS['display'], 'fontSize': '12px', 'fontWeight': '700',
        'color': C['gold'], 'marginBottom': '8px',
    })
    if not resumo or not resumo.get('tem_dado'):
        corpo = [html.Div(
            resumo.get('mensagem', 'Sem dado suficiente para esta análise.') if resumo else 'Sem dado suficiente para esta análise.',
            style={'fontSize': '11px', 'fontFamily': FONTS['body'], 'color': C['text2'], 'lineHeight': '1.5'},
        )]
    else:
        def _linha(rotulo, texto, cor=None):
            return html.Div([
                html.Span(f'{rotulo}: ', style={'fontWeight': '700', 'color': C['text']}),
                html.Span(texto, style={'color': cor or C['text2']}),
            ], style={'fontSize': '11px', 'fontFamily': FONTS['body'], 'lineHeight': '1.5', 'marginBottom': '6px'})
        corpo = [
            _linha('Lado dominante', f"{resumo['conclusao_lado']} ({resumo['detalhe_lado']})"),
            _linha('Absorção', resumo['absorcao_texto']),
            _linha('Volume', resumo['volume_texto']),
            _linha('O que fazer', resumo['acao_texto'], cor=C.get(resumo['cor_acao'], C['text2'])),
        ]
    return html.Div([*seta, titulo, *corpo], style={
        'position': 'relative', 'marginTop': '24px', 'padding': '16px 20px',
        'background': C['bg'], 'border': f'1px solid {C["border"]}', 'borderRadius': '10px',
    })


# O balão dedicado do gauge de regime de correlação foi removido
# (2026-08-19) junto com ele saindo da fileira do Hero — a classificação
# em si (`correlacao_ativos.classificar_regime_correlacao`) continua viva,
# só não alimenta mais um velocímetro/balão aqui; a leitura do regime mora
# na seção própria "Alinhamento de Médias"
# (`_construir_alinhamento_medias_estatico`, `_corpo_alinhamento_medias`).


def construir_hero(indice_mg: dict | None = None, correlacao: dict | None = None,
                    ativo: str | None = None) -> html.Div:
    """Legendas do hero (texto explicativo abaixo dos gauges) — os 5
    velocímetros em si e o painel CORRELACIONADOS saíram daqui na reforma
    TradeZella (Fase 3, 2026-08-07): ver `_construir_hero_gauges_estatico`/
    `calcular_hero_gauges_valores`/`_painel_correlacionados`, que agora
    vivem fora de `hero-conteudo` (casca estática, não recriada a cada
    tick — necessário pra `dmc.RingProgress` transicionar suave em vez de
    "piscar"). Esta função só monta os parágrafos de legenda, que
    continuam sendo texto puro sem animação — reconstruir a cada tick
    continua inofensivo, mesmo padrão de `price-action-conteudo`.

    `ativo` (Fase 4, 2026-08-11): legendas de Medo/Ganância e correlação
    DI1×WIN×WDO são B3-específicas — escondidas quando XAUUSD/EURUSD
    selecionado, mesma decisão dos gauges (`calcular_hero_gauges_valores`)
    e do painel CORRELACIONADOS (`_painel_correlacionados`)."""
    eh_b3 = ativo is None or ativo in contas_ativos.ativos_motor()
    legendas = []
    if eh_b3 and indice_mg is not None:
        legendas.append(html.Div(
            'Medo/Ganância: índice adaptado (3 fatores só com WIN/WDO — momentum, volatilidade, '
            'dólar x ações — não é o índice oficial da CNN, primeiro palpite não calibrado)',
            style={'fontSize': '11px', 'fontFamily': FONTS['display'], 'color': C['text2'],
                   'marginTop': '2px', 'width': '100%'},
        ))
    if eh_b3 and correlacao is not None:
        legendas.append(html.Div(
            f"DI1FUT×WDOFUT: {correlacao['corr_di_wdo']:+.2f} · DI1FUT×WINFUT: {correlacao['corr_di_win']:+.2f} · "
            f"WDOFUT×WINFUT: {correlacao['corr_wdo_win']:+.2f} "
            f"(Pearson, últimos {correlacao['janela_dias']} pregões) — tese (CORRELAÇÕES.md, professor Igor): "
            f"DI acompanha o WDO, é inverso ao WIN, e dólar×índice também é inverso; quanto mais perto disso, mais "
            f"claro o direcionamento. Exceção real: rally de commodities (minério/petróleo) pode subir o índice "
            f"mesmo com juros/dólar em alta, por causa do peso de Vale/Petro. Primeiro palpite, não calibrado.",
            style={'fontSize': '11px', 'fontFamily': FONTS['display'], 'color': C['text2'],
                   'marginTop': '2px', 'width': '100%'},
        ))
        legendas.append(html.Div([
            html.Span('Faixas do alinhamento: ', style={'color': C['text2']}),
            html.Span('≥0.6 Direcionamento Claro', style={'color': C['green'], 'fontWeight': '700'}),
            html.Span(' · ', style={'color': C['text2']}),
            html.Span('0.2–0.6 Parcial', style={'color': C['yellow'], 'fontWeight': '700'}),
            html.Span(' · ', style={'color': C['text2']}),
            html.Span('-0.2–0.2 Neutra', style={'color': C['text2'], 'fontWeight': '700'}),
            html.Span(' · ', style={'color': C['text2']}),
            html.Span('≤-0.2 Invertida', style={'color': C['red'], 'fontWeight': '700'}),
        ], style={'fontSize': '11px', 'fontFamily': FONTS['display'], 'marginTop': '2px', 'width': '100%'}))
    return html.Div(legendas)


def _painel_correlacionados(cotacoes_correlacionadas: list | None) -> html.Div:
    """Painel CORRELACIONADOS (variação % dos 3 ativos correlacionados) —
    extraído de `construir_hero` na Fase 3 pra ficar na MESMA linha flex
    estática dos gauges (`hero-correlacionados-conteudo`, ver
    `_construir_hero_gauges_estatico`). Setas `▲`/`▼` viraram `DashIconify`
    (regra permanente de 2026-08-01, glifo Unicode como ícone)."""
    if not cotacoes_correlacionadas:
        return html.Div()
    linhas = []
    for cot in cotacoes_correlacionadas:
        var = cot['variacao_pct']
        cor_var = C['green'] if var >= 0 else C['red']
        icone = 'tabler:arrow-up' if var >= 0 else 'tabler:arrow-down'
        linhas.append(html.Div([
            html.Span(cot['label'], style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
            }),
            html.Span([_icone(icone, tamanho=12), f' {var:+.2f}%'], style={
                'fontSize': '12px', 'fontWeight': '700', 'color': cor_var,
                'fontFamily': FONTS['mono'], 'display': 'inline-flex', 'alignItems': 'center', 'gap': '2px',
            }),
        ], style={'display': 'flex', 'justifyContent': 'space-between', 'gap': '14px', 'padding': '3px 0'}))
    return html.Div([
        html.Div('CORRELACIONADOS', style={
            'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
            'letterSpacing': '0.08em', 'marginBottom': '4px',
        }),
        *linhas,
    ], style={'minWidth': '140px', 'padding': '2px 16px', 'borderLeft': f'1px solid {C["border"]}'})


_ORDEM_LEGADO_QUANT_LAB = ['WIN', 'WDO', 'XAUUSD', 'EURUSD']


def _ativos_quant_lab_ordenados(ativos: list[str] | None = None) -> list[str]:
    """Filtro por Carteira (2026-08-18) — substitui os 4 `html.Button`
    hardcoded (WIN/WDO/XAUUSD/EURUSD) por geração dinâmica a partir de
    `contas_ativos.ativos_quant_lab()`. Preserva a ordem visual de sempre
    (`_ORDEM_LEGADO_QUANT_LAB`) pros 4 ativos já conhecidos; qualquer ativo
    novo que ganhe `tem_pipeline_quant_lab=True` no futuro entra depois,
    em ordem alfabética — nunca precisa editar este código de novo.
    `ativos`, se passado, restringe ao subconjunto informado (usado por
    `atualizar_botoes_ativo_quantlab` quando uma Carteira é selecionada)."""
    todos = contas_ativos.ativos_quant_lab()
    if ativos is not None:
        restricao = set(ativos)
        todos = [a for a in todos if a in restricao]
    return sorted(todos, key=lambda a: (
        _ORDEM_LEGADO_QUANT_LAB.index(a) if a in _ORDEM_LEGADO_QUANT_LAB else len(_ORDEM_LEGADO_QUANT_LAB), a,
    ))


def _botoes_ativo_quantlab(ativos: list[str], ativo_atual: str) -> list:
    """Gera a lista de `html.Button` com id pattern-matching
    (`{'type': 'btn-ativo-quantlab', 'index': ativo}`) — substitui os ids
    fixos `btn-win`/`btn-wdo`/`btn-xauusd`/`btn-eurusd`. Só é chamada na
    construção do layout estático e por `atualizar_botoes_ativo_quantlab`
    (troca de Carteira) — NUNCA a partir do clique do próprio botão (ver
    docstring de `construir_hero`/`selecionar_ativo` sobre o gotcha de
    `n_clicks` resetando)."""
    return [
        html.Button(a, id={'type': 'btn-ativo-quantlab', 'index': a}, n_clicks=0,
                    className='btn-ativo', style=_estilo_botao_ativo(a, ativo_atual))
        for a in ativos
    ]


def _estilo_botao_ativo(nome: str, ativo_atual: str) -> dict:
    """Estilo do botão seletor de ativo (WIN/WDO) dado o ativo selecionado.
    Reutilizado tanto no layout estático do cabeçalho quanto no callback
    dedicado `atualizar_estilo_ativo_selecionado` — o `html.Button` em si
    nunca é recriado, só o `style` muda (ver docstring de `construir_hero`
    sobre por que isso é obrigatório). Movido do hero pro cabeçalho fixo em
    2026-07-15 — fica visível em qualquer aba, não só no Quant Lab."""
    ativo_flag = (ativo_atual == nome)
    base = {
        'padding': '4px 14px', 'borderRadius': '6px',
        'cursor': 'pointer', 'fontFamily': FONTS['display'],
        'fontSize': '12px', 'fontWeight': '700',
        'transition': 'transform 0.08s ease, background 0.15s ease',
        'background': C['green'] if ativo_flag else C['panel'],
        'color': C['bg'] if ativo_flag else C['text2'],
        'border': f'1px solid {C["green"] if nome == "WIN" else C["border"]}',
    }
    return base


def _botao_toggle_sr(id_botao: str) -> html.Button:
    """Ícone de olho sobreposto no canto do gráfico — mostra/oculta as
    linhas de S/R desenhadas (ver store-sr-visivel e a função
    `desenharNiveisSR` em assets/lwchart.js)."""
    return html.Button(_icone('tabler:eye', tamanho=14), id=id_botao, type='button', n_clicks=0,
                        title='Mostrar/ocultar níveis de S/R no gráfico',
                        style={
                            'position': 'absolute', 'top': '8px', 'right': '8px',
                            'width': '26px', 'height': '24px', 'fontSize': '14px',
                            'lineHeight': '24px', 'cursor': 'pointer', 'zIndex': '2',
                            'background': C['panel'], 'color': C['text'],
                            'border': f'1px solid {C["border"]}', 'borderRadius': '6px',
                            'padding': '0',
                        })


def _botao_toggle_mme21(id_botao: str) -> html.Button:
    """Ícone de olho da MME21 — mesmo padrão de `_botao_toggle_sr`, só que
    posicionado à esquerda dele (right: 38px em vez de 8px) pra não
    sobrepor no mesmo canto do gráfico."""
    return html.Button(_icone('tabler:eye', tamanho=14), id=id_botao, type='button', n_clicks=0,
                        title='Mostrar/ocultar MME21 no gráfico',
                        style={
                            'position': 'absolute', 'top': '8px', 'right': '38px',
                            'width': '26px', 'height': '24px', 'fontSize': '14px',
                            'lineHeight': '24px', 'cursor': 'pointer', 'zIndex': '2',
                            'background': C['panel'], 'color': 'var(--mme21)',
                            'border': f'1px solid {C["border"]}', 'borderRadius': '6px',
                            'padding': '0',
                        })


def _botao_reset_zoom(id_botao: str) -> html.Button:
    """Botão "voltar ao zoom padrão" — o zoom/pan manual do usuário agora
    sobrevive ao refresh de 30s (ver window.SQ_CHART.atualizarCandlesCompletos
    em assets/lwchart.js), então precisa de uma saída explícita quando ele
    quiser voltar à visão padrão (fitContent). Puro DOM via classe
    `.btn-reset-zoom` (wireBotaoResetZoom em assets/lwchart.js) — sem
    round-trip Dash, mesma ideia dos botões da barra de Traçados."""
    return html.Button(_icone('tabler:refresh', tamanho=14), id=id_botao, type='button', n_clicks=0,
                        className='btn-reset-zoom',
                        title='Voltar ao zoom padrão',
                        style={
                            'position': 'absolute', 'top': '8px', 'right': '68px',
                            'width': '26px', 'height': '24px', 'fontSize': '14px',
                            'lineHeight': '24px', 'cursor': 'pointer', 'zIndex': '2',
                            'background': C['panel'], 'color': C['text'],
                            'border': f'1px solid {C["border"]}', 'borderRadius': '6px',
                            'padding': '0',
                        })


# MARKET VIEW — reforma TradeZella (Fase 2, 2026-08-07): a casca visual
# (5 dmc.Card, ids estáveis) mora estática no layout
# (`_construir_market_view_estatico`, montada 1x), nunca recriada pelo tick
# de 1s — só os valores-folha (número/conclusão/detalhe/cor) trocam a cada
# tick, via `atualizar_market_view_valores` (Output de leaf props, nunca
# `children` do Card). Isso evita a animação de entrada (`.tz-card`
# fade-in) reiniciar a cada segundo — ver
# `C:\Users\jesue\.claude\plans\frolicking-jumping-pascal.md`.
_MARKET_VIEW_SLUGS = ('qm', 'vol', 'bu', 'dp', 'jan')
_MARKET_VIEW_TITULOS = {
    'qm': 'Quem Manda', 'vol': 'Volatilidade', 'bu': 'Build-up',
    'dp': 'Double Pressure', 'jan': 'Janela',
}


def _card_mv_shell(slug: str) -> dmc.Card:
    """Casca estática de 1 card do Market View — só o título é fixo; número/
    conclusão/detalhe/cor da borda são preenchidos por
    `atualizar_market_view_valores` via id estável (`mv-{slug}-*`)."""
    return dmc.Card([
        dmc.Text(_MARKET_VIEW_TITULOS[slug], size='xs', c=C['text2'], tt='uppercase',
                  style={'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '6px'}),
        dmc.Text('—', id=f'mv-{slug}-numero', fw=700,
                  style={'fontSize': '20px', 'fontFamily': FONTS['mono'], 'lineHeight': '1.2'}),
        dmc.Text('', id=f'mv-{slug}-conclusao',
                  style={'fontSize': '12px', 'fontFamily': FONTS['display'], 'marginTop': '4px'}),
        dmc.Text('', id=f'mv-{slug}-detalhe', c=C['text2'],
                  style={'fontSize': '11px', 'fontFamily': FONTS['display'], 'marginTop': '2px'}),
    ], id=f'mv-card-{slug}', className='tz-card', withBorder=True, radius='md', p='sm',
       style={'borderLeft': f'3px solid {C["text2"]}', 'minWidth': '160px'})


def _construir_market_view_estatico() -> html.Div:
    """Casca do bloco inteiro — montada 1x no layout (ver `painel-quantlab`),
    nunca alvo do tick de 1s."""
    cards = [_card_mv_shell(slug) for slug in _MARKET_VIEW_SLUGS]
    return html.Div([
        secao('MARKET VIEW'),
        html.Div(cards, style={
            'display': 'grid', 'gridTemplateColumns': 'repeat(auto-fit, minmax(160px, 1fr))', 'gap': '10px',
        }),
    ])


def calcular_market_view_valores(m: dict) -> dict[str, tuple]:
    """Só o CÁLCULO do Market View (sem HTML) — retorna
    `{slug: (numero, conclusao, detalhe, cor)}`, consumido por
    `atualizar_market_view_valores` pra preencher a casca estática acima.
    Mesma lógica de sempre, só sem construir árvore de componente."""
    tem_fluxo     = m.get('tem_fluxo', False)
    delta_acum    = m.get('delta_acum')
    razao         = m.get('razao_agressao')
    janela_n      = m.get('janela_fluxo_n', 0)
    fluxo_periodo = m.get('fluxo_periodo', '—')

    # --- CARD 1: QUEM MANDA (fluxo)
    if tem_fluxo and delta_acum is not None and razao is not None:
        pct_c = round(razao * 100)
        pct_v = 100 - pct_c
        delta_sinal = '+' if delta_acum >= 0 else ''

        if pct_c > 55:
            numero_qm = f'C {pct_c}% · V {pct_v}%'
            conclusao_qm = 'Compradores dominam o fluxo'
            cor_qm = C['green']
        elif pct_v > 55:
            numero_qm = f'V {pct_v}% · C {pct_c}%'
            conclusao_qm = 'Vendedores dominam o fluxo'
            cor_qm = C['red']
        else:
            numero_qm = f'C {pct_c}% · V {pct_v}%'
            conclusao_qm = 'Fluxo disputado — sem dominância'
            cor_qm = C['yellow']

        detalhe_qm = f'Delta {delta_sinal}{delta_acum:,} · {janela_n} candles · {fluxo_periodo}'
    else:
        numero_qm = '—'
        conclusao_qm = 'Tick não disponível neste período'
        detalhe_qm = 'Fluxo calculado só onde há dado de tick'
        cor_qm = C['text2']

    # Card "Tendência" removido do Market View (Modo Aprendizagem.txt,
    # 2026-07-20) — a leitura de tendência agora mora na seção "Rastreador
    # de Tendência" (ver construir_rastreador_tendencia/
    # analisar_rastreador_tendencia em metricas.py), logo abaixo desta.
    # `m['tendencia']`/`m['fase']`/`m['saude']` continuam computados (usados
    # em outros lugares, ex: o `tendencia` passado pro Rastreador) — só o
    # CARD nesta tela some.

    # --- CARD 3: VOLATILIDADE
    amp_rel = m.get('amp_dia_atr', np.nan)
    atr_val = m.get('atr', np.nan)
    def _nan(v): return isinstance(v, float) and np.isnan(v)

    if not _nan(amp_rel):
        if amp_rel >= 1.5:
            numero_vol = f'{amp_rel:.1f}× ATR'
            conclusao_vol = 'Volatilidade alta — amplitude acima do normal'
            cor_vol = C['yellow']
        elif amp_rel <= 0.7:
            numero_vol = f'{amp_rel:.1f}× ATR'
            conclusao_vol = 'Volatilidade baixa — mercado comprimido'
            cor_vol = C['text2']
        else:
            numero_vol = f'{amp_rel:.1f}× ATR'
            conclusao_vol = 'Volatilidade normal'
            cor_vol = C['green']
        atr_str = f'ATR: {_fmt(atr_val, 0)} pts' if not _nan(atr_val) else ''
        detalhe_vol = f'{atr_str} · amplitude do dia vs. média 14 candles'
    else:
        numero_vol, conclusao_vol, detalhe_vol, cor_vol = '—', 'Calculando...', '', C['text2']

    # --- CARD 4: BUILD-UP
    if m.get('buildup_ativo'):
        dur = m.get('buildup_duracao', 0)
        pct = m.get('buildup_pct_atr', np.nan)
        numero_bu = f'{dur} candles'
        conclusao_bu = 'Compressão ativa — tensão acumulando'
        detalhe_bu = f'Amplitude {pct:.0%} do ATR · janela de 8 candles' if not _nan(pct) else ''
        cor_bu = C['gold']
    else:
        numero_bu = 'Inativo'
        conclusao_bu = 'Sem compressão detectada'
        detalhe_bu = 'Barras com amplitude normal'
        cor_bu = C['text2']

    # --- CARD 5: DOUBLE PRESSURE
    dp  = m.get('double_pressure', False)
    dpq = str(m.get('dp_qualidade', '—'))
    dps = m.get('dp_streak', 0)
    cor_dp = {'alta': C['green'], 'media': C['yellow'],
              'baixa': C['text2'], 'indefinido': C['text2']}.get(dpq, C['text2'])

    if dp and dps > 0:
        numero_dp = f'{dps} candles'
        mapa_dp = {
            'alta':  'Double pressure alta — fuga com qualidade superior',
            'media': 'Double pressure média — fluxo alinhado com direção',
            'baixa': 'Double pressure fraca — sinal inicial',
        }
        conclusao_dp = mapa_dp.get(dpq, 'Double pressure detectado')
        detalhe_dp = 'Delta e direção do candle alinhados'
    else:
        numero_dp = 'Não detectado'
        conclusao_dp = 'Fluxo sem alinhamento com direção'
        detalhe_dp = ''
        cor_dp = C['text2']

    # --- CARD 6: JANELA DO PREGÃO
    from datetime import time as dtime
    t_atual = datetime.now().time()
    janela_nome = 'Fora do pregão'
    proxima_janela = ''
    # Cadastro editável (`diario_trade.listar_janelas`, substitui
    # `cfg.JANELAS_PREGAO` fixo, 2026-08-04); sem filtro de ativo aqui — este
    # card não recebe o ativo selecionado, mesmo comportamento de antes.
    for _, linha in dt.listar_janelas().iterrows():
        h_i, m_i = map(int, linha['hora_inicio'].split(':'))
        h_f, m_f = map(int, linha['hora_fim'].split(':'))
        if dtime(h_i, m_i) <= t_atual < dtime(h_f, m_f):
            # `linha['nome']` (não `linha['slug']`) — já passa pelo override
            # de `cfg.NOMES_JANELA_DISPLAY` em `listar_janelas` (2026-08-19,
            # des-vinculação de nomenclatura: "prime" exibe "PÓS-ABERTURA"
            # aqui, mesmo o slug interno continuando "prime").
            janela_nome = linha['nome'].upper()
            proxima_janela = f"Vai até {linha['hora_fim']}"
            break

    mapa_janela = {
        'ABERTURA':      'Leilão e spread alto — atenção redobrada',
        'PÓS-ABERTURA':  'Janela de alta atividade — setups mais confiáveis',
        'ALMOCO':        'Melhor janela histórica do Jesué',
        'TARDE':         'Volume reduzindo — setups mais seletivos',
        'FINAL':         'Fechamento de posições — volatilidade errática',
    }
    conclusao_jan = mapa_janela.get(janela_nome, 'Mercado fechado ou fora do pregão')
    hora_atual = datetime.now().strftime('%H:%M')
    detalhe_jan = f'{hora_atual} · {proxima_janela}'

    return {
        'qm':  (numero_qm, conclusao_qm, detalhe_qm, cor_qm),
        'vol': (numero_vol, conclusao_vol, detalhe_vol, cor_vol),
        'bu':  (numero_bu, conclusao_bu, detalhe_bu, cor_bu),
        'dp':  (numero_dp, conclusao_dp, detalhe_dp, cor_dp),
        'jan': (janela_nome, conclusao_jan, detalhe_jan, C['gold']),
    }


# =============================================================================
# BLOCOS DE FORÇA (combustível/aproximação/rejeição) + camada de ação —
# 2026-07-13, ver especificacao_forca_zonas_price_action.md. Módulo-level
# (não fechado sobre nenhum escopo) pra ser reaproveitado tanto por
# _card_nivel_sr (Price Action, dentro de construir_price_action) quanto por
# _card_estudo_tracado (Estudos/Traçados, função top-level) — mesmos dados
# (metricas._extrair_niveis/analisar_tracados), mesma leitura.
# =============================================================================

def _rotulo_bloco(v):
    if pd.isna(v): return None
    if v >= 65: return 'forte'
    if v >= 45: return 'moderado(a)'
    return 'fraco(a)'


_POSTURA_TXT = {
    'favorece_entrada': 'Confluência favorável entre os 3 blocos — favorece considerar entrada.',
    'aguardar_confirmacao': 'Sinal presente, mas incompleto — aguardar confirmação adicional antes de operar.',
    'sinal_fraco': 'Fatores conflitantes entre os blocos, ou zona já desgastada — sinal fraco, operar reduzido se operar.',
    'evitar': 'Fatores predominantemente contrários, ou dados insuficientes — evitar operar nesta zona agora.',
}
_MAGNITUDE_TXT = {
    'curta': 'Combustível baixo — se reagir, espere um movimento curto.',
    'moderada': 'Combustível mediano — se reagir, espere um movimento moderado.',
    'longa': 'Zona ainda fresh (pouco desgastada) — se reagir, há potencial pra um movimento mais longo.',
}
_POSTURA_LABEL = {
    'favorece_entrada': ('FAVORECE ENTRADA', C['green'], C['bg']),
    'aguardar_confirmacao': ('AGUARDAR CONFIRMAÇÃO', C['yellow'], C['bg']),
    'sinal_fraco': ('SINAL FRACO', C['text2'], C['text']),
    'evitar': ('EVITAR', C['red'], C['text']),
}


def _leitura_nivel(nivel: dict, eh_resistencia: bool) -> str:
    """Leitura gerada A PARTIR dos 3 blocos de força desta zona específica
    (2026-07-13) — substitui o texto fixo por tendência+lado que antes
    produzia o MESMO parágrafo pra zonas com toques/idade bem diferentes
    (achado real, ver especificacao_forca_zonas_price_action.md, seção 1 —
    o texto antigo nunca usava `toques` no corpo)."""
    comb, aprox, rej = nivel.get('combustivel_score'), nivel.get('aproximacao_score'), nivel.get('rejeicao_score')
    partes = []
    if not pd.isna(comb):
        partes.append(f'Combustível {_rotulo_bloco(comb)} ({comb:.0f}) — ' + (
            'zona ainda guarda potencial de percurso, pouco desgastada.' if comb >= 55 else
            'zona já consumiu boa parte da liquidez represada (muitos toques/idade).' if comb < 45 else
            'combustível mediano.'))
    if not pd.isna(aprox):
        partes.append(f'Aproximação {_rotulo_bloco(aprox)} ({aprox:.0f}) — ' + (
            'a perna até aqui mostrou convicção (estrutura limpa, sem sinais de exaustão).' if aprox >= 55 else
            'a perna até aqui mostrou sinais de esforço crescente sem resultado — possível exaustão.' if aprox < 45 else
            'aproximação neutra.'))
    if not pd.isna(rej):
        partes.append(f'Rejeição {_rotulo_bloco(rej)} ({rej:.0f}) — ' + (
            'reação decisiva nos toques mais recentes.' if rej >= 55 else
            'reação fraca ou indecisa nos toques mais recentes.' if rej < 45 else
            'reação mediana.'))
    if not partes:
        return 'Dados insuficientes pra decompor a força desta zona ainda.'

    acao = nivel.get('acao') or {}
    postura = acao.get('postura')
    if postura in _POSTURA_TXT:
        partes.append(_POSTURA_TXT[postura])
    if postura in ('favorece_entrada', 'aguardar_confirmacao'):
        mag = _MAGNITUDE_TXT.get(acao.get('magnitude_esperada'))
        if mag:
            partes.append(mag)
    return ' '.join(partes)


def _bloco_scores_html(nivel: dict) -> html.Div:
    """Camada 'dados brutos' dos 3 blocos — números explícitos, não
    escondidos dentro do texto de interpretação (seção 6.1/8 da spec: nada
    de black box)."""
    itens = [('Combustível', nivel.get('combustivel_score')),
             ('Aproximação', nivel.get('aproximacao_score')),
             ('Rejeição', nivel.get('rejeicao_score'))]
    spans = [html.Span(f'{nome} {v:.0f}', style={
        'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['mono'],
        'border': f'1px solid {C["border"]}', 'borderRadius': '4px',
        'padding': '1px 6px', 'marginRight': '4px',
    }) for nome, v in itens if not pd.isna(v)]
    return html.Div(spans, style={'marginBottom': '6px'}) if spans else html.Div()


def _acao_html(nivel: dict, eh_resistencia: bool) -> html.Div:
    """Camada 'ação' (seção 6.3) — postura sempre via regra explícita
    (montar_acao), nunca texto livre; invalidação só aparece quando a
    postura favorece entrada."""
    acao = nivel.get('acao') or {}
    postura = acao.get('postura')
    if postura not in _POSTURA_LABEL:
        return html.Div()
    label, cor_bg, cor_texto = _POSTURA_LABEL[postura]
    partes = [html.Span(label, style={
        'fontSize': '11px', 'fontWeight': '700', 'color': cor_texto,
        'background': cor_bg, 'borderRadius': '4px', 'padding': '2px 6px',
        'marginRight': '6px', 'letterSpacing': '0.05em',
    })]
    mag = acao.get('magnitude_esperada')
    if mag:
        partes.append(html.Span(f'magnitude {mag}', style={
            'fontSize': '11px', 'color': C['text2'], 'marginRight': '8px',
        }))
    alvo = acao.get('alvo_pontos')
    stop = acao.get('stop_pontos')
    if alvo is not None and stop is not None:
        partes.append(html.Span(f'alvo ~{alvo:,.0f}pts · stop ~{stop:,.0f}pts', style={
            'fontSize': '11px', 'color': C['text2'], 'marginRight': '8px', 'fontFamily': FONTS['mono'],
        }))
    inval = acao.get('invalidacao')
    if inval is not None and not pd.isna(inval):
        direcao_txt = 'acima de' if eh_resistencia else 'abaixo de'
        partes.append(html.Span(f'invalida se romper {direcao_txt} {_fmt(inval, 0)}', style={
            'fontSize': '11px', 'color': C['text2'],
        }))
    return html.Div(partes, style={'marginBottom': '6px'})


_ROTULO_SENTIMENTO_NOTICIA = {
    'medo': ('MEDO', 'red', 'tabler:mood-sad'),
    'neutro': ('NEUTRO', 'gray', 'tabler:minus'),
    'ganancia': ('GANÂNCIA', 'green', 'tabler:trending-up'),
}


def _badge_sentimento_noticia(sentimento: dict | None) -> dmc.Badge | html.Div:
    """Badge de sentimento medo/ganância (Bloco 3, score estruturado que o
    próprio Mentor de IA devolve numa linha SENTIMENTO_JSON separada — ver
    `ai_analyst._extrair_sentimento`). `None` quando ainda não gerou hoje
    ou o modelo não devolveu o formato esperado — nunca inventa nível."""
    if not sentimento:
        return html.Div()
    texto, cor, icone = _ROTULO_SENTIMENTO_NOTICIA[sentimento['nivel']]
    return dmc.Badge(f"{texto} {sentimento['intensidade']}", leftSection=_icone(icone, tamanho=11),
                      size='sm', variant='filled', color=cor)


def _conteudo_mentor_noticias(cache: dict | None) -> html.Div:
    """Corpo do bloco Mentor de IA — Notícias do Dia. Mesmo padrão visual
    de `_conteudo_mentor_ia` (skeleton/texto+rodapé), cache/prompt
    próprios (`ai_analyst.carregar_analise_noticias`/
    `gerar_analise_noticias_dia`)."""
    if not cache or not cache.get('texto'):
        return html.Div([
            dmc.Skeleton(height=12, width='90%', mb='xs'),
            dmc.Skeleton(height=12, width='75%', mb='xs'),
            dmc.Skeleton(height=12, width='60%'),
            dmc.Text('Ainda não gerada. Clique em "Gerar leitura de hoje".', size='xs', c='dimmed', mt='sm'),
        ])
    gerado_em = cache.get('gerado_em', '')
    try:
        horario = datetime.fromisoformat(gerado_em).strftime('%d/%m %H:%M')
    except ValueError:
        horario = gerado_em
    return html.Div([
        dcc.Markdown(cache['texto'], style={'fontSize': '14px', 'lineHeight': '1.6'}),
        dmc.Text(f"Gerado em {horario} · {cache.get('modelo_usado', '')} · "
                 f"{cache.get('tokens_usados', 0)} tokens", size='xs', c='dimmed', mt='sm'),
    ])


def _bloco_mentor_noticias() -> dmc.Card:
    """Mentor de IA — Notícias do Dia (2026-08-07, pedido do Jesué depois
    do stop real no payroll de 07/08/2026): leitura consolidada do
    calendário econômico estruturado (Copom/FOMC/NFP/IPCA/PIB + feed
    dinâmico do Forex Factory) — NÃO lê o FinancialJuice (widget é um
    iframe de outra origem, sem como acessar o texto de dentro dele,
    decisão confirmada com Jesué em 2026-08-07). Mesmo padrão de
    `_bloco_mentor_ia` (cache diário, botão nunca recriado pela própria
    callback)."""
    cache = ai_analyst.carregar_analise_noticias()
    hoje = date.today().isoformat()
    ja_gerou_hoje = bool(cache) and cache.get('data') == hoje
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:news', tamanho=18), color='yellow', variant='light', radius='xl', size='lg'),
            dmc.Text('Mentor de IA — Notícias do Dia', size='sm', fw=600),
            html.Div(_badge_sentimento_noticia(cache.get('sentimento') if ja_gerou_hoje else None),
                     id='mentor-noticias-sentimento-badge'),
            dmc.Button(
                'Gerar nova leitura' if ja_gerou_hoje else 'Gerar leitura de hoje',
                id='btn-gerar-mentor-noticias', n_clicks=0, variant='light', color='gray',
                size='xs', radius='xl', ml='auto',
            ),
        ], mb='md'),
        dcc.Loading(
            **ui.PROPS_CARREGAMENTO,
            id='loading-mentor-noticias', custom_spinner=_marca_mini_carregamento(),
            children=html.Div(_conteudo_mentor_noticias(cache), id='mentor-noticias-conteudo'),
        ),
    ], id='card-mentor-noticias', withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'marginBottom': '16px'})


_ROTULO_PICO_REACAO = {'panico': ('PICO DE PÂNICO', 'red', 'tabler:alert-triangle'),
                        'empolgacao': ('PICO DE EMPOLGAÇÃO', 'green', 'tabler:trending-up')}


def _conteudo_reacoes_precos(reacoes: list[dict]) -> html.Div:
    """Corpo do card Reação Real de Preço — 1 linha por evento com janela
    já fechada hoje: variação real medida (pontos), comparação com o
    histórico do mesmo tipo (percentil), e badge de pico quando aplicável
    (ver `calendario_economico.comparar_reacao_historica`)."""
    if not reacoes:
        return dmc.Text('Nenhum evento com janela de reação já fechada hoje ainda.', size='xs', c='dimmed')
    linhas = []
    for r in reacoes:
        comp = r['comparacao']
        cor_var = C['green'] if r['direcao'] == 'alta' else (C['red'] if r['direcao'] == 'baixa' else C['text2'])
        icone_var = 'tabler:arrow-up' if r['direcao'] == 'alta' else ('tabler:arrow-down' if r['direcao'] == 'baixa' else 'tabler:minus')
        detalhe_comp = (f"percentil {comp['percentil']:.0f} vs histórico ({comp['n_amostra']} casos)"
                         if comp['status'] == 'ok' else f"sem base histórica ainda ({comp['n_amostra']}/{cal_eco.MINIMO_AMOSTRA_COMPARACAO} casos)")
        badges = []
        if comp.get('pico') and comp['pico'] in _ROTULO_PICO_REACAO:
            texto_pico, cor_pico, icone_pico = _ROTULO_PICO_REACAO[comp['pico']]
            badges.append(dmc.Badge(texto_pico, leftSection=_icone(icone_pico, tamanho=11),
                                     size='sm', variant='filled', color=cor_pico))
        linhas.append(html.Div([
            dmc.Group([
                dmc.Text(f"{r['ativo']} · {r['nome']}", size='xs', fw=600, style={'flex': '1'}),
                dmc.Text([_icone(icone_var, tamanho=12), f" {r['variacao_pontos']:+.0f} pts"],
                          size='xs', fw=700, style={'color': cor_var, 'display': 'flex', 'alignItems': 'center', 'gap': '2px'}),
            ], justify='space-between', wrap='nowrap'),
            dmc.Group([
                dmc.Text(f"{r['datetime_evento'].strftime('%d/%m %H:%M')} · {detalhe_comp}", size='xs', c='dimmed'),
                *badges,
            ], gap=6, mt=2),
        ], style={'padding': '6px 0', 'borderBottom': f'1px solid {C["border"]}'}))
    return html.Div(linhas)


def _bloco_reacoes_precos() -> dmc.Card:
    """Reação Real de Preço (2026-08-07) — Indicador de Sentimento de
    Notícia, Bloco 1. Mede quanto o WIN/WDO REALMENTE se moveu depois de
    cada evento relevante já ocorrido hoje, comparando com o histórico do
    mesmo tipo — bloco SEPARADO da Surpresa Econômica (FRED, Bloco 2) e
    do Mentor de IA (Bloco 3), pedido explícito do Jesué pra poder
    comparar/achar incongruência entre eles. Botão de backfill roda
    `calendario_economico.backfill_reacoes_estaticas` manualmente (fetch
    real de tick no MT5, pode demorar — nunca automático)."""
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:chart-candle', tamanho=18), color='blue', variant='light', radius='xl', size='lg'),
            dmc.Text('Reação Real de Preço', size='sm', fw=600),
            dmc.Button('Rodar backfill histórico', id='btn-backfill-reacoes', n_clicks=0,
                       variant='light', color='gray', size='xs', radius='xl', ml='auto'),
        ], mb='md'),
        dcc.Loading(
            **ui.PROPS_CARREGAMENTO,
            id='loading-reacoes-precos',
            children=html.Div(_conteudo_reacoes_precos([]), id='reacoes-precos-conteudo'),
        ),
    ], id='card-reacoes-precos', withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'marginBottom': '16px'})


_ROTULO_CLASSIFICACAO_SURPRESA = {
    'acima_do_esperado': ('ACIMA DO ESPERADO', 'green'),
    'abaixo_do_esperado': ('ABAIXO DO ESPERADO', 'red'),
    'dentro_do_esperado': ('DENTRO DO ESPERADO', 'gray'),
}


def _conteudo_surpresa_economica(surpresas: list[dict]) -> html.Div:
    """Corpo do card Surpresa Econômica — Atual (FRED) vs Previsão (Forex
    Factory) por evento mapeado. `classificacao='sem_previsao'` mostra o
    valor Atual mesmo sem poder comparar (nunca esconde dado real só
    porque falta metade da conta)."""
    if not surpresas:
        return dmc.Text('Nenhum evento com valor oficial do FRED disponível ainda hoje.', size='xs', c='dimmed')
    linhas = []
    for s in surpresas:
        if s['classificacao'] == 'sem_previsao':
            detalhe = f"Atual: {s['valor_atual']:g} (sem previsão pra comparar)"
            badge = None
        else:
            texto_class, cor_class = _ROTULO_CLASSIFICACAO_SURPRESA[s['classificacao']]
            detalhe = f"Atual: {s['valor_atual']:g} · Previsão: {s['previsao']:g} · Δ {s['diferenca']:+.1f}"
            badge = dmc.Badge(texto_class, size='sm', variant='filled', color=cor_class)
        linhas.append(html.Div([
            dmc.Group([
                dmc.Text(s['nome'], size='xs', fw=600, style={'flex': '1'}),
                badge if badge else html.Div(),
            ], justify='space-between', wrap='nowrap'),
            dmc.Text(f"{s['datetime_evento'].strftime('%d/%m %H:%M')} · {detalhe} · ref. {s['data_referencia']}",
                      size='xs', c='dimmed', mt=2),
        ], style={'padding': '6px 0', 'borderBottom': f'1px solid {C["border"]}'}))
    return html.Div(linhas)


def _bloco_surpresa_economica() -> dmc.Card:
    """Surpresa Econômica (2026-08-07) — Indicador de Sentimento de
    Notícia, Bloco 2. Valor Atual oficial (FRED, Federal Reserve Bank of
    St. Louis) vs Previsão (Forex Factory) — bloco SEPARADO da Reação Real
    de Preço (Bloco 1) e do Mentor de IA (Bloco 3), pra comparar/achar
    incongruência (pedido do Jesué). Só cobre os 3 tipos mapeados em
    `fred_dados._MAPEAMENTO_FRED_POR_TITULO` (NFP/Desemprego/CPI) — outros
    eventos simplesmente não aparecem aqui, nunca um valor inventado."""
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:building-bank', tamanho=18), color='grape', variant='light', radius='xl', size='lg'),
            dmc.Text('Surpresa Econômica (FRED)', size='sm', fw=600),
        ], mb='md'),
        html.Div(_conteudo_surpresa_economica([]), id='surpresa-economica-conteudo'),
    ], id='card-surpresa-economica', withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'marginBottom': '16px'})


def _bloco_calendario_tradingview() -> dmc.Card:
    """Calendário econômico (TradingView, widget oficial gratuito) — vive
    no Hero agora (2026-08-08, pedido do Jesué: "coloque o calendário do
    trading view na seção hero... junto com os primeiros indicadores"),
    fora da seção NOTÍCIAS (que ficou só com manchetes/análises). Card
    TradeZella normal (tz-card) igual a todo o resto do app — antes esse
    container ficava solto, sem borda/título, quebrando o padrão visual
    (achado revisando o UX a pedido do Jesué). Conteúdo fica VAZIO aqui —
    preenchido 100% client-side por `assets/widgets_mercado.js`, igual ao
    gráfico de Traçados (`lw-chart-tracados`): nenhum Output Python aponta
    pra esse id, então o tick de 1s nunca o recria."""
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:calendar-event', tamanho=18), color='cyan', variant='light', radius='xl', size='lg'),
            dmc.Text('Calendário Econômico', size='sm', fw=600),
        ], mb='md'),
        html.Div(id='tradingview-calendar-container', className='tradingview-widget-container'),
    ], id='card-calendario-tradingview', withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'flex': '1', 'minWidth': '380px'})


def _bloco_manchetes_financialjuice() -> dmc.Card:
    """Manchetes em destaque (FinancialJuice, widget oficial, em inglês —
    tradução não é viável de dentro de um script/iframe de outra origem,
    decisão confirmada com Jesué em 2026-08-07). Card TradeZella normal
    (tz-card), mesmo motivo de `_bloco_calendario_tradingview` — antes
    ficava num `html.Div` solto, sem borda/título. Conteúdo fica VAZIO
    aqui — preenchido 100% client-side por `assets/widgets_mercado.js`.

    `flex: '1'` (no Card) + `flex: '1'` no container do widget: dentro da
    coluna direita da grade (ver `_construir_secao_mercado_externo`), esse
    card estica pra fechar QUALQUER vão vazio até a base da coluna
    esquerda (mais alta, 4 cards) — pedido do Jesué, 2026-08-12: "estenda
    o bloco das manchetes para fechar o espaço vazio". O JS mede a altura
    final já esticada (`getBoundingClientRect`) e manda pro widget do
    FinancialJuice — a lib deles não aceita '100%', só px fixo."""
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:speakerphone', tamanho=18), color='orange', variant='light', radius='xl', size='lg'),
            dmc.Text('Manchetes em Destaque (FinancialJuice)', size='sm', fw=600),
        ], mb='md'),
        html.Div(id='financialjuice-news-widget-container', style={'flex': '1', 'minHeight': '400px'}),
    ], id='card-financialjuice-noticias', withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'display': 'flex', 'flexDirection': 'column', 'flex': '1'})


def _construir_secao_mercado_externo() -> html.Div:
    """NOTÍCIAS do dia: News Impact/Próximo Evento, Reação Real de Preço
    (Bloco 1), Surpresa Econômica/FRED (Bloco 2), Mentor de IA — Notícias
    (Bloco 3) e manchetes em destaque (FinancialJuice). O calendário do
    TradingView saiu daqui em 2026-08-08 e foi pro Hero (ver
    `_bloco_calendario_tradingview`) — essa seção ficou só com
    manchetes/análises, pedido do Jesué de trazer pra "acima do market
    view" (antes ficava no fim do Quant Lab, abaixo até de Price Action)."""
    # News Impact do dia — casca estática (ids fixos), valores vêm de
    # atualizar_news_impact_dia (interval-slow, 30s — é um agregado do DIA
    # inteiro, não precisa da cadência de 1s do resto do Quant Lab).
    # Cabeçalho ícone+título e radius/p 'lg' alinhados aos demais cards da
    # seção (revisão de formatação, 2026-08-08 — antes usavam 'md' e um
    # rótulo maiúsculo solto em vez do padrão ícone+título).
    card_impacto_dia = dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:gauge', tamanho=18), color='red', variant='light', radius='xl', size='lg'),
            dmc.Text('Impacto do Dia', size='sm', fw=600),
            dmc.Badge('—', id='news-impact-nivel-badge', size='lg', radius='sm', ml='auto'),
        ], mb='md'),
        dmc.Text('Calculando...', id='news-impact-recomendacao', size='sm'),
        dmc.Group(id='news-impact-dias-especiais', gap=6, mt=10),
    ], id='news-impact-card', className='tz-card', withBorder=True, shadow='sm', radius='lg', p='lg')
    card_proximo_evento = dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:clock', tamanho=18), color='teal', variant='light', radius='xl', size='lg'),
            dmc.Text('Próximo Evento', size='sm', fw=600),
            dmc.Badge('—', id='proximo-evento-impacto-badge', size='sm', ml='auto'),
        ], mb='md'),
        dmc.Text('—', id='proximo-evento-nome', fw=700, size='sm'),
        dmc.Text('—', id='proximo-evento-importancia', size='xs', c=C['text2'], mt=2),
        dmc.Text('—', id='proximo-evento-tempo', size='xs', c=C['text2'], mt=2),
    ], id='proximo-evento-card', className='tz-card', withBorder=True, shadow='sm', radius='lg', p='lg')

    return html.Div([
        secao('NOTÍCIAS'),
        # Grade de 2 colunas de VERDADE (CSS Grid, não 2 flex-rows
        # empilhadas) — 2026-08-12, pedido do Jesué: as duas linhas
        # (Impacto/Próximo Evento e Reação-Surpresa-Mentor/Manchetes)
        # tinham larguras de coluna DIFERENTES entre si (flex:2/flex:1
        # numa linha, flex:1/maxWidth fixo na outra), então as bordas dos
        # cards não alinhavam verticalmente. Com um único grid pai (`1fr`
        # + coluna direita fixa) os dois "grid items" (coluna esquerda e
        # coluna direita, cada um um `html.Div` empilhando seus cards) usam
        # exatamente a mesma largura de coluna em toda a seção — alinhado
        # por construção, não por coincidência de valores.
        # `alignItems: 'stretch'` (padrão do Grid) faz a coluna direita
        # esticar até a altura da esquerda (mais alta, 4 cards); dentro
        # dela, Manchetes (`flex: '1'`, ver `_bloco_manchetes_
        # financialjuice`) consome todo esse espaço extra em vez de deixar
        # vão vazio depois do card — fecha o espaço vazio que sobrava
        # abaixo do widget.
        html.Div([
            html.Div([
                card_impacto_dia,
                _bloco_reacoes_precos(),
                _bloco_surpresa_economica(),
                _bloco_mentor_noticias(),
            ], style={'display': 'flex', 'flexDirection': 'column', 'gap': '16px'}),
            html.Div([
                card_proximo_evento,
                _bloco_manchetes_financialjuice(),
            ], style={'display': 'flex', 'flexDirection': 'column', 'gap': '16px'}),
        ], style={
            'display': 'grid', 'gridTemplateColumns': 'minmax(0, 1fr) 420px',
            'gap': '16px',
        }),
    ], style={'marginTop': '24px'})


def construir_price_action(df: pd.DataFrame, m: dict, expandidos: dict = None) -> html.Div:
    """
    Bloco de preço atual + sinais táticos independentes do detector
    automático de zonas (desativado — Modo Aprendizagem.txt, 2026-07-20).
    Fundido na mesma seção que os Estudos de Traçados (ver
    construir_estudos_tracados) — o "PRICE ACTION" de hoje é: preço atual/
    tendência + pivô imediato/em formação aqui, seguido da análise completa
    de cada linha desenhada manualmente.

    Pivô imediato (último fundo/topo CONFIRMADO, ainda do lado certo do
    preço — calcular_pivo_imediato em features.py) e pivô em formação
    (candidato ainda sem confirmação — detectar_pivo_em_formacao) são
    primitivas independentes do antigo ranking de zonas — continuam
    computadas e exibidas mesmo com o detector de zonas desligado.
    """
    expandidos = expandidos or {}
    preco = m.get('preco', np.nan)
    preco_fmt = _fmt(preco, 0)

    tend   = m.get('tendencia') or '—'
    fase   = m.get('fase') or '—'
    saude  = m.get('saude') or '—'
    candle = str(m.get('tipo_candle', '—')).replace('_', ' ').title()


    def _card_pivo_imediato(pivo: dict, eh_resistencia: bool) -> html.Div:
        """Card discreto (borda tracejada) pro pivô imediato — ver docstring da função pai."""
        cor = C['red'] if eh_resistencia else C['green']
        label = 'Topo em formação' if eh_resistencia else 'Fundo em formação'
        return html.Div([
            html.Span(f'{label}: ', style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
            }),
            html.Span(_fmt(pivo['preco'], 0), style={
                'fontSize': '14px', 'fontWeight': '700',
                'fontFamily': FONTS['mono'], 'color': cor,
            }),
            html.Span(f'  · {pivo["idade"]} candles atrás · 1º toque, sem reteste', style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
            }),
        ], style={
            'background': C['bg'], 'border': f'1px dashed {C["border"]}',
            'borderRadius': '8px', 'padding': '8px 12px', 'marginBottom': '10px',
        })

    def _card_pivo_em_formacao(pivo: dict, eh_resistencia: bool) -> html.Div:
        """Card discreto (borda pontilhada) pro candidato a topo/fundo AINDA
        sem confirmação — distinto de `_card_pivo_imediato` (que só mostra
        pivôs JÁ confirmados). Responde "esse preço extremo (ex.: mínima do
        dia) já é um fundo validado, ou ainda está esperando confirmação?"
        (achado real 2026-07-13 — ver features.detectar_pivo_em_formacao)."""
        cor = C['red'] if eh_resistencia else C['green']
        label = 'Topo em formação' if eh_resistencia else 'Fundo em formação'
        confirmadas, faltam = pivo['confirmadas'], pivo['faltam']
        oposto = 'menores' if eh_resistencia else 'maiores'
        return html.Div([
            html.Span(f'{label}: ', style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
            }),
            html.Span(_fmt(pivo['preco'], 0), style={
                'fontSize': '14px', 'fontWeight': '700',
                'fontFamily': FONTS['mono'], 'color': cor,
            }),
            html.Span('  AINDA SEM CONFIRMAÇÃO', style={
                'fontSize': '11px', 'fontWeight': '700', 'color': C['bg'],
                'background': C['yellow'], 'borderRadius': '4px', 'padding': '1px 6px',
                'letterSpacing': '0.05em', 'marginLeft': '4px',
            }),
            html.Div(
                f'{confirmadas} de {confirmadas + faltam} candles de confirmação — faltam {faltam} '
                f'candle{"s" if faltam != 1 else ""} com máxima e mínima {oposto} pra virar '
                f'{"topo" if eh_resistencia else "fundo"} validado.',
                style={'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'], 'marginTop': '4px'},
            ),
        ], style={
            'background': C['bg'], 'border': f'1px dotted {C["border"]}',
            'borderRadius': '8px', 'padding': '8px 12px', 'marginBottom': '10px',
        })

    # Bloco de preço atual
    cor_candle = C['green'] if 'alta' in str(m.get('tipo_candle','')) or 'comprador' in str(m.get('tipo_candle','')) else C['red']
    bloco_preco = html.Div([
        html.Div([
            html.Div('PREÇO ATUAL', style={
                'fontSize': '11px', 'color': C['text2'],
                'fontFamily': FONTS['display'], 'letterSpacing': '0.08em',
                'marginBottom': '4px',
            }),
            html.Div(preco_fmt, style={
                'fontSize': '32px', 'fontWeight': '700',
                'fontFamily': FONTS['mono'], 'color': C['text'],
            }),
            html.Div(candle, style={
                'fontSize': '14px', 'color': cor_candle,
                'fontFamily': FONTS['display'], 'marginTop': '4px',
            }),
        ], style={'flex': '1'}),
        html.Div([
            html.Div('TENDÊNCIA', style={
                'fontSize': '11px', 'color': C['text2'],
                'fontFamily': FONTS['display'], 'letterSpacing': '0.08em',
                'marginBottom': '4px',
            }),
            html.Div(tend.upper(), style={
                'fontSize': '20px', 'fontWeight': '700',
                'fontFamily': FONTS['mono'],
                'color': C['green'] if tend=='alta' else (C['red'] if tend=='baixa' else C['yellow']),
            }),
            html.Div(f'{fase} · {saude}', style={
                'fontSize': '12px', 'color': C['text2'],
                'fontFamily': FONTS['display'], 'marginTop': '2px',
            }),
        ], style={'flex': '1'}),
    ], style={
        'display': 'flex', 'gap': '24px',
        'background': C['panel'], 'border': f'1px solid {C["border"]}',
        'boxShadow': 'var(--shadow-card)',
        'borderRadius': '12px', 'padding': '20px',
        'marginBottom': '12px',
    })

    # Zonas de S/R AUTOMÁTICAS removidas (Modo Aprendizagem.txt, 2026-07-20)
    # — o motor não sugere mais S/R sozinho, a análise completa agora mora
    # nos cards de Estudos (ver construir_estudos_tracados/
    # metricas.analisar_tracados), fundidos nesta mesma seção. Aqui sobram
    # só os 2 sinais táticos independentes do detector de zonas: pivô
    # imediato (último topo/fundo já CONFIRMADO) e pivô em formação (ainda
    # sem confirmação) — nenhum dos dois depende de zona auto-detectada.
    cards_resistencia = []
    cards_suporte = []

    pivo_acima = m.get('pivo_imediato_acima')
    if pivo_acima:
        cards_resistencia.append(_card_pivo_imediato(pivo_acima, eh_resistencia=True))
    pivo_abaixo = m.get('pivo_imediato_abaixo')
    if pivo_abaixo:
        cards_suporte.append(_card_pivo_imediato(pivo_abaixo, eh_resistencia=False))

    pivo_formacao_acima = m.get('pivo_em_formacao_acima')
    if pivo_formacao_acima:
        cards_resistencia.append(_card_pivo_em_formacao(pivo_formacao_acima, eh_resistencia=True))
    pivo_formacao_abaixo = m.get('pivo_em_formacao_abaixo')
    if pivo_formacao_abaixo:
        cards_suporte.append(_card_pivo_em_formacao(pivo_formacao_abaixo, eh_resistencia=False))

    if not cards_resistencia:
        cards_resistencia = [html.Div('Nenhum pivô tático acima do preço no momento.',
                                       style={'color': C['text2'], 'fontSize': '12px'})]
    if not cards_suporte:
        cards_suporte = [html.Div('Nenhum pivô tático abaixo do preço no momento.',
                                   style={'color': C['text2'], 'fontSize': '12px'})]

    return html.Div([
        bloco_preco,
        html.Div([
            html.Div(cards_resistencia),
            html.Div(cards_suporte),
        ], style={
            'display': 'grid',
            'gridTemplateColumns': '1fr 1fr',
            'gap': '12px',
        }),
    ])


def analisar_big_players_resumo(df: pd.DataFrame) -> dict:
    """
    Big Players Footprints — condensado num único resumo (Fase 4, Modo
    Aprendizagem, 2026-07-21) pro velocímetro do hero, ao lado de
    Correlacionados. Antes era uma seção própria (~200 linhas, 4 cards) —
    Jesué: "não teve nenhuma relevância pra mim até agora. Vamos
    desativar por enquanto. Resuma... em um indicador só". Mesma lógica
    de análise de sempre (lado dominante/absorção/volume anômalo/ação),
    só devolvendo um dict em vez de renderizar 4 cards — o velocímetro
    mostra o % do lado dominante, os outros 3 fatos + a ação ficam no
    balão explicativo ao clicar (`_balao_big_players`, mesmo padrão de
    clique dos outros gauges).
    """
    vazio = {'tem_dado': False, 'mensagem': 'Sem dados.'}
    if df is None or df.empty:
        return vazio

    # Trabalha com os últimos N candles (snapshot de análise, 5 pregões)
    snap = df.tail(cfg.JANELA_SNAPSHOT_CURTO_PRAZO).copy().reset_index(drop=True)
    tem_fluxo = (snap['fluxo_disponivel'] == True) if 'fluxo_disponivel' in snap.columns else pd.Series([False]*len(snap))
    snap_fluxo = snap[tem_fluxo].reset_index(drop=True)

    if snap_fluxo.empty:
        return {
            'tem_dado': False,
            'mensagem': (
                'Fluxo de tick não disponível neste período. A análise de big players '
                'requer dado de tick — disponível apenas para os contratos mais recentes.'
            ),
        }

    # -------------------------------------------------------------------------
    # ANÁLISE 1 — LADO DOMINANTE (últimos 20 candles com fluxo)
    # -------------------------------------------------------------------------
    ultimos_fluxo = snap_fluxo.tail(20)
    vol_c = pd.to_numeric(ultimos_fluxo.get('vol_comprador', pd.Series([0]*len(ultimos_fluxo))), errors='coerce').fillna(0)
    vol_v = pd.to_numeric(ultimos_fluxo.get('vol_vendedor',  pd.Series([0]*len(ultimos_fluxo))), errors='coerce').fillna(0)
    delta_col = pd.to_numeric(ultimos_fluxo.get('delta', pd.Series([0]*len(ultimos_fluxo))), errors='coerce').fillna(0)

    total_c = vol_c.sum()
    total_v = vol_v.sum()
    total   = total_c + total_v
    delta_acum = delta_col.sum()

    if total > 0:
        pct_c = round(total_c / total * 100)
        pct_v = 100 - pct_c
    else:
        pct_c = pct_v = 50

    # Detecta se há divergência: candles de alta com delta negativo (absorção de venda)
    # ou candles de baixa com delta positivo (absorção de compra)
    dir_col = pd.to_numeric(ultimos_fluxo.get('direcao_candle', pd.Series([0]*len(ultimos_fluxo))), errors='coerce').fillna(0)
    divergencias = ((dir_col == 1) & (delta_col < 0)) | ((dir_col == -1) & (delta_col > 0))
    n_diverg = divergencias.sum()
    pct_diverg = round(n_diverg / len(ultimos_fluxo) * 100) if len(ultimos_fluxo) > 0 else 0

    if pct_c > 60:
        lado_dominante = f'Compradores {pct_c}%'
        conclusao_lado = 'Agressão compradora dominante — demanda real acima da oferta'
        cor_lado = 'green'
    elif pct_v > 60:
        lado_dominante = f'Vendedores {pct_v}%'
        conclusao_lado = 'Agressão vendedora dominante — pressão de venda real'
        cor_lado = 'red'
    else:
        lado_dominante = f'C {pct_c}% · V {pct_v}%'
        conclusao_lado = 'Mercado equilibrado — sem dominância clara de um lado'
        cor_lado = 'yellow'

    detalhe_lado = (f'Delta acum: {int(delta_acum):+,} · {len(ultimos_fluxo)} candles com tick · '
                    f'{pct_diverg}% de divergência candle/delta')

    # -------------------------------------------------------------------------
    # ANÁLISE 2 — ABSORÇÃO (sinal de big player comprando/vendendo contra o movimento)
    # -------------------------------------------------------------------------
    # Absorção: candles de baixa mas compradores agredindo (big player comprando na queda)
    # ou candles de alta mas vendedores agredindo (big player vendendo na alta)
    absorcao_compra  = ((dir_col == -1) & (delta_col > 0)).sum()  # compra em queda
    absorcao_venda   = ((dir_col == 1)  & (delta_col < 0)).sum()  # venda em alta
    total_candles_f  = len(ultimos_fluxo)

    if absorcao_compra > total_candles_f * 0.3:
        absorcao_texto = f'Absorção compradora detectada ({absorcao_compra} candles) — big player comprando na queda'
    elif absorcao_venda > total_candles_f * 0.3:
        absorcao_texto = f'Absorção vendedora detectada ({absorcao_venda} candles) — distribuição em alta'
    else:
        absorcao_texto = f'Sem sinal claro de absorção institucional (compra: {absorcao_compra} · venda: {absorcao_venda} candles)'

    # -------------------------------------------------------------------------
    # ANÁLISE 3 — CANDLES DE MAIOR VOLUME (possíveis negócios grandes)
    # -------------------------------------------------------------------------
    # Usa snap_fluxo completo (500 candles) para detectar outliers de volume
    # vol_c e vol_v acima vieram de ultimos_fluxo (20 candles) — recalcula aqui
    vol_c_full = pd.to_numeric(snap_fluxo.get('vol_comprador', pd.Series([0]*len(snap_fluxo))), errors='coerce').fillna(0)
    vol_v_full = pd.to_numeric(snap_fluxo.get('vol_vendedor',  pd.Series([0]*len(snap_fluxo))), errors='coerce').fillna(0)
    vol_total_col = (vol_c_full + vol_v_full)

    if not vol_total_col.empty and vol_total_col.sum() > 0:
        media_vol = vol_total_col.mean()
        std_vol   = vol_total_col.std()
        mascara   = (vol_total_col > (media_vol + 2 * std_vol)).values  # numpy array evita IndexingError
        outliers  = snap_fluxo[mascara].tail(3)

        if not outliers.empty:
            ultimo_outlier = outliers.iloc[-1]
            preco_ol = ultimo_outlier.get('close', '—')
            delta_ol = int(pd.to_numeric(ultimo_outlier.get('delta', 0), errors='coerce') or 0)
            dt_ol    = pd.to_datetime(ultimo_outlier.get('datetime', '')).strftime('%H:%M') if pd.notna(ultimo_outlier.get('datetime')) else '—'
            lado_ol  = 'comprador' if delta_ol > 0 else 'vendedor'

            volume_texto = (f'Volume anômalo detectado às {dt_ol} em {_fmt(preco_ol, 0)} — delta {delta_ol:+,} '
                            f'(lado {lado_ol} dominou), {int(mascara.sum())} eventos acima de 2σ')
        else:
            volume_texto = f'Volume distribuído normalmente — sem eventos institucionais óbvios (média {_fmt(media_vol)})'
    else:
        volume_texto = 'Sem dado de tick suficiente para detectar anomalias de volume'

    # -------------------------------------------------------------------------
    # ANÁLISE 4 — O QUE FAZER COM ESSA INFORMAÇÃO
    # -------------------------------------------------------------------------
    # Leitura consolidada acionável
    if pct_c > 60 and absorcao_compra > total_candles_f * 0.2:
        acao = 'Compradores dominam e absorvem a venda — cenário favorável para longs em S'
        cor_acao = 'green'
    elif pct_v > 60 and absorcao_venda > total_candles_f * 0.2:
        acao = 'Vendedores dominam e distribuem em alta — cenário favorável para shorts em R'
        cor_acao = 'red'
    elif n_diverg > total_candles_f * 0.4:
        acao = f'Alta divergência candle/delta ({pct_diverg}%) — mercado em transição, aguardar definição'
        cor_acao = 'yellow'
    else:
        acao = 'Fluxo sem sinal direcional claro — aguardar setup com confluência de S/R e tendência'
        cor_acao = 'text2'

    return {
        'tem_dado': True,
        'pct_c': pct_c, 'pct_v': pct_v,
        'lado_dominante': lado_dominante, 'conclusao_lado': conclusao_lado, 'cor_lado': cor_lado,
        'detalhe_lado': detalhe_lado,
        'absorcao_texto': absorcao_texto,
        'volume_texto': volume_texto,
        'acao_texto': acao, 'cor_acao': cor_acao,
    }


_ROTULOS_RASTREADOR = {
    'maior': 'Tendência Maior (5 pregões)',
    'media': 'Tendência Média (2 pregões)',
    'menor': 'Tendência Menor (1 pregão)',
    'micro': 'Tendência Micro',
    'atual': 'Tendência Atual (21 candles)',
}
_TIERS_RASTREADOR = ('maior', 'media', 'menor', 'micro', 'atual')


_COR_TENDENCIA_TIER = {'alta': 'green', 'baixa': 'red', 'lateral': 'text2'}
_ICONE_TENDENCIA_TIER = {'alta': 'tabler:arrow-up', 'baixa': 'tabler:arrow-down', 'lateral': 'tabler:minus'}
_TEXTO_TENDENCIA_TIER = {'alta': 'ALTA', 'baixa': 'BAIXA', 'lateral': 'LATERAL'}


# RASTREADOR DE TENDÊNCIA — reforma TradeZella (Fase 2, 2026-08-07): mesmo
# padrão casca/valor do Market View acima. Os 5 cards de tier (Maior/Média/
# Menor/Micro/Atual) são casca estática (`_construir_rastreador_estatico`)
# com corpo-folha por id (`tier-{nivel}-corpo`); o card da MME21 tem
# variação estrutural real (sem-dado/lateral/normal, ver `_corpo_mme21`) —
# fica numa casca (`dmc.Card`) estática própria, só o `children` do corpo
# INTERNO (`mme21-corpo`) troca a cada tick, nunca o Card em si, então a
# animação de entrada não repete.

def _card_tier_shell(nivel: str) -> dmc.Card:
    """Casca estática de 1 tier — só o rótulo é fixo; `tier-{nivel}-corpo`
    é preenchido por `atualizar_rastreador_valores`."""
    return dmc.Card([
        dmc.Text(_ROTULOS_RASTREADOR[nivel], size='xs', c=C['gold'], tt='uppercase', fw=600,
                  style={'letterSpacing': '0.06em', 'fontFamily': FONTS['display'], 'marginBottom': '8px'}),
        html.Div('Sem dado suficiente ainda.', id=f'tier-{nivel}-corpo',
                  style={'color': C['text2'], 'fontFamily': FONTS['body'], 'fontSize': '12px'}),
    ], id=f'tier-card-{nivel}', className='tz-card', withBorder=True, radius='md', p='md')


def _corpo_tier_tendencia(tier: dict) -> html.Div | str:
    """Só o CÁLCULO do corpo de 1 tier (ícone+texto+cor OU fallback) —
    substitui `_LABEL_TENDENCIA_TIER` (glifos Unicode ▲▼—) por
    `DashIconify`, regra permanente de 2026-08-01."""
    tend = (tier or {}).get('tendencia')
    if not tend:
        return 'Sem dado suficiente ainda.'
    return html.Div([
        _icone(_ICONE_TENDENCIA_TIER.get(tend, 'tabler:minus'), tamanho=14),
        f' {_TEXTO_TENDENCIA_TIER.get(tend, tend.upper())}',
    ], style={
        'fontSize': '16px', 'fontWeight': '700', 'color': C[_COR_TENDENCIA_TIER.get(tend, 'text2')],
        'letterSpacing': '0.04em', 'display': 'flex', 'alignItems': 'center', 'gap': '4px',
    })


def _construir_rastreador_estatico() -> html.Div:
    """Casca do bloco RASTREADOR DE TENDÊNCIA (5 tiers + MME21) — montada
    1x no layout, nunca alvo do tick de 1s. O Alinhamento de Médias NÃO
    mora mais aqui dentro (ver `_construir_alinhamento_medias_estatico`)
    — 2026-08-13, pedido do Jesué: "crie uma divisão... precisa ficar
    claro que são métodos diferentes". Vira uma seção própria (com o
    mesmo `secao()` de título+linha que separa RASTREADOR DE TENDÊNCIA/
    PRICE ACTION/ESTUDOS entre si), não mais um card dentro desta."""
    tiers_grid = html.Div([_card_tier_shell(nivel) for nivel in _TIERS_RASTREADOR], style={
        'display': 'grid', 'gridTemplateColumns': 'repeat(auto-fit, minmax(160px, 1fr))', 'gap': '10px',
        'marginBottom': '12px',
    })
    # Card externo (`dmc.Card`) é 100% estático, nunca alvo de Output —
    # só o `html.Div` interno (`mme21-corpo`) troca de `children` a cada
    # tick, pra garantir (sem depender de como o React reconcilia listas)
    # que o Card nunca é recriado e a animação de entrada nunca repete.
    mme21_shell = dmc.Card(
        html.Div(_corpo_mme21(None), id='mme21-corpo'),
        className='tz-card', withBorder=True, radius='md', p='md',
    )
    return html.Div([tiers_grid, mme21_shell])


def _construir_alinhamento_medias_estatico() -> dmc.Card:
    """Casca do ALINHAMENTO DE MÉDIAS — seção própria, separada de
    RASTREADOR DE TENDÊNCIA (2026-08-13, ver comentário de
    `_construir_rastreador_estatico`). Gráfico dedicado
    (`lw-chart-alinhamento`) — instância PRÓPRIA do Lightweight Charts,
    separada do Price Action/Traçados (pedido: "merece um gráfico
    exclusivo pra visualização do setup"), sem ferramenta de desenho, só
    candles + as 5 médias (ver criarChart/initCharts em
    assets/lwchart.js)."""
    return dmc.Card([
        html.Div([
            html.Div(id='lw-chart-alinhamento', style={'width': '100%', 'height': '100%'}),
            _botao_reset_zoom('btn-reset-zoom-alinhamento'),
        ], style={
            'height': '320px', 'marginBottom': '12px', 'position': 'relative',
            'background': C['bg'], 'border': f'1px solid {C["border"]}',
            'borderRadius': '10px',
        }),
        html.Div(_corpo_alinhamento_medias(None, None), id='alinhamento-medias-corpo'),
    ], className='tz-card', withBorder=True, radius='md', p='md')


def calcular_rastreador_valores(analises: dict, padrao_alinhamento: dict | None = None,
                                 regime_correlacao: dict | None = None,
                                 pivo_oculto: dict | None = None) -> dict:
    """Só o CÁLCULO do Rastreador (sem casca) — retorna
    `{'tiers': {nivel: corpo}, 'mme21': corpo, 'alinhamento_medias': corpo}`,
    consumido por `atualizar_market_view_rastreador_valores`.
    `padrao_alinhamento`/`regime_correlacao`/`pivo_oculto` são
    independentes de `analises` (MME21) de propósito — setups diferentes,
    calculados por caminhos diferentes."""
    orientacao = metricas.orientacao_entrada_alinhamento(padrao_alinhamento, regime_correlacao)
    alinhamento_medias_corpo = _corpo_alinhamento_medias(padrao_alinhamento, orientacao, pivo_oculto)
    if not analises:
        vazio = 'Sem dado suficiente pra calcular a MME21 ainda.'
        return {'tiers': {nivel: vazio for nivel in _TIERS_RASTREADOR}, 'mme21': _corpo_mme21(None),
                'alinhamento_medias': alinhamento_medias_corpo}
    tiers = analises.get('tiers') or {}
    return {
        'tiers': {nivel: _corpo_tier_tendencia(tiers.get(nivel)) for nivel in _TIERS_RASTREADOR},
        'mme21': _corpo_mme21(analises.get('mme21')),
        'alinhamento_medias': alinhamento_medias_corpo,
    }


def _corpo_mme21(analise: dict) -> list:
    """Corpo (lista de filhos) do card ÚNICO da MME21 — toques/força/
    probabilidade/leitura na sua própria janela natural (`cfg.
    JANELA_RESPEITO_MME21`), doutrina de sempre (nunca operar em mercado
    lateral). Retorna só os FILHOS (não o `dmc.Card` em si — esse é
    estático, ver `_construir_rastreador_estatico`), porque a estrutura
    interna varia (sem-dado/lateral/normal) mas o card animado por fora
    não deve recriar a cada tick."""
    _rotulo = html.Div('MME21 (EMA 21)', style={
        'fontSize': '11px', 'color': C['gold'], 'fontFamily': FONTS['display'],
        'fontWeight': '600', 'textTransform': 'uppercase', 'letterSpacing': '0.06em',
        'marginBottom': '8px',
    })

    if not analise or analise.get('linha_atual') is None:
        return [_rotulo, html.Div(
            'Sem dado suficiente pra calcular a MME21 ainda.',
            style={'color': C['text2'], 'fontFamily': FONTS['body']},
        )]

    linha_atual = analise['linha_atual']
    numero = html.Div(f'{linha_atual:,.0f}', style={
        'fontSize': '26px', 'fontWeight': '700', 'fontFamily': FONTS['mono'], 'color': C['text'],
        'marginBottom': '10px',
    })

    if not analise.get('operavel', True):
        return [
            _rotulo, numero,
            html.Div(_texto_com_icone('tabler:alert-triangle', 'MERCADO LATERAL', tamanho=14), style={
                'fontSize': '14px', 'fontWeight': '700', 'color': C['bg'],
                'background': C['yellow'], 'padding': '6px 10px', 'borderRadius': '6px',
                'marginBottom': '10px', 'letterSpacing': '0.05em', 'display': 'inline-flex',
                'alignItems': 'center', 'gap': '4px',
            }),
            html.Div(analise.get('mensagem') or 'MME21 não deve ser operada em mercado lateral.', style={
                'fontSize': '14px', 'color': C['text'], 'fontFamily': FONTS['body'],
                'lineHeight': '1.5',
            }),
        ]

    tipo = analise.get('tipo', 'suporte')
    eh_suporte = (tipo == 'suporte')
    cor = C['green'] if eh_suporte else C['red']
    prob = analise.get('prob_bounce', 50.0)
    toques = analise.get('toques', 0)
    janela = analise.get('janela', cfg.JANELA_RESPEITO_MME21)
    forte = analise.get('forte', False)
    violado = analise.get('violado', False)

    badges = []
    if forte:
        badges.append(html.Span('MME21 FORTE', style={
            'fontSize': '11px', 'fontWeight': '700', 'color': C['bg'],
            'background': C['gold'], 'borderRadius': '4px',
            'padding': '2px 8px', 'marginRight': '6px', 'letterSpacing': '0.05em',
        }))
    if violado:
        badges.append(html.Span('VIOLADA', style={
            'fontSize': '11px', 'fontWeight': '700', 'color': '#fff',
            'background': C['red'], 'borderRadius': '4px',
            'padding': '2px 8px', 'marginRight': '6px', 'letterSpacing': '0.05em',
        }))

    if violado:
        leitura = (f'MME21 rompida — perdeu o papel de {"suporte" if eh_suporte else "resistência"} '
                   f'nos últimos {janela} candles. Não é referência confiável enquanto durar o rompimento.')
    elif toques == 0:
        leitura = (f'Preço não testou a MME21 nos últimos {janela} candles — sem toques recentes '
                   f'pra confirmar se ela seria respeitada.')
    elif forte:
        leitura = (f'MME21 testada e respeitada nos últimos {janela} candles — considerar como '
                   f'{"suporte" if eh_suporte else "resistência"} dinâmica em dia de tendência, '
                   f'nunca em mercado lateral.')
    else:
        leitura = (f'MME21 tocada {toques}x nos últimos {janela} candles, ainda sem confirmação forte — '
                   f'acompanhar antes de considerar como referência operacional.')

    return [
        _rotulo, numero,
        html.Div(tipo.upper(), style={
            'fontSize': '12px', 'color': cor, 'fontFamily': FONTS['display'],
            'fontWeight': '700', 'letterSpacing': '0.05em', 'marginBottom': '8px',
        }),
        html.Div(badges, style={'marginBottom': '8px'}) if badges else html.Div(),
        html.Div(f'{toques} toque{"s" if toques != 1 else ""} nos últimos {janela} candles', style={
            'fontSize': '14px', 'color': C['text2'], 'fontFamily': FONTS['display'], 'marginBottom': '6px',
        }),
        html.Div(f'Probabilidade: {prob:.0f}% bounce · {100-prob:.0f}% rompimento', style={
            'fontSize': '14px', 'fontWeight': '600', 'color': cor,
            'fontFamily': FONTS['display'], 'marginBottom': '8px',
        }),
        html.Div(leitura, style={
            'fontSize': '14px', 'color': C['text'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.5', 'borderLeft': f'3px solid {cor}', 'paddingLeft': '10px',
        }),
    ]


_NOME_MEDIA_ALINHAMENTO_LABEL = {'mme9': 'MME9', 'vwap': 'VWAP', 'mma20': 'MMA20', 'mme9_15m': 'MME9-15m'}


def _corpo_pivo_oculto(pivo: dict | None) -> list:
    """Sub-bloco do PIVÔ OCULTO dentro do card do Alinhamento de Médias —
    padrão INDEPENDENTE da Confluência 1/2 (médias ALINHADAS, não
    cruzando, + candle de estrela cadente/martelo lido como CONTINUAÇÃO).
    Só texto — sem preço/gráfico, mesmo princípio de
    `_corpo_alinhamento_medias`."""
    titulo = html.Div('PIVÔ OCULTO', style={
        'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
        'fontWeight': '700', 'textTransform': 'uppercase', 'letterSpacing': '0.06em',
        'marginTop': '12px', 'marginBottom': '6px', 'borderTop': f'1px solid {C["border"]}', 'paddingTop': '10px',
    })
    if not pivo or not pivo.get('tem_dado'):
        return [titulo, html.Div(
            (pivo or {}).get('mensagem') or 'Sem dado suficiente ainda.',
            style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body']},
        )]
    if not pivo.get('valido'):
        return [titulo, html.Div(
            pivo.get('motivo') or 'Sem sinal agora.',
            style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body']},
        )]
    cor = C['green'] if pivo['direcao'] == 'alta' else C['red']
    stop_str = f"{pivo['stop_pontos']:.0f} pts" if pivo.get('stop_pontos') else '—'
    return [
        titulo,
        html.Span(f"{'COMPRA' if pivo['direcao'] == 'alta' else 'VENDA'} — {pivo['tipo_candle'].replace('_', ' ').upper()}",
                   style={
                       'fontSize': '11px', 'fontWeight': '700', 'color': C['bg'], 'background': cor,
                       'borderRadius': '4px', 'padding': '2px 8px', 'letterSpacing': '0.05em',
                   }),
        html.Div(pivo['texto'], style={
            'fontSize': '14px', 'color': C['text'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.5', 'borderLeft': f'3px solid {cor}', 'paddingLeft': '10px', 'marginTop': '6px',
        }),
        html.Div(f'Preço de entrada: {pivo["preco_entrada"]:,.0f} · Stop fixo: {stop_str}', style={
            'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['mono'], 'marginTop': '4px',
        }),
    ]


def _corpo_alinhamento_medias(padrao: dict | None, orientacao: dict | None, pivo_oculto: dict | None = None) -> list:
    """Corpo do card do ALINHAMENTO DE MÉDIAS (ver
    metricas.analisar_alinhamento_medias/orientacao_entrada_alinhamento) —
    3º card do RASTREADOR DE TENDÊNCIA, setup PRÓPRIO e visualmente
    separado da MME21 acima (pedido explícito do Jesué: "é um setup
    diferente da MME21 que usamos... deixe tudo bem segmentado"). Mesmo
    princípio de `_corpo_mme21` — card externo estático (ver
    `_construir_rastreador_estatico`), só o corpo troca a cada tick."""
    _rotulo = html.Div('ALINHAMENTO DE MÉDIAS (+ MME9-15m)', style={
        'fontSize': '11px', 'color': C['gold'], 'fontFamily': FONTS['display'],
        'fontWeight': '600', 'textTransform': 'uppercase', 'letterSpacing': '0.06em',
        'marginBottom': '8px',
    })
    if not padrao or not padrao.get('tem_dado'):
        msg = (padrao or {}).get('mensagem') or 'Sem dado suficiente pra calcular o alinhamento de médias ainda.'
        return [_rotulo, html.Div(msg, style={'color': C['text2'], 'fontFamily': FONTS['body']})]

    direcao = padrao['direcao_candle']
    cor_direcao = C['green'] if direcao == 'alta' else (C['red'] if direcao == 'baixa' else C['text2'])
    label_direcao = {'alta': 'CANDLE DE ALTA', 'baixa': 'CANDLE DE BAIXA', 'doji': 'CANDLE NEUTRO'}.get(direcao, '—')

    # Rótulos AUTOEXPLICATIVOS (2026-08-13, pedido do Jesué: "o usuário não
    # assistiu a aula, o sistema precisa ser auto explicativo") — antes
    # mostrava "EXEMPLO 1/2/3/4 — VÁLIDO/INVÁLIDO", jargão que só fazia
    # sentido pra quem tinha o contexto de origem. `exemplo` (1 ou 2, ver
    # metricas.analisar_alinhamento_medias) continua existindo só
    # internamente — vira "confluência forte" (4 médias + MMA200 a favor)
    # vs "confluência parcial" (3 médias) no texto exibido.
    badges = []
    if padrao['valido']:
        rotulo_valido = ('PADRÃO VÁLIDO — CONFLUÊNCIA FORTE (4 médias + MMA200 a favor)' if padrao['exemplo'] == 1
                          else 'PADRÃO VÁLIDO — CONFLUÊNCIA PARCIAL (3 médias)')
        badges.append(html.Span(rotulo_valido, style={
            'fontSize': '11px', 'fontWeight': '700', 'color': C['bg'], 'background': C['green'],
            'borderRadius': '4px', 'padding': '2px 8px', 'marginRight': '6px', 'letterSpacing': '0.05em',
        }))
    else:
        badges.append(html.Span('PADRÃO INVÁLIDO — SEM CONFLUÊNCIA DE MÉDIAS', style={
            'fontSize': '11px', 'fontWeight': '700', 'color': '#fff', 'background': C['red'],
            'borderRadius': '4px', 'padding': '2px 8px', 'marginRight': '6px', 'letterSpacing': '0.05em',
        }))
    if padrao.get('simetria'):
        badges.append(html.Span('VENDA — REGRA POR SIMETRIA (não ensinada em detalhe)', style={
            'fontSize': '11px', 'fontWeight': '700', 'color': C['bg'], 'background': C['yellow'],
            'borderRadius': '4px', 'padding': '2px 8px', 'letterSpacing': '0.05em',
        }))

    # Fase 3.7 (2026-08-26): o glifo cru foi trocado por ícone Tabler —
    # último caso de emoji em string de UI do arquivo. Os demais glifos que
    # sobraram no código estão todos em COMENTÁRIO/docstring, descrevendo
    # história ("era um emoji X até 2026-08-03"), e ficam de propósito: são
    # registro, não interface.
    legenda_medias = html.Div([
        'Médias que cruzam o candle-gatilho (',
        _icone('tabler:check', 11, C['green']),
        ' passou pelo range do candle):',
    ], style={
        'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['body'],
        'marginBottom': '4px', 'display': 'flex', 'alignItems': 'center', 'gap': '3px',
    })
    linhas_medias = html.Div([
        html.Span([
            html.Span(f'{_NOME_MEDIA_ALINHAMENTO_LABEL[nome]} ', style={'fontWeight': '700', 'color': C['text']}),
            _icone('tabler:check' if cruzou else 'tabler:x', tamanho=12),
        ], style={
            'display': 'inline-flex', 'alignItems': 'center', 'gap': '2px', 'marginRight': '12px',
            'color': C['green'] if cruzou else C['text2'], 'fontSize': '12px', 'fontFamily': FONTS['display'],
        })
        for nome, cruzou in padrao['cortando'].items()
    ], style={'marginBottom': '8px'})

    if padrao['valido']:
        leitura = orientacao['texto'] if orientacao else 'Padrão válido — sem leitura de correlação disponível ainda.'
        cor_leitura = C['red'] if (orientacao and orientacao['acao'] == 'evitar') else (
            C['text2'] if (orientacao and orientacao['acao'] == 'sem_entrada') else C['green'])
    else:
        leitura = padrao.get('motivo_invalido') or 'Padrão inválido — evitar operar este setup agora.'
        cor_leitura = C['text2']

    return [
        _rotulo,
        html.Div(label_direcao, style={
            'fontSize': '20px', 'fontWeight': '700', 'color': cor_direcao,
            'fontFamily': FONTS['mono'], 'marginBottom': '8px',
        }),
        html.Div(badges, style={'marginBottom': '8px'}),
        legenda_medias,
        linhas_medias,
        html.Div(leitura, style={
            'fontSize': '14px', 'color': C['text'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.5', 'borderLeft': f'3px solid {cor_leitura}', 'paddingLeft': '10px',
        }),
        *([html.Div(orientacao['gerenciamento'], style={
            'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.4', 'marginTop': '6px', 'fontStyle': 'italic',
        })] if orientacao and orientacao.get('gerenciamento') else []),
        *_corpo_pivo_oculto(pivo_oculto),
    ]


def _linha_toque_html(d: dict) -> html.Div:
    """Uma linha da timeline expandida de toques — data/hora, qualidade do
    pivô (forte/fraco) e rejeição, formato compacto."""
    return html.Div(
        f"{_fmt_ts(d['timestamp'])} — toque {d['tipo_pivo']} em {d['preco']:,.0f} "
        f"(rejeição {d['rejeicao']*100:.0f}%)",
        style={'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['mono'],
               'padding': '1px 0'},
    )


def _card_estudo_tracado(analise: dict, expandido: bool = False) -> html.Div:
    """Um card por traçado manual — mesma linguagem de
    `construir_rastreador_tendencia`, mais um botão de apagar. Badge FORTE
    e leitura vêm do REGIME ATUAL (`metricas.montar_regime`), não mais do
    agregado do histórico inteiro — achado real (2026-07-13): níveis
    dentro de uma consolidação longa vinham sempre "FORTE" contando toques
    fracos (1 candle de confirmação) espalhados por meses. Mostra também a
    narrativa de bipolaridade quando o traçado coincide com uma zona do
    motor automático que já reverteu de papel (`cruzamento_automatico`)."""
    tipo = analise.get('tipo', 'suporte')
    eh_suporte = (tipo == 'suporte')
    cor = C['green'] if eh_suporte else C['red']
    prob = analise.get('prob_bounce', 50.0)
    violado = analise.get('violado', False)
    janela = analise.get('janela', 0)

    regime = analise.get('regime') or {
        'tem_divisao': False, 'fronteira_timestamp': None,
        'regime_atual': {'toques': analise.get('toques', 0), 'toques_fortes': 0,
                          'forte': analise.get('forte', False), 'detalhes': []},
        'regime_antigo': None,
    }
    atual = regime['regime_atual']
    antigo = regime['regime_antigo']
    forte = atual['forte']
    toques_total = atual['toques'] + (antigo['toques'] if antigo else 0)

    badges = []
    if forte:
        badges.append(dmc.Badge('FORTE', size='sm', radius='sm', mr=6, style={
            'color': C['bg'], 'background': C['gold'], 'letterSpacing': '0.05em',
        }))
    if violado:
        badges.append(dmc.Badge('VIOLADO', size='sm', radius='sm', mr=6, style={
            'color': '#fff', 'background': C['red'], 'letterSpacing': '0.05em',
        }))

    cruzamento = analise.get('cruzamento_automatico')
    bip = cruzamento.get('bipolar') if cruzamento else None
    narrativa_bipolar = None
    # Diferente de _card_nivel_sr (Price Action): ali o gate em 'espelho'
    # evita duplicar a badge "ZONA ESPELHO" já mostrada no card da zona
    # ANTIGA. Aqui não existe card da zona antiga — o traçado é um preço
    # isolado — então QUALQUER bipolaridade encontrada (origem ou espelho)
    # já é a informação nova que falta mostrar. `localizar_zona_automatica`
    # hoje só casa pelo zona_min/zona_max da zona ORIGINAL (mesma faixa da
    # espelho, herdada), então `papel_no_cruzamento` vem sempre 'origem'
    # pra um traçado — exigir 'espelho' aqui nunca disparava (bug real,
    # corrigido 2026-07-13).
    if bip:
        badges.append(dmc.Badge('REVERSÃO DE PAPEL', size='sm', radius='sm', mr=6, style={
            'color': '#fff', 'background': C['blue'], 'letterSpacing': '0.05em',
        }))
        papel_antigo = 'resistência' if eh_suporte else 'suporte'
        narrativa_bipolar = (
            f'Esta região era {papel_antigo} até romper em {_fmt_ts(bip["timestamp_rompimento"])} '
            f'— reteste confirmado às {_fmt_ts(bip["timestamp_reteste"])}, hoje atua como {tipo}.'
        )

    if violado:
        leitura = (f'Nível rompido — perdeu o papel de {"suporte" if eh_suporte else "resistência"} '
                   f'no histórico analisado.')
    elif regime['tem_divisao']:
        fronteira_fmt = _fmt_ts(regime['fronteira_timestamp'])
        if forte:
            leitura = (f'Testado {atual["toques"]}x e respeitado no regime atual (desde {fronteira_fmt}) '
                       f'— mesma doutrina do S/R automático ({"suporte" if eh_suporte else "resistência"} estrutural).')
        elif atual['toques'] == 0:
            if antigo and antigo['toques']:
                leitura = (f'Sem toque ainda no regime atual (desde {fronteira_fmt}). Havia '
                           f'{antigo["toques"]} toques num regime anterior, mas isso não conta pra '
                           f'doutrina de nível estrutural — o comportamento do mercado mudou aqui.')
            else:
                leitura = f'Sem toque registrado desde {fronteira_fmt} — sem histórico recente pra confirmar.'
        else:
            leitura = (f'Tocado {atual["toques"]}x no regime atual (desde {fronteira_fmt}), ainda sem '
                       f'confirmação forte — acompanhar antes de considerar operacional.')
    elif atual['toques'] == 0:
        leitura = 'Ainda sem toque registrado nesse nível — sem histórico pra confirmar se seria respeitado.'
    elif forte:
        leitura = (f'Testado {atual["toques"]}x e respeitado — mesma doutrina do S/R automático '
                   f'({"suporte" if eh_suporte else "resistência"} estrutural).')
    else:
        leitura = f'Tocado {atual["toques"]}x, ainda sem confirmação forte — acompanhar antes de considerar operacional.'

    corpo_timeline = []
    if toques_total:
        corpo_timeline.append(html.Button(
            [_icone('tabler:chevron-down' if expandido else 'tabler:chevron-right', tamanho=12),
             f' Ver histórico de toques ({toques_total})'],
            id={'type': 'timeline-toggle', 'index': analise['id_tracado']}, n_clicks=0,
            style={'background': 'transparent', 'border': 'none', 'color': C['text2'],
                   'fontSize': '11px', 'cursor': 'pointer', 'padding': '4px 0', 'textAlign': 'left',
                   'display': 'inline-flex', 'alignItems': 'center', 'gap': '2px'},
        ))
        if expandido:
            if atual['detalhes']:
                corpo_timeline.append(html.Div('REGIME ATUAL', style={
                    'fontSize': '11px', 'fontWeight': '700', 'color': C['text2'],
                    'letterSpacing': '0.06em', 'marginTop': '6px',
                }))
                corpo_timeline += [_linha_toque_html(d) for d in atual['detalhes']]
            if antigo and antigo['detalhes']:
                corpo_timeline.append(html.Div('REGIME ANTERIOR', style={
                    'fontSize': '11px', 'fontWeight': '700', 'color': C['text2'],
                    'letterSpacing': '0.06em', 'marginTop': '8px',
                }))
                corpo_timeline += [_linha_toque_html(d) for d in antigo['detalhes']]

    return html.Div([
        html.Div([
            html.Div([
                html.Div(f"{analise['linha_atual']:,.0f}", style={
                    'fontSize': '22px', 'fontWeight': '700', 'fontFamily': FONTS['mono'], 'color': cor,
                }),
                html.Div(tipo.upper(), style={
                    'fontSize': '11px', 'color': cor, 'fontFamily': FONTS['display'],
                    'fontWeight': '700', 'letterSpacing': '0.05em',
                }),
            ], style={'flex': '1'}),
            html.Button(_icone('tabler:trash', tamanho=14), id={'type': 'del-tracado', 'index': analise['id_tracado']},
                        n_clicks=0, title='Remover traçado', style={
                            'background': 'transparent', 'border': f'1px solid {C["border"]}',
                            'borderRadius': '6px', 'color': C['text2'], 'cursor': 'pointer',
                            'padding': '4px 10px', 'fontSize': '14px',
                        }),
        ], style={'display': 'flex', 'alignItems': 'flex-start', 'marginBottom': '10px'}),
        html.Div(badges, style={'marginBottom': '8px'}) if badges else html.Div(),
        html.Div(f'{toques_total} toque{"s" if toques_total != 1 else ""} no histórico analisado ({janela} candles)', style={
            'fontSize': '14px', 'color': C['text2'], 'fontFamily': FONTS['display'], 'marginBottom': '6px',
        }),
        html.Div(f'Probabilidade: {prob:.0f}% bounce · {100-prob:.0f}% rompimento', style={
            'fontSize': '14px', 'fontWeight': '600', 'color': cor,
            'fontFamily': FONTS['display'], 'marginBottom': '8px',
        }),
        _bloco_scores_html(analise),
        html.Div(narrativa_bipolar, style={
            'fontSize': '12px', 'color': C['blue'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.4', 'marginBottom': '8px',
        }) if narrativa_bipolar else html.Div(),
        html.Div(leitura, style={
            'fontSize': '14px', 'color': C['text'], 'fontFamily': FONTS['body'],
            'lineHeight': '1.5', 'borderLeft': f'3px solid {cor}', 'paddingLeft': '10px',
            'marginBottom': '8px',
        }),
        _acao_html(analise, not eh_suporte),
        html.Div(corpo_timeline, style={'marginTop': '10px'}) if corpo_timeline else html.Div(),
    ], style={
        'background': C['panel'], 'border': f'1px solid {C["border"]}',
        'boxShadow': 'var(--shadow-card)',
        'borderRadius': '10px', 'padding': '16px', 'marginBottom': '12px',
    })


def construir_estudos_tracados(analises: list, expandidos: dict = None) -> html.Div:
    """Seção "Estudos" da aba Traçados — um card por traçado manual (ver
    `_card_estudo_tracado`). Mesma informação da aba Price Action, mas
    capturando os traçados do gráfico em vez dos níveis automáticos do
    motor de S/R."""
    if not analises:
        return html.Div(
            'Nenhum traçado ainda — use a ferramenta "Nível S/R" na barra acima '
            'para marcar um nível no gráfico.',
            style={'padding': '20px', 'textAlign': 'center', 'color': C['text2'], 'fontSize': '14px'},
        )
    expandidos = expandidos or {}
    return html.Div([_card_estudo_tracado(a, expandidos.get(a['id_tracado'], False)) for a in analises])


_OPCOES_ESPESSURA_TRACADO = [{'label': f'{n}px', 'value': n} for n in (1, 2, 3, 4)]
_OPCOES_ESTILO_TRACADO = [
    {'label': 'Sólida', 'value': 'solid'},
    {'label': 'Tracejada', 'value': 'dashed'},
    {'label': 'Pontilhada', 'value': 'dotted'},
]
# Paleta curada em vez de um seletor de cor nativo — Dash 4.3 não tem
# `html.Input` (não existe no pacote `dash.html` desta versão) e o `type`
# de `dcc.Input` não aceita 'color' (só text/number/password/email/range/
# search/tel/url/hidden, checado em runtime). Swatches reaproveitam as
# cores já usadas no resto do projeto (S/R automático + destaque padrão),
# então cada opção já tem um significado reconhecível, não é decoração.
_CORES_TRACADO = [
    ('#C8A96E', 'Dourado (padrão)'), ('#2ECC8A', 'Verde'), ('#E05C5C', 'Vermelho'),
    ('#4A90D9', 'Azul'), ('#8888AA', 'Cinza'), ('#FFFFFF', 'Branco'),
]


def _swatch_cor_tracado(hexcor: str, titulo: str, selecionada: bool) -> html.Button:
    return html.Button('', id={'type': 'tracado-cor-swatch', 'cor': hexcor}, n_clicks=0,
                        title=titulo, style={
                            'width': '28px', 'height': '28px', 'borderRadius': '6px',
                            'background': hexcor, 'cursor': 'pointer', 'padding': '0',
                            'border': f'2px solid {C["gold"] if selecionada else C["border"]}',
                            'boxShadow': f'0 0 0 2px {C["panel"]}, 0 0 0 3px {C["gold"]}' if selecionada else 'none',
                        })


def _swatches_cor_tracado(cor_atual: str) -> list:
    return [_swatch_cor_tracado(hexcor, titulo, hexcor == cor_atual) for hexcor, titulo in _CORES_TRACADO]


def _modal_editar_tracado(id_tracado: str, ativo: str) -> html.Div | None:
    """Popup de edição de um traçado — aberto por duplo clique na linha
    (ver assets/lwchart.js::wireFerramentaDesenho). Preço/cor/espessura/
    estilo, os 4 campos editáveis de um traçado horizontal (schema em
    tracados.py). Mesmo padrão de overlay (backdrop escurecido + painel
    centralizado) já usado em diario_app_classico.py::_overlay."""
    ativo_real = ativo or 'WIN'
    df = tracados.listar_tracados(ativo_real)
    linha = df[df['id_tracado'] == id_tracado]
    if linha.empty:
        return None
    t = linha.iloc[0]
    cor_atual = t['cor'] if pd.notna(t['cor']) else C['gold']

    def _campo(rotulo, componente):
        return html.Div([
            html.Label(rotulo, style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['display'],
                'textTransform': 'uppercase', 'letterSpacing': '0.05em',
                'display': 'block', 'marginBottom': '6px',
            }),
            componente,
        ], style={'marginBottom': '16px'})

    estilo_campo = {
        'width': '100%', 'background': C['bg'], 'color': C['text'],
        'border': f'1px solid {C["border"]}', 'borderRadius': '6px',
        'padding': '8px 10px', 'fontFamily': FONTS['mono'], 'fontSize': '14px',
        'boxSizing': 'border-box',
    }

    conteudo = html.Div([
        html.Div('Editar Traçado', style={
            'fontSize': '16px', 'fontWeight': '700', 'fontFamily': FONTS['display'],
            'color': C['text'], 'marginBottom': '16px',
        }),
        _campo('Preço', dcc.Input(
            # round() — `coordinateToPrice()` no clique original devolve
            # até 10+ casas decimais de ruído de ponto flutuante (nunca um
            # preço "redondo"); mostrar isso cru no campo é só lixo visual
            # e piora o risco de erro de digitação. `step='any'` evita o
            # navegador marcar o campo como inválido (e devolver '' pro
            # Dash) em qualquer valor decimal, independente de locale.
            id='tracado-editar-preco', type='number', value=round(float(t['preco']), 2),
            step='any', style=estilo_campo,
        )),
        dcc.Store(id='tracado-editar-cor', data=cor_atual),
        _campo('Cor', html.Div(
            _swatches_cor_tracado(cor_atual),
            id='tracado-editar-cor-swatches',
            style={'display': 'flex', 'gap': '8px'},
        )),
        _campo('Espessura', dcc.Dropdown(
            id='tracado-editar-espessura', options=_OPCOES_ESPESSURA_TRACADO,
            value=int(t['espessura']), clearable=False, searchable=False,
            style={'fontFamily': FONTS['body'], 'fontSize': '14px'},
        )),
        _campo('Tipo de linha', dcc.Dropdown(
            id='tracado-editar-estilo', options=_OPCOES_ESTILO_TRACADO,
            value=t['estilo'], clearable=False, searchable=False,
            style={'fontFamily': FONTS['body'], 'fontSize': '14px'},
        )),
        html.Div([
            html.Button('Excluir', id='btn-tracado-editar-excluir', n_clicks=0, style={
                'background': 'transparent', 'color': C['red'],
                'border': f'1px solid {C["red"]}', 'borderRadius': '6px',
                'padding': '8px 16px', 'cursor': 'pointer', 'fontFamily': FONTS['display'],
                'fontSize': '14px', 'fontWeight': '600',
            }),
            html.Div(style={'flex': '1'}),
            html.Button('Cancelar', id='btn-tracado-editar-cancelar', n_clicks=0, style={
                'background': 'transparent', 'color': C['text2'],
                'border': f'1px solid {C["border"]}', 'borderRadius': '6px',
                'padding': '8px 16px', 'cursor': 'pointer', 'fontFamily': FONTS['display'],
                'fontSize': '14px', 'marginRight': '8px',
            }),
            html.Button('Salvar', id='btn-tracado-editar-salvar', n_clicks=0, style={
                'background': C['gold'], 'color': C['bg'],
                'border': 'none', 'borderRadius': '6px',
                'padding': '8px 20px', 'cursor': 'pointer', 'fontFamily': FONTS['display'],
                'fontSize': '14px', 'fontWeight': '700',
            }),
        ], style={'display': 'flex', 'alignItems': 'center', 'marginTop': '4px'}),
    ], style={
        'background': C['panel'], 'border': f'1px solid {C["border"]}',
        'borderRadius': '12px', 'padding': '24px', 'width': '320px',
        'boxShadow': '0 8px 40px rgba(0,0,0,0.6)',
    })

    return html.Div([
        html.Div(id='tracado-editar-backdrop', n_clicks=0, style={
            'position': 'fixed', 'top': 0, 'left': 0, 'right': 0, 'bottom': 0,
            'background': 'rgba(0,0,0,0.7)', 'zIndex': 9998,
        }),
        html.Div(conteudo, style={
            'position': 'fixed', 'top': '50%', 'left': '50%',
            'transform': 'translate(-50%, -50%)', 'zIndex': 9999,
        }),
    ])


def _placeholder_aba(nome: str) -> html.Div:
    return html.Div(f'{nome} — em construção.', style={
        'padding': '40px', 'textAlign': 'center', 'color': C['text2'],
        'fontFamily': FONTS['display'], 'fontSize': '14px',
    })


def _texto_status_modo_aprendizagem(ativo: bool) -> html.Div:
    """Texto de status do switch de Modo Aprendizagem (Configurações) —
    função à parte pra ser reaproveitada tanto na renderização inicial do
    layout quanto no callback que troca o estado (2026-07-21, Fase 3.1)."""
    if ativo:
        texto = ('Modo Aprendizagem LIGADO — o sistema cruza seu operacional real '
                 '(Diário) com a análise dos traçados. Ajustes finos são aplicados '
                 'automaticamente; ajustes estruturais viram sugestão pra implementar depois.')
        cor = C['gold']
    else:
        texto = ('Modo Padrão — o sistema só observa e registra a comparação, '
                 'sem aplicar nenhum ajuste automático.')
        cor = C['text2']
    return html.Div(texto, style={
        'fontSize': '12px', 'color': cor, 'fontFamily': FONTS['body'],
        'lineHeight': '1.5', 'marginTop': '10px', 'maxWidth': '400px',
    })


def _texto_log_recalibracao() -> html.Div:
    """Resultado da última rodada de `aprendizagem.rodar_recalibracao` —
    lê só o log já salvo (não dispara uma rodada nova sozinho). Usado na
    carga inicial da tela E depois de clicar 'Rodar recalibração'."""
    log = persistencia.carregar_log_recalibracao()
    if log is None or log.empty:
        return html.Div('Nenhuma recalibração rodou ainda.', style={
            'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body'],
        })
    ultima = log.iloc[-1]
    if ultima['status'] == 'dados_insuficientes':
        texto = (f"Última rodada ({ultima['timestamp'][:16].replace('T', ' ')}): "
                  f"dados insuficientes ainda ({int(ultima['n_amostras'])} amostras) — "
                  f"precisa de mais trades com nível S/R referenciado + traçado ativo no "
                  f"instante do save.")
        return html.Div(texto, style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body'], 'lineHeight': '1.5'})
    sugestoes = json.loads(ultima['sugestoes_json']) if ultima.get('sugestoes_json') else []
    partes = [html.Div(
        f"Última rodada ({ultima['timestamp'][:16].replace('T', ' ')}): "
        f"{int(ultima['n_amostras'])} amostras analisadas.",
        style={'fontSize': '12px', 'color': C['text'], 'fontFamily': FONTS['body'], 'marginBottom': '6px'},
    )]
    if not sugestoes:
        partes.append(html.Div('Nenhuma inversão de postura detectada.', style={
            'fontSize': '12px', 'color': C['green'], 'fontFamily': FONTS['body'],
        }))
    else:
        for s in sugestoes:
            partes.append(html.Div(_texto_com_icone('tabler:alert-triangle', s['detalhe'], tamanho=13), style={
                'fontSize': '12px', 'color': C['gold'], 'fontFamily': FONTS['body'],
                'lineHeight': '1.5', 'marginBottom': '4px', 'display': 'flex', 'alignItems': 'center', 'gap': '4px',
            }))
    return html.Div(partes)


def _cobertura_tick_ativo(ativo: str) -> tuple[str | None, str | None]:
    """(data mais antiga, data mais recente) de tick já persistido pro
    ativo — derivado direto dos nomes de arquivo em disco
    (`data/base_processada/ticks/{ativo}/{YYYY-MM-DD}.parquet`), sem
    metadata própria pra manter sincronizada. (None, None) se não houver
    nenhum dia salvo ainda."""
    pasta = cfg.PASTA_BASE_PROCESSADA / "ticks" / ativo
    if not pasta.exists():
        return None, None
    dias = sorted(p.stem for p in pasta.glob('*.parquet'))
    if not dias:
        return None, None
    return dias[0], dias[-1]


def _texto_cobertura_tick() -> html.Div:
    """1 linha por ativo com pipeline de tick — WIN/WDO (MT5) e
    XAUUSD/EURUSD (cTrader, via `ProtoOAGetTickDataReq`, validado
    empiricamente 2026-08-12). Ambas as fontes têm captura ao vivo
    (`merge_fontes.atualizar_incremental`/`ctrader_sync_worker._drenar_ticks`,
    processo separado desde 2026-08-18) E backfill histórico manual
    (botão abaixo)."""
    linhas = []
    for ativo in contas_ativos.ativos_com_tick_persistencia():
        de, ate = _cobertura_tick_ativo(ativo)
        texto = f"tick de {de} a {ate} (captura ao vivo ligada)" if de else "sem tick ainda"
        linhas.append(html.Div(f"{ativo}: {texto}", style={
            'fontSize': '12px', 'color': C['text'] if de else C['text2'], 'fontFamily': FONTS['mono'],
        }))
    return html.Div(linhas, style={'marginBottom': '10px'})


def _texto_status_backfill_tick() -> str:
    with lock:
        return estado['tick_backfill_status'] or ''


def _rodar_backfill_tick_background():
    """Corpo da thread disparada pelo botão "Buscar tick histórico" —
    substitui `python run_backtest.py --backfill-ticks[-ctrader]` rodado
    no terminal (pedido explícito do Jesué: baixar dado não deveria ser
    um comando de terminal).

    WIN/WDO rodam DIRETO nesta thread (mesmo processo) — `mt5_loader` não
    tem estado de conexão de vida longa que colida com o resto do
    dashboard. cTrader é DIFERENTE: `ctrader_openapi_loader.
    backfill_tick_ctrader` precisa do seu próprio `reactor.run()` do
    Twisted — mesmo que este processo não tenha mais uma conexão
    persistente própria desde 2026-08-18 (ela mora em `ctrader_sync_
    worker.py` agora), `reactor.run()` continua só podendo ser chamado
    1x por processo pra sempre, então SUBPROCESSO (`run_backtest.py
    --backfill-ticks-ctrader`, processo novo, reactor próprio) continua
    sendo o jeito seguro de repetir isso a cada clique do botão — mesma
    razão pela qual `--setup-ctrader`/`--atualizar-ctrader` sempre foram
    scripts de linha de comando separados, nunca chamados de dentro do
    dashboard."""
    with lock:
        estado['tick_backfill_rodando'] = True
        estado['tick_backfill_status'] = 'Rodando backfill de tick (WIN/WDO)... isso pode levar alguns minutos.'
    try:
        run_backtest.rodar_backfill_ticks(dias=90)
    except Exception as e:
        with lock:
            estado['tick_backfill_rodando'] = False
            estado['tick_backfill_status'] = f'Falhou (WIN/WDO): {e}'
        log_sync_posicoes.exception('Falha no backfill de tick manual WIN/WDO (Configurações)')
        return

    with lock:
        estado['tick_backfill_status'] = 'Rodando backfill de tick (XAUUSD/EURUSD)... isso pode levar alguns minutos.'
    try:
        resultado = subprocess.run(
            [sys.executable, 'run_backtest.py', '--backfill-ticks-ctrader', '--dias', '90'],
            cwd=str(Path(__file__).parent), capture_output=True, text=True, timeout=1800,
        )
        if resultado.returncode != 0:
            raise RuntimeError((resultado.stderr or resultado.stdout or 'sem saída')[-500:])
        with lock:
            estado['tick_backfill_status'] = (
                f"Concluído às {datetime.now().strftime('%H:%M:%S')} — "
                f"cobertura atualizada abaixo."
            )
    except Exception as e:
        with lock:
            estado['tick_backfill_status'] = f'WIN/WDO ok, mas cTrader falhou: {e}'
        log_sync_posicoes.exception('Falha no backfill de tick manual cTrader (Configurações)')
    finally:
        with lock:
            estado['tick_backfill_rodando'] = False


def _painel_sugestoes_estruturais() -> html.Div:
    """Lista de sugestões estruturais pendentes (Fase 3.4) — painel só de
    leitura, sem botão de ação (implementação real é manual, numa sessão
    futura de Claude Code — ver aprendizagem.registrar_sugestao_
    estrutural)."""
    df = aprendizagem.listar_sugestoes_estruturais(status='pendente')
    if df.empty:
        return html.Div('Nenhuma sugestão estrutural pendente.', style={
            'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body'],
        })
    cards = []
    for _, row in df.iterrows():
        cards.append(html.Div([
            html.Div(row['titulo'], style={
                'fontSize': '14px', 'fontWeight': '700', 'color': C['text'],
                'fontFamily': FONTS['display'], 'marginBottom': '4px',
            }),
            html.Div(row['detalhe'], style={
                'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body'], 'lineHeight': '1.5',
            }),
            html.Div(f"registrada em {pd.Timestamp(row['criado_em']).strftime('%Y-%m-%d %H:%M')} · origem: {row['origem']}", style={
                'fontSize': '11px', 'color': C['text2'], 'fontFamily': FONTS['mono'], 'marginTop': '6px',
            }),
        ], style={
            'borderLeft': f'3px solid {C["gold"]}', 'paddingLeft': '10px', 'marginBottom': '14px',
        }))
    return html.Div(cards)


# =============================================================================
# LAYOUT PRINCIPAL
# =============================================================================

# Menu lateral achatado (rollout TradeZella, 2026-07-31 — "faça um menu
# lateral como é no TradeZella... não estamos fazendo melhorias, estamos
# mudando TOTALMENTE a experiência"). Achatado por pedido explícito do
# Menu lateral de DUAS colunas, estilo TradeZella de verdade (2026-07-31,
# pedido explícito do Jesué junto de um print de referência: "Faça um menu
# retrátil. Veja que na lateral esquerda tem botões que abrem menus
# diferentes" — a versão anterior, achatada numa lista só, não tinha essa
# trilha de ícones). `_GRUPOS_MENU` é a fonte única de verdade: cada grupo
# vira 1 ícone fixo na TRILHA (sempre visível, à esquerda); o PAINEL DE
# RÓTULOS ao lado mostra só os itens do grupo ATIVO (os outros ficam com
# `display:none`, nunca desmontados — mesma disciplina de sempre) e pode
# recolher inteiro via `btn-menu-colapsar` (☰), deixando só a trilha de
# ícones.
#
# Nesta mesma leva, 3 decisões de nomenclatura que o Jesué tinha deixado
# "pra depois" (rollout original) e confirmou agora: Histórico exibe como
# "Diário" (chave interna continua `historico`, zero módulo tocado por
# causa disso); Bem-Estar virou "Coaching"; Padrões saiu do nível
# principal e entrou DENTRO de Coaching — é o primeiro grupo com mais de
# 1 seção, e é exatamente o que motivou ter um painel de rótulos por grupo
# em vez de manter tudo achatado. "Novo Trade" saiu do menu por completo:
# virou botão "+ Novo Trade" dentro do Diário, abrindo em pop-up (ver
# `diario_app_classico.py::_construir_diario_historico`), não mais uma
# seção própria.
#
# Ícones em `tabler:*` (via `DashIconify`/`dash-iconify`, pacote NOVO
# instalado nesta leva — correção do Jesué: "Esses emojis do menu não
# estão no estilo tradezella" — TradeZella usa ícones de linha finos e
# monocromáticos, não emoji colorido de fonte do sistema). `dash-iconify`
# empacota o SVG de cada ícone localmente (verificado via inspeção de
# rede num teste isolado — sem chamada a nenhuma API externa em runtime),
# então não introduz dependência de rede.
_GRUPOS_MENU = [
    # (chave_grupo, rótulo_grupo, ícone tabler, [seções do grupo] — None = grupo é a própria seção)
    ('dashboard', 'Dashboard', 'tabler:layout-dashboard', None),
    ('historico', 'Diário', 'tabler:notebook', None),
    ('estrategias', 'Estratégias', 'tabler:puzzle', None),
    ('posicao', 'Posição', 'tabler:map-pin', None),
    ('coaching', 'Coaching', 'tabler:heart',
     [('bem_estar', 'Bem-Estar', 'tabler:heart'), ('padroes', 'Padrões', 'tabler:chart-dots')]),
    ('lab', 'Quant Lab', 'tabler:flask', None),
    ('back', 'Backtesting', 'tabler:player-track-prev', None),
    # Simulador de Performance Monte Carlo (Item 8 da priorização de gaps
    # vs. KTrader, 2026-08-22) — ferramenta isolada e estática, mesmo
    # padrão de `config` (não depende de `estado`/dado de mercado, não
    # entra em `_ABAS_DIARIO_FILHO`).
    ('simulacao_mc', 'Simulador MC', 'tabler:dice-5', None),
    # Contas & Carteiras (Fase 8, 2026-08-14) — infraestrutura de conexão
    # (Contas/Carteiras/Ativos) é conceito diferente de metodologia de
    # trade (Estratégias/Sessões/Janelas), merece item próprio no menu em
    # vez de virar mais uma sub-aba de Estratégias (decisão confirmada
    # com o Jesué na Fase 1).
    ('contas_carteiras', 'Contas & Carteiras', 'tabler:building-bank', None),
    ('config', 'Configurações', 'tabler:settings', None),
]
_GRUPOS_CHAVES = [g for g, _, _, _ in _GRUPOS_MENU]
_GRUPO_PARA_SECOES = {
    g: ([s for s, _, _ in sub] if sub else [g]) for g, _, _, sub in _GRUPOS_MENU
}
_SECAO_PARA_GRUPO = {s: g for g, secoes in _GRUPO_PARA_SECOES.items() for s in secoes}
# Grupos com árvore de sub-páginas (hoje só Coaching) e a lista achatada
# dessas sub-seções — usados pela fusão trilha+painel (2026-08-04): só
# estes precisam de um `tab-{secao}` próprio, pois grupos diretos usam a
# própria linha (`rail-{grupo}`) como label+alvo de clique, sem duplicar.
_GRUPOS_COM_SUB = [g for g, _, _, sub in _GRUPOS_MENU if sub]
_SUBITENS_TODOS = [s for g, _, _, sub in _GRUPOS_MENU if sub for s, _, _ in sub]
# As 5 seções que continuam renderizadas pelo processo filho — qualquer
# uma delas ativa mostra o MESMO iframe (`painel-diario`), só avisado por
# postMessage (ver `assets/secao_diario.js`) de qual sub-aba mostrar lá
# dentro (mesmo princípio já usado pra tema, `assets/tema.js`). "Novo
# Trade" NÃO entra mais aqui — virou pop-up interno do Diário, nunca é
# `store-aba-ativa` (ver comentário de `_GRUPOS_MENU`).
_ABAS_DIARIO_FILHO = ['historico', 'estrategias', 'posicao', 'padroes', 'bem_estar', 'contas_carteiras']

# Título do painel do Diário na barra do PAI (2026-08-11, pedido do Jesué:
# "Troque DIÁRIO DE TRADE por POSIÇÕES") — o painel é 1 só (iframe único),
# a seção real troca por dentro via postMessage (`assets/secao_diario.js`),
# então o título precisa acompanhar `store-aba-ativa` em vez de ficar
# estático. `historico` mantém o nome histórico do módulo inteiro.
_TITULOS_DIARIO_FILHO = {
    'historico': 'DIÁRIO DE TRADE',
    'estrategias': 'ESTRATÉGIAS',
    'posicao': 'POSIÇÕES',
    'padroes': 'PADRÕES COMPORTAMENTAIS',
    'bem_estar': 'BEM-ESTAR',
    'contas_carteiras': 'CONTAS & CARTEIRAS',
}


def _estilo_item_menu(ativo: bool) -> dict:
    """Só a cor/fundo reativos ao estado ativo — o resto (padding, gap,
    layout da linha, animação de texto) vive em `.sq-menu-item`/`.sq-menu-
    texto` (`assets/style.css`), pra não recriar a linha inteira a cada
    troca de aba (mesma disciplina de sempre)."""
    return {
        'background': C['gold'] if ativo else 'transparent',
        'color': C['bg'] if ativo else C['text2'],
    }


# Grupos cujo ícone ganha um badge (ponto vermelho, `dmc.Indicator`) com
# pendência real — item 1D do upgrade de 2026-08-04. `atualizar_badges_
# menu` liga/desliga via `disabled`, nunca recria o ícone.
_GRUPOS_COM_BADGE = {'posicao', 'historico', 'coaching'}


def _linha_menu(grupo: str, nome: str, icone: str, sub) -> html.Div:
    """1 linha por grupo do menu lateral — ícone fixo + texto (a MESMA
    linha, nunca duplicada em trilha+painel separados, ver comentário de
    `_GRUPOS_MENU`). Grupos sem sub-seções são o próprio alvo de
    navegação (clique em `rail-{grupo}` já navega, igual sempre foi).
    Grupos com sub-seções (hoje só Coaching) transformam o clique na
    própria linha num toggle de árvore inline (chevron + lista indentada),
    nunca uma navegação direta — sub-clique em `tab-{secao}` é quem
    navega (ver `selecionar_aba`)."""
    icone_el = DashIconify(icon=icone, width=20, className='sq-menu-icone')
    if grupo in _GRUPOS_COM_BADGE:
        icone_el = dmc.Indicator(icone_el, id=f'indicador-menu-{grupo}', size=8, color='red', disabled=True)
    filhos_linha = [
        icone_el,
        html.Span(nome, className='sq-menu-texto'),
    ]
    if sub:
        filhos_linha.append(
            DashIconify(icon='tabler:chevron-right', width=14,
                        className='sq-menu-chevron', id=f'chevron-{grupo}')
        )
    linha = html.Button(filhos_linha, id=f'rail-{grupo}', n_clicks=0, title=nome,
                         className='sq-menu-item', style=_estilo_item_menu(grupo == 'dashboard'))
    if not sub:
        return html.Div(linha)
    arvore = html.Div(
        html.Div([
            dmc.NavLink(label=nome_sub, leftSection=DashIconify(icon=icone_sub, width=16),
                        id=f'tab-{secao_sub}', n_clicks=0, active=False, variant='light',
                        className='sq-submenu-item')
            for secao_sub, nome_sub, icone_sub in sub
        ], className='sq-arvore-inner'),
        id=f'arvore-{grupo}', className='sq-arvore',
    )
    return html.Div([linha, arvore], className='sq-grupo-com-sub')


_EMAIL_USUARIO = 'anticovardia@gmail.com'
_NOME_USUARIO = 'Jesué'


def _bloco_sessao_usuario() -> html.Div:
    """Rodapé do menu — sessão de usuário logado, 100% visual (item 1C do
    upgrade de 2026-08-04): avatar + nome + e-mail + Anticovardia Score
    (mesmo número já usado em `_bloco_anticovardia_score`, não recalcula
    nada) + tier (`dt.nivel_conta`, "capricho visual" — sem sistema de
    login real ainda, pedido explícito do Jesué). Estático, construído 1x
    no layout (nunca recriado por tick nenhum) — os números aqui só mudam
    se o processo reiniciar, mesmo espírito de blocos "hero" do resto do
    app."""
    resultado_score = dt.calcular_anticovardia_score()
    score = resultado_score.get('score')
    stats = dt.calcular_estatisticas()
    n_trades = stats.get('num_operacoes', 0)
    dias_de_uso = 0
    try:
        primeiro_uso = config_operacional.garantir_primeiro_uso()
        dias_de_uso = max((date.today() - date.fromisoformat(primeiro_uso)).days, 0)
    except Exception:
        pass
    tier = dt.nivel_conta(dias_de_uso, n_trades)
    return html.Div([
        html.Div(style={'borderTop': f'1px solid {C["border"]}', 'margin': '8px 12px'}),
        html.Div([
            dmc.Avatar(src='/assets/perfil_anticovardia.png', radius='xl', size=36,
                       className='sq-menu-icone'),
            html.Div([
                html.Div(_NOME_USUARIO, style={
                    'fontSize': '14px', 'fontWeight': '700', 'color': C['text'], 'whiteSpace': 'nowrap',
                }),
                html.Div(_EMAIL_USUARIO, style={
                    'fontSize': '11px', 'color': C['text2'], 'whiteSpace': 'nowrap',
                }),
                html.Div([
                    DashIconify(icon='tabler:crown', width=13, color=C['gold']),
                    html.Span(tier['rotulo'], style={'fontSize': '11px', 'color': C['gold'], 'fontWeight': '600'}),
                    html.Span('·', style={'color': C['text2']}),
                    html.Span(f"Score {score:.0f}" if score is not None else 'Score —',
                              style={'fontSize': '11px', 'color': C['text2']}),
                ], style={'display': 'flex', 'alignItems': 'center', 'gap': '4px', 'marginTop': '2px', 'whiteSpace': 'nowrap'}),
            ], className='sq-menu-texto', style={'overflow': 'hidden'}),
        ], style={'display': 'flex', 'alignItems': 'center', 'gap': '10px', 'padding': '8px 12px'}),
    ])


# =============================================================================
# DASHBOARD (ex-Estatísticas do Diário) — relocado de diario_app_classico.py
# (rollout TradeZella, 2026-07-31: "Tire a aba Estatísticas de dentro do
# Diário, e torne-o a página inicial do Dashboard"). Todo este bloco (tokens
# TZ_*, cards/gráficos/calendário/Mentor de IA/Confiabilidade por
# Estratégia) é código já validado e testado ao longo do item F — movido
# fisicamente pra cá, sem reescrever a lógica. `_formatar_janela`/
# `_mapa_nomes_estrategias` também existem (duplicados) em
# `diario_app_classico.py`, que ainda os usa pra Histórico/Posição.
# =============================================================================

def _formatar_janela(chave: str | None) -> str:
    """"Abertura (9:00-9:30)" — mesma função de `diario_app_classico.py`,
    duplicada aqui (pequena, sem estado) porque os dois processos agora
    precisam dela independentemente. Nome/horário vêm do cadastro editável
    (`diario_trade.listar_janelas`, substitui `cfg.JANELAS_PREGAO` fixo,
    2026-08-04)."""
    if not chave:
        return '—'
    linhas = dt.listar_janelas(somente_ativas=False)
    linha = linhas[linhas['slug'] == chave]
    if linha.empty:
        return chave
    r = linha.iloc[0]
    return f"{r['nome']} ({r['hora_inicio']}-{r['hora_fim']})"


def _mapa_nomes_estrategias() -> dict:
    """slug -> nome de exibição — mesma função de `diario_app_classico.py`,
    duplicada aqui pelo mesmo motivo de `_formatar_janela`."""
    return {l['slug']: l['nome'] for _, l in dt.listar_estrategias(somente_ativas=False).iterrows()}


TZ_RAIO_CARD = '14px'


TZ_RAIO_CELULA = '8px'


TZ_SOMBRA_CARD = '0 1px 3px rgba(0,0,0,0.08), 0 1px 2px rgba(0,0,0,0.04)'


TZ_PADDING_CARD = '18px 20px'


TZ_GAP_GRID = '16px'


TZ_PASTEL_CALENDARIO = {
    'light': {'green_bg': '#DCFCE7', 'red_bg': '#FEE2E2', 'neutro_bg': '#F1F1F6', 'texto': '#14141C'},
}


def _tz_estilo_card(extra: dict | None = None) -> dict:
    """Estilo de card do redesenho TradeZella — sombra suave em vez de
    borda grossa, cantos bem arredondados, padding generoso. Reaproveita
    `C['panel']` (já existente) como fundo, só troca a moldura."""
    base = {
        'background': C['panel'], 'borderRadius': TZ_RAIO_CARD,
        'boxShadow': TZ_SOMBRA_CARD, 'padding': TZ_PADDING_CARD,
    }
    if extra:
        base.update(extra)
    return base


def _bloco_tradezella(titulo, children, icone: str | None = None,
                       tom: str = 'neutro', ajuda: str | None = None,
                       badge=None) -> dmc.Card:
    """Equivalente a `_bloco_diario`, só que `dmc.Card` real (item F, Fase
    2.6 — não mais `html.Div` com sombra pintada à mão) usado em TODA a
    aba Estatísticas (rollout progressivo: só aqui por enquanto, decisão
    do Jesué). NÃO substitui `_bloco_diario` (as outras abas do Diário
    continuam com ele, sem mudança, até a próxima etapa do rollout).

    `w='100%'` (2026-07-31, feedback do Jesué: "não gosto desses espaços
    vazios") — `dmc.Card` não estica sozinho pra preencher o container
    (diferente de um `html.Div` de bloco comum), deixando espaço morto à
    direita quando usado sozinho numa linha. Quando usado EM PAR (ex:
    "Melhor por Horário"/"Melhor por Direção"), o par inteiro precisa estar
    dentro de um `dmc.SimpleGrid` (não `display:flex` cru) pra cada card
    ocupar sua célula por igual — ver `_bloco_analise_estrategia`."""
    return dmc.Card([
        ui.cabecalho_card(titulo, icone_tabler=icone, tom=tom, ajuda=ajuda, badge=badge),
        children,
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


def _card_header_tradezella(titulo: str, valor_str, cor_valor=None, componente=None,
                              animar_numero: bool = False, tom: str = 'neutro') -> dmc.Card:
    """Card estilo TradeZella (item F, Fase 2.6 — `dmc.Card` real, não
    `html.Div` com sombra pintada à mão): elevação nativa (`shadow`/
    `withBorder`), cantos arredondados via `radius`, hover embutido do
    componente. `componente`, se passado, é um objeto DMC animável de
    verdade (`dmc.RingProgress`/`dmc.ProgressRoot`), nunca mais um
    `dcc.Graph` Plotly estático pra esse papel.

    `animar_numero=True` marca o valor com a classe `tz-numero-animado`
    (`assets/tradezella_ux.js` conta de 0 até o valor real ao montar) — só
    seguro pra `valor_str` de STRING simples (nunca quando `valor_str` é
    um componente composto, tipo o badge+texto do Current Streak: o JS
    reescreve `el.textContent`, o que apagaria filhos não-texto)."""
    # `c=None` quebra o parser de cor do Mantine no navegador (Python
    # `None` vira JSON `null`, e `typeof null === 'object'` em JS — o
    # parser só aceita string ou `undefined`) — só passa `c` quando há
    # cor de verdade, mesmo cuidado em `_card_estatistica` logo abaixo.
    # 2026-08-27 — reforma de hierarquia. Antes: rotulo `size='sm'` (14px)
    # + valor `size='xl'` (20px). Um degrau de 6px entre o que descreve e o
    # que importa; num painel onde tudo ja e pequeno, o numero nao se
    # destacava de nada e a tela lia como "chapada".
    #
    # Agora: sobrancelha em maiusculas de 11px + numero heroi de 32px na
    # fonte de display, com `tabular-nums`. O degrau virou 21px.
    if isinstance(valor_str, str):
        corpo_valor = ui.valor_heroi(valor_str, tom, animar=animar_numero)
    else:
        # Call-site que ja monta o proprio conteudo (valor + delta, ex.
        # Saldo Liquido) — respeitado como veio.
        corpo_valor = valor_str
    texto = html.Div([ui.rotulo_kpi(titulo), corpo_valor])
    # Gráfico ao LADO do número, não embaixo (2026-07-31, feedback do
    # Jesué: "não gosto desses espaços vazios") — um `dmc.RingProgress` de
    # 70px embaixo de um texto de ~30px deixava um vão vazio à direita
    # dele; lado a lado (`dmc.Group justify='space-between'`) usa a
    # largura do card por inteiro, sem sobra. Cards sem gráfico (Net P&L/
    # Current Streak) ficam só com `texto`, sem vão nenhum — `align=
    # 'center'` centraliza verticalmente contra a altura do gráfico
    # quando ele existe.
    conteudo = dmc.Group([texto, componente], justify='space-between', align='center', wrap='nowrap') \
        if componente is not None else texto
    # `SimpleGrid` estica todo card da linha pra altura do mais alto (o
    # que tem RingProgress/barra) — sem centralizar verticalmente, um
    # card só-texto (Saldo Líquido/Sequência Atual) sobrava um vão em
    # branco embaixo do conteúdo (2026-07-31, 2ª rodada do mesmo
    # feedback "espaço vazio"). `display:flex` + `justifyContent:center`
    # no Card centraliza o conteúdo na altura real da linha, qualquer
    # que seja ela.
    return dmc.Card(conteudo, withBorder=True, shadow='sm', radius='lg', p='lg',
                     className='tz-card',
                     style={'flex': '1', 'minWidth': '190px', 'height': '100%',
                            'display': 'flex', 'flexDirection': 'column', 'justifyContent': 'center',
                            **ui.barra_acento(tom)})


def _cards_header_tradezella(stats: dict, tema: str, ativo: list[str] | None = None,
                               ano: int | None = None, mes: int | None = None,
                               is_simulated: bool = False) -> html.Div:
    """5 cards ao estilo TradeZella (item F): Net P&L / Trade Win% / Avg
    Win-Loss / Profit Factor / Current Streak — `dmc.SimpleGrid` real (não
    `html.Div` com `display:flex` manual) pra responsividade nativa.
    Current Streak é deliberadamente ALL-TIME EM RELAÇÃO A PERÍODO
    (`dt.sequencia_atual()` nunca corta por mês/ano — um streak real de 3
    trades pode atravessar a virada do mês), mas RESPEITA o filtro de
    ativo (bug real corrigido 2026-08-06, achado pelo Jesué: filtrar
    "Ativo" pra um subconjunto e ver "Sequência Atual" mostrando o streak
    GLOBAL — incluindo ativos nem selecionados — contradizia o resto da
    tela filtrada).

    Sempre que o resultado principal está consolidado em BRL E existe
    trade USD-nativo no período (`stats['moeda']=='BRL' and stats
    ['tem_usd_nativo']` — cobre tanto "Todos os Ativos" quanto qualquer
    combinação mista no multi-select, ex: WIN+XAUUSD juntos, 2026-08-06,
    pedido do Jesué), aparece uma quebra extra: saldo nativo em US$, saldo
    nativo em R$ (WIN/WDO/BIT) lado a lado, e o câmbio de referência de
    HOJE (não o travado por trade) com uma projeção de saque em R$.
    Deliberadamente NÃO persistido em lugar nenhum (calculado toda vez que
    a página renderiza, a partir do WDO mais recente) e claramente
    rotulado como estimativa — ver a conversa com o Jesué 2026-08-06: o
    saldo por trade fica travado no câmbio daquele momento (correto pra
    performance), mas ele não saca diariamente, então só uma cotação AO
    VIVO responde "quanto isso vale se eu sacar hoje" — sem incluir spread
    do banco/corretora nem IOF, que o sistema não tem como prever. Quando
    a seleção é só ativos USD (ex: XAUUSD+EURUSD), `moeda` já vira 'USD' e
    este bloco não aparece — o número principal já está na moeda nativa.

    BUG REAL corrigido 2026-08-06 (achado pelo Jesué, screenshot com
    "espaço vazio" nos outros 4 cards): a quebra acima morava DENTRO do
    card Saldo Líquido, que ficava mais alto que os irmãos — como
    `_card_header_tradezella` centraliza verticalmente pela altura da
    LINHA (a mais alta manda), os outros 4 cards sobravam com um vão vazio
    embaixo. Fix: a quebra vira uma faixa PRÓPRIA, full-width, ABAIXO do
    `dmc.SimpleGrid` de 5 colunas — os 5 cards voltam a ter a mesma altura
    entre si sempre.

    2026-08-06, 2ª rodada de feedback: "Sequência Atual" não tinha
    utilidade clara pro Jesué ("não consigo ver utilidade nele") —
    REMOVIDA (streak deixou de ser calculado nesta função), substituída
    nesse MESMO card (5ª posição do grid) pelo ranking de nível da conta
    (`dt.nivel_conta`, Starter/Pro/Black/Platinum) + duas réguas mini
    (`_regua_score_mini`) de Anticovardia Score e Discipline Score, fonte
    pequena ("coloque o meu ranking dentro de uma escala visual... em
    fonte menor o meu nível de anticovardia"). CORREÇÃO 2026-08-06 (1ª
    tentativa errada: tirei a seta ▼% do Saldo Líquido por engano — o
    Jesué quer ELA MANTIDA lá, sempre foi "Sequência Atual" o alvo da
    troca). A seta de variação % nova do card "Fator de Lucro" (que não
    tinha nenhum indicador de tendência) segue como pedido — série
    expansiva própria via `evolucao_metricas_expandida(...)
    ['profit_factor']`."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])

    saldo_total = stats['saldo_total']
    # Sparkline + seta de variação % (2026-07-31, pedido: "esse mini
    # gráfico, e a setinha indicando a % de aumento ou de queda... quero
    # que adicione isso... no Saldo Líquido") — reaproveita
    # `evolucao_saldo_acumulado` (já expansivo, já calculado por
    # `calcular_estatisticas`), sem precisar de dado novo. `valor_str`
    # composto (não string simples) — perde `animar_numero` (mesma
    # ressalva já documentada em `_card_header_tradezella` pra conteúdo
    # composto, mesmo padrão já usado no Current Streak).
    evolucao_saldo = stats['evolucao_saldo_acumulado']
    pct_saldo, direcao_saldo = _variacao_percentual(evolucao_saldo)
    cor_seta_saldo = 'green' if direcao_saldo == 'up' else ('red' if direcao_saldo == 'down' else 'gray')
    componente_saldo = None
    if len([v for v in evolucao_saldo if v is not None]) >= 2:
        componente_saldo = dcc.Graph(
            figure=_grafico_sparkline(evolucao_saldo, tema, direcao_saldo),
            config={'displayModeBar': False}, style={'width': '70px', 'height': '48px'})
    moeda = stats.get('moeda', 'BRL')
    tom_saldo = 'positivo' if saldo_total > 0 else ('negativo' if saldo_total < 0 else 'neutro')
    card_net_pnl = _card_header_tradezella(
        'Saldo Líquido',
        html.Div([
            ui.valor_heroi(metricas.formatar_moeda(saldo_total, moeda), tom_saldo, animar=True),
            ui.delta(pct_saldo, direcao_saldo),
        ]),
        componente=componente_saldo, tom=tom_saldo,
    )

    # Anel de 3 seções (Win/Loss/Breakeven), não só um arco verde de % —
    # bate com o gauge real do TradeZella (`image1.png`: "Trade win %"
    # mostra um anel segmentado vermelho/azul/verde com as 3 contagens
    # embaixo, não um arco único de porcentagem).
    win_pct = stats['taxa_acerto'] * 100
    card_win_pct = _card_header_tradezella(
        'Taxa de Acerto',
        html.Div([
            ui.valor_heroi(f"{win_pct:.1f}%", 'positivo' if win_pct >= 50 else 'negativo', animar=True),
            dmc.Group([
                dmc.Text(str(stats['n_loss']), size='xs', c='red', fw=700),
                dmc.Text(str(stats['n_breakeven']), size='xs', c='dimmed', fw=700),
                dmc.Text(str(stats['n_win']), size='xs', c='green', fw=700),
            ], gap=6, mt=2),
        ]),
        componente=dmc.RingProgress(
            size=70, thickness=7, roundCaps=True,
            sections=[
                {'value': stats['n_loss'] / stats['num_operacoes'] * 100, 'color': 'red'},
                {'value': stats['n_breakeven'] / stats['num_operacoes'] * 100, 'color': 'gray'},
                {'value': stats['n_win'] / stats['num_operacoes'] * 100, 'color': 'green'},
            ] if stats['num_operacoes'] else [],
        ),
    )

    payoff = stats['payoff']
    media_ganho, media_perda_abs = stats['media_ganho_reais'], abs(stats['media_perda_reais'])
    total_win_loss = media_ganho + media_perda_abs
    pct_ganho = (media_ganho / total_win_loss * 100) if total_win_loss else 0
    # Valores em R$ embaixo da barra (verde à esquerda, vermelho à
    # direita) — bate com o card real do TradeZella, que mostra "$951" e
    # "-$352" sob os dois lados da barra, não só o número de payoff.
    barra_avg_win_loss = html.Div([
        dmc.ProgressRoot([
            dmc.ProgressSection(value=pct_ganho, color='green'),
            dmc.ProgressSection(value=100 - pct_ganho, color='red'),
        ], size='lg', radius='xl'),
        dmc.Group([
            dmc.Text(metricas.formatar_moeda(media_ganho, moeda, casas=0), size='xs', c='green', fw=600),
            dmc.Text(metricas.formatar_moeda(-media_perda_abs, moeda, casas=0), size='xs', c='red', fw=600),
        ], justify='space-between', mt=4),
    ], style={'width': '120px'}) if total_win_loss else None
    card_avg_win_loss = _card_header_tradezella(
        'Ganho/Perda Médio', f"{payoff:.2f}" if payoff is not None else '—',
        componente=barra_avg_win_loss,
        tom='positivo' if (payoff or 0) >= 1 else 'negativo',
    )

    profit_factor = stats['profit_factor']
    pf_normalizado = min(profit_factor or 0, 3.0) / 3.0 * 100
    # Seta de variação % — movida do Saldo Líquido pra cá (ver docstring da
    # função). Série expansiva própria (`evolucao_metricas_expandida
    # (...)['profit_factor']`, adicionada 2026-08-06 especificamente pra
    # isso — antes só existia payoff/fator_recuperacao/expectativa ali).
    evolucao_pf = dt.evolucao_metricas_expandida(ano=ano, mes=mes, ativos=ativo,
                                                   is_simulated=is_simulated)['profit_factor']
    pct_pf, direcao_pf = _variacao_percentual(evolucao_pf)
    cor_seta_pf = 'green' if direcao_pf == 'up' else ('red' if direcao_pf == 'down' else 'gray')
    card_profit_factor = _card_header_tradezella(
        'Fator de Lucro',
        html.Div([
            ui.valor_heroi(f"{profit_factor:.2f}" if profit_factor is not None else '—',
                            'positivo' if (profit_factor or 0) >= 1 else 'negativo'),
            ui.delta(pct_pf, direcao_pf),
        ]),
        componente=dmc.RingProgress(
            size=70, thickness=7, roundCaps=True,
            sections=[{'value': pf_normalizado, 'color': 'green' if (profit_factor or 0) >= 1 else 'red'}],
        ),
    )

    # Ranking (nível da conta) + réguas mini de Anticovardia/Discipline
    # Score — no lugar de "Sequência Atual" (ver docstring da função pro
    # histórico da troca). `dt.nivel_conta` é a MESMA fonte já usada no
    # rodapé do menu (`_bloco_sessao_usuario`) — "capricho visual" sem
    # sistema de login real, não recalcula nada novo.
    score_anticovardia = dt.calcular_anticovardia_score().get('score')
    score_disciplina = dt.calcular_discipline_score().get('score')
    n_trades_ranking = dt.calcular_estatisticas().get('num_operacoes', 0)
    dias_de_uso = 0
    try:
        primeiro_uso = config_operacional.garantir_primeiro_uso()
        dias_de_uso = max((date.today() - date.fromisoformat(primeiro_uso)).days, 0)
    except Exception:
        pass
    tier = dt.nivel_conta(dias_de_uso, n_trades_ranking)
    card_anticovardia = _card_header_tradezella(
        'Anticovardia',
        html.Div([
            dmc.Group([
                DashIconify(icon='tabler:crown', width=17, color=C['gold']),
                html.Div(tier['rotulo'], style={
                    'fontSize': dtok.ESCALA_TIPO['xl'], 'fontWeight': '700',
                    'fontFamily': FONTS['display'], 'color': C['gold'],
                    'lineHeight': '1.1', 'letterSpacing': '-0.01em',
                }),
            ], gap=6),
            html.Div([
                _regua_score_mini('Score', score_anticovardia, tema),
                _regua_score_mini('Disciplina', score_disciplina, tema),
            ], style={'marginTop': '8px'}),
        ]),
        tom='destaque',
    )

    grade_cards = dmc.SimpleGrid(
        [card_net_pnl, card_win_pct, card_avg_win_loss, card_profit_factor, card_anticovardia],
        cols={'base': 1, 'sm': 2, 'lg': 5}, spacing='md', mb='md',
    )

    # Quebra USD/BRL nativa + câmbio/saque ao vivo — faixa PRÓPRIA fora do
    # grid de 5 colunas (ver docstring da função pro bug de espaço vazio
    # que essa separação corrige).
    if moeda == 'BRL' and stats.get('tem_usd_nativo'):
        cambio_hoje = dt.taxa_wdo_proxima(pd.Timestamp.now())
        itens_faixa = [
            dmc.Text('Saldo nativo:', size='xs', c='dimmed'),
            dmc.Text(metricas.formatar_moeda(stats['saldo_usd_nativo'], 'USD'), size='xs', fw=700),
            dmc.Text(metricas.formatar_moeda(stats['saldo_brl_nativo'], 'BRL'), size='xs', fw=700),
        ]
        if cambio_hoje is not None:
            saque_estimado = stats['saldo_usd_nativo'] * cambio_hoje
            itens_faixa += [
                dmc.Text('·', size='xs', c='dimmed'),
                dmc.Text(
                    f"Câmbio hoje: R$ {cambio_hoje:.2f} · Saque estimado: "
                    f"{metricas.formatar_moeda(saque_estimado, 'BRL')} (sem taxas/impostos)",
                    size='xs', c='dimmed',
                ),
            ]
        faixa_moeda = dmc.Paper(
            dmc.Group(itens_faixa, gap=8, wrap='wrap'),
            radius='md', p='xs', withBorder=True, mb='md',
        )
        return html.Div([grade_cards, faixa_moeda])
    return html.Div([grade_cards])


def _card_estatistica(titulo: str, valor: str, cor=None) -> dmc.Paper:
    """Card de detalhe (grupos Quantidade/Taxas/Valores) — `dmc.Paper`
    real (item F, Fase 2.6) em vez de `html.Div` com fundo pintado."""
    # 2026-08-27 — mesma reforma de hierarquia do topo do painel, aplicada
    # aqui. Antes: rotulo 12px + valor 16px, um degrau de 4px. Estes sao os
    # ~15 tiles de Quantidade/Taxas/Valores, ou seja a MAIOR area de texto
    # da tela, e era justamente a parte que continuava lendo como "chapada"
    # depois que so os 5 KPIs do topo foram refeitos.
    #
    # `cor` continua aceitando o valor antigo (`C['green']`/`C['red']`) pra
    # nao quebrar os ~20 call-sites; quando vem, tinge tambem o fundo, que
    # e o que da leitura semantica de relance.
    estilo = {'minWidth': '120px', 'flex': '1'}
    if cor:
        tom = 'positivo' if cor == C['green'] else ('negativo' if cor == C['red'] else 'destaque')
        estilo['background'] = ui._tinta(tom, 0.07)
        estilo['borderColor'] = ui._tinta(tom, 0.30)
    return dmc.Paper([
        ui.rotulo_kpi(titulo),
        html.Div(valor, style={
            'fontSize': dtok.ESCALA_TIPO['xl'], 'fontWeight': '700',
            'fontFamily': FONTS['display'], 'lineHeight': '1.15',
            'fontVariantNumeric': 'tabular-nums',
            **({'color': cor} if cor else {'color': C['text']}),
        }),
    ], radius='md', p='md', withBorder=True, style=estilo)


def _variacao_percentual(valores: list) -> tuple:
    """Variação % entre os 2 últimos pontos NÃO-`None` de uma série
    expansiva (2026-07-31, pedido: "mini gráfico, e a setinha indicando a
    % de aumento ou de queda, geralmente usado nas grades de cotações").
    `None` quando há menos de 2 pontos válidos ou o ponto anterior é ~0
    (percentual sobre uma base perto de zero não tem leitura estável —
    nunca fabrica um número aqui). Direção usa o SINAL do delta bruto
    (`atual - anterior`), não do valor em si — funciona igual pra métricas
    que cruzam zero (Saldo Líquido, Fator de Recuperação)."""
    validos = [v for v in valores if v is not None]
    if len(validos) < 2:
        return None, 'flat'
    anterior, atual = validos[-2], validos[-1]
    delta = atual - anterior
    direcao = 'up' if delta > 1e-9 else ('down' if delta < -1e-9 else 'flat')
    if abs(anterior) < 1e-9:
        return None, direcao
    return delta / abs(anterior) * 100, direcao


def _grafico_sparkline(valores: list, tema: str, direcao: str) -> go.Figure:
    """Mini-gráfico de linha, sem eixos/grade — mesmo padrão visual de
    grade de cotações (2026-07-31). Cor segue a direção (verde=subiu,
    vermelho=desceu, cinza=estável), igual à leitura de
    `_variacao_percentual`."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    cor = p['green'] if direcao == 'up' else (p['red'] if direcao == 'down' else p['text2'])
    validos = [v for v in valores if v is not None]
    fig = go.Figure(go.Scatter(
        x=list(range(len(validos))), y=validos, mode='lines',
        line=dict(color=cor, width=2, shape='spline', smoothing=0.3),
        fill='tozeroy', fillcolor=_hex_para_rgba(cor, 0.15),
    ))
    fig.update_layout(
        # Template unico do sistema (Fase 2.4, 2026-08-26) — antes cada figura
        # herdava a Open Sans do Plotly e desenhava grade com cor propria.
        template=dtok.template_plotly(tema),
        paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
        margin=dict(l=0, r=0, t=4, b=4),
        xaxis=dict(visible=False, fixedrange=True), yaxis=dict(visible=False, fixedrange=True),
        showlegend=False,
    )
    return fig


def _card_com_sparkline(titulo: str, valor_str: str, valores_serie: list, tema: str,
                          cor_valor=None) -> dmc.Card:
    """Card com mini-gráfico (sparkline) + variação % com seta, estilo
    "grade de cotações" (2026-07-31, pedido: "esse mini gráfico, e a
    setinha indicando a % de aumento ou de queda... adicione isso em
    alguns blocos"). `valores_serie`: pontos recentes da métrica (pode ter
    `None` nos primeiros dias, ex: Payoff antes do 1º trade perdedor) —
    variação calculada só sobre os pontos válidos. Usado por Payoff/Fator
    de Recuperação — o card de Expectativa tem layout próprio, ver
    `_card_expectativa_destaque` (esta versão com `justify='space-between'`
    e só 2 filhos deixava um vão enorme quando esticada pra `w='100%'`)."""
    pct, direcao = _variacao_percentual(valores_serie)
    cor_seta = 'green' if direcao == 'up' else ('red' if direcao == 'down' else 'gray')

    tem_grafico = len([v for v in valores_serie if v is not None]) >= 2

    texto = html.Div([
        dmc.Text(titulo, size='xs', c='dimmed'),
        dmc.Text(valor_str, size='md', fw=700, **({'c': cor_valor} if cor_valor else {})),
        ui.delta(pct, direcao),
    ])
    if tem_grafico:
        grafico = dcc.Graph(
            figure=_grafico_sparkline(valores_serie, tema, direcao),
            config={'displayModeBar': False}, style={'width': '64px', 'height': '44px'},
        )
        conteudo = dmc.Group([grafico, texto], gap='sm', wrap='nowrap', justify='space-between')
    else:
        conteudo = texto
    return dmc.Paper(conteudo, radius='md', p='sm', withBorder=True, style={'minWidth': '160px', 'flex': '1'})


def _mini_stat_expectativa(titulo: str, valor: float, tema: str, moeda: str = 'BRL') -> html.Div:
    """Um dos 3 sub-indicadores (Melhor/Pior/Atual) do card de destaque da
    Expectativa Matemática — ver `_card_expectativa_destaque`."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    cor = p['green'] if valor > 0 else (p['red'] if valor < 0 else p['text2'])
    return html.Div([
        dmc.Text(titulo, size='xs', c='dimmed'),
        dmc.Text(metricas.formatar_moeda(valor, moeda), size='md', fw=700, style={'color': cor}),
    ])


def _card_expectativa_destaque(serie_expectativa: list, tema: str, moeda: str = 'BRL') -> dmc.Paper:
    """Card de destaque da Expectativa Matemática (2026-07-31, pedido:
    "ficou um espaço muito grande entre o mini gráfico e os dados...
    Expectativa Matemática - Melhor Desempenho / Pior Desempenho e Atual.
    Se ainda sobrar espaço vazio, coloque um breve feedback") — o
    `_card_com_sparkline` genérico usava `justify='space-between'` com só
    2 filhos (gráfico + texto), o que numa largura de 100% deixava um vão
    enorme no meio (visível no screenshot). Aqui o espaço é preenchido com
    conteúdo de verdade: Melhor/Pior/Atual lado a lado (mesmo padrão de
    Vencedora/Perdedora já usado em "Análise de Estratégia"), e um
    feedback dinâmico (`dt.feedback_expectativa`) embaixo se ainda sobrar
    espaço."""
    validos = [v for v in serie_expectativa if v is not None]
    pct, direcao = _variacao_percentual(serie_expectativa)
    cor_seta = 'green' if direcao == 'up' else ('red' if direcao == 'down' else 'gray')


    if not validos:
        return dmc.Paper('Sem trades reais suficientes pra calcular a Expectativa ainda.',
                          radius='md', p='lg', withBorder=True, style={'width': '100%', 'fontSize': '12px'})

    atual, melhor, pior = validos[-1], max(validos), min(validos)
    cor_atual = 'green' if atual > 0 else ('red' if atual < 0 else None)

    # TUDO numa linha só (2026-07-31, feedback com screenshot anotado:
    # "coloque na mesma linha... veja o espaço vazio no meio") — a 1ª
    # versão separava título+número+seta (linha 1, `justify=
    # 'space-between'` só com ELE e o gráfico) de Melhor/Pior/Atual
    # (linha 2 embaixo), deixando um vão enorme no meio da linha 1 (só 2
    # filhos esticados pras pontas). Um único `dmc.Group` com todos os 5
    # itens se distribui e preenche a largura toda sem sobra.
    linha = dmc.Group([
        html.Div([
            dmc.Text('Expectativa Matemática', size='sm', c='dimmed'),
            dmc.Text(metricas.formatar_moeda(atual, moeda), size='xl', fw=700,
                      **({'c': cor_atual} if cor_atual else {})),
            ui.delta(pct, direcao),
        ]),
        _mini_stat_expectativa('Melhor Desempenho', melhor, tema, moeda),
        _mini_stat_expectativa('Pior Desempenho', pior, tema, moeda),
        _mini_stat_expectativa('Atual', atual, tema, moeda),
        dcc.Graph(figure=_grafico_sparkline(serie_expectativa, tema, direcao),
                  config={'displayModeBar': False}, style={'width': '84px', 'height': '60px'})
        if len(validos) >= 2 else None,
    ], justify='space-between', wrap='wrap', align='center')

    feedback = _bloco_o_que_fazer(
        'Melhor/pior valor já alcançado pela expectativa matemática acumulada, e onde ela está agora.',
        dt.feedback_expectativa(serie_expectativa, moeda))

    return dmc.Paper([linha, feedback], radius='md', p='lg', withBorder=True, style={'width': '100%'})


def _grade_risco_retorno_html(grade: dict, tema: str = 'light') -> html.Div:
    """Grade visual Risco×Retorno×Taxa de Acerto (2026-08-21) — 2ª
    versão, bem mais sutil que a 1ª (feedback do Jesué: "muito poluído",
    "eu imaginei algo parecido com o progress tracker"): quadrados
    pequenos SEM texto (mesmo padrão de `_bloco_progress_tracker` —
    células de 12px, heatmap estilo GitHub), em tom claro/transparente
    (`_hex_para_rgba` sobre `PALETA_GAUGE`, mesma técnica do Progress
    Tracker — cores do dict `C` são `var(--x)`, não dá pra baixar opacidade
    delas direto). SÓ a célula que é a posição real do operador agora
    (linha × coluna reais, ambas `destaque`) fica na cor cheia/viva — o
    resto do grid inteiro fica esmaecido, a única cor viva já é o
    destaque, sem precisar de anel/borda por cima. Legenda (LOSS/0x0/
    GAIN) logo abaixo, mesmo padrão "Menos...Mais" do Progress Tracker."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    cor_hex_estado = {'gain': p['green'], 'loss': p['red'], '0x0': p['blue']}
    n_cols = len(grade['colunas'])
    filhos = [html.Div()]  # canto vazio, acima dos rótulos de linha
    for col in grade['colunas']:
        filhos.append(html.Div(col['label'], style={
            'fontSize': '11px', 'fontWeight': '700', 'textAlign': 'center', 'fontFamily': FONTS['mono'],
            'color': C['gold'] if col['destaque'] else C['text2'],
            'paddingBottom': '4px',
            'borderBottom': f"2px solid {C['gold'] if col['destaque'] else 'transparent'}",
        }))
    for linha in grade['linhas']:
        filhos.append(html.Div(linha['label'], style={
            'fontSize': '11px', 'fontWeight': '700', 'textAlign': 'right', 'fontFamily': FONTS['mono'],
            'color': C['gold'] if linha['destaque'] else C['text2'],
            'paddingRight': '8px', 'display': 'flex', 'alignItems': 'center', 'justifyContent': 'flex-end',
            'borderRight': f"2px solid {C['gold'] if linha['destaque'] else 'transparent'}",
        }))
        for cel in linha['celulas']:
            hex_cor = cor_hex_estado[cel['estado']]
            cor_fundo = hex_cor if cel['destaque'] else _hex_para_rgba(hex_cor, 0.18)
            filhos.append(html.Div(style={
                'width': '12px', 'height': '12px', 'borderRadius': '3px', 'background': cor_fundo,
                'justifySelf': 'center', 'alignSelf': 'center', 'margin': '2px 0',
            }))
    grade_html = html.Div(filhos, style={
        'display': 'grid', 'gridTemplateColumns': f"64px repeat({n_cols}, 1fr)",
        'overflowX': 'auto', 'marginTop': '10px', 'alignItems': 'center',
    })
    legenda = html.Div([
        html.Div([
            html.Div(style={'width': '11px', 'height': '11px', 'borderRadius': '2px',
                             'background': cor_hex_estado[estado], 'marginRight': '5px', 'flexShrink': '0'}),
            html.Span(rotulo, style={'fontSize': '11px', 'color': C['text2']}),
        ], style={'display': 'flex', 'alignItems': 'center'})
        for estado, rotulo in (('loss', 'LOSS — abaixo do equilíbrio'),
                                ('0x0', '0x0 — equilíbrio exato'),
                                ('gain', 'GAIN — acima do equilíbrio'))
    ], style={'display': 'flex', 'gap': '16px', 'flexWrap': 'wrap', 'marginTop': '10px', 'marginBottom': '4px'})
    return html.Div([grade_html, legenda])


def _card_expectativa_risco_retorno(taxa_acerto: float | None, payoff: float | None,
                                      tema: str = 'light') -> dmc.Paper:
    """Card "Expectativa: Risco × Retorno" (fórmula clássica de equilíbrio
    R:R, 2026-08-13/21) — mostra a GRADE completa (`_grade_risco_retorno_
    html`), não mais mini-stats de texto: a 1ª versão repetia Taxa de
    Acerto/Payoff que já têm card próprio no Dashboard (feedback do
    Jesué: "você acabou repetindo alguns indicadores que já existiam... eu
    esperava uma representação gráfica, parecida com essa tabela que o
    professor mostrou"). Mesma moldura visual de `_card_expectativa_
    destaque` (Paper + `_bloco_o_que_fazer`)."""
    resultado = dt.avaliar_expectativa_risco_retorno(taxa_acerto, payoff)
    if not resultado.get('tem_dado'):
        return dmc.Paper(resultado.get('mensagem', 'Sem dado suficiente ainda.'),
                          radius='md', p='lg', withBorder=True, style={'width': '100%', 'fontSize': '12px'})

    cor_zona = resultado['cor_acao']
    label_zona = {'positiva': 'Faixa Positiva', 'negativa': 'Faixa Negativa', 'neutra': 'Equilíbrio'}[resultado['zona']]
    grade = dt.montar_grade_risco_retorno(taxa_acerto, payoff)

    cabecalho = html.Div([
        dmc.Text('Expectativa: Risco × Retorno', size='sm', c='dimmed'),
        dmc.Group([
            dmc.Text(f"{resultado['expectativa_r']:+.2f}R", size='xl', fw=700, c=cor_zona),
            dmc.Badge(label_zona, size='xs', color=cor_zona, variant='light'),
        ], gap='xs', align='center'),
    ])

    feedback = _bloco_o_que_fazer(
        'Compara sua taxa de acerto e seu payoff reais (ganho médio ÷ perda média) contra a fronteira de '
        'equilíbrio matemático de Risco×Retorno×Taxa de Acerto: pra cada combinação de risco:retorno existe '
        'uma taxa de acerto mínima abaixo da qual a expectativa vira negativa, não importa quão disciplinado '
        'seja o resto do gerenciamento. Linha e coluna douradas na grade abaixo são o SEU payoff e a SUA taxa '
        'de acerto reais — a célula onde elas se cruzam é sua posição agora.',
        resultado)

    return dmc.Paper([cabecalho, _grade_risco_retorno_html(grade, tema), feedback],
                      radius='md', p='lg', withBorder=True, style={'width': '100%'})


def _bloco_breakdown_diario(titulo: str, dados: dict) -> html.Div:
    linhas = [
        html.Div([
            html.Span(chave.replace('_', ' ').title(), style={'flex': '1', 'fontSize': '12px'}),
            html.Span(str(v['n']), style={'width': '34px', 'textAlign': 'right', 'fontSize': '12px',
                                           'fontFamily': FONTS['body']}),
            html.Span(f"R$ {v['saldo']:+.0f}", style={
                'width': '90px', 'textAlign': 'right', 'fontSize': '12px', 'fontFamily': FONTS['body'],
                'color': C['green'] if v['saldo'] > 0 else (C['red'] if v['saldo'] < 0 else C['text2']),
            }),
        ], style={'display': 'flex', 'padding': '4px 0', 'borderBottom': f'1px solid {C["border"]}'})
        for chave, v in dados.items()
    ] or [html.Div('Sem dados.', style={'fontSize': '12px', 'color': C['text2']})]
    return _bloco_tradezella(titulo, html.Div(linhas))


_ROTULO_DIRECAO_OPERACAO = {'long': 'Compra', 'short': 'Venda'}


def _tabela_melhor_por(titulo: str, dados: dict, rotulos_grupo: dict | None = None) -> html.Div:
    """'Melhor estratégia por X' (janela/direção/ativo/categoria) — ver
    `dt.analise_estrategia`. Cada grupo só aparece se alguma estratégia
    atingiu `dt.ANALISE_ESTRATEGIA_MIN_AMOSTRA` NAQUELE recorte; texto
    explícito quando não há nenhum grupo qualificado, em vez de bloco vazio
    sem explicação."""
    nomes = _mapa_nomes_estrategias()
    rotulos_grupo = rotulos_grupo or {}
    if not dados:
        linhas = [html.Div(f'Amostra insuficiente (mínimo {dt.ANALISE_ESTRATEGIA_MIN_AMOSTRA} trades por grupo).',
                           style={'fontSize': '12px', 'color': C['text2']})]
    else:
        linhas = []
        for chave, info in sorted(dados.items(), key=lambda kv: -kv[1]['saldo']):
            rotulo_chave = rotulos_grupo.get(chave, str(chave).replace('_', ' ').title())
            nome_estrategia = nomes.get(info['estrategia'], str(info['estrategia']).replace('_', ' ').title())
            saldo = info['saldo']
            cor = C['green'] if saldo > 0 else (C['red'] if saldo < 0 else C['text2'])
            linhas.append(html.Div([
                html.Span(rotulo_chave, style={'flex': '1', 'fontSize': '12px', 'color': C['text2']}),
                html.Span(nome_estrategia, style={'flex': '1.3', 'fontSize': '12px', 'fontWeight': '600'}),
                html.Span(f"R$ {saldo:+.0f} ({info['n']})", style={
                    'width': '110px', 'textAlign': 'right', 'fontSize': '12px',
                    'fontFamily': FONTS['body'], 'color': cor,
                }),
            ], style={'display': 'flex', 'padding': '4px 0', 'borderBottom': f'1px solid {C["border"]}'}))
    return _bloco_tradezella(titulo, html.Div(linhas))


def _icone(nome_tabler: str, tamanho: int = 13, cor: str | None = None, **kwargs) -> DashIconify:
    """Ícone padrão (Tabler, via `dash_iconify`) — substitui os glifos
    Unicode/emoji soltos usados antes como ícone de status/botão (2026-08-03,
    pedido do Jesué: "REMOVA TODOS OS EMOJIS... identidade visual mais
    refinada com ícones estilizados", mesmo padrão TradeZella já usado em
    `diario_app_classico.py` desde a Fase 2)."""
    if cor:
        kwargs['color'] = cor
    return DashIconify(icon=nome_tabler, width=tamanho, **kwargs)


def _texto_com_icone(nome_tabler: str, texto: str, cor: str | None = None, tamanho: int = 13):
    """Ícone + texto lado a lado — substitui o padrão antigo de prefixar uma
    string crua com um glifo emoji (`f'⚠ {texto}'`, `f'✔ {texto}'`, etc.).
    Retorna uma LISTA (não um `html.Span`) de propósito: usável direto como
    `children` de qualquer componente (`html.Div(_texto_com_icone(...))`) ou
    dentro de uma lista maior (`html.Span(['prefixo: ', *_texto_com_icone(...)])`)."""
    return [_icone(nome_tabler, tamanho=tamanho, cor=cor), f' {texto}']


def _marca_mini_carregamento(tamanho: str = 'mini') -> html.Div:
    """Versão compacta da marca Anticovardia (mesmas camadas/animação do
    splash de `assets/preloader.css`, só menor) — usada como
    `custom_spinner` de todo `dcc.Loading` do sistema, no lugar do spinner
    genérico `type='dot'` de antes. `tamanho`: 'mini' (~40px, dentro de
    card) ou 'media' (~76px, overlay de troca de painel/ativo)."""
    classe_tam = 'sq-pre-marca--mini' if tamanho == 'mini' else 'sq-pre-marca--media'
    return html.Div(className=f'sq-pre-marca {classe_tam}', children=[
        html.Div(className='sq-pre-halo'),
        html.Div(className='sq-pre-anel sq-pre-anel--1'),
        html.Div(className='sq-pre-anel sq-pre-anel--2'),
        html.Div(className='sq-pre-logo-wrap', children=[
            html.Img(className='sq-pre-logo-img', src='/assets/anticovardia_av.png'),
            html.Div(className='sq-pre-sheen'),
        ]),
    ])


def _card_estrategia_destaque(titulo: str, icone_tabler: str, info: dict | None, cor_dmc: str) -> dmc.Card:
    """Estratégia Vencedora/Perdedora, destacada de forma ilustrada (pedido
    explícito do docx: "coloque em destaque de forma ilustrativa — por
    exemplo, um troféu ou medalha"). `dmc.Card` + `dmc.ThemeIcon` real
    (item F, Fase 2.6) — `cor_dmc` é um nome de cor Mantine ('green'/
    'red'), não mais a string CSS var `C[...]` usada antes. `icone_tabler`
    era um emoji (🏆/📉) até 2026-08-03, agora um nome de ícone Tabler."""
    nomes = _mapa_nomes_estrategias()
    if info is None:
        conteudo = dmc.Text(f'Amostra insuficiente ainda (mínimo {dt.ANALISE_ESTRATEGIA_MIN_AMOSTRA} trades).',
                             size='sm', c='dimmed')
    else:
        nome = nomes.get(info['estrategia'], str(info['estrategia']).replace('_', ' ').title())
        saldo = info['saldo']
        cor_saldo = 'green' if saldo > 0 else ('red' if saldo < 0 else 'dimmed')
        conteudo = html.Div([
            dmc.Text(nome, size='lg', fw=700),
            dmc.Text(f"R$ {saldo:+.2f} em {info['n']} operações", size='sm', c=cor_saldo, mt=4),
        ])
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone(icone_tabler, tamanho=18), color=cor_dmc, variant='light', radius='xl', size='lg'),
            dmc.Text(titulo, size='sm', fw=600, c='dimmed'),
        ], mb='sm'),
        conteudo,
    ], withBorder=True, shadow='sm', radius='lg', p='lg', className='tz-card',
       style={'flex': '1', 'minWidth': '220px'})


def _conteudo_mentor_ia(cache: dict | None) -> html.Div:
    """Corpo do bloco Mentor de IA — texto cacheado (se houver) ou
    `dmc.Skeleton` (placeholder cinza pulsante — item F, Fase 2.6, real
    componente de loading em vez de só texto estático) quando ainda não
    foi gerado. Usado tanto no render inicial quanto como retorno da
    callback, pra manter os dois caminhos idênticos."""
    if not cache or not cache.get('texto'):
        return html.Div([
            dmc.Skeleton(height=12, width='90%', mb='xs'),
            dmc.Skeleton(height=12, width='75%', mb='xs'),
            dmc.Skeleton(height=12, width='60%'),
            dmc.Text('Ainda não gerada. Clique em "Gerar análise de hoje".', size='xs', c='dimmed', mt='sm'),
        ])
    gerado_em = cache.get('gerado_em', '')
    try:
        horario = datetime.fromisoformat(gerado_em).strftime('%d/%m %H:%M')
    except ValueError:
        horario = gerado_em
    return html.Div([
        dcc.Markdown(cache['texto'], style={'fontSize': '14px', 'lineHeight': '1.6'}),
        dmc.Text(f"Gerado em {horario} · {cache.get('modelo_usado', '')} · "
                 f"{cache.get('tokens_usados', 0)} tokens", size='xs', c='dimmed', mt='sm'),
    ])


def _bloco_mentor_ia() -> dmc.Card:
    """Mentor de IA — análise retrospectiva diária (item D, "upgrade
    diario.docx", 2026-07-30): curva de aprendizagem, evolução operacional/
    estratégica, próximos passos, tom DIRETO e objetivo. Reusa o MESMO hub
    Gemini/OpenRouter do chat (`ai_analyst._despachar_para_modelo`), nunca
    uma chamada própria. `dmc.Card`/`dmc.Button` reais (item F, Fase 2.6).

    Cadência de 1x/dia é só uma SUGESTÃO da UI (rótulo do botão muda pra
    "Gerar nova análise" depois da 1ª geração do dia) — nunca um bloqueio,
    porque o Jesué pode querer regenerar manualmente. O botão em si nunca é
    recriado por sua própria callback (evitaria resetar n_clicks) — só o
    `children` de `diario-mentor-ia-conteudo` e o rótulo do botão mudam."""
    cache = ai_analyst.carregar_analise_diaria()
    hoje = date.today().isoformat()
    ja_gerou_hoje = bool(cache) and cache.get('data') == hoje
    return dmc.Card([
        dmc.Group([
            dmc.ThemeIcon(_icone('tabler:compass', tamanho=18), color='yellow', variant='light', radius='xl', size='lg'),
            dmc.Text('Mentor de IA — Evolução Operacional', size='sm', fw=600),
            dmc.Button(
                'Gerar nova análise' if ja_gerou_hoje else 'Gerar análise de hoje',
                id='btn-gerar-mentor-ia', n_clicks=0, variant='light', color='gray',
                size='xs', radius='xl', ml='auto',
            ),
        ], mb='md'),
        dcc.Loading(
            **ui.PROPS_CARREGAMENTO,
            id='loading-mentor-ia', custom_spinner=_marca_mini_carregamento(),
            children=html.Div(_conteudo_mentor_ia(cache), id='diario-mentor-ia-conteudo'),
        ),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mt='md', className='tz-card')


_ROTULO_EIXO_ANTICOVARDIA = {
    'win_rate': 'Taxa de Acerto',
    'profit_factor': 'Fator de Lucro',
    'avg_win_loss': 'Ganho/Perda Médio',
    'recovery_factor': 'Fator de Recuperação',
    'max_drawdown': 'Drawdown Máximo',
    'consistencia': 'Consistência',
}


_ORDEM_EIXOS_ANTICOVARDIA = ['win_rate', 'profit_factor', 'avg_win_loss',
                             'recovery_factor', 'max_drawdown', 'consistencia']


def _grafico_radar_anticovardia(eixos: dict, tema: str) -> go.Figure:
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    categorias = [_ROTULO_EIXO_ANTICOVARDIA[e] for e in _ORDEM_EIXOS_ANTICOVARDIA]
    valores = [eixos.get(e, 0.0) for e in _ORDEM_EIXOS_ANTICOVARDIA]
    r_fechado = valores + [valores[0]]
    theta_fechado = categorias + [categorias[0]]

    # A 1ª tentativa de "gradiente" (N cópias do mesmo polígono encolhidas
    # em direção ao centro) foi um erro: como os 6 eixos quase nunca têm o
    # MESMO valor, cada cópia é uma versão IRREGULAR do polígono, e cópias
    # concêntricas de um polígono irregular não formam faixas suaves — as
    # arestas de cada camada cruzam as das outras, criando o efeito
    # "estrela"/crivo de linhas visto no comparativo direto com o
    # TradeZella real (2026-07-31: "não é fluido e clean... cheio de
    # pontos"). O TradeZella usa preenchimento SÓLIDO de tom único, sem
    # gradiente de verdade — Scatterpolar também não suporta `fillgradient`
    # nativo (só o Scatter cartesiano, ver `_grafico_evolucao_saldo`), então
    # replicar o "clean" real é exatamente isto: uma única camada.
    fig = go.Figure(go.Scatterpolar(
        r=r_fechado, theta=theta_fechado, fill='toself',
        fillcolor=_hex_para_rgba(p['gold'], 0.35), line=dict(color=p['gold'], width=2),
        showlegend=False,
    ))
    fig.update_layout(
        # Template unico do sistema (Fase 2.4, 2026-08-26) — antes cada figura
        # herdava a Open Sans do Plotly e desenhava grade com cor propria.
        template=dtok.template_plotly(tema),
        # Mesmo cuidado de `_radar_roda_vida`: `autorange=False` + `tickvals`
        # explícitos, senão o Plotly quebra a escala com variância baixa.
        # `gridshape='linear'` (feedback: "deixe o gráfico quadrado/
        # hexagonal ao invés de redondo") troca o grid circular padrão por
        # um polígono reto nos mesmos 6 eixos. `showticklabels=False`
        # (2026-07-31, "não tem números no meio" no real) esconde os
        # números 0/20/40/.../100 que poluíam o centro do gráfico — o grid
        # em si continua visível, só o rótulo numérico some.
        polar=dict(bgcolor='rgba(0,0,0,0)', gridshape='linear',
                   radialaxis=dict(visible=True, range=[0, 100], autorange=False,
                                    tickvals=[0, 20, 40, 60, 80, 100], showticklabels=False,
                                    gridcolor=p['border']),
                   angularaxis=dict(tickfont=dict(size=9, color=p['text']), gridcolor=p['border'])),
        paper_bgcolor='rgba(0,0,0,0)', showlegend=False, margin=dict(l=30, r=30, t=20, b=20),
        height=280, autosize=True,
    )
    return fig


def _regua_score_mini(rotulo: str, score: float | None, tema: str = 'light') -> html.Div:
    """Versão MINI (uma linha, fonte pequena) da régua degradê de
    `_barra_anticovardia_score` — sem eixo 0-100, sem espaço reservado pro
    gráfico Plotly. Usada no card Saldo Líquido no lugar da seta de
    variação % (2026-08-06, pedido do Jesué: "no lugar, coloque o meu
    ranking dentro de uma escala visual... em fonte menor o meu nível de
    anticovardia (score e disciplina)") — chamada 2x ali, uma pro
    Anticovardia Score, uma pro Discipline Score."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    if score is None:
        return html.Div([
            dmc.Text(rotulo, size='10px', c='dimmed', style={'whiteSpace': 'nowrap'}),
            dmc.Text('—', size='10px', c='dimmed'),
        ], style={'display': 'flex', 'justifyContent': 'space-between', 'marginTop': '3px'})
    pct = max(0.0, min(score, 100.0))
    cor_marcador = p['red'] if score < 33 else (p['yellow'] if score < 66 else p['green'])
    barra = html.Div(html.Div(style={
        'position': 'absolute', 'left': f'calc({pct}% - 4px)', 'top': '-2px',
        'width': '8px', 'height': '8px', 'borderRadius': '50%',
        'background': cor_marcador, 'border': f"1.5px solid {p['panel']}",
    }), style={
        'position': 'relative', 'height': '4px', 'borderRadius': '2px', 'flex': '1',
        'background': f"linear-gradient(to right, {p['red']}, {p['yellow']}, {p['green']})",
        'margin': '0 6px', 'minWidth': '36px',
    })
    return html.Div([
        dmc.Text(rotulo, size='10px', c='dimmed', style={'whiteSpace': 'nowrap'}),
        barra,
        dmc.Text(f"{score:.0f}", size='10px', fw=700),
    ], style={'display': 'flex', 'alignItems': 'center', 'marginTop': '3px'})


def _barra_anticovardia_score(score: float, tema: str = 'light') -> html.Div:
    """Barra de gradiente 0-100 (vermelho→amarelo→verde) com marcador na
    posição do score — o TradeZella mostra o Zella Score como BARRA
    horizontal degradê, não anel (2026-07-31, feedback: "O Anticovardia
    Score é em barra, e não em círculo"). Sem componente DMC pronto pra
    isso (`RingProgress` é círculo; `ProgressRoot` não faz gradiente
    contínuo nem marcador de posição livre) — construído com CSS puro
    (`linear-gradient` + marcador posicionado via `left: calc(pct% - r)`),
    mesmo padrão de outros widgets sem equivalente pronto no projeto."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    pct = max(0.0, min(score, 100.0))
    cor_marcador = p['red'] if score < 33 else (p['yellow'] if score < 66 else p['green'])
    return html.Div([
        html.Div(html.Div(style={
            'position': 'absolute', 'left': f'calc({pct}% - 8px)', 'top': '-4px',
            'width': '16px', 'height': '16px', 'borderRadius': '50%',
            'background': cor_marcador, 'border': f"2px solid {p['panel']}",
            'boxShadow': '0 1px 3px rgba(0,0,0,0.35)',
        }), style={
            'position': 'relative', 'height': '8px', 'borderRadius': '4px',
            'background': f"linear-gradient(to right, {p['red']}, {p['yellow']}, {p['green']})",
        }),
        html.Div([
            html.Span(str(v), style={'fontSize': '11px', 'color': p['text2'], 'fontFamily': FONTS['body']})
            for v in (0, 20, 40, 60, 80, 100)
        ], style={'display': 'flex', 'justifyContent': 'space-between', 'marginTop': '6px'}),
    ], style={'width': '100%', 'padding': '8px 4px 0 4px'})


def _bloco_anticovardia_score(tema: str = 'light') -> dmc.Card:
    """Anticovardia Score — `dmc.Card` real com o radar Plotly (sem
    equivalente DMC pronto, mantido) + a barra degradê
    `_barra_anticovardia_score` pro score final (item F — TradeZella usa
    barra, não anel/círculo, ver docstring da barra)."""
    resultado = dt.calcular_anticovardia_score()
    if resultado['score'] is None:
        return dmc.Card('Sem trades reais suficientes pra calcular o Anticovardia Score ainda.',
                         withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', w='100%',
                         style={'fontSize': '12px', 'color': C['text2']})
    score = resultado['score']
    return dmc.Card([
        dmc.Text('Anticovardia Score', size='sm', fw=600, mb='sm'),
        dcc.Graph(figure=_grafico_radar_anticovardia(resultado['eixos'], tema),
                  config={'displayModeBar': False, 'responsive': True}, style={'width': '100%'}),
        _barra_anticovardia_score(score, tema),
        dmc.Group([
            dmc.Text(f"Seu Anticovardia Score: {score:.1f}", size='sm', fw=700,
                      className='tz-numero-animado'),
        ], justify='flex-start', mt='sm'),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


_ROTULO_EIXO_DISCIPLINA = {
    'checklist_pretrade': 'Checklist Pré-Mercado',
    'checklist_estrategia': 'Checklist da Estratégia',
    'risco': 'Gerenciamento de Risco',
    'coaching_checkin': 'Check-in de Coaching',
}


def _bloco_discipline_score(tema: str = 'light') -> dmc.Card:
    """Pontos de Disciplina (Playbook, 2026-08-02) — complemento (NÃO
    substituto) do Anticovardia Score: aquele mede resultado financeiro,
    este mede aderência ao PROCESSO (checklist pré-mercado, checklist da
    estratégia, gerenciamento de risco, check-in de coaching). Mesma fonte
    (`dt.calcular_discipline_score`) usada aqui e em Bem-Estar — visual mais
    simples que o radar do Anticovardia (4 barras `dmc.Progress`, não há
    referência visual do TradeZella pra essa métrica nova)."""
    resultado = dt.calcular_discipline_score()
    if resultado['score'] is None:
        return dmc.Card('Sem trades reais suficientes pra calcular os Pontos de Disciplina ainda.',
                         withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', w='100%',
                         className='tz-card', style={'fontSize': '12px', 'color': C['text2']})
    barras = []
    for chave, rotulo in _ROTULO_EIXO_DISCIPLINA.items():
        valor = resultado['eixos'].get(chave)
        barras.append(dmc.Stack([
            dmc.Group([
                dmc.Text(rotulo, size='xs', c=C['text2']),
                dmc.Text(f"{valor:.0f}" if valor is not None else '—', size='xs', fw=700),
            ], justify='space-between'),
            dmc.Progress(value=valor or 0, color='yellow', size='sm', radius='xl'),
        ], gap=4, mb='xs'))
    return dmc.Card([
        dmc.Text('Pontos de Disciplina', size='sm', fw=600, mb='sm'),
        html.Div(barras),
        dmc.Group([
            dmc.Text(f"{resultado['score']:.1f}", size='sm', fw=700, className='tz-numero-animado'),
        ], justify='flex-start', mt='sm'),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


def _bloco_trades_recentes(tema: str = 'light') -> dmc.Card:
    """Trades Recentes (item F — bloco condensado que faltava, 2026-07-31:
    "você não está mostrando o bloco de trades recentes no dashboard,
    como é no TradeZella"). Lista os últimos `dt.trades_recentes` trades
    reais num formato compacto (data/ativo/direção/estratégia/R-múltiplo/
    resultado) — prévia rápida, não substitui o Histórico (que tem
    filtro completo + edição)."""
    linhas = dt.trades_recentes(n=8)
    if not linhas:
        return dmc.Card('Nenhum trade real lançado ainda.', withBorder=True, shadow='sm',
                         radius='lg', p='lg', mb='md', w='100%', className='tz-card',
                         style={'fontSize': '12px', 'color': C['text2']})
    nomes_estrategias = _mapa_nomes_estrategias()

    def _celula(conteudo, largura, alinhar='left'):
        return html.Div(conteudo, style={'width': largura, 'textAlign': alinhar, 'flexShrink': '0'})

    cabecalho = dmc.Group([
        _celula(dmc.Text('Data', size='xs', c='dimmed'), '70px'),
        _celula(dmc.Text('Ativo', size='xs', c='dimmed'), '55px'),
        _celula(dmc.Text('Direção', size='xs', c='dimmed'), '65px'),
        dmc.Text('Estratégia', size='xs', c='dimmed', style={'flex': '1'}),
        _celula(dmc.Text('R-Múltiplo', size='xs', c='dimmed'), '80px', 'right'),
        _celula(dmc.Text('Resultado', size='xs', c='dimmed'), '90px', 'right'),
    ], wrap='nowrap', gap='xs', style={'padding': '0 4px 6px 4px'})

    linhas_ui = [cabecalho]
    for t in linhas:
        saldo = t['saldo_operacao_reais']
        cor_saldo = 'green' if saldo > 0 else ('red' if saldo < 0 else 'dimmed')
        r_mult = t['r_multiple']
        direcao_label = _ROTULO_DIRECAO_OPERACAO.get(t['tipo_operacao'], t['tipo_operacao'])
        cor_direcao = 'blue' if t['tipo_operacao'] == 'long' else 'grape'
        nome_estrategia = nomes_estrategias.get(t['estrategia'], t['estrategia']) if t['estrategia'] else '—'
        linhas_ui.append(dmc.Group([
            _celula(dmc.Text(t['data_op'], size='xs'), '70px'),
            _celula(dmc.Text(t['ativo'], size='xs', fw=600), '55px'),
            _celula(dmc.Badge(direcao_label, color=cor_direcao, variant='light', size='sm'), '65px'),
            dmc.Text(nome_estrategia, size='xs', c='dimmed', truncate=True, style={'flex': '1'}),
            _celula(dmc.Text(f"{r_mult:+.2f}R" if r_mult is not None else '—', size='xs'), '80px', 'right'),
            _celula(dmc.Text(f"R$ {saldo:+.2f}", size='xs', fw=700, c=cor_saldo), '90px', 'right'),
        ], wrap='nowrap', gap='xs', style={'padding': '6px 4px', 'borderTop': f"1px solid {C['border']}"}))

    return dmc.Card([
        dmc.Text('Trades Recentes', size='sm', fw=600, mb='sm'),
        html.Div(linhas_ui),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


def _grafico_duracao_performance(tema: str = 'light') -> go.Figure:
    """Scatter Duração × Resultado (item F, fase 5 — "Trade Duration
    Performance" do TradeZella). Um ponto por trade real com os dois
    timestamps preenchidos (`dt.dados_duracao_performance` — boa parte da
    base não tem, amostra parcial por natureza), cor por sinal do saldo
    (verde ganho/vermelho perda), eixo X em minutos, eixo Y em R$."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    linhas = dt.dados_duracao_performance()
    fig = go.Figure()
    if linhas:
        duracoes = [t['duracao_minutos'] for t in linhas]
        saldos = [t['saldo_operacao_reais'] for t in linhas]
        cores = [p['green'] if s > 0 else (p['red'] if s < 0 else p['text2']) for s in saldos]
        textos = [f"{t['ativo']} · {_ROTULO_DIRECAO_OPERACAO.get(t['tipo_operacao'], t['tipo_operacao'])} · {t['data_op']}"
                  for t in linhas]
        fig.add_trace(go.Scatter(
            x=duracoes, y=saldos, mode='markers',
            marker=dict(color=cores, size=8, opacity=0.75, line=dict(width=1, color=p['panel'])),
            text=textos, hovertemplate='%{text}<br>Duração: %{x:.0f} min<br>Resultado: R$ %{y:.2f}<extra></extra>',
        ))
        fig.add_hline(y=0, line_width=1, line_color=p['border'])
    fig.update_layout(
        # Template unico do sistema (Fase 2.4, 2026-08-26) — antes cada figura
        # herdava a Open Sans do Plotly e desenhava grade com cor propria.
        template=dtok.template_plotly(tema),
        paper_bgcolor=p['panel'], plot_bgcolor=p['panel'],
        font=dict(family=FONTS['body'], color=p['text2'], size=10),
        margin=dict(l=45, r=10, t=10, b=35), height=260,
        xaxis=dict(showgrid=True, gridcolor=p['border'], gridwidth=0.5, title='Duração (minutos)'),
        yaxis=dict(showgrid=True, gridcolor=p['border'], gridwidth=0.5, title='R$', zeroline=False),
    )
    return fig


def _bloco_o_que_fazer(descricao: str, resultado: dict) -> html.Div:
    """"O que fazer com isso" (2026-07-31, pedido: "coloque um feedback
    dinâmico e uma descrição... o nosso famoso 'o que fazer com isso'") —
    mesmo padrão já estabelecido em `dashboard.py::_balao_big_players` pros
    velocímetros do hero: descrição FIXA do que o gráfico mostra +
    veredito DINÂMICO calculado do dado real (`resultado`, de
    `dt.feedback_progress_tracker`/`dt.feedback_duracao_performance`), não
    um texto genérico igual sempre."""
    if not resultado.get('tem_dado'):
        corpo = html.Div(resultado.get('mensagem', 'Sem dado suficiente ainda.'),
                          style={'fontSize': '11px', 'color': C['text2'], 'lineHeight': '1.5'})
    else:
        corpo = html.Div([
            html.Span('O que fazer: ', style={'fontWeight': '700', 'color': C['text']}),
            html.Span(resultado['acao_texto'], style={'color': C.get(resultado.get('cor_acao'), C['text2'])}),
        ], style={'fontSize': '11px', 'lineHeight': '1.5'})
    return html.Div([
        html.Div(descricao, style={'fontSize': '11px', 'color': C['text2'], 'lineHeight': '1.5', 'marginBottom': '6px'}),
        corpo,
    ], style={'marginTop': '10px', 'paddingTop': '10px', 'borderTop': f"1px solid {C['border']}",
              'fontFamily': FONTS['body']})


def _bloco_duracao_performance(tema: str = 'light') -> dmc.Card:
    """Card "Desempenho por Duração da Operação" (item F, fase 5) — só
    aparece com conteúdo real; card informativo quando não há amostra
    (a maioria dos trades antigos não tem os 2 timestamps)."""
    linhas = dt.dados_duracao_performance()
    if not linhas:
        return dmc.Card(
            'Sem trades reais com horário de entrada/saída registrado ainda '
            '(precisa dos dois timestamps preenchidos).',
            withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', w='100%',
            className='tz-card', style={'fontSize': '12px', 'color': C['text2']})
    return dmc.Card([
        dmc.Text('Desempenho por Duração da Operação', size='sm', fw=600, mb='sm'),
        dcc.Graph(figure=_grafico_duracao_performance(tema),
                  config={'displayModeBar': False, 'responsive': True}, style={'width': '100%'}),
        _bloco_o_que_fazer(
            'Cada ponto é um trade real (só os com horário de entrada e saída '
            'registrados): duração em minutos no eixo X, resultado em R$ no eixo Y.',
            dt.feedback_duracao_performance(linhas)),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


def _bloco_analise_estrategia(stats_geral: dict, tema: str = 'light') -> html.Div:
    """Painel "Análise de Estratégia" — pedido do docx: "junte os blocos Por
    Ativo, Por Janela, Por Sala/Análise e Por Tags Setup/Erro num painel de
    dashboard estatístico, adicionando melhor estratégia por horário/
    direção/ativo/categoria; destaque a Estratégia Vencedora (troféu/
    medalha) e a Perdedora". O Mentor de IA (item D) também vive aqui dentro
    — pedido explícito do docx: "ainda dentro da Análise de Estratégias
    crie um bloco [do Mentor]". O Anticovardia Score (item F, fase 3,
    redesenho TradeZella) NÃO mora mais aqui dentro — migrou pra coluna
    esquerda do grid assimétrico em `_construir_diario_estatisticas` (Fase
    2.6: composição real de página, não pilha vertical única — ver
    `spec_redesenho_tradezella.md`)."""
    analise = dt.analise_estrategia()
    rotulos_janela = {r['slug']: _formatar_janela(r['slug'])
                       for _, r in dt.listar_janelas(somente_ativas=False).iterrows()}
    # `dmc.SimpleGrid` em vez de `html.Div(display:flex)` cru (2026-07-31,
    # feedback do Jesué: "não gosto desses espaços vazios, organize melhor
    # os elementos") — SimpleGrid divide a linha em células IGUAIS de
    # verdade; um `dmc.Card` dentro de flexbox não estica sozinho e deixava
    # metade da linha em branco quando o card vizinho era mais estreito.
    #
    # Detalhes (Melhor por X + Por Ativo/Janela/Sala/Tags) recolhidos por
    # padrão (2026-07-31, feedback: "deixe Vencedora/Perdedora e Mentor de
    # IA visíveis, o resto contraído, clicando numa seta") — só Vencedora/
    # Perdedora e Mentor de IA ficam sempre visíveis. `dmc.Collapse`
    # testado primeiro e DESCARTADO: reproduzido em isolamento (app Dash
    # mínimo, só um botão + Collapse) que o `opened` setado por callback
    # NUNCA sai de `height:0/display:none` — bug real da combinação DMC/
    # Dash deste projeto, não erro de uso. Troca pro padrão já PROVADO
    # neste arquivo (`alternar_modo_ano`/`btn-diario-cal-config`): conteúdo
    # sempre presente no DOM, só o `style` (`display`) alterna — nenhuma
    # medição de altura envolvida, não pode falhar do mesmo jeito. Botão
    # estático (nunca recriado pela própria callback): o `children` do
    # botão guarda o estado (seta ▼/▲).
    detalhes = html.Div([
        dmc.SimpleGrid([
            _tabela_melhor_por('Melhor por Horário', analise['melhor_por_janela'], rotulos_janela),
            _tabela_melhor_por('Melhor por Direção', analise['melhor_por_direcao'], _ROTULO_DIRECAO_OPERACAO),
        ], cols={'base': 1, 'md': 2}, spacing='md', mb='md'),
        dmc.SimpleGrid([
            _tabela_melhor_por('Melhor por Ativo', analise['melhor_por_ativo']),
            _tabela_melhor_por('Melhor por Categoria', analise['melhor_por_categoria'],
                               dt.ROTULO_CATEGORIA_ESTRATEGIA),
        ], cols={'base': 1, 'md': 2}, spacing='md', mb='md'),
        dmc.SimpleGrid([
            _bloco_breakdown_diario('Por Ativo', stats_geral['por_ativo']),
            _bloco_breakdown_diario('Por Janela', stats_geral['por_janela']),
        ], cols={'base': 1, 'md': 2}, spacing='md', mb='md'),
        dmc.SimpleGrid([
            _bloco_breakdown_diario('Por Sala/Análise', stats_geral['por_sala']),
            _bloco_breakdown_diario('Por Tags Setup/Erro', stats_geral['por_tags_setup_erro']),
        ], cols={'base': 1, 'md': 2}, spacing='md', mb='md'),
    ], id='colapso-analise-estrategia-detalhes', style={'display': 'none'})
    return html.Div([
        dmc.SimpleGrid([
            _card_estrategia_destaque('Estratégia Vencedora', 'tabler:trophy', analise['vencedora'], 'green'),
            _card_estrategia_destaque('Estratégia Perdedora', 'tabler:trending-down', analise['perdedora'], 'red'),
        ], cols={'base': 1, 'md': 2}, spacing='md', mb='md'),
        dmc.Button('Ver detalhes', id='btn-analise-estrategia-detalhes', n_clicks=0,
                   variant='subtle', color='gray', size='xs', mb='sm'),
        detalhes,
        _bloco_mentor_ia(),
    ])


def _hex_para_rgba(hex_cor: str, alpha: float) -> str:
    """Converte '#RRGGBB' pra 'rgba(r,g,b,a)' — Plotly só aceita opacidade
    via rgba(), não hex separado. Usado pelo fill translúcido dos gráficos
    abaixo, que precisam de PALETA_GAUGE (hex literal) por tema."""
    h = hex_cor.lstrip('#')
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f'rgba({r},{g},{b},{alpha})'


def _grafico_evolucao_saldo(stats: dict, tema: str = 'light', moeda: str = 'BRL') -> go.Figure:
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    fig = go.Figure()
    if stats['evolucao_data']:
        cor_por_sinal = {'pos': p['green'], 'neg': p['red']}
        for sinal, xs_seg, ys_seg in metricas.segmentos_cor_por_sinal(
                stats['evolucao_data'], stats['evolucao_saldo_acumulado']):
            cor = cor_por_sinal[sinal]
            extremo = max(ys_seg) if sinal == 'pos' else min(ys_seg)
            fig.add_trace(go.Scatter(
                x=xs_seg, y=ys_seg, mode='lines', line=dict(color=cor, width=2, shape='spline', smoothing=0.3),
                # Gradiente vertical de verdade (`fillgradient`, Plotly
                # nativo — 2026-07-31, feedback "aplique o gradiente em
                # todos os gráficos do dashboard"): transparente na linha
                # de zero, cor sólida no pico/vale do segmento — igual ao
                # "mountain chart" real do TradeZella (verde sólido no
                # topo esmaecendo pra branco perto do eixo).
                fill='tozeroy', fillcolor=_hex_para_rgba(cor, 0.15),
                fillgradient=dict(type='vertical', start=0, stop=extremo,
                                   colorscale=[[0, _hex_para_rgba(cor, 0.0)], [1, _hex_para_rgba(cor, 0.45)]]),
                showlegend=False, hoverinfo='x+y',
            ))
        fig.add_hline(y=0, line_width=1, line_color=p['border'])
    fig.update_layout(
        # Template unico do sistema (Fase 2.4, 2026-08-26) — antes cada figura
        # herdava a Open Sans do Plotly e desenhava grade com cor propria.
        template=dtok.template_plotly(tema),
        paper_bgcolor=p['panel'], plot_bgcolor=p['panel'],
        font=dict(family=FONTS['body'], color=p['text2'], size=10),
        margin=dict(l=45, r=10, t=10, b=30), height=200,
        xaxis=dict(showgrid=False, gridcolor=p['border']),
        yaxis=dict(showgrid=True, gridcolor=p['border'], gridwidth=0.5,
                   title=f'{metricas.simbolo_moeda(moeda)} acumulado', zeroline=False),
        hovermode='x unified',
    )
    return fig


_NOMES_MES = ['', 'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
              'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro']


_DIAS_SEMANA = ['Dom', 'Seg', 'Ter', 'Qua', 'Qui', 'Sex', 'Sáb']


_OPCOES_STATS_CALENDARIO = [
    ('r_multiple', 'R-Multiple'),
    ('daily_pl', 'Daily P/L'),
    ('pontos', 'Pontos'),
    ('n_trades', 'Nº de Trades'),
    ('winrate', 'Day Winrate'),
]


_STATS_CALENDARIO_PADRAO = ['r_multiple', 'daily_pl', 'n_trades', 'winrate']


def _grade_calendario(por_dia: dict, detalhe_dias: dict, ano: int, mes: int,
                       stats_visiveis: list | None = None, tema: str = 'light', moeda: str = 'BRL') -> html.Div:
    """Grade mensal por dia — `html.Div` customizado (mesma razão de
    `diario_app_98.py::_grade_calendario_98`: sem precedente de Plotly
    heatmap no projeto). `detalhe_dias` (`dt.detalhe_dias_calendario`)
    fornece R-multiple médio/Nº trades/Day Winrate/Pontos por dia — ver
    `stats_visiveis` (lista de chaves de `_OPCOES_STATS_CALENDARIO`)
    controlando quais dessas linhas extras aparecem em cada célula. Uma
    coluna extra por linha de semana soma o saldo + conta os dias operados
    daquela semana (item F, fase 4: "total semanal na lateral").

    Cor de célula depende do TEMA (item F, redesenho visual TradeZella,
    conferido nas 3 referências reais do docx): no tema claro
    (`image1.png`) o TradeZella usa fundo PASTEL + texto escuro; no tema
    escuro (`image3.png`) usa fundo saturado + texto claro (já bem
    parecido com o que este calendário sempre teve). Por isso só o tema
    claro troca de paleta aqui — `TZ_PASTEL_CALENDARIO`."""
    stats_visiveis = stats_visiveis if stats_visiveis is not None else _STATS_CALENDARIO_PADRAO
    pastel = TZ_PASTEL_CALENDARIO.get(tema)
    cal = calendar.Calendar(firstweekday=6)  # domingo primeiro
    semanas = cal.monthdayscalendar(ano, mes)

    cabecalho = html.Div([
        html.Div(d, style={'flex': '1', 'textAlign': 'center', 'fontSize': '11px',
                            'color': C['text2'], 'fontFamily': FONTS['body']})
        for d in _DIAS_SEMANA
    ] + [html.Div('Semana', style={'width': '90px', 'textAlign': 'center', 'fontSize': '11px',
                                     'color': C['text2'], 'fontFamily': FONTS['body']})],
        style={'display': 'flex', 'marginBottom': '4px'})

    linhas = [cabecalho]
    for semana in semanas:
        celulas = []
        saldo_semana = 0.0
        dias_operados_semana = 0
        for dia in semana:
            if dia == 0:
                celulas.append(html.Div(style={'flex': '1', 'minHeight': '40px', 'margin': '2px'}))
                continue
            data_iso = f"{ano:04d}-{mes:02d}-{dia:02d}"
            info = por_dia.get(data_iso)
            detalhe = detalhe_dias.get(data_iso)
            if info is None:
                bg, cor_texto = C['bg'], C['text2']
            elif info['saldo'] > 0:
                bg = pastel['green_bg'] if pastel else C['green']
                cor_texto = pastel['texto'] if pastel else C['bg']
                saldo_semana += info['saldo']
                dias_operados_semana += 1
            elif info['saldo'] < 0:
                bg = pastel['red_bg'] if pastel else C['red']
                cor_texto = pastel['texto'] if pastel else C['bg']
                saldo_semana += info['saldo']
                dias_operados_semana += 1
            else:
                bg = pastel['neutro_bg'] if pastel else C['border']
                cor_texto = pastel['texto'] if pastel else C['text2']
                dias_operados_semana += 1
            estilo_celula = {'background': bg, 'borderRadius': TZ_RAIO_CELULA,
                              'flex': '1', 'minHeight': '40px', 'margin': '2px', 'padding': '4px',
                              'color': cor_texto, 'textAlign': 'center'}
            conteudo = [html.Div(str(dia), style={'fontSize': '11px'})]
            if info is not None and 'daily_pl' in stats_visiveis:
                conteudo.append(html.Div(metricas.formatar_moeda(info['saldo'], moeda, casas=0),
                                          style={'fontSize': '11px', 'fontFamily': FONTS['body'], 'fontWeight': '700'}))
            if info is not None and detalhe is not None:
                estilo_extra = {'fontSize': '11px', 'fontFamily': FONTS['body'], 'opacity': '0.85'}
                if 'n_trades' in stats_visiveis:
                    conteudo.append(html.Div(f"{detalhe['n']} trade(s)", style=estilo_extra))
                # R-Multiple e Day Winrate ficam NA MESMA LINHA (conferido em
                # `image2.png`: "-1.14R, 33.33%" é um texto só, não 2 linhas).
                partes_linha = []
                if 'r_multiple' in stats_visiveis:
                    rm = detalhe['r_multiple_medio']
                    partes_linha.append(f"{rm:+.2f}R" if rm is not None else '—R')
                if 'winrate' in stats_visiveis:
                    partes_linha.append(f"{detalhe['taxa_acerto'] * 100:.1f}%")
                if partes_linha:
                    conteudo.append(html.Div(', '.join(partes_linha), style=estilo_extra))
                if 'pontos' in stats_visiveis and detalhe.get('pontos_dia'):
                    # Bug real 2026-08-06 (2ª rodada): nem entre unidades
                    # diferentes (pontos × pips) nem entre ativos da MESMA
                    # unidade (10pts WDO != 10pts WIN) faz sentido somar —
                    # `pontos_dia` só existe quando o dia inteiro é 1 único
                    # ativo (ver docstring de `dt.detalhe_dias_calendario`).
                    info_pontos = detalhe['pontos_dia']
                    conteudo.append(html.Div(f"{info_pontos['total']:+.0f}{info_pontos['unidade']}", style=estilo_extra))
            if info is not None:
                # Clicável só quando há operação no dia — navega pro
                # Histórico já filtrado (ver `clicar_dia_calendario`).
                celulas.append(html.Div(conteudo, id={'type': 'diario-cal-dia', 'index': data_iso},
                                         n_clicks=0, style={**estilo_celula, 'cursor': 'pointer'}))
            else:
                celulas.append(html.Div(conteudo, style=estilo_celula))
        cor_semana = (C['green'] if saldo_semana > 0 else (C['red'] if saldo_semana < 0 else C['text2']))
        celulas.append(html.Div([
            html.Div(metricas.formatar_moeda(saldo_semana, moeda, casas=0),
                      style={'fontSize': '11px', 'fontWeight': '700',
                             'fontFamily': FONTS['body'], 'color': cor_semana}),
            html.Div(f"{dias_operados_semana} dia(s)", style={'fontSize': '11px', 'color': C['text2']}),
        ], style={'width': '90px', 'minHeight': '40px', 'margin': '2px', 'padding': '4px',
                  'textAlign': 'center', 'background': C['panel'], 'borderRadius': TZ_RAIO_CELULA,
                  'boxShadow': TZ_SOMBRA_CARD}))
        linhas.append(html.Div(celulas, style={'display': 'flex'}))
    return html.Div(linhas)


def _conteudo_config_calendario(stats_visiveis: list) -> html.Div:
    """Painel "Display stats" (item F, fase 4) — mesmo padrão de
    `_conteudo_checklist_pre_trade` (Checklist de verdade, marcável), só
    que este PERSISTE a seleção (grava em `store-calendario-stats-
    visiveis` via `atualizar_stats_visiveis_calendario`), ao contrário do
    checklist pré-trade que é ritual efêmero de propósito."""
    return html.Div([
        html.Div('Stats visíveis por dia', style={'fontSize': '12px', 'fontWeight': '600',
                                                    'fontFamily': FONTS['body'],
                                                    'color': C['text'], 'marginBottom': '8px'}),
        dcc.Checklist(
            id='diario-cal-config-itens',
            options=[{'label': rotulo, 'value': chave} for chave, rotulo in _OPCOES_STATS_CALENDARIO],
            value=stats_visiveis, labelStyle={'display': 'inline-block', 'marginRight': '16px', 'fontSize': '12px',
                                               'fontFamily': FONTS['body']},
            inputStyle={'marginRight': '6px'},
        ),
    ], style=_tz_estilo_card({'marginBottom': '8px', 'padding': '14px 16px'}))


def _grade_calendario_anual(por_mes: dict, ano: int, tema: str = 'light', moeda: str = 'BRL') -> html.Div:
    """Grade 4x3 (um trimestre por linha) com o saldo agregado de cada mês
    do ano — usada quando o toggle "Ano Corrente" está ligado. Mesma
    paleta pastel-no-claro/saturado-no-escuro de `_grade_calendario`."""
    pastel = TZ_PASTEL_CALENDARIO.get(tema)
    linhas = []
    for trimestre in range(4):
        celulas = []
        for i in range(3):
            mes_num = trimestre * 3 + i + 1
            info = por_mes.get(f"{ano:04d}-{mes_num:02d}")
            if info is None:
                bg, cor_texto = C['bg'], C['text2']
            elif info['saldo'] > 0:
                bg = pastel['green_bg'] if pastel else C['green']
                cor_texto = pastel['texto'] if pastel else C['bg']
            elif info['saldo'] < 0:
                bg = pastel['red_bg'] if pastel else C['red']
                cor_texto = pastel['texto'] if pastel else C['bg']
            else:
                bg = pastel['neutro_bg'] if pastel else C['border']
                cor_texto = pastel['texto'] if pastel else C['text2']
            celulas.append(html.Div([
                html.Div(_NOMES_MES[mes_num][:3], style={'fontSize': '11px', 'fontWeight': '700'}),
                html.Div(metricas.formatar_moeda(info['saldo'], moeda, casas=0) if info else '—',
                          style={'fontSize': '11px', 'fontFamily': FONTS['body']}),
                html.Div(f"{info['n']} op." if info else '', style={'fontSize': '11px'}),
            ], style={'background': bg, 'borderRadius': TZ_RAIO_CELULA,
                       'flex': '1', 'minHeight': '52px', 'margin': '2px', 'padding': '6px',
                       'color': cor_texto, 'textAlign': 'center'}))
        linhas.append(html.Div(celulas, style={'display': 'flex'}))
    return html.Div(linhas)


def _ranking_confiabilidade_compacto(scores: dict, saldos_por_estrategia: dict, n: int = 3) -> html.Div:
    """Resumo "Confiabilidade por Estratégia" pro Dashboard (2026-08-05,
    item 18 do upgrade "upgrade geral parte 1.docx": "traga o bloco pro
    módulo Estratégias, deixe no Dashboard um ranking das 3 melhores e 3
    piores estratégias por Score — deixe um botão 'ver mais' que leve
    para a tabela completa no módulo Estratégias"). A tabela completa/
    interativa (grid + detalhe expandido por linha) migrou pra
    `diario_app_classico.py::_construir_diario_estrategias` — aqui fica
    só o resumo + navegação (`navegar_para_estrategias`)."""
    nomes = _mapa_nomes_estrategias()
    elegiveis = [(tag, v) for tag, v in scores.items() if v['amostra_suficiente'] and v['score'] is not None]
    if not elegiveis:
        return html.Div('Amostra insuficiente ainda em qualquer estratégia pra entrar no ranking.',
                        style={'fontSize': '12px', 'color': C['text2']})
    ordenado = sorted(elegiveis, key=lambda item: item[1]['score'], reverse=True)
    melhores = ordenado[:n]
    piores = list(reversed(ordenado[-n:])) if len(ordenado) > n else []

    def _linha_ranking(tag, v, cor_score):
        saldo = saldos_por_estrategia.get(tag, {}).get('saldo')
        cor_saldo = C['green'] if (saldo or 0) > 0 else (C['red'] if (saldo or 0) < 0 else C['text2'])
        return html.Div([
            html.Span(nomes.get(tag, tag.replace('_', ' ').title()), style={'flex': '1', 'fontSize': '12px', 'fontWeight': '600'}),
            html.Span(f"R$ {saldo:+.0f}" if saldo is not None else '—', style={
                'width': '90px', 'textAlign': 'right', 'fontSize': '12px', 'fontFamily': FONTS['body'], 'color': cor_saldo}),
            html.Span(f"{v['score']:.0f}", style={
                'width': '46px', 'textAlign': 'right', 'fontSize': '12px', 'fontWeight': '700',
                'fontFamily': FONTS['body'], 'color': cor_score}),
        ], style={'display': 'flex', 'padding': '4px 0', 'borderBottom': f'1px solid {C["border"]}'})

    colunas = [
        html.Div([
            html.Div('Melhores por Score', style={'fontSize': '11px', 'color': C['text2'], 'fontWeight': '600', 'marginBottom': '4px'}),
            *[_linha_ranking(tag, v, C['green']) for tag, v in melhores],
        ], style={'flex': '1', 'minWidth': '220px'}),
    ]
    if piores:
        colunas.append(html.Div([
            html.Div('Piores por Score', style={'fontSize': '11px', 'color': C['text2'], 'fontWeight': '600', 'marginBottom': '4px'}),
            *[_linha_ranking(tag, v, C['red']) for tag, v in piores],
        ], style={'flex': '1', 'minWidth': '220px'}))

    return html.Div([
        html.Div(colunas, style={'display': 'flex', 'gap': '20px', 'flexWrap': 'wrap', 'marginBottom': '10px'}),
        dmc.Button('Ver tabela completa', id='btn-ver-mais-confiabilidade', n_clicks=0,
                   variant='subtle', size='xs', rightSection=DashIconify(icon='tabler:arrow-right', width=14)),
    ])


def _grupo_cards_estatistica(titulo: str, cards: list, crescer: bool = False) -> html.Div:
    """Um grupo rotulado de cards (2026-07-30, feedback: "está meio bagunçado,
    aleatório. Agrupe as quantidades de operações, taxas e valores em blocos
    diferentes") — antes os 15 cards eram uma única fileira sem nenhuma
    ordem lógica visível (contagem, R$ e % intercalados). Agora cada grupo
    tem seu próprio rótulo e uma borda mais sutil que a dos cards
    individuais, só pra indicar "isto pertence junto".

    `crescer=True` (2026-07-31, feedback: "redimensionar os blocos pra
    tirar os espaços vazios" — o grupo "Taxas" com só 2 cards ficava bem
    mais estreito que "Quantidade" ao lado, sobrando um vão vazio até a
    borda direita do container) — faz o grupo crescer (`flex: 1`) pra
    preencher o espaço que sobra na linha, e os cards dentro dele (já
    `flex: 1` em `_card_estatistica`) se espalham por essa largura extra
    em vez de ficarem colados à esquerda."""
    return html.Div([
        ui.rotulo_kpi(titulo),
        html.Div(cards, style={'display': 'flex', 'gap': '10px', 'flexWrap': 'wrap'}),
    ], style={'padding': '14px', 'borderRadius': TZ_RAIO_CARD,
              'background': ui._tinta('neutro', 0.05), 'border': f'1px solid {C["border"]}',
              **({'flex': '1', 'minWidth': '240px'} if crescer else {})})


def _cards_detalhe_estatisticas(stats: dict, tema: str = 'light',
                                  ano: int | None = None, mes: int | None = None,
                                  ativo: list[str] | None = None,
                                  is_simulated: bool = False, id_carteira: int | None = None) -> html.Div:
    """Grupos Quantidade/Taxas/Valores (nome antigo: `_cards_estatisticas`) —
    demovidos pra bloco secundário "Detalhes" quando o header estilo
    TradeZella (`_cards_header_tradezella`) entrou (item F, fase 2,
    2026-07-30). Nenhum dado foi descartado: Wins/Losses/Breakeven/
    Sequências/Max Gain-Loss/Drawdown/Ganho-Perda Total continuam aqui,
    só não fazem mais parte do header principal.

    `ano`/`mes` (2026-07-31) seguem o MESMO recorte de período já usado
    em `stats` (calendário) — passados adiante pra
    `dt.evolucao_metricas_expandida` pra sparkline e número grande sempre
    falarem do mesmo período."""
    moeda = stats.get('moeda', 'BRL')
    evolucao = dt.evolucao_metricas_expandida(ano=ano, mes=mes, ativos=ativo, is_simulated=is_simulated,
                                               id_carteira=id_carteira)
    payoff_str = f"{stats['payoff']:.2f}" if stats['payoff'] is not None else '—'
    grupo_quantidade = _grupo_cards_estatistica('Quantidade', [
        _card_estatistica('Operações', str(stats['num_operacoes'])),
        _card_estatistica('Wins', str(stats['n_win']), cor=C['green']),
        _card_estatistica('Losses', str(stats['n_loss']), cor=C['red']),
        _card_estatistica('Breakeven', str(stats['n_breakeven'])),
        _card_estatistica('Seq. Wins', str(stats['maior_sequencia_win'])),
        _card_estatistica('Seq. Losses', str(stats['maior_sequencia_loss'])),
    ])
    # Taxa de Acerto já aparece no card do header (`_cards_header_tradezella`)
    # — removida daqui pra não duplicar (2026-07-31, feedback do Jesué).
    # Payoff/Fator de Recuperação ganham sparkline + variação % (2026-07-31,
    # pedido: "esse mini gráfico, e a setinha... adicione nas taxas").
    fator_recuperacao = stats['fator_recuperacao']
    grupo_taxas = _grupo_cards_estatistica('Taxas', [
        _card_com_sparkline('Payoff', payoff_str, evolucao['payoff'], tema),
        _card_com_sparkline('Fator de Recuperação',
                             f"{fator_recuperacao:.2f}" if fator_recuperacao is not None else '—',
                             evolucao['fator_recuperacao'], tema,
                             cor_valor=('green' if (fator_recuperacao or 0) >= 1
                                        else ('red' if fator_recuperacao is not None else None))),
    ], crescer=True)
    # Saldo Total removido (2026-07-31, feedback: "remova o Saldo Total dos
    # Detalhes - é a mesma informação repetida" — já é o card "Saldo
    # Líquido" do header). Expectativa também sai daqui: vira card
    # PRÓPRIO em destaque logo abaixo (mesmo feedback: "quero dar mais
    # destaque para a expectativa, é um dos principais indicadores").
    grupo_valores = _grupo_cards_estatistica(f'Valores ({metricas.simbolo_moeda(moeda)})', [
        # Ganho Total/Perda Total (2026-07-30, feedback: "está faltando") —
        # soma de todos os vencedores/perdedores, ao lado de Max Gain/Max Loss
        # (melhor/pior trade ÚNICO) pra não confundir os dois.
        _card_estatistica('Ganho Total', metricas.formatar_moeda(stats['ganho_total'], moeda), cor=C['green']),
        _card_estatistica('Perda Total', metricas.formatar_moeda(stats['perda_total'], moeda), cor=C['red']),
        _card_estatistica('Max Gain', metricas.formatar_moeda(stats['max_gain'], moeda), cor=C['green']),
        _card_estatistica('Max Loss', metricas.formatar_moeda(stats['max_loss'], moeda), cor=C['red']),
        _card_estatistica('Drawdown Máx.', metricas.formatar_moeda(stats['drawdown_maximo_reais'], moeda),
                           cor=C['red'] if stats['drawdown_maximo_reais'] < 0 else None),
    ], crescer=True)
    card_expectativa = _card_expectativa_destaque(evolucao['expectativa'], tema, moeda)
    card_risco_retorno = _card_expectativa_risco_retorno(stats.get('taxa_acerto'), stats.get('payoff'), tema)

    # Item C do pacote de vitórias rápidas vs. KTrader (2026-08-21) — R
    # EXECUTADO (RR Win/RR Loss, calculado por trade) vs. R PLANEJADO (meta
    # cadastrada na carteira). Rótulo "Risco (R:R)" de propósito DIFERENTE
    # de "Expectativa: Risco × Retorno" (`card_risco_retorno` acima) —
    # aquele é a grade teórica de equilíbrio taxa-de-acerto×payoff, este é
    # o R real por trade, métrica distinta.
    _fmt_rr = lambda v: f"1:{abs(v):.2f}" if v is not None else '—'
    grupo_risco_retorno = _grupo_cards_estatistica('Risco (R:R)', [
        _card_estatistica('RR Win', _fmt_rr(stats.get('media_r_win')), cor=C['green']),
        _card_estatistica('RR Loss', _fmt_rr(stats.get('media_r_loss')), cor=C['red']),
        _card_estatistica('RR Planejado', _fmt_rr(stats.get('risco_retorno_minimo'))),
    ], crescer=True)

    # Item G da Fase 2 vs. KTrader (2026-08-24) — "Abortou o Plano": saída
    # manual (não bateu stop/alvo, não foi breakeven), medida por RESULTADO
    # real (`tipo_saida=='manual'`), distinta do Discipline Score (checklist
    # de processo, sem ler resultado nenhum).
    _fmt_pct = lambda v: f"{v:.0%}" if v is not None else '—'
    grupo_saida_antecipada = _grupo_cards_estatistica('Saídas Antecipadas', [
        _card_estatistica('Nº Saídas', str(stats.get('n_saida_antecipada', 0))),
        _card_estatistica('% do Total', _fmt_pct(stats.get('pct_saida_antecipada'))),
        _card_estatistica('Alvo Médio Capturado', _fmt_pct(stats.get('media_pct_alvo_capturado')), cor=C['green']),
    ], crescer=True)

    filhos_extra = []
    # Itens H+I da Fase 2 vs. KTrader (2026-08-24) — Status da Carteira e
    # Limites de Prop Firm só fazem sentido com 1 Carteira específica
    # selecionada (não numa visão consolidada de "todas"). `stats` já foi
    # calculado pelo chamador com `ativos=carteira.ativos` quando
    # `id_carteira` está setado (ver `atualizar_periodo_estatisticas`) —
    # reaproveitado direto como `stats_carteira`, sem 2ª chamada.
    if id_carteira is not None:
        carteiras_df = contas_ativos.listar_carteiras(somente_ativas=False)
        linha_carteira = carteiras_df[carteiras_df['id'] == id_carteira]
        if not linha_carteira.empty:
            carteira = linha_carteira.iloc[0].to_dict()
            filhos_extra.append(
                _bloco_tradezella('Status da Carteira', _bloco_status_carteira(carteira, stats),
                                   icone='tabler:wallet', tom='destaque',
                                   ajuda='Saldo, meta e saldo inicial desta carteira, na moeda dela.'))
            alerta_conta = dt.avaliar_alerta_conta(int(carteira['conta_id']))
            bloco_alerta = _bloco_alerta_prop_firm(alerta_conta)
            if bloco_alerta is not None:
                filhos_extra.append(_bloco_tradezella(
                    'Limites da Conta (Prop Firm)', bloco_alerta,
                    icone='tabler:alert-triangle', tom='atencao',
                    ajuda='Drawdown, perda diaria e consistencia contra os limites cadastrados na conta.'))

    # Fase 3.3 (2026-08-26): so aparece quando ha um mes selecionado — ver
    # a docstring de `_bloco_vs_periodo_anterior`.
    bloco_comparativo = _bloco_vs_periodo_anterior(stats, ano, mes, ativo, is_simulated, id_carteira)
    if bloco_comparativo is not None:
        filhos_extra.append(bloco_comparativo)

    return html.Div([
        card_expectativa,
        html.Div(card_risco_retorno, style={'marginTop': '12px'}),
        html.Div([grupo_quantidade, grupo_taxas],
                  style={'display': 'flex', 'gap': '12px', 'flexWrap': 'wrap', 'marginTop': '12px'}),
        html.Div([grupo_valores], style={'display': 'flex', 'gap': '12px', 'flexWrap': 'wrap', 'marginTop': '12px'}),
        html.Div([grupo_risco_retorno, grupo_saida_antecipada],
                  style={'display': 'flex', 'gap': '12px', 'flexWrap': 'wrap', 'marginTop': '12px'}),
        *filhos_extra,
    ], style={'marginBottom': '16px'})


_TOGGLE_LARGURA = 42


_TOGGLE_ALTURA = 22


_TOGGLE_BOLINHA = 18


_TOGGLE_MARGEM = 2


def _bloco_vs_periodo_anterior(stats: dict, ano: int | None, mes: int | None,
                                ativo: list[str] | None, is_simulated: bool,
                                id_carteira: int | None) -> html.Div | None:
    """Comparação com o período imediatamente anterior (Fase 3.3, 2026-08-26).

    O gap que isto fecha: até aqui só Saldo Líquido e Fator de Lucro tinham
    seta de tendência. Todo o resto do painel mostrava número absoluto —
    e um número absoluto sozinho não responde a pergunta que importa depois
    de fechar o mês. 54% de acerto é a melhor marca do ano ou uma queda?

    Só faz sentido com um mês selecionado (`ano` e `mes` presentes): em
    "Ano Inteiro" ou sem recorte não existe "período anterior" óbvio, então
    devolve `None` e o bloco simplesmente não aparece — nada de card vazio.

    Custo: uma chamada extra de `calcular_estatisticas` (~28 ms medidos
    sobre 287 trades reais) com exatamente os mesmos filtros, só que no mês
    anterior.
    """
    if not ano or not mes:
        return None

    mes_ant = 12 if mes == 1 else mes - 1
    ano_ant = ano - 1 if mes == 1 else ano
    try:
        ant = dt.calcular_estatisticas(ano=ano_ant, mes=mes_ant, ativos=ativo,
                                        is_simulated=is_simulated, id_carteira=id_carteira)
    except Exception:
        # Comparacao e um extra: se o periodo anterior falhar por qualquer
        # motivo, o painel inteiro NAO pode cair junto.
        return None

    # Sem operacoes nos dois lados nao ha o que comparar.
    if not stats.get('num_operacoes') and not ant.get('num_operacoes'):
        return None

    moeda = stats.get('moeda', 'BRL')
    mes_nome = _NOMES_MES[mes_ant]

    barras = [
        ui.barra_comparativa(
            'Saldo do período', stats.get('saldo_total') or 0, ant.get('saldo_total') or 0,
            formatar=lambda v: metricas.formatar_moeda(v, moeda)),
        ui.barra_comparativa(
            'Taxa de acerto', stats.get('taxa_acerto') or 0, ant.get('taxa_acerto') or 0,
            formatar=lambda v: f'{v:.0%}'),
        ui.barra_comparativa(
            'Operações', stats.get('num_operacoes') or 0, ant.get('num_operacoes') or 0,
            formatar=lambda v: f'{v:.0f}'),
    ]
    return _bloco_tradezella(
        'Comparação com o Período Anterior',
        html.Div([
            dmc.Text(f'Contra {mes_nome}/{ano_ant}.', size='xs', c='dimmed',
                      style={'marginBottom': '12px'}),
            html.Div(barras, style={'display': 'grid',
                                     'gridTemplateColumns': 'repeat(auto-fit, minmax(220px, 1fr))',
                                     'gap': '20px'}),
        ]),
        icone='tabler:arrows-diff', tom='info',
        ajuda='Mesmos filtros do periodo selecionado, aplicados ao mes anterior.')


def _estilo_toggle_trilho(ativo: bool) -> dict:
    """Trilho do toggle switch 'Ano Inteiro' (feedback 2026-07-12: pediu o
    visual padrão de toggle switch de app — trilho arredondado + bolinha
    deslizante — no lugar do botão retangular antigo. Só no clássico: no
    SQ'98 esse visual destoaria do bisel Win98, mantido como botão."""
    return {
        'position': 'relative', 'width': f'{_TOGGLE_LARGURA}px', 'height': f'{_TOGGLE_ALTURA}px',
        'borderRadius': f'{_TOGGLE_ALTURA // 2}px', 'border': 'none', 'padding': '0',
        'cursor': 'pointer', 'flexShrink': '0',
        # C['border'] (#1C1C28) é quase invisível contra o fundo escuro pra
        # servir de trilho "desligado" — tom intermediário só pra esse uso.
        'background': C['green'] if ativo else '#3A3A48',
        'transition': 'background-color 0.2s ease',
    }


def _estilo_toggle_bolinha(ativo: bool) -> dict:
    deslocamento = _TOGGLE_LARGURA - _TOGGLE_BOLINHA - _TOGGLE_MARGEM if ativo else _TOGGLE_MARGEM
    return {
        'position': 'absolute', 'top': f'{_TOGGLE_MARGEM}px', 'left': f'{deslocamento}px',
        'width': f'{_TOGGLE_BOLINHA}px', 'height': f'{_TOGGLE_BOLINHA}px', 'borderRadius': '50%',
        'background': '#FFFFFF', 'boxShadow': '0 1px 3px rgba(0,0,0,0.4)',
        'transition': 'left 0.2s ease',
    }


def _cards_ou_vazio_estatisticas(stats: dict, tema: str = 'light',
                                   ano: int | None = None, mes: int | None = None,
                                   ativo: list[str] | None = None,
                                   is_simulated: bool = False, id_carteira: int | None = None) -> html.Div:
    """2026-08-02, correção do Jesué: um período real sem trades (ex: mês
    corrente ainda em andamento) mostrava só a frase "Nenhum trade real
    neste período" no lugar dos cards — "acredito que os blocos tenham
    que ser carregados, mesmo com valores zerados. Senão fica parecendo um
    bug." `calcular_estatisticas` já devolve um dict `vazio` seguro (todo
    campo numérico em 0/None, nunca NaN/divisão por zero — ver o dict
    `vazio` lá) especificamente pra isso; `_cards_header_tradezella`/
    `_cards_detalhe_estatisticas` já toleram `num_operacoes == 0` (guardas
    explícitos nos RingProgress/payoff/profit_factor). O aviso de "nenhum
    trade" continua aparecendo — só que ACIMA dos cards zerados, não no
    lugar deles (ver `atualizar_periodo_estatisticas`, que já emite esse
    aviso separadamente via `Output('...', 'children')` do título)."""
    return html.Div([
        _cards_header_tradezella(stats, tema, ativo=ativo, ano=ano, mes=mes, is_simulated=is_simulated),
        _bloco_tradezella('Detalhes', _cards_detalhe_estatisticas(stats, tema, ano=ano, mes=mes, ativo=ativo,
                                                                    is_simulated=is_simulated, id_carteira=id_carteira), icone='tabler:list-details', tom='neutro'),
    ])


def _bloco_pontuacao_por_ativo(dados: dict) -> html.Div:
    """Pontos/pips por ativo no MESMO período filtrado do resto do painel
    de Estatísticas (mês/ano/ativo selecionado) — pedido do Jesué
    2026-08-06, na sequência direta do bug de `dt.detalhe_dias_calendario`
    (calendário nunca soma pts com pips, nem entre ativos diferentes da
    MESMA unidade — 10pts WDO != 10pts WIN): "mostre a pontuação de cada
    ativo em um novo bloco". Cada linha é 1 ativo, nunca combinado com
    outro — ver `dt.pontuacao_por_ativo` pro raciocínio completo."""
    linhas = [
        html.Div([
            html.Span(ativo, style={'flex': '1', 'fontSize': '12px', 'fontWeight': '600'}),
            html.Span(str(v['n']), style={'width': '34px', 'textAlign': 'right', 'fontSize': '12px',
                                           'fontFamily': FONTS['body']}),
            html.Span(f"{v['total']:+.0f}{v['unidade']}", style={
                'width': '90px', 'textAlign': 'right', 'fontSize': '12px', 'fontFamily': FONTS['body'],
                'color': C['green'] if v['total'] > 0 else (C['red'] if v['total'] < 0 else C['text2']),
            }),
        ], style={'display': 'flex', 'padding': '4px 0', 'borderBottom': f'1px solid {C["border"]}'})
        for ativo, v in sorted(dados.items(), key=lambda kv: -kv[1]['total'])
    ] or [html.Div('Sem dados.', style={'fontSize': '12px', 'color': C['text2']})]
    return _bloco_tradezella('Pontuação por Ativo', html.Div(linhas),
                             icone='tabler:target-arrow', tom='info',
                             ajuda='Resultado em pontos/pips por ativo. Escalas nao sao comparaveis entre ativos diferentes.')


def _resto_periodo_estatisticas(stats: dict, tema: str = 'light', pontuacao_ativo: dict | None = None) -> html.Div:
    """Evolução de saldo do período — a parte do painel de Estatísticas que
    pode ser livremente recriada a cada troca de mês/ano (nenhum desses
    componentes guarda estado de clique). O calendário em si (grade +
    botões) NÃO mora aqui — ver o comentário em `_construir_diario_
    estatisticas` pro porquê.

    Por Ativo/Janela/Sala/Tags Setup-Erro NÃO moram mais aqui (2026-07-30,
    "upgrade diario.docx": "junte os blocos... num painel de dashboard
    estatístico") — migraram pra dentro de "Análise de Estratégia"
    (`_bloco_analise_estrategia`), junto de "Confiabilidade por Estratégia".
    Antes eram sensíveis ao período (mês/ano selecionado); agora são
    ALL-TIME, consistentes com o resto daquele painel — só a Evolução de
    Saldo (e, a partir de 2026-08-06, Pontuação por Ativo) continuam
    reagindo ao seletor de período."""
    return html.Div([
        _bloco_tradezella('Evolução de Saldo', dcc.Graph(
            figure=_grafico_evolucao_saldo(stats, tema, stats.get('moeda', 'BRL')),
            config={'displayModeBar': False, 'responsive': True},
            style={'width': '100%'},
        ), icone='tabler:chart-line', tom='info'),
        _bloco_pontuacao_por_ativo(pontuacao_ativo or {}),
    ])


def _bloco_tags_emocionais(analise: dict) -> html.Div:
    """Sentimento agregado — taxa de acerto por tag emocional (Item B do
    pacote de vitórias rápidas vs. KTrader, 2026-08-21). Grid de mini-cards,
    1 por tag, mesmo espírito visual de `_card_estatistica`."""
    if not analise:
        return ui.estado_vazio(
            'tabler:mood-search', 'Nenhum sentimento com amostra suficiente',
            'Marque como você estava se sentindo ao abrir cada trade (campo '
            '"Sentimento" no Novo Trade ou no Editar Operação). A partir de 3 '
            'trades com a mesma emoção, o acerto por estado emocional aparece aqui.')
    ordenado = sorted(analise.values(), key=lambda item: item['taxa_acerto'], reverse=True)
    return ui.subtiles([{
        'rotulo': item['nome'],
        'valor': f"{item['taxa_acerto']:.0%}",
        'tom': 'positivo' if item['taxa_acerto'] >= 0.5 else 'negativo',
        'legenda': f"{item['n']} ops · {metricas.formatar_moeda(item['saldo_total'], 'BRL')}",
    } for item in ordenado])


def _bloco_pos_breakeven(dado: dict) -> html.Div:
    """Card Pós-Breakeven (Item D do pacote de vitórias rápidas vs.
    KTrader, 2026-08-21) — Total BE / BE→SL / BE→TP + veredito. Na KTrader
    isso é replay manual do usuário; aqui vem automático via
    `replay_tick.avaliar_pos_breakeven_carteira` (tick real quando
    disponível — só WIN/WDO hoje —, fallback manual pro resto)."""
    if not dado or not dado.get('total_be'):
        return ui.estado_vazio(
            'tabler:git-branch', 'Nenhum trade em breakeven ainda',
            'Quando você fecha uma operação no zero a zero, o sistema replica o '
            'tick a partir da saída pra descobrir se ela teria batido o stop '
            '(decisão certa) ou o alvo (saiu cedo demais).')
    filhos = [ui.subtiles([
        {'rotulo': 'Total BE', 'valor': str(dado['total_be']), 'tom': 'neutro'},
        {'rotulo': 'BE para SL', 'valor': str(dado['n_be_sl']), 'tom': 'positivo',
         'legenda': 'teria batido o stop'},
        {'rotulo': 'BE para TP', 'valor': str(dado['n_be_tp']), 'tom': 'negativo',
         'legenda': 'teria batido o alvo'},
    ])]
    if dado.get('n_indefinido'):
        filhos.append(dmc.Text(
            f"{dado['n_indefinido']} sem tick disponível pra avaliar automaticamente — "
            'dá pra classificar à mão no Editar Operação.',
            size='xs', c='dimmed', mt='sm'))
    return html.Div(filhos)


def _bloco_sessoes_mercado(analise: dict) -> html.Div:
    """Sessões de mercado (Ásia/Londres/NY/etc — Item E da Fase 2 vs.
    KTrader, 2026-08-24). Catálogo `Sessão` fica vazio até o Jesué cadastrar
    (aba Estratégias) — não é a este código inventar horário por ele. Sem
    sessão cadastrada, orienta em vez de mostrar bloco vazio."""
    if not analise:
        return ui.estado_vazio(
            'tabler:clock-hour-4', 'Nenhuma sessão cadastrada',
            'Cadastre suas sessões de mercado (Ásia, Londres, Nova York, B3) em '
            'Estratégias → Sessões. O sistema não inventa os horários por você — '
            'você opera B3, forex e futuros americanos, e cada um tem o seu.')
    ordenado = sorted(analise.values(), key=lambda item: item['taxa_acerto'], reverse=True)
    return ui.subtiles([{
        'rotulo': item['nome'],
        'valor': f"{item['taxa_acerto']:.0%}",
        'tom': 'positivo' if item['taxa_acerto'] >= 0.5 else 'negativo',
        'legenda': f"{item['n']} ops · {metricas.formatar_moeda(item['saldo_total'], 'BRL')}",
    } for item in ordenado])


def _bloco_tags_erros(analise: dict) -> html.Div:
    """Erros Técnicos — ranking por frequência (Item F da Fase 2 vs.
    KTrader, 2026-08-24). Reaproveita o catálogo Setup/Erro existente,
    filtrado a `tipo` in ('erro','ambos') — ver `dt.analise_tags_erros`.
    Lista (não grid), ordenada por nº de ocorrências — o mais recorrente é
    o que vale revisar primeiro."""
    if not analise:
        return ui.estado_vazio(
            'tabler:shield-check', 'Nenhum erro técnico recorrente',
            'Marque o que deu errado na execução (tag de Erro no trade) e o '
            'ranking do que mais se repete — e do quanto custou — aparece aqui.')
    linhas = [
        html.Div([
            html.Span(item['nome'], style={'flex': '1', 'fontSize': '12px', 'fontWeight': '600'}),
            html.Span(f"{item['n']}x", style={'width': '40px', 'textAlign': 'right', 'fontSize': '12px',
                                                'fontFamily': FONTS['body']}),
            html.Span(metricas.formatar_moeda(item['saldo_total'], 'BRL'), style={
                'width': '100px', 'textAlign': 'right', 'fontSize': '12px', 'fontFamily': FONTS['body'],
                'color': C['green'] if item['saldo_total'] > 0 else (C['red'] if item['saldo_total'] < 0 else C['text2']),
            }),
        ], style={'display': 'flex', 'padding': '4px 0', 'borderBottom': f'1px solid {C["border"]}'})
        for item in analise.values()
    ]
    return html.Div(linhas)


def _barra_alerta_prop_firm(label: str, pct: float | None, valor_atual: str, limite: str) -> html.Div:
    """Barra de progresso genérica pros 3 limites de mesa proprietária
    (Item I da Fase 2 vs. KTrader, 2026-08-24) — `pct` = valor_atual/limite
    (>=1.0 estourou), mesma convenção nos 3 usos. `pct=None` = regra não
    cadastrada nesta conta (barra cinza, "não cadastrado")."""
    if pct is None:
        cor, pct_exibido, legenda = 'gray', 0, 'não cadastrado'
    else:
        pct_exibido = min(pct * 100, 100)
        cor = 'red' if pct >= 1.0 else ('yellow' if pct >= 0.7 else 'green')
        legenda = f"{valor_atual} / {limite}"
    return html.Div([
        html.Div([
            dmc.Text(label, size='sm', fw=600),
            dmc.Text(legenda, size='xs', c='dimmed'),
        ], style={'display': 'flex', 'justifyContent': 'space-between', 'marginBottom': '4px'}),
        dmc.Progress(value=pct_exibido, color=cor, size='md', radius='sm'),
    ], style={'marginBottom': '10px'})


def _bloco_alerta_prop_firm(dado: dict | None) -> html.Div | None:
    """Limites da conta de mesa proprietária (Item I da Fase 2 vs. KTrader,
    2026-08-24) — `contas_ativos.regras_prop_firm` era só cadastro até
    aqui, sem nenhum motor consumindo. `None` quando a conta não tem regras
    cadastradas — chamador não renderiza bloco nenhum nesse caso."""
    if dado is None:
        return None
    moeda = dado.get('moeda', 'BRL')
    return html.Div([
        _barra_alerta_prop_firm(
            'Drawdown Máximo', dado['drawdown_pct'],
            metricas.formatar_moeda(abs(dado['drawdown_maximo_reais']), moeda),
            metricas.formatar_moeda(dado['valor_drawdown_maximo'], moeda) if dado['valor_drawdown_maximo'] else '—'),
        _barra_alerta_prop_firm(
            'Perda Diária', dado['daily_loss_pct'],
            metricas.formatar_moeda(dado['saldo_hoje'], moeda),
            metricas.formatar_moeda(dado['limite_perda_diaria'], moeda) if dado['limite_perda_diaria'] else '—'),
        _barra_alerta_prop_firm(
            'Consistência (maior dia vs. limite)', dado['consistencia_pct'],
            '', f"{dado['percentual_consistencia']:.0f}%" if dado['percentual_consistencia'] else '—'),
    ])


def _bloco_status_carteira(carteira: dict, stats_carteira: dict) -> html.Div:
    """Status da Carteira como pote de capital (Item H da Fase 2 vs.
    KTrader, 2026-08-24) — saldo/meta NA MOEDA DA CARTEIRA, via
    `calcular_estatisticas(ativos=carteira.ativos, id_carteira=...)`, que
    já resolve moeda sozinha pelos ativos filtrados. Só chamado quando 1
    Carteira específica está selecionada no filtro."""
    moeda = carteira.get('moeda') or 'BRL'
    saldo_atual = stats_carteira.get('saldo_total', 0.0)
    meta_lucro = carteira.get('meta_lucro')
    saldo_inicial = carteira.get('saldo_inicial')
    filhos = [
        dmc.Group([
            _card_estatistica('Saldo Atual', metricas.formatar_moeda(saldo_atual, moeda),
                               cor=C['green'] if saldo_atual > 0 else (C['red'] if saldo_atual < 0 else None)),
            _card_estatistica('Saldo Inicial', metricas.formatar_moeda(saldo_inicial, moeda) if saldo_inicial else '—'),
            _card_estatistica('Meta de Lucro', metricas.formatar_moeda(meta_lucro, moeda) if meta_lucro else '—'),
        ], gap='sm', wrap='wrap'),
    ]
    if meta_lucro:
        pct = saldo_atual / float(meta_lucro)
        cor = 'green' if pct >= 1.0 else 'yellow'
        filhos.append(html.Div([
            dmc.Progress(value=min(max(pct, 0) * 100, 100), color=cor, size='md', radius='sm'),
        ], style={'marginTop': '8px'}))
    return html.Div(filhos)


def _bloco_status_badges() -> html.Div:
    """Reconciliação MT5 (agora em background) e resumo de Aderência aos Traçados
    (agora enriquece o Histórico) — ver diario_app_98.py::
    _bloco_status_badges_98 pro mesmo raciocínio."""
    resumo_rec = dt.resumo_reconciliacao()
    if resumo_rec is None:
        badge_rec = html.Span('Reconciliação: aguardando o 1º ciclo em background (a cada 5min).',
                               style={'color': C['text2']})
    else:
        problemas = (resumo_rec['divergente'] + resumo_rec['sem_correspondencia_mt5']
                     + resumo_rec['sem_correspondencia_diario'])
        if problemas == 0:
            badge_rec = html.Span(
                ['Reconciliação MT5: ', *_texto_com_icone('tabler:check', f"{resumo_rec['ok']} trade(s) OK (últimos 30 dias).")],
                style={'color': C['green'], 'display': 'inline-flex', 'alignItems': 'center', 'gap': '2px'})
        else:
            badge_rec = html.Span(
                ['Reconciliação MT5: ', *_texto_com_icone('tabler:alert-triangle',
                    f"{problemas} pendência(s) nos últimos 30 dias "
                    f"({resumo_rec['divergente']} divergente(s), {resumo_rec['sem_correspondencia_mt5']} sem execução MT5, "
                    f"{resumo_rec['sem_correspondencia_diario']} sem registro no diário).")],
                style={'color': C['gold'], 'display': 'inline-flex', 'alignItems': 'center', 'gap': '2px'})

    resumo_ader = dt.avaliar_aderencia_tracados()
    if resumo_ader.empty:
        badge_ader = html.Span(
            'Aderência aos Traçados: sem trades avaliáveis ainda (precisa de nível S/R referenciado + snapshot de mercado).',
            style={'color': C['text2']})
    else:
        total = len(resumo_ader)
        precisos = int((resumo_ader['classificacao'] == 'visto_preciso').sum())
        badge_ader = html.Span(f"Aderência aos Traçados: {precisos}/{total} trade(s) vistos com precisão pelo motor "
                                f"(ver coluna no Histórico).", style={'color': C['text']})

    return _bloco_tradezella('Status', html.Div([
        html.Div(badge_rec, style={'fontSize': '12px', 'marginBottom': '4px'}),
        html.Div(badge_ader, style={'fontSize': '12px'}),
    ]))


def _opacidade_progress_tracker(n: int) -> float:
    """Bucket de intensidade do Progress Tracker — 0 trades = célula vazia,
    escala até 1.0 (calibrado contra o limiar de overtrading já documentado
    no estudo de estratégias vencedoras: 5+ trades/dia é o ponto onde os
    dias começam a virar prejuízo)."""
    if n <= 0:
        return 0.0
    if n <= 2:
        return 0.25
    if n <= 4:
        return 0.5
    if n <= 6:
        return 0.75
    return 1.0


def _bloco_progress_tracker(por_dia: dict, tema: str = 'light') -> dmc.Card:
    """Progress Tracker (item F, fase 7, `spec_redesenho_tradezella.md`) —
    heatmap estilo GitHub contribution graph, últimas 52 semanas terminando
    hoje. Intensidade = Nº de trades operados naquele dia (decisão do
    Jesué, 2026-07-30: "analise o padrão do TradeZella e implemente da
    mesma forma" — usa `por_dia['n']`, que já existe em
    `calcular_estatisticas`, em vez de inventar uma leitura de disciplina/
    aderência sem regra formal cadastrada — mesma cautela já documentada em
    `calcular_score_confiabilidade`)."""
    p = PALETA_GAUGE.get(tema, PALETA_GAUGE['light'])
    hoje = date.today()
    # Python: segunda=0..domingo=6 -> aqui queremos domingo=0..sábado=6
    # (primeiro dia da semana = domingo, mesma convenção do resto do Diário).
    indice_domingo = (hoje.weekday() + 1) % 7
    domingo_atual = hoje - timedelta(days=indice_domingo)
    n_semanas = 52
    domingo_inicio = domingo_atual - timedelta(weeks=n_semanas - 1)

    def _cor_celula(n: int) -> str:
        op = _opacidade_progress_tracker(n)
        return _hex_para_rgba(p['green'], op) if op > 0 else 'rgba(128,128,128,0.08)'

    colunas_semana, rotulos_mes = [], []
    mes_ja_rotulado = None
    for semana in range(n_semanas):
        domingo_semana = domingo_inicio + timedelta(weeks=semana)
        celulas = []
        rotulo_mes = ''
        for offset in range(7):
            dia = domingo_semana + timedelta(days=offset)
            if dia > hoje:
                celulas.append(html.Div(style={'width': '11px', 'height': '11px'}))
                continue
            n = por_dia.get(dia.isoformat(), {}).get('n', 0)
            celulas.append(html.Div(title=f"{dia.strftime('%d/%m/%Y')}: {n} trade(s)", style={
                'width': '11px', 'height': '11px', 'borderRadius': '2px', 'background': _cor_celula(n),
            }))
            if dia.day <= 7 and dia.month != mes_ja_rotulado:
                rotulo_mes = _NOMES_MES[dia.month][:3]
                mes_ja_rotulado = dia.month
        rotulos_mes.append(rotulo_mes)
        colunas_semana.append(html.Div(celulas, style={'display': 'flex', 'flexDirection': 'column', 'gap': '2px'}))

    linha_meses = html.Div([
        html.Div(rotulo, style={'width': '11px', 'fontSize': '11px', 'color': p['text2'], 'flexShrink': '0'})
        for rotulo in rotulos_mes
    ], style={'display': 'flex', 'gap': '2px', 'marginBottom': '4px'})

    legenda = html.Div([
        html.Span('Menos', style={'fontSize': '11px', 'color': p['text2'], 'marginRight': '6px'}),
        *[html.Div(style={'width': '11px', 'height': '11px', 'borderRadius': '2px', 'marginRight': '3px',
                           'background': (_hex_para_rgba(p['green'], op) if op > 0 else 'rgba(128,128,128,0.08)')})
          for op in (0.0, 0.25, 0.5, 0.75, 1.0)],
        html.Span('Mais', style={'fontSize': '11px', 'color': p['text2'], 'marginLeft': '3px'}),
    ], style={'display': 'flex', 'alignItems': 'center', 'marginTop': '8px'})

    return dmc.Card([
        dmc.Text('Progress Tracker', size='sm', fw=600, mb='sm'),
        html.Div([linha_meses, html.Div(colunas_semana, style={'display': 'flex', 'gap': '2px'})],
                  style={'overflowX': 'auto', 'paddingBottom': '4px'}),
        legenda,
        _bloco_o_que_fazer(
            'Cada célula é um dia — quanto mais escura, mais trades reais você operou nele. '
            'Últimas 52 semanas até hoje.',
            dt.feedback_progress_tracker(por_dia)),
    ], withBorder=True, shadow='sm', radius='lg', p='lg', mb='md', className='tz-card', w='100%')


def _linha_personalizar(slug: str, nome: str) -> html.Div:
    """Uma linha do painel Personalizar: [olho] Nome ........ [sobe] [desce].

    Os 3 botoes sao ESTATICOS — criados uma vez no layout e nunca recriados
    por callback nenhuma. Isso nao e estilo, e a armadilha nº1 deste
    projeto: recriar um componente clicavel dentro da callback que ele mesmo
    dispara reseta `n_clicks` no cliente e produz o "estado fantasma"
    revertido no tick seguinte (ver CLAUDE.md).

    Como entao a linha muda de posicao quando o Jesue reordena? Pela
    propriedade CSS `order` do flexbox — a callback so escreve `style`, o
    elemento nunca sai do DOM. Foi o que permitiu ter reordenacao sem
    recriar nada e sem dependencia nova de drag-and-drop (que, alem de nao
    existir no dmc 2.8, nao e alcancavel por teclado)."""
    return html.Div([
        dmc.ActionIcon(DashIconify(icon='tabler:eye', width=16),
                        id={'type': 'personalizar-olho', 'slug': slug}, n_clicks=0,
                        variant='subtle', color='gray', radius='xl', size='md'),
        dmc.Text(nome, id={'type': 'personalizar-nome', 'slug': slug},
                  size='sm', style={'flex': '1'}),
        html.Span(id={'type': 'personalizar-chip', 'slug': slug}),
        dmc.ActionIcon(DashIconify(icon='tabler:chevron-up', width=15),
                        id={'type': 'personalizar-sobe', 'slug': slug}, n_clicks=0,
                        variant='subtle', color='gray', radius='xl', size='sm'),
        dmc.ActionIcon(DashIconify(icon='tabler:chevron-down', width=15),
                        id={'type': 'personalizar-desce', 'slug': slug}, n_clicks=0,
                        variant='subtle', color='gray', radius='xl', size='sm'),
    ], id={'type': 'personalizar-linha', 'slug': slug}, className='tz-clicavel', style={
        'display': 'flex', 'alignItems': 'center', 'gap': '8px',
        'padding': '6px 10px', 'borderRadius': '8px',
        'border': f'1px solid {C["border"]}', 'marginBottom': '6px',
    })


def _painel_personalizar() -> html.Div:
    """O painel Personalizar inteiro. Sempre montado, escondido via
    `display:none` — nunca condicional na arvore (mesmo motivo dos paineis
    principais: id ausente derruba callback inteira em silencio)."""
    return html.Div([
        _bloco_tradezella(
            'Personalizar Dashboard',
            html.Div([
                dmc.Text('Esconda o que nao usa e coloque na ordem que voce le. '
                          'Vale so para os blocos de analise — os cards de saldo, '
                          'o calendario e o header ficam sempre visiveis.',
                          size='xs', c='dimmed', style={'marginBottom': '12px'}),
                html.Div([_linha_personalizar(slug, nome)
                          for slug, nome in _BLOCOS_PERSONALIZAVEIS],
                          id='personalizar-lista',
                          style={'display': 'flex', 'flexDirection': 'column'}),
                html.Div([
                    dmc.Button('Salvar configuracoes', id='btn-personalizar-salvar',
                                n_clicks=0, size='xs',
                                leftSection=DashIconify(icon='tabler:device-floppy', width=14)),
                    dmc.Button('Restaurar padrao', id='btn-personalizar-restaurar',
                                n_clicks=0, size='xs', variant='subtle', color='gray',
                                leftSection=DashIconify(icon='tabler:rotate', width=14)),
                    # Nao e mais o "span discreto de 11px" que passa
                    # despercebido — mesmo problema que a Fase 4.1 atacou
                    # com toasts no resto do sistema.
                    html.Span(id='personalizar-status', style={
                        'fontSize': '12px', 'fontWeight': '600', 'color': C['gold'],
                        'marginLeft': 'auto', 'alignSelf': 'center'}),
                ], style={'display': 'flex', 'gap': '8px', 'marginTop': '12px',
                          'alignItems': 'center'}),
            ]),
            icone='tabler:adjustments', tom='destaque',
            ajuda='A ordem e a visibilidade valem so para os blocos de analise, e ficam salvas entre sessoes.'),
    ], id='painel-personalizar', style={'display': 'none'})


def _construir_diario_estatisticas(stats_geral: dict, scores: dict, tema: str = 'light') -> html.Div:
    """Shell montado 1x por ativação da aba — ver
    `diario_app_98.py::_construir_diario98_estatisticas` pro raciocínio
    completo (mesma estrutura, só a casca visual muda).

    Os botões de navegação do calendário (◀/▶/"Ver Ano Inteiro") moram AQUI,
    criados uma única vez, e NÃO dentro de `diario-periodo-conteudo`/
    `diario-resto-periodo-conteudo` (que `atualizar_periodo_estatisticas`
    reconstrói a cada troca de mês/ano/toggle). Causa raiz do bug relatado
    em 2026-07-12 (calendário pulando pra mês/ano aparentemente aleatório e
    o toggle "Ano Corrente" às vezes não fazendo nada): um `html.Button`
    recriado do zero nasce com `n_clicks=0`, e como esse prop é Input do
    callback de navegação, o Dash detectava essa queda pra 0 como "mais um
    clique" e disparava a navegação sozinha — cada clique real gerava 0-2
    cliques fantasmas extras, em direção imprevisível pro usuário. Com os
    botões fixos aqui e só `children`/`style` atualizados por callback
    (nunca o componente inteiro), `n_clicks` nunca mais reseta."""
    if stats_geral['num_operacoes'] == 0:
        return _placeholder_aba('Estatísticas (nenhum trade real lançado ainda)')

    hoje = date.today()
    mes_inicial = f"{hoje.year:04d}-{hoje.month:02d}"
    # ActionIcon circular com ícone Tabler — correção 2026-08-01 (glifos
    # Unicode ◀▶ como ícone de botão liam como "site velho dos anos 2000",
    # ver spec_redesenho_tradezella.md seção "Regra permanente").
    def _botao_cal_nav(icone, id_botao):
        return dmc.ActionIcon(DashIconify(icon=icone, width=16), id=id_botao, n_clicks=0,
                               variant='subtle', color='gray', radius='xl', size='md')
    return html.Div([
        dcc.Store(id='diario-calendario-mes', data=mes_inicial),
        dcc.Store(id='diario-modo-ano', data=False),
        # Personalizar Dashboard (Fase 5, 2026-08-26). O store nasce com o
        # que esta salvo em `config_operacional` — server-side de proposito:
        # e preferencia de layout, tem que sobreviver a limpeza de navegador
        # e valer pros 2 processos, nao estado de sessao.
        # `data=None` de proposito: NAO ler a config aqui. Este bloco roda no
        # `app.layout` estatico, uma vez no boot — ver `_layout_efetivo`.
        dcc.Store(id='store-dashboard-layout', data=None),
        # Assinatura do ultimo render dos blocos ALL-TIME, POR CLIENTE.
        # Nasceu como variavel de modulo (2026-08-26) e isso foi um bug
        # real: estado de render de UM cliente guardado no servidor fazia
        # TODA aba nova receber `no_update` e ficar com os 3 containers
        # VAZIOS — o Jesue viu como "removeu blocos do dashboard". Um
        # `dcc.Store` e por-aba, que e o escopo certo desta comparacao.
        dcc.Store(id='store-blocos-assinatura', data=None),
        html.Div(
            dmc.Button('Personalizar', id='btn-personalizar-abrir', n_clicks=0,
                        size='xs', variant='subtle', color='gray',
                        leftSection=DashIconify(icon='tabler:adjustments', width=14)),
            style={'display': 'flex', 'justifyContent': 'flex-end', 'marginBottom': '8px'}),
        _painel_personalizar(),
        # Stats configuráveis por dia no calendário (item F, fase 4) —
        # persiste entre sessões (mesmo padrão de `store-tema`), já que é
        # preferência de exibição, não estado de navegação.
        dcc.Store(id='store-calendario-stats-visiveis', data=_STATS_CALENDARIO_PADRAO, storage_type='local'),

        # Seletor de ativo (Fase 4 da integração cTrader, 2026-08-04;
        # multi-select com checkbox 2026-08-06, pedido do Jesué: "eu quero
        # poder selecionar os ativos que quero em checkbox. Por exemplo WIN
        # e WDO"). Lista vazia (default) = "Todos os Ativos", o consolidado
        # de sempre. Selecionar 1+ ativos do MESMO lado de moeda (ex:
        # WIN+WDO, ou XAUUSD+EURUSD) agrega direto na moeda nativa deles;
        # misturar os dois lados (ex: WIN+XAUUSD) cai de volta no
        # consolidado em BRL — ver `calcular_estatisticas(ativos=...)` pro
        # raciocínio completo de qual moeda cada combinação usa.
        # `w=560` (não 280): largo o bastante pra caber os 5 ativos
        # selecionados numa linha só sem quebrar em 2 — bug real
        # 2026-08-06 (screenshot do Jesué, box amarelo): com largura
        # estreita e 4 pills selecionadas, o campo quebrava em 2 linhas e
        # ficava mais alto, expondo um retângulo vazio enorme ao lado (o
        # resto da linha do layout, sem nada pra preencher). Largura maior
        # evita a quebra pro caso comum (poucos ativos), então não sobra
        # vão nenhum ao lado.
        dmc.Group([
            # Filtro por Carteira (2026-08-18) — ADITIVO ao MultiSelect de
            # Ativo abaixo, nunca o substitui: selecionar uma Carteira só
            # RESTRINGE as opções do MultiSelect aos ativos dela (ver
            # `atualizar_opcoes_ativo_por_carteira`); sem Carteira
            # selecionada, todas as opções de sempre continuam disponíveis
            # (regressão zero). Se o Ativo ficar vazio ("Todos") com uma
            # Carteira selecionada, `atualizar_periodo_estatisticas` usa os
            # ativos da própria Carteira em vez do consolidado geral.
            dmc.Select(
                id='diario-estat-carteira', label='Carteira', placeholder='Todas',
                value=None, clearable=True, w=200,
                data=contas_ativos.opcoes_carteira(),
            ),
            # 2026-08-26: `w=560` fixo virou `flex: 1 1 260px` + teto de
            # 560px. A intenção original (ver comentário acima) continua
            # valendo — em tela larga o campo abre até 560 e as pills não
            # quebram em 2 linhas. O que muda é que agora ele ENCOLHE
            # quando não há 560px disponíveis, em vez de estourar a largura
            # do painel. Largura fixa num filtro de topo é justamente o tipo
            # de coisa que só aparece como problema em janela estreita.
            dmc.MultiSelect(
                id='diario-estat-ativo', label='Ativo', placeholder='Todos os Ativos',
                value=[], clearable=True,
                style={'flex': '1 1 260px', 'maxWidth': '560px', 'minWidth': '0'},
                data=[{'label': a, 'value': a} for a in contas_ativos.ativos_diario()],
            ),
            # Modo Simulador (2026-08-13) — mesmo toggle/comportamento do
            # Histórico do Diário (`diario-hist-simulados` em
            # `diario_app_classico.py`): desligado (padrão) mostra só
            # estatísticas de trades reais; ligado troca pra mostrar SÓ os
            # simulados (NinjaTrader/Sim101 + legado XLSM) — nunca mistura
            # os dois no mesmo número. Threading completo até
            # `dt.calcular_estatisticas`/`evolucao_metricas_expandida`/
            # `detalhe_dias_calendario`/`pontuacao_por_ativo` via
            # `atualizar_periodo_estatisticas`.
            dmc.Switch(id='diario-estat-simulados', label='Modo Simulador',
                       checked=False, size='sm', color='orange',
                       styles={'label': {'fontSize': '12px', 'color': C['text2']}}),
        ], align='flex-end', gap='20px', mb='md'),

        html.Div(id='diario-cards-conteudo'),

        # Composição assimétrica real (item F, Fase 2.6 — `dmc.Grid`, não
        # mais uma pilha vertical de blocos full-width): coluna estreita à
        # esquerda (Evolução de Saldo, Anticovardia Score, Progress
        # Tracker, Desempenho por Duração — todos empilhados), coluna
        # larga à direita (Calendário + Trades Recentes) — mesma
        # composição do Dashboard real do TradeZella (`image1.png` do docx
        # de referência). UM ÚNICO grid (2026-07-31, feedback recorrente
        # de "espaço vazio"): tentativas anteriores usavam grids
        # SEPARADOS pra cada par de blocos (Evolução+Score / Calendário,
        # depois Progress Tracker / Trades Recentes) — cada par forçado a
        # bater altura exata sempre sobrava vão (esticando o menor, se
        # `align='stretch'`, ou deixando fundo vazio abaixo dele, se
        # `align='flex-start'`). Empilhar TUDO relacionado numa coluna só
        # deixa as duas colunas fluírem em alturas totais parecidas — sem
        # forçar par a par — e ainda aproveita o conteúdo real (Progress
        # Tracker, Duração da Operação) pra preencher a coluna esquerda em
        # vez de forçá-la a esticar vazia. O resto do conteúdo exclusivo
        # do Super Quant (Vencedora/Perdedora, Melhor por X, breakdowns,
        # Confiabilidade, Mentor de IA) continua existindo, só que ABAIXO
        # deste grid — decisão do Jesué: "mantenha o que já temos,
        # adicione o que o TradeZella agrega".
        dmc.Grid([
            dmc.GridCol([
                html.Div(id='diario-resto-periodo-conteudo'),
                # Container reconstruível (2026-08-25, Fase 1.5): antes
                # estes 3 blocos eram construídos AQUI, no layout estático,
                # recebendo `tema` no import. Como nenhuma callback os
                # tocava, o dado ficava congelado no instante em que o
                # processo subiu E as figuras Plotly nunca trocavam de cor
                # no toggle claro/escuro. Agora quem preenche é
                # `atualizar_blocos_alltime`.
                html.Div(id='diario-blocos-coluna-esq'),
            ], span={'base': 12, 'md': 5}),
            dmc.GridCol(
                html.Div([_bloco_tradezella('Calendário', html.Div([
                    html.Div([
                        html.Div([
                            _botao_cal_nav('tabler:chevron-left', 'btn-diario-cal-mes-prev'),
                            html.Span(_NOMES_MES[hoje.month], id='diario-calendario-label-mes', style={
                                'margin': '0 8px', 'fontSize': '12px', 'fontFamily': FONTS['display'],
                                'fontWeight': '700',
                            }),
                            _botao_cal_nav('tabler:chevron-right', 'btn-diario-cal-mes-next'),
                        ], style={'display': 'flex', 'alignItems': 'center', 'marginRight': '16px'}),
                        html.Div([
                            _botao_cal_nav('tabler:chevron-left', 'btn-diario-cal-ano-prev'),
                            html.Span(str(hoje.year), id='diario-calendario-label-ano', style={
                                'margin': '0 8px', 'fontSize': '12px', 'fontFamily': FONTS['display'],
                                'fontWeight': '700',
                            }),
                            _botao_cal_nav('tabler:chevron-right', 'btn-diario-cal-ano-next'),
                        ], style={'display': 'flex', 'alignItems': 'center'}),
                        html.Span('Ano Inteiro', style={
                            'marginLeft': 'auto', 'marginRight': '8px', 'fontSize': '11px', 'color': C['text2'],
                            'fontFamily': FONTS['display'],
                        }),
                        html.Button(html.Div(id='diario-modo-ano-bolinha', style=_estilo_toggle_bolinha(False)),
                                    id='btn-diario-modo-ano', n_clicks=0, style=_estilo_toggle_trilho(False)),
                        # Config de stats por dia (item F, fase 4) — botão
                        # estático (mesmo raciocínio de `btn-diario-
                        # checklist`: nunca recriado pela própria callback,
                        # só o `children` do painel abaixo muda) que
                        # abre/fecha um `dcc.Checklist`.
                        dmc.Button('Stats', id='btn-diario-cal-config', n_clicks=0,
                                   leftSection=DashIconify(icon='tabler:adjustments-horizontal', width=14),
                                   variant='subtle', color='gray', size='xs', ml='8px'),
                    ], style={
                        # `flexWrap`: 4 mês + ano viraram grupos separados
                        # (feedback 2026-07-12) — a fileira ficou mais larga
                        # que o botão único de antes e, sem wrap, estourava a
                        # largura do iframe do Diário (dashboard.py embute em
                        # 100% de largura), forçando scroll horizontal que
                        # por sua vez empurrava a página inteira a precisar
                        # de scroll vertical também. Com wrap, em telas
                        # estreitas o toggle só desce pra 2ª linha.
                        'display': 'flex', 'flexWrap': 'wrap', 'alignItems': 'center',
                        'rowGap': '8px', 'marginBottom': '8px',
                    }),
                    html.Div(id='diario-cal-config-conteudo'),
                    html.Div(id='diario-calendario-grid'),
                ]), icone='tabler:calendar-month', tom='destaque'),
                # Trades Recentes (item F, 2026-07-31 — "você não está
                # mostrando o bloco de trades recentes no dashboard, como
                # é no TradeZella") + Progress Tracker (item F, fase 7)
                # empilhados logo abaixo do Calendário nesta MESMA coluna
                # direita — sempre ALL-TIME (não filtra por período do
                # calendário acima), mesma convenção de `stats_geral`/
                # `scores` abaixo. Progress Tracker fica nesta coluna (não
                # na esquerda, com Duração da Operação) pra equilibrar a
                # altura total das duas colunas — verificado ao vivo via
                # `getBoundingClientRect`: as duas fecham a 31px uma da
                # outra nesta combinação, contra ~586px quando os dois
                # ficavam juntos na esquerda.
                # Mesmo motivo do container da coluna esquerda acima.
                html.Div(id='diario-blocos-coluna-dir'),
                ]), span={'base': 12, 'md': 7},
            ),
        ], gutter='md', mb='md', align='flex-start'),

        # `stats_geral` é o SEM filtro de período (ver a chamada em
        # `montar_sub_aba_diario`), igual ao `scores` — os dois lados da
        # tabela fundida precisam falar do mesmo recorte.
        #
        # "Análise de Estratégia" (2026-07-30) fica ACIMA de "Confiabilidade
        # por Estratégia", pedido explícito do docx — os dois são ALL-TIME,
        # mesmo recorte (stats_geral/scores computados 1x na entrada da aba).
        # Container reconstruível (2026-08-25, Fase 1.5) — os 7 blocos
        # ALL-TIME (Análise de Estratégia, Confiabilidade, Sentimento,
        # Pós-Breakeven, Sessões, Erros Técnicos, Status) eram montados
        # aqui no layout estático e nunca mais atualizados. Ver
        # `atualizar_blocos_alltime`.
        html.Div(id='diario-blocos-alltime'),
    ])


# Blocos que o Jesué pode esconder/reordenar (Fase 5, 2026-08-26). A ordem
# aqui é a ORDEM NATURAL — a que vale quando não há preferência salva, e a
# que um bloco novo herda ao ser criado.
#
# Só entram blocos ALL-TIME, de leitura/análise. Deliberadamente FORA:
# o header de KPIs, o calendário e os cards de período — são o núcleo
# operacional da tela, e deixar o usuário esconder o saldo do dia por
# acidente é um pé na porta que não vale o ganho.
_BLOCOS_PERSONALIZAVEIS = [
    ('analise_estrategia', 'Análise de Estratégia'),
    ('confiabilidade', 'Confiabilidade por Estratégia'),
    ('sentimento', 'Sentimento por Emoção'),
    ('pos_breakeven', 'Pós-Breakeven'),
    ('sessoes', 'Sessões de Mercado'),
    ('erros_tecnicos', 'Erros Técnicos'),
    ('status_badges', 'Status'),
]
_SLUGS_PERSONALIZAVEIS = [slug for slug, _ in _BLOCOS_PERSONALIZAVEIS]
_NOME_BLOCO = dict(_BLOCOS_PERSONALIZAVEIS)


def _layout_efetivo(layout: dict | None) -> dict:
    """Resolve a preferencia de layout que vale AGORA.

    `None` significa "o usuario nao mexeu em nada nesta sessao" — e nesse
    caso a verdade esta no disco, nao no store.

    Isto existe por causa de um bug real (2026-08-26): o
    `dcc.Store(data=config_operacional.dashboard_layout())` era avaliado
    dentro do `app.layout` ESTATICO, ou seja UMA vez, no start do processo.
    Salvar um layout e recarregar a pagina trazia de volta o valor capturado
    no boot — a preferencia ia pro disco corretamente e a tela ignorava.
    Mesma classe exata do bug dos 8 blocos congelados corrigido na Fase 1.5:
    ler estado mutavel no momento do import.

    Com o store nascendo `None` e todo leitor passando por aqui, a config
    e lida a cada render; o store so assume quando ha edicao pendente."""
    if layout is None:
        return config_operacional.dashboard_layout()
    return layout


def _ordenar_blocos(slugs_disponiveis: list[str], ordem_salva: list[str],
                     ocultos: list[str]) -> list[str]:
    """Aplica a preferência salva sobre a lista real de blocos do código.

    A regra que evita o pior modo de falha desta feature: a `ordem` salva é
    uma DICA, nunca a lista mestra. Slug salvo que não existe mais é
    ignorado; bloco NOVO que ainda não está em nenhuma config salva vai pro
    FIM e VISÍVEL. Sem isso, criar um card novo depois que o Jesué salvou um
    layout faria o card nascer invisível — e ele nunca saberia que existe."""
    conhecidos = [s for s in ordem_salva if s in slugs_disponiveis]
    novos = [s for s in slugs_disponiveis if s not in conhecidos]
    return [s for s in conhecidos + novos if s not in set(ocultos)]


def _blocos_alltime(tema: str = 'light', layout: dict | None = None) -> tuple[html.Div, html.Div, html.Div]:
    """Os blocos ALL-TIME do painel-dashboard, recalculados sob demanda.

    Existe porque até 2026-08-25 todos eles eram construídos UMA vez dentro
    de `_construir_diario_estatisticas` (que só roda no `app.layout`
    estático) e ficavam como IRMÃOS de `diario-resto-periodo-conteudo`, não
    filhos — logo nenhuma callback os alcançava. Dois sintomas visíveis:
    (1) o dado congelava no instante do start do processo e (2) o `tema`
    capturado no import fazia as figuras Plotly nunca trocarem de cor no
    toggle claro/escuro.

    Devolve os 3 grupos na MESMA ordem/posição visual de antes: coluna
    esquerda, coluna direita e a faixa ALL-TIME de largura cheia.

    Custo medido (287 trades reais, 2026-08-25): ~305 ms no total — depois
    de corrigir `analise_por_sessao`, que sozinha custava 2.000 ms por
    reler os catálogos de Sessão/Janela do disco a cada trade."""
    stats_geral = dt.calcular_estatisticas()
    scores = dt.calcular_score_confiabilidade()

    esquerda = html.Div([
        _bloco_anticovardia_score(tema),
        _bloco_discipline_score(tema),
        _bloco_duracao_performance(tema),
    ])
    direita = html.Div([
        _bloco_trades_recentes(tema),
        _bloco_progress_tracker(stats_geral['por_dia'], tema),
    ])
    # Cada bloco vira uma FUNCAO sem argumento (lazy): assim um bloco
    # escondido nao paga o custo de calcular o que nao vai aparecer —
    # `avaliar_pos_breakeven_carteira`/`analise_por_sessao` leem trade e
    # tick, nao sao de graca.
    construtores = {
        'analise_estrategia': lambda: _bloco_tradezella(
            'Análise de Estratégia', _bloco_analise_estrategia(stats_geral, tema),
            icone='tabler:puzzle', tom='destaque',
            ajuda='Melhor e pior estrategia, com recortes por horario, direcao, ativo e janela. Sempre ALL-TIME.'),
        'confiabilidade': lambda: _bloco_tradezella(
            'Confiabilidade por Estratégia',
            _ranking_confiabilidade_compacto(scores, stats_geral['por_estrategia']),
            icone='tabler:shield-check', tom='positivo',
            ajuda='Nota de confiabilidade por estrategia, combinando acerto, payoff e tamanho da amostra.'),
        'sentimento': lambda: _bloco_tradezella(
            'Sentimento por Emoção', _bloco_tags_emocionais(dt.analise_tags_emocionais()),
            icone='tabler:mood-smile', tom='info',
            ajuda='Taxa de acerto por estado emocional marcado no trade. Minimo de 3 trades por emocao.'),
        'pos_breakeven': lambda: _bloco_tradezella(
            'Pós-Breakeven', _bloco_pos_breakeven(replay_tick.avaliar_pos_breakeven_carteira()),
            icone='tabler:git-branch', tom='atencao',
            ajuda='Dos trades fechados no zero a zero, quantos teriam batido o stop (decisao certa) e quantos teriam batido o alvo (saiu cedo).'),
        'sessoes': lambda: _bloco_tradezella(
            'Sessões de Mercado', _bloco_sessoes_mercado(dt.analise_por_sessao()),
            icone='tabler:clock-hour-4', tom='info',
            ajuda='Acerto e resultado por sessao internacional (Asia/Londres/NY/B3), pelo horario de entrada.'),
        'erros_tecnicos': lambda: _bloco_tradezella(
            'Erros Técnicos', _bloco_tags_erros(dt.analise_tags_erros()),
            icone='tabler:alert-hexagon', tom='negativo',
            ajuda='Erros de execucao mais recorrentes e o custo acumulado de cada um. Ordenado por frequencia.'),
        'status_badges': _bloco_status_badges,
    }
    cfg = _layout_efetivo(layout)
    visiveis = _ordenar_blocos(_SLUGS_PERSONALIZAVEIS,
                                list(cfg.get('ordem') or []),
                                list(cfg.get('ocultos') or []))
    alltime = html.Div([construtores[slug]() for slug in visiveis if slug in construtores])
    return esquerda, direita, alltime


# `compress=True` (2026-08-25, Fase 1.1 do upgrade de UX/performance): o
# default do Dash é False — mesmo com `flask-compress` instalado, ele NÃO
# liga sozinho (`get_combined_config("compress", compress, False)`). Sem
# isto o servidor entregava ~10,1 MB por load sem gzip nenhum (medido ao
# vivo). Só `plotly.min.js` são 4.731 KB que viram 1.453 KB comprimidos
# (-69%); `dash_ag_grid.min.js` 1.276 -> 354 KB (-72%).
app = dash.Dash(
    __name__,
    title='Super Quant — Anticovardia',
    update_title=None,
    suppress_callback_exceptions=True,
    compress=True,
)

# Splash de carregamento (marca Anticovardia) — precisa viver no index_string,
# não em app.layout: o layout Python já é a página, então só o HTML bruto
# servido antes do Dash/React hidratar tem como cobrir esse intervalo. O
# script inline no <head> (não em assets/, que só carrega no rodapé do body)
# lê o tema salvo em localStorage e aplica `data-theme` ANTES do primeiro
# paint — sem isso o splash nasceria sempre claro e trocaria de cor na cara
# do usuário assim que assets/tema.js rodasse. Estilo/animação ficam em
# assets/preloader.css (deriva tudo de --bg/--gold já existentes) e
# assets/preloader.js remove o splash quando o layout real monta.
app.index_string = '''<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <title>{%title%}</title>
        {%favicon%}
        <!-- Google Fonts no <head>, NÃO em app.layout (Fase 1.2 do upgrade
             de UX/performance, 2026-08-25). Antes o <link> era um html.Link
             dentro do layout: a requisição da fonte só começava DEPOIS do
             React hidratar ~3,7 MB de JS, garantindo FOUT + reflow. O
             preconnect abre a conexão com o gstatic antes de o CSS ser
             parseado. Pesos: Inter ganhou 600/700 — o código usa fw 600/700
             em ~100 lugares e só 400/500 eram baixados, então o navegador
             vinha sintetizando o negrito (fake bold). -->
        <link rel="preconnect" href="https://fonts.googleapis.com">
        <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
        <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;600;700&family=JetBrains+Mono:wght@400;700&family=Inter:wght@400;500;600;700&display=swap">
        {%css%}
        <script>
          (function () {
            try {
              var bruto = localStorage.getItem('store-tema');
              var tema = bruto ? JSON.parse(bruto) : 'light';
              document.documentElement.setAttribute('data-theme', tema === 'dark' ? 'dark' : 'light');
            } catch (e) {
              document.documentElement.setAttribute('data-theme', 'light');
            }
          })();
        </script>
    </head>
    <body>
        <div id="sq-preloader">
          <svg class="sq-pre-grain" width="100%" height="100%">
            <filter id="sq-pre-ruido">
              <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" stitchTiles="stitch" />
              <feColorMatrix type="saturate" values="0" />
            </filter>
            <rect width="100%" height="100%" filter="url(#sq-pre-ruido)" />
          </svg>
          <div class="sq-pre-stage">
            <div class="sq-pre-marca">
              <div class="sq-pre-halo"></div>
              <div class="sq-pre-anel sq-pre-anel--1"></div>
              <div class="sq-pre-anel sq-pre-anel--2"></div>
              <div class="sq-pre-logo-wrap">
                <img class="sq-pre-logo-img" src="/assets/anticovardia_av.png" alt="Anticovardia" />
                <div class="sq-pre-sheen"></div>
              </div>
            </div>
            <div class="sq-pre-rotulo">Anticovardia</div>
            <div class="sq-pre-trilha"></div>
          </div>
        </div>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>'''

# Tokens de tema injetados no <head> a partir de design_tokens.py (Fase 2.1,
# 2026-08-26). Ficam aqui, e nao em assets/style.css, por 3 motivos: chegam
# antes de qualquer folha de estilo (nenhum frame com a cor errada); nao
# dependem da ordem alfabetica com que o Dash serve o assets/; e deixam
# explicito que a origem e o Python — o bloco `:root` foi REMOVIDO de
# style.css pra nao existirem duas declaracoes brigando.
app.index_string = app.index_string.replace(
    '</head>', '<style>' + dtok.css_tokens() + '</style></head>')


app.layout = dmc.MantineProvider(id='mantine-provider-dashboard', defaultColorScheme='light',
                                 theme=dtok.tema_mantine(), children=html.Div([

    # Toasts (Fase 4.1, 2026-08-26) — ver componentes_ui.container_toasts.
    ui.container_toasts(),


    # (Google Fonts saiu daqui pro <head> do index_string em 2026-08-25 —
    # ver comentário lá. Dentro do layout, o download da fonte ficava preso
    # atrás da hidratação do React.)

    # Store para mensagem pendente (para preloader)
    dcc.Store(id='store-mensagem-pendente', data=None),

    # Store para candle atual (atualizado a 1s)
    dcc.Store(id='store-candle-atual', data={}),

    # Store do ativo selecionado
    dcc.Store(id='store-ativo', data='WIN'),
    dcc.Store(id='store-metricas', data={}),
    # Qual velocímetro do hero está com o balão explicativo aberto — setado
    # via clique client-side (assets/hero_gauges.js), nunca por n_clicks do
    # Dash (ver comentário em construir_hero sobre por quê).
    dcc.Store(id='store-gauge-selecionado', data='forca'),

    # Candles pro gráfico Lightweight Charts do Hero — 2 stores, 2
    # cadências (mesmo padrão do SQ'98, ver dashboard_98.py): o histórico
    # completo (300 candles) só troca de ativo ou no tick LENTO de 30s;
    # reserializar 300 candles + o cliente reconstruir o gráfico inteiro
    # via setData() a cada 1s seria caro de propósito nenhum, já que só o
    # último candle muda tick a tick. O candle em formação atualiza no
    # tick RÁPIDO de 1s, sozinho, aplicado no cliente via `.update()` (1
    # candle) — bem mais barato que `setData()` (array inteiro).
    dcc.Store(id='store-candles-grafico', data=[]),
    dcc.Store(id='store-candle-grafico-live', data=None),

    # Níveis de S/R (mesmos do Price Action) pro desenho de linhas
    # horizontais no gráfico — ver `niveis_sr_para_grafico` (metricas.py,
    # compartilhado com dashboard_98.py), atualizado no mesmo tick de 1s
    # de `atualizar_dashboard`. O botão de olho só alterna esse booleano —
    # quem some/redesenha as linhas é assets/lwchart.js.
    dcc.Store(id='store-niveis-sr', data=[]),
    dcc.Store(id='store-sr-visivel', data=True),

    # MME21 (EMA21) — linha no gráfico, mesma arquitetura de 2 stores dos
    # candles (histórico completo no tick de 30s/troca de ativo via
    # `.setData()`; ponto vivo no tick de 1s via `.update()`) — ver
    # mme21_para_grafico/mme21_ponto_live em metricas.py.
    dcc.Store(id='store-mme21-serie', data={'ativo': None, 'serie': []}),
    dcc.Store(id='store-mme21-live', data={'ativo': None, 'ponto': None}),
    dcc.Store(id='store-mme21-visivel', data=True),

    # Alinhamento de Médias (2026-08-12) — 5 médias do gráfico dedicado
    # (`lw-chart-alinhamento`, ver `_construir_rastreador_estatico`). Só
    # histórico (setData, 30s/troca de ativo) — sem ponto vivo (1s): as
    # médias (EMA/VWAP/SMA) não mudam candle a candle o suficiente pra
    # justificar recalcular a cada tick, só o candle em formação em si
    # "respira" (reaproveita store-candle-grafico-live).
    dcc.Store(id='store-alinhamento-medias-serie', data={'ativo': None, 'medias': {}}),

    # Traçados manuais (aba "Traçados", ver tracados.py) — 2 direções, pra
    # nunca a mão do usuário competir com um redraw do servidor no meio de
    # um arraste (ver comentário completo em assets/lwchart.js):
    # store-tracado-criar/store-tracado-mover (cliente -> Python, via
    # dash_clientside.set_props) só persistem + recalculam Estudos, NUNCA
    # redesenham o gráfico; store-tracados-servidor (Python -> cliente) é
    # quem dispara o redesenho (carga inicial + depois de criar/apagar/editar).
    dcc.Store(id='store-tracado-criar'),
    dcc.Store(id='store-tracado-mover'),
    dcc.Store(id='store-tracados-servidor', data=[]),

    # Estado de expandir/colapsar a timeline de toques (Price Action E
    # Estudos dos Traçados) — dict {chave_card: bool}, chave estável
    # (id_tracado ou 'acima_1'/'abaixo_2' etc.) pra sobreviver ao
    # re-render completo que cada tick já faz.
    dcc.Store(id='store-timeline-expandida', data={}),

    # Popup de edição (duplo clique numa linha, ver assets/lwchart.js) —
    # guarda só o id_tracado sendo editado; None = popup fechado. Renderiza
    # dentro de 'tracado-overlay-editar' (fora da árvore das abas, mesmo
    # padrão de diario-overlay-detalhe em diario_app_classico.py).
    dcc.Store(id='store-tracado-editar'),

    # Store da seção ativa do menu lateral (rollout TradeZella, 2026-07-31)
    # — "Dashboard" (ex-Estatísticas) é a nova home/página inicial.
    dcc.Store(id='store-aba-ativa', data='dashboard'),
    # Menu retrátil (2026-07-31) — só a trilha de ícones fica visível
    # quando True (painel de rótulos recolhido + `navbar` do AppShell
    # encolhido, ver `alternar_menu_colapsado`).
    dcc.Store(id='store-menu-colapsado', data=True),
    # Árvore do menu (2026-08-04, fusão trilha+painel): {chave_grupo: bool}
    # — só grupos com sub-seções (hoje só 'coaching') usam isto. Clicar no
    # título do grupo abre/fecha a lista de sub-páginas inline, ver
    # `selecionar_aba`/`atualizar_arvore_menu`.
    dcc.Store(id='store-menu-grupo-aberto', data={}),

    # Tema claro/escuro (2026-07-17) — `storage_type='local'` persiste no
    # localStorage do navegador, sobrevive a reload/restart do servidor.
    # `store-tema-dummy` é o Output do clientside_callback que aplica o
    # tema (data-theme + gauges + postMessage pro iframe do Diário) — tem
    # que ser um Output PRÓPRIO, não `scroll-dummy` (todo uso existente de
    # scroll-dummy é allow_duplicate=True + prevent_initial_call=True; aqui
    # precisamos do oposto — aplicar o tema restaurado do localStorage JÁ
    # na carga inicial, não só depois do 1º clique da sessão).
    dcc.Store(id='store-tema', data='light', storage_type='local'),
    dcc.Store(id='store-tema-dummy'),

    # Overlay de transição da marca (2026-08-06, pedido do Jesué: clique no
    # menu/troca de ativo "dá impressão de travamento") — dois dummies
    # Output porque são dois clientside_callback INDEPENDENTES (menu e
    # ativo disparam em momentos diferentes), ambos escrevendo no mesmo
    # #overlay-troca-conteudo via id direto, não via Output declarado.
    dcc.Store(id='overlay-troca-painel-dummy'),
    dcc.Store(id='overlay-troca-ativo-dummy'),

    # Dummy Output da ponte de seção pro iframe do Diário (rollout
    # TradeZella, 2026-07-31) — ver clientside_callback perto de
    # `atualizar_painel_principal` e `assets/secao_diario.js`.
    dcc.Store(id='store-secao-dummy'),
    dcc.Store(id='store-hist-filtro-dummy'),

    # Filtro de data do Histórico vindo do clique num dia do calendário do
    # Dashboard (rollout TradeZella, 2026-07-31) — `clicar_dia_calendario`
    # escreve aqui (não pode mais escrever direto em `diario-hist-filtro-
    # data-calendario`, que agora mora no processo FILHO); um
    # clientside_callback repassa por postMessage, ver `assets/
    # secao_diario.js`.
    dcc.Store(id='store-historico-filtro-data-calendario'),

    # Interval rápido — 1s: atualiza preço, candle atual, fluxo
    dcc.Interval(id='interval-live', interval=1_000, n_intervals=0),
    # Interval lento — 30s: reconstrói features completas e blocos pesados
    dcc.Interval(id='interval-slow', interval=30_000, n_intervals=0),
    # Sincronização de posições abertas — cadência própria (ver comentário
    # junto de `sincronizar_posicoes`).
    dcc.Interval(id='interval-posicao-sync', interval=3_000, n_intervals=0),
    # Reconciliação MT5×diário — 5min, roda em background e silencioso
    # (feedback diário.txt, 2026-07-11: deixou de ser aba manual). Ver
    # `_reconciliar_background`/`resumo_reconciliacao`.
    dcc.Interval(id='interval-reconciliacao', interval=300_000, n_intervals=0),
    # Sync ao vivo cTrader (Fase 3, 2026-08-11) — mesma cadência do MT5,
    # mas thread/flag PRÓPRIAS (ver `sincronizar_ctrader`). Sempre presente
    # no layout mesmo com `ctrader_sync_ativo()` desligado — o callback
    # em si é quem checa a flag antes de fazer qualquer coisa.
    dcc.Interval(id='interval-ctrader-sync', interval=3_000, n_intervals=0),
    # Sync ao vivo NinjaTrader (treino Apex, 2026-08-12) — mesma cadência do
    # MT5/cTrader, thread/flag PRÓPRIAS (ver `sincronizar_ninjatrader`).
    # Sempre presente no layout mesmo com `ninjatrader_sync_ativo()`
    # desligado.
    dcc.Interval(id='interval-ninjatrader-sync', interval=3_000, n_intervals=0),

    # =========================================================================
    # MENU LATERAL (fusão trilha+painel, 2026-08-04 — correção do Jesué
    # sobre o rollout TradeZella original: "você colocou esse menu extra
    # ao lado como se fosse uma expansão... não quero dessa forma"). Antes
    # eram 2 elementos DOM paralelos (trilha de ícones + painel de
    # `NavLink` ícone+texto) — agora é UMA lista de linhas (`_linha_menu`),
    # 1 por grupo, que anima de "só ícone" (recolhido) pra "ícone + texto"
    # (expandido) via CSS (`.sq-menu-*`, `assets/style.css`), nunca
    # duplicando o item em outro lugar. Grupos com sub-seções (hoje só
    # Coaching) ganham uma árvore inline recolhível (chevron + lista
    # indentada, `store-menu-grupo-aberto`) em vez de um painel à parte.
    # `btn-menu-colapsar` (☰) continua encolhendo o `navbar` do próprio
    # `dmc.AppShell` (Output direto no prop, não só CSS) pra sobrar só os
    # ícones — mesma disciplina de sempre: nenhum elemento clicável é
    # recriado, só `className`/`style` mudam via callback (`atualizar_
    # menu_ativo`/`atualizar_arvore_menu`/`alternar_menu_colapsado`).
    dmc.AppShell([
        dmc.AppShellHeader(
            html.Div([
                html.Span('SUPER QUANT', style={
                    'fontSize': '16px', 'fontWeight': '700',
                    'fontFamily': FONTS['display'], 'color': C['gold'],
                    'letterSpacing': '0.1em',
                }),
                html.Span(' · ANTICOVARDIA', style={
                    'fontSize': '11px', 'color': C['text2'],
                    'fontFamily': FONTS['display'],
                }),
            ], style={'display': 'flex', 'alignItems': 'center', 'height': '100%', 'padding': '0 20px'}),
        ),
        dmc.AppShellNavbar(
            html.Div([
                html.Button(DashIconify(icon='tabler:menu-2', width=20),
                            id='btn-menu-colapsar', n_clicks=0, title='Recolher/expandir menu', style={
                    'width': '38px', 'height': '32px', 'border': 'none',
                    'background': 'transparent', 'color': C['text2'], 'cursor': 'pointer',
                    'marginBottom': '8px', 'display': 'flex', 'alignItems': 'center', 'justifyContent': 'center',
                }),
                html.Div([_linha_menu(grupo, nome, icone, sub) for grupo, nome, icone, sub in _GRUPOS_MENU],
                         style={'flex': 1, 'display': 'flex', 'flexDirection': 'column', 'gap': '2px'}),
                # Sino de notificações — movido pro pé do menu (2026-08-04,
                # pedido do Jesué: "coloque o sino para baixo" — ficava
                # solto no topo, com um vão grande até o rodapé quando
                # recolhido). `dmc.Popover` NÃO controlado por callback
                # (abre/fecha sozinho no clique, Mantine cuida do próprio
                # estado client-side) — mais simples e sem risco de
                # `ReferenceError` de Output pra um componente que só existe
                # client-side. `indicador-notificacoes` (badge vermelho) É
                # controlado via callback (`atualizar_badges_menu`), pois
                # reflete dado real (pendências).
                dmc.Popover([
                    dmc.PopoverTarget(
                        html.Div([
                            dmc.Indicator(
                                DashIconify(icon='tabler:bell', width=20, className='sq-menu-icone'),
                                id='indicador-notificacoes', size=8, color='red', disabled=True,
                            ),
                            html.Span('Notificações', className='sq-menu-texto'),
                        ], id='btn-notificacoes', n_clicks=0, title='Notificações',
                           className='sq-menu-item', style={'cursor': 'pointer'}),
                    ),
                    dmc.PopoverDropdown(html.Div(id='conteudo-notificacoes', children=[
                        dmc.Text('Notificações', size='sm', fw=700, mb='xs'),
                        dmc.Text('Nenhuma pendência agora.', size='xs', c=C['text2']),
                    ], style={'minWidth': '240px'})),
                ], position='right-start', withArrow=True),
                # Rodapé — sessão de usuário logado (visual, sem login real
                # por enquanto — ver `_bloco_sessao_usuario`).
                _bloco_sessao_usuario(),
            ], id='menu-coluna', className='sq-menu-coluna sq-menu-recolhido', style={
                'display': 'flex', 'flexDirection': 'column', 'height': '100%',
                'paddingTop': '4px', 'paddingBottom': '8px', 'boxSizing': 'border-box',
            }),
            p=0,
        ),
        dmc.AppShellMain(
    # =========================================================================
    # CONTEÚDO PRINCIPAL
    # =========================================================================
    html.Div(id='conteudo-principal', children=[

      # Overlay de transição (2026-08-06) — cobre só o conteúdo (nunca o
      # menu lateral), mostrado por 2 clientside_callback independentes:
      # um no clique do menu (junto do realce instantâneo da linha
      # clicada — ver `_marcar_e_mostrar_overlay_painel` mais abaixo) e
      # outro na troca de ativo. Duração fixa por temporizador (não há
      # como o clientside saber com certeza QUANDO o callback pesado
      # correspondente terminou sem replumbing invasivo — ver comentário
      # completo nos clientside_callback) — calibrada generosa o
      # suficiente pra cobrir o pior caso medido ao vivo, nunca some cedo
      # demais.
      html.Div(id='overlay-troca-conteudo', className='sq-pre-overlay', children=[
          _marca_mini_carregamento('media'),
      ]),

      # DASHBOARD (ex-Estatísticas do Diário) — nova página inicial
      # (rollout TradeZella, 2026-07-31: "Tire a aba Estatísticas de dentro
      # do Diário, e torne-o a página inicial do Dashboard"). Casca estática
      # construída 1x aqui (mesmo padrão do Hero/Quant Lab abaixo) — os
      # botões de navegação do calendário moram dentro dela, nunca
      # recriados; `atualizar_periodo_estatisticas` só troca `children`/
      # `style` de placeholders internos.
      html.Div(id='painel-dashboard', children=[
          _construir_diario_estatisticas(dt.calcular_estatisticas(), dt.calcular_score_confiabilidade(), 'light'),
      ]),

      html.Div(id='painel-quantlab', style={'display': 'none'}, children=[

        # Seletor WIN / WDO + status de conexão/contrato/atualização — só
        # fazem sentido dentro do Quant Lab agora (rollout TradeZella,
        # 2026-07-31: "essas informações agora só fazem sentido dentro do
        # Quant Lab"), não mais um cabeçalho global visível em qualquer
        # aba. MESMOS ids de sempre (`atualizar_dashboard`, tick de 1s,
        # não muda nada) — só a posição na árvore mudou. Estático, nunca
        # recriado (só `style` muda via `atualizar_estilo_ativo_
        # selecionado`) — ver docstring de `construir_hero`.
        html.Div([
            html.Div([
                # Filtro por Carteira (2026-08-18) — dropdown opcional que
                # restringe quais botões aparecem (ver
                # `atualizar_botoes_ativo_quantlab`); sem seleção, mostra
                # todo `_ativos_quant_lab_ordenados()` (comportamento de
                # sempre). `w=140` mesmo padrão de largura já usado nos
                # outros dropdowns de Carteira (Estatísticas/Histórico).
                dmc.Select(
                    id='quantlab-carteira', placeholder='Carteira', clearable=True, w=140,
                    value=None, data=contas_ativos.opcoes_carteira(),
                    style={'marginRight': '4px'},
                ),
                html.Div(id='botoes-ativo-quantlab', children=_botoes_ativo_quantlab(
                    _ativos_quant_lab_ordenados(), 'WIN',
                ), style={'display': 'flex', 'gap': '6px', 'flexWrap': 'wrap'}),
            ], style={'display': 'flex', 'gap': '6px', 'marginBottom': '6px', 'flexWrap': 'wrap',
                       'alignItems': 'center'}),
            html.Span(id='status-conexao', children='Inicializando...',
                      style={'fontSize': '11px', 'color': C['text2'],
                             'fontFamily': FONTS['display']}),
            html.Span(' · ', style={'color': C['border']}),
            html.Span(id='status-contrato', children='—',
                      style={'fontSize': '11px', 'fontFamily': FONTS['mono'],
                             'color': C['gold']}),
            html.Br(),
            html.Span(id='status-atualizacao', children='',
                      style={'fontSize': '11px', 'color': C['text2'],
                             'fontFamily': FONTS['display']}),
            html.Br(),
            # Janela de notícia (Copom/FOMC/NFP) — calendario_economico.py.
            # Registrado em 2026-07-02: não opera notícia, mas esses
            # horários distorcem a leitura de S/R (ver CHANGELOG.md).
            html.Span(id='status-calendario', children='',
                      style={'fontSize': '11px', 'fontFamily': FONTS['display']}),
        ], style={'marginBottom': '16px'}),

        # HERO — gauges + calendário econômico lado a lado (2026-08-08,
        # pedido do Jesué: "coloque o calendário do trading view na seção
        # hero... junto com os primeiros indicadores"). O calendário
        # (`_bloco_calendario_tradingview`) é um card TradeZella normal
        # (tz-card) ao lado da caixa-gradiente do Hero — não dentro dela,
        # pra não misturar o tratamento visual especial do Hero (gradiente)
        # com o chrome padrão de card usado no resto do app.
        html.Div([
            html.Div([
                html.Div([
                    # Gauges — casca estática (reforma TradeZella Fase 3), nunca
                    # recriada pelo tick de 1s (ver _construir_hero_gauges_estatico/
                    # atualizar_hero_gauges_valores) — só assim o dmc.RingProgress
                    # transiciona suave em vez de "piscar" a cada segundo.
                    _construir_hero_gauges_estatico(),
                    # Legendas — dinâmico, reconstruído a cada 1s (texto puro,
                    # sem animação, reconstruir é inofensivo).
                    html.Div(id='hero-conteudo', children=[
                        html.Div('Carregando base de dados...', style={
                            'color': C['text2'], 'fontFamily': FONTS['body'],
                            'fontSize': '14px', 'padding': '20px',
                        })
                    ]),
                ], style={
                    'display': 'flex', 'alignItems': 'center',
                    'gap': '16px', 'flexWrap': 'wrap',
                }),
                # Balão explicativo — estático (fora de hero-conteudo, nunca
                # recriado pelo tick de 1s), só muda via clique num gauge
                # (assets/hero_gauges.js + store-gauge-selecionado).
                html.Div(_balao_explicacao_gauge('forca'), id='balao-gauge-explicacao'),
            ], style={
                # #0E0E18 era hardcoded (não fazia parte do dicionário C) — nunca
                # acompanhava o tema, ficando escuro até no modo claro
                # (2026-07-17, achado real no screenshot de verificação).
                # var(--bg) é semanticamente equivalente (quase-preto no escuro,
                # cinza claro no claro) e já theme-aware de graça.
                'background': f'linear-gradient(135deg, {C["panel"]} 0%, {C["bg"]} 100%)',
                'border': f'1px solid {C["border"]}',
                'borderRadius': '14px', 'padding': '24px',
                # 'justifyContent': 'center' — o calendário ao lado (card
                # à parte, mais alto por natureza — tabela de eventos)
                # deixa essa caixa mais baixa que a linha inteira; com
                # `alignItems: 'stretch'` no pai (linha do Hero) essa caixa
                # estica até a altura do calendário, e centralizar o
                # conteúdo verticalmente evita sobrar um vão vazio só
                # embaixo (revisão de UX, 2026-08-08 — testado primeiro
                # sem centralizar, sobrava espaço vazio visível).
                'display': 'flex', 'flexDirection': 'column', 'justifyContent': 'center',
                'flex': '2', 'minWidth': '480px',
            }),
            _bloco_calendario_tradingview(),
        ], style={'display': 'flex', 'gap': '20px', 'flexWrap': 'wrap', 'alignItems': 'stretch', 'marginBottom': '24px'}),

        # NOTÍCIAS — News Impact/Próximo Evento, Reação Real de Preço,
        # Surpresa Econômica (FRED), Mentor de IA e manchetes em destaque
        # (FinancialJuice). Movida pra logo abaixo do Hero (2026-08-08,
        # pedido do Jesué: "acima do market view") — antes ficava no fim
        # do Quant Lab, abaixo até de Price Action, enterrando o alerta de
        # risco que motivou o módulo inteiro (ver
        # _construir_secao_mercado_externo).
        _construir_secao_mercado_externo(),

        # MARKET VIEW — casca estática (reforma TradeZella Fase 2), valores
        # preenchidos por `atualizar_market_view_valores` via id (ver
        # `_construir_market_view_estatico`/`calcular_market_view_valores`).
        _construir_market_view_estatico(),

        # RASTREADOR DE TENDÊNCIA — 4 leituras da MME21 (Maior/Média/Menor/
        # Micro) + Tendência Atual (Modo Aprendizagem.txt, 2026-07-20; ver
        # construir_rastreador_tendencia/analisar_rastreador_tendencia em
        # metricas.py). Jesué não opera a MME21 como estratégia principal —
        # só complementa o price action puro em dias de tendência — por
        # isso fica em seção própria, logo abaixo de Market View.
        html.Div([
            secao('RASTREADOR DE TENDÊNCIA'),
            _construir_rastreador_estatico(),
        ], style={'marginTop': '24px'}),

        # ALINHAMENTO DE MÉDIAS — seção própria (2026-08-13, pedido do
        # Jesué: "crie uma divisão... precisa ficar claro que são métodos
        # diferentes"). Mesmo `secao()` que separa as outras seções do
        # Quant Lab entre si — não é mais um card dentro de Rastreador de
        # Tendência.
        html.Div([
            secao('ALINHAMENTO DE MÉDIAS'),
            _construir_alinhamento_medias_estatico(),
        ], style={'marginTop': '24px'}),

        # PRICE ACTION + TRAÇADOS — uma seção só (Modo Aprendizagem.txt,
        # 2026-07-20): "TRAÇADOS E PRICE ACTION viram uma coisa só no mesmo
        # lugar, no QUANT LAB". O gráfico editável de Traçados (antes numa
        # aba própria, `painel-tracados`) É o gráfico da seção agora — o
        # antigo `lw-chart-price-action` (candle sem ferramenta de desenho)
        # foi removido por ser redundante (mesmo `window.SQ_CHART`, mesmos
        # stores de candles/MME21, só sem a barra de desenho). O motor não
        # sugere mais S/R sozinho — a análise completa (blocos de força)
        # agora só aparece pra linhas desenhadas manualmente, na seção
        # ESTUDOS abaixo. `price-action-conteudo` preserva só os 2 sinais
        # táticos independentes do detector de zonas (pivô imediato/em
        # formação, ver construir_price_action).
        html.Div([
            secao('PRICE ACTION'),
            html.Div([
                html.Button([_icone('tabler:pointer', tamanho=13), ' Cursor'], id='btn-tracado-cursor',
                            className='tracado-tool-btn tracado-tool-ativa',
                            **{'data-tracado-tool': 'cursor'}),
                html.Button([_icone('tabler:minus', tamanho=13), ' Nível S/R'], id='btn-tracado-horizontal',
                            className='tracado-tool-btn',
                            **{'data-tracado-tool': 'horizontal'}),
                html.Button([_icone('tabler:trending-up', tamanho=13), ' LTA/LTB'],
                            disabled=True, title='Em breve', className='tracado-tool-btn'),
                html.Button([_icone('tabler:route', tamanho=13), ' Canal'],
                            disabled=True, title='Em breve', className='tracado-tool-btn'),
                html.Button([_icone('tabler:triangle', tamanho=13), ' Figura'],
                            disabled=True, title='Em breve', className='tracado-tool-btn'),
                # Criar linha digitando o preço direto — sem precisar
                # clicar no gráfico (Modo Aprendizagem.txt, 2026-07-20:
                # "adicione um campo para... inserir a linha digitando o
                # preço diretamente"). Reaproveita tracados.criar_tracado
                # (mesmo CRUD do clique no gráfico), só um novo ponto de
                # entrada — ver criar_tracado_por_preco_callback.
                dcc.Input(
                    id='tracado-criar-preco', type='number', placeholder='Preço...',
                    step='any', style={
                        'width': '110px', 'background': C['bg'], 'border': f'1px solid {C["border"]}',
                        'borderRadius': '6px', 'padding': '6px 10px', 'color': C['text'],
                        'fontFamily': FONTS['mono'], 'fontSize': '14px', 'marginLeft': '8px',
                    },
                ),
                dmc.Button([_icone('tabler:plus', tamanho=13), ' Criar linha'],
                           id='btn-tracado-criar-preco', n_clicks=0, style={
                    'background': C['gold'], 'color': C['bg'], 'border': 'none',
                    'borderRadius': '6px', 'padding': '6px 12px', 'cursor': 'pointer',
                    'fontSize': '12px', 'fontWeight': '700', 'height': 'auto',
                }),
                html.Span(id='tracado-criar-preco-status', style={
                    'fontSize': '11px', 'color': C['text2'], 'marginLeft': '8px', 'alignSelf': 'center',
                }),
            ], style={'display': 'flex', 'gap': '8px', 'marginBottom': '12px', 'flexWrap': 'wrap', 'alignItems': 'center'}),
            html.Div([
                html.Div(id='lw-chart-tracados', style={'width': '100%', 'height': '100%'}),
                _botao_reset_zoom('btn-reset-zoom-tracados'),
                _botao_toggle_sr('btn-sr-toggle-tracados'),
                _botao_toggle_mme21('btn-mme21-toggle-tracados'),
            ], style={
                'height': '420px', 'marginBottom': '20px', 'position': 'relative',
                'background': C['bg'], 'border': f'1px solid {C["border"]}',
                'borderRadius': '10px',
            }),
            html.Div(id='price-action-conteudo'),
            html.Div([
                secao('ESTUDOS'),
                # Recomputar a leitura quantitativa (toques/força/probabilidade)
                # depois de arrastar um traçado tem um vai-e-vem real com o
                # servidor (trava de arquivo + reler o histórico inteiro) —
                # sem isso, a tela fica parada nesse meio tempo e parece
                # travada. dcc.Loading detecta sozinho quando o callback que
                # tem 'estudos-conteudo' como Output está rodando (Input
                # store-tracado-mover, ver atualizar_estudos) e mostra o
                # spinner por cima até o novo conteúdo chegar.
                dcc.Loading(
                    **ui.PROPS_CARREGAMENTO,
                    id='loading-estudos', custom_spinner=_marca_mini_carregamento(),
                    children=html.Div(id='estudos-conteudo'),
                ),
            ], style={'marginTop': '20px'}),
        ], style={'marginTop': '24px'}),

      ]),

      # PAINEL DIÁRIO — oculto por padrão, só visível quando store-aba-ativa
      # == 'diary'. Conteúdo é um <iframe> pra um processo Dash separado
      # (diario_app_classico.py, porta 8053, lançado automaticamente no
      # __main__ abaixo) — nenhum componente do Diário conta mais pro custo
      # de reconciliação do tick de 1s deste dashboard, não importa quão
      # pesado o Diário fique (ver
      # `C:\Users\jesue\.claude\plans\t-tulo-super-quant-eager-knuth.md`).
      html.Div(id='painel-diario', style={'display': 'none'}, children=[
          secao('DIÁRIO DE TRADE', id='painel-diario-titulo-texto'),
          html.Iframe(
              src='http://127.0.0.1:8053/',
              style={'width': '100%', 'height': '80vh', 'border': 'none'},
          ),
      ]),

      # Backtesting tick a tick (protótipo — ver
      # spec_prototipo_backtesting_tick.md) — conteúdo real montado sob
      # demanda por `carregar_backtest` (Input em store-aba-ativa), não
      # eager no boot do processo: evita ler o diário inteiro toda vez
      # que o dashboard sobe, só quando a aba é de fato aberta.
      html.Div(id='painel-back', style={'display': 'none'}, children=[
          secao('BACKTESTING TICK A TICK'),
          dcc.Loading(
              **ui.PROPS_CARREGAMENTO,
              id='loading-backtest', custom_spinner=_marca_mini_carregamento('media'),
              children=html.Div(id='backtest-conteudo'),
          ),
          dmc.Drawer(
              id='drawer-detalhe-backtest',
              opened=False,
              position='right',
              size='1160px',
              offset=16,
              radius='md',
              shadow='xl',
              title='Reconstrução Tick a Tick',
              transitionProps={'duration': 220, 'transition': 'slide-left'},
              overlayProps={'opacity': 0.15, 'blur': 2},
              children=dcc.Loading(
                  **ui.PROPS_CARREGAMENTO,
                  id='loading-backtest-drawer', custom_spinner=_marca_mini_carregamento(),
                  children=html.Div(id='drawer-detalhe-backtest-conteudo'),
              ),
          ),
          dcc.Store(id='store-backtest-id-trade'),
          dcc.Store(id='store-backtest-chart-payload'),
          dcc.Store(id='store-backtest-chart-dummy'),
      ]),
      html.Div(id='painel-config', style={'display': 'none'}, children=[
          secao('CONFIGURAÇÕES'),
          html.Div([
              html.Div('Tema', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Div([
                  html.Span('Escuro', style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['display']}),
                  html.Div(html.Div(className='tema-toggle-knob'), id='switch-tema', n_clicks=0,
                           className='tema-toggle', title='Alternar tema claro/escuro'),
                  html.Span('Claro', style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['display']}),
              ], style={'display': 'flex', 'alignItems': 'center', 'gap': '10px'}),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '320px',
              'marginBottom': '16px',
          }),
          # Modo Aprendizagem (Fase 3.1, 2026-07-21) — switch SERVIDOR de
          # verdade (config_operacional.py), não cosmético. O callback
          # Python só escreve `className` do próprio elemento (nunca
          # `children`) pra não resetar n_clicks (mesmo cuidado de
          # .tracado-tool-btn/.diario-estrela, ver assets/style.css).
          html.Div([
              html.Div('Modo Aprendizagem', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Div([
                  html.Span('Padrão', style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['display']}),
                  html.Div(
                      html.Div(className='modo-aprendizagem-toggle-knob'),
                      id='switch-modo-aprendizagem', n_clicks=0,
                      className='modo-aprendizagem-toggle' + (
                          ' modo-aprendizagem-toggle--ativo' if config_operacional.modo_aprendizagem_ativo() else ''),
                      title='Ligar/desligar Modo Aprendizagem',
                  ),
                  html.Span('Aprendizagem', style={'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['display']}),
              ], style={'display': 'flex', 'alignItems': 'center', 'gap': '10px'}),
              html.Div(
                  id='modo-aprendizagem-status',
                  children=_texto_status_modo_aprendizagem(config_operacional.modo_aprendizagem_ativo()),
              ),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '420px',
              'marginBottom': '16px',
          }),
          # Notificações (item 1D, upgrade 2026-08-04) — toggle por tipo
          # de evento do sino do menu lateral. Persistido em `config_
          # operacional.json` (mesmo arquivo do Modo Aprendizagem — server-
          # side de verdade, lido pelos 2 processos), não `localStorage`.
          html.Div([
              html.Div('Notificações', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Div([
                  dmc.Switch(id='switch-notif-posicao_aberta', label='Posição aberta/fechada',
                             checked=config_operacional.notificacoes_config()['posicao_aberta'], size='sm'),
                  dmc.Switch(id='switch-notif-pendencia_diario', label='Pendência de Diário',
                             checked=config_operacional.notificacoes_config()['pendencia_diario'], size='sm'),
                  dmc.Switch(id='switch-notif-pendencia_coaching', label='Pendência de Coaching',
                             checked=config_operacional.notificacoes_config()['pendencia_coaching'], size='sm'),
                  dmc.Switch(id='switch-notif-sinal_quantlab', label='Sinal do Quant Lab',
                             checked=config_operacional.notificacoes_config()['sinal_quantlab'], size='sm'),
                  dmc.Switch(id='switch-notif-aviso_noticia', label='Aviso de notícia (calendário econômico)',
                             checked=config_operacional.notificacoes_config()['aviso_noticia'], size='sm'),
              ], style={'display': 'flex', 'flexDirection': 'column', 'gap': '10px'}),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '420px',
              'marginBottom': '16px',
          }),
          # Recalibração (Fase 3.3, 2026-07-21) — botão manual (sem agenda
          # automática ainda, ver aprendizagem.py) que roda avaliar_
          # calibracao_postura + grava log auditável. NUNCA escreve
          # constante nenhuma — só calcula e mostra o que sugeriria.
          html.Div([
              html.Div('Recalibração (ajuste fino)', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Button('Rodar recalibração', id='btn-rodar-recalibracao', n_clicks=0, style={
                  'background': C['panel'], 'color': C['text'], 'border': f'1px solid {C["border"]}',
                  'borderRadius': '6px', 'padding': '6px 14px', 'cursor': 'pointer', 'fontSize': '12px',
                  'marginBottom': '10px',
              }),
              html.Div(id='recalibracao-resultado', children=_texto_log_recalibracao()),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '420px',
              'marginBottom': '16px',
          }),
          # Tick histórico (Fase 2 do Replay, 2026-08-11) — substitui
          # `python run_backtest.py --backfill-ticks[-ctrader]` rodado no
          # terminal. WIN/WDO/XAUUSD/EURUSD já capturam tick ao vivo
          # sozinhos (ver merge_fontes.atualizar_incremental/
          # ctrader_sync_worker._drenar_ticks) — este botão só cobre
          # catch-up de dias ANTIGOS (de antes dessa captura existir, ou
          # gaps além do que o incremental já resolve sozinho). Status
          # assíncrono (`estado['tick_backfill_status']`), lido a cada
          # `interval-slow` — pode levar minutos, não bloqueia o resto da
          # UI. WIN/WDO roda direto nesta thread; XAUUSD/EURUSD roda via
          # subprocesso (`_rodar_backfill_tick_background`) — o cTrader
          # Open API já mantém um reactor Twisted persistente rodando
          # neste processo (sync ao vivo), que não pode ser reiniciado.
          html.Div([
              html.Div('Tick Histórico', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Div(id='tick-cobertura-conteudo', children=_texto_cobertura_tick()),
              html.Button('Buscar tick histórico', id='btn-backfill-tick-historico', n_clicks=0, style={
                  'background': C['panel'], 'color': C['text'], 'border': f'1px solid {C["border"]}',
                  'borderRadius': '6px', 'padding': '6px 14px', 'cursor': 'pointer', 'fontSize': '12px',
                  'marginBottom': '10px',
              }),
              html.Div(id='tick-backfill-status', style={
                  'fontSize': '12px', 'color': C['text2'], 'fontFamily': FONTS['body'],
              }),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '480px',
              'marginBottom': '16px',
          }),
          # Sugestões estruturais (Fase 3.4, 2026-07-21) — painel SÓ DE
          # LEITURA (sem botão/edição nesta entrega): achados que não são
          # "mover um número dentro de limite" (ver aprendizagem.
          # registrar_sugestao_estrutural) — implementação real acontece
          # comigo (Claude Code) numa sessão futura, nunca automática.
          html.Div([
              html.Div('Sugestões Estruturais Pendentes', style={
                  'fontSize': '11px', 'color': C['text2'], 'textTransform': 'uppercase',
                  'letterSpacing': '0.08em', 'fontFamily': FONTS['display'], 'marginBottom': '10px',
              }),
              html.Div(id='sugestoes-estruturais-conteudo', children=_painel_sugestoes_estruturais()),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'maxWidth': '520px',
          }),
      ]),

      # Simulador de Performance Monte Carlo (Item 8 da priorização de gaps
      # vs. KTrader, 2026-08-22) — ferramenta isolada: parâmetros
      # hipotéticos digitados pelo usuário, nenhum dado real de trade
      # entra aqui. Mesmo padrão estrutural de `painel-config` (estático,
      # sem `estado`/lock).
      html.Div(id='painel-simulacao-mc', style={'display': 'none'}, children=[
          secao('SIMULADOR DE PERFORMANCE (MONTE CARLO)'),
          html.Div([
              html.Div(
                  'Projeta o resultado provável de uma sequência de operações, rodando '
                  f'{smc.N_SIMULACOES_PADRAO} cenários aleatórios com a taxa de acerto e o '
                  'risco:retorno informados. A média de todos os cenários é a expectativa '
                  'real — não uma previsão única.',
                  style={'fontSize': '12px', 'color': C['text2'], 'marginBottom': '6px', 'maxWidth': '600px'},
              ),
              html.Div(
                  'Por que "Monte Carlo"? É o nome padrão (finanças e estatística) para esse '
                  'método: em vez de calcular um único número exato, ele repete o evento '
                  'aleatório milhares de vezes — aqui, cada simulação é uma sequência inteira '
                  'de operações sorteadas com a sua taxa de acerto — e observa a distribuição '
                  'real dos resultados. O nome vem do cassino de Monte Carlo, referência usada '
                  'pelos cientistas que criaram a técnica nos anos 1940: é como girar a roleta '
                  'muitas vezes e ver a frequência dos resultados, em vez de prever um giro só.',
                  style={'fontSize': '11px', 'color': C['text2'], 'marginBottom': '16px', 'maxWidth': '600px', 'fontStyle': 'italic'},
              ),
              html.Div([
                  dmc.NumberInput(id='mc-taxa-vitoria', label='Taxa de Vitórias (%)', value=40,
                                    min=0, max=100, decimalScale=1, hideControls=True, style={'width': '160px'}),
                  dmc.NumberInput(id='mc-risco-retorno', label='Risco : Retorno (1:X)', value=3,
                                    min=0.1, decimalScale=2, step=0.5, hideControls=True, style={'width': '160px'}),
                  dmc.NumberInput(id='mc-risco-operacao', label='Risco por Operação (%)', value=2,
                                    min=0.1, max=99, decimalScale=1, step=0.5, hideControls=True, style={'width': '160px'}),
                  dmc.NumberInput(id='mc-n-operacoes', label='Número de Operações', value=15,
                                    min=1, max=500, hideControls=True, style={'width': '160px'}),
                  dmc.NumberInput(id='mc-capital-inicial', label='Capital Inicial (R$)', value=5000,
                                    min=1, decimalScale=2, hideControls=True, style={'width': '160px'}),
              ], style={'display': 'flex', 'gap': '12px', 'flexWrap': 'wrap', 'marginBottom': '14px'}),
              html.Button('Rodar Simulação', id='btn-rodar-simulacao-mc', n_clicks=0, style={
                  'background': C['gold'], 'color': C['bg'], 'border': 'none',
                  'borderRadius': '6px', 'padding': '8px 18px', 'cursor': 'pointer',
                  'fontSize': '12px', 'fontWeight': 700,
              }),
              html.Div(id='simulacao-mc-erro', style={'fontSize': '12px', 'color': C['red'], 'marginTop': '6px'}),
          ], style={
              'background': C['panel'], 'border': f'1px solid {C["border"]}',
              'boxShadow': 'var(--shadow-card)',
              'borderRadius': '10px', 'padding': '16px 20px', 'marginBottom': '16px',
          }),
          dcc.Loading(html.Div(id='simulacao-mc-resultado'), custom_spinner=_marca_mini_carregamento(), **ui.PROPS_CARREGAMENTO),
      ]),

    ], style={
        'padding': '24px 28px',
        'position': 'relative',
    }),
        ),
    ], id='appshell-principal', header={'height': 60}, navbar={'width': 52, 'breakpoint': 'sm'}, padding=0),

    # =========================================================================
    # CHAT FLUTUANTE — Mentor IA (ícone no canto inferior direito)
    # =========================================================================

    # Store para controlar se o chat está aberto
    dcc.Store(id='store-chat-aberto', data=False),

    # Botão flutuante
    html.Div([
        html.Button(_icone('tabler:sparkles', tamanho=26, cor=C['bg']), id='btn-chat-toggle', n_clicks=0, style={
            'width': '56px', 'height': '56px',
            'borderRadius': '50%',
            'background': f'linear-gradient(135deg, {C["gold"]}, #A07840)',
            'border': 'none', 'cursor': 'pointer',
            'display': 'flex', 'alignItems': 'center', 'justifyContent': 'center',
            'color': C['bg'],
            'fontWeight': '700', 'boxShadow': '0 4px 20px rgba(200,169,110,0.4)',
            'transition': 'transform 0.2s',
        }),
    ], style={
        'position': 'fixed', 'bottom': '28px', 'right': '28px',
        'zIndex': '1000',
    }),


    # Modal do chat — layout com alturas explícitas para cada zona
    html.Div([

        # Header — altura fixa 52px
        html.Div([
            html.Div([
                html.Span(_icone('tabler:sparkles', tamanho=14, cor=C['gold']), style={'marginRight': '4px'}),
                html.Span('MENTOR IA', style={
                    'fontSize': '14px', 'fontWeight': '700',
                    'fontFamily': FONTS['display'], 'color': C['text'],
                    'letterSpacing': '0.08em',
                }),
            ]),
            html.Button('×', id='btn-chat-fechar', n_clicks=0, style={
                'background': 'transparent', 'border': 'none',
                'color': C['text2'], 'fontSize': '20px',
                'cursor': 'pointer', 'padding': '0 8px', 'lineHeight': '1',
            }),
        ], style={
            'display': 'flex', 'justifyContent': 'space-between',
            'alignItems': 'center',
            'padding': '0 16px',
            'height': '52px',
            'borderBottom': f'1px solid {C["border"]}',
            'boxSizing': 'border-box',
            'flexShrink': '0',
        }),

        # Histórico — flex: 1 com minHeight: 0 é a forma correta de fazer overflow em flex
        html.Div(id='chat-historico', children=[
            html.Div([
                html.Span('Olá, Jesué. Estou monitorando o mercado.',
                          style={'color': C['text2'], 'fontSize': '14px',
                                 'fontFamily': FONTS['body']}),
            ], style={'padding': '8px 4px'}),
        ], style={
            'flex': '1',
            'minHeight': '0',      # CRÍTICO: sem isso o flex não respeita o overflow
            'overflowY': 'auto',
            'padding': '8px 12px',
            'display': 'flex',
            'flexDirection': 'column',
            'gap': '8px',
        }),

        # Dummy para scroll + loading
        html.Div(id='scroll-dummy', style={'display': 'none'}),
        dcc.Loading(
            **ui.PROPS_CARREGAMENTO,
            id='chat-loading', custom_spinner=_marca_mini_carregamento(),
            style={'position': 'absolute', 'bottom': '80px',
                   'left': '50%', 'transform': 'translateX(-50%)',
                   'zIndex': '10'},
            children=html.Div(id='chat-loading-target',
                               style={'height': '0', 'width': '0'}),
        ),

        # Seletor de modelo (2026-07-08) — Gemini + OpenRouter (automático
        # ou modelo específico, grátis/pago). "Automático" tenta vários
        # modelos grátis da OpenRouter em ordem até um responder, evitando
        # ficar preso no "limite excedido" de um único modelo/provedor.
        # Discreto de propósito — pequeno, cor apagada — não é o foco do
        # chat. Ver assets/style.css pro tema escuro (classes reais do
        # Dash 4.3, não mais o react-select antigo).
        html.Div([
            dcc.Dropdown(
                id='chat-modelo',
                options=ai_analyst.opcoes_modelo(),
                value='openrouter-auto',
                clearable=False, searchable=False,
                style={'fontFamily': FONTS['body'], 'fontSize': '11px', 'width': '200px'},
            ),
        ], style={
            'padding': '2px 12px', 'height': '20px',
            'display': 'flex', 'justifyContent': 'flex-start',
            'borderTop': f'1px solid {C["border"]}',
            'boxSizing': 'border-box', 'flexShrink': '0',
        }),

        # Input + botão — 2026-07-08: era de fato curto demais pra ler o
        # que estava sendo digitado, mas a correção certa é MAIS LINHAS
        # visíveis (textarea), não fonte maior — fonte volta ao tamanho
        # original. Botão usa alignSelf:stretch pra acompanhar a altura do
        # textarea automaticamente (nunca mais fica maior/menor que ele).
        html.Div([
            dcc.Textarea(
                id='chat-input',
                placeholder='Preço ou pergunta...',
                rows=3,
                style={
                    'flex': '1',
                    'background': C['bg'],
                    'border': f'1px solid {C["border"]}',
                    'borderRight': 'none',
                    'borderRadius': '10px 0 0 10px',
                    'padding': '10px 14px',
                    'color': C['text'],
                    'fontFamily': FONTS['body'],
                    'fontSize': '14px',
                    'lineHeight': '1.4',
                    'outline': 'none',
                    'resize': 'none',
                }
            ),
            html.Button('▶', id='btn-chat-enviar', n_clicks=0, style={
                'background': C['gold'], 'color': C['bg'],
                'border': 'none',
                'borderRadius': '0 10px 10px 0',
                'padding': '0 18px',
                'cursor': 'pointer',
                'fontWeight': '700', 'fontSize': '14px',
                'flexShrink': '0',
                'alignSelf': 'stretch',
                'display': 'flex', 'alignItems': 'center', 'justifyContent': 'center',
            }),
        ], style={
            'display': 'flex',
            'alignItems': 'stretch',
            'padding': '10px 12px',
            'borderTop': f'1px solid {C["border"]}',
            'boxSizing': 'border-box',
            'flexShrink': '0',
        }),

        # Status — altura fixa 28px
        html.Div(id='chat-status', children='',
                 style={
                     'fontSize': '11px', 'color': C['text2'],
                     'fontFamily': FONTS['mono'],
                     'padding': '4px 16px',
                     'height': '28px',
                     'textAlign': 'right',
                     'boxSizing': 'border-box',
                     'flexShrink': '0',
                 }),

    ], id='chat-modal-container', style={
        'display': 'none',
        'position': 'fixed', 'bottom': '96px', 'right': '28px',
        'width': '420px', 'height': '560px',  # +24px (seletor discreto) +~12px (textarea 3 linhas vs. input 1 linha) sobre o histórico
        'background': C['panel'],
        'border': f'1px solid {C["border"]}',
        'borderRadius': '16px', 'zIndex': '999',
        'boxShadow': '0 8px 40px rgba(0,0,0,0.6)',
        'flexDirection': 'column',
        'overflow': 'hidden',
    }),

    # Rodapé
    html.Div([
        html.Span('SUPER QUANT · ANTICOVARDIA', style={
            'fontSize': '11px', 'color': C['text2'],
            'fontFamily': FONTS['display'], 'letterSpacing': '0.08em',
        }),
    ], style={
        'textAlign': 'center', 'padding': '16px',
        'borderTop': f'1px solid {C["border"]}',
        'marginTop': '32px',
    }),

    # Popup de edição de traçado (duplo clique numa linha) — fora da árvore
    # das abas, mesmo padrão de diario-overlay-detalhe em
    # diario_app_classico.py: um placeholder vazio, populado por callback
    # quando store-tracado-editar tem um id_tracado.
    html.Div(id='tracado-overlay-editar'),

], style={
    'background': C['bg'],
    'minHeight': '100vh',
    'color': C['text'],
    'fontFamily': FONTS['body'],
}))


# =============================================================================
# CALLBACKS
# =============================================================================

# -----------------------------------------------------------------------------
# BACKTESTING TICK A TICK — protótipo (spec_prototipo_backtesting_tick.md)
# -----------------------------------------------------------------------------
# Grid + Drawer seguindo o MESMO molde já validado em diario_app_classico.py
# (_grid_historico/atualizar_detalhe_historico_grid): `cellClicked` nesta
# versão do dash-ag-grid nunca traz `data`, só rowIndex — recupera a linha
# via `State('rowData')`; toda coluna precisa `sortable: True` (senão
# `cellClicked` não dispara nela). Sem cross-import de diario_app_classico.py
# (convenção do projeto) — duplicado localmente, mesmo idioma.

_CELL_STYLE_ELEGIVEL_BACKTEST = {
    'styleConditions': [
        {'condition': "params.value === 'Tick disponível'", 'style': {'color': 'var(--green)'}},
        {'condition': "params.value === 'Sem ticket MT5'", 'style': {'color': 'var(--text2)'}},
    ]
}
_CELL_STYLE_RESULTADO_BACKTEST = {
    'styleConditions': [
        {'condition': 'params.value > 0', 'style': {'color': 'var(--green)', 'fontWeight': 700}},
        {'condition': 'params.value < 0', 'style': {'color': 'var(--red)', 'fontWeight': 700}},
    ]
}


def _linhas_grid_backtest() -> list[dict]:
    """1 linha por trade do Diário, marcando quais têm ticket MT5 vinculado
    (`tickets_finalizados.parquet`) — só esses são elegíveis a reconstrução
    tick a tick (ver "cobertura desigual da base" na spec)."""
    trades = dt.listar_trades()
    if trades.empty:
        return []

    tickets_df = persistencia.carregar_tickets_finalizados()
    ids_com_ticket = (set(int(i) for i in tickets_df['id_trade'].unique())
                       if tickets_df is not None and not tickets_df.empty else set())

    linhas = []
    for _, t in trades.sort_values('data_op', ascending=False).iterrows():
        id_trade = int(t['id_trade'])
        elegivel = id_trade in ids_com_ticket
        resultado = t.get('resultado_pontos')
        linhas.append({
            'id_trade': id_trade,
            'data': pd.Timestamp(t['data_op']).strftime('%d/%m/%Y') if pd.notna(t.get('data_op')) else '—',
            'ativo': t.get('ativo') or '—',
            'tipo_operacao': t.get('tipo_operacao') or '—',
            'resultado_pontos': float(resultado) if pd.notna(resultado) else None,
            'resultado_label': f"{resultado:+.0f} pts" if pd.notna(resultado) else '—',
            'elegivel': elegivel,
            'elegivel_label': 'Tick disponível' if elegivel else 'Sem ticket MT5',
            'acao_label': 'Ver' if elegivel else '—',
        })
    return linhas


def _grid_backtest(linhas: list) -> dag.AgGrid:
    return dag.AgGrid(
        id='grid-backtest',
        rowData=linhas,
        columnDefs=[
            {'field': 'id_trade', 'hide': True},
            {'field': 'data', 'headerName': 'Data', 'sortable': True, 'filter': True, 'maxWidth': 100},
            {'field': 'ativo', 'headerName': 'Ativo', 'sortable': True, 'filter': True, 'maxWidth': 80},
            {'field': 'tipo_operacao', 'headerName': 'Direção', 'sortable': True, 'filter': True, 'maxWidth': 90},
            {'field': 'resultado_label', 'headerName': 'Resultado', 'sortable': True, 'filter': True,
             'cellStyle': _CELL_STYLE_RESULTADO_BACKTEST},
            {'field': 'elegivel_label', 'headerName': 'Reconstrução', 'sortable': True, 'filter': True,
             'flex': 1, 'cellStyle': _CELL_STYLE_ELEGIVEL_BACKTEST},
            {'field': 'acao_label', 'headerName': '', 'sortable': True, 'filter': False, 'maxWidth': 75,
             'cellStyle': {'color': 'var(--gold)', 'fontWeight': 700, 'cursor': 'pointer'}},
        ],
        defaultColDef={'resizable': True, 'sortable': True, 'flex': 1},
        dashGridOptions={'domLayout': 'autoHeight', 'pagination': True, 'paginationPageSize': 20,
                          'paginationPageSizeSelector': [10, 20, 50, 100]},
        style={'width': '100%'},
        # ATENCAO (verificado ao vivo 2026-08-26): esta classe e INERTE. O AG
        # Grid 33+ roda a Theming API e ignora as classes `ag-theme-*` legadas
        # — o grid rodava no Quartz claro (IBM Plex Sans, acento #2196f3) nos
        # DOIS temas. Quem tematiza de verdade agora sao as variaveis --ag-*
        # geradas por `design_tokens.css_tokens()` e injetadas no <head>.
        # Se o grid aparecer com a cor errada, o conserto e LA, nao aqui.
        className='ag-theme-alpine',
    )


@app.callback(
    Output('backtest-conteudo', 'children'),
    Input('store-aba-ativa', 'data'),
)
def carregar_backtest(aba_ativa):
    """Monta a grid só quando a aba Backtesting é aberta de fato — não no
    boot do processo (mesmo raciocínio de `painel-diario` ser um iframe
    separado: nada aqui deve pesar no tick de 1s do resto do dashboard)."""
    if aba_ativa != 'back':
        return no_update
    linhas = _linhas_grid_backtest()
    if not linhas:
        return _placeholder_aba('Backtesting (nenhum trade lançado ainda)')
    n_elegiveis = sum(1 for l in linhas if l['elegivel'])
    return html.Div([
        html.Div(
            f'{n_elegiveis} de {len(linhas)} trades têm ticket MT5 vinculado — só esses '
            'permitem reconstrução tick a tick (trades antigos/importados sem ticket ficam '
            'de fora, ver spec_prototipo_backtesting_tick.md).',
            style={'fontSize': '12px', 'color': C['text2'], 'marginBottom': '12px'},
        ),
        _grid_backtest(linhas),
    ])


def _linha_veredito(label: str, valor) -> html.Div:
    return html.Div([
        html.Span(label, style={'color': C['text2'], 'fontSize': '12px'}),
        html.Span(str(valor), style={'fontFamily': FONTS['mono'], 'fontSize': '14px', 'fontWeight': 600}),
    ], style={'display': 'flex', 'justifyContent': 'space-between', 'padding': '6px 0',
              'borderBottom': f'1px solid {C["border"]}'})


def _conteudo_detalhe_backtest_indisponivel(linha: dict) -> html.Div:
    return _placeholder_aba(
        f"Trade #{linha.get('id_trade')} não tem ticket MT5 vinculado — "
        "sem reconstrução tick a tick possível (trade antigo/importado)."
    )


def _conteudo_detalhe_backtest_erro(id_trade: int, motivo: str) -> html.Div:
    return _placeholder_aba(f"Trade #{id_trade}: {motivo}")


def _conteudo_detalhe_backtest(id_trade: int) -> tuple:
    """Corpo do Drawer: alinha o trade contra os deals reais do MT5 (I/O —
    única chamada MT5 síncrona deste módulo, disparada só pelo clique do
    usuário), carrega o tick do dia já persistido (`--backfill-ticks`) e
    roda o motor de análise (`backtesting_tick.py`, puro). Retorna
    `(conteudo, payload_grafico)` — `payload_grafico` é `None` quando não
    há gráfico pra desenhar (erro ou sem tick)."""
    try:
        mt5_loader.conectar()
        alinhamento = backtest.alinhar_trade_tick(id_trade)
    except Exception as e:
        return _conteudo_detalhe_backtest_erro(id_trade, f"falha ao consultar o MT5 ({e})"), None
    finally:
        try:
            mt5_loader.desconectar()
        except Exception:
            pass

    if alinhamento is None:
        return _conteudo_detalhe_backtest_erro(id_trade, "deals não encontrados no MT5 pro período do trade."), None

    ticks = backtest.carregar_tick_para_trade(alinhamento)
    if ticks is None:
        return _conteudo_detalhe_backtest_erro(
            id_trade,
            f"tick do dia {alinhamento['datetime_entrada'].date()} ainda não foi baixado — "
            "rode `python run_backtest.py --backfill-ticks`.",
        ), None

    entrada, saida = alinhamento['datetime_entrada'], alinhamento['datetime_saida']
    tem_saida = saida is not None and alinhamento['preco_saida'] is not None

    q_entrada = backtest.qualidade_fill(
        ticks, entrada, alinhamento['preco_entrada'], alinhamento['tipo_operacao'], e_entrada=True)
    q_saida = (backtest.qualidade_fill(
        ticks, saida, alinhamento['preco_saida'], alinhamento['tipo_operacao'], e_entrada=False)
        if tem_saida else None)

    violinos = []
    estopado = None
    if tem_saida:
        janela_trade = ticks[(ticks['datetime'] >= entrada) & (ticks['datetime'] <= saida)]
        violinos = backtest.detectar_violinos(janela_trade, alinhamento['ativo'])
        estopado = backtest.correto_mas_estopado(
            ticks, alinhamento['ativo'], saida, alinhamento['preco_saida'], alinhamento['tipo_operacao'])

    cor_resultado = C['text2']
    resultado_label = '—'
    if tem_saida:
        sinal = 1 if alinhamento['tipo_operacao'] == 'compra' else -1
        pontos = (alinhamento['preco_saida'] - alinhamento['preco_entrada']) * sinal
        cor_resultado = C['green'] if pontos > 0 else (C['red'] if pontos < 0 else C['text2'])
        resultado_label = f"{pontos:+.0f} pts"

    header = html.Div([
        html.Div(f"Trade #{id_trade} — {alinhamento['ativo']} {alinhamento['contrato']} "
                  f"({alinhamento['tipo_operacao']})",
                  style={'fontSize': '14px', 'fontWeight': 700}),
        html.Div(resultado_label, style={'fontSize': '20px', 'fontWeight': 800, 'color': cor_resultado}),
        html.Div(
            'Saída exata do MT5' if alinhamento['exit_fonte'] == 'mt5_exato'
            else 'Saída aproximada (fonte: Diário — sem ticket de saída exato no MT5)',
            style={'fontSize': '11px', 'color': C['text2'] if alinhamento['exit_fonte'] == 'mt5_exato' else C['gold']},
        ),
    ], style={'marginBottom': '16px'})

    grafico = html.Div([
        html.Div(id='lw-chart-backtest', style={'width': '100%', 'height': '100%'}),
    ], style={
        'height': '380px', 'marginBottom': '4px', 'position': 'relative',
        'background': C['bg'], 'border': f'1px solid {C["border"]}', 'borderRadius': '10px',
    })

    secoes = [header, grafico]

    linhas_qualidade = []
    if q_entrada:
        linhas_qualidade.append(_linha_veredito(
            'Folga na entrada (pts deixados na mesa)', f"{q_entrada['folga_pontos']:.0f}"))
    if q_saida:
        linhas_qualidade.append(_linha_veredito(
            'Folga na saída (pts deixados na mesa)', f"{q_saida['folga_pontos']:.0f}"))
    if linhas_qualidade:
        secoes.append(_secao_detalhe_backtest('QUALIDADE DE EXECUÇÃO', html.Div(linhas_qualidade)))

    if tem_saida:
        linhas_veredito = [
            _linha_veredito('Violinos detectados na janela do trade', len(violinos)),
        ]
        if estopado is not None:
            linhas_veredito.append(_linha_veredito(
                'Correto mas estopado?',
                'SIM' if estopado['correto_mas_estopado'] else 'não',
            ))
            if estopado.get('excursao_favoravel_pontos') is not None:
                linhas_veredito.append(_linha_veredito(
                    f"Excursão favorável em {estopado['janela_minutos']} min após a saída",
                    f"{estopado['excursao_favoravel_pontos']:.0f} pts",
                ))
        secoes.append(_secao_detalhe_backtest('VEREDITO', html.Div(linhas_veredito)))

    secoes.append(_secao_detalhe_backtest('SIMULAÇÃO "E SE"', html.Div([
        html.Div([
            dcc.Input(id='backtest-sim-stop', type='number', placeholder='Stop (pts)', step='any',
                      style={'width': '110px', 'marginRight': '8px'}),
            dcc.Input(id='backtest-sim-alvo', type='number', placeholder='Alvo (pts, opcional)', step='any',
                      style={'width': '140px', 'marginRight': '8px'}),
            html.Button('Simular', id='backtest-sim-btn', style={
                'background': C['gold'], 'color': C['bg'], 'border': 'none',
                'borderRadius': '6px', 'padding': '6px 14px', 'cursor': 'pointer',
                'fontSize': '12px', 'fontWeight': 700,
            }),
        ], style={'display': 'flex', 'alignItems': 'center', 'marginBottom': '10px'}),
        html.Div(id='backtest-sim-resultado', style={'fontSize': '14px', 'fontFamily': FONTS['mono']}),
        # Item J da Fase 2 vs. KTrader (2026-08-24) — leitura por IA da
        # simulação "e se" acima, mesmo hub `ai_analyst._despachar_para_
        # modelo` do Mentor de IA principal. Recalcula a simulação de novo
        # (barato — só tick de 1 trade, já rápido em "Simular" acima) em
        # vez de guardar o resultado num Store — evita depender de estado
        # entre callbacks separados.
        html.Button('Analisar com IA', id='backtest-ia-btn', n_clicks=0, style={
            'background': 'transparent', 'color': C['gold'], 'border': f'1px solid {C["gold"]}',
            'borderRadius': '6px', 'padding': '6px 14px', 'cursor': 'pointer',
            'fontSize': '12px', 'fontWeight': 700, 'marginTop': '10px',
        }),
        dcc.Loading(html.Div(id='backtest-ia-resultado', style={'fontSize': '12px', 'marginTop': '8px', 'maxWidth': '600px'}),
                    custom_spinner=_marca_mini_carregamento()),
    ])))

    janela_grafico = ticks[
        (ticks['datetime'] >= entrada - pd.Timedelta(minutes=10)) &
        (ticks['datetime'] <= (saida if tem_saida else entrada) + pd.Timedelta(minutes=10))
    ]
    # Reamostra pra no máx. ~150 pontos ANTES de mandar pro gráfico —
    # achado real 2026-08-04: este build vendorizado da Lightweight
    # Charts tem um teto de renderização de ~166-184 barras (confirmado
    # até com dado sintético limpo e evenly-spaced — não é limite de
    # espaçamento/config, é intrínseco ao build) — passar mais que isso
    # faz `fitContent()`/qualquer range explícito ser silenciosamente
    # ignorado, mostrando só o rabo mais recente sem aviso nenhum. Tick
    # bruto de um trade de minutos facilmente passa de 1000+ pontos, daí
    # SEMPRE reamostrar aqui, não só quando "muito grande". Timestamps
    # também precisam ser ÚNICOS e crescentes (exigência da lib) — o
    # bucketing já garante isso. Só o TRAÇO visual perde granularidade;
    # a análise (qualidade_fill/detectar_violinos) roda no tick bruto.
    if janela_grafico.empty:
        tick_reamostrado = janela_grafico
    else:
        _MAX_PONTOS_GRAFICO = 150
        duracao_s = (janela_grafico['datetime'].max() - janela_grafico['datetime'].min()).total_seconds()
        largura_bucket_s = max(1, int(duracao_s // _MAX_PONTOS_GRAFICO) + 1)
        offset_s = (janela_grafico['datetime'] - janela_grafico['datetime'].min()).dt.total_seconds()
        bucket = (offset_s // largura_bucket_s).astype(int)
        tick_reamostrado = (
            janela_grafico.assign(_bucket=bucket)
            .groupby('_bucket', as_index=False)
            .agg(datetime=('datetime', 'last'), price=('price', 'last'))
        )

    payload = {
        'ticks': [
            {'time': int(dt.timestamp()), 'value': float(p)}
            for dt, p in zip(tick_reamostrado['datetime'], tick_reamostrado['price'])
        ],
        'linhas': [
            {'preco': alinhamento['preco_entrada'], 'cor': C['gold'], 'titulo': 'Entrada'},
        ] + ([{'preco': alinhamento['preco_saida'], 'cor': C['red'] if resultado_label.startswith('-') else C['green'],
               'titulo': 'Saída'}] if tem_saida else []),
        'marcadores': [
            {'time': int(entrada.timestamp()), 'position': 'belowBar' if alinhamento['tipo_operacao'] == 'compra' else 'aboveBar',
             'color': C['gold'], 'shape': 'arrowUp' if alinhamento['tipo_operacao'] == 'compra' else 'arrowDown',
             'text': 'Entrada'},
        ] + ([{'time': int(saida.timestamp()), 'position': 'aboveBar' if alinhamento['tipo_operacao'] == 'compra' else 'belowBar',
               'color': C['red'] if resultado_label.startswith('-') else C['green'],
               'shape': 'arrowDown' if alinhamento['tipo_operacao'] == 'compra' else 'arrowUp',
               'text': 'Saída'}] if tem_saida else []),
    }

    return html.Div(secoes), payload



def _secao_detalhe_backtest(titulo: str, conteudo) -> html.Div:
    """Mesmo molde de `_secao_detalhe_trade` em diario_app_classico.py
    (rótulo dourado maiúsculo + separador) — duplicado aqui de propósito,
    convenção do projeto (sem import cruzado entre módulos de UI)."""
    return html.Div([
        html.Div(titulo, style={
            'fontSize': '11px', 'color': C['gold'], 'fontFamily': FONTS['display'],
            'fontWeight': '700', 'textTransform': 'uppercase', 'letterSpacing': '0.06em',
            'marginBottom': '10px',
        }),
        conteudo,
    ], style={'paddingTop': '16px', 'marginTop': '16px', 'borderTop': f'1px solid {C["border"]}'})


@app.callback(
    Output('drawer-detalhe-backtest', 'opened', allow_duplicate=True),
    Output('drawer-detalhe-backtest-conteudo', 'children', allow_duplicate=True),
    Output('store-backtest-chart-payload', 'data', allow_duplicate=True),
    Output('store-backtest-id-trade', 'data', allow_duplicate=True),
    Input('grid-backtest', 'cellClicked'),
    State('grid-backtest', 'rowData'),
    prevent_initial_call=True,
)
def abrir_detalhe_backtest(cell_clicked, row_data):
    """Mesmo fix já validado em `diario_app_classico.atualizar_detalhe_
    historico_grid`: `cellClicked` nesta versão do dash-ag-grid nunca traz
    `data`, só `rowIndex` — recupera a linha via `State('rowData')`.
    `store-backtest-chart-payload` é um Store ESTÁTICO (já existe no
    layout inicial, ver `painel-back`) — nunca recriado aqui dentro, só
    atualizado via Output, pra não colidir em ID com ele mesmo."""
    if not cell_clicked or not row_data:
        return no_update, no_update, no_update, no_update
    row_index = cell_clicked.get('rowIndex')
    if row_index is None or not (0 <= row_index < len(row_data)):
        return no_update, no_update, no_update, no_update
    linha = row_data[row_index]
    if not linha.get('elegivel'):
        return True, _conteudo_detalhe_backtest_indisponivel(linha), None, no_update
    id_trade = linha.get('id_trade')
    if id_trade is None:
        return no_update, no_update, no_update, no_update
    conteudo, payload = _conteudo_detalhe_backtest(int(id_trade))
    return True, conteudo, payload, int(id_trade)


@app.callback(
    Output('backtest-sim-resultado', 'children'),
    Input('backtest-sim-btn', 'n_clicks'),
    State('backtest-sim-stop', 'value'),
    State('backtest-sim-alvo', 'value'),
    State('store-backtest-id-trade', 'data'),
    prevent_initial_call=True,
)
def simular_backtest(n_clicks, stop_pontos, alvo_pontos, id_trade):
    """Recalcula o resultado do trade com stop/alvo alternativos sobre a
    série de tick real — refaz o alinhamento (nova chamada MT5, rápida:
    só os deals de 1 trade) em vez de guardar os ticks inteiros no
    navegador (poderiam ser milhares de pontos por trade)."""
    if not n_clicks or not stop_pontos or id_trade is None:
        return no_update
    try:
        mt5_loader.conectar()
        alinhamento = backtest.alinhar_trade_tick(int(id_trade))
    except Exception as e:
        return f"Falha ao consultar o MT5: {e}"
    finally:
        try:
            mt5_loader.desconectar()
        except Exception:
            pass
    if alinhamento is None:
        return "Trade não encontrado."

    ticks = backtest.carregar_tick_para_trade(alinhamento)
    if ticks is None:
        return "Tick do dia não disponível."

    resultado = backtest.simular_stop_alternativo(
        ticks, alinhamento['datetime_entrada'], alinhamento['preco_entrada'],
        alinhamento['tipo_operacao'], float(stop_pontos),
        float(alvo_pontos) if alvo_pontos else None,
    )
    if resultado.get('saida') is None:
        return resultado.get('motivo', 'Sem dado suficiente.')
    return (f"Saída simulada: {resultado['saida']} @ {resultado['preco_saida']:.0f} "
            f"em {resultado['datetime_saida']} — resultado: {resultado['resultado_pontos']:+.0f} pts")


@app.callback(
    Output('backtest-ia-resultado', 'children'),
    Input('backtest-ia-btn', 'n_clicks'),
    State('backtest-sim-stop', 'value'),
    State('backtest-sim-alvo', 'value'),
    State('store-backtest-id-trade', 'data'),
    prevent_initial_call=True,
)
def analisar_backtest_ia(n_clicks, stop_pontos, alvo_pontos, id_trade):
    """Item J da Fase 2 vs. KTrader (2026-08-24) — leitura por IA da
    simulação "e se". Recalcula a simulação (mesma chamada de
    `simular_backtest` acima — barato, só tick de 1 trade) em vez de
    depender do texto já renderizado, pra sempre mandar pro
    `ai_analyst.gerar_analise_backtest` os números crus, não uma string
    formatada pra humano."""
    if not n_clicks or not stop_pontos or id_trade is None:
        return no_update
    try:
        mt5_loader.conectar()
        alinhamento = backtest.alinhar_trade_tick(int(id_trade))
    except Exception as e:
        return f"Falha ao consultar o MT5: {e}"
    finally:
        try:
            mt5_loader.desconectar()
        except Exception:
            pass
    if alinhamento is None:
        return "Trade não encontrado."
    ticks = backtest.carregar_tick_para_trade(alinhamento)
    if ticks is None:
        return "Tick do dia não disponível."

    stop_f, alvo_f = float(stop_pontos), (float(alvo_pontos) if alvo_pontos else None)
    resultado_sim = backtest.simular_stop_alternativo(
        ticks, alinhamento['datetime_entrada'], alinhamento['preco_entrada'],
        alinhamento['tipo_operacao'], stop_f, alvo_f,
    )
    if resultado_sim.get('saida') is None:
        return resultado_sim.get('motivo', 'Sem dado suficiente pra simular.')

    trades = dt.listar_trades()
    linha_trade = trades[trades['id_trade'] == int(id_trade)]
    real = linha_trade.iloc[0] if not linha_trade.empty else None
    contexto_trade = (
        f"Ativo: {alinhamento['ativo']}, direção: {alinhamento['tipo_operacao']}, "
        f"entrada @ {alinhamento['preco_entrada']:.0f}. "
        + (f"Resultado real: {real['tipo_saida']}, {real['resultado_pontos']:+.0f} pts "
           f"(stop real: {real.get('stop_pontos')}, alvo real: {real.get('alvo_pontos')})."
           if real is not None else "Dado do trade real não encontrado.")
    )
    resultado_texto = (
        f"Stop simulado: {stop_f} pts, alvo simulado: {alvo_f if alvo_f is not None else 'não informado'}. "
        f"Saída simulada: {resultado_sim['saida']} @ {resultado_sim['preco_saida']:.0f} "
        f"em {resultado_sim['datetime_saida']} — resultado: {resultado_sim['resultado_pontos']:+.0f} pts."
    )
    resposta = ai_analyst.gerar_analise_backtest(int(id_trade), contexto_trade, resultado_texto, stop_f, alvo_f)
    if resposta.get('erro'):
        return resposta['erro']
    return dcc.Markdown(resposta.get('texto', ''), style={'fontSize': '12px'})


app.clientside_callback(
    # try/catch é proposital — achado real 2026-08-04: uma exceção aqui
    # dentro (ex.: LightweightCharts lançando por qualquer motivo) parecia
    # corromper a aplicação da resposta INTEIRA do callback Python que
    # disparou esta store (o Drawer às vezes nem abria, mesmo o servidor
    # devolvendo os dados certos) — dash-renderer processa as callbacks
    # clientside dependentes como parte da mesma leva de atualização.
    # Nunca deixar este renderizador quebrar o resto da resposta.
    """function(payload) {
        try {
            if (window.SQ_CHART_BACK) window.SQ_CHART_BACK.renderizar(payload);
        } catch (e) {
            console.error('[backtest] falha ao renderizar o gráfico de tick:', e);
        }
        return '';
    }""",
    Output('store-backtest-chart-dummy', 'data'),
    Input('store-backtest-chart-payload', 'data'),
)


# Scroll automático do chat usando elemento dummy sem conflito com outros callbacks
app.clientside_callback(
    """
    function(children) {
        setTimeout(function() {
            var el = document.getElementById('chat-historico');
            if (el) { el.scrollTop = el.scrollHeight; }
        }, 200);
        return '';
    }
    """,
    Output('scroll-dummy', 'children'),
    Input('chat-historico', 'children'),
    prevent_initial_call=True,
)

# Pulso visual imediato ao trocar de ativo (WIN/WDO/WIN×WDO) — feedback de
# "o clique registrou" enquanto o conteúdo recarrega, sem esperar o
# round-trip do callback principal. Ver assets/style.css. Dispara só em
# store-ativo (nunca no tick de 1s), então não pisca a cada segundo.
app.clientside_callback(
    """
    function(ativo) {
        var el = document.getElementById('conteudo-principal');
        if (el) {
            el.classList.remove('trocando-ativo');
            void el.offsetWidth;  // força reflow p/ reiniciar a animação em cliques seguidos
            el.classList.add('trocando-ativo');
        }
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Alimenta os 2 gráficos Lightweight Charts (Price Action + Traçados) — só
# repassa os dados pro objeto que assets/lwchart.js expõe em
# window.SQ_CHART; a criação/estilo dos charts em si é toda lá, não aqui.
# Bug 2026-07-13 (1): só `c.series` (Price Action) recebia candles aqui — o
# gráfico da aba Traçados nunca ganhava setData(), ficava sempre vazio
# (só as linhas de S/R/MME21 apareciam, sem nenhum candle de fundo) —
# mesmo padrão de `assets_98/lwchart.js` (que já alimenta as 2 séries).
# Bug 2026-07-13 (2): setData() a cada 30s resetava o zoom/pan manual do
# usuário sozinho (comportamento da própria Lightweight Charts). `ativo`
# vai como State pra `atualizarCandlesCompletos` (assets/lwchart.js) saber
# se é troca de ativo (reseta o zoom de propósito) ou só o refresh
# periódico (preserva o zoom atual).
app.clientside_callback(
    """
    function(candles, ativo) {
        var c = window.SQ_CHART;
        if (c && c.atualizarCandlesCompletos) c.atualizarCandlesCompletos(candles, ativo);
        if (c && c.atualizarAlinhamentoCandles) c.atualizarAlinhamentoCandles(candles, ativo);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-candles-grafico', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Limpa as linhas de S/R IMEDIATAMENTE na troca de ativo, sem esperar o
# próximo tick de 1s recalcular store-niveis-sr — evita a janela onde uma
# linha da escala antiga (WIN ~170-190 mil vs WDO ~5 mil) distorce o
# autoscale do eixo enquanto os candles novos ainda não chegaram/renderizam
# (ver comentário de limparTudo em assets/lwchart.js).
app.clientside_callback(
    """
    function(ativo) {
        var c = window.SQ_CHART;
        if (c && c.limparTudo) c.limparTudo();
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Candle "vivo" a cada 1s — `.update()` (1 candle só) em vez de `setData()`
# (array inteiro): é o método que a própria Lightweight Charts documenta
# pra atualização em tempo real, muito mais barato que reconstruir o
# gráfico inteiro a cada tick. Atualiza as 2 séries (mesmo motivo do
# setData acima).
#
# Bug real 2026-08-15 (hard test, achado no console: "Cannot update oldest
# data" ao trocar de ativo no Quant Lab): faltava aqui a MESMA checagem de
# `ativo` que `desenharNiveisSR`/`atualizarMME21Live` já fazem (ver
# comentário em `atualizar_dashboard` sobre `niveis_sr`) — sem ela, uma
# resposta atrasada do tick de 1s de um ativo anterior (`threaded=True`,
# ordem de chegada não garantida) chegava DEPOIS da troca de ativo já ter
# recarregado a série via `setData()`, e o `.update()` com o timestamp
# antigo era rejeitado pela lib. `candle_live` agora vem como
# `{ativo, candle}` (`dashboard.py::atualizar_dashboard`).
app.clientside_callback(
    """
    function(payload, ativoAtual) {
        var c = window.SQ_CHART;
        if (!payload || !c) return '';
        if (ativoAtual && payload.ativo && payload.ativo !== ativoAtual) return '';
        var candle = payload.candle;
        if (candle) {
            if (c.series) c.series.update(candle);
            if (c.tracadosSeries) c.tracadosSeries.update(candle);
            if (c.atualizarAlinhamentoCandleLive) c.atualizarAlinhamentoCandleLive(candle);
        }
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-candle-grafico-live', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Alinhamento de Médias (2026-08-12) — gráfico dedicado
# (lw-chart-alinhamento), instância própria (pedido do Jesué: "merece um
# gráfico exclusivo"). Candles reaproveitam store-candles-grafico — mas a
# atualização em si é feita DENTRO do clientside_callback de
# atualizarCandlesCompletos acima (ver comentário lá), NÃO como uma
# segunda callback separada aqui: um bug real encontrado 2026-08-13 —
# registrar um SEGUNDO app.clientside_callback com o MESMO (Output, Input,
# State) exato (scroll-dummy/store-candles-grafico/store-ativo) faz o
# navegador só disparar o ÚLTIMO registrado, calando silenciosamente o
# primeiro (o Price Action/Traçados parou de receber candles inteiramente).
# Só o histórico das 5 MÉDIAS (store-alinhamento-medias-serie, Input
# exclusivo, sem colisão) continua como callback própria.

# Alinhamento de Médias — as 5 médias (histórico completo, setData, cadência de 30s).
app.clientside_callback(
    """
    function(payload, ativoAtual) {
        var c = window.SQ_CHART;
        if (c && c.atualizarAlinhamentoMedias) c.atualizarAlinhamentoMedias(payload, ativoAtual);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-alinhamento-medias-serie', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Ícone de olho — só inverte o booleano compartilhado; quem decide o que
# fazer com ele é o callback de desenho logo abaixo.
app.clientside_callback(
    """
    function(n, visivel) {
        return !visivel;
    }
    """,
    Output('store-sr-visivel', 'data'),
    Input('btn-sr-toggle-tracados', 'n_clicks'),
    State('store-sr-visivel', 'data'),
    prevent_initial_call=True,
)

# Desenha/atualiza as linhas de S/R no gráfico — dispara tanto quando os
# níveis mudam (tick de 1s) quanto quando o olho é clicado.
# `desenharNiveisSR` (assets/lwchart.js) sempre limpa as linhas antigas
# antes de redesenhar — nunca acumula. `store-ativo` vai como State (não
# Input, não deve disparar redesenho sozinho) só pra `desenharNiveisSR`
# comparar contra a tag `ativo` do payload e descartar respostas atrasadas
# de um ativo já trocado (ver comentário no Output de `store-niveis-sr`
# em `atualizar_dashboard`).
app.clientside_callback(
    """
    function(niveis, visivel, ativoAtual) {
        var c = window.SQ_CHART;
        if (c && c.desenharNiveisSR) c.desenharNiveisSR(niveis, visivel, ativoAtual);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-niveis-sr', 'data'),
    Input('store-sr-visivel', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# MME21 — histórico completo (setData, cadência de 30s/troca de ativo).
app.clientside_callback(
    """
    function(payload, ativoAtual) {
        var c = window.SQ_CHART;
        if (c && c.atualizarMME21Serie) c.atualizarMME21Serie(payload, ativoAtual);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-mme21-serie', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# MME21 — ponto vivo (update, tick de 1s).
app.clientside_callback(
    """
    function(payload, ativoAtual) {
        var c = window.SQ_CHART;
        if (c && c.atualizarMME21Live) c.atualizarMME21Live(payload, ativoAtual);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-mme21-live', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)

# Ícone de olho da MME21.
app.clientside_callback(
    """
    function(n, visivel) {
        return !visivel;
    }
    """,
    Output('store-mme21-visivel', 'data'),
    Input('btn-mme21-toggle-tracados', 'n_clicks'),
    State('store-mme21-visivel', 'data'),
    prevent_initial_call=True,
)
app.clientside_callback(
    """
    function(visivel) {
        var c = window.SQ_CHART;
        if (c && c.toggleMME21) c.toggleMME21(visivel);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-mme21-visivel', 'data'),
    prevent_initial_call=True,
)

# Tema claro/escuro (2026-07-17) — clique no switch inverte o tema, mesmo
# idioma do toggle MME21 acima.
app.clientside_callback(
    """
    function(n, temaAtual) {
        return (temaAtual === 'light') ? 'dark' : 'light';
    }
    """,
    Output('store-tema', 'data'),
    Input('switch-tema', 'n_clicks'),
    State('store-tema', 'data'),
    prevent_initial_call=True,
)

# Aplica o tema: data-theme no <html>, retema os gauges/gráfico via
# window.SQ_CHART, repassa pro iframe do Diário via postMessage. Output
# PRÓPRIO (store-tema-dummy, não scroll-dummy) e SEM prevent_initial_call —
# precisa rodar já na carga inicial pra aplicar o tema restaurado do
# localStorage antes do usuário ver a página (ver comentário no
# dcc.Store(id='store-tema-dummy') no layout).
app.clientside_callback(
    """
    function(tema) {
        window.SQ_TEMA = window.SQ_TEMA || {};
        window.SQ_TEMA.atual = tema || 'light';
        var switchEl = document.getElementById('switch-tema');
        if (switchEl) switchEl.classList.toggle('tema-toggle--claro', window.SQ_TEMA.atual === 'light');
        if (window.SQ_TEMA.aplicarLocal) window.SQ_TEMA.aplicarLocal(window.SQ_TEMA.atual);
        var iframe = document.querySelector('#painel-diario iframe');
        if (iframe) iframe.contentWindow.postMessage({tipo: 'sq-tema', tema: window.SQ_TEMA.atual}, '*');
        return '';
    }
    """,
    Output('store-tema-dummy', 'data'),
    Input('store-tema', 'data'),
)

# Ponte DMC (rollout TradeZella, 2026-07-31) — `dmc.MantineProvider` tem
# sistema de tema PRÓPRIO (`forceColorScheme`), independente do `C`/CSS
# vars já existente. Sem isso, componentes DMC (AppShell/NavLink/Card)
# ficariam sempre no esquema default enquanto o resto da página troca por
# CSS var — os dois sistemas precisam ouvir o MESMO `store-tema` (mesmo
# padrão já usado em `diario_app_classico.py`).
app.clientside_callback(
    "function(tema) { return tema || 'light'; }",
    Output('mantine-provider-dashboard', 'forceColorScheme'),
    Input('store-tema', 'data'),
)


# Modo Aprendizagem (Fase 3.1, 2026-07-21) — DIFERENTE do tema: precisa de
# round-trip de servidor de verdade (escreve em config_operacional.py, lido
# por processos separados). Output é só `className` do próprio switch +
# `children` de um Div SEPARADO de status — nunca `children` do switch em
# si, senão n_clicks reseta a cada clique (mesma lição de
# .tracado-tool-btn/.diario-estrela).
@app.callback(
    Output('switch-modo-aprendizagem', 'className'),
    Output('modo-aprendizagem-status', 'children'),
    Input('switch-modo-aprendizagem', 'n_clicks'),
    prevent_initial_call=True,
)
def alternar_modo_aprendizagem(n_clicks):
    atual = config_operacional.modo_aprendizagem_ativo()
    config_operacional.definir_modo_aprendizagem(not atual)
    ativo_final = config_operacional.modo_aprendizagem_ativo()  # relê — fonte da verdade, mesmo se a trava tiver recusado a escrita
    classe = 'modo-aprendizagem-toggle' + (' modo-aprendizagem-toggle--ativo' if ativo_final else '')
    return classe, _texto_status_modo_aprendizagem(ativo_final)


# Notificações (item 1D) — 1 callback por switch (`dmc.Switch` já expõe
# `checked` como fonte da verdade, sem precisar de className manual como
# o toggle CSS antigo do Modo Aprendizagem).
def _registrar_switch_notificacao(chave: str):
    @app.callback(
        Output(f'switch-notif-{chave}', 'checked'),
        Input(f'switch-notif-{chave}', 'checked'),
        prevent_initial_call=True,
    )
    def _callback(checked):
        config_operacional.definir_notificacao(chave, bool(checked))
        return no_update
    _callback.__name__ = f'alternar_notificacao_{chave}'


for _chave_notif in ('posicao_aberta', 'pendencia_diario', 'pendencia_coaching', 'sinal_quantlab', 'aviso_noticia'):
    _registrar_switch_notificacao(_chave_notif)


@app.callback(
    Output('recalibracao-resultado', 'children'),
    Input('btn-rodar-recalibracao', 'n_clicks'),
    prevent_initial_call=True,
)
def rodar_recalibracao_callback(n_clicks):
    """Botão 'Rodar recalibração' (Fase 3.3) — chama `aprendizagem.
    rodar_recalibracao()` de verdade (síncrono, é rápido e de uso raro,
    mesmo padrão do botão 'Reconciliar agora'). Nunca escreve constante
    nenhuma, só recalcula o log e mostra o resultado."""
    try:
        aprendizagem.rodar_recalibracao()
    except Exception as e:
        return html.Div(_texto_com_icone('tabler:alert-triangle', f'Erro ao recalibrar: {str(e)[:150]}'),
                         style={'fontSize': '12px', 'color': C['red'], 'display': 'flex', 'alignItems': 'center', 'gap': '4px'})
    return _texto_log_recalibracao()


@app.callback(
    Output('btn-backfill-tick-historico', 'children'),
    Input('btn-backfill-tick-historico', 'n_clicks'),
    prevent_initial_call=True,
)
def iniciar_backfill_tick_historico(n_clicks):
    """Botão "Buscar tick histórico" (Fase 2 do Replay, 2026-08-11) —
    dispara em thread própria (`threading.Thread(daemon=True)`, mesmo
    padrão assíncrono de `carregar_bases`, NÃO o síncrono da Recalibração
    — isso pode levar minutos). Só atualiza o `children` do PRÓPRIO botão
    (nunca o recria) — mesma disciplina de sempre contra resetar
    `n_clicks`. Ignora clique duplo enquanto já está rodando."""
    if not n_clicks:
        return no_update
    with lock:
        ja_rodando = estado['tick_backfill_rodando']
    if ja_rodando:
        return no_update
    threading.Thread(target=_rodar_backfill_tick_background, daemon=True).start()
    return 'Rodando...'


@app.callback(
    Output('tick-backfill-status', 'children'),
    Output('tick-cobertura-conteudo', 'children'),
    Input('interval-slow', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_status_backfill_tick(_n, aba_ativa):
    """Poll leve (30s, granularidade suficiente pra um job de minutos) do
    status do backfill manual + cobertura atual em disco — cobertura
    também reflete a captura ao vivo (merge_fontes.atualizar_incremental),
    não só o backfill manual.

    Gate por `aba_ativa` (2026-08-19, auditoria dos 10 callbacks de
    `interval-slow` que faltava fazer desde o fix dos 4 de `interval-live`)
    — `tick-backfill-status`/`tick-cobertura-conteudo` só existem dentro de
    Configurações; sem isso, `_texto_cobertura_tick` (stat de arquivo por
    ativo) rodava a cada 30s pra sempre, em qualquer painel."""
    if aba_ativa != 'config':
        return no_update, no_update
    return _texto_status_backfill_tick(), _texto_cobertura_tick()


@app.callback(
    Output('store-ativo', 'data'),
    Input({'type': 'btn-ativo-quantlab', 'index': ALL}, 'n_clicks'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def selecionar_ativo(n_clicks_lista, ativo_atual):
    """Filtro por Carteira (2026-08-18) — generalizado de 4 `Input`s fixos
    (`btn-win`/`btn-wdo`/`btn-xauusd`/`btn-eurusd`) pra `ALL` sobre o id
    pattern-matching `{'type': 'btn-ativo-quantlab', 'index': ativo}` —
    suporta N botões (o catálogo inteiro, ou o subconjunto restrito por
    Carteira). `triggered_id['index']` é o próprio nome do ativo, direto,
    sem precisar de mapa string→ativo (mesmo padrão já usado em
    `diario_app_classico.py` pra ids pattern-matching)."""
    triggered = callback_context.triggered_id
    if not triggered or not isinstance(triggered, dict):
        return ativo_atual
    return triggered.get('index', ativo_atual)


@app.callback(
    Output('botoes-ativo-quantlab', 'children'),
    Input('quantlab-carteira', 'value'),
    State('store-ativo', 'data'),
)
def atualizar_botoes_ativo_quantlab(carteira_id, ativo_atual):
    """Filtro por Carteira (2026-08-18) — regenera o conjunto de botões
    restrito aos ativos da Carteira selecionada; sem seleção, volta ao
    catálogo inteiro (`_ativos_quant_lab_ordenados()`, comportamento de
    sempre). Só dispara na troca do dropdown de Carteira, nunca no clique
    de um botão de ativo — não é o padrão perigoso de recriar um
    componente a partir de seu próprio clique (ver docstring de
    `_botoes_ativo_quantlab`)."""
    if carteira_id is None:
        ativos = _ativos_quant_lab_ordenados()
    else:
        df = contas_ativos.listar_carteiras()
        linha = df[df['id'] == int(carteira_id)]
        ativos_carteira = list(linha.iloc[0]['ativos']) if not linha.empty else []
        ativos = _ativos_quant_lab_ordenados(ativos_carteira)
    return _botoes_ativo_quantlab(ativos, ativo_atual)


# Overlay de transição na troca de ativo (2026-08-06, mesmo pedido do
# menu) — cobre a cadeia pesada disparada por `store-ativo`
# (`atualizar_dashboard` recalculando hero/market-view/price-action a
# partir do zero, mais candles/traçados/MME21 completos, ver investigação
# que motivou isto). Duração fixa (1,4s) em vez de detectar o fim real do
# callback: `atualizar_dashboard` também é re-executado a cada
# `interval-live` (tick automático), então um `dcc.Loading`/`target_
# components` amarrado direto nas suas saídas piscaria a cada poucos
# segundos, sempre — o gatilho aqui é só `store-ativo`, nunca o interval,
# então o overlay só aparece quando é de fato uma troca manual. 1,4s foi
# calibrado contra o tempo real medido ao vivo (~200-300ms por request,
# várias requests encadeadas) com margem de sobra.
app.clientside_callback(
    """
    function(ativo) {
        var overlay = document.getElementById('overlay-troca-conteudo');
        if (overlay) {
            overlay.classList.add('sq-pre-overlay--visivel');
            clearTimeout(window.__sqOverlayAtivoTimer);
            window.__sqOverlayAtivoTimer = setTimeout(function () {
                overlay.classList.remove('sq-pre-overlay--visivel');
            }, 1400);
        }
        return '';
    }
    """,
    Output('overlay-troca-ativo-dummy', 'data'),
    Input('store-ativo', 'data'),
    prevent_initial_call=True,
)


@app.callback(
    Output({'type': 'btn-ativo-quantlab', 'index': ALL}, 'style'),
    Input('store-ativo', 'data'),
    State({'type': 'btn-ativo-quantlab', 'index': ALL}, 'id'),
)
def atualizar_estilo_ativo_selecionado(ativo, ids_botoes):
    """Só troca a cor do botão ativo — dispara apenas quando `store-ativo`
    muda (clique real), nunca a cada tick de 1s. Mantém os `html.Button`
    intactos (nunca recriados por ESTE callback), preservando `n_clicks`
    no browser. Generalizado (2026-08-18) pra `ALL` sobre o id pattern-
    matching — o `State` de `id` dá a lista de ativos ATUALMENTE
    renderizados (pode ser o catálogo inteiro ou um subconjunto restrito
    por Carteira), na mesma ordem que o Dash espera de volta no `Output`."""
    return [_estilo_botao_ativo(id_botao['index'], ativo) for id_botao in ids_botoes]


@app.callback(
    Output('balao-gauge-explicacao', 'children'),
    Input('store-gauge-selecionado', 'data'),
    State('store-ativo', 'data'),
)
def renderizar_balao_gauge(gauge_selecionado, ativo):
    """Dispara só quando o clique client-side (assets/hero_gauges.js) muda
    `store-gauge-selecionado` — nunca no tick de 1s (ver comentário em
    construir_hero/_balao_explicacao_gauge sobre por quê o balão mora fora
    de hero-conteudo). 'big_players' (Fase 4, 2026-07-21) é o único
    dinâmico — recalcula fresco no clique (lê `estado['bases']`, já em
    memória, sem I/O novo) em vez do texto estático dos outros gauges."""
    gauge_selecionado = gauge_selecionado or 'forca'
    if gauge_selecionado == 'big_players':
        df_ativo = estado['bases'].get(ativo or 'WIN')
        resumo = analisar_big_players_resumo(df_ativo)
        return _balao_big_players(resumo)
    return _balao_explicacao_gauge(gauge_selecionado)


@app.callback(
    Output('store-candle-atual', 'data'),
    Input('interval-live', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
    State('store-ativo', 'data'),
)
def atualizar_candle_atual(n, aba_ativa, ativo):
    """Callback rápido (1s): busca só o candle atual do MT5 para atualização em tempo real.

    Bug real 2026-08-15 (hard test — navegação "não fluida"): este e mais
    3 callbacks (`atualizar_dashboard`, `atualizar_hero_gauges_valores`,
    `atualizar_market_view_rastreador_valores`) disparavam via
    `interval-live` (1s) SEM NENHUMA checagem de painel visível — cada um
    fazia leitura/recálculo sobre os DataFrames WIN/WDO inteiros (+ 1
    chamada real ao MT5 aqui) A CADA SEGUNDO, PRA SEMPRE, mesmo com o
    usuário em Posição/Diário/Backtesting olhando pra outra tela — todo
    esse trabalho só alimenta conteúdo que vive dentro de `painel-
    quantlab` (`store-candle-atual` só é lido por `atualizar_dashboard`,
    confirmado via grep). Medido: qualquer troca de painel nativo
    (Quant Lab/Backtesting/Configurações) custava ~1.8-2.1s de forma
    uniforme, independente do tamanho do conteúdo de cada painel —
    sintoma clássico de contenção de GIL/thread num servidor de
    desenvolvimento single-process (`threaded=True`, não multi-worker)
    disputado por um fluxo constante de trabalho em segundo plano sem
    relação com o clique do usuário. Corrigido gateando pelo painel ativo
    (`store-aba-ativa` como Input, não State — dispara na hora ao entrar
    no Quant Lab, não espera até 1s do próximo tick) — só faz o trabalho
    de verdade quando `aba_ativa == 'lab'`, devolve `no_update` no resto
    do tempo. Comportamento observável dentro do Quant Lab é idêntico
    (mesmo tick de 1s enquanto visível); fora dele, o conteúdo
    simplesmente para de ser recalculado, exatamente como já acontece
    hoje pra qualquer outro painel escondido."""
    if aba_ativa != 'lab':
        return no_update
    with lock:
        bases = estado['bases']

    df = bases.get(ativo)
    if df is None or df.empty:
        return {}

    ultimo = df.iloc[-1]
    atr = float(ultimo.get('atr', 0) or 0)

    # Tenta buscar tick atual do MT5 (WIN/WDO) ou cotação ao vivo da
    # cTrader (XAUUSD/EURUSD) — bug real corrigido (Fase 4, 2026-08-11):
    # antes disso o `else` caía sempre no ticker do WDO pra QUALQUER ativo
    # que não fosse literalmente 'WIN', injetando preço de WDO na tela de
    # XAUUSD/EURUSD.
    preco_atual = float(ultimo['close'])
    if ativo in contas_ativos.ativos_motor():
        try:
            if MT5_OK:
                ticker = estado.get('contrato_win') if ativo == 'WIN' else estado.get('contrato_wdo')
                if ticker and ticker != '—':
                    tick = mt5.symbol_info_tick(ticker)
                    if tick:
                        preco_atual = tick.last or tick.bid or preco_atual
        except Exception:
            pass
    elif ativo in contas_ativos.ativos_por_corretora("cTrader"):
        with lock:
            cotacao = estado['ultimo_preco_ctrader'].get(ativo)
        if cotacao:
            # bid é o preço "recebível" ao vender — mais próximo do que o
            # candle fechado já mostra do que o ask; sem cotação ainda
            # (sync desligado ou conexão não subiu), fica no close do
            # último candle, igual sempre foi o fallback aqui.
            preco_atual = cotacao.get('bid') or cotacao.get('ask') or preco_atual

    # `or 0` não pega NaN (NaN é truthy em Python) — se o candle mais
    # recente ainda não tiver essa feature calculada, int(NaN) levantaria
    # ValueError a cada tick. Checagem explícita de NaN antes de converter.
    direcao_raw = ultimo.get('direcao_candle', 0)
    direcao = int(direcao_raw) if pd.notna(direcao_raw) else 0

    return {
        'preco': preco_atual,
        'tipo_candle': str(ultimo.get('tipo_candle', '—')),
        'direcao': direcao,
        'atr': atr,
        'datetime': str(ultimo.get('datetime', '')),
    }


# Atualização incremental em background a cada 30s (não bloqueia a UI)
@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('interval-slow', 'n_intervals'),
    prevent_initial_call=True,
)
def atualizar_incremental_background(n):
    """
    Dispara atualização incremental do MT5 a cada 30s em background.
    Usa thread separada para não bloquear a UI durante a busca de dados.
    """
    if not estado['atualizando']:
        threading.Thread(target=carregar_bases, daemon=True).start()
    return ''


def _sincronizar_posicoes_background():
    """Roda em thread separada (mesmo padrão de carregar_bases) — busca
    posições abertas E ordens pendentes no MT5, sincroniza com
    posicoes_abertas.parquet/ordens_pendentes.parquet (ambas consumidas pela
    aba "Posição" do Diário, não mais exibidas aqui), guardando o resultado
    de posições em estado['posicoes_abertas'] (em memória, mesmo padrão de
    estado['bases']). Falha do MT5 vira 'sem dado agora' (None), nunca
    propaga — mesmo espírito de atualizar_candle_atual/symbol_info_tick."""
    with lock:
        estado['sincronizando_posicoes'] = True
    try:
        try:
            df_pos = mt5_loader.buscar_posicoes_abertas() if MT5_OK else None
        except Exception:
            df_pos = None
        try:
            resultado = diario_trade.sincronizar_posicoes_abertas(df_pos)
        except Exception:
            # Bug real 2026-07-21: essa chamada não era protegida — uma
            # exceção aqui (ex: MT5 IPC falhando na detecção de fechamento,
            # ver diario_trade.sincronizar_posicoes_abertas) abortava a
            # função inteira ANTES de persistir df_pos, congelando
            # posicoes_abertas.parquet num snapshot velho (posição nova
            # some da tela, exposição residual calculada errada) sem
            # nenhum aviso. Loga em arquivo (nunca console) e segue —
            # o próximo ciclo de 3s tenta de novo.
            log_sync_posicoes.exception('Falha em sincronizar_posicoes_abertas')
            resultado = None
        if resultado is not None:
            with lock:
                estado['posicoes_abertas'] = resultado

        try:
            df_ordens = mt5_loader.buscar_ordens_pendentes() if MT5_OK else None
        except Exception:
            df_ordens = None
        diario_trade.sincronizar_ordens_pendentes(df_ordens)

        try:
            if MT5_OK:
                diario_trade.atualizar_qualidade_execucao_pendentes(limite=3)
        except Exception:
            # Mesma cautela do resto do ciclo: falha aqui (tick indisponível,
            # IPC instável) nunca pode derrubar o resto da sincronização.
            log_sync_posicoes.exception('Falha em atualizar_qualidade_execucao_pendentes')
    finally:
        with lock:
            estado['sincronizando_posicoes'] = False


# Sincronização de posições abertas numa cadência PRÓPRIA (nem o tick de 1s
# nem o de 30s) — precisa ser mais responsiva que o refresh de candle (o
# usuário quer ver o rascunho aparecer no Diário logo depois de abrir uma
# posição), mas escrever em disco a cada 1s repetiria o bug de performance
# já corrigido no gráfico de candles (nunca I/O pesado no tick rápido).
@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('interval-posicao-sync', 'n_intervals'),
    prevent_initial_call=True,
)
def sincronizar_posicoes(n):
    """Dispara a sincronização de posições abertas em background (thread
    separada, não bloqueia a UI), pulando se o ciclo anterior ainda não
    terminou."""
    if not estado['sincronizando_posicoes']:
        threading.Thread(target=_sincronizar_posicoes_background, daemon=True).start()
    return ''


def _sincronizar_ninjatrader_background() -> None:
    """Roda em thread separada por tick (mesmo padrão de
    `_sincronizar_posicoes_background`; o equivalente cTrader vive em
    `ctrader_sync_worker._sincronizar_ciclo`, processo separado desde
    2026-08-18).

    Gerenciamento de Contas e Carteiras (2026-08-14) — itera TODAS as
    contas NinjaTrader ativas (`contas_ativos.contas_ativas_por_
    corretora("NinjaTrader")`, hoje sempre 1: `ninjatrader_sim101`),
    chamando `_sincronizar_uma_conta_ninjatrader` pra cada uma — a
    estrutura de loop-sobre-N fica pronta pra quando existir uma 2ª
    conta (ex: "NinjaTrader Apex Real", quando a Apex aprovar), sem
    precisar mexer aqui de novo. Com 1 conta só, comportamento idêntico
    a antes."""
    with lock:
        estado['sincronizando_ninjatrader'] = True
    try:
        contas_nt = contas_ativos.contas_ativas_por_corretora("NinjaTrader")
        for _, linha_conta in contas_nt.iterrows():
            _sincronizar_uma_conta_ninjatrader(linha_conta)
    finally:
        with lock:
            estado['sincronizando_ninjatrader'] = False


def _sincronizar_uma_conta_ninjatrader(linha_conta) -> None:
    """Corpo do ciclo de sync pra UMA conta NinjaTrader — extraído de
    `_sincronizar_ninjatrader_background` (que hoje itera 1 conta só,
    mas a função em si não sabe/não precisa saber disso).

    A ATI é síncrona, sem push de evento (ver `ninjatrader_loader.py`) —
    cada ciclo RE-CONSULTA do zero a watchlist DESTA conta
    (`contas_ativos.ativos_da_conta(linha_conta['id'])` — união dos
    `ativos` de toda Carteira que aponta pra ela, substitui a antiga
    watchlist global única `cfg.ATIVOS_NINJATRADER`) via `posicao_
    aberta()` e resolve fechamento (parcial ou total) comparando
    `RealizedPnL(conta)`/`Orders(conta)` contra o que o ciclo ANTERIOR já
    sabia — agora indexado por `slug` da conta em `estado['ninjatrader_
    pedidos_conhecidos']`/`'ninjatrader_pnl_realizado_anterior']` (dicts,
    não mais escalares — cada conta tem seu próprio estado de
    correlação, nunca cruza dado entre contas) — mecanismo validado ao
    vivo nesta sessão contra um fechamento parcial real (bracket order,
    1 de 2 contratos cobertos por alvo).

    Mesma cautela do equivalente cTrader (BUG REAL
    2026-08-13, cTrader — posição travada em `aberta` porque o estado
    perecível usado pra detectar fechamento avançava mesmo quando a
    persistência falhava): só avança o estado desta conta depois de
    CONFIRMAR que `sincronizar_posicoes_ninjatrader` persistiu — e, além
    disso, só se o fechamento em si foi de fato resolvido (preço
    encontrado); um delta de `RealizedPnL` que não achou a ordem
    correspondente ainda NÃO avança a baseline, pra tentar de novo no
    próximo ciclo em vez de perder o dinheiro silenciosamente.

    LIMITAÇÃO CONHECIDA: correlacionar "qual instrumento fechou" a partir
    de um delta de `RealizedPnL(conta)` (a ATI não expõe o instrumento de
    uma ordem) só é seguro enquanto a watchlist DESTA conta tiver
    exatamente 1 entrada — com 2+ instrumentos simultâneos na MESMA
    conta a atribuição ficaria ambígua, por isso o bloco abaixo recusa
    resolver fechamento nesse caso (loga e segue, tenta de novo no
    próximo ciclo). Note que isso é por CONTA agora, não mais global —
    2 contas com 1 instrumento cada continuam seguras, mesmo que a soma
    dê 2+ instrumentos no total.

    BUG REAL 2026-08-14 (posição MNQ real travada em `aberta` pra sempre,
    mesma classe do bug do cTrader acima mas causa raiz DIFERENTE): a
    ordem de saída pode ficar `Filled` na ATI ANTES de `RealizedPnL(conta)`
    assentar o novo valor (lag de liquidação real observado ao vivo) — no
    ciclo em que isso acontece, `delta_pnl` ainda é 0 e a correlação nem
    roda, mas o código antigo marcava a ordem como "conhecida" de
    qualquer forma. No ciclo seguinte, quando o PnL finalmente atualiza,
    a ordem de fechamento já não é mais "nova" — a correlação nunca mais
    encontra preço nenhum, perdendo o fechamento pra sempre e de forma
    silenciosa (sem erro no log). Corrigido: só "esquece"
    `pedidos_novos_ids` quando de fato tentamos correlacionar
    (`tentou_resolver_fechamento`) ou na 1ª rodada do processo
    (`primeira_rodada`, sem baseline de PnL ainda) — nos demais ciclos com
    delta zero, deixa tudo pendente pro próximo ciclo. Posição real
    travada (ticket sintético 1786675507, MNQ 09-26, long 30173.75→
    30161.25, -US$25.00) recuperada manualmente chamando
    `sincronizar_posicoes_ninjatrader` direto com o preço/PnL reais da
    corretora, mesmo padrão já usado na recuperação do incidente cTrader."""
    conta = linha_conta['identificador_login']
    conta_slug = linha_conta['slug']
    watchlist = contas_ativos.ativos_da_conta(int(linha_conta['id']))
    if not watchlist:
        # Conta ativa sem nenhuma Carteira/ativo cadastrado — nada a
        # consultar ainda (ex: conta recém-criada pela UI, antes do
        # Jesué montar a Carteira dela). Não é erro, só não há o que fazer.
        return

    try:
        posicoes_atuais = {}
        # `estado_posicao` distingue "confirmado sem posição" de "não
        # consegui ler" — distinção que `posicao_aberta` NÃO fazia e que é
        # a base da rede de segurança contra posição órfã (2026-08-24, 4º
        # incidente; ver docstring de `sincronizar_posicoes_ninjatrader`).
        estados_por_ativo = {}
        for ativo in watchlist:
            est, pos = ninjatrader_loader.estado_posicao(ativo, conta)
            estados_por_ativo[ativo] = est
            if pos is not None:
                posicoes_atuais[ativo] = pos
        saldo = ninjatrader_loader.saldo_conta(conta)
        pnl_atual = ninjatrader_loader.pnl_realizado(conta)
        pedidos = ninjatrader_loader.pedidos_conta(conta)
    except Exception:
        log_sync_posicoes.exception(f'Falha ao ler dados da ATI NinjaTrader (conta {conta_slug})')
        return

    # Só tratamos "achatado" como VERDADE com conectividade comprovada por
    # outra via: `MarketPosition` devolve 0 sem erro também pra instrumento/
    # conta inexistente (verificado ao vivo 2026-08-24), então 0 sozinho não
    # prova que a consulta foi válida. `saldo is not None` prova que a ATI
    # respondeu de verdade nesta rodada.
    conectividade_ok = saldo is not None
    flat_confirmado = {
        ativo for ativo, est in estados_por_ativo.items()
        if conectividade_ok and est == ninjatrader_loader.ESTADO_POSICAO_ACHATADA
    }

    # Detecção automática de conta real/simulador (Gerenciamento de
    # Contas, 2026-08-14) — heurística de nome (ver docstring de
    # `tipo_conta_por_nome`), por isso `forcar_tipo_conta=False`: só
    # define o tipo na criação da linha, nunca sobrescreve uma correção
    # manual futura do Jesué pela UI. `desativar_irmas=False` (bug real
    # corrigido 2026-08-20, ver docstring de `resolver_ou_registrar_
    # conta_ativa`): diferente de MT5/cTrader, a ATI do NinjaTrader
    # consulta N contas simultâneas na MESMA conexão (ex: Sim101 de
    # treino + conta de mesa proprietária coexistindo) — deixar o
    # default `desativar_irmas=True` fazia cada conta do loop desativar
    # a outra a cada ciclo.
    try:
        contas_ativos.resolver_ou_registrar_conta_ativa(
            corretora="NinjaTrader",
            identificador_login=conta,
            tipo_conta_detectado=ninjatrader_loader.tipo_conta_por_nome(conta),
            tipo_execucao=contas_ativos.TIPO_EXECUCAO_NETTING,
            nome_exibicao_sugerido=f"NinjaTrader {conta}",
            forcar_tipo_conta=False,
            desativar_irmas=False,
        )
    except Exception:
        log_sync_posicoes.exception(f'Falha ao detectar tipo de conta NinjaTrader (conta {conta_slug})')

    with lock:
        pedidos_conhecidos = set(estado['ninjatrader_pedidos_conhecidos'].get(conta_slug, set()))
        pnl_anterior = estado['ninjatrader_pnl_realizado_anterior'].get(conta_slug)

    primeira_rodada = pnl_anterior is None
    pedidos_novos_ids = (set(pedidos) - pedidos_conhecidos) if pedidos is not None else set()

    delta_pnl = 0.0
    if pnl_anterior is not None and pnl_atual is not None:
        delta_pnl = pnl_atual - pnl_anterior

    fechamentos_novos = []
    pnl_nao_resolvido = abs(delta_pnl) > 1e-9
    # `tentou_resolver_fechamento` marca se ESTE ciclo de fato rodou a
    # correlação abaixo (delta != 0 no início do ciclo) — usado só pra
    # decidir se é seguro "esquecer" `pedidos_novos_ids` mais abaixo.
    tentou_resolver_fechamento = pnl_nao_resolvido
    if pnl_nao_resolvido and len(watchlist) == 1:
        preco_saida = None
        # BUG REAL corrigido 2026-08-24: iterava `pedidos_novos_ids` (um
        # SET, ordem arbitrária) e parava no PRIMEIRO `Filled`. A ordem de
        # ENTRADA também é `Filled` e permanece "nova" de propósito (fix de
        # 2026-08-14), então o preço de ENTRADA podia ser gravado como
        # preço de SAÍDA — silenciosamente, com o trade fechando por um
        # resultado errado. O fill que fecha é sempre o MAIS RECENTE: ids
        # da ATI são sequenciais crescentes (verificado contra 2 trades
        # reais consecutivos da conta Tradeify).
        def _chave_ordem(oid):
            try:
                return (1, int(oid))
            except (TypeError, ValueError):
                return (0, oid)

        for oid in sorted(pedidos_novos_ids, key=_chave_ordem, reverse=True):
            detalhe = ninjatrader_loader.detalhe_pedido(oid)
            if detalhe and detalhe['status'] == 'Filled' and detalhe['preenchido'] > 0:
                preco_saida = detalhe['preco_medio']
                break
        if preco_saida is not None:
            fechamentos_novos.append({
                'ativo': watchlist[0],
                'preco_saida': preco_saida,
                'pnl_usd': delta_pnl,
                'datetime_execucao': datetime.now(),
            })
            pnl_nao_resolvido = False

    # Preço de saída de emergência pra rede de segurança — resolvido do
    # último preenchimento REAL da conta na ATI, sem depender de nenhum
    # estado perecível em memória (é justamente a perda desse estado que
    # deixava a posição órfã). Só é consultado quando há ativo confirmado
    # achatado, pra não gastar chamadas .NET à toa no caminho feliz.
    fallback_saida = {}
    if flat_confirmado:
        try:
            ultimo = ninjatrader_loader.ultimo_fill(conta)
            if ultimo is not None:
                for ativo in flat_confirmado:
                    fallback_saida[ativo] = ultimo
        except Exception:
            log_sync_posicoes.exception(f'Falha ao resolver último fill da ATI (conta {conta_slug})')

    try:
        resultado = diario_trade.sincronizar_posicoes_ninjatrader(
            conta, posicoes_atuais, fechamentos_novos,
            flat_confirmado=flat_confirmado, fallback_saida=fallback_saida,
        )
    except Exception:
        log_sync_posicoes.exception(f'Falha em sincronizar_posicoes_ninjatrader (conta {conta_slug})')
        resultado = None

    if resultado is not None and not pnl_nao_resolvido:
        with lock:
            # BUG REAL 2026-08-14 (fechamento real de MNQ, posição ficou
            # travada em "aberta" pra sempre): a ATI pode preencher a
            # ordem de saída ANTES de `RealizedPnL(conta)` assentar o
            # valor (lag de liquidação observado ao vivo) — nesse ciclo
            # `delta_pnl` ainda é 0, `pnl_nao_resolvido` já nasce False
            # e a correlação nem roda (`tentou_resolver_fechamento=
            # False`). Marcar `pedidos_novos_ids` como "conhecidos" aqui
            # de qualquer forma (código antigo) perde pra sempre a
            # ordem de fechamento assim que ela aparece — no próximo
            # ciclo, quando o delta finalmente aparece, ela já não é
            # mais "nova" e a correlação nunca encontra preço nenhum
            # (fica tentando pra sempre, sem nunca conseguir). Só
            # "esquece" pedidos quando de fato tentamos correlacionar
            # (`tentou_resolver_fechamento`) ou na 1ª rodada do processo
            # (`primeira_rodada` — sem baseline de PnL ainda, nada antes
            # de agora deveria contar como "novo" de qualquer forma) —
            # nos outros ciclos deixa tudo pendente, tentando de novo
            # até o delta de PnL realmente aparecer.
            if pedidos is not None and (primeira_rodada or tentou_resolver_fechamento):
                estado['ninjatrader_pedidos_conhecidos'][conta_slug] = pedidos_conhecidos | pedidos_novos_ids
            if pnl_atual is not None:
                estado['ninjatrader_pnl_realizado_anterior'][conta_slug] = pnl_atual

    try:
        # Status POR CONTA (Fase 7, 2026-08-14) — `linha_conta['id']` já
        # está em escopo (é a própria conta sendo sincronizada neste
        # ciclo), mais preciso que resolver por corretora de novo.
        persistencia.salvar_status_conexao_conta(int(linha_conta['id']), {
            'conectado': saldo is not None,
            'login': conta,
            'servidor': 'NinjaTrader (ATI local)',
            'saldo': saldo,
            'patrimonio': None, 'margem_livre': None,
            'moeda': 'US$',
            'atualizado_em': datetime.now(),
        })
    except Exception:
        log_sync_posicoes.exception(f'Falha ao salvar status de conexão NinjaTrader (conta {conta_slug})')


@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('interval-ninjatrader-sync', 'n_intervals'),
    prevent_initial_call=True,
)
def sincronizar_ninjatrader(n):
    """Dupla trava com a flag (mesmo padrão de `sincronizar_ctrader`) —
    só dispara o ciclo (que agora inclui uma chamada .NET via pythonnet,
    ver `ninjatrader_loader.conectar`) quando `ninjatrader_sync_ativo()`
    está ligado."""
    if NINJATRADER_OK and config_operacional.ninjatrader_sync_ativo() and not estado['sincronizando_ninjatrader']:
        threading.Thread(target=_sincronizar_ninjatrader_background, daemon=True).start()
    return ''


def _reconciliar_background():
    """Roda em thread separada (mesmo padrão de _sincronizar_posicoes_
    background) — ver dashboard_98.py::_reconciliar_background pro mesmo
    raciocínio completo."""
    with lock:
        estado['reconciliando'] = True
    try:
        diario_trade.reconciliar_com_mt5(dias_atras=30)
    except Exception:
        pass
    finally:
        with lock:
            estado['reconciliando'] = False


@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('interval-reconciliacao', 'n_intervals'),
    prevent_initial_call=True,
)
def reconciliar_background(n):
    if not estado['reconciliando']:
        threading.Thread(target=_reconciliar_background, daemon=True).start()
    return ''


# =============================================================================
# Sync ao vivo cTrader — processo filho dedicado (Troca de conta Real/Demo
# via UI, 2026-08-18, migrado do Estágio D original de 2026-08-11)
# =============================================================================
# A conexão persistente Open API (antes uma thread AQUI DENTRO,
# `_iniciar_ctrader_sync_persistente` + `_ao_receber_*`) virou um PROCESSO
# separado (`ctrader_sync_worker.py`) — motivo: o reactor Twisted só roda 1x
# por processo inteiro (`ReactorNotRestartable`), então trocar de conta ao
# vivo (Real/Demo) sem reiniciar `dashboard.py` inteiro exige matar+relançar
# a conexão num processo NOVO. Este bloco agora só tem 2 responsabilidades:
# (1) supervisor que garante o worker rodando (relança sozinho sempre que
# ele se auto-encerra por troca de conta); (2) poll leve do relay de
# cotação ao vivo que o worker escreve (bid/ask pro Quant Lab), já que a
# conexão que RECEBE a cotação não vive mais neste processo.

def _supervisionar_ctrader_worker() -> None:
    """Thread de SERVIDOR (nunca um `dcc.Interval`/callback do Dash de
    propósito — achado real ao implementar isto: um `dcc.Interval` só
    dispara enquanto existe uma ABA DE NAVEGADOR aberta renderizando o
    layout; com `dashboard.py` rodando headless sem ninguém olhando, o
    supervisor NUNCA chamaria `garantir_processo_filho` e o worker jamais
    subiria sozinho — bug pego antes de ir pra produção, corrigido pra
    este loop). Roda pra sempre, mesmo padrão de `iniciar_monitor_
    processo_pai` (thread daemon, sleep, sem depender de nenhum client
    conectado)."""
    while True:
        if CTRADER_OK:
            gp.garantir_processo_filho(CTRADER_SYNC_WORKER_PORTA, 'ctrader_sync_worker.py', str(Path(__file__).parent))
        time.sleep(15.0)


if CTRADER_OK:
    threading.Thread(target=_supervisionar_ctrader_worker, daemon=True).start()


# BUG REAL 2026-08-21 (2 incidentes reais, posição MNQ 09-26/Tradeify
# travada "aberta" no SQ mesmo já fechada de verdade na corretora) —
# MESMA classe do bug já corrigido acima pro supervisor do
# `ctrader_sync_worker.py`: `carregar_bases` (via `interval-slow`),
# `_sincronizar_posicoes_background` (MT5, via `interval-posicao-sync`)
# e `_sincronizar_ninjatrader_background` (via `interval-ninjatrader-
# sync`) SÓ disparavam através de `dcc.Interval` — que só roda enquanto
# existe uma ABA DE NAVEGADOR ABERTA em :8050. `dashboard.py` roda
# headless por padrão (`iniciar_headless.pyw`/"Iniciar Super Quant.vbs")
# — qualquer trecho de tempo sem ninguém olhando o dashboard fazia TODO
# sync (MT5 e NinjaTrader, não só NinjaTrader) ficar mudo em silêncio,
# sem log de erro nenhum (não é uma falha, é a ausência total do
# disparo). Confirmado ao vivo no 2º incidente: zero conexão TCP
# estabelecida na porta 8050 no momento em que a posição ficou presa.
# Corrigido com o MESMO padrão da linha acima (thread de servidor,
# nunca `dcc.Interval`) — os `dcc.Interval`/callbacks antigos
# PERMANECEM no código (não são removidos): continuam dando um empurrão
# extra quase-instantâneo quando alguém está de fato olhando a tela,
# sem risco de dupla-execução (cada função já tem sua própria trava
# `estado['atualizando']`/`'sincronizando_posicoes'`/
# `'sincronizando_ninjatrader']`, então threads concorrentes viram
# no-op automático).
def _supervisionar_syncs_headless() -> None:
    """Loop de servidor único cobrindo os 3 syncs que antes dependiam só
    de `dcc.Interval` — ver nota acima. Cada disparo respeita a MESMA
    trava de concorrência que o `dcc.Interval` original já respeitava,
    só troca QUEM aciona (thread própria, não o navegador de alguém)."""
    ciclo = 0
    while True:
        try:
            if not estado['sincronizando_posicoes']:
                threading.Thread(target=_sincronizar_posicoes_background, daemon=True).start()
        except Exception:
            log_sync_posicoes.exception('Falha no supervisor headless (posições MT5)')
        try:
            if NINJATRADER_OK and config_operacional.ninjatrader_sync_ativo() and not estado['sincronizando_ninjatrader']:
                threading.Thread(target=_sincronizar_ninjatrader_background, daemon=True).start()
        except Exception:
            log_sync_posicoes.exception('Falha no supervisor headless (NinjaTrader)')
        # `carregar_bases` é o único dos 3 pensado pra cadência de 30s
        # (mesma de `interval-slow`) — os outros 2 replicam os 3s de
        # `interval-posicao-sync`/`interval-ninjatrader-sync`. Só dispara
        # a cada 10 voltas deste loop de 3s em vez de um segundo loop
        # próprio — 1 thread a menos pra gerenciar, custo desprezível.
        if ciclo % 10 == 0:
            try:
                if not estado['atualizando']:
                    threading.Thread(target=carregar_bases, daemon=True).start()
            except Exception:
                log_sync_posicoes.exception('Falha no supervisor headless (carregar_bases)')
        ciclo += 1
        time.sleep(3.0)


threading.Thread(target=_supervisionar_syncs_headless, daemon=True).start()


@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('interval-ctrader-sync', 'n_intervals'),
    prevent_initial_call=True,
)
def sincronizar_ctrader(n):
    """Generalizado (2026-08-18) — não sincroniza mais nada aqui (o worker
    faz isso sozinho, escrevendo direto nos parquets), só lê o relay de
    cotação ao vivo (`ctrader_openapi_loader.carregar_cotacao_live()`,
    JSON pequeno escrito pelo worker a cada ~3s) e mescla em
    `estado['ultimo_preco_ctrader']` — MESMO dict que `atualizar_
    candle_atual`/`atualizar_dashboard` já liam antes (zero mudança nesses
    consumidores, só troca de QUEM povoa o dict)."""
    if not CTRADER_OK:
        return ''
    precos = ctrader_openapi_loader.carregar_cotacao_live()
    if precos:
        with lock:
            for ativo, dados in precos.items():
                estado['ultimo_preco_ctrader'][ativo] = {
                    'bid': dados.get('bid'), 'ask': dados.get('ask'),
                    'atualizado_em': dados.get('atualizado_em'),
                }
    return ''


@app.callback(
    Output('store-candles-grafico', 'data'),
    Input('interval-slow', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_candles_grafico_completo(n_slow, ativo, aba_ativa):
    """Histórico completo (300 candles) pro Lightweight Charts — só troca de
    ativo ou o tick de 30s disparam isso, nunca o de 1s (ver comentário
    junto de `store-candle-grafico-live`/`atualizar_dashboard` pro porquê:
    recalcular e reserializar 300 candles a cada segundo, mais o cliente
    reconstruindo o gráfico inteiro via `setData()` a cada tick, seria caro
    de propósito nenhum).

    Gate por `aba_ativa` (2026-08-19) — o gráfico só existe no Quant Lab;
    sem isso, `candles_para_grafico` (300 candles) rodava a cada 30s pra
    sempre em qualquer painel (mesma auditoria que gerou os outros gates
    de `interval-slow` abaixo)."""
    if aba_ativa != 'lab':
        return no_update
    with lock:
        bases = estado['bases']
    df_ativo = bases.get(ativo)
    return candles_para_grafico(df_ativo) if df_ativo is not None else []


# -----------------------------------------------------------------------------
# TRAÇADOS — aba "Traçados" (ver tracados.py). `mover` só persiste + deixa
# o recompute de Estudos reagir (Input compartilhado abaixo) — o cliente já
# moveu a linha sozinho antes mesmo do round-trip terminar (ver
# assets/lwchart.js), então não precisa disparar store-tracados-servidor de
# novo. `criar` é diferente: o clique não desenha nada no cliente sozinho
# (só existe depois que o servidor persiste), então esse Output extra é o
# que faz a linha aparecer imediatamente em vez de só no próximo tick de
# 30s (bug relatado 2026-07-13) — round-trip local, na prática instantâneo.
# -----------------------------------------------------------------------------

@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Output('store-tracados-servidor', 'data', allow_duplicate=True),
    Input('store-tracado-criar', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def criar_tracado_callback(payload, ativo):
    if not payload or not ativo:
        return no_update, no_update
    ativo_real = ativo
    tracados.criar_tracado(ativo_real, 'horizontal', payload['preco'])
    return '', tracados.listar_tracados(ativo_real).to_dict('records')


@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Output('store-tracados-servidor', 'data', allow_duplicate=True),
    Output('tracado-criar-preco', 'value'),
    Output('tracado-criar-preco-status', 'children'),
    Input('btn-tracado-criar-preco', 'n_clicks'),
    State('tracado-criar-preco', 'value'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def criar_tracado_por_preco_callback(_n_clicks, preco, ativo):
    """Cria um traçado horizontal digitando o preço direto — sem precisar
    clicar no gráfico (Modo Aprendizagem.txt, 2026-07-20). Mesmo CRUD de
    `criar_tracado_callback` (clique no gráfico), só a origem do preço
    muda. `dcc.Input(type='number')` já entrega float/None do navegador,
    mas aceita string com vírgula decimal por segurança (mesmo tratamento
    de `salvar_edicao_tracado`, pt-BR)."""
    if not ativo:
        return no_update, no_update, no_update, no_update
    if preco is None or (isinstance(preco, str) and not preco.strip()):
        return no_update, no_update, no_update, _texto_com_icone('tabler:alert-triangle', 'Informe um preço.')
    try:
        preco_float = float(str(preco).replace(',', '.'))
    except ValueError:
        return no_update, no_update, no_update, _texto_com_icone('tabler:alert-triangle', 'Preço inválido.')
    tracados.criar_tracado(ativo, 'horizontal', preco_float)
    return ('', tracados.listar_tracados(ativo).to_dict('records'), None,
            _texto_com_icone('tabler:check', f'Linha criada em {preco_float:,.0f}.'))


@app.callback(
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-tracado-mover', 'data'),
    prevent_initial_call=True,
)
def mover_tracado_callback(payload):
    if not payload:
        return no_update
    tracados.atualizar_preco_tracado(payload['id_tracado'], payload['preco'])
    return ''


@app.callback(
    Output('store-tracados-servidor', 'data'),
    Input('interval-slow', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def carregar_tracados_servidor(n_slow, ativo, aba_ativa):
    """Carga autoritativa da lista de traçados — dispara na mesma cadência
    de `atualizar_candles_grafico_completo` (30s/troca de ativo), nunca no
    tick de 1s. Alimenta tanto o redesenho do gráfico (clientside_callback
    abaixo) quanto o recompute de Estudos.

    Gate por `aba_ativa` — mesmo motivo/auditoria de
    `atualizar_candles_grafico_completo` (2026-08-19). Não afeta
    `criar_tracado_callback`/`apagar_tracado_callback` (callbacks
    separados, sempre ativos, cada um escreve em `store-tracados-servidor`
    via `allow_duplicate=True`)."""
    if aba_ativa != 'lab':
        return no_update
    ativo_real = ativo or 'WIN'
    return tracados.listar_tracados(ativo_real).to_dict('records')


@app.callback(
    Output('store-tracados-servidor', 'data', allow_duplicate=True),
    Input({'type': 'del-tracado', 'index': ALL}, 'n_clicks'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def apagar_tracado_callback(n_clicks_lista, ativo):
    """Mesmo padrão de `clicar_dia_calendario` (diario_app_classico.py) —
    pattern-matching, guarda contra o disparo fantasma de quando os N
    botões são recriados (n_clicks de todos em 0 nesse caso, `any()` falso)."""
    ctx = callback_context
    if not ctx.triggered or not any(n_clicks_lista or []):
        return no_update
    prop_id = ctx.triggered[0]['prop_id'].rsplit('.', 1)[0]
    componente_id = json.loads(prop_id)
    tracados.remover_tracado(componente_id['index'])
    ativo_real = ativo or 'WIN'
    return tracados.listar_tracados(ativo_real).to_dict('records')


@app.callback(
    Output('store-timeline-expandida', 'data'),
    Input({'type': 'timeline-toggle', 'index': ALL}, 'n_clicks'),
    State('store-timeline-expandida', 'data'),
    prevent_initial_call=True,
)
def alternar_timeline_expandida(n_clicks_lista, expandidos):
    """Botão "Ver histórico de toques" — Price Action E Estudos dos
    Traçados usam o mesmo tipo de id (`timeline-toggle`), chave estável
    por card. Mesmo padrão/guarda de `apagar_tracado_callback`."""
    ctx = callback_context
    if not ctx.triggered or not any(n_clicks_lista or []):
        return no_update
    prop_id = ctx.triggered[0]['prop_id'].rsplit('.', 1)[0]
    chave = json.loads(prop_id)['index']
    expandidos = dict(expandidos or {})
    expandidos[chave] = not expandidos.get(chave, False)
    return expandidos


@app.callback(
    Output('estudos-conteudo', 'children'),
    Input('interval-slow', 'n_intervals'),
    Input('store-tracado-criar', 'data'),
    Input('store-tracado-mover', 'data'),
    Input('store-tracados-servidor', 'data'),
    Input('store-timeline-expandida', 'data'),
    Input('store-aba-ativa', 'data'),
    State('store-ativo', 'data'),
)
def atualizar_estudos(n_slow, _criar, _mover, _servidor, expandidos, aba_ativa, ativo):
    """Recomputa a leitura quantitativa de cada traçado — nunca no tick de
    1s (os toques podem mudar passivamente conforme novos candles se
    formam, daí o Input em interval-slow também, não só nas ações do
    usuário). `store-timeline-expandida` também é Input aqui (diferente do
    tick de 1s da Price Action, que usa State) — Estudos só re-renderiza a
    cada 30s/ação; sem isso, o clique de expandir demoraria até 30s pra
    aparecer.

    Gate por `aba_ativa` (2026-08-19) — `analisar_tracados` é o mais
    pesado dos callbacks de `interval-slow` (o próprio comentário do
    Interval já dizia "reconstrói features completas e blocos pesados");
    sem o gate, rodava a cada 30s pra sempre em qualquer painel, mesmo o
    conteúdo só existindo no Quant Lab."""
    if aba_ativa != 'lab':
        return no_update
    ativo_real = ativo or 'WIN'
    with lock:
        bases = estado['bases']
    df_ativo = bases.get(ativo_real)
    if df_ativo is None:
        return no_update
    tracs = tracados.listar_tracados(ativo_real)
    analises = analisar_tracados(df_ativo, tracs)
    return construir_estudos_tracados(analises, expandidos or {})


# -----------------------------------------------------------------------------
# POPUP DE EDIÇÃO DO TRAÇADO — duplo clique na linha (ver
# assets/lwchart.js::wireFerramentaDesenho, store-tracado-editar). Mesmo
# padrão de store+overlay+callback de `diario-trade-detalhe-id` em
# diario_app_classico.py.
# -----------------------------------------------------------------------------

@app.callback(
    Output('tracado-overlay-editar', 'children'),
    Input('store-tracado-editar', 'data'),
    State('store-ativo', 'data'),
)
def renderizar_modal_editar_tracado(id_tracado, ativo):
    if not id_tracado:
        return None
    return _modal_editar_tracado(id_tracado, ativo)


@app.callback(
    Output('store-tracado-editar', 'data', allow_duplicate=True),
    Input('btn-tracado-editar-cancelar', 'n_clicks'),
    Input('tracado-editar-backdrop', 'n_clicks'),
    prevent_initial_call=True,
)
def fechar_modal_editar_tracado(n1, n2):
    return None


@app.callback(
    Output('tracado-editar-cor', 'data'),
    Input({'type': 'tracado-cor-swatch', 'cor': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def selecionar_cor_tracado(n_clicks_lista):
    ctx = callback_context
    if not ctx.triggered or not any(n_clicks_lista or []):
        return no_update
    componente_id = json.loads(ctx.triggered[0]['prop_id'].rsplit('.', 1)[0])
    return componente_id['cor']


@app.callback(
    Output('tracado-editar-cor-swatches', 'children'),
    Input('tracado-editar-cor', 'data'),
)
def destacar_cor_selecionada_tracado(cor_atual):
    return _swatches_cor_tracado(cor_atual)


@app.callback(
    Output('store-tracado-editar', 'data', allow_duplicate=True),
    Output('store-tracados-servidor', 'data', allow_duplicate=True),
    Input('btn-tracado-editar-salvar', 'n_clicks'),
    State('store-tracado-editar', 'data'),
    State('tracado-editar-preco', 'value'),
    State('tracado-editar-cor', 'data'),
    State('tracado-editar-espessura', 'value'),
    State('tracado-editar-estilo', 'value'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def salvar_edicao_tracado(n_clicks, id_tracado, preco, cor, espessura, estilo, ativo):
    # FASE 4.6 — as duas recusas abaixo eram `no_update` MUDO. O comentário
    # seguinte já registrava que o Jesué relatou "não salva" em 2026-07-14;
    # aquela correção impediu o crash, mas deixou o botão sem resposta, que
    # é a mesma experiência. Agora recusa é visível.
    if not id_tracado or preco is None or preco == '':
        ui.notificar('Informe o preço da linha antes de salvar.', 'atencao')
        return no_update, no_update
    # str(preco).replace(',', '.') — campo numérico nativo, em máquina com
    # configuração regional pt-BR, pode devolver o valor com vírgula
    # decimal em vez de ponto (bug relatado 2026-07-14: 'não salva' era
    # esse ValueError silencioso derrubando o callback inteiro, sem
    # feedback nenhum pro usuário). try/except em vez de deixar estourar —
    # um valor ilegível não deve travar o popup aberto pra sempre.
    try:
        preco_float = float(str(preco).replace(',', '.'))
        espessura_int = int(espessura)
    except (TypeError, ValueError):
        ui.notificar(f'Não entendi o preço "{preco}". Use apenas números.', 'atencao')
        return no_update, no_update
    tracados.atualizar_tracado(id_tracado, preco_float, cor, espessura_int, estilo)
    ativo_real = ativo or 'WIN'
    ui.notificar('Traçado atualizado.', 'positivo')
    return None, tracados.listar_tracados(ativo_real).to_dict('records')


@app.callback(
    Output('store-tracado-editar', 'data', allow_duplicate=True),
    Output('store-tracados-servidor', 'data', allow_duplicate=True),
    Input('btn-tracado-editar-excluir', 'n_clicks'),
    State('store-tracado-editar', 'data'),
    State('store-ativo', 'data'),
    prevent_initial_call=True,
)
def excluir_tracado_do_modal(n_clicks, id_tracado, ativo):
    if not id_tracado:
        return no_update, no_update
    tracados.remover_tracado(id_tracado)
    ativo_real = ativo or 'WIN'
    # Exclusão é hard delete sem desfazer — mesmo raciocínio do toast em
    # `confirmar_exclusao` no Diário (Fase 4.1).
    ui.notificar('Traçado excluído.', 'atencao')
    return None, tracados.listar_tracados(ativo_real).to_dict('records')


# Redesenho AUTORITATIVO dos traçados a partir do servidor (carga inicial +
# depois de apagar) — ver desenharTracados em assets/lwchart.js e o
# comentário nos stores acima pro porquê de criar/mover NUNCA disparar isso.
app.clientside_callback(
    """
    function(lista) {
        var c = window.SQ_CHART;
        if (c && c.desenharTracados) c.desenharTracados(lista || []);
        return '';
    }
    """,
    Output('scroll-dummy', 'children', allow_duplicate=True),
    Input('store-tracados-servidor', 'data'),
    prevent_initial_call=True,
)


@app.callback(
    Output('store-mme21-serie', 'data'),
    Input('interval-slow', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_mme21_serie_completo(n_slow, ativo, aba_ativa):
    """Histórico completo da MME21 (300 pontos) — mesma cadência rara de
    `atualizar_candles_grafico_completo` (30s/troca de ativo), mesmo motivo
    (setData() reconstrói a linha inteira, caro demais pra rodar a 1s).
    Tag de `ativo` no payload — mesmo motivo do `store-niveis-sr` (ver
    comentário lá): descarta respostas atrasadas de um ativo já trocado.

    Gate por `aba_ativa` — mesmo motivo/auditoria de
    `atualizar_candles_grafico_completo` (2026-08-19)."""
    if aba_ativa != 'lab':
        return no_update
    with lock:
        bases = estado['bases']
    df_ativo = bases.get(ativo)
    serie = mme21_para_grafico(df_ativo) if df_ativo is not None else []
    return {'ativo': ativo, 'serie': serie}


@app.callback(
    Output('store-alinhamento-medias-serie', 'data'),
    Input('interval-slow', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_alinhamento_medias_serie_completo(n_slow, ativo, aba_ativa):
    """Histórico completo das 5 médias do Alinhamento de Médias (300
    pontos) pro gráfico dedicado (`lw-chart-alinhamento`) — mesma cadência
    rara de `atualizar_mme21_serie_completo`/
    `atualizar_candles_grafico_completo` (30s/troca de ativo). Tag de
    `ativo` no payload — mesmo motivo, descarta respostas atrasadas de um
    ativo já trocado.

    Gate por `aba_ativa` — mesmo motivo/auditoria de
    `atualizar_candles_grafico_completo` (2026-08-19)."""
    if aba_ativa != 'lab':
        return no_update
    with lock:
        bases = estado['bases']
    df_ativo = bases.get(ativo)
    medias = alinhamento_medias_para_grafico(df_ativo) if df_ativo is not None else {}
    return {'ativo': ativo, 'medias': medias}


@app.callback(
    Output('hero-conteudo', 'children'),
    Output('price-action-conteudo', 'children'),
    Output('status-conexao', 'children'),
    Output('status-contrato', 'children'),
    Output('status-atualizacao', 'children'),
    Output('status-calendario', 'children'),
    Output('status-calendario', 'style'),
    Output('store-candle-grafico-live', 'data'),
    Output('store-niveis-sr', 'data'),
    Output('store-mme21-live', 'data'),
    Input('interval-live', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-candle-atual', 'data'),
    Input('store-aba-ativa', 'data'),
    State('store-timeline-expandida', 'data'),
)
def atualizar_dashboard(n_intervals, ativo, candle_atual, aba_ativa, timeline_expandida):
    """
    Callback principal — dispara a cada 1s via interval-live.
    A leitura das métricas é leve (só lê o DataFrame já em memória).
    A reconstrução de HTML completa ocorre a cada tick, mas é rápida
    porque não há chamada de rede ou cálculo pesado aqui.

    Gateado por `aba_ativa == 'lab'` (bug real 2026-08-15, ver docstring
    de `atualizar_candle_atual` pra causa raiz completa) — todos os 10
    Outputs daqui só alimentam conteúdo dentro de `painel-quantlab`.
    """
    if aba_ativa != 'lab':
        return (no_update,) * 10
    with lock:
        bases       = estado['bases']
        atualizando = estado['atualizando']
        ultima      = estado['ultima_atualizacao']
        erro        = estado['erro']
        c_win       = estado['contrato_win']
        c_wdo       = estado['contrato_wdo']
        cotacoes_correlacionadas = estado['cotacoes_correlacionadas']
        fechamentos_di = estado['fechamentos_di']

    df_win   = bases.get('WIN')
    df_wdo   = bases.get('WDO')
    # Fase 4 (2026-08-11) — genérico por ativo (`bases.get(ativo)`), não
    # mais binário WIN/WDO; bug real corrigido: pra XAUUSD/EURUSD isso
    # servia silenciosamente o dataframe do WDO como se fosse o ativo
    # selecionado.
    df_ativo = bases.get(ativo)

    m_win = extrair_metricas(df_win) if df_win is not None else {}
    m_wdo = extrair_metricas(df_wdo) if df_wdo is not None else {}
    m     = m_win if ativo == 'WIN' else m_wdo
    indice_mg = indice_medo_ganancia.calcular_indice_medo_ganancia(df_win, df_wdo)
    correlacao = correlacao_ativos.calcular_correlacao_di(df_win, df_wdo, fechamentos_di)

    # Injeta preço em tempo real do store rápido (atualizado a 1s)
    if candle_atual and candle_atual.get('preco'):
        m['preco'] = candle_atual['preco']
        m['tipo_candle'] = candle_atual.get('tipo_candle', m.get('tipo_candle', '—'))

    # Status
    agora_dt = datetime.now()
    agora = agora_dt.strftime('%H:%M:%S')
    if atualizando:
        status = '● Atualizando...'
    elif erro:
        status = _texto_com_icone('tabler:alert-triangle', erro)
    elif df_ativo is None:
        status = _texto_com_icone('tabler:alert-triangle', 'Base não encontrada')
    else:
        status = f'● {len(df_ativo):,} candles'

    if ativo in contas_ativos.ativos_por_corretora("cTrader"):
        # Fase 4 (2026-08-11) — status próprio pra cTrader, nunca o rótulo
        # de contrato WIN/WDO (fazia nenhum sentido pra XAUUSD/EURUSD e
        # nem mudava com o ativo selecionado, era sempre a mesma string).
        with lock:
            cotacao_status = estado['ultimo_preco_ctrader'].get(ativo)
        if cotacao_status and cotacao_status.get('bid') and cotacao_status.get('ask'):
            contrato_str = f"cTrader · bid {cotacao_status['bid']:.5g} / ask {cotacao_status['ask']:.5g}"
        else:
            contrato_str = 'cTrader · sem cotação ao vivo (ligue o sync)'
    else:
        contrato_str = f'{c_win} · {c_wdo}'
    upd_str = f'Última atualização: {agora}'

    # Janela de notícia (Copom/FOMC/NFP) — não opera notícia, mas esses
    # horários distorcem a leitura de S/R (ver calendario_economico.py).
    cal_str, cal_style = '', {'fontSize': '11px', 'fontFamily': FONTS['display'], 'color': C['text2']}
    evento_ativo = cal_eco.janela_de_noticia_ativa(agora_dt, margem_minutos=30)
    if evento_ativo:
        cal_str = _texto_com_icone('tabler:alert-triangle', f"JANELA DE NOTÍCIA: {evento_ativo['nome']}", tamanho=11)
        cal_style = {**cal_style, 'color': C['red'], 'fontWeight': '700', 'display': 'flex', 'alignItems': 'center', 'gap': '4px'}
    else:
        proximos = cal_eco.proximos_eventos(agora_dt, janela_horas_antes=0, janela_horas_depois=48)
        if proximos:
            prox = proximos[0]
            delta = prox['datetime_brt'].replace(tzinfo=None) - agora_dt
            horas = delta.total_seconds() / 3600
            cal_str = f"{prox['nome']} em {horas:.0f}h ({prox['datetime_brt'].strftime('%d/%m %H:%M')})"

    if df_ativo is None:
        placeholder = html.Div(
            'Base de dados não encontrada. Acesse CONFIGURAÇÕES para fazer o setup inicial.',
            style={'color': C['text2'], 'fontFamily': FONTS['body'], 'padding': '20px'}
        )
        return (placeholder, placeholder,
                status, contrato_str, upd_str, cal_str, cal_style, None,
                {'ativo': ativo, 'niveis': []}, {'ativo': ativo, 'ponto': None})

    hero         = construir_hero(indice_mg, correlacao, ativo)
    price_action = construir_price_action(df_ativo, m, timeline_expandida or {})
    # Marcado com o `ativo` que gerou esses níveis — o clientside_callback
    # de desenho (ver assets/lwchart.js::desenharNiveisSR) descarta a
    # resposta se esse rótulo não bater com o `store-ativo` atual do
    # navegador. Sem isso, uma resposta deste callback disparada pelo
    # tick de 1s ANTES da troca de ativo, mas que chega ao navegador DEPOIS
    # da resposta disparada pela troca em si (`threaded=True`, ordem de
    # chegada não é garantida), reintroduzia linhas de S/R da escala do
    # ativo antigo (WIN ~170-190 mil vs WDO ~5 mil) por cima dos candles
    # novos — bug relatado em 2026-07-10.
    niveis_sr    = {'ativo': ativo, 'niveis': niveis_sr_para_grafico(m)}

    # Só o candle EM FORMAÇÃO (1 item, não os 300 — ver
    # `atualizar_candles_grafico_completo` pro histórico completo, que roda
    # numa cadência bem mais rara) — preço ao vivo já injetado em `m['preco']`
    # acima, aplicado aqui pra ele "respirar" junto com o tick de 1s, sem
    # esperar o candle M5 fechar. Cliente aplica via `.update()` (1 candle),
    # nunca `setData()` (array inteiro) — ver assets/lwchart.js.
    preco_live = candle_atual.get('preco') if candle_atual else None
    candle_live = candles_para_grafico(df_ativo, n=1)
    candle_live = candle_live[0] if candle_live else None
    if candle_live and preco_live:
        candle_live['close'] = preco_live
        candle_live['high'] = max(candle_live['high'], preco_live)
        candle_live['low'] = min(candle_live['low'], preco_live)
    # Bug real 2026-08-15 (hard test): faltava a MESMA tag de `ativo` que
    # `niveis_sr`/`mme21_live` já usam (ver comentário acima) — sem ela, o
    # clientside_callback que aplica `.update()` no candle vivo (assets do
    # Quant Lab, `dashboard.py::6324`) não tinha como descartar uma resposta
    # atrasada de um ativo diferente do selecionado agora. Lightweight
    # Charts recusava esse update com "Cannot update oldest data" (console)
    # sempre que o timestamp do candle atrasado (ex: WIN) chegava depois de
    # um `setData()` já ter trocado a série pro ativo novo (ex: XAUUSD).
    candle_live = {'ativo': ativo, 'candle': candle_live}

    # MME21 — mesmo cuidado de tag de `ativo` do restante (ver niveis_sr acima).
    mme21_live = {'ativo': ativo, 'ponto': mme21_ponto_live(df_ativo, preco_live)}

    return (hero, price_action,
            status, contrato_str, upd_str, cal_str, cal_style, candle_live, niveis_sr,
            mme21_live)


# HERO (gauges) — callback de VALOR (Fase 3, reforma TradeZella,
# 2026-08-07). Casca estática já montada no layout
# (`_construir_hero_gauges_estatico`) — este callback só troca `sections`/
# texto central do `dmc.RingProgress` (nunca `children` do wrapper
# `.gauge-clicavel`), pra transição do anel não "piscar" a cada tick, e o
# clique delegado (`assets/hero_gauges.js`) sobreviver sem nenhuma mudança
# de JS. Duplica a leitura de métricas/índices já feita em
# `atualizar_dashboard` (mesmo raciocínio da Fase 2 — DataFrame já em
# memória, leitura barata, evita acoplar via Store extra).
_HERO_GAUGE_OUTPUTS = []
for _chave_gauge in _GAUGE_SLUGS:
    _HERO_GAUGE_OUTPUTS += [
        Output(f'gauge-{_chave_gauge}', 'sections'),
        Output(f'gauge-{_chave_gauge}-sub', 'children'),
        Output(f'gauge-wrap-{_chave_gauge}', 'style'),
    ]
_HERO_GAUGE_OUTPUTS.append(Output('hero-correlacionados-conteudo', 'children'))
_N_HERO_GAUGE_OUTPUTS = len(_HERO_GAUGE_OUTPUTS)


@app.callback(
    *_HERO_GAUGE_OUTPUTS,
    Input('interval-live', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_hero_gauges_valores(_n_intervals, ativo, aba_ativa):
    # Gateado por aba_ativa == 'lab' — ver docstring de
    # atualizar_candle_atual (bug real 2026-08-15, causa raiz completa).
    if aba_ativa != 'lab':
        return (no_update,) * _N_HERO_GAUGE_OUTPUTS
    with lock:
        bases = estado['bases']
        cotacoes_correlacionadas = estado['cotacoes_correlacionadas']
        fechamentos_di = estado['fechamentos_di']

    df_win = bases.get('WIN')
    df_wdo = bases.get('WDO')
    # Fase 4 (2026-08-11) — genérico por ativo (`bases.get(ativo)`), não
    # mais binário WIN/WDO; bug real corrigido: pra XAUUSD/EURUSD isso
    # servia silenciosamente o dataframe do WDO como se fosse o ativo
    # selecionado.
    df_ativo = bases.get(ativo)
    m_ativo = extrair_metricas(df_ativo) if df_ativo is not None else {}
    indice_mg = indice_medo_ganancia.calcular_indice_medo_ganancia(df_win, df_wdo)
    correlacao = correlacao_ativos.calcular_correlacao_di(df_win, df_wdo, fechamentos_di)
    big_players = analisar_big_players_resumo(df_ativo) if df_ativo is not None else None
    # VIX (2026-08-19) — disk-cache de 3h já embutido em fred_dados.py,
    # seguro chamar todo tick de 1s (mesmo padrão de indice_mg acima:
    # recomputa/releitura barata, não é chamada de rede a cada tick).
    vix = indice_vix.obter_vix_atual()

    valores = calcular_hero_gauges_valores(m_ativo, ativo, indice_mg, correlacao, big_players, vix)
    saida = []
    for chave in _GAUGE_SLUGS:
        sections, sub, visivel = valores[chave]
        saida += [
            sections,
            sub,
            {'cursor': 'pointer', 'display': 'block' if visivel else 'none'},
        ]
    # Fase 4 (2026-08-11) — painel CORRELACIONADOS (DI1FUT/WINFUT/WDOFUT)
    # também é B3-específico, escondido quando XAUUSD/EURUSD selecionado.
    saida.append(_painel_correlacionados(cotacoes_correlacionadas) if ativo in contas_ativos.ativos_motor() else None)
    return tuple(saida)


# Market View + Rastreador — callback de VALOR (Fase 2, reforma TradeZella,
# 2026-08-07). Casca estática já montada no layout
# (`_construir_market_view_estatico`/`_construir_rastreador_estatico`) —
# este callback só troca leaf props (nunca `children` do Card/wrapper em
# si), pra animação de entrada (`.tz-card`) não repetir a cada tick de 1s.
# Duplica a leitura de `extrair_metricas`/`analisar_rastreador_tendencia`
# já feita em `atualizar_dashboard` (DataFrame já em memória, leitura
# barata) em vez de acoplar os dois callbacks via Store extra — ver plano
# `C:\Users\jesue\.claude\plans\frolicking-jumping-pascal.md`.
_ESTILO_MV_NUMERO_BASE = {'fontSize': '20px', 'fontFamily': FONTS['mono'], 'lineHeight': '1.2'}
_ESTILO_MV_CARD_BASE = {'minWidth': '160px'}

_MV_OUTPUTS = []
for _slug_mv in _MARKET_VIEW_SLUGS:
    _MV_OUTPUTS += [
        Output(f'mv-{_slug_mv}-numero', 'children'),
        Output(f'mv-{_slug_mv}-numero', 'style'),
        Output(f'mv-{_slug_mv}-conclusao', 'children'),
        Output(f'mv-{_slug_mv}-detalhe', 'children'),
        Output(f'mv-card-{_slug_mv}', 'style'),
    ]
_RASTREADOR_OUTPUTS = [Output(f'tier-{_nivel}-corpo', 'children') for _nivel in _TIERS_RASTREADOR]
_RASTREADOR_OUTPUTS.append(Output('mme21-corpo', 'children'))
_RASTREADOR_OUTPUTS.append(Output('alinhamento-medias-corpo', 'children'))
_N_MV_RASTREADOR_OUTPUTS = len(_MV_OUTPUTS) + len(_RASTREADOR_OUTPUTS)


@app.callback(
    *_MV_OUTPUTS, *_RASTREADOR_OUTPUTS,
    Input('interval-live', 'n_intervals'),
    Input('store-ativo', 'data'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_market_view_rastreador_valores(_n_intervals, ativo, aba_ativa):
    # Gateado por aba_ativa == 'lab' — este é o mais pesado dos 4 (ver
    # docstring de atualizar_candle_atual, bug real 2026-08-15): recalcula
    # rastreador de tendência + Alinhamento de Médias (5 séries) sobre o
    # histórico inteiro a cada segundo, sempre, mesmo escondido.
    if aba_ativa != 'lab':
        return (no_update,) * _N_MV_RASTREADOR_OUTPUTS
    with lock:
        bases = estado['bases']
        cotacoes_correlacionadas = estado['cotacoes_correlacionadas']
    df_ativo = bases.get(ativo)
    m = extrair_metricas(df_ativo) if df_ativo is not None else {}

    valores_mv = calcular_market_view_valores(m)
    saida_mv = []
    for slug in _MARKET_VIEW_SLUGS:
        numero, conclusao, detalhe, cor = valores_mv[slug]
        saida_mv += [
            numero, {**_ESTILO_MV_NUMERO_BASE, 'color': cor},
            conclusao, detalhe,
            {**_ESTILO_MV_CARD_BASE, 'borderLeft': f'3px solid {cor}'},
        ]

    analises = analisar_rastreador_tendencia(df_ativo) if df_ativo is not None else None
    # Alinhamento de Médias (2026-08-12) — padrão de candle roda pra
    # qualquer ativo (o alinhamento não é restrito a WIN/WDO), mas a
    # orientação de ENTRADA (lote cheio/pullback/evitar) só faz sentido
    # com o regime de correlação DI1×WIN×WDO, B3-específico por natureza
    # (mesma restrição do gauge de regime de correlação no hero) — fora de
    # WIN/WDO, `regime_correlacao=None` e a orientação vira "sem leitura
    # confiável".
    padrao_alinhamento = metricas.analisar_alinhamento_medias(df_ativo) if df_ativo is not None else None
    pivo_oculto = metricas.detectar_pivo_oculto(df_ativo, ativo=ativo) if df_ativo is not None else None
    regime_correlacao = (correlacao_ativos.classificar_regime_correlacao(cotacoes_correlacionadas)
                          if ativo in contas_ativos.ativos_motor() else None)
    valores_rast = calcular_rastreador_valores(analises, padrao_alinhamento, regime_correlacao, pivo_oculto)
    saida_rast = ([valores_rast['tiers'][nivel] for nivel in _TIERS_RASTREADOR]
                  + [valores_rast['mme21'], valores_rast['alinhamento_medias']])

    return tuple(saida_mv + saida_rast)


@app.callback(
    Output('chat-modal-container', 'style'),
    Input('btn-chat-toggle', 'n_clicks'),
    Input('btn-chat-fechar', 'n_clicks'),
    State('chat-modal-container', 'style'),
    prevent_initial_call=True,
)
def toggle_chat(n_toggle, n_fechar, estilo_atual):
    ctx = callback_context
    if not ctx.triggered:
        return no_update
    botao = ctx.triggered[0]['prop_id'].split('.')[0]

    estilo_aberto = {
        'display': 'flex', 'position': 'fixed',
        'bottom': '96px', 'right': '28px',
        'width': '420px', 'height': '520px',
        'background': C['panel'], 'border': f'1px solid {C["border"]}',
        'borderRadius': '16px', 'zIndex': '999',
        'boxShadow': '0 8px 40px rgba(0,0,0,0.6)',
        'flexDirection': 'column', 'overflow': 'hidden',
    }
    estilo_fechado = {**estilo_aberto, 'display': 'none'}

    esta_aberto = estilo_atual.get('display') != 'none'

    if botao == 'btn-chat-fechar':
        return estilo_fechado
    elif botao == 'btn-chat-toggle':
        return estilo_fechado if esta_aberto else estilo_aberto

    return no_update


@app.callback(
    Output('chat-historico', 'children'),
    Output('chat-status', 'children'),
    Output('chat-input', 'value'),
    Output('store-mensagem-pendente', 'data'),
    Output('chat-loading-target', 'children'),
    Input('btn-chat-enviar', 'n_clicks'),
    State('chat-input', 'value'),
    State('chat-historico', 'children'),
    State('store-ativo', 'data'),
    State('chat-modelo', 'value'),
    prevent_initial_call=True,
)
def enviar_mensagem_chat(n_clicks, texto, historico_atual, ativo, modelo):
    if not texto or not texto.strip():
        return no_update, no_update, no_update, no_update, no_update

    texto = texto.strip()

    # Mensagem do usuário
    msg_usuario = html.Div([
        html.Div(texto, style={
            'background': C['border'], 'borderRadius': '10px 10px 2px 10px',
            'padding': '10px 14px', 'fontSize': '14px',
            'fontFamily': FONTS['body'], 'color': C['text'],
            'maxWidth': '85%', 'alignSelf': 'flex-end',
        }),
    ], style={'display': 'flex', 'justifyContent': 'flex-end'})

    # Preloader enquanto a IA processa
    preloader = html.Div([
        html.Div([
            html.Span(_icone('tabler:sparkles', tamanho=11, cor=C['gold']), style={'marginRight': '4px'}),
            html.Span('...', style={
                'color': C['text2'], 'fontStyle': 'italic',
                'animation': 'pulse 1s infinite',
            }),
        ], style={
            'background': 'var(--bolha-neutra)', 'borderRadius': '10px 10px 10px 2px',
            'padding': '10px 14px', 'fontSize': '14px',
            'fontFamily': FONTS['body'], 'color': C['text'],
            'maxWidth': '90%', 'borderLeft': f'2px solid {C["gold"]}',
        }),
    ], id='msg-preloader', style={'display': 'flex', 'justifyContent': 'flex-start'})

    historico_com_preloader = (historico_atual or []) + [msg_usuario, preloader]

    # Chama a IA (bloqueante — resposta real vem aqui mesmo)
    with lock:
        bases = estado['bases']
    df = bases.get(ativo)
    m = extrair_metricas(df) if df is not None else {}

    try:
        resposta_bruta = ai_analyst.analisar_com_pergunta_raw(m, texto, ativo, modelo)

        if isinstance(resposta_bruta, dict) and resposta_bruta.get('erro_429'):
            # Rate limit — calcula timer de espera
            segundos_espera = resposta_bruta.get('retry_after', 60)
            modelo_limitado = resposta_bruta.get('modelo_usado', '')
            sufixo_modelo = f' ({modelo_limitado})' if modelo_limitado else ''
            msg_ia = html.Div([
                html.Div([
                    html.Span(_icone('tabler:clock', tamanho=13, cor=C['yellow']), style={'marginRight': '4px'}),
                    html.Span(f'Limite de requisições atingido{sufixo_modelo}. Aguarde {segundos_espera}s antes de enviar novamente.',
                              style={'color': C['yellow']}),
                ], style={
                    'background': 'var(--bolha-atencao)', 'borderRadius': '10px 10px 10px 2px',
                    'padding': '10px 14px', 'fontSize': '14px',
                    'fontFamily': FONTS['body'],
                    'maxWidth': '90%', 'borderLeft': f'2px solid {C["yellow"]}',
                }),
            ], style={'display': 'flex', 'justifyContent': 'flex-start'})

            tokens_str = ''
            status_str = _texto_com_icone('tabler:clock', f'Aguarde {segundos_espera}s · Limite da API atingido')

        elif isinstance(resposta_bruta, dict) and resposta_bruta.get('erro'):
            msg_ia = html.Div([
                html.Div([
                    html.Span(_texto_com_icone('tabler:alert-triangle', resposta_bruta["erro"]),
                              style={'color': C['red'], 'display': 'inline-flex', 'alignItems': 'center', 'gap': '4px'}),
                ], style={
                    'background': 'var(--bolha-erro)', 'borderRadius': '10px 10px 10px 2px',
                    'padding': '10px 14px', 'fontSize': '14px',
                    'fontFamily': FONTS['body'],
                    'maxWidth': '90%', 'borderLeft': f'2px solid {C["red"]}',
                }),
            ], style={'display': 'flex', 'justifyContent': 'flex-start'})
            tokens_str = ''
            status_str = _texto_com_icone('tabler:alert-triangle', 'Erro na API')

        else:
            resposta = resposta_bruta.get('texto', '')
            tokens_usados = resposta_bruta.get('tokens_usados', 0)
            tokens_max = cfg.GEMINI_MAX_TOKENS
            pct = round(tokens_usados / tokens_max * 100) if tokens_max > 0 else 0

            msg_ia = html.Div([
                html.Div([
                    html.Span(_icone('tabler:sparkles', tamanho=11, cor=C['gold']), style={'marginRight': '4px'}),
                    html.Span(resposta, style={'whiteSpace': 'pre-wrap', 'lineHeight': '1.6'}),
                ], style={
                    'background': 'var(--bolha-neutra)', 'borderRadius': '10px 10px 10px 2px',
                    'padding': '10px 14px', 'fontSize': '14px',
                    'fontFamily': FONTS['body'], 'color': C['text'],
                    'maxWidth': '90%', 'borderLeft': f'2px solid {C["gold"]}',
                }),
            ], style={'display': 'flex', 'justifyContent': 'flex-start'})

            ts = datetime.now().strftime('%H:%M:%S')
            modelo_usado = resposta_bruta.get('modelo_usado', '')
            status_str = f'{ts} · {tokens_usados} tokens ({pct}% do limite) · {modelo_usado}'

    except Exception as e:
        msg_ia = html.Div([
            html.Div(_texto_com_icone('tabler:alert-triangle', f'Erro inesperado: {str(e)[:60]}'),
                     style={'color': C['red'], 'fontSize': '14px',
                            'fontFamily': FONTS['body'], 'display': 'flex', 'alignItems': 'center', 'gap': '4px'}),
        ], style={'display': 'flex'})
        status_str = _texto_com_icone('tabler:alert-triangle', 'Erro inesperado')

    novo_historico = (historico_atual or []) + [msg_usuario, msg_ia]

    return novo_historico, status_str, '', None, ''


# -----------------------------------------------------------------------------
# MENU LATERAL — troca de seção real (rollout TradeZella, 2026-07-31)
# -----------------------------------------------------------------------------
# Navbar de duas colunas (trilha de ícones + painel de rótulos, ver
# `_GRUPOS_MENU` perto do `app.layout`). Mesma disciplina de sempre
# (seletor de ativo, abas antigas): nunca recriar o `dmc.NavLink`/botão de
# trilha, só trocar `active`/`style`/`display` (evita o bug histórico de
# reset de `n_clicks` documentado no CHANGELOG.md de 2026-07-04).


@app.callback(
    Output('store-aba-ativa', 'data'),
    Output('store-menu-grupo-aberto', 'data'),
    Output('store-menu-colapsado', 'data', allow_duplicate=True),
    [Input(f'rail-{grupo}', 'n_clicks') for grupo in _GRUPOS_CHAVES]
    + [Input(f'tab-{secao}', 'n_clicks') for secao in _SUBITENS_TODOS],
    State('store-menu-grupo-aberto', 'data'),
    State('store-menu-colapsado', 'data'),
    prevent_initial_call=True,
)
def selecionar_aba(*args):
    """Clique numa linha de grupo SEM sub-seções navega direto (mesmo
    comportamento de sempre). Clique numa linha de grupo COM sub-seções
    (hoje só Coaching) só abre/fecha a árvore inline — nunca navega
    sozinho (pedido explícito: "quando clicamos em cima do título, deve
    abrir a árvore de páginas") — EXCETO quando o menu está recolhido, aí
    o clique expande o menu inteiro e já entra na 1ª sub-seção, senão o
    clique não teria nenhum efeito visível (árvore ficaria "aberta" mas
    invisível, ícone-only). Clique numa sub-seção (`tab-{secao}`) sempre
    navega, nunca mexe na árvore."""
    *_n_clicks, grupos_abertos, colapsado_atual = args
    ctx = callback_context
    if not ctx.triggered:
        return no_update, no_update, no_update
    origem = ctx.triggered[0]['prop_id'].split('.')[0]
    grupos_abertos = dict(grupos_abertos or {})
    if origem.startswith('rail-'):
        grupo = origem[len('rail-'):]
        secoes = _GRUPO_PARA_SECOES[grupo]
        if len(secoes) == 1:
            return secoes[0], no_update, no_update
        if colapsado_atual:
            grupos_abertos[grupo] = True
            return secoes[0], grupos_abertos, False
        grupos_abertos[grupo] = not grupos_abertos.get(grupo, False)
        return no_update, grupos_abertos, no_update
    return origem[len('tab-'):], no_update, no_update


# CLIENTSIDE desde 2026-08-25 (Fase 1.6). Realca a linha do grupo ativo
# (cada grupo e 1 linha so — ver `_linha_menu`) e a sub-secao ativa dentro
# da arvore de Coaching, se for o caso.
#
# Eram 12 Outputs de puro realce visual indo e voltando do servidor a cada
# clique de menu. A prova de que isso incomodava ja estava no codigo: o
# bloco de "realce instantaneo" logo abaixo foi escrito em 2026-08-06
# JUSTAMENTE pra mascarar a latencia desta callback, pintando o menu por
# JS antes do servidor responder. Com o realce oficial agora tambem
# clientside, os dois rodam no mesmo frame e a gambiarra vira redundancia
# (mantida por ora — tambem cuida do overlay de transicao).
#
# Os `var(--x)` sao os MESMOS de `_estilo_item_menu`: como os tokens de cor
# ja sao CSS custom properties, o JS pode emiti-los como string literal e o
# tema claro/escuro continua funcionando sozinho, sem o servidor saber.
app.clientside_callback(
    f"""
    function (aba) {{
        const SUBITENS = {json.dumps(_SUBITENS_TODOS)};
        const GRUPOS = {json.dumps(_GRUPOS_CHAVES)};
        const SECAO_PARA_GRUPO = {json.dumps(_SECAO_PARA_GRUPO)};
        const grupoAtivo = SECAO_PARA_GRUPO[aba] || null;
        const ativosSub = SUBITENS.map(function (secao) {{ return secao === aba; }});
        const estilosLinha = GRUPOS.map(function (grupo) {{
            return grupo === grupoAtivo
                ? {{background: 'var(--gold)', color: 'var(--bg)'}}
                : {{background: 'transparent', color: 'var(--text2)'}};
        }});
        return ativosSub.concat(estilosLinha);
    }}
    """,
    [Output(f'tab-{secao}', 'active') for secao in _SUBITENS_TODOS],
    [Output(f'rail-{grupo}', 'style') for grupo in _GRUPOS_CHAVES],
    Input('store-aba-ativa', 'data'),
)


# Realce instantâneo + overlay de transição no clique do menu (2026-08-06,
# pedido do Jesué: "quando eu clico no menu, a página carrega, e depois o
# menu que eu cliquei é selecionado, isso dá impressão de travamento").
# Causa raiz real: `selecionar_aba` (Python, round-trip de rede) é quem
# decide a navegação — o realce da linha (`atualizar_menu_ativo`, também
# Python) só chega DEPOIS desse ciclo inteiro, então visualmente o
# conteúdo muda antes/junto do menu, nunca antes dele. Fix: uma callback
# CLIENTSIDE (zero rede) ouve os MESMOS n_clicks e aplica o realce na hora,
# antes do servidor sequer responder — puro JS, mesmo resultado visual que
# `_estilo_item_menu` já produzia, só que instantâneo. Espelha a MESMA
# ramificação de `selecionar_aba`: só marca de forma otimista quando o
# clique tem certeza de navegar (grupo sem sub-seções, OU grupo com
# sub-seções mas o menu já está colapsado — nesse caso `selecionar_aba`
# também navega direto). Clique em `rail-coaching` com o menu expandido é
# ambíguo (pode só abrir a árvore) — fica sem realce otimista, tratado do
# jeito antigo (servidor decide).
app.clientside_callback(
    """
    function() {
        var args = Array.prototype.slice.call(arguments);
        var colapsado = args[args.length - 1];
        var ctx = window.dash_clientside.callback_context;
        if (!ctx.triggered.length) return window.dash_clientside.no_update;
        var origem = ctx.triggered[0].prop_id.split('.')[0];
        var GRUPOS_COM_SUB = %s;
        var GRUPOS_CHAVES = %s;

        var raiz = getComputedStyle(document.documentElement);
        var corAtivaBg = raiz.getPropertyValue('--gold').trim();
        var corAtivaTexto = raiz.getPropertyValue('--bg').trim();
        var corInativaTexto = raiz.getPropertyValue('--text2').trim();

        function marcarGrupo(grupoAlvo) {
            GRUPOS_CHAVES.forEach(function (g) {
                var el = document.getElementById('rail-' + g);
                if (!el) return;
                if (g === grupoAlvo) {
                    el.style.background = corAtivaBg;
                    el.style.color = corAtivaTexto;
                } else {
                    el.style.background = 'transparent';
                    el.style.color = corInativaTexto;
                }
            });
        }

        function mostrarOverlay() {
            // Bug real 2026-08-15 (hard test): trocar de painel pelo menu
            // mantinha a posição de rolagem do painel anterior — rolar o
            // Histórico até o fim e clicar em outro item do menu abria a
            // tela nova já rolada, parecendo quebrada até o usuário rolar
            // pro topo manualmente. Reseta aqui, no mesmo clique que já
            // dispara o overlay/realce — instantâneo, não espera o
            // round-trip do servidor.
            window.scrollTo(0, 0);
            var overlay = document.getElementById('overlay-troca-conteudo');
            if (!overlay) return;
            overlay.classList.add('sq-pre-overlay--visivel');
            clearTimeout(window.__sqOverlayPainelTimer);
            window.__sqOverlayPainelTimer = setTimeout(function () {
                overlay.classList.remove('sq-pre-overlay--visivel');
            }, 550);
        }

        // Gráfico do Price Action nasce com o painel Quant Lab escondido
        // (display:none), então `criarChart()` roda com largura/altura 0 —
        // o ResizeObserver interno (assets/lwchart.js) não converge sozinho
        // depois (achado real 2026-08-07: candles espremidos numa borda).
        // Corrige com resize+fitContent explícito assim que o painel FICA
        // visível de verdade. Amarrado aqui (não num clientside_callback
        // próprio em Input('store-aba-ativa','data')) de propósito —
        // confirmado ao vivo que aquele Input não disparava esta função
        // de forma confiável nesta versão do Dash; este clique já é o
        // gatilho comprovado.
        function tentarRefitChart() {
            var tentativas = 0;
            var tentar = function () {
                tentativas += 1;
                var el = document.getElementById('lw-chart-tracados');
                var visivel = el && el.getBoundingClientRect().width > 10;
                if (visivel && window.SQ_CHART && window.SQ_CHART.refitContainer) {
                    window.SQ_CHART.refitContainer();
                } else if (tentativas < 20) {
                    setTimeout(tentar, 100);
                }
            };
            setTimeout(tentar, 40);
        }

        if (origem.indexOf('rail-') === 0) {
            var grupo = origem.slice(5);
            var ambiguo = GRUPOS_COM_SUB.indexOf(grupo) !== -1 && !colapsado;
            if (!ambiguo) {
                marcarGrupo(grupo);
                mostrarOverlay();
                if (grupo === 'lab') tentarRefitChart();
            }
        } else if (origem.indexOf('tab-') === 0) {
            mostrarOverlay();
        }
        return '';
    }
    """ % (json.dumps(_GRUPOS_COM_SUB), json.dumps(_GRUPOS_CHAVES)),
    Output('overlay-troca-painel-dummy', 'data'),
    [Input(f'rail-{grupo}', 'n_clicks') for grupo in _GRUPOS_CHAVES]
    + [Input(f'tab-{secao}', 'n_clicks') for secao in _SUBITENS_TODOS],
    State('store-menu-colapsado', 'data'),
    prevent_initial_call=True,
)



@app.callback(
    [Output(f'arvore-{grupo}', 'className') for grupo in _GRUPOS_COM_SUB],
    [Output(f'chevron-{grupo}', 'className') for grupo in _GRUPOS_COM_SUB],
    Input('store-menu-grupo-aberto', 'data'),
    Input('store-menu-colapsado', 'data'),
)
def atualizar_arvore_menu(grupos_abertos, colapsado):
    """Chevron gira + árvore expande (CSS `grid-template-rows` 0fr→1fr,
    `.sq-arvore`/`.sq-arvore-aberta` em `assets/style.css`) conforme
    `store-menu-grupo-aberto`. Com o menu recolhido a árvore nunca aparece
    (mesmo que o Store diga "aberta") — `.sq-menu-recolhido .sq-arvore` já
    força `display:none` via CSS, então aqui só computamos a classe
    "aberta" normalmente, sem precisar ramificar em `colapsado` (o
    2º Input só existe pra reavaliar quando o menu abre/fecha, sem
    precisar recriar nada)."""
    grupos_abertos = grupos_abertos or {}
    classes_arvore = ['sq-arvore sq-arvore-aberta' if grupos_abertos.get(grupo) else 'sq-arvore'
                       for grupo in _GRUPOS_COM_SUB]
    classes_chevron = ['sq-menu-chevron sq-chevron-aberto' if grupos_abertos.get(grupo) else 'sq-menu-chevron'
                        for grupo in _GRUPOS_COM_SUB]
    return (*classes_arvore, *classes_chevron)


@app.callback(
    Output('appshell-principal', 'navbar'),
    Output('menu-coluna', 'className'),
    Output('store-menu-colapsado', 'data'),
    Input('btn-menu-colapsar', 'n_clicks'),
    State('store-menu-colapsado', 'data'),
    prevent_initial_call=True,
)
def alternar_menu_colapsado(n_clicks, colapsado_atual):
    """☰ — recolhe/expande o menu (pedido do Jesué: "menu retrátil").
    Só troca a `className` da coluna única (`.sq-menu-recolhido`/`.sq-
    menu-expandido`, animação CSS em `assets/style.css`) — o `navbar` do
    próprio `dmc.AppShell` também precisa encolher (`Output` direto no
    prop, substitui o dict inteiro), senão sobra um vão vazio entre os
    ícones e o conteúdo principal."""
    if not n_clicks:
        return no_update, no_update, no_update
    colapsado_novo = not bool(colapsado_atual)
    navbar = {'width': 52 if colapsado_novo else 260, 'breakpoint': 'sm'}
    classe_coluna = 'sq-menu-coluna ' + ('sq-menu-recolhido' if colapsado_novo else 'sq-menu-expandido')
    return navbar, classe_coluna, colapsado_novo


@app.callback(
    Output('indicador-menu-posicao', 'disabled'),
    Output('indicador-menu-historico', 'disabled'),
    Output('indicador-menu-coaching', 'disabled'),
    Output('indicador-notificacoes', 'disabled'),
    Output('conteudo-notificacoes', 'children'),
    Input('interval-posicao-sync', 'n_intervals'),
    Input('interval-reconciliacao', 'n_intervals'),
)
def atualizar_badges_menu(_n_posicao, _n_reconciliacao):
    """Badges de pendência real no menu (item 1D) — nunca decorativo:
    Posição = há posição aberta agora (`estado['posicoes_abertas']`, já
    sincronizado por `sincronizar_posicoes`); Diário = pendência de
    reconciliação MT5×diário (`dt.resumo_reconciliacao`, mesmo dado do
    badge de Status); Coaching = check-in do dia ainda não preenchido
    hoje (`dt.obter_checkin_dia`); Notícia = janela de alto impacto ativa
    (`cal_eco.janela_de_noticia_ativa`, Fase 2 2026-08-07). Os toggles de
    `config_operacional.notificacoes_config()` (Configurações) decidem se
    cada badge pode aparecer, mesmo havendo pendência real — usuário
    desligou, badge não acende. Sino acende se QUALQUER um dos 4 estiver
    ativo — e o popover lista qual(is), porque um sino aceso sem dizer o
    quê não ajuda ninguém a não ser pego de surpresa de novo."""
    config_notif = config_operacional.notificacoes_config()
    itens_popover = []

    with lock:
        posicoes = estado.get('posicoes_abertas')
    tem_posicao = posicoes is not None and len(posicoes) > 0
    mostrar_posicao = config_notif.get('posicao_aberta', True) and tem_posicao
    if mostrar_posicao:
        itens_popover.append(('tabler:map-pin', f"{len(posicoes)} posição(ões) aberta(s)"))

    resumo_rec = dt.resumo_reconciliacao()
    pendencia_diario = bool(resumo_rec) and (
        resumo_rec['divergente'] + resumo_rec['sem_correspondencia_mt5']
        + resumo_rec['sem_correspondencia_diario'] > 0)
    mostrar_diario = config_notif.get('pendencia_diario', True) and pendencia_diario
    if mostrar_diario:
        itens_popover.append(('tabler:notebook', 'Pendência de reconciliação no Diário'))

    pendencia_coaching = dt.obter_checkin_dia(date.today()) is None
    mostrar_coaching = config_notif.get('pendencia_coaching', True) and pendencia_coaching
    if mostrar_coaching:
        itens_popover.append(('tabler:heart', 'Check-in de Coaching do dia pendente'))

    # Aviso de notícia (Fase 2, 2026-08-07) — mesmo motor do badge do Quant
    # Lab (calendario_economico.janela_de_noticia_ativa), só que agora
    # também acende o sino global, visível em qualquer aba incluindo
    # Posição — pedido direto do Jesué após o stop no payroll de 07/08/2026,
    # já que ele opera na aba Posição e não no Quant Lab.
    evento_ativo = cal_eco.janela_de_noticia_ativa(datetime.now(), margem_minutos=30)
    mostrar_noticia = config_notif.get('aviso_noticia', True) and evento_ativo is not None
    if mostrar_noticia:
        itens_popover.append(('tabler:alert-triangle', f"Janela de notícia: {evento_ativo['nome']}"))

    mostrar_sino = mostrar_posicao or mostrar_diario or mostrar_coaching or mostrar_noticia

    if itens_popover:
        conteudo = [dmc.Text('Notificações', size='sm', fw=700, mb='xs')] + [
            html.Div([
                DashIconify(icon=icone, width=14, style={'flexShrink': 0, 'color': C['red']}),
                dmc.Text(texto, size='xs'),
            ], style={'display': 'flex', 'alignItems': 'center', 'gap': '6px', 'marginBottom': '6px'})
            for icone, texto in itens_popover
        ]
    else:
        conteudo = [
            dmc.Text('Notificações', size='sm', fw=700, mb='xs'),
            dmc.Text('Nenhuma pendência agora.', size='xs', c=C['text2']),
        ]

    return not mostrar_posicao, not mostrar_diario, not mostrar_coaching, not mostrar_sino, conteudo


# News Impact do dia (2026-08-07) — score de quantidade+importância de
# notícia + recomendação + dias especiais (Payroll/Super Quarta/FOMC/
# Copom isolados/CPI/IPCA), ver calendario_economico.calcular_news_impact_dia.
# `interval-slow` (30s) — é um agregado do DIA inteiro, não precisa da
# cadência de 1s do resto do Quant Lab.
_NIVEL_NEWS_IMPACT_LABEL = {'alto': 'IMPACTO ALTO', 'medio': 'IMPACTO MÉDIO', 'baixo': 'IMPACTO BAIXO'}
_NIVEL_NEWS_IMPACT_COR = {'alto': 'red', 'medio': 'yellow', 'baixo': 'green'}
_ESPECIAL_NEWS_IMPACT_LABEL = {
    'payroll': ('Payroll', 'tabler:briefcase'),
    'super_quarta': ('Super Quarta', 'tabler:bolt'),
    'fomc': ('FOMC', 'tabler:building-bank'),
    'copom': ('Copom', 'tabler:building-bank'),
    'cpi': ('CPI (EUA)', 'tabler:chart-line'),
    'ipca': ('IPCA', 'tabler:chart-line'),
    'discursos_fed': ('Discursos Fed', 'tabler:microphone-2'),
}


_COR_IMPACTO_BADGE = {'High': 'red', 'Medium': 'yellow', 'Low': 'gray'}
_LABEL_IMPACTO_BADGE = {'High': 'ALTO', 'Medium': 'MÉDIO', 'Low': 'BAIXO'}


def _fmt_tempo_restante(delta: dt.timedelta) -> str:
    total_min = int(delta.total_seconds() // 60)
    dias, resto_min = divmod(total_min, 24 * 60)
    horas, minutos = divmod(resto_min, 60)
    if dias > 0:
        return f'em {dias}d {horas}h'
    if horas > 0:
        return f'em {horas}h {minutos}min'
    return f'em {minutos}min'


@app.callback(
    Output('news-impact-nivel-badge', 'children'),
    Output('news-impact-nivel-badge', 'color'),
    Output('news-impact-recomendacao', 'children'),
    Output('news-impact-dias-especiais', 'children'),
    Output('proximo-evento-nome', 'children'),
    Output('proximo-evento-impacto-badge', 'children'),
    Output('proximo-evento-impacto-badge', 'color'),
    Output('proximo-evento-importancia', 'children'),
    Output('proximo-evento-tempo', 'children'),
    Input('interval-slow', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_news_impact_dia(_n_intervals, aba_ativa):
    """Gate por `aba_ativa` (2026-08-19) — painel Calendário&Notícias só
    existe no Quant Lab; mesma auditoria/motivo dos outros gates de
    `interval-slow` acima."""
    if aba_ativa != 'lab':
        return (no_update,) * 9
    info = cal_eco.calcular_news_impact_dia()
    nivel = info['nivel']
    cor = _NIVEL_NEWS_IMPACT_COR[nivel]
    badges_especiais = [
        dmc.Badge(_ESPECIAL_NEWS_IMPACT_LABEL[chave][0],
                   leftSection=_icone(_ESPECIAL_NEWS_IMPACT_LABEL[chave][1], tamanho=11),
                   size='sm', variant='outline', color=cor)
        for chave in info['dias_especiais'] if chave in _ESPECIAL_NEWS_IMPACT_LABEL
    ]

    agora = datetime.now(cal_eco.BRT)
    prox = cal_eco.obter_proximo_evento_relevante(agora)
    if prox is None:
        nome_prox, label_prox, cor_prox, importancia_prox, tempo_prox = (
            'Nenhum evento relevante à vista', '—', 'gray', '', '')
    else:
        nome_prox = prox['nome']
        tempo_prox = f"{_fmt_tempo_restante(prox['datetime_brt'] - agora)} · {prox['datetime_brt'].strftime('%d/%m %H:%M')}"
        # Grau de importância "cru" (o que o Forex Factory/motor estático
        # realmente classificou) — mostrado SEMPRE, mesmo quando o badge
        # principal vira "DISCURSO" (pedido do Jesué, 2026-08-07: não
        # esconder a importância original só porque o tipo de evento tem
        # tratamento especial na UI).
        impacto_prox = prox.get('impacto', 'High' if prox['tipo'] in ('nfp', 'fomc', 'copom') else 'Medium')
        importancia_prox = f"{prox.get('pais', '—')} · Importância: {_LABEL_IMPACTO_BADGE.get(impacto_prox, impacto_prox)}"
        if cal_eco._eh_discurso(nome_prox):
            # Discurso é Low pelo FF, mas imprevisível de verdade — não
            # rebaixar pra "BAIXO" igual dado agendado de rotina, senão
            # perde o destaque que era o objetivo de incluir isso aqui.
            label_prox, cor_prox = 'DISCURSO', 'yellow'
        else:
            label_prox = _LABEL_IMPACTO_BADGE.get(impacto_prox, impacto_prox)
            cor_prox = _COR_IMPACTO_BADGE.get(impacto_prox, 'gray')

    return (_NIVEL_NEWS_IMPACT_LABEL[nivel], cor, info['recomendacao'], badges_especiais,
            nome_prox, label_prox, cor_prox, importancia_prox, tempo_prox)


# Reação Real de Preço (2026-08-07) — Indicador de Sentimento de Notícia,
# Bloco 1. `interval-slow` (30s) — `cal_eco.obter_reacoes_recentes` já
# cacheia em memória por evento (nunca re-busca tick do MT5 pro mesmo
# evento passado 2x), então o custo real por tick é baixo depois da
# 1ª medição de cada evento do dia.
@app.callback(
    Output('reacoes-precos-conteudo', 'children'),
    Input('interval-slow', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
    State('store-ativo', 'data'),
)
def atualizar_reacoes_precos(_n_intervals, aba_ativa, ativo):
    """Gate por `aba_ativa` (2026-08-19) — mesmo motivo dos outros gates de
    `interval-slow` acima (painel só existe no Quant Lab); o custo por
    tick já era baixo por causa do cache de `obter_reacoes_recentes`, mas
    ainda evita o round-trip + reconciliação do cliente fora do Lab."""
    if aba_ativa != 'lab':
        return no_update
    reacoes = cal_eco.obter_reacoes_recentes(ativo=ativo or 'WIN')
    return _conteudo_reacoes_precos(reacoes)


@app.callback(
    Output('btn-backfill-reacoes', 'children'),
    Input('btn-backfill-reacoes', 'n_clicks'),
    prevent_initial_call=True,
)
def rodar_backfill_reacoes(n_clicks):
    """Backfill manual (fetch real de tick no MT5, pode demorar) —
    bloqueante, mesma convenção do botão do Mentor de IA. Roda pros 2
    ativos, é o que popula a base de comparação histórica pros tipos
    estáticos recorrentes."""
    if not n_clicks:
        return no_update
    total = cal_eco.backfill_reacoes_estaticas(ativos=('WIN', 'WDO'))
    return f'{total} reações novas gravadas'


# Surpresa Econômica / FRED (2026-08-07) — Indicador de Sentimento de
# Notícia, Bloco 2. Sem botão manual (ao contrário do Bloco 1) — a
# consulta FRED já é cacheada em disco por série (TTL 3h) e o filtro de
# "evento de hoje com mapeamento confirmado" é barato, então dá pra
# atualizar no próprio tick de 30s sem custo perceptível.
@app.callback(
    Output('surpresa-economica-conteudo', 'children'),
    Input('interval-slow', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_surpresa_economica(_n_intervals, aba_ativa):
    """Gate por `aba_ativa` (2026-08-19) — mesmo motivo/auditoria dos
    outros gates de `interval-slow` acima."""
    if aba_ativa != 'lab':
        return no_update
    surpresas = fred_dados.obter_surpresas_recentes()
    return _conteudo_surpresa_economica(surpresas)


# CLIENTSIDE desde 2026-08-25 (Fase 1.6 do upgrade de UX/performance).
# Era uma callback Python de 6 Outputs disparada por TODO clique de menu —
# mas ela nao calcula nada: so decide `display:block/none` + `maxWidth`.
# Pagar um round-trip de rede (e uma vaga na fila do servidor Flask
# single-process, preso ao GIL) pra isso era exatamente o que fazia a
# navegacao parecer travada. Agora resolve no navegador, sem rede.
#
# `maxWidth`/`margin:auto` (2026-07-31, correcao do Jesue: "veja essas
# margens muito largas") mora AQUI, por painel — antes era um unico
# `maxWidth:1600px` em `conteudo-principal` (pai de TODOS os paineis), o
# que tambem espremia o Diario (grid/galeria querem a largura CHEIA da
# tela). Dashboard/Quant Lab/Backtesting/Configuracoes continuam centrados
# numa largura de leitura confortavel; so o Diario (`_ABAS_DIARIO_FILHO`)
# fica sem esse teto.
#
# As constantes vem de `json.dumps` da MESMA lista Python — nao ha segunda
# fonte de verdade a manter em sincronia.
app.clientside_callback(
    f"""
    function (aba) {{
        const ABAS_DIARIO = {json.dumps(_ABAS_DIARIO_FILHO)};
        function estilo(mostrar, comMaxWidth) {{
            // 1600 -> 1920 (2026-08-26). Medido na tela real do Jesue:
            // `innerWidth` 2292 px, entao o teto de 1600 deixava 692 px de
            // margem morta (361 de um lado, 331 do outro) numa tela onde o
            // conteudo e denso e multi-coluna. Ele ja tinha reclamado de
            // "margens muito largas" em 2026-07-31 — o teto continua
            // existindo (nao vira largura livre, que estouraria a medida de
            // leitura em ultrawide), so subiu pra faixa que a tela dele
            // usa de fato. E um numero so, facil de calibrar de novo.
            const base = comMaxWidth ? {{maxWidth: '1920px', margin: '0 auto'}} : {{}};
            if (!mostrar) base.display = 'none';
            return base;
        }}
        return [
            estilo(aba === 'dashboard', true),
            estilo(aba === 'lab', true),
            estilo(ABAS_DIARIO.indexOf(aba) >= 0, false),
            estilo(aba === 'back', true),
            estilo(aba === 'config', true),
            estilo(aba === 'simulacao_mc', true),
        ];
    }}
    """,
    Output('painel-dashboard', 'style'),
    Output('painel-quantlab', 'style'),
    Output('painel-diario', 'style'),
    Output('painel-back', 'style'),
    Output('painel-config', 'style'),
    Output('painel-simulacao-mc', 'style'),
    Input('store-aba-ativa', 'data'),
)


# Fase 1.7 do upgrade de UX/performance (2026-08-25): desliga o
# `interval-live` (1s) por CLIENTSIDE fora do Quant Lab.
#
# Os 4 callbacks que ele alimenta (`atualizar_candle_atual`,
# `atualizar_dashboard`, `atualizar_hero_gauges_valores`,
# `atualizar_market_view_rastreador_valores`) ja devolvem `no_update`
# quando `aba_ativa != 'lab'` (correcao de 2026-08-15) — mas um gate de
# SERVIDOR so impede o TRABALHO, nao o TRAFEGO: a requisicao HTTP sai
# igual, 4x por segundo, pra sempre, e cada uma ainda custa uma passada do
# `dash_renderer` na main thread. Medido: ~6,3 POST/s de piso em repouso
# com os 2 apps abertos, dos quais 4 eram estes.
#
# Seguro porque os mesmos 4 callbacks tomam `store-aba-ativa` como INPUT
# (nao State) — ao voltar pro Quant Lab eles disparam na hora, sem esperar
# o proximo tick de 1s, e o Interval religa junto.
app.clientside_callback(
    "function (aba) { return aba !== 'lab'; }",
    Output('interval-live', 'disabled'),
    Input('store-aba-ativa', 'data'),
)


@app.callback(
    Output('simulacao-mc-resultado', 'children'),
    Output('simulacao-mc-erro', 'children'),
    Input('btn-rodar-simulacao-mc', 'n_clicks'),
    State('mc-taxa-vitoria', 'value'),
    State('mc-risco-retorno', 'value'),
    State('mc-risco-operacao', 'value'),
    State('mc-n-operacoes', 'value'),
    State('mc-capital-inicial', 'value'),
    State('store-tema', 'data'),
    prevent_initial_call=True,
)
def rodar_simulacao_monte_carlo(n_clicks, taxa_vitoria, risco_retorno, risco_operacao,
                                 n_operacoes, capital_inicial, tema):
    """Item 8 do pacote de vitórias rápidas vs. KTrader (2026-08-22) —
    ferramenta isolada, parâmetros hipotéticos, não lê dado real de trade.
    Erros de validação de `simulador_monte_carlo` (ex: taxa fora de 0-100)
    aparecem em `simulacao-mc-erro`, sem derrubar a callback inteira."""
    if not n_clicks:
        return no_update, no_update
    if any(v is None for v in (taxa_vitoria, risco_retorno, risco_operacao, n_operacoes, capital_inicial)):
        return no_update, 'Preencha todos os campos antes de rodar a simulação.'
    try:
        resultado = smc.simular_performance_monte_carlo(
            taxa_vitoria=float(taxa_vitoria) / 100,
            risco_retorno=float(risco_retorno),
            risco_por_operacao_pct=float(risco_operacao) / 100,
            n_operacoes=int(n_operacoes),
            capital_inicial=float(capital_inicial),
        )
    except ValueError as e:
        return no_update, str(e)

    tema = tema or 'light'
    moeda = 'BRL'
    x = list(range(len(resultado['evolucao_mais_provavel'])))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x, y=resultado['evolucao_melhor_cenario'], name='Melhor Cenário',
                              line=dict(color=C['green'], width=1, dash='dot')))
    fig.add_trace(go.Scatter(x=x, y=resultado['evolucao_pior_cenario'], name='Pior Cenário',
                              line=dict(color=C['red'], width=1, dash='dot')))
    fig.add_trace(go.Scatter(x=x, y=resultado['evolucao_mais_provavel'], name='Mais Provável',
                              line=dict(color=C['gold'], width=2)))
    fig.update_layout(
        # Era o UNICO `template=` do sistema inteiro (1 de 7 figuras), e
        # ainda por cima um template de fabrica do Plotly, sem relacao com
        # a nossa paleta. Fase 2.4 (2026-08-26): passa a usar o mesmo
        # template das outras.
        template=dtok.template_plotly(tema),
        paper_bgcolor='rgba(0,0,0,0)', plot_bgcolor='rgba(0,0,0,0)',
        margin=dict(l=40, r=20, t=20, b=30), height=320,
        xaxis_title='Operações', yaxis_title='Capital (R$)',
        legend=dict(orientation='h', y=1.15),
    )

    cards = _grupo_cards_estatistica('Resultado da Simulação', [
        _card_estatistica('Capital Final Médio', metricas.formatar_moeda(resultado['capital_final_medio'], moeda)),
        _card_estatistica('Retorno Médio', f"{resultado['retorno_medio_pct'] * 100:+.2f}%",
                           cor=C['green'] if resultado['retorno_medio_pct'] >= 0 else C['red']),
        _card_estatistica('Melhor Resultado (95º pct.)', metricas.formatar_moeda(resultado['melhor_resultado'], moeda),
                           cor=C['green']),
        _card_estatistica('Pior Resultado (5º pct.)', metricas.formatar_moeda(resultado['pior_resultado'], moeda),
                           cor=C['red']),
        _card_estatistica('Drawdown Máximo', f"{resultado['drawdown_maximo_pct'] * 100:.2f}%", cor=C['red']),
        _card_estatistica('Ganho Médio', metricas.formatar_moeda(resultado['ganho_medio'], moeda), cor=C['green']),
        _card_estatistica('Perda Média', metricas.formatar_moeda(-resultado['perda_media'], moeda), cor=C['red']),
    ], crescer=True)

    return html.Div([
        dcc.Graph(figure=fig, config={'displayModeBar': False}, style={'width': '100%'}),
        html.Div(cards, style={'marginTop': '12px'}),
    ]), ''


@app.callback(
    Output('painel-diario-titulo-texto', 'children'),
    Input('store-aba-ativa', 'data'),
)
def atualizar_titulo_painel_diario(aba_ativa):
    return _TITULOS_DIARIO_FILHO.get(aba_ativa, 'DIÁRIO DE TRADE')


# Ponte de seção pro iframe do Diário (Task #34, rollout TradeZella) —
# mesmo princípio de `assets/tema.js` (postMessage entre os 2 processos
# Dash, portas diferentes = origens diferentes, sem Store compartilhado):
# quando a seção ativa é uma das 6 que ainda moram no filho, avisa o
# iframe qual delas mostrar (o filho escreve em `store-diario-sub-aba`
# via `assets/secao_diario.js`, que troca a sub-aba renderizada por
# `montar_sub_aba_diario`). Guardar `window.SQ_SECAO.atual` permite ao
# filho pedir a seção atual de novo se o iframe recarregar depois do pai
# (mesmo "pedir" já usado pro tema).
app.clientside_callback(
    """
    function(secaoAtiva) {
        window.SQ_SECAO = window.SQ_SECAO || {};
        var secoesFilho = ['historico', 'estrategias', 'posicao', 'padroes', 'bem_estar', 'contas_carteiras'];
        if (secoesFilho.indexOf(secaoAtiva) === -1) return '';
        window.SQ_SECAO.atual = secaoAtiva;
        var iframe = document.querySelector('#painel-diario iframe');
        if (iframe) iframe.contentWindow.postMessage({tipo: 'sq-secao', secao: secaoAtiva}, '*');
        return '';
    }
    """,
    Output('store-secao-dummy', 'data'),
    Input('store-aba-ativa', 'data'),
)

# Ponte do filtro de data do calendário pro Histórico (rollout TradeZella,
# 2026-07-31) — ver `clicar_dia_calendario` (clique num dia do calendário
# do Dashboard) e `assets/secao_diario.js` (lado que recebe, no filho).
app.clientside_callback(
    """
    function(dataFiltro) {
        if (!dataFiltro) return '';
        var iframe = document.querySelector('#painel-diario iframe');
        if (iframe) iframe.contentWindow.postMessage({tipo: 'sq-hist-filtro-data', data: dataFiltro}, '*');
        return '';
    }
    """,
    Output('store-hist-filtro-dummy', 'data'),
    Input('store-historico-filtro-data-calendario', 'data'),
    prevent_initial_call=True,
)




# -----------------------------------------------------------------------------
# CALLBACKS DO DASHBOARD (ex-Estatísticas) — relocados de
# diario_app_classico.py (rollout TradeZella, 2026-07-31). Mesmos corpos,
# só registrados contra o `app` deste processo agora.
# -----------------------------------------------------------------------------

@app.callback(
    Output('diario-mentor-ia-conteudo', 'children'),
    Output('btn-gerar-mentor-ia', 'children'),
    Input('btn-gerar-mentor-ia', 'n_clicks'),
    prevent_initial_call=True,
)
def gerar_mentor_ia(n_clicks):
    """Gera (ou regenera) a análise do Mentor de IA. Bloqueante — mesma
    convenção do chat de IA (`enviar_mensagem_chat` em dashboard.py): não
    há um segundo round-trip, o callback só retorna quando a resposta real
    (ou erro) chega. `dcc.Loading` cobre a espera."""
    if not n_clicks:
        return no_update, no_update
    resumo = dt.montar_resumo_para_mentor_ia()
    resultado = ai_analyst.gerar_analise_evolucao_operacional(resumo)
    if resultado.get('erro'):
        conteudo = html.Div(_texto_com_icone('tabler:alert-triangle', resultado['erro']),
                             style={'fontSize': '12px', 'color': C['red'], 'display': 'flex', 'alignItems': 'center', 'gap': '4px'})
        return conteudo, no_update
    cache = ai_analyst.carregar_analise_diaria()
    return _conteudo_mentor_ia(cache), 'Gerar nova análise'


@app.callback(
    Output('mentor-noticias-conteudo', 'children'),
    Output('btn-gerar-mentor-noticias', 'children'),
    Output('mentor-noticias-sentimento-badge', 'children'),
    Input('btn-gerar-mentor-noticias', 'n_clicks'),
    prevent_initial_call=True,
)
def gerar_mentor_noticias(n_clicks):
    """Gera (ou regenera) a leitura do Mentor de IA sobre o calendário
    econômico do dia + manchetes reais (Bloco 3). Mesmo contrato de
    `gerar_mentor_ia` — bloqueante, dcc.Loading cobre a espera."""
    if not n_clicks:
        return no_update, no_update, no_update
    resumo = cal_eco.montar_resumo_para_mentor_ia()
    resultado = ai_analyst.gerar_analise_noticias_dia(resumo)
    if resultado.get('erro'):
        conteudo = html.Div(_texto_com_icone('tabler:alert-triangle', resultado['erro']),
                             style={'fontSize': '12px', 'color': C['red'], 'display': 'flex', 'alignItems': 'center', 'gap': '4px'})
        return conteudo, no_update, no_update
    cache = ai_analyst.carregar_analise_noticias()
    return _conteudo_mentor_noticias(cache), 'Gerar nova leitura', _badge_sentimento_noticia(cache.get('sentimento'))


@app.callback(
    Output('mentor-noticias-conteudo', 'children', allow_duplicate=True),
    Output('btn-gerar-mentor-noticias', 'children', allow_duplicate=True),
    Output('mentor-noticias-sentimento-badge', 'children', allow_duplicate=True),
    Input('interval-slow', 'n_intervals'),
    Input('store-aba-ativa', 'data'),
    prevent_initial_call=True,
)
def atualizar_mentor_noticias_auto(_n_slow, aba_ativa):
    """Reflete na UI a geração automática que roda em `carregar_bases`
    (2026-08-21, ver comentário lá) — sem isso, mesmo gerando sozinho em
    background, o card só mostraria a leitura nova depois de um F5 manual
    (o card é casca estática, montada 1x). Mesma cadência/gate de
    `atualizar_news_impact_dia` (interval-slow + aba_ativa=='lab') —
    barato: só releitura do cache em disco, NUNCA chama a API aqui (quem
    gera é só `carregar_bases`/o clique manual)."""
    if aba_ativa != 'lab':
        return no_update, no_update, no_update
    cache = ai_analyst.carregar_analise_noticias()
    hoje = date.today().isoformat()
    ja_gerou_hoje = bool(cache) and cache.get('data') == hoje
    return (
        _conteudo_mentor_noticias(cache),
        'Gerar nova leitura' if ja_gerou_hoje else 'Gerar leitura de hoje',
        _badge_sentimento_noticia(cache.get('sentimento') if ja_gerou_hoje else None),
    )


@app.callback(
    Output('store-aba-ativa', 'data', allow_duplicate=True),
    Input('btn-ver-mais-confiabilidade', 'n_clicks'),
    prevent_initial_call=True,
)
def navegar_para_estrategias(n_clicks):
    """"Ver mais" do ranking compacto de Confiabilidade por Estratégia
    (2026-08-05, item 18 do upgrade) — a tabela completa/interativa (grid
    + detalhe expandido por linha, com o clique-na-linha que antes vivia
    aqui em `atualizar_detalhe_estrategia_grid`) migrou pra
    `diario_app_classico.py::_construir_diario_estrategias`. Só navega
    pra lá, mesmo mecanismo de `rail-{grupo}`/`tab-{secao}`
    (`Output('store-aba-ativa', ...)`), com `allow_duplicate=True` porque
    `selecionar_aba` já é dono desse Output."""
    if not n_clicks:
        return no_update
    return 'estrategias'


@app.callback(
    Output('diario-calendario-mes', 'data'),
    Input('btn-diario-cal-mes-prev', 'n_clicks'),
    Input('btn-diario-cal-mes-next', 'n_clicks'),
    Input('btn-diario-cal-ano-prev', 'n_clicks'),
    Input('btn-diario-cal-ano-next', 'n_clicks'),
    State('diario-calendario-mes', 'data'),
    prevent_initial_call=True,
)
def navegar_calendario_classico(n_mes_prev, n_mes_next, n_ano_prev, n_ano_next, mes_atual):
    """Setas de mês e de ano são controles TOTALMENTE separados (feedback
    2026-07-12: um único par de setas reaproveitado pros dois modos —
    trocando de significado conforme `diario-modo-ano` — fazia o usuário
    clicar esperando andar um mês e o calendário pular um ano inteiro,
    3 vezes reportado mesmo depois de rotular os botões dinamicamente. A
    seta de mês SEMPRE anda mês a mês (com rollover de ano) e a de ano
    SEMPRE anda ano a ano, não importa qual grade (`diario-modo-ano`) está
    sendo exibida — `modo_ano` não é mais lido aqui, só decide o que
    `atualizar_periodo_estatisticas` desenha embaixo."""
    ctx = callback_context
    if not ctx.triggered or not mes_atual:
        return no_update
    trigger = ctx.triggered[0]
    if not trigger['value']:
        # Um clique de verdade SEMPRE incrementa `n_clicks` (nunca zera
        # sozinho) — um trigger com valor 0 só pode vir do próprio botão
        # tendo sido recriado (Dash reseta `n_clicks` de um componente
        # novo pra 0), nunca de uma ação do usuário. Guarda defensiva:
        # com os botões agora fixos (nunca recriados, ver
        # `_construir_diario_estatisticas`) isso não deveria mais
        # acontecer, mas custa nada blindar contra o mesmo bug voltando
        # se algum código futuro recriar os botões de novo por engano.
        return no_update
    ano, mes = (int(x) for x in mes_atual.split('-'))
    origem = trigger['prop_id'].split('.')[0]
    if origem in ('btn-diario-cal-mes-prev', 'btn-diario-cal-mes-next'):
        passo = -1 if origem == 'btn-diario-cal-mes-prev' else 1
        mes += passo
        if mes == 0:
            mes, ano = 12, ano - 1
        elif mes == 13:
            mes, ano = 1, ano + 1
    else:
        passo = -1 if origem == 'btn-diario-cal-ano-prev' else 1
        ano += passo
    return f"{ano:04d}-{mes:02d}"


@app.callback(
    Output('diario-modo-ano', 'data'),
    Input('btn-diario-modo-ano', 'n_clicks'),
    State('diario-modo-ano', 'data'),
    prevent_initial_call=True,
)
def alternar_modo_ano(n_clicks, modo_atual):
    if not n_clicks:  # ver comentário em navegar_calendario_classico
        return no_update
    return not bool(modo_atual)


@app.callback(
    Output('diario-cal-config-conteudo', 'children'),
    Output('btn-diario-cal-config', 'children'),
    Input('btn-diario-cal-config', 'n_clicks'),
    State('btn-diario-cal-config', 'children'),
    State('store-calendario-stats-visiveis', 'data'),
    prevent_initial_call=True,
)
def alternar_config_calendario(n_clicks, rotulo_atual, stats_visiveis):
    """Abre/fecha o painel "Display stats" do calendário (item F, fase 4)
    — mesma mecânica do checklist pré-trade: o próprio rótulo do botão é
    o estado, nunca recriado por esta callback. Rótulo texto puro ("Stats"/
    "Fechar", sem glifo ⚙/✕) desde 2026-08-01."""
    if not n_clicks:
        return no_update, no_update
    if rotulo_atual == 'Stats':
        return _conteudo_config_calendario(stats_visiveis or _STATS_CALENDARIO_PADRAO), 'Fechar'
    return None, 'Stats'


@app.callback(
    Output('colapso-analise-estrategia-detalhes', 'style'),
    Output('btn-analise-estrategia-detalhes', 'children'),
    Input('btn-analise-estrategia-detalhes', 'n_clicks'),
    State('btn-analise-estrategia-detalhes', 'children'),
    prevent_initial_call=True,
)
def alternar_detalhes_analise_estrategia(n_clicks, rotulo_atual):
    """Abre/fecha os detalhes de "Análise de Estratégia" (2026-07-31,
    feedback: "deixe Vencedora/Perdedora e Mentor de IA visíveis, o resto
    contraído") — mesma mecânica de `alternar_config_calendario`/
    `alternar_modo_ano`: o próprio rótulo do botão (texto "Ver detalhes"/
    "Ocultar detalhes" — sem seta Unicode desde 2026-08-01) é o estado,
    só o `style` (`display`) alterna, conteúdo sempre presente no DOM
    (ver docstring de `_bloco_analise_estrategia` — `dmc.Collapse` tem bug
    real de não abrir via callback nesta versão, descartado)."""
    if not n_clicks:
        return no_update, no_update
    if rotulo_atual == 'Ver detalhes':
        return {'display': 'block'}, 'Ocultar detalhes'
    return {'display': 'none'}, 'Ver detalhes'


@app.callback(
    Output('store-calendario-stats-visiveis', 'data'),
    Input('diario-cal-config-itens', 'value'),
    prevent_initial_call=True,
)
def atualizar_stats_visiveis_calendario(valores):
    return valores or []


@app.callback(
    Output('diario-estat-ativo', 'data'),
    Output('diario-estat-ativo', 'value'),
    Input('diario-estat-carteira', 'value'),
    prevent_initial_call=True,
)
def atualizar_opcoes_ativo_por_carteira(carteira_id):
    """Filtro por Carteira (2026-08-18) — restringe as opções do
    MultiSelect de Ativo aos ativos da Carteira selecionada (ADITIVO, nunca
    substitui o MultiSelect); sem Carteira selecionada, volta a mostrar o
    catálogo inteiro (`contas_ativos.ativos_diario()`, comportamento de
    sempre). Reseta a seleção de Ativo pra vazio a cada troca de Carteira —
    evita ficar com um ativo selecionado que já não pertence às opções
    novas."""
    if carteira_id is None:
        ativos = contas_ativos.ativos_diario()
    else:
        df = contas_ativos.listar_carteiras()
        linha = df[df['id'] == int(carteira_id)]
        ativos = list(linha.iloc[0]['ativos']) if not linha.empty else []
    return [{'label': a, 'value': a} for a in ativos], []


@app.callback(
    Output('diario-cards-conteudo', 'children'),
    Output('diario-calendario-grid', 'children'),
    Output('diario-calendario-label-mes', 'children'),
    Output('diario-calendario-label-ano', 'children'),
    Output('btn-diario-modo-ano', 'style'),
    Output('diario-modo-ano-bolinha', 'style'),
    Output('diario-resto-periodo-conteudo', 'children'),
    Input('diario-calendario-mes', 'data'),
    Input('diario-modo-ano', 'data'),
    Input('store-calendario-stats-visiveis', 'data'),
    Input('diario-estat-carteira', 'value'),
    Input('diario-estat-ativo', 'value'),
    Input('diario-estat-simulados', 'checked'),
    State('store-tema', 'data'),
)
def atualizar_periodo_estatisticas(mes_atual, modo_ano, stats_visiveis, carteira_id, ativos, modo_simulador, tema_atual):
    """Recalcula estatísticas + calendário a cada troca de mês/ano/toggle/
    ativo(s) — ver `diario_app_98.py::atualizar_periodo_estatisticas_98` pro
    raciocínio completo. Só atualiza `children`/`style` de componentes que já
    existem (criados 1x em `_construir_diario_estatisticas`) — NUNCA
    substitui os botões de navegação inteiros, pra não repetir o bug de
    `n_clicks` resetando (ver comentário lá). Os labels de mês/ano são
    atualizados SEMPRE, independente de `modo_ano` — as setas de mês e ano
    ficam visíveis e funcionais nos dois modos de grade (ver
    `navegar_calendario_classico`), só a grade abaixo (dias vs meses) muda.

    `store-calendario-stats-visiveis` (item F, fase 4) também é Input —
    marcar/desmarcar uma stat no calendário precisa remontar a grade na
    hora, sem esperar trocar de mês.

    `diario-estat-ativo` (Fase 4 da integração cTrader, 2026-08-04;
    multi-select 2026-08-06) filtra pra qualquer subconjunto de ativos —
    lista vazia (opção "Todos os Ativos") preserva o comportamento de
    sempre (consolidado, sempre BRL). Ver `calcular_estatisticas` pro
    raciocínio de qual moeda cada combinação usa.

    `diario-estat-carteira` (Filtro por Carteira, 2026-08-18) só entra em
    jogo quando `diario-estat-ativo` está vazio ("Todos") — nesse caso, em
    vez do consolidado geral, usa os ativos da Carteira selecionada. Se o
    usuário já escolheu ativos específicos no MultiSelect, a Carteira só
    serviu pra restringir as OPÇÕES dele (ver
    `atualizar_opcoes_ativo_por_carteira`), não filtra de novo aqui.

    `diario-estat-simulados` (2026-08-13, "Modo Simulador" — irmão do
    toggle equivalente no Histórico do Diário) inverte TODA a leitura
    desta aba (cards, calendário, evolução, pontuação por ativo) pra só
    trades simulados, nunca uma mistura — repassado a
    `dt.pontuacao_por_ativo`/`dt.calcular_estatisticas`/`dt.
    detalhe_dias_calendario` aqui, e a `dt.evolucao_metricas_expandida`
    via `_cards_ou_vazio_estatisticas`."""
    if not mes_atual:
        return (no_update,) * 7
    ano, mes = (int(x) for x in mes_atual.split('-'))
    modo_ano = bool(modo_ano)
    ativos = ativos or None
    if ativos is None and carteira_id is not None:
        df_carteira = contas_ativos.listar_carteiras()
        linha_carteira = df_carteira[df_carteira['id'] == int(carteira_id)]
        if not linha_carteira.empty:
            ativos = list(linha_carteira.iloc[0]['ativos']) or None
    modo_simulador = bool(modo_simulador)
    mes_efetivo = None if modo_ano else mes
    # Item C do pacote de vitórias rápidas vs. KTrader (2026-08-21) — repassa
    # a Carteira selecionada pra `calcular_estatisticas` só pra ler
    # `risco_retorno_minimo` do cadastro (não filtra ativos de novo aqui,
    # isso já foi resolvido acima). BUG REAL corrigido 2026-08-23: agora
    # TAMBÉM repassado pra `pontuacao_por_ativo`/`detalhe_dias_calendario`
    # — as duas passaram a excluir trade de OUTRA conta que só compartilha
    # o mesmo ativo (ver `contas_ativos.id_conta_por_login`), mesmo fix já
    # aplicado em `calcular_estatisticas`.
    id_carteira_efetivo = int(carteira_id) if carteira_id is not None else None
    pontuacao_ativo = dt.pontuacao_por_ativo(ano=ano, mes=mes_efetivo, ativos=ativos, is_simulated=modo_simulador,
                                              id_carteira=id_carteira_efetivo)
    if modo_ano:
        stats = dt.calcular_estatisticas(ano=ano, ativos=ativos, is_simulated=modo_simulador,
                                          id_carteira=id_carteira_efetivo)
        grade = _grade_calendario_anual(stats['por_mes'], ano, tema_atual or 'light', stats.get('moeda', 'BRL'))
    else:
        stats = dt.calcular_estatisticas(ano=ano, mes=mes, ativos=ativos, is_simulated=modo_simulador,
                                          id_carteira=id_carteira_efetivo)
        detalhe_dias = dt.detalhe_dias_calendario(ano=ano, mes=mes, ativos=ativos, is_simulated=modo_simulador,
                                                   id_carteira=id_carteira_efetivo)
        grade = _grade_calendario(stats['por_dia'], detalhe_dias, ano, mes, stats_visiveis, tema_atual or 'light',
                                   stats.get('moeda', 'BRL'))
    return (
        _cards_ou_vazio_estatisticas(stats, tema_atual or 'light', ano=ano, mes=None if modo_ano else mes,
                                      ativo=ativos, is_simulated=modo_simulador, id_carteira=id_carteira_efetivo),
        grade,
        _NOMES_MES[mes],
        str(ano),
        _estilo_toggle_trilho(modo_ano),
        _estilo_toggle_bolinha(modo_ano),
        _resto_periodo_estatisticas(stats, tema_atual or 'light', pontuacao_ativo),
    )



# =============================================================================
# Personalizar Dashboard (Fase 5 do upgrade de UX/Design, 2026-08-26)
# =============================================================================

# Abre/fecha o painel — CLIENTSIDE: e so `display`, nao ha razao pra um
# round-trip de rede. O botao NUNCA e recriado (mora estatico no layout),
# entao `n_clicks` nao reseta.
app.clientside_callback(
    """
    function (n) {
        if (!n) { return {display: 'none'}; }
        return (n % 2 === 1) ? {display: 'block'} : {display: 'none'};
    }
    """,
    Output('painel-personalizar', 'style'),
    Input('btn-personalizar-abrir', 'n_clicks'),
)


@app.callback(
    Output('store-dashboard-layout', 'data'),
    Output('personalizar-status', 'children', allow_duplicate=True),
    Input({'type': 'personalizar-olho', 'slug': ALL}, 'n_clicks'),
    Input({'type': 'personalizar-sobe', 'slug': ALL}, 'n_clicks'),
    Input({'type': 'personalizar-desce', 'slug': ALL}, 'n_clicks'),
    Input('btn-personalizar-restaurar', 'n_clicks'),
    State('store-dashboard-layout', 'data'),
    prevent_initial_call=True,
)
def alterar_layout_dashboard(_olhos, _sobe, _desce, _restaurar, layout_atual):
    """Aplica olho/subir/descer/restaurar sobre o store de layout.

    Escreve so no STORE, nunca no disco — salvar e um ato explicito do
    Jesue no botao "Salvar configuracoes". Assim da pra experimentar a
    ordem e desistir fechando o painel, sem ter mudado nada de verdade.

    Os 3 grupos de botao sao pattern-matching e ESTATICOS (criados uma vez
    em `_linha_personalizar`), entao `n_clicks` nunca reseta e o
    `callback_context` sempre identifica o clique certo."""
    gatilho = callback_context.triggered_id
    if not gatilho:
        return no_update, no_update

    cfg = _layout_efetivo(layout_atual)
    ocultos = list(cfg.get('ocultos') or [])
    ordem = _ordenar_blocos(_SLUGS_PERSONALIZAVEIS, list(cfg.get('ordem') or []), [])

    if gatilho == 'btn-personalizar-restaurar':
        return {'ocultos': [], 'ordem': []}, 'Voltou ao padrao — falta salvar.'

    slug = gatilho.get('slug') if isinstance(gatilho, dict) else None
    tipo = gatilho.get('type') if isinstance(gatilho, dict) else None
    if not slug or slug not in _SLUGS_PERSONALIZAVEIS:
        return no_update, no_update

    nome = _NOME_BLOCO.get(slug, slug)
    if tipo == 'personalizar-olho':
        if slug in ocultos:
            ocultos.remove(slug)
            ui.notificar(f'"{nome}" voltou a aparecer no dashboard.', 'positivo')
        else:
            ocultos.append(slug)
            ui.notificar(f'"{nome}" foi escondido do dashboard.', 'atencao')
    elif tipo in ('personalizar-sobe', 'personalizar-desce'):
        i = ordem.index(slug)
        j = i - 1 if tipo == 'personalizar-sobe' else i + 1
        if 0 <= j < len(ordem):
            ordem[i], ordem[j] = ordem[j], ordem[i]
            ui.notificar(f'"{nome}" agora é o {j + 1}º bloco.', 'info')
        else:
            # Ja esta na ponta — avisar e melhor que o silencio que fez o
            # Jesue achar que o botao estava quebrado.
            ui.notificar(f'"{nome}" já está na ponta da lista.', 'neutro')
            return no_update, no_update

    return {'ocultos': ocultos, 'ordem': ordem}, 'Alterado — falta salvar.'


@app.callback(
    [Output({'type': 'personalizar-linha', 'slug': slug}, 'style') for slug in _SLUGS_PERSONALIZAVEIS],
    [Output({'type': 'personalizar-olho', 'slug': slug}, 'children') for slug in _SLUGS_PERSONALIZAVEIS],
    [Output({'type': 'personalizar-nome', 'slug': slug}, 'style') for slug in _SLUGS_PERSONALIZAVEIS],
    [Output({'type': 'personalizar-chip', 'slug': slug}, 'children') for slug in _SLUGS_PERSONALIZAVEIS],
    Input('store-dashboard-layout', 'data'),
)
def refletir_layout_nos_controles(layout):
    """Espelha o store nas 7 linhas do painel.

    O detalhe que faz esta feature existir sem recriar nada: a REORDENACAO
    e feita pela propriedade CSS `order` do flexbox. A linha nunca sai do
    DOM nem troca de lugar na arvore React — so muda um numero no `style`.
    E por isso que os botoes dentro dela podem ser estaticos e imunes ao
    reset de `n_clicks`.

    O olho tambem so troca o ICONE (`children` do ActionIcon), nunca o
    ActionIcon inteiro — mesmo raciocinio."""
    cfg = _layout_efetivo(layout)
    ocultos = set(cfg.get('ocultos') or [])
    ordem = _ordenar_blocos(_SLUGS_PERSONALIZAVEIS, list(cfg.get('ordem') or []), [])
    posicao = {slug: i for i, slug in enumerate(ordem)}

    estilos, icones, nomes, chips = [], [], [], []
    for slug in _SLUGS_PERSONALIZAVEIS:
        escondido = slug in ocultos
        # Feedback FORTE de propósito (2026-08-26). A 1ª versão marcava o
        # estado escondido só com `opacity: 0.45` — e o Jesué reportou
        # "clico e não acontece nada". Estava funcionando; o que faltava era
        # perceber. O bloco afetado fica dezenas de linhas ABAIXO da dobra,
        # então a única pista visível era um clarão sutil numa linha. Agora
        # a linha inteira muda de fundo, o nome fica riscado e aparece um
        # chip "oculto" — mais um toast, que é impossível de não ver.
        estilos.append({
            'display': 'flex', 'alignItems': 'center', 'gap': '8px',
            'padding': '6px 10px', 'borderRadius': '8px',
            'border': f'1px solid {C["border"]}', 'marginBottom': '6px',
            'order': posicao.get(slug, 99),
            'background': ui._tinta('neutro', 0.10) if escondido else 'transparent',
        })
        icones.append(DashIconify(icon='tabler:eye-off' if escondido else 'tabler:eye', width=16))
        nomes.append({'flex': '1',
                       'textDecoration': 'line-through' if escondido else 'none',
                       'opacity': '0.55' if escondido else '1'})
        chips.append(ui.badge_status('oculto', 'neutro') if escondido else None)
    return (*estilos, *icones, *nomes, *chips)


@app.callback(
    Output('personalizar-status', 'children'),
    Input('btn-personalizar-salvar', 'n_clicks'),
    State('store-dashboard-layout', 'data'),
    prevent_initial_call=True,
)
def salvar_layout_dashboard(n_clicks, layout):
    """Persiste em `config_operacional`. Retorna False quando a trava esta
    ocupada — mesmo contrato dos outros `definir_*` do modulo."""
    if not n_clicks:
        return no_update
    cfg = _layout_efetivo(layout)
    ok = config_operacional.definir_dashboard_layout(
        ocultos=list(cfg.get('ocultos') or []),
        ordem=list(cfg.get('ordem') or []))
    if ok:
        ui.notificar('Layout do dashboard salvo.', 'positivo', titulo='Salvo')
        return 'Salvo.'
    ui.notificar('Nao consegui salvar o layout agora — tente de novo.', 'negativo',
                 titulo='Falha ao salvar')
    return 'Ocupado — tente de novo.'


@app.callback(
    Output('diario-blocos-coluna-esq', 'children'),
    Output('diario-blocos-coluna-dir', 'children'),
    Output('diario-blocos-alltime', 'children'),
    Output('store-blocos-assinatura', 'data'),
    Input('store-tema', 'data'),
    Input('store-aba-ativa', 'data'),
    Input('store-dashboard-layout', 'data'),
    State('store-blocos-assinatura', 'data'),
)
def atualizar_blocos_alltime(tema_atual, aba_ativa, layout, assinatura_anterior):
    """Preenche os 3 containers de blocos ALL-TIME do painel-dashboard
    (2026-08-25, Fase 1.5 do upgrade de UX/performance).

    Corrige um bug real: esses blocos eram montados dentro do `app.layout`
    ESTATICO e ficavam como IRMAOS de `diario-resto-periodo-conteudo`, nao
    filhos — nenhuma callback os alcancava. Resultado: dado congelado no
    instante do start do processo, e figuras Plotly presas ao `tema`
    capturado no import (nunca trocavam de cor no toggle claro/escuro).

    Dispara em 2 situacoes, nao em polling:
      - `store-tema` muda      -> re-tematiza na hora (era o bug visivel);
      - `store-aba-ativa` muda -> ao ENTRAR no Dashboard, refaz o calculo,
        entao o dado nunca fica mais velho que a ultima navegacao.

    O gate por painel e obrigatorio: sem ele, todo clique de menu (Quant
    Lab, Backtesting, Config...) pagaria os ~305 ms de recalculo pra
    preencher algo invisivel.

    ATENCAO ao mexer: nao ha nenhum elemento CLICAVEL dentro destes 3
    containers hoje. Se algum dia entrar um botao aqui, ele nao pode ser
    recriado por uma callback que ele mesmo dispara — e a armadilha de
    `n_clicks` documentada no CLAUDE.md."""
    if aba_ativa != 'dashboard':
        return no_update, no_update, no_update, no_update

    # Short-circuit por assinatura (2026-08-26) — CORRECAO DE REGRESSAO que
    # eu mesmo introduzi na Fase 1.5.
    #
    # Ao tirar estes 8 blocos do layout estatico, eles passaram a ser
    # reconstruidos por callback disparada em `store-aba-ativa`. Efeito
    # colateral nao previsto: TODO retorno ao Dashboard pagava ~305 ms de
    # recalculo + o render de ~1.400 componentes, no caminho critico do
    # clique de menu. O Jesue reportou "a navegacao no menu esta lenta" —
    # estava certo, e a causa era esta.
    #
    # A assinatura cobre as 3 coisas que REALMENTE mudam o conteudo: tema,
    # preferencia de layout, e o mtime do parquet do diario (ou seja, trade
    # novo). Voltar pro Dashboard sem nenhuma delas ter mudado agora custa
    # `no_update` — o mesmo padrao de signature-diffing ja usado no trio de
    # 6s do Diario (ver PENDENCIAS 2026-08-19).
    try:
        caminho = persistencia._caminho_diario()
        marca_dados = caminho.stat().st_mtime if caminho.exists() else 0
    except Exception:
        marca_dados = 0
    assinatura = json.dumps([tema_atual, layout, marca_dados], sort_keys=True, default=str)
    # A comparacao e contra o STORE (por aba), nunca contra estado de
    # modulo: `assinatura_anterior` e None numa aba recem-carregada, entao
    # o primeiro render SEMPRE acontece.
    if assinatura_anterior == assinatura:
        return no_update, no_update, no_update, no_update

    esquerda, direita, alltime = _blocos_alltime(tema_atual or 'light', layout)
    return esquerda, direita, alltime, assinatura



# Output mudou de `store-diario-sub-aba` (Store do FILHO) pra
# `store-aba-ativa` (Store do PAI) + um novo `store-historico-filtro-
# data-calendario` — a Estatística (Dashboard) e o Histórico agora vivem
# em PROCESSOS Dash diferentes (rollout TradeZella, 2026-07-31), então uma
# única callback Python não pode mais escrever direto nos dois; o
# clientside_callback da ponte de seção (perto de `atualizar_painel_
# principal`) repassa a data pro iframe via postMessage.
@app.callback(
    Output('store-aba-ativa', 'data', allow_duplicate=True),
    Output('store-historico-filtro-data-calendario', 'data'),
    Input({'type': 'diario-cal-dia', 'index': ALL}, 'n_clicks'),
    prevent_initial_call=True,
)
def clicar_dia_calendario(n_clicks_lista):
    ctx = callback_context
    if not ctx.triggered or not any(n_clicks_lista or []):
        return no_update, no_update
    prop_id = ctx.triggered[0]['prop_id'].rsplit('.', 1)[0]
    componente_id = json.loads(prop_id)
    return 'historico', componente_id['index']


# =============================================================================
# MAIN
# =============================================================================

if __name__ == '__main__':
    # Diário de Trade roda em processo próprio (embutido via <iframe> no
    # painel 'painel-diario' acima) — lança automaticamente se ainda não
    # estiver de pé. Idempotente: não duplica se já tiver subido.
    gp.garantir_processo_filho(8053, 'diario_app_classico.py', str(Path(__file__).parent))

    # Sync da 2ª conta MT5 ("Conta 2" — uso atual: Copa BTG 2026, mas o
    # identificador é genérico de propósito, ver cabeçalho de
    # `mt5_sync_conta2.py`) — processo separado por precisar da sua
    # PRÓPRIA conexão IPC MT5. Lançado sempre (idempotente, mesmo padrão
    # do Diário) — fica em espera sozinho enquanto
    # `config_operacional.mt5_conta2_sync_ativo()` estiver desligado ou o
    # caminho do 2º terminal não estiver configurado ainda.
    gp.garantir_processo_filho(8054, 'mt5_sync_conta2.py', str(Path(__file__).parent))

    print("=" * 60)
    print("  SUPER QUANT — Anticovardia")
    print("  Abrindo em: http://127.0.0.1:8050")
    print("=" * 60)
    app.run(debug=False, host='127.0.0.1', port=8050, threaded=True)
