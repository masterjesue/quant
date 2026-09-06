# -*- coding: utf-8 -*-
"""
teste_mt5_circuit_breaker.py — o breaker de IPC do `mt5_loader` (2026-09-06)

Contexto (varredura de performance de 2026-09-06): com o IPC do MT5 caído,
cada chamada falha custava ~5,45 s porque o "circuit breaker" antigo nunca
ABRIA — ele só reconectava (`mt5.shutdown()` + `conectar()` + `sleep(1)`) uma
vez POR TENTATIVA, pra sempre. Como `MetaTrader5` é extensão C que não libera
o GIL, isso congelava o processo Python INTEIRO: callbacks que nem tocam em
MT5 mediam 6 s.

Este teste NÃO toca no MT5 real nem em nada em disco — troca `mt5_loader.mt5`
por um dublê e mede comportamento/tempo. Roda em qualquer máquina, com ou sem
terminal aberto.

    python testes/teste_mt5_circuit_breaker.py
"""
import sys
import time
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config_backtest as cfg
import mt5_loader

falhas = []


def checar(condicao, descricao, detalhe=""):
    if condicao:
        print(f"  OK   {descricao}")
    else:
        print(f"  FALHA {descricao}" + (f"  ->  {detalhe}" if detalhe else ""))
        falhas.append(descricao)


class MT5Duble:
    """Dublê da extensão C. Conta chamadas e finge o erro que pedirmos."""

    def __init__(self, erro=(-10004, "No IPC connection")):
        self.erro = erro
        self.n_shutdown = 0
        self.n_initialize = 0
        self.lock = threading.Lock()

    def last_error(self):
        return self.erro

    def shutdown(self):
        with self.lock:
            self.n_shutdown += 1

    def initialize(self, *a, **k):
        with self.lock:
            self.n_initialize += 1
        return True

    def terminal_info(self):
        class T:
            build = 9999
        return T()


def resetar(duble):
    """Zera o estado de módulo do breaker entre cenários."""
    mt5_loader.mt5 = duble
    mt5_loader._ipc_falhas_seguidas = 0
    mt5_loader._ipc_pausado_ate = 0.0
    mt5_loader._ipc_pausa_atual = 0.0
    mt5_loader._ipc_ultima_reconexao = 0.0
    mt5_loader._ultimo_log_conexao = time.time()  # silencia o print de conexão
    mt5_loader._log_por_erro.clear()


# =============================================================================
print("=" * 70)
print("  TESTE 1 — o breaker ABRE e para de custar tempo")
print("=" * 70)

duble = MT5Duble()
resetar(duble)
sempre_falha = lambda: None

t0 = time.perf_counter()
for _ in range(cfg.IPC_FALHAS_PARA_PAUSAR):
    mt5_loader._com_retry(sempre_falha)
custo_abrindo = time.perf_counter() - t0

checar(mt5_loader.ipc_em_pausa(),
       f"apos {cfg.IPC_FALHAS_PARA_PAUSAR} falhas seguidas o breaker esta ABERTO",
       f"estado={mt5_loader.estado_ipc()}")

chamadas_antes = duble.n_initialize
t0 = time.perf_counter()
for _ in range(50):
    r = mt5_loader._com_retry(sempre_falha)
custo_pausado = time.perf_counter() - t0

checar(r is None, "com o breaker aberto a chamada devolve None")
checar(duble.n_initialize == chamadas_antes,
       "com o breaker aberto NAO ha nenhuma reconexao nova",
       f"{duble.n_initialize - chamadas_antes} reconexoes")
checar(custo_pausado < 0.05,
       f"50 chamadas com o breaker aberto custam ~0s (medido {custo_pausado*1000:.1f} ms)",
       f"{custo_pausado:.2f}s")
print(f"       [info] abrir o breaker custou {custo_abrindo:.2f}s; "
       f"as 50 chamadas seguintes, {custo_pausado*1000:.1f} ms")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 2 — no maximo UMA reconexao por chamada")
print("=" * 70)

duble = MT5Duble()
resetar(duble)
mt5_loader._com_retry(sempre_falha)

checar(duble.n_initialize <= 1,
       "uma chamada falha dispara no maximo 1 reconexao (antes eram 3)",
       f"{duble.n_initialize} reconexoes")
checar(duble.n_shutdown == duble.n_initialize,
       "todo shutdown() foi seguido de um initialize()",
       f"shutdown={duble.n_shutdown} initialize={duble.n_initialize}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 3 — -10005 conta como IPC (o erro que dominava o log real)")
print("=" * 70)

duble = MT5Duble(erro=(-10005, "No IPC connection"))
resetar(duble)
for _ in range(cfg.IPC_FALHAS_PARA_PAUSAR):
    mt5_loader._com_retry(sempre_falha)

checar(mt5_loader.ipc_em_pausa(),
       "-10005 tambem abre o breaker (o codigo antigo so tratava -10004)",
       f"estado={mt5_loader.estado_ipc()}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 4 — falha TRANSITORIA continua funcionando (requisito 30/06/2026)")
print("=" * 70)

