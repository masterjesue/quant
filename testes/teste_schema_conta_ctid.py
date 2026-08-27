"""Teste do schema `ctid_trader_account_id` (Fase 18, Troca de Conta
Real/Demo cTrader via UI, 2026-08-18) — `contas_ativos.py`.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir.
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_parquets_ctid"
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


print("=== TESTE 1 — coluna existe no schema ===")
checar("ctid_trader_account_id em COLUNAS_CONTAS", "ctid_trader_account_id" in ca.COLUNAS_CONTAS)


print("\n=== TESTE 2 — seed preenche ctid da conta cTrader real ===")
df = ca.listar_contas(somente_ativas=False)
linha_ctrader = df[df["slug"] == "ctrader_real_6112712"]
checar("conta ctrader_real_6112712 existe no seed", not linha_ctrader.empty)
if not linha_ctrader.empty:
    ctid = linha_ctrader.iloc[0]["ctid_trader_account_id"]
    checar("ctid_trader_account_id preenchido (não-nulo)", ctid is not None and not (ctid != ctid))
    if ctid is not None:
        checar("ctid_trader_account_id é inteiro (45829200, conta real conhecida)",
               int(ctid) == 45829200, f"(deu {ctid})")

linha_mt5 = df[df["slug"] == "mt5_btg_real"]
checar("conta MT5 tem ctid_trader_account_id nulo (campo não se aplica)",
       linha_mt5.empty or linha_mt5.iloc[0]["ctid_trader_account_id"] is None
       or linha_mt5.iloc[0]["ctid_trader_account_id"] != linha_mt5.iloc[0]["ctid_trader_account_id"])


print("\n=== TESTE 3 — editar_conta aceita ctid_trader_account_id (genérico) ===")
id_demo = ca.criar_conta(
    "cTrader Demo (teste)", corretora="cTrader", tipo_conta=ca.TIPO_CONTA_SIMULADOR,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, credenciais_ref="CTRADER_OPENAPI",
    identificador_login="5873566",
)
checar("criar_conta devolveu um id", id_demo is not None)
ok = ca.editar_conta(id_demo, ctid_trader_account_id=99999999)
checar("editar_conta aceitou ctid_trader_account_id", ok)
df2 = ca.listar_contas(somente_ativas=False)
linha_demo = df2[df2["id"] == id_demo]
checar("ctid gravado corretamente na linha Demo",
       not linha_demo.empty and int(linha_demo.iloc[0]["ctid_trader_account_id"]) == 99999999)


print("\n=== TESTE 4 — resolver_ou_registrar_conta_ativa não quebra com a coluna nova ===")
novo_id = ca.resolver_ou_registrar_conta_ativa(
    corretora="MT5", identificador_login="99999999", tipo_conta_detectado=ca.TIPO_CONTA_REAL,
    tipo_execucao=ca.TIPO_EXECUCAO_HEDGING, nome_exibicao_sugerido="MT5 Teste",
)
checar("resolver_ou_registrar_conta_ativa devolveu id válido", novo_id is not None)
df3 = ca.listar_contas(somente_ativas=False)
linha_nova = df3[df3["id"] == novo_id]
checar("linha nova tem ctid_trader_account_id nulo (MT5, campo não se aplica)",
       not linha_nova.empty and (linha_nova.iloc[0]["ctid_trader_account_id"] is None
       or linha_nova.iloc[0]["ctid_trader_account_id"] != linha_nova.iloc[0]["ctid_trader_account_id"]))


print("\n=== TESTE 5 — ativar_conta desativa a(s) outra(s) conta(s) da MESMA corretora ===")
id_real_teste = ca.criar_conta(
    "cTrader Real (teste)", corretora="cTrader", tipo_conta=ca.TIPO_CONTA_REAL,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, credenciais_ref="CTRADER_OPENAPI",
    identificador_login="111", ativa=True,
)
ok5 = ca.ativar_conta(id_demo)
checar("ativar_conta devolveu True", ok5)
df5 = ca.listar_contas(somente_ativas=False)
linha_real_teste = df5[df5["id"] == id_real_teste].iloc[0]
linha_demo_apos = df5[df5["id"] == id_demo].iloc[0]
checar("conta Demo ficou ativa", bool(linha_demo_apos["ativa"]))
checar("conta Real (teste) irmã foi desativada", not bool(linha_real_teste["ativa"]))
checar("conta MT5 de outra corretora não foi tocada",
       bool(df5[df5["id"] == novo_id].iloc[0]["ativa"]))


print("\n=== TESTE 6 — regras_prop_firm (conta de avaliacao/financiada, 2026-08-20) ===")
checar("regras_prop_firm em COLUNAS_CONTAS", "regras_prop_firm" in ca.COLUNAS_CONTAS)
id_prop = ca.criar_conta(
    "Tradeify Select 50K (teste)", corretora="NinjaTrader", tipo_conta=ca.TIPO_CONTA_SIMULADOR,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, identificador_login="TDFYSL_TESTE", ativa=True,
)
regras = {
    "prop_firm": "Tradeify", "programa": "Select 50K", "saldo_inicial": 50000.0,
    "tipo_drawdown": "trailing", "valor_drawdown_maximo": 2000.0, "meta_lucro": 3000.0,
    "percentual_consistencia": 40.0, "dias_minimos_operados": 3,
    "limite_perda_diaria": None, "percentual_taxa_mesa": 10.0, "fase": "avaliacao",
}
ok6 = ca.editar_conta(id_prop, regras_prop_firm=regras)
checar("editar_conta aceitou regras_prop_firm", ok6)
df6 = ca.listar_contas(somente_ativas=False)
linha_prop = df6[df6["id"] == id_prop].iloc[0]
checar("dict de regras sobrevive ao round-trip via parquet",
       isinstance(linha_prop["regras_prop_firm"], dict) and linha_prop["regras_prop_firm"].get("valor_drawdown_maximo") == 2000.0,
       f"(deu {linha_prop['regras_prop_firm']})")
checar("outras contas (sem regras_prop_firm) continuam None/NaN, sem quebrar",
       df6[df6["id"] == novo_id].iloc[0]["regras_prop_firm"] is None
       or (not isinstance(df6[df6["id"] == novo_id].iloc[0]["regras_prop_firm"], dict)))


print("\n=== TESTE 7 — ativar_conta (toggle manual) respeita multi-conta NinjaTrader (2026-08-20) ===")
id_sim_toggle = ca.criar_conta(
    "NinjaTrader Sim101 (toggle teste)", corretora="NinjaTrader", tipo_conta=ca.TIPO_CONTA_SIMULADOR,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, identificador_login="Sim101-toggle", ativa=True,
)
ok7 = ca.ativar_conta(id_prop)  # id_prop e a conta Tradeify (NinjaTrader) do TESTE 6
checar("ativar_conta (NinjaTrader) devolveu True", ok7)
df7 = ca.listar_contas(somente_ativas=False)
checar("ativar_conta NAO desativa a irma NinjaTrader (multi-conta legitima)",
       bool(df7[df7["id"] == id_sim_toggle].iloc[0]["ativa"]))
checar("a propria conta (Tradeify) ficou ativa",
       bool(df7[df7["id"] == id_prop].iloc[0]["ativa"]))
# Regressao: cTrader/MT5 continuam desativando a irma via ativar_conta.
id_ct_a = ca.criar_conta(
    "cTrader A (toggle teste)", corretora="cTrader-t7", tipo_conta=ca.TIPO_CONTA_REAL,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, identificador_login="AAA", ativa=True,
)
id_ct_b = ca.criar_conta(
    "cTrader B (toggle teste)", corretora="cTrader-t7", tipo_conta=ca.TIPO_CONTA_SIMULADOR,
    tipo_execucao=ca.TIPO_EXECUCAO_NETTING, identificador_login="BBB", ativa=False,
)
ca.ativar_conta(id_ct_b)
df7b = ca.listar_contas(somente_ativas=False)
checar("ativar_conta (nao-NinjaTrader) continua desativando a irma — regressao",
       not bool(df7b[df7b["id"] == id_ct_a].iloc[0]["ativa"])
       and bool(df7b[df7b["id"] == id_ct_b].iloc[0]["ativa"]))

print("\n=== TESTE 8 — desativar_conta funciona como toggle OFF individual ===")
ok8 = ca.desativar_conta(id_ct_b)
checar("desativar_conta devolveu True", ok8)
df8 = ca.listar_contas(somente_ativas=False)
checar("conta desativada individualmente, sem afetar outras",
       not bool(df8[df8["id"] == id_ct_b].iloc[0]["ativa"]))


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
