# =============================================================================
# ctrader_sync_worker.py — processo filho dedicado à conexão cTrader
# =============================================================================
# Troca de conta Real/Demo via UI (2026-08-18) — a conexão persistente Open
# API (antes uma thread dentro de `dashboard.py`,
# `_iniciar_ctrader_sync_persistente`) precisou virar um PROCESSO separado
# porque o reactor do Twisted só roda 1x por processo inteiro
# (`ReactorNotRestartable`, já documentado em `ctrader_openapi_loader.py`)
# — trocar de conta ao vivo sem reiniciar `dashboard.py` inteiro exige
# matar+relançar ESTE processo (processo novo = reactor novo). O gatilho de
# "matar" vem da ação explícita "Tornar ativa" na UI (`diario_app_
# classico.py`, `contas_ativos.ativar_conta`) e, como rede de segurança,
# de um auto-check periódico aqui dentro (`_verificar_conta_ainda_ativa`).
#
# `dashboard.py` não sobe mais essa thread — só um supervisor leve
# (`gp.garantir_processo_filho(PORTA_MARCADOR, 'ctrader_sync_worker.py', ...)`
# via `dcc.Interval`, mesmo padrão já usado pro `diario_app_classico.py`)
# que garante este processo rodando, relançando sozinho sempre que ele se
# encerrar (troca de conta, credenciais ausentes na inicialização, etc.).
#
# Diferente de `diario_app_classico.py` (servidor HTTP de verdade): este
# processo não serve nada — abre um socket TCP trivial na porta marcadora só
# pra `gerenciador_processos.porta_ocupada()` reconhecer "já está rodando"
# sem precisar modificar aquele módulo genérico pra um caso que não fala
# HTTP. Escreve DIRETO nos parquets já lock-protegidos (mesmo padrão de
# `dashboard.py` antes de mover pra cá) — nenhuma comunicação de volta pro
# processo pai é necessária pra deals/posições/status, SÓ pra cotação ao
# vivo (bid/ask do Quant Lab), que usa um relay JSON leve (ver
# `ctrader_openapi_loader.salvar_cotacao_live`/`carregar_cotacao_live`).
# =============================================================================

import logging
import queue
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

# Mesmo logger NOMEADO que `dashboard.py` usa, mas ARQUIVO PRÓPRIO desde
# 2026-09-06 (achado 05 da varredura). Até então os dois processos abriam o
# mesmo `log_sync_posicoes.log` em append, de propósito — a ideia era ter um
# lugar só pra diagnosticar (ver `[[project_incidente_onedrive_sync_travado]]`).
# O que a varredura mostrou é que o preço disso é alto demais: o arquivo
# chegou a **244,4 MB** e não dá pra rotacionar arquivo aberto por dois
# processos no Windows (o rename falha enquanto o outro segura o handle).
# Agora o worker escreve em `log_sync_ctrader_worker.log`, com teto e
# backups. Quem for diagnosticar olha os dois arquivos irmãos — o nome diz
# qual processo é, o que antes não dava pra saber pela linha.
import log_execucao

log_sync_posicoes = logging.getLogger('sync_posicoes')
log_sync_posicoes.setLevel(logging.ERROR)
log_sync_posicoes.propagate = False
if not log_sync_posicoes.handlers:
    log_sync_posicoes.addHandler(
        log_execucao.handler_rotativo(Path(__file__).parent / 'log_sync_ctrader_worker.log'))
log_execucao.deduplicar_avisos()

import config_backtest as cfg
import config_operacional
import contas_ativos
import credenciais_ctrader as cred
import ctrader_openapi_loader
import diario_trade as dt
import gerenciador_processos as gp
import persistencia

PORTA_MARCADOR = 8090
PORTA_PAI = 8050  # dashboard.py — heartbeat de auto-encerramento, mesmo padrão de diario_app_classico.py

_fila_deals: queue.Queue = queue.Queue()
_fila_ticks: queue.Queue = queue.Queue()
_lock = threading.Lock()
_estado = {
    'ultimo_snapshot': None,
    'ultimo_preco': {},        # {ativo: {'bid','ask','atualizado_em'}}
    'sincronizando': False,
}


