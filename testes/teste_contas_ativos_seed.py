"""Testes do catalogo de Ativos/Contas/Carteiras (Gerenciamento de Contas e
Carteiras, 2026-08-14) — Fase 1: seed automatico + CRUD basico.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir.
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_parquets_contas_ativos"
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


print("=== TESTE 1 — seed de Ativos preserva config_backtest.py ===")
ativos = ca.listar_ativos(somente_ativos=False)
checar("seed criou pelo menos WIN/WDO/BIT/XAUUSD/EURUSD/MNQ 09-26",
       set(["WIN", "WDO", "BIT", "XAUUSD", "EURUSD", "MNQ 09-26"]) <= set(ativos["nome_broker"]),
       f"(deu {sorted(ativos['nome_broker'])})")
win = ativos[ativos["nome_broker"] == "WIN"].iloc[0]
checar("WIN e MT5 com pipeline Quant Lab", win["corretora"] == "MT5" and bool(win["tem_pipeline_quant_lab"]))
bit = ativos[ativos["nome_broker"] == "BIT"].iloc[0]
checar("BIT nao tem pipeline Quant Lab (mesmo comportamento de hoje)",
       not bool(bit["tem_pipeline_quant_lab"]))
mnq = ativos[ativos["nome_broker"] == "MNQ 09-26"].iloc[0]
checar("MNQ 09-26 preserva nome_broker com espaco (nunca slugificado)",
       mnq["nome_broker"] == "MNQ 09-26", f"(deu {mnq['nome_broker']!r})")
checar("MNQ 09-26 valor_ponto = 2.0 (US$/pt, CME)", float(mnq["valor_ponto"]) == 2.0)
checar("MNQ 09-26 corretora = NinjaTrader", mnq["corretora"] == "NinjaTrader")
xau = ativos[ativos["nome_broker"] == "XAUUSD"].iloc[0]
checar("XAUUSD unidade_pontuacao = pips", xau["unidade_pontuacao"] == "pips")
checar("XAUUSD tamanho_pip = 0.01", float(xau["tamanho_pip"]) == 0.01)


print("\n=== TESTE 2 — seed de Contas preserva estado implicito de hoje ===")
contas = ca.listar_contas(somente_ativas=False)
checar("seed criou as 3 contas (mt5/ctrader/ninjatrader)", len(contas) == 3, f"(deu {len(contas)})")
mt5 = contas[contas["slug"] == "mt5_btg_real"].iloc[0]
checar("MT5 e conta real hedging", mt5["tipo_conta"] == "real" and mt5["tipo_execucao"] == "hedging")
nt = contas[contas["slug"] == "ninjatrader_sim101"].iloc[0]
checar("NinjaTrader Sim101 e conta SIMULADOR netting",
       nt["tipo_conta"] == "simulador" and nt["tipo_execucao"] == "netting")
ct = contas[contas["slug"] == "ctrader_real_6112712"].iloc[0]
checar("cTrader e conta real netting", ct["tipo_conta"] == "real" and ct["tipo_execucao"] == "netting")
checar("nenhuma conta guarda segredo (credenciais_ref e so ponteiro/None)",
       set(contas["credenciais_ref"].dropna()) <= {"CTRADER_OPENAPI"})


print("\n=== TESTE 3 — seed de Carteiras agrupa os ativos hardcoded de hoje ===")
carteiras = ca.listar_carteiras(somente_ativas=False)
checar("seed criou 3 carteiras", len(carteiras) == 3, f"(deu {len(carteiras)})")
win_wdo = carteiras[carteiras["slug"] == "win_wdo_real"].iloc[0]
checar("carteira WIN/WDO aponta pra conta MT5", win_wdo["conta_id"] == int(mt5["id"]))
checar("carteira WIN/WDO agrupa WIN/WDO/BIT", set(win_wdo["ativos"]) == {"WIN", "WDO", "BIT"})
mnq_carteira = carteiras[carteiras["slug"] == "mnq_treino_apex"].iloc[0]
checar("carteira MNQ aponta pra conta NinjaTrader Sim101", mnq_carteira["conta_id"] == int(nt["id"]))


print("\n=== TESTE 4 — funcoes derivadas batem com as constantes antigas ===")
import config_backtest as cfg  # noqa: E402
checar("ativos_por_corretora('cTrader') == cfg.ATIVOS_CTRADER (mesmo conjunto)",
       set(ca.ativos_por_corretora("cTrader")) == set(cfg.ATIVOS_CTRADER),
       f"(deu {ca.ativos_por_corretora('cTrader')} vs {cfg.ATIVOS_CTRADER})")
checar("ativos_por_corretora('NinjaTrader') == cfg.ATIVOS_NINJATRADER",
       set(ca.ativos_por_corretora("NinjaTrader")) == set(cfg.ATIVOS_NINJATRADER))
checar("valor_ponto('WDO') == cfg.VALOR_PONTO['WDO']",
       ca.valor_ponto("WDO") == cfg.VALOR_PONTO["WDO"])
checar("valor_ponto(ativo inexistente) = None, nunca erro", ca.valor_ponto("ATIVO_FANTASMA") is None)
checar("moeda_ativo('XAUUSD') == cfg.MOEDA_ATIVO['XAUUSD']",
       ca.moeda_ativo("XAUUSD") == cfg.MOEDA_ATIVO["XAUUSD"])
checar("ativos_motor() == cfg.ATIVOS (so WIN/WDO, NAO inclui XAUUSD/EURUSD/BIT)",
       set(ca.ativos_motor()) == set(cfg.ATIVOS),
       f"(deu {ca.ativos_motor()} vs {cfg.ATIVOS})")
checar("ativos_quant_lab() == cfg.ATIVOS_QUANT_LAB (WIN/WDO/XAUUSD/EURUSD)",
       set(ca.ativos_quant_lab()) == set(cfg.ATIVOS_QUANT_LAB),
       f"(deu {ca.ativos_quant_lab()} vs {cfg.ATIVOS_QUANT_LAB})")
checar("ativos_motor() e ativos_quant_lab() sao conjuntos DIFERENTES (bug real evitado)",
       set(ca.ativos_motor()) != set(ca.ativos_quant_lab()))


print("\n=== TESTE 5 — resolver_conta_legado preserva default universal MT5 ===")
checar("resolver_conta_legado(None) resolve pra mt5_btg_real (nunca None)",
       ca.resolver_conta_legado(None) == int(mt5["id"]))
checar("resolver_conta_legado('MT5') resolve pra mt5_btg_real",
       ca.resolver_conta_legado("MT5") == int(mt5["id"]))
checar("resolver_conta_legado('cTrader') resolve pra ctrader_real_6112712",
       ca.resolver_conta_legado("cTrader") == int(ct["id"]))
checar("resolver_conta_legado('NinjaTrader') resolve pra ninjatrader_sim101 (unica ativa)",
       ca.resolver_conta_legado("NinjaTrader") == int(nt["id"]))
checar("resolver_conta_legado('CorretoraQueNaoExiste') = None",
       ca.resolver_conta_legado("CorretoraInexistente") is None)


print("\n=== TESTE 6 — CRUD basico de Ativo ===")
id_novo_ativo = ca.criar_ativo("NQ 09-26", "Nasdaq Cheio (teste)", "NinjaTrader", "USD", "pts", valor_ponto=20.0)
checar("criar_ativo devolveu um id", id_novo_ativo is not None and id_novo_ativo > 0)
ok_editar = ca.editar_ativo(id_novo_ativo, nome_exibicao="Nasdaq Cheio (editado)")
checar("editar_ativo funcionou", ok_editar)
ativos_pos_edicao = ca.listar_ativos(somente_ativos=False)
linha_editada = ativos_pos_edicao[ativos_pos_edicao["id"] == id_novo_ativo].iloc[0]
checar("edicao persistiu", linha_editada["nome_exibicao"] == "Nasdaq Cheio (editado)")
ok_desativar = ca.desativar_ativo(id_novo_ativo)
checar("desativar_ativo funcionou (soft-delete)", ok_desativar)
ativos_ativos_apos = ca.listar_ativos(somente_ativos=True)
checar("ativo desativado sai da listagem 'somente_ativos'",
       id_novo_ativo not in set(ativos_ativos_apos["id"]))


print("\n=== TESTE 7 — auto-descoberta de ativo (idempotente) ===")
id_desc_1 = ca.registrar_ativo_auto_descoberto("XYZ 12-26", "NinjaTrader")
id_desc_2 = ca.registrar_ativo_auto_descoberto("XYZ 12-26", "NinjaTrader")
checar("auto-descoberta e idempotente (mesmo id nas 2 chamadas)", id_desc_1 == id_desc_2)
linha_desc = ca.listar_ativos(somente_ativos=False)
linha_desc = linha_desc[linha_desc["id"] == id_desc_1].iloc[0]
checar("ativo auto-descoberto entra como pendente_revisao",
       linha_desc["status"] == ca.STATUS_ATIVO_PENDENTE)
checar("ativo auto-descoberto NAO entra ativo (precisa aprovacao humana)",
       not bool(linha_desc["ativo"]))
ok_aprovar = ca.aprovar_ativo_pendente(id_desc_1, moeda="USD", unidade_pontuacao="pts", valor_ponto=5.0)
checar("aprovar_ativo_pendente funcionou", ok_aprovar)
linha_aprovada = ca.listar_ativos(somente_ativos=True)
checar("apos aprovar, ativo aparece na listagem normal",
       id_desc_1 in set(linha_aprovada["id"]))


print("\n=== TESTE 8 — excluir_conta bloqueia se carteira ainda referencia ===")
ok_excluir_bloqueado = ca.excluir_conta(int(mt5["id"]))
checar("excluir_conta recusa quando ha carteira referenciando (integridade)",
       ok_excluir_bloqueado is False)
id_conta_orfa = ca.criar_conta("Conta Teste Sem Carteira", "cTrader", "simulador", "netting")
ok_excluir_orfa = ca.excluir_conta(id_conta_orfa)
checar("excluir_conta funciona quando NAO ha carteira referenciando", ok_excluir_orfa)


print("\n=== TESTE 9 — CRUD basico de Carteira ===")
id_nova_carteira = ca.criar_carteira("Carteira Teste", int(ct["id"]), ["XAUUSD"])
checar("criar_carteira devolveu um id", id_nova_carteira is not None and id_nova_carteira > 0)
ok_editar_cart = ca.editar_carteira(id_nova_carteira, ativos=["XAUUSD", "EURUSD"])
checar("editar_carteira funcionou", ok_editar_cart)
ok_excluir_carteira = ca.excluir_carteira(id_nova_carteira)
checar("excluir_carteira (hard delete, sem checagem de integridade) funcionou", ok_excluir_carteira)


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
