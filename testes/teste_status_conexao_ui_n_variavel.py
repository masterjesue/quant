"""Verificação da Fase 7 (Gerenciamento de Contas e Carteiras, 2026-08-14):
`diario_app_classico._conteudo_status_conexao()` gera 1 card por Conta
ATIVA no catálogo, não mais 3 hardcoded (MT5/cTrader/NinjaTrader) — este
teste confirma que uma 4ª conta fictícia (nunca vista antes, corretora
nova qualquer) gera um 4º card SEM precisar mexer em código nenhum.

Só testa a CONSTRUÇÃO do componente (é Python puro, `dmc.Card(...)` não
faz I/O nem abre servidor) — não sobe o processo Dash, não usa rede. Ver
`teste_status_conexao_conta.py` pro upsert/lock de persistência,
`teste_deteccao_conta_ativa.py` pro CRUD do catálogo de Contas.

TODOS os caminhos de persistência usados aqui apontam pra um scratch dir.
Produção NUNCA é tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_parquets_status_conexao_ui"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import persistencia  # noqa: E402

persistencia._caminho_ativos = lambda: SCRATCH / "diario_ativos.parquet"
persistencia._caminho_ativos_lock = lambda: SCRATCH / ".ativos.lock"
persistencia._caminho_contas = lambda: SCRATCH / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: SCRATCH / ".contas.lock"
persistencia._caminho_carteiras = lambda: SCRATCH / "diario_carteiras.parquet"
persistencia._caminho_status_conexao_contas = lambda: SCRATCH / "diario_status_conexao.parquet"
persistencia._caminho_status_conexao_contas_lock = lambda: SCRATCH / ".status_conexao.lock"
# `diario_app_classico.py` importa `diario_trade.py`, que usa os 5 caminhos
# de journal padrão — isola todos, mesmo padrão dos outros testes desta
# pasta, mesmo este teste não escrevendo neles de propósito.
persistencia._caminho_diario = lambda: SCRATCH / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: SCRATCH / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: SCRATCH / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: SCRATCH / ".posicoes_abertas.lock"
persistencia._caminho_tickets_finalizados = lambda: SCRATCH / "tickets_finalizados.parquet"
persistencia._caminho_tickets_finalizados_lock = lambda: SCRATCH / ".tickets_finalizados.lock"
persistencia._caminho_tickets_ignorados = lambda: SCRATCH / "tickets_ignorados.parquet"
persistencia._caminho_tickets_ignorados_lock = lambda: SCRATCH / ".tickets_ignorados.lock"
persistencia._caminho_reconciliacao = lambda: SCRATCH / "reconciliacao.parquet"
persistencia._caminho_reconciliacao_lock = lambda: SCRATCH / ".reconciliacao.lock"

import contas_ativos as ca  # noqa: E402

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


print("=== SETUP — aciona o seed (3 contas) + cria uma 4ª conta fictícia ===")
_ = ca.listar_contas()  # aciona o seed automático (mt5/ctrader/ninjatrader)
id_conta_4 = ca.criar_conta(
    nome_exibicao="Apex Trader Funding (Real)", corretora="NinjaTrader",
    tipo_conta=ca.TIPO_CONTA_REAL, tipo_execucao=ca.TIPO_EXECUCAO_NETTING,
    identificador_login="APEX-99999", ativa=True,
)
contas_ativas = ca.listar_contas(somente_ativas=True)
checar("4 contas ativas no catálogo (3 do seed + 1 fictícia nova)",
       len(contas_ativas) == 4, f"(deu {len(contas_ativas)})")

print("\n=== TESTE — _conteudo_status_conexao() gera 1 card por conta ativa ===")
import diario_app_classico as dac  # noqa: E402

grupo = dac._conteudo_status_conexao()
cards = grupo.children
checar("gerou 4 dmc.Card (não mais 3 hardcoded)", len(cards) == 4, f"(deu {len(cards)})")

ids_pill_gerados = set()
for card in cards:
    # dmc.Card([dmc.Group([...]), html.Div(id={'type':'conexao-linhas',...})], ...)
    grupo_interno = card.children[0]
    pill_group = grupo_interno.children[1]
    ids_pill_gerados.add(pill_group.id["index"])
ids_esperados = set(int(i) for i in contas_ativas["id"])
checar("cada card tem um id pattern-matching {'type':'conexao-pill','index': conta_id} único",
       ids_pill_gerados == ids_esperados, f"(gerados={ids_pill_gerados}, esperados={ids_esperados})")
checar("a conta fictícia nova está entre os ids gerados (prova que funciona sem editar código)",
       id_conta_4 in ids_pill_gerados)


print("\n" + "=" * 60)
if falhas:
    print(f"FALHOU: {len(falhas)} checagem(ns): {falhas}")
    sys.exit(1)
else:
    print("TODOS OS TESTES PASSARAM")
    sys.exit(0)
