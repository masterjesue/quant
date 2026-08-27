"""Teste da detecção automática de conta real/simulador (Gerenciamento de
Contas e Carteiras, 2026-08-14 — correção de desenho da Fase 5.2):
`contas_ativos.resolver_ou_registrar_conta_ativa`.

Testa só a lógica PURA do resolver (upsert, desativação de contas irmãs
da mesma corretora, `forcar_tipo_conta` True/False) contra Contas
sintéticas em rascunho — nenhuma conexão real (MT5/cTrader/NinjaTrader)
é necessária nem simulada aqui; a integração com cada loader é verificada
ao vivo (ver PENDENCIAS.md), não neste teste.

TODOS os caminhos de persistência usados aqui apontam pra um scratch dir.
Produção NUNCA é tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_parquets_deteccao_conta"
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

import contas_ativos as ca  # noqa: E402

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


# O primeiro carregar_contas() aciona o SEED automático (3 contas: MT5/
# cTrader/NinjaTrader, mesmo espirito de teste_contas_ativos_seed.py) —
# captura a contagem baseline antes de qualquer chamada do resolver, pra
# nao confundir linha semeada com linha criada pelos testes abaixo.
contagem_mt5_baseline = len(ca.listar_contas(somente_ativas=False, corretora="MT5"))

print("=== TESTE 1 — cria conta nova na primeira detecção ===")
id_mt5 = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5", identificador_login="12345678",
    tipo_conta_detectado="real", tipo_execucao=ca.TIPO_EXECUCAO_HEDGING,
    nome_exibicao_sugerido="MT5 12345678 (XPMT5-Real)", forcar_tipo_conta=True,
)
contas = ca.listar_contas(somente_ativas=False)
linha = contas[contas["id"] == id_mt5].iloc[0]
checar("conta MT5 criada com tipo_conta=real", linha["tipo_conta"] == "real")
checar("conta MT5 criada ativa=True", bool(linha["ativa"]))
checar("identificador_login preservado", linha["identificador_login"] == "12345678")
checar("virou uma linha NOVA (nao bateu com a conta MT5 semeada, login diferente)",
       len(contas[contas["corretora"] == "MT5"]) == contagem_mt5_baseline + 1)

print("\n=== TESTE 2 — reconecta na MESMA conta: idempotente, sem duplicar ===")
id_mt5_de_novo = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5", identificador_login="12345678",
    tipo_conta_detectado="real", tipo_execucao=ca.TIPO_EXECUCAO_HEDGING,
    forcar_tipo_conta=True,
)
contas = ca.listar_contas(somente_ativas=False)
checar("mesmo id devolvido (nao duplicou linha)", id_mt5_de_novo == id_mt5)
checar("contagem de linhas MT5 não mudou (sem duplicata)",
       len(contas[contas["corretora"] == "MT5"]) == contagem_mt5_baseline + 1)

print("\n=== TESTE 3 — troca pra conta DEMO na mesma corretora: desativa a antiga ===")
id_mt5_demo = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5", identificador_login="99999999",
    tipo_conta_detectado="simulador", tipo_execucao=ca.TIPO_EXECUCAO_HEDGING,
    nome_exibicao_sugerido="MT5 99999999 (XPMT5-Demo)", forcar_tipo_conta=True,
)
contas = ca.listar_contas(somente_ativas=False)
linha_real = contas[contas["id"] == id_mt5].iloc[0]
linha_demo = contas[contas["id"] == id_mt5_demo].iloc[0]
checar("conta real antiga foi desativada (ativa=False)", not bool(linha_real["ativa"]))
checar("conta demo nova está ativa", bool(linha_demo["ativa"]))
checar("nunca 2 contas MT5 ativas ao mesmo tempo",
       len(contas[(contas["corretora"] == "MT5") & (contas["ativa"].astype(bool))]) == 1)

print("\n=== TESTE 4 — forcar_tipo_conta=True sempre re-sincroniza (fato, MT5/cTrader) ===")
ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5", identificador_login="99999999",
    tipo_conta_detectado="real", tipo_execucao=ca.TIPO_EXECUCAO_HEDGING,
    forcar_tipo_conta=True,
)
contas = ca.listar_contas(somente_ativas=False)
linha_demo = contas[contas["id"] == id_mt5_demo].iloc[0]
checar("tipo_conta foi atualizado de simulador pra real (fato sempre confia)",
       linha_demo["tipo_conta"] == "real")

print("\n=== TESTE 5 — forcar_tipo_conta=False NUNCA sobrescreve (heurística, NinjaTrader) ===")
id_nt = ca.resolver_ou_registrar_conta_ativa(
    corretora="NinjaTrader", identificador_login="Sim101",
    tipo_conta_detectado="simulador", tipo_execucao=ca.TIPO_EXECUCAO_NETTING,
    nome_exibicao_sugerido="NinjaTrader Sim101", forcar_tipo_conta=False,
)
# Humano corrige manualmente pela UI (edicao direta, fora do resolver) —
# simula isso editando a linha direto.
ca.editar_conta(id_nt, tipo_conta="real")
ca.resolver_ou_registrar_conta_ativa(
    corretora="NinjaTrader", identificador_login="Sim101",
    tipo_conta_detectado="simulador", tipo_execucao=ca.TIPO_EXECUCAO_NETTING,
    forcar_tipo_conta=False,
)
contas = ca.listar_contas(somente_ativas=False)
linha_nt = contas[contas["id"] == id_nt].iloc[0]
checar("correção manual do humano sobrevive a um novo ciclo de detecção heurística",
       linha_nt["tipo_conta"] == "real", f"(deu {linha_nt['tipo_conta']!r})")

print("\n=== TESTE 6 — corretoras diferentes nunca se afetam ===")
contas = ca.listar_contas(somente_ativas=True)
checar("MT5 e NinjaTrader ativas simultaneamente (corretoras diferentes, ok)",
       set(contas[contas["ativa"].astype(bool)]["corretora"]) >= {"MT5", "NinjaTrader"})


print("\n=== TESTE 7 — desativar_irmas=False: NinjaTrader multi-conta simultanea (bug real 2026-08-20) ===")
id_sim = ca.resolver_ou_registrar_conta_ativa(
    corretora="NinjaTrader", identificador_login="Sim101-t7",
    tipo_conta_detectado="simulador", tipo_execucao=ca.TIPO_EXECUCAO_NETTING,
    nome_exibicao_sugerido="NinjaTrader Sim101 (t7)", forcar_tipo_conta=False,
    desativar_irmas=False,
)
id_tradeify = ca.resolver_ou_registrar_conta_ativa(
    corretora="NinjaTrader", identificador_login="TDFYSL-t7",
    tipo_conta_detectado="simulador", tipo_execucao=ca.TIPO_EXECUCAO_NETTING,
    nome_exibicao_sugerido="Tradeify (t7)", forcar_tipo_conta=False,
    desativar_irmas=False,
)
contas7 = ca.listar_contas(somente_ativas=False)
checar("conta Sim101 (t7) continua ativa apos a 2a conta NinjaTrader ser resolvida",
       bool(contas7[contas7["id"] == id_sim].iloc[0]["ativa"]))
checar("conta Tradeify (t7) tambem ficou ativa — as duas coexistem",
       bool(contas7[contas7["id"] == id_tradeify].iloc[0]["ativa"]))
# Regressao: default (desativar_irmas=True, MT5/cTrader) continua desativando a irma.
id_mt5_a = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5-t7", identificador_login="AAA", tipo_conta_detectado="real",
    tipo_execucao=ca.TIPO_EXECUCAO_HEDGING, nome_exibicao_sugerido="MT5-t7 A",
)
id_mt5_b = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5-t7", identificador_login="BBB", tipo_conta_detectado="real",
    tipo_execucao=ca.TIPO_EXECUCAO_HEDGING, nome_exibicao_sugerido="MT5-t7 B",
)
contas7b = ca.listar_contas(somente_ativas=False)
checar("default (desativar_irmas=True) continua desativando a irma — regressao",
       not bool(contas7b[contas7b["id"] == id_mt5_a].iloc[0]["ativa"])
       and bool(contas7b[contas7b["id"] == id_mt5_b].iloc[0]["ativa"]))


print("\n" + "=" * 60)
if falhas:
    print(f"FALHOU: {len(falhas)} checagem(ns): {falhas}")
    sys.exit(1)
else:
    print("TODAS AS CHECAGENS PASSARAM")
    sys.exit(0)
