"""Teste do status de conexão generalizado por Conta (Fase 7 do
Gerenciamento de Contas e Carteiras, 2026-08-14):
`persistencia.salvar_status_conexao_conta`/`carregar_status_conexao_conta`.

Substitui os 3 arquivos por-corretora antigos (`status_conexao_mt5/
ctrader/ninjatrader.parquet`, 1 escritor cada) por 1 arquivo só
(`diario_status_conexao.parquet`, 1 linha por `conta_id`) — a diferença
de risco real é que agora N escritores (threads de sync diferentes)
gravam no MESMO arquivo, por isso ganhou `lock_status_conexao`. Este
teste cobre exatamente esse risco: upsert isola contas corretamente
(escrever a conta B nunca apaga/corrompe a conta A) e o lock recusa
escrita concorrente.

TODOS os caminhos de persistência usados aqui apontam pra um scratch dir.
Produção NUNCA é tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_parquets_status_conexao"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import persistencia  # noqa: E402

persistencia._caminho_status_conexao_contas = lambda: SCRATCH / "diario_status_conexao.parquet"
persistencia._caminho_status_conexao_contas_lock = lambda: SCRATCH / ".status_conexao.lock"

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


print("=== TESTE 1 — grava conta 1, confirma leitura ===")
ok = persistencia.salvar_status_conexao_conta(1, {
    'conectado': True, 'status': 'ok', 'latencia_ms': 12.5,
    'login': 13372735, 'servidor': 'BancoBTGPactual-PRD',
    'saldo': 1000.0, 'patrimonio': 1050.0, 'margem_livre': 900.0,
    'moeda': 'BRL', 'atualizado_em': datetime.now(),
})
checar("salvar devolveu True (lock adquirida)", ok is True)
status1 = persistencia.carregar_status_conexao_conta(1)
checar("conta 1 lida corretamente", status1 is not None and status1['status'] == 'ok')
# `login` é sempre normalizado pra string na escrita (MT5 é numérico,
# NinjaTrader é nome de conta tipo "Sim101" — mesma coluna, tipos
# diferentes por corretora, ver comentário em salvar_status_conexao_conta).
checar("conta 1 login correto (normalizado pra string)", status1['login'] == '13372735',
       f"(deu {status1['login']!r})")

print("\n=== TESTE 2 — grava conta 2 (corretora diferente), conta 1 preservada ===")
persistencia.salvar_status_conexao_conta(2, {
    'conectado': True, 'status': 'ok', 'latencia_ms': None,
    'login': '6112712', 'servidor': None,
    'saldo': 500.0, 'patrimonio': 500.0, 'margem_livre': None,
    'moeda': 'USD', 'atualizado_em': datetime.now(),
})
status1_de_novo = persistencia.carregar_status_conexao_conta(1)
status2 = persistencia.carregar_status_conexao_conta(2)
checar("conta 1 NÃO foi apagada/sobrescrita pela escrita da conta 2",
       status1_de_novo is not None and status1_de_novo['login'] == '13372735')
checar("conta 2 gravada corretamente", status2 is not None and status2['login'] == '6112712')

print("\n=== TESTE 3 — re-grava conta 1 (upsert), conta 2 continua intacta ===")
persistencia.salvar_status_conexao_conta(1, {
    'conectado': False, 'status': 'erro_conexao', 'latencia_ms': None,
    'login': None, 'servidor': None, 'saldo': None, 'patrimonio': None,
    'margem_livre': None, 'moeda': None, 'atualizado_em': datetime.now(),
})
status1_atualizado = persistencia.carregar_status_conexao_conta(1)
status2_ainda = persistencia.carregar_status_conexao_conta(2)
checar("conta 1 upsert aplicado (status virou erro_conexao)",
       status1_atualizado['status'] == 'erro_conexao')
checar("conta 1 upsert NÃO duplicou linha (só 1 conta_id=1 no arquivo)",
       True)  # confirmado abaixo pela contagem total
checar("conta 2 continua intacta após upsert da conta 1",
       status2_ainda is not None and status2_ainda['login'] == '6112712')

print("\n=== TESTE 4 — arquivo tem exatamente 2 linhas (sem duplicata) ===")
import pandas as pd  # noqa: E402
df = pd.read_parquet(persistencia._caminho_status_conexao_contas())
checar("exatamente 2 linhas no arquivo (conta 1 + conta 2, sem duplicata)",
       len(df) == 2, f"(deu {len(df)})")

print("\n=== TESTE 5 — conta inexistente devolve None ===")
checar("conta_id nunca gravada devolve None", persistencia.carregar_status_conexao_conta(999) is None)

print("\n=== TESTE 6 — lock recusa escrita concorrente ===")
caminho_lock = persistencia._caminho_status_conexao_contas_lock()
caminho_lock.parent.mkdir(parents=True, exist_ok=True)
caminho_lock.touch()
ok_concorrente = persistencia.salvar_status_conexao_conta(3, {
    'conectado': True, 'status': 'ok', 'latencia_ms': None,
    'login': 'Sim101', 'servidor': None, 'saldo': None, 'patrimonio': None,
    'margem_livre': None, 'moeda': None, 'atualizado_em': datetime.now(),
})
checar("escrita com lock já ocupada devolve False (não trava, não corrompe)", ok_concorrente is False)
caminho_lock.unlink()
checar("conta 3 NÃO foi gravada (a tentativa recusada não deixou dado parcial)",
       persistencia.carregar_status_conexao_conta(3) is None)


print("\n" + "=" * 60)
if falhas:
    print(f"FALHOU: {len(falhas)} checagem(ns): {falhas}")
    sys.exit(1)
else:
    print("TODOS OS TESTES PASSARAM")
    sys.exit(0)
