# =============================================================================
# mt5_sync_conta2.py — sync ao vivo da 2ª conta MT5 ("Conta 2")
# =============================================================================
# Processo Python SEPARADO de `dashboard.py` — não uma thread. O pacote
# `MetaTrader5` só mantém 1 conexão IPC por PROCESSO (extensão C, estado
# global), e `dashboard.py` já é dono da conexão com a conta MT5 real. Pra
# ter a conta real e esta 2ª conta (mesma corretora/broker, login
# diferente) conectadas ao MESMO TEMPO, ela precisa da sua PRÓPRIA conexão
# MT5, e isso só é possível vindo de um processo diferente — daí este
# script existir, em vez de mais uma thread dentro de `dashboard.py`.
#
# Identificador genérico DE PROPÓSITO — uso ATUAL (2026-08-18): a conta
# simuladora da Copa BTG 2026 (competição de 30 dias, ranking financeiro).
# Mas o login MT5 desta 2ª instalação sobrevive à competição e pode servir
# outro propósito depois; "Copa BTG 2026" é só o nome da CARTEIRA (front-
# end) que aponta pra ela hoje, nunca o identificador técnico do script/
# conta/corretora (ver `diario_trade.CONTA_MT5_CONTA2`).
#
# Pré-requisito de infraestrutura (fora do controle deste script): uma 2ª
# instalação do terminal MT5, em pasta separada da instalação usada pela
# conta real (evita conflito de sessão/data-folder), logada com as
# credenciais desejadas. O caminho do `terminal64.exe` dessa 2ª instalação
# vai em `CAMINHO_TERMINAL` abaixo.
#
# Ciclo de vida: lançado por `dashboard.py` na subida via
# `gerenciador_processos.garantir_processo_filho` (mesmo mecanismo que já
# sobe `diario_app_classico.py`), idempotente por porta. Se encerra sozinho
# quando `dashboard.py` (porta 8050) para de responder — ver
# `gerenciador_processos.py`. Controlado por
# `config_operacional.mt5_conta2_sync_ativo()`: desligado por padrão até o
# Jesué confirmar (2º terminal instalado e logado) que quer ligar.
# =============================================================================

import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import logging

log = logging.getLogger('sync_mt5_conta2')
log.setLevel(logging.INFO)
log.propagate = False
if not log.handlers:
    _handler = logging.FileHandler(str(Path(__file__).parent / 'log_sync_mt5_conta2.log'), encoding='utf-8')
    _handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.addHandler(_handler)

import config_operacional
import contas_ativos
import diario_trade
import gerenciador_processos as gp
import mt5_loader
import persistencia

PORTA_PROPRIA = 8054
PORTA_PAI = 8050  # dashboard.py

# Caminho do `terminal64.exe` da 2ª instalação MT5 ("Conta 2") —
# instância separada criada pelo Jesué em 2026-08-18 ("MetaTrader 5 -
# Conta 2"), ainda sem login (conta liberada pelo BTG depois). O sync só
# roda de verdade quando `config_operacional.mt5_conta2_sync_ativo()`
# estiver ligado (default False) — preencher o caminho aqui não ativa
# nada sozinho.
CAMINHO_TERMINAL: str | None = r"C:\Program Files\MetaTrader 5 - Conta 2\terminal64.exe"

INTERVALO_ATIVO_S = 3
INTERVALO_INATIVO_S = 15  # sync desligado, ou terminal ainda não configurado


class _HandlerSaude(BaseHTTPRequestHandler):
    """Servidor mínimo só pra checagem de idempotência de
    `gerenciador_processos.garantir_processo_filho` (que detecta "já
    rodando" via socket na porta) — mesmo mecanismo já usado pra
    `diario_app_classico.py`/`diario_app_98.py`, aqui num script sem UI
    Dash nenhuma. Bônus: endpoint `/status` dá um health-check simples."""

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        ativo = config_operacional.mt5_conta2_sync_ativo()
        corpo = (
            f'{{"ok": true, "sync_ativo": {str(ativo).lower()}, '
            f'"terminal_configurado": {str(CAMINHO_TERMINAL is not None).lower()}}}'
        )
        self.wfile.write(corpo.encode('utf-8'))

    def log_message(self, format, *args):
        pass  # silencia o log padrão do http.server (iria pro stderr)


def _iniciar_servidor_saude():
    servidor = HTTPServer(('127.0.0.1', PORTA_PROPRIA), _HandlerSaude)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()


def _ciclo_sync():
    """1 iteração completa: conecta no 2º terminal, resolve/registra a
    Conta 2 (mesmo sinal de fato `trade_mode` que a conta real já usa),
    busca posições abertas e sincroniza — mesmo desenho de
    `dashboard.py::_sincronizar_posicoes_background`, mas escrevendo com a
    tag `diario_trade.CONTA_MT5_CONTA2` em vez de `"MT5"`."""
    mt5_loader.conectar(path=CAMINHO_TERMINAL)

    conta = mt5_loader.obter_info_conta()
    tipo_conta = mt5_loader.tipo_conta_atual()
    if conta and tipo_conta is not None:
        contas_ativos.resolver_ou_registrar_conta_ativa(
            corretora=diario_trade.CONTA_MT5_CONTA2,
            identificador_login=str(conta.get('login')),
            tipo_conta_detectado=tipo_conta,
            tipo_execucao=contas_ativos.TIPO_EXECUCAO_HEDGING,
            nome_exibicao_sugerido=f"MT5 Conta 2 {conta.get('login')} ({conta.get('servidor')})",
            forcar_tipo_conta=True,
        )

    df_pos = mt5_loader.buscar_posicoes_abertas()
    diario_trade.sincronizar_posicoes_abertas_mt5_conta2(df_pos)


def loop_principal():
    log.info('Loop de sync MT5 Conta 2 iniciado (pid %s).', os.getpid())
    while True:
        try:
            if not config_operacional.mt5_conta2_sync_ativo():
                time.sleep(INTERVALO_INATIVO_S)
                continue
            if CAMINHO_TERMINAL is None:
                # Sync ligado mas sem terminal configurado ainda — nada a
                # fazer além de esperar (evita bater `mt5.initialize()` à
                # toa a cada ciclo enquanto a infra não existe).
                time.sleep(INTERVALO_INATIVO_S)
                continue
            _ciclo_sync()
            time.sleep(INTERVALO_ATIVO_S)
        except Exception:
            # Mesma filosofia de robustez do resto do projeto (ver
            # `dashboard.py::_sincronizar_posicoes_background`): uma falha
            # de 1 ciclo nunca derruba o loop inteiro, só loga e tenta de
            # novo no próximo ciclo.
            log.exception('Falha no ciclo de sync MT5 Conta 2')
            time.sleep(INTERVALO_ATIVO_S)


if __name__ == '__main__':
    _iniciar_servidor_saude()
    gp.iniciar_monitor_processo_pai(PORTA_PAI)
    print("=" * 60)
    print("  Sync MT5 Conta 2 — processo separado (porta 8054)")
    print("=" * 60)
    loop_principal()
