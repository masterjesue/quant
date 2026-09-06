# -*- coding: utf-8 -*-
"""
teste_tick_allowlist.py — filtro e cadência de gravação de tick (2026-09-06)

Achado 03 da varredura de performance: `_assinar_cotacoes` assina spot de TODOS
os símbolos da corretora (de propósito — a cotação em memória é barata e serve
pra qualquer instrumento), mas o tick de todos eles também ia pro DISCO. Estado
real encontrado: **1.067 pastas fora da allowlist ocupando 1.177 MB**, contra
64,7 MB dos 4 ativos que o sistema usa (EURUSD/WDO/WIN/XAUUSD).

Pior que o espaço: `persistencia.apensar_ticks_periodo` LÊ o arquivo do dia
inteiro, concatena, deduplica, ordena e REESCREVE tudo a cada lote — medido em
**303 ms** contra um dia real de XAUUSD (418 mil ticks). Rodando no ciclo de 3s
do worker, numa pasta do OneDrive, é o principal suspeito dos incidentes já
registrados de `ArrowInvalid` e `PermissionError`.

Este teste NÃO toca em disco nem em produção: troca `contas_ativos` e
`persistencia` por dublês dentro do módulo do worker.

    python testes/teste_tick_allowlist.py
"""
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config_backtest as cfg
import ctrader_sync_worker as w

falhas = []


def checar(cond, desc, detalhe=""):
    if cond:
        print(f"  OK   {desc}")
    else:
        print(f"  FALHA {desc}" + (f"  ->  {detalhe}" if detalhe else ""))
        falhas.append(desc)


class ContasDuble:
    def __init__(self, ativos, erro=False):
        self.ativos = ativos
        self.erro = erro
        self.n = 0

    def ativos_com_tick_persistencia(self):
        self.n += 1
        if self.erro:
            raise RuntimeError("parquet indisponivel")
        return list(self.ativos)


class PersistenciaDuble:
    def __init__(self):
        self.gravados = []

    def apensar_ticks_periodo(self, ativo, linha):
        self.gravados.append((ativo, len(linha)))


def resetar(ativos=("WIN", "WDO", "XAUUSD", "EURUSD"), erro=False):
    """Zera o estado de módulo e instala os dublês."""
    w._allowlist_tick['ativos'] = None
    w._allowlist_tick['lido_em'] = 0.0
    w._ultimo_flush_tick = 0.0
    while not w._fila_ticks.empty():
        w._fila_ticks.get_nowait()
    contas = ContasDuble(ativos, erro)
    pers = PersistenciaDuble()
    w.contas_ativos = contas
    w.persistencia = pers
    return contas, pers


def tick(ativo):
    w._ao_receber_tick(ativo, 1.0, 1.1, datetime.now())


# =============================================================================
print("=" * 70)
print("  TESTE 1 — so os ativos da allowlist entram na fila")
print("=" * 70)

contas, pers = resetar()
for a in ["XAUUSD", "ZECUSD", "EURUSD", "HYPEUSD", "TAOUSD", "GBPTRY",
          "XAUJPY", "GBPNOK", "BTCUSD", "WIN"]:
    tick(a)

checar(w._fila_ticks.qsize() == 3,
       "dos 10 simbolos recebidos, so 3 (XAUUSD/EURUSD/WIN) entraram na fila",
       f"fila={w._fila_ticks.qsize()}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 2 — o dreno grava so os permitidos")
print("=" * 70)

w._ultimo_flush_tick = 0.0   # libera o flush
w._drenar_ticks()
ativos_gravados = sorted({a for a, _ in pers.gravados})
checar(ativos_gravados == ["EURUSD", "WIN", "XAUUSD"],
       "gravou exatamente os 3 permitidos", f"{ativos_gravados}")
checar(all(a not in ativos_gravados for a in ["ZECUSD", "HYPEUSD", "TAOUSD"]),
       "nenhum simbolo fora da allowlist foi pro disco")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 3 — guarda de contrato: fila furada nao vira disco")
print("=" * 70)
# Simula alguem escrevendo direto na fila, sem passar por `_ao_receber_tick`.

contas, pers = resetar()
w._fila_ticks.put({'ativo': 'ZECUSD', 'bid': 1.0, 'ask': 1.1, 'momento': datetime.now()})
w._fila_ticks.put({'ativo': 'WIN', 'bid': 1.0, 'ask': 1.1, 'momento': datetime.now()})
w._ultimo_flush_tick = 0.0
w._drenar_ticks()
gravados = sorted({a for a, _ in pers.gravados})
checar(gravados == ["WIN"],
       "o dreno tambem filtra, mesmo com a fila furada", f"{gravados}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 4 — a allowlist e cacheada (nao le o parquet por tick)")
print("=" * 70)

contas, pers = resetar()
for _ in range(500):
    tick("XAUUSD")
checar(contas.n == 1,
       "500 ticks -> 1 leitura da allowlist (TTL segurando)",
       f"{contas.n} leituras")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 5 — o TTL expira e a allowlist e relida (cadastro novo pega)")
print("=" * 70)

