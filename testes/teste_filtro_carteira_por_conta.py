"""BUG REAL corrigido 2026-08-23 — Jesué reportou (print do calendário do
Dashboard, Carteira "Tradeify" selecionada): um dia (13/08) aparecia com
trade, embora ele só tivesse começado a operar a Tradeify em 21/08.

Causa raiz: `Carteira.ativos` é só uma lista de NOMES de ativo. Quando 2
Contas da MESMA corretora operam o MESMO instrumento (Sim101/treino Apex
e Tradeify, ambas "MNQ 09-26"), filtrar só por `ativo in ativos` devolve
os trades das DUAS contas misturados — não tinha como saber de qual
Conta um trade específico veio (a coluna `conta` de `diario_trades.parquet`
significa "real vs simulado", sem relação com qual conexão gerou o trade).

Corrigido com uma nova coluna `id_conta_origem` (preenchida em
`finalizar_posicao` via `contas_ativos.id_conta_por_login`) + filtro
adicional em `calcular_estatisticas`/`detalhe_dias_calendario`/
`pontuacao_por_ativo`/`evolucao_metricas_expandida` — exclui só um trade
com `id_conta_origem` CONHECIDO e DIFERENTE da conta da carteira
selecionada; nunca exclui um trade com origem desconhecida (None/NaN),
pra não regredir nenhuma carteira sem ambiguidade real (B3/Forex, cada
uma com ativos exclusivos hoje).

Roda direto: `python testes/teste_filtro_carteira_por_conta.py`.
Sai != 0 se falhar.
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402

SCRATCH = Path(__file__).parent / "_scratch_filtro_carteira_conta"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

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


print("=== TESTE 1 — id_conta_por_login resolve login por-conta E literal antigo ===")
contas = ca.listar_contas(somente_ativas=True)
id_sim101 = int(contas[contas["slug"] == "ninjatrader_sim101"].iloc[0]["id"])

# Cadastra uma 2ª conta NinjaTrader (equivalente a Tradeify) com o MESMO
# ativo — reproduz o cenário real exato. Carteiras criadas explicitamente
# pras duas contas (criar_carteira não passa pelo seed automático, que só
# dispara na 1ª leitura do arquivo — não depender disso no teste).
id_tradeify = ca.criar_conta(
    "Tradeify (teste)", corretora="NinjaTrader", tipo_conta=ca.TIPO_CONTA_SIMULADOR,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, identificador_login="TDFYSL_TESTE", ativa=True,
)
id_carteira_tradeify = ca.criar_carteira("Tradeify (teste)", conta_id=id_tradeify, ativos=["MNQ 09-26"])
id_carteira_sim = ca.criar_carteira("Sim101 (teste)", conta_id=id_sim101, ativos=["MNQ 09-26"])

checar("id_conta_por_login(login Sim101) resolve pro id certo",
       ca.id_conta_por_login("Sim101") == id_sim101)
checar("id_conta_por_login(login Tradeify teste) resolve pro id certo",
       ca.id_conta_por_login("TDFYSL_TESTE") == id_tradeify)
checar("id_conta_por_login(None) devolve None (nao quebra)", ca.id_conta_por_login(None) is None)


print("\n=== TESTE 2 — finalizar_posicao grava id_conta_origem corretamente ===")
import pandas as pd  # noqa: E402


def pos(id_posicao, conta, ativo, dt_entrada, preco, dt_saida, pnl_usd):
    return {
        "id_posicao": id_posicao, "conta": conta, "ativo": ativo, "contrato": ativo,
        "tipo_operacao": "short", "volume": 1, "preco_entrada": preco,
        "datetime_entrada": dt_entrada, "preco_atual": preco,
        "preco_saida": preco + 10, "datetime_saida": dt_saida,
        "pnl_pontos_final": 10.0, "pnl_reais_final": 50.0, "pnl_usd_final": pnl_usd,
        "status": dt.STATUS_POSICAO_FECHADA_PENDENTE, "saida_estimada": False,
        "notas_cronologicas": [], "imagens_em_andamento": [], "ativo_pendente_revisao": False,
        "criado_em": dt_entrada, "atualizado_em": dt_entrada,
    }


df_pos = pd.DataFrame([
    pos(9001, "Sim101", "MNQ 09-26", datetime(2026, 8, 13, 21, 0), 100.0, datetime(2026, 8, 13, 21, 30), 5.0),
    pos(9002, "TDFYSL_TESTE", "MNQ 09-26", datetime(2026, 8, 21, 10, 0), 100.0, datetime(2026, 8, 21, 10, 30), 5.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
persistencia.salvar_posicoes_abertas(df_pos)

id_trade_sim = dt.finalizar_posicao(9001, {})
id_trade_tradeify = dt.finalizar_posicao(9002, {})

diario = persistencia.carregar_diario()
trade_sim = diario[diario["id_trade"] == id_trade_sim].iloc[0]
trade_tradeify = diario[diario["id_trade"] == id_trade_tradeify].iloc[0]

checar("trade do Sim101 grava id_conta_origem = id do Sim101",
       int(trade_sim["id_conta_origem"]) == id_sim101, f"(deu {trade_sim['id_conta_origem']})")
checar("trade da Tradeify grava id_conta_origem = id da Tradeify",
       int(trade_tradeify["id_conta_origem"]) == id_tradeify, f"(deu {trade_tradeify['id_conta_origem']})")


print("\n=== TESTE 3 — calcular_estatisticas(id_carteira=...) exclui só a OUTRA conta ===")
todos = dt.listar_trades(is_simulated=True)
stats_tradeify = dt.calcular_estatisticas(df=todos, ativos=["MNQ 09-26"], incluir_simulados=True,
                                           id_carteira=id_carteira_tradeify)
stats_sim = dt.calcular_estatisticas(df=todos, ativos=["MNQ 09-26"], incluir_simulados=True,
                                      id_carteira=id_carteira_sim)

checar("Carteira Tradeify: 1 operacao (nao inclui a do Sim101)",
       stats_tradeify["num_operacoes"] == 1, f"(deu {stats_tradeify['num_operacoes']})")
checar("Carteira Sim101: 1 operacao (nao inclui a da Tradeify)",
       stats_sim["num_operacoes"] == 1, f"(deu {stats_sim['num_operacoes']})")

stats_sem_carteira = dt.calcular_estatisticas(df=todos, ativos=["MNQ 09-26"], incluir_simulados=True)
checar("SEM id_carteira (comportamento antigo, regressao): mostra as 2 juntas",
       stats_sem_carteira["num_operacoes"] == 2, f"(deu {stats_sem_carteira['num_operacoes']})")


print("\n=== TESTE 4 — detalhe_dias_calendario/pontuacao_por_ativo/evolucao_metricas_expandida ===")
detalhe_tradeify = dt.detalhe_dias_calendario(df=todos, ativos=["MNQ 09-26"], is_simulated=True,
                                               id_carteira=id_carteira_tradeify)
checar("detalhe_dias_calendario (Tradeify) NAO tem o dia 13/08 (era do Sim101)",
       "2026-08-13" not in detalhe_tradeify, f"(dias: {list(detalhe_tradeify.keys())})")
checar("detalhe_dias_calendario (Tradeify) TEM o dia 21/08 (o dela mesma)",
       "2026-08-21" in detalhe_tradeify, f"(dias: {list(detalhe_tradeify.keys())})")

pontos_tradeify = dt.pontuacao_por_ativo(ano=2026, ativos=["MNQ 09-26"], is_simulated=True,
                                          id_carteira=id_carteira_tradeify)
checar("pontuacao_por_ativo (Tradeify) conta só 1 trade",
       pontos_tradeify.get("MNQ 09-26", {}).get("n") == 1, f"(deu {pontos_tradeify})")

evol_tradeify = dt.evolucao_metricas_expandida(df=todos, ativos=["MNQ 09-26"], is_simulated=True,
                                                id_carteira=id_carteira_tradeify)
checar("evolucao_metricas_expandida (Tradeify) tem só 1 data",
       len(evol_tradeify["datas"]) == 1, f"(deu {evol_tradeify['datas']})")


print("\n=== TESTE 5 — regressao: carteira SEM ambiguidade (B3) nao muda nada ===")
df_win = pd.DataFrame([
    pos(9003, "MT5", "WIN", datetime(2026, 8, 10, 10, 0), 100.0, datetime(2026, 8, 10, 10, 30), None),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
df_win.loc[0, "pnl_reais_final"] = 30.0
persistencia.salvar_posicoes_abertas(pd.concat([persistencia.carregar_posicoes_abertas(), df_win], ignore_index=True))
id_trade_win = dt.finalizar_posicao(9003, {})
trade_win = persistencia.carregar_diario()
trade_win = trade_win[trade_win["id_trade"] == id_trade_win].iloc[0]
checar("trade MT5/WIN sem ambiguidade tambem grava id_conta_origem (nao quebra)",
       pd.notna(trade_win["id_conta_origem"]))
carteira_b3 = ca.listar_carteiras(somente_ativas=True)
carteira_b3 = carteira_b3[carteira_b3["ativos"].apply(lambda a: "WIN" in list(a))]
if not carteira_b3.empty:
    id_carteira_b3 = int(carteira_b3.iloc[0]["id"])
    stats_b3 = dt.calcular_estatisticas(df=persistencia.carregar_diario(), ativos=["WIN"], is_simulated=False,
                                         id_carteira=id_carteira_b3)
    checar("carteira B3 (sem ambiguidade) continua contando o trade WIN normalmente",
           stats_b3["num_operacoes"] == 1, f"(deu {stats_b3['num_operacoes']})")


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
