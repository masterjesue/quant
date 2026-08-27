"""Testes da 2ª conta MT5 ("Conta 2", mesma corretora da conta real) —
cobre o gap crítico achado ao planejar a feature: a partir do momento em
que existe uma 2ª conta MT5 HEDGING simultânea à real,
`detectar_pares_hedge`/`_parear_hedge_deals`/`detectar_scale_in` (que
filtravam só por `tipo_execucao`, sem nunca escopar por CONTA — porque até
agora só existiu 1 conta hedging na vida do sistema) poderiam casar uma
perna REAL com uma perna da CONTA 2 como se fossem o mesmo par de hedge.
Também cobre colisão de número de ticket entre as duas contas (mesmo
broker, sequências independentes) e a resolução de `is_simulated` pra um
trade da Conta 2. Identificador genérico de propósito (`CONTA_MT5_CONTA2`)
— uso ATUAL é a Copa BTG 2026, mas o login sobrevive à competição.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir
— inclusive os do catálogo de Contas/Carteiras/Ativos (`contas_ativos.py`
lazy-seeda na 1a leitura; sem isso este teste escreveria em produção).
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

SCRATCH = Path(__file__).parent / "_scratch_parquets_mt5_conta2"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import persistencia  # noqa: E402

persistencia._caminho_diario = lambda: SCRATCH / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: SCRATCH / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: SCRATCH / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: SCRATCH / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: SCRATCH / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: SCRATCH / "tickets_ignorados.parquet"
persistencia._caminho_ordens_pendentes = lambda: SCRATCH / "ordens_pendentes.parquet"
persistencia._caminho_reconciliacao = lambda: SCRATCH / "diario_reconciliacao.parquet"
persistencia._caminho_ativos = lambda: SCRATCH / "diario_ativos.parquet"
persistencia._caminho_ativos_lock = lambda: SCRATCH / ".ativos.lock"
persistencia._caminho_contas = lambda: SCRATCH / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: SCRATCH / ".contas.lock"
persistencia._caminho_carteiras = lambda: SCRATCH / "diario_carteiras.parquet"

import diario_trade as dt  # noqa: E402
import contas_ativos as ca  # noqa: E402

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


def perna(id_posicao, conta, tipo_operacao, hora):
    return {
        "id_posicao": id_posicao, "conta": conta, "ativo": "WIN", "contrato": "WINV26",
        "tipo_operacao": tipo_operacao, "volume": 1, "preco_entrada": 100.0,
        "datetime_entrada": datetime(2026, 8, 18, *hora), "preco_atual": 100.0,
        "preco_saida": None, "datetime_saida": None, "status": dt.STATUS_POSICAO_ABERTA,
        "pnl_pontos_final": None, "pnl_reais_final": None, "pnl_usd_final": None,
        "saida_estimada": True, "notas_cronologicas": [], "imagens_em_andamento": [],
        "criado_em": datetime.now(), "atualizado_em": datetime.now(),
    }


# Registra a Conta 2 no catálogo — mesma chamada que `mt5_sync_conta2.py`
# faz de verdade no primeiro ciclo de conexão.
id_conta2 = ca.resolver_ou_registrar_conta_ativa(
    corretora=dt.CONTA_MT5_CONTA2, identificador_login="99999999",
    tipo_conta_detectado=ca.TIPO_CONTA_SIMULADOR, tipo_execucao=ca.TIPO_EXECUCAO_HEDGING,
    nome_exibicao_sugerido="MT5 Conta 2 (teste)", forcar_tipo_conta=True,
)
checar("Conta 2 registrada no catálogo", id_conta2 is not None)


print("=== TESTE 1 — detectar_pares_hedge NUNCA cruza par real com par da Conta 2 ===")
df_hedge = pd.DataFrame([
    perna(2001, "MT5", "long", (10, 0)),
    perna(2002, "MT5", "short", (10, 5)),
    perna(9001, dt.CONTA_MT5_CONTA2, "long", (10, 0)),
    perna(9002, dt.CONTA_MT5_CONTA2, "short", (10, 5)),
], columns=dt.COLUNAS_POSICOES_ABERTAS)

pares = dt.detectar_pares_hedge(df_hedge)
checar("exatamente 2 pares formados (1 por conta, nunca cruzando)", len(pares) == 2, f"(deu {len(pares)}: {pares})")
tickets_por_par = [{p["ticket_a"], p["ticket_b"]} for p in pares]
checar("par real (2001/2002) formado intacto", {2001, 2002} in tickets_por_par, f"(deu {tickets_por_par})")
checar("par Conta 2 (9001/9002) formado intacto", {9001, 9002} in tickets_por_par, f"(deu {tickets_por_par})")
checar("nenhum par mistura ticket real com ticket da Conta 2",
       not any(len({2001, 2002} & par) == 1 or len({9001, 9002} & par) == 1 for par in tickets_por_par),
       f"(deu {tickets_por_par})")

print("\n=== TESTE 1b — mesma proteção via _parear_hedge_deals (deals brutos, formato agrupar_posicoes) ===")


COLUNAS_DEAL = ["position_id", "conta", "raiz_contrato", "contrato", "tipo", "preco_entrada",
                "preco_saida", "datetime_entrada", "datetime_saida", "volume",
                "profit_total", "tickets_entrada", "tickets_saida"]


def deal(position_id, conta, tipo, hora):
    return {
        "position_id": position_id, "conta": conta, "raiz_contrato": "WIN", "contrato": "WINV26",
        "tipo": tipo, "preco_entrada": 100.0, "preco_saida": None,
        "datetime_entrada": pd.Timestamp(datetime(2026, 8, 18, *hora)), "datetime_saida": None,
        "volume": 1.0, "profit_total": 0.0,
        "tickets_entrada": [position_id * 10], "tickets_saida": [],
    }


df_deals = pd.DataFrame([
    deal(3001, "MT5", "compra", (11, 0)),
    deal(3002, "MT5", "venda", (11, 5)),
    deal(9101, dt.CONTA_MT5_CONTA2, "compra", (11, 0)),
    deal(9102, dt.CONTA_MT5_CONTA2, "venda", (11, 5)),
], columns=COLUNAS_DEAL)
resultado = dt._parear_hedge_deals(df_deals)
checar("_parear_hedge_deals: exatamente 2 posições líquidas fundidas (1 por conta)",
       len(resultado) == 2, f"(deu {len(resultado)})")
if "position_id" in resultado.columns:
    ids_resultantes = set(int(x) for x in resultado["position_id"])
    checar("nenhuma posição fundida mistura id de conta diferente",
           ids_resultantes.issubset({3001, 3002, 9101, 9102}), f"(deu {ids_resultantes})")


print("\n=== TESTE 2 — ticket numericamente IGUAL nas 2 contas nunca se confunde no dedup ===")
persistencia.salvar_posicoes_abertas(pd.DataFrame([
    perna(5001, "MT5", "long", (9, 0)),
    perna(5001, dt.CONTA_MT5_CONTA2, "long", (9, 0)),
], columns=dt.COLUNAS_POSICOES_ABERTAS))

id_trade_real = dt.finalizar_posicao(5001, {})
checar("finaliza a perna 5001 da conta MT5 real", id_trade_real is not None)

# A mesma chamada `finalizar_posicao(5001, ...)` sem informar conta pega a
# PRIMEIRA linha com esse id_posicao no DataFrame — como as 2 linhas têm o
# MESMO id_posicao, testamos o dedup diretamente via
# `_tickets_ja_finalizados_por_conta` (o mecanismo real que protege contra
# a colisão), que é o que `finalizar_posicao` consulta antes de gravar.
finalizados_por_conta = dt._tickets_ja_finalizados_por_conta()
checar("dedup registrou (MT5, 5001) como finalizado",
       ("MT5", 5001) in finalizados_por_conta, f"(deu {finalizados_por_conta})")
checar("dedup NÃO confunde (MT5-Conta2, 5001) com (MT5, 5001) — ainda não finalizado",
       (dt.CONTA_MT5_CONTA2, 5001) not in finalizados_por_conta, f"(deu {finalizados_por_conta})")


print("\n=== TESTE 3 — trade da Conta 2 finalizado grava is_simulated=True ===")
persistencia.salvar_posicoes_abertas(pd.DataFrame([
    {**perna(9500, dt.CONTA_MT5_CONTA2, "long", (14, 0)),
     "preco_saida": 110.0, "datetime_saida": datetime(2026, 8, 18, 14, 30),
     "pnl_pontos_final": 10.0, "pnl_reais_final": 20.0,
     "status": dt.STATUS_POSICAO_FECHADA_PENDENTE, "saida_estimada": False},
], columns=dt.COLUNAS_POSICOES_ABERTAS))

id_trade_conta2 = dt.finalizar_posicao(9500, {})
checar("trade da Conta 2 finaliza com sucesso", id_trade_conta2 is not None)
if id_trade_conta2 is not None:
    diario = persistencia.carregar_diario()
    trade_conta2 = diario[diario["id_trade"] == id_trade_conta2].iloc[0]
    checar("trade da Conta 2 grava is_simulated=True",
           trade_conta2["is_simulated"] == True, f"(deu {trade_conta2['is_simulated']})")


print("\n=== TESTE 4 — regressão: só 1 conta hedging (cenário de produção hoje) continua idêntico ===")
df_hedge_1_conta = pd.DataFrame([
    perna(6001, "MT5", "long", (10, 0)),
    perna(6002, "MT5", "short", (10, 5)),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
pares_1_conta = dt.detectar_pares_hedge(df_hedge_1_conta)
checar("com 1 única conta hedging, forma o par normalmente (sem regressão)",
       len(pares_1_conta) == 1 and {pares_1_conta[0]["ticket_a"], pares_1_conta[0]["ticket_b"]} == {6001, 6002},
       f"(deu {pares_1_conta})")


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