contas, pers = resetar()
tick("XAUUSD")
n_antes = contas.n
w._allowlist_tick['lido_em'] = time.monotonic() - (w._TTL_ALLOWLIST_TICK_SEGUNDOS + 1)
contas.ativos = ("WIN", "WDO", "XAUUSD", "EURUSD", "USDJPY")  # ativo novo no cadastro
tick("USDJPY")
checar(contas.n == n_antes + 1, "passado o TTL, releu a allowlist", f"{contas.n}")
checar(w._fila_ticks.qsize() == 2,
       "o ativo recem-cadastrado passa a ser persistido sem reiniciar o worker",
       f"fila={w._fila_ticks.qsize()}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 6 — falha ao ler a allowlist nao volta a gravar tudo")
print("=" * 70)

contas, pers = resetar(erro=True)
tick("ZECUSD")
tick("XAUUSD")
checar(w._fila_ticks.qsize() == 0,
       "sem allowlist conhecida, NADA e persistido (nunca 'grava tudo')",
       f"fila={w._fila_ticks.qsize()}")

# a falha nao pode ficar cacheada: a proxima chamada tenta de novo
n_apos_falha = contas.n
contas.erro = False
tick("XAUUSD")
checar(contas.n > n_apos_falha, "a falha nao e cacheada — tenta de novo na hora")
checar(w._fila_ticks.qsize() == 1, "e volta a funcionar assim que o parquet responde")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 7 — cadencia: tick nao grava a cada ciclo de 3s")
print("=" * 70)

contas, pers = resetar()
for _ in range(10):
    tick("XAUUSD")

w._ultimo_flush_tick = time.monotonic()      # acabou de gravar
w._drenar_ticks()
checar(not pers.gravados,
       f"dentro da janela de {cfg.TICK_FLUSH_INTERVALO_SEGUNDOS:.0f}s o dreno NAO reescreve o arquivo",
       f"{pers.gravados}")
checar(w._fila_ticks.qsize() == 10, "e a fila segue acumulando (nada e perdido)")

w._ultimo_flush_tick = time.monotonic() - (cfg.TICK_FLUSH_INTERVALO_SEGUNDOS + 1)
w._drenar_ticks()
checar(len(pers.gravados) == 1, "passada a janela, grava UM lote com tudo junto",
       f"{pers.gravados}")
checar(pers.gravados[0][1] == 10, "o lote unico leva os 10 ticks acumulados",
       f"{pers.gravados}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 8 — fila cheia forca a gravacao (trava de memoria)")
print("=" * 70)

contas, pers = resetar()
w._ultimo_flush_tick = time.monotonic()   # dentro da janela: normalmente nao gravaria
for _ in range(cfg.TICK_FLUSH_MAX_ACUMULADO):
    w._fila_ticks.put({'ativo': 'WIN', 'bid': 1.0, 'ask': 1.1, 'momento': datetime.now()})
w._drenar_ticks()
checar(len(pers.gravados) == 1,
       f"com {cfg.TICK_FLUSH_MAX_ACUMULADO} na fila, grava mesmo dentro da janela",
       f"{len(pers.gravados)} gravacoes")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 9 — integracao com o `persistencia` REAL (em scratch)")
print("=" * 70)
# Os testes acima usam dublê de persistência. Este exercita o caminho de disco
# de verdade pra provar o que importa: quais PASTAS nascem. NUNCA em produção —
# `_caminho_ticks_dia` é redirecionado pra uma pasta temporária (disciplina do
# CLAUDE.md: monkeypatch de caminho antes de qualquer teste de escrita).

import shutil
import tempfile
import persistencia as persistencia_real

scratch = Path(tempfile.mkdtemp(prefix="teste_tick_"))
caminho_original = persistencia_real._caminho_ticks_dia
try:
    persistencia_real._caminho_ticks_dia = (
        lambda ativo, dia: scratch / ativo / f"{dia}.parquet")

    contas, _ = resetar()
    w.persistencia = persistencia_real          # o módulo de verdade

    recebidos = ["XAUUSD", "ZECUSD", "HYPEUSD", "TAOUSD", "GBPTRY", "XAUJPY",
                 "GBPNOK", "USDNOK", "GBPSEK", "BTCUSD", "EURUSD", "WIN"]
    for a in recebidos:
        tick(a)

    w._ultimo_flush_tick = 0.0
    w._drenar_ticks()

    criadas = sorted(p.name for p in scratch.iterdir() if p.is_dir())
    checar(criadas == ["EURUSD", "WIN", "XAUUSD"],
           f"de {len(recebidos)} simbolos recebidos, so 3 viraram pasta no disco",
           f"criadas={criadas}")
    lixo = [n for n in criadas if n in ("ZECUSD", "HYPEUSD", "TAOUSD", "GBPTRY",
                                        "XAUJPY", "GBPNOK", "USDNOK", "GBPSEK",
                                        "BTCUSD")]
    checar(not lixo,
           "nenhum dos simbolos que geraram as 1.067 pastas reais reapareceu",
           f"{lixo}")

    arquivos = list(scratch.rglob("*.parquet"))
    checar(len(arquivos) == 3, "e cada um gerou exatamente 1 arquivo do dia",
           f"{[a.name for a in arquivos]}")
finally:
    persistencia_real._caminho_ticks_dia = caminho_original
    shutil.rmtree(scratch, ignore_errors=True)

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
