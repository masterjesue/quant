"""Testes da Fase 3 (sync ao vivo cTrader) — Estagio A: rescopo de `conta`
em `posicoes_abertas`/`tickets_finalizados` e idempotencia por
`(conta, id_posicao)` em `finalizar_posicao`.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir.
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

SCRATCH = Path(__file__).parent / "_scratch_parquets_ctrader"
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
# Gerenciamento de Contas e Carteiras (2026-08-14) — finalizar_posicao
# agora chama contas_ativos.*, que lazy-seeda na 1a leitura; sem isso
# este teste escreveria o catalogo em producao.
persistencia._caminho_ativos = lambda: SCRATCH / "diario_ativos.parquet"
persistencia._caminho_ativos_lock = lambda: SCRATCH / ".ativos.lock"
persistencia._caminho_contas = lambda: SCRATCH / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: SCRATCH / ".contas.lock"
persistencia._caminho_carteiras = lambda: SCRATCH / "diario_carteiras.parquet"

import diario_trade as dt  # noqa: E402

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


def reset():
    for f in SCRATCH.glob("*.parquet"):
        f.unlink()


def pos(pid, conta, ativo, tipo, dt_entrada, preco_entrada, status=None,
        preco_saida=None, dt_saida=None, pnl_pts=None, pnl_reais=None):
    linha = {c: None for c in dt.COLUNAS_POSICOES_ABERTAS}
    linha.update({
        "id_posicao": pid, "conta": conta, "ativo": ativo,
        "contrato": ativo + "Q26", "tipo_operacao": tipo, "volume": 1.0,
        "preco_entrada": preco_entrada,
        "datetime_entrada": pd.Timestamp(dt_entrada),
        "preco_atual": preco_entrada,
        "status": status or dt.STATUS_POSICAO_ABERTA,
        "preco_saida": preco_saida,
        "datetime_saida": pd.Timestamp(dt_saida) if dt_saida else None,
        "pnl_pontos_final": pnl_pts, "pnl_reais_final": pnl_reais,
        "saida_estimada": False,
        "notas_cronologicas": [], "imagens_em_andamento": [],
        "criado_em": datetime.now(), "atualizado_em": datetime.now(),
    })
    return linha


print("\n=== TESTE 1 — sync MT5 nao toca em linha de outra conta ===")
reset()
df_atual = pd.DataFrame([
    pos(555, "MT5", "WDO", "long", "2026-08-11 10:00:00", 5000.0),
    pos(777, "cTrader", "XAUUSD", "long", "2026-08-11 10:05:00", 2400.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
persistencia.salvar_posicoes_abertas(df_atual)

df_mt5 = pd.DataFrame([{
    "ticket": 555, "ativo": "WDO", "contrato": "WDOQ26", "tipo_operacao": "long",
    "volume": 1.0, "preco_entrada": 5000.0, "preco_atual": 5010.0,
    "datetime_entrada": pd.Timestamp("2026-08-11 10:00:00"), "sl": None, "tp": None,
    "profit": 100.0,
}])
resultado = dt.sincronizar_posicoes_abertas(df_mt5)
checar("sync retornou dataframe", resultado is not None)

final = persistencia.carregar_posicoes_abertas()
linha_mt5 = final[final["id_posicao"] == 555].iloc[0]
linha_ct = final[final["id_posicao"] == 777].iloc[0]
checar("linha MT5 foi atualizada (preco_atual)", linha_mt5["preco_atual"] == 5010.0,
       f"(deu {linha_mt5['preco_atual']})")
checar("linha cTrader intocada (preco_entrada)", linha_ct["preco_entrada"] == 2400.0,
       f"(deu {linha_ct['preco_entrada']})")
checar("linha cTrader intocada (ativo)", linha_ct["ativo"] == "XAUUSD",
       f"(deu {linha_ct['ativo']})")
checar("ambas as contas sobrevivem no arquivo final", len(final) == 2, f"(tem {len(final)})")


print("\n=== TESTE 2 — id_posicao colidindo entre contas nao se confunde ===")
reset()

# Passo 1: finaliza uma posicao MT5 com id=999 — tagueia (MT5, 999) como
# finalizado em tickets_finalizados.parquet.
persistencia.salvar_posicoes_abertas(pd.DataFrame([
    pos(999, "MT5", "WDO", "short", "2026-08-11 09:00:00", 5100.0,
        status=dt.STATUS_POSICAO_FECHADA_PENDENTE, preco_saida=5095.0,
        dt_saida="2026-08-11 09:30:00", pnl_pts=5.0, pnl_reais=50.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS))
id_trade_mt5 = dt.finalizar_posicao(999, {"conta": "real"})
checar("finaliza posicao MT5 999", id_trade_mt5 is not None, f"(deu {id_trade_mt5})")

# Passo 2 (sequencial, nao simultaneo): uma posicao cTrader NAO relacionada
# reaproveita numericamente o mesmo id 999 (coincidencia possivel, ids vem
# de esquemas de numeracao diferentes por corretora). Sem a rescopagem por
# conta, o guard antigo (`int(id_posicao) in _tickets_ja_finalizados()`)
# bloquearia esta finalizacao por engano, achando que 999 ja tinha sido
# finalizado (era outro trade, outra conta).
persistencia.salvar_posicoes_abertas(pd.DataFrame([
    pos(999, "cTrader", "XAUUSD", "long", "2026-08-11 11:00:00", 2400.0,
        status=dt.STATUS_POSICAO_FECHADA_PENDENTE, preco_saida=2405.0,
        dt_saida="2026-08-11 11:20:00", pnl_pts=5.0, pnl_reais=25.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS))
id_trade_ct = dt.finalizar_posicao(999, {"conta": "real"})
checar("finaliza posicao cTrader 999 (id colide, conta diferente)",
       id_trade_ct is not None, f"(deu {id_trade_ct})")
checar("gerou 2 trades distintos", id_trade_mt5 != id_trade_ct,
       f"(mt5={id_trade_mt5}, ctrader={id_trade_ct})")

diario = persistencia.carregar_diario()
checar("diario tem os 2 trades", len(diario) == 2, f"(tem {len(diario)})")

trade_ct = diario[diario["id_trade"] == id_trade_ct].iloc[0]
checar("trade cTrader gravou fonte_registro correta",
       trade_ct["fonte_registro"] == dt.FONTE_SYNC_CTRADER,
       f"(deu {trade_ct['fonte_registro']})")

# Passo 3: tentar finalizar 999 de novo agora (rascunho ja removido dos
# dois lados) deve falhar normalmente — idempotencia continua valendo.
id_trade_repeticao = dt.finalizar_posicao(999, {"conta": "real"})
checar("finalizar 999 de novo (sem rascunho) e recusado",
       id_trade_repeticao is None, f"(deu {id_trade_repeticao})")


print("\n=== TESTE 3 — sincronizar_posicoes_ctrader: abre, atualiza, fecha ===")
reset()

df_pos_abertura = pd.DataFrame([{
    "ticket": 55001, "ativo": "XAUUSD", "contrato": "XAUUSD",
    "tipo_operacao": "long", "volume": 1.0, "preco_entrada": 2400.00,
    "datetime_entrada": pd.Timestamp("2026-08-11 09:00:00"),
    "preco_atual": 2400.00, "profit": None, "sl": None, "tp": None,
}])
r1 = dt.sincronizar_posicoes_ctrader(df_pos_abertura, None)
checar("sync retornou dataframe (abertura)", r1 is not None)
linha = persistencia.carregar_posicoes_abertas()
linha55001 = linha[linha["id_posicao"] == 55001].iloc[0]
checar("posicao criada com conta cTrader", linha55001["conta"] == "cTrader",
       f"(deu {linha55001['conta']})")
checar("posicao criada status aberta", linha55001["status"] == dt.STATUS_POSICAO_ABERTA)

# Atualiza preco_atual (posicao continua aberta) — pnl_pontos deve vir em
# PIPS (0.10 / TAMANHO_PIP[XAUUSD]=0.01 = 10 pips), nao delta de preco bruto.
df_pos_atualizada = pd.DataFrame([{
    "ticket": 55001, "ativo": "XAUUSD", "contrato": "XAUUSD",
    "tipo_operacao": "long", "volume": 1.0, "preco_entrada": 2400.00,
    "datetime_entrada": pd.Timestamp("2026-08-11 09:00:00"),
    "preco_atual": 2400.10, "profit": None, "sl": None, "tp": None,
}])
r2 = dt.sincronizar_posicoes_ctrader(df_pos_atualizada, None)
linha55001 = persistencia.carregar_posicoes_abertas()
linha55001 = linha55001[linha55001["id_posicao"] == 55001].iloc[0]
checar("pnl_pontos em pips (10), nao delta bruto (0.10)",
       abs(linha55001["pnl_pontos"] - 10.0) < 0.001, f"(deu {linha55001['pnl_pontos']})")

# Fecha: posicao some do snapshot, deal de fechamento explica o sumico.
deals_fechamento = pd.DataFrame([{
    "position_id": 55001, "deal_id": 900001, "ativo": "XAUUSD",
    "tipo_operacao": "venda", "volume": 1.0, "preco": 2400.50,
    "datetime_execucao": pd.Timestamp("2026-08-11 09:30:00"),
    "eh_fechamento": True, "preco_entrada_fechamento": 2400.00, "volume_fechado": 1.0,
    "pnl_bruto_usd": 50.0, "swap_usd": -0.5, "comissao_usd": 2.0, "pnl_liquido_usd": 47.5,
}])
r3 = dt.sincronizar_posicoes_ctrader(pd.DataFrame(columns=df_pos_abertura.columns), deals_fechamento)
linha55001 = persistencia.carregar_posicoes_abertas()
linha55001 = linha55001[linha55001["id_posicao"] == 55001].iloc[0]
checar("posicao fechada vira fechada_pendente",
       linha55001["status"] == dt.STATUS_POSICAO_FECHADA_PENDENTE,
       f"(deu {linha55001['status']})")
checar("pnl_usd_final = pnl_liquido_usd do deal",
       abs(linha55001["pnl_usd_final"] - 47.5) < 0.001, f"(deu {linha55001['pnl_usd_final']})")
checar("pnl_pontos_final em pips (50), nao delta bruto (0.50)",
       abs(linha55001["pnl_pontos_final"] - 50.0) < 0.001, f"(deu {linha55001['pnl_pontos_final']})")
checar("pnl_reais_final convertido (nao None)", linha55001["pnl_reais_final"] is not None,
       f"(deu {linha55001['pnl_reais_final']})")

print("\n=== TESTE 4 — finalizar_posicao cTrader grava saldo_operacao_usd ===")
id_trade_xau = dt.finalizar_posicao(55001, {"conta": "real"})
checar("finaliza posicao XAUUSD", id_trade_xau is not None, f"(deu {id_trade_xau})")
diario = persistencia.carregar_diario()
trade_xau = diario[diario["id_trade"] == id_trade_xau].iloc[0]
checar("saldo_operacao_usd = 47.5", abs(trade_xau["saldo_operacao_usd"] - 47.5) < 0.001,
       f"(deu {trade_xau['saldo_operacao_usd']})")
checar("saldo_operacao_reais preenchido (conversao WDO)",
       trade_xau["saldo_operacao_reais"] is not None and not pd.isna(trade_xau["saldo_operacao_reais"]),
       f"(deu {trade_xau['saldo_operacao_reais']})")
checar("resultado_pontos em pips (50)", abs(trade_xau["resultado_pontos"] - 50.0) < 0.001,
       f"(deu {trade_xau['resultado_pontos']})")
checar("fonte_registro = sync_ctrader", trade_xau["fonte_registro"] == dt.FONTE_SYNC_CTRADER)


print("\n=== TESTE 5 — auto-cadastro de ativo desconhecido (Fase 11, 2026-08-15) ===")
import contas_ativos as ca  # noqa: E402

reset()
ca._invalidar_cache_ativos()
df_pos_ativo_novo = pd.DataFrame([{
    "ticket": 55099, "ativo": "GBPJPY", "contrato": "GBPJPY",
    "tipo_operacao": "long", "volume": 1.0, "preco_entrada": 190.00,
    "datetime_entrada": pd.Timestamp("2026-08-15 09:00:00"),
    "preco_atual": 190.00, "profit": None, "sl": None, "tp": None,
}])
checar("GBPJPY nao existe no catalogo antes do sync",
       ca.ativo_pendente_revisao("GBPJPY") is True)
r5 = dt.sincronizar_posicoes_ctrader(df_pos_ativo_novo, None)
checar("sync de ativo desconhecido nao falha", r5 is not None)
ativos_apos = ca.listar_ativos(somente_ativos=False)
checar("GBPJPY foi auto-cadastrado como pendente_revisao",
       "GBPJPY" in set(ativos_apos["nome_broker"]))
linha_gbpjpy = ativos_apos[ativos_apos["nome_broker"] == "GBPJPY"].iloc[0]
checar("GBPJPY entrou com corretora cTrader", linha_gbpjpy["corretora"] == "cTrader")
linha55099 = persistencia.carregar_posicoes_abertas()
linha55099 = linha55099[linha55099["id_posicao"] == 55099].iloc[0]
checar("rascunho da posicao marcou ativo_pendente_revisao=True",
       bool(linha55099["ativo_pendente_revisao"]) is True)


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