def _abrir_marcador() -> socket.socket:
    """Socket TCP trivial — só existe pra `gerenciador_processos.
    porta_ocupada(PORTA_MARCADOR)` do processo pai reconhecer "já tem um
    worker rodando" sem precisar HTTP. Aberto ANTES de qualquer resolução
    de credencial — mesmo sem conta cTrader ativa (worker ocioso), o
    marcador precisa existir, senão o supervisor tentaria relançar um 2º
    processo em cima deste.

    BUG REAL (2026-08-18, achado no primeiro cutover ao vivo): a versão
    original fazia `listen(1)` e nunca chamava `accept()` — a PRIMEIRA
    checagem de `porta_ocupada()` (que só faz `connect()` e fecha) enchia
    o backlog de 1 vaga; toda checagem SEGUINTE do supervisor (a cada
    15s) tomava "connection refused" (fila cheia) e `porta_ocupada()`
    devolvia `False` — o supervisor lançava um worker NOVO a cada ciclo,
    pra sempre (15 processos simultâneos em ~4 minutos antes de isso ser
    notado e corrigido, todos tentando conectar na MESMA conta cTrader
    real). Corrigido com uma thread dedicada que fica em loop aceitando E
    FECHANDO cada conexão de verificação — o backlog nunca enche."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('127.0.0.1', PORTA_MARCADOR))
    s.listen(5)

    def _aceitar_para_sempre():
        while True:
            try:
                conexao, _ = s.accept()
                conexao.close()
            except OSError:
                return  # socket fechado (processo encerrando) — sai limpo

    threading.Thread(target=_aceitar_para_sempre, daemon=True).start()
    return s


def _resolver_conta_ativa() -> tuple[int | None, int | None]:
    """(id_conta, ctid) da conta cTrader ativa agora, ou (None, None) se
    nenhuma. Usado no startup E pelo watchdog periódico — mesma função,
    pra nunca divergir entre os dois pontos de checagem."""
    df = contas_ativos.listar_contas(corretora="cTrader", somente_ativas=True)
    if df.empty:
        return None, None
    linha = df.iloc[0]
    ctid = linha.get("ctid_trader_account_id")
    if ctid is None or ctid != ctid:  # NaN check sem precisar de pandas aqui
        return int(linha["id"]), None
    return int(linha["id"]), int(ctid)


def _verificar_conta_ainda_ativa(id_conta_inicial: int, ctid_inicial: int) -> None:
    """Thread dedicada (nunca dentro do reactor) — checa a cada 20s se a
    conta cTrader ativa continua sendo a mesma que este processo resolveu
    no startup. Rede de segurança: a ação "Tornar ativa" da UI já mata
    este processo explicitamente (ver `contas_ativos.ativar_conta` +
    `diario_app_classico.py`) — isto aqui cobre qualquer caminho que mude
    a conta ativa sem passar por lá."""
    from twisted.internet import reactor
    while True:
        time.sleep(20.0)
        id_atual, ctid_atual = _resolver_conta_ativa()
        if id_atual != id_conta_inicial or ctid_atual != ctid_inicial:
            log_sync_posicoes.error(
                f'ctrader_sync_worker: conta ativa mudou (era conta_id={id_conta_inicial}/'
                f'ctid={ctid_inicial}, agora conta_id={id_atual}/ctid={ctid_atual}) — encerrando '
                f'pra o supervisor relançar com a conta nova.'
            )
            if reactor.running:
                reactor.callFromThread(reactor.stop)
            return


def _ao_receber_deal(linha: dict) -> None:
    """Callback da thread do reactor — zero I/O aqui (mesma disciplina de
    `dashboard.py` antes desta migração)."""
    _fila_deals.put(linha)


# =============================================================================
# ALLOWLIST DE PERSISTÊNCIA DE TICK (2026-09-06 — achado 03 da varredura)
# =============================================================================
# `_assinar_cotacoes` (ctrader_openapi_loader) assina spot de TODOS os símbolos
# da corretora — de propósito, porque a COTAÇÃO em memória é barata e serve pra
# qualquer instrumento que apareça numa posição. O problema era que o tick de
# todos eles também ia pro DISCO: 1.071 pastas em `data/base_processada/ticks/`
# e 1,3 GB, com ZECUSD, HYPEUSD, TAOUSD, GBPTRY, XAUJPY... contra os 4 ativos
# que o sistema realmente usa. E `persistencia.apensar_ticks_periodo` LÊ o
# arquivo do dia inteiro, concatena, deduplica, ordena e REESCREVE tudo a cada
# lote — quadrático, numa pasta sincronizada pelo OneDrive. É o principal
# suspeito dos incidentes já registrados de `ArrowInvalid` (parquet truncado) e
# `PermissionError` do OneDrive.
#
# A função que resolve isso já existia e nunca era chamada:
# `contas_ativos.ativos_com_tick_persistencia()` (hoje EURUSD/WDO/WIN/XAUUSD).
#
# TTL porque ela lê um Parquet (~0,3 ms quente, ~46 ms frio) e este filtro roda
# no caminho de CADA tick — em mercado ativo são milhares por segundo, na
# thread do reactor, onde a disciplina do arquivo é "zero I/O".

_TTL_ALLOWLIST_TICK_SEGUNDOS = 60.0
_allowlist_tick = {'ativos': None, 'lido_em': 0.0}
_lock_allowlist_tick = threading.Lock()
_ultimo_flush_tick = 0.0


def _ativos_para_persistir_tick() -> set:
    """Allowlist com TTL. Numa falha de leitura mantém a lista anterior e NÃO
    atualiza o carimbo (a próxima chamada tenta de novo na hora, sem esperar o
    TTL). Sem lista anterior devolve vazio — perder alguns ticks de um ciclo é
    melhor que voltar a gravar 1.071 símbolos."""
    agora = time.monotonic()
    with _lock_allowlist_tick:
        atual = _allowlist_tick['ativos']
        if atual is not None and agora - _allowlist_tick['lido_em'] < _TTL_ALLOWLIST_TICK_SEGUNDOS:
            return atual
    try:
        novos = set(contas_ativos.ativos_com_tick_persistencia())
    except Exception:
        log_sync_posicoes.exception('Falha ao ler allowlist de tick — mantendo a anterior')
        with _lock_allowlist_tick:
            return _allowlist_tick['ativos'] or set()
    with _lock_allowlist_tick:
        _allowlist_tick['ativos'] = novos
        _allowlist_tick['lido_em'] = agora
        return novos


def _ao_receber_tick(ativo: str, bid, ask, momento) -> None:
    # Filtra ANTES da fila (e não só no dreno) pra não acumular na memória o
    # tick de ~1.000 símbolos que seriam descartados 3s depois. A COTAÇÃO
    # desses símbolos continua chegando normalmente por `_ao_receber_cotacao`
    # — este filtro é só sobre o que vai pro disco.
    if ativo not in _ativos_para_persistir_tick():
        return
    _fila_ticks.put({'ativo': ativo, 'bid': bid, 'ask': ask, 'momento': momento})


def _ao_receber_snapshot(df) -> None:
    with _lock:
        _estado['ultimo_snapshot'] = df


def _ao_receber_cotacao(ativo: str, bid, ask) -> None:
    """Só atualiza o dict em memória — a persistência pro relay JSON
    (`ctrader_openapi_loader.salvar_cotacao_live`) é FEITA PELA THREAD DE
    SYNC (a cada ~3s), nunca aqui dentro: um `os.replace()` a cada tick de
    cotação (podem ser vários por segundo em mercado ativo) seria I/O
    bloqueante demais pra rodar na thread do reactor."""
    with _lock:
        anterior = _estado['ultimo_preco'].get(ativo, {})
        _estado['ultimo_preco'][ativo] = {
            'bid': bid if bid is not None else anterior.get('bid'),
            'ask': ask if ask is not None else anterior.get('ask'),
            'atualizado_em': datetime.now(),
        }


def _ao_receber_status(dados: dict) -> None:
    """Escrita direta em disco DENTRO da thread do reactor — mesma
    tolerância já aceita antes em `dashboard.py` (upsert de 1 linha
    protegido por `lock_status_conexao`, cadência de 30s, nunca trava por
    muito tempo)."""
    try:
        id_conta = contas_ativos.resolver_conta_legado("cTrader")
        if id_conta is not None:
            persistencia.salvar_status_conexao_conta(id_conta, dados)
    except Exception:
        log_sync_posicoes.exception('Falha ao salvar status de conexão cTrader (worker)')


def _drenar_ticks() -> None:
    """Mesma lógica de `dashboard._drenar_ticks_ctrader` — copiada aqui
    (não importada de `dashboard.py` de propósito: este processo não deve
    depender do módulo do Dash app, que traz consigo o app inteiro e o
    import de `MetaTrader5`/afins)."""
    # Gravação de tick DESACOPLADA do ciclo de 3s (2026-09-06, achado 03):
    # `apensar_ticks_periodo` reescreve o arquivo do dia INTEIRO a cada lote,
    # então o custo depende do tamanho do ARQUIVO, não do lote — juntar 10
    # ciclos num só sai praticamente pelo mesmo preço e reescreve 10x menos.
    # Posição/deal seguem a cada 3s (isso aqui é só o tick).
    global _ultimo_flush_tick
    agora = time.monotonic()
    fila_cheia = _fila_ticks.qsize() >= cfg.TICK_FLUSH_MAX_ACUMULADO
    if not fila_cheia and agora - _ultimo_flush_tick < cfg.TICK_FLUSH_INTERVALO_SEGUNDOS:
        return
    _ultimo_flush_tick = agora

    ticks_acumulados = []
    while True:
        try:
            ticks_acumulados.append(_fila_ticks.get_nowait())
        except queue.Empty:
            break
    if not ticks_acumulados:
        return
    import pandas as pd
    df = pd.DataFrame(ticks_acumulados)
    permitidos = _ativos_para_persistir_tick()
    for ativo, grupo in df.groupby('ativo'):
        # Guarda de contrato: `_ao_receber_tick` já filtra na entrada da fila,
        # mas quem escrever direto na fila um dia não pode furar a allowlist —
        # é ela que separa "4 ativos" de "1.071 pastas no disco".
        if ativo not in permitidos:
            continue
        preco = grupo[['bid', 'ask']].mean(axis=1, skipna=True)
        linha = pd.DataFrame({
            'datetime': grupo['momento'].values,
            'price': preco.values,
            'volume_ticks': pd.NA,
            'agressor': 'indefinido',
            'flags': pd.NA,
            'bid': grupo['bid'].values,
            'ask': grupo['ask'].values,
        })
        try:
            persistencia.apensar_ticks_periodo(ativo, linha)
        except Exception:
            log_sync_posicoes.exception(f'Falha ao persistir tick ao vivo cTrader ({ativo})')


def _sincronizar_ciclo() -> None:
    """Um ciclo do drain+sync — mesma lógica de
    `dashboard._sincronizar_ctrader_background`, adaptada de "disparada
    por callback do Dash" pra "chamada por um loop com `time.sleep`"
    (este processo não tem `dcc.Interval`). Inclui o relay de cotação
    (novo — não existia na versão de `dashboard.py`, necessário só porque
    agora são processos diferentes)."""
    with _lock:
        _estado['sincronizando'] = True
    try:
        _drenar_ticks()

        with _lock:
            precos_para_relay = dict(_estado['ultimo_preco'])
        if precos_para_relay:
            try:
                ctrader_openapi_loader.salvar_cotacao_live(precos_para_relay)
            except Exception:
                log_sync_posicoes.exception('Falha ao gravar relay de cotação ao vivo')

        deals_acumulados = []
        while True:
            try:
                deals_acumulados.append(_fila_deals.get_nowait())
            except queue.Empty:
                break
        import pandas as pd
        df_deals = pd.DataFrame(deals_acumulados, columns=ctrader_openapi_loader.COLUNAS_DEALS_CTRADER) \
            if deals_acumulados else None
        with _lock:
            df_snapshot = _estado['ultimo_snapshot']
        persistiu = False
        try:
            resultado = dt.sincronizar_posicoes_ctrader(df_snapshot, df_deals)
            persistiu = resultado is not None
        except Exception:
            log_sync_posicoes.exception('Falha em sincronizar_posicoes_ctrader (worker)')
        if deals_acumulados and not persistiu:
            for linha in deals_acumulados:
                _fila_deals.put(linha)
    finally:
        with _lock:
            _estado['sincronizando'] = False


def _loop_sincronizacao() -> None:
    """Substitui o `dcc.Interval(3000)` de `dashboard.py` — este processo
    não tem servidor Dash, então o próprio loop com `sleep` é o
    "intervalo". Mesma dupla-trava de sempre (`config_operacional.
    ctrader_sync_ativo()` E não já sincronizando)."""
    while True:
        time.sleep(3.0)
        if config_operacional.ctrader_sync_ativo() and not _estado['sincronizando']:
            _sincronizar_ciclo()


def main() -> None:
    marcador = _abrir_marcador()
    gp.iniciar_monitor_processo_pai(PORTA_PAI)
    try:
        id_conta, ctid = _resolver_conta_ativa()
        if ctid is None:
            log_sync_posicoes.error(
                'ctrader_sync_worker: nenhuma conta cTrader ativa com ctid_trader_account_id '
                'configurado — processo sobe ocioso (marcador de vida aberto, sem conexão). '
                'Relançado automaticamente pelo supervisor quando isso mudar.'
            )
            threading.Event().wait()
            return

        credenciais = cred.CTRADER_OPENAPI_CONTAS.get(ctid)
        if not credenciais:
            log_sync_posicoes.error(
                f'ctrader_sync_worker: conta cTrader ativa (ctid={ctid}) não tem entrada em '
                'CTRADER_OPENAPI_CONTAS — credenciais Sandbox ainda não geradas pra essa conta. '
                'Processo sobe ocioso.'
            )
            threading.Event().wait()
            return
        cred.CTRADER_OPENAPI = credenciais

        threading.Thread(target=_loop_sincronizacao, daemon=True).start()
        threading.Thread(target=_verificar_conta_ainda_ativa, args=(id_conta, ctid), daemon=True).start()

        ctrader_openapi_loader.escutar_execucoes(
            ao_receber_evento=_ao_receber_deal,
            ao_receber_snapshot=_ao_receber_snapshot,
            ao_receber_cotacao=_ao_receber_cotacao,
            deve_estar_ativo=config_operacional.ctrader_sync_ativo,
            ao_receber_status=_ao_receber_status,
            ao_receber_tick=_ao_receber_tick,
        )
    except Exception:
        log_sync_posicoes.exception('ctrader_sync_worker: encerrou de forma inesperada')
    finally:
        marcador.close()
    sys.exit(0)


if __name__ == '__main__':
    main()
