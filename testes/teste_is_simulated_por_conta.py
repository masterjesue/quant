"""Testes da Fase 3 do Gerenciamento de Contas e Carteiras (2026-08-14) —
`is_simulated` deixa de ser hardcoded por corretora (`NinjaTrader ==
sempre simulado`) e passa a vir do `tipo_conta` real da Conta resolvida
via `contas_ativos.resolver_conta_legado`. Cobre `finalizar_posicao`
(sync), `novo_trade` (manual) e o filtro de hedge por `tipo_execucao`
(`_parear_hedge_deals`/`detectar_pares_hedge`/`detectar_scale_in`).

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

SCRATCH = Path(__file__).parent / "_scratch_parquets_is_simulated"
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


def nova_posicao_rascunho(id_posicao, conta, ativo, preco_entrada=100.0):
    return {
        "id_posicao": id_posicao, "conta": conta, "ativo": ativo, "contrato": ativo,
        "tipo_operacao": "long", "volume": 1, "preco_entrada": preco_entrada,
        "datetime_entrada": datetime.now(), "preco_atual": preco_entrada,
        "preco_saida": preco_entrada + 10, "datetime_saida": datetime.now(),
        "pnl_pontos_final": 10.0, "pnl_reais_final": 20.0, "pnl_usd_final": 5.0,
        "status": dt.STATUS_POSICAO_FECHADA_PENDENTE, "saida_estimada": False,
        "notas_cronologicas": [], "imagens_em_andamento": [],
        # Sem isso, a coluna vem NaN da reindexagem de COLUNAS_POSICOES_
        # ABERTAS — `bool(float('nan'))` é True em Python, disparando sem
        # querer a "defesa em profundidade" de `finalizar_posicao` que
        # zera saldo_operacao_reais/usd pra ativo pendente de revisão.
        "ativo_pendente_revisao": False,
        "criado_em": datetime.now(), "atualizado_em": datetime.now(),
    }


print("=== TESTE 1 — finalizar_posicao: is_simulated vem do tipo_conta real ===")
contas = ca.listar_contas(somente_ativas=True)
id_mt5 = int(contas[contas["slug"] == "mt5_btg_real"].iloc[0]["id"])
id_ct = int(contas[contas["slug"] == "ctrader_real_6112712"].iloc[0]["id"])
id_nt = int(contas[contas["slug"] == "ninjatrader_sim101"].iloc[0]["id"])

df = pd.DataFrame([
    nova_posicao_rascunho(1001, "MT5", "WIN"),
    nova_posicao_rascunho(1002, "cTrader", "XAUUSD"),
    nova_posicao_rascunho(1003, "NinjaTrader", "MNQ 09-26"),
    nova_posicao_rascunho(1004, None, "WDO"),  # legado, sem tag de conta
], columns=dt.COLUNAS_POSICOES_ABERTAS)
persistencia.salvar_posicoes_abertas(df)

id_trade_mt5 = dt.finalizar_posicao(1001, {})
id_trade_ct = dt.finalizar_posicao(1002, {})
id_trade_nt = dt.finalizar_posicao(1003, {})
id_trade_legado = dt.finalizar_posicao(1004, {})

diario = persistencia.carregar_diario()
trade_mt5 = diario[diario["id_trade"] == id_trade_mt5].iloc[0]
trade_ct = diario[diario["id_trade"] == id_trade_ct].iloc[0]
trade_nt = diario[diario["id_trade"] == id_trade_nt].iloc[0]
trade_legado = diario[diario["id_trade"] == id_trade_legado].iloc[0]

checar("trade MT5 (conta real) grava is_simulated=False",
       trade_mt5["is_simulated"] == False, f"(deu {trade_mt5['is_simulated']})")
checar("trade cTrader (conta real) grava is_simulated=False",
       trade_ct["is_simulated"] == False, f"(deu {trade_ct['is_simulated']})")
checar("trade NinjaTrader (conta SIMULADOR) grava is_simulated=True",
       trade_nt["is_simulated"] == True, f"(deu {trade_nt['is_simulated']})")
checar("trade legado (conta=None) cai no default MT5 real -> is_simulated=False",
       trade_legado["is_simulated"] == False, f"(deu {trade_legado['is_simulated']})")


print("\n=== TESTE 2 — novo_trade: resolve is_simulated via Carteira->Conta pro ativo ===")
carteiras = ca.listar_carteiras(somente_ativas=True)
mnq_carteira = carteiras[carteiras["slug"] == "mnq_treino_apex"].iloc[0]
checar("carteira MNQ existe e aponta pra conta simuladora (pre-condicao do teste)",
       ca.tipo_conta_da_conta(int(mnq_carteira["conta_id"])) == ca.TIPO_CONTA_SIMULADOR)

trade_manual_mnq = dt.novo_trade(ativo="MNQ 09-26", tipo_operacao="long")
checar("novo_trade manual de ativo MNQ resolve is_simulated=True via Carteira->Conta",
       trade_manual_mnq["is_simulated"] is True, f"(deu {trade_manual_mnq['is_simulated']})")

trade_manual_win = dt.novo_trade(ativo="WIN", tipo_operacao="long")
checar("novo_trade manual de WIN (conta real) mantem is_simulated=False (default)",
       trade_manual_win["is_simulated"] is False, f"(deu {trade_manual_win['is_simulated']})")

trade_manual_desconhecido = dt.novo_trade(ativo="ATIVO_SEM_CARTEIRA_NENHUMA", tipo_operacao="long")
checar("novo_trade de ativo sem carteira cadastrada nao quebra (fica False, sem lookup)",
       trade_manual_desconhecido["is_simulated"] is False)


print("\n=== TESTE 3 — filtro de hedge agora usa tipo_execucao, nao mais string 'MT5' ===")
df_hedge = pd.DataFrame([
    {"id_posicao": 2001, "conta": "MT5", "ativo": "WIN", "contrato": "WINV26",
     "tipo_operacao": "long", "volume": 1, "preco_entrada": 100.0,
     "datetime_entrada": datetime(2026, 8, 14, 10, 0), "preco_atual": 100.0,
     "preco_saida": None, "datetime_saida": None, "status": dt.STATUS_POSICAO_ABERTA,
     "pnl_pontos_final": None, "pnl_reais_final": None, "pnl_usd_final": None,
     "saida_estimada": True, "notas_cronologicas": [], "imagens_em_andamento": [],
     "criado_em": datetime.now(), "atualizado_em": datetime.now()},
    {"id_posicao": 2002, "conta": "MT5", "ativo": "WIN", "contrato": "WINV26",
     "tipo_operacao": "short", "volume": 1, "preco_entrada": 100.5,
     "datetime_entrada": datetime(2026, 8, 14, 10, 5), "preco_atual": 100.5,
     "preco_saida": None, "datetime_saida": None, "status": dt.STATUS_POSICAO_ABERTA,
     "pnl_pontos_final": None, "pnl_reais_final": None, "pnl_usd_final": None,
     "saida_estimada": True, "notas_cronologicas": [], "imagens_em_andamento": [],
     "criado_em": datetime.now(), "atualizado_em": datetime.now()},
    {"id_posicao": 2003, "conta": "cTrader", "ativo": "XAUUSD", "contrato": "XAUUSD",
     "tipo_operacao": "long", "volume": 1, "preco_entrada": 2400.0,
     "datetime_entrada": datetime(2026, 8, 14, 10, 0), "preco_atual": 2400.0,
     "preco_saida": None, "datetime_saida": None, "status": dt.STATUS_POSICAO_ABERTA,
     "pnl_pontos_final": None, "pnl_reais_final": None, "pnl_usd_final": None,
     "saida_estimada": True, "notas_cronologicas": [], "imagens_em_andamento": [],
     "criado_em": datetime.now(), "atualizado_em": datetime.now()},
    {"id_posicao": 2004, "conta": "cTrader", "ativo": "XAUUSD", "contrato": "XAUUSD",
     "tipo_operacao": "short", "volume": 1, "preco_entrada": 2401.0,
     "datetime_entrada": datetime(2026, 8, 14, 10, 5), "preco_atual": 2401.0,
     "preco_saida": None, "datetime_saida": None, "status": dt.STATUS_POSICAO_ABERTA,
     "pnl_pontos_final": None, "pnl_reais_final": None, "pnl_usd_final": None,
     "saida_estimada": True, "notas_cronologicas": [], "imagens_em_andamento": [],
     "criado_em": datetime.now(), "atualizado_em": datetime.now()},
], columns=dt.COLUNAS_POSICOES_ABERTAS)

pares = dt.detectar_pares_hedge(df_hedge)
checar("detectar_pares_hedge forma par pra conta MT5 (hedging)",
       any(p["ativo"] == "WIN" for p in pares), f"(deu {pares})")
checar("detectar_pares_hedge NAO forma par pra conta cTrader (netting)",
       not any(p["ativo"] == "XAUUSD" for p in pares), f"(deu {pares})")


print("\n=== TESTE 4 — regressao: _filtrar_por_tipo_execucao preserva default MT5 pra df sem coluna 'conta' ===")
df_sem_conta = df_hedge.drop(columns=["conta"])
resultado = dt._filtrar_por_tipo_execucao(df_sem_conta, ca.TIPO_EXECUCAO_HEDGING)
checar("sem coluna 'conta', devolve o df intacto (nunca filtra)",
       len(resultado) == len(df_sem_conta))


print("\n=== TESTE 5 — finalizar_posicao: conta NinjaTrader por LOGIN (Fase 5, ===")
print("=== bug real corrigido 2026-08-21) resolve saldo_operacao_usd/fonte_registro ===")
# Desde a Fase 5 (multi-conta), a coluna `conta` de uma posicao NinjaTrader
# NUNCA e o literal "NinjaTrader" -- e o identificador_login da conta
# (ex: "Sim101"). O TESTE 1 acima usa "NinjaTrader" (formato legado) --
# este cobre o formato REAL usado em producao, que era o que a comparacao
# quebrada `conta_linha == "NinjaTrader"` nunca capturava.
login_nt = contas[contas["slug"] == "ninjatrader_sim101"].iloc[0]["identificador_login"]
df5 = pd.DataFrame([
    nova_posicao_rascunho(1005, login_nt, "MNQ 09-26"),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
persistencia.salvar_posicoes_abertas(
    pd.concat([persistencia.carregar_posicoes_abertas(), df5], ignore_index=True))
id_trade_nt_login = dt.finalizar_posicao(1005, {})
diario5 = persistencia.carregar_diario()
trade_nt_login = diario5[diario5["id_trade"] == id_trade_nt_login].iloc[0]
checar("saldo_operacao_usd preenchido pra conta NinjaTrader por login (era None antes do fix)",
       pd.notna(trade_nt_login["saldo_operacao_usd"]) and trade_nt_login["saldo_operacao_usd"] == 5.0,
       f"(deu {trade_nt_login['saldo_operacao_usd']})")
checar("fonte_registro = sync_ninjatrader (era 'manual' antes do fix)",
       trade_nt_login["fonte_registro"] == dt.FONTE_SYNC_NINJATRADER,
       f"(deu {trade_nt_login['fonte_registro']!r})")
checar("is_simulated continua True (ja funcionava via novo_trade, nao regrediu)",
       trade_nt_login["is_simulated"] == True, f"(deu {trade_nt_login['is_simulated']})")
checar("corretora_da_conta_legado resolve login->corretora corretamente",
       ca.corretora_da_conta_legado(login_nt) == "NinjaTrader",
       f"(deu {ca.corretora_da_conta_legado(login_nt)!r})")
checar("corretora_da_conta_legado ainda resolve os literais antigos (regressao)",
       ca.corretora_da_conta_legado("cTrader") == "cTrader"
       and ca.corretora_da_conta_legado("MT5") == "MT5"
       and ca.corretora_da_conta_legado(None) == "MT5")


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