duble = MT5Duble(erro=(-1, "Terminal: Call failed"))
resetar(duble)

estado = {"n": 0}


def falha_uma_vez():
    estado["n"] += 1
    return None if estado["n"] == 1 else [1, 2, 3]


r = mt5_loader._com_retry(falha_uma_vez)
checar(r == [1, 2, 3],
       "erro NAO-IPC transitorio ainda e re-tentado e devolve o dado",
       f"r={r}")
checar(not mt5_loader.ipc_em_pausa(),
       "sucesso apos retry nao deixa o breaker aberto")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 5 — sucesso FECHA o breaker (recuperacao sozinho, half-open)")
print("=" * 70)

duble = MT5Duble()
resetar(duble)
for _ in range(cfg.IPC_FALHAS_PARA_PAUSAR):
    mt5_loader._com_retry(sempre_falha)
checar(mt5_loader.ipc_em_pausa(), "breaker aberto antes da sonda")

# simula a pausa tendo expirado (sem esperar 15s de verdade)
mt5_loader._ipc_pausado_ate = time.time() - 0.01
checar(not mt5_loader.ipc_em_pausa(),
       "passada a pausa, a proxima chamada passa como SONDA (half-open)")

r = mt5_loader._com_retry(lambda: [42])
checar(r == [42], "a sonda executa de verdade e devolve o dado", f"r={r}")
checar(not mt5_loader.ipc_em_pausa(), "sonda bem-sucedida FECHA o breaker")
checar(mt5_loader.estado_ipc()["falhas_seguidas"] == 0,
       "o contador de falhas seguidas foi zerado")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 6 — pausa cresce exponencialmente e respeita o teto")
print("=" * 70)

duble = MT5Duble()
resetar(duble)
pausas = []
for _ in range(8):
    mt5_loader._ipc_falhas_seguidas = cfg.IPC_FALHAS_PARA_PAUSAR - 1
    pausas.append(mt5_loader._registrar_falha_ipc())

checar(pausas[0] == cfg.IPC_PAUSA_INICIAL_SEGUNDOS,
       f"1a pausa = {cfg.IPC_PAUSA_INICIAL_SEGUNDOS}s", f"{pausas}")
checar(pausas[1] == cfg.IPC_PAUSA_INICIAL_SEGUNDOS * 2,
       "2a pausa dobra", f"{pausas}")
checar(max(pausas) <= cfg.IPC_PAUSA_MAX_SEGUNDOS,
       f"a pausa nunca passa do teto de {cfg.IPC_PAUSA_MAX_SEGUNDOS}s", f"{pausas}")
checar(pausas[-1] == cfg.IPC_PAUSA_MAX_SEGUNDOS,
       "chega no teto e fica nele", f"{pausas}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 7 — N threads nao multiplicam reconexao (a disputa real)")
print("=" * 70)
# Este e o cenario que mantinha o IPC morto: varias threads chamando
# shutdown()+initialize() ao mesmo tempo, cada uma derrubando a conexao da
# outra (log real: 35.526 "Conectado" contra 39.634 falhas).

duble = MT5Duble()
resetar(duble)


def bate():
    mt5_loader._com_retry(sempre_falha)


ts = [threading.Thread(target=bate) for _ in range(12)]
t0 = time.perf_counter()
for t in ts:
    t.start()
for t in ts:
    t.join()
custo_12_threads = time.perf_counter() - t0

checar(duble.n_initialize <= 2,
       "12 threads simultaneas geram no maximo 2 reconexoes (throttle de intervalo)",
       f"{duble.n_initialize} reconexoes")
checar(custo_12_threads < 3.0,
       f"12 threads terminam rapido (medido {custo_12_threads:.2f}s)",
       f"{custo_12_threads:.2f}s")
print(f"       [info] com o codigo ANTIGO isso seriam ate 36 reconexoes "
      f"e ~5,45s de GIL travado por thread")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 8 — `_com_retry_permite_vazio` tem o mesmo comportamento")
print("=" * 70)
# `()` continua sendo SUCESSO (sem posicao aberta agora e normal), nao falha.

duble = MT5Duble()
resetar(duble)
r = mt5_loader._com_retry_permite_vazio(lambda: ())
checar(r == (), "tupla vazia continua sendo sucesso imediato", f"r={r}")
checar(duble.n_initialize == 0, "e nao dispara reconexao nenhuma")

resetar(duble)
for _ in range(cfg.IPC_FALHAS_PARA_PAUSAR):
    mt5_loader._com_retry_permite_vazio(sempre_falha)
checar(mt5_loader.ipc_em_pausa(),
       "falha de IPC persistente tambem abre o breaker por este caminho")

t0 = time.perf_counter()
for _ in range(50):
    mt5_loader._com_retry_permite_vazio(sempre_falha)
custo = time.perf_counter() - t0
checar(custo < 0.05,
       f"e com o breaker aberto tambem sai na hora ({custo*1000:.1f} ms / 50 chamadas)")

# =============================================================================
print()
print("=" * 70)
if falhas:
    print(f"  {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"    - {f}")
    print("=" * 70)
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
print("=" * 70)
sys.exit(0)
