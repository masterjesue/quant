"""Testes da integracao NinjaTrader (treino Apex, 2026-08-12) — Estagio C:
`sincronizar_posicoes_ninjatrader`, incluindo o caso real de fechamento
PARCIAL (bracket order com alvo cobrindo 1 de N contratos) confirmado ao
vivo contra a conta Sim101 nesta sessao.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir.
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

SCRATCH = Path(__file__).parent / "_scratch_parquets_ninjatrader"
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
        preco_saida=None, dt_saida=None, pnl_pts=None, pnl_usd=None, pnl_reais=None):
    linha = {c: None for c in dt.COLUNAS_POSICOES_ABERTAS}
    linha.update({
        "id_posicao": pid, "conta": conta, "ativo": ativo,
        "contrato": ativo, "tipo_operacao": tipo, "volume": 1.0,
        "preco_entrada": preco_entrada,
        "datetime_entrada": pd.Timestamp(dt_entrada),
        "preco_atual": preco_entrada,
        "status": status or dt.STATUS_POSICAO_ABERTA,
        "preco_saida": preco_saida,
        "datetime_saida": pd.Timestamp(dt_saida) if dt_saida else None,
        "pnl_pontos_final": pnl_pts, "pnl_usd_final": pnl_usd, "pnl_reais_final": pnl_reais,
        "saida_estimada": False,
        "notas_cronologicas": [], "imagens_em_andamento": [],
        "criado_em": datetime.now(), "atualizado_em": datetime.now(),
    })
    return linha


print("\n=== TESTE 1 — sync NinjaTrader nao toca em linha de outra conta ===")
reset()
df_atual = pd.DataFrame([
    pos(555, "MT5", "WDO", "long", "2026-08-12 10:00:00", 5000.0),
    pos(888, "NinjaTrader", "MNQ 09-26", "short", "2026-08-12 10:05:00", 24197.25),
], columns=dt.COLUNAS_POSICOES_ABERTAS)
persistencia.salvar_posicoes_abertas(df_atual)

resultado = dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader", {"MNQ 09-26": {"direcao": -2, "preco_entrada": 24197.25}}, [])
checar("sync retornou dataframe", resultado is not None)

final = persistencia.carregar_posicoes_abertas()
linha_mt5 = final[final["id_posicao"] == 555].iloc[0]
checar("linha MT5 intocada (preco_entrada)", linha_mt5["preco_entrada"] == 5000.0,
       f"(deu {linha_mt5['preco_entrada']})")
checar("ambas as contas sobrevivem no arquivo final", len(final) == 2, f"(tem {len(final)})")
linha_nt = final[final["conta"] == "NinjaTrader"].iloc[0]
checar("posicao NinjaTrader existente foi atualizada (nao duplicada)",
       len(final[final["conta"] == "NinjaTrader"]) == 1, f"(tem {len(final[final['conta']=='NinjaTrader'])})")
checar("volume atualizado pra 2 (abs da direcao)", linha_nt["volume"] == 2.0,
       f"(deu {linha_nt['volume']})")


print("\n=== TESTE 2 — id_posicao colidindo entre contas nao se confunde ===")
reset()
persistencia.salvar_posicoes_abertas(pd.DataFrame([
    pos(999, "MT5", "WDO", "short", "2026-08-12 09:00:00", 5100.0,
        status=dt.STATUS_POSICAO_FECHADA_PENDENTE, preco_saida=5095.0,
        dt_saida="2026-08-12 09:30:00", pnl_pts=5.0, pnl_reais=50.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS))
id_trade_mt5 = dt.finalizar_posicao(999, {"conta": "real"})
checar("finaliza posicao MT5 999", id_trade_mt5 is not None, f"(deu {id_trade_mt5})")

persistencia.salvar_posicoes_abertas(pd.DataFrame([
    pos(999, "NinjaTrader", "MNQ 09-26", "long", "2026-08-12 11:00:00", 24000.0,
        status=dt.STATUS_POSICAO_FECHADA_PENDENTE, preco_saida=24010.0,
        dt_saida="2026-08-12 11:20:00", pnl_pts=10.0, pnl_usd=20.0, pnl_reais=100.0),
], columns=dt.COLUNAS_POSICOES_ABERTAS))
id_trade_nt = dt.finalizar_posicao(999, {"conta": "real"})
checar("finaliza posicao NinjaTrader 999 (id colide, conta diferente)",
       id_trade_nt is not None, f"(deu {id_trade_nt})")
checar("gerou 2 trades distintos", id_trade_mt5 != id_trade_nt,
       f"(mt5={id_trade_mt5}, ninjatrader={id_trade_nt})")

diario = persistencia.carregar_diario()
trade_nt = diario[diario["id_trade"] == id_trade_nt].iloc[0]
checar("trade NinjaTrader gravou fonte_registro correta",
       trade_nt["fonte_registro"] == dt.FONTE_SYNC_NINJATRADER,
       f"(deu {trade_nt['fonte_registro']})")
checar("trade NinjaTrader gravou saldo_operacao_usd",
       abs(trade_nt["saldo_operacao_usd"] - 20.0) < 0.001,
       f"(deu {trade_nt['saldo_operacao_usd']})")
checar("trade NinjaTrader gravou is_simulated=True (separa métricas real x simulador)",
       trade_nt["is_simulated"] == True,
       f"(deu {trade_nt['is_simulated']})")


print("\n=== TESTE 3 — sincronizar_posicoes_ninjatrader: abre, fechamento PARCIAL, fecha de vez ===")
reset()

# Abertura: 2 contratos short em MNQ 09-26 (mesmo cenario real observado
# ao vivo contra a Sim101 nesta sessao).
r1 = dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader", {"MNQ 09-26": {"direcao": -2, "preco_entrada": 24197.25}}, [])
checar("sync retornou dataframe (abertura)", r1 is not None)
linha = persistencia.carregar_posicoes_abertas()
aberta = linha[linha["ativo"] == "MNQ 09-26"].iloc[0]
checar("posicao criada com conta NinjaTrader", aberta["conta"] == "NinjaTrader",
       f"(deu {aberta['conta']})")
checar("posicao criada status aberta", aberta["status"] == dt.STATUS_POSICAO_ABERTA)
checar("volume inicial = 2", aberta["volume"] == 2.0, f"(deu {aberta['volume']})")
id_pos_sintetico = aberta["id_posicao"]

# Fechamento PARCIAL — 1 dos 2 contratos e coberto pelo alvo, PnL +US$50
# (cenario real: entrada 24197.25 short, alvo 24172.25, 25 pontos x US$2).
# A posicao continua aparecendo em `posicoes_atuais` (ainda resta 1
# contrato), entao o status NAO deve virar fechada_pendente ainda.
r2 = dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader",
    {"MNQ 09-26": {"direcao": -1, "preco_entrada": 24197.25}},
    [{"ativo": "MNQ 09-26", "preco_saida": 24172.25, "pnl_usd": 50.0,
      "datetime_execucao": datetime(2026, 8, 12, 12, 0, 0)}],
)
linha = persistencia.carregar_posicoes_abertas()
parcial = linha[linha["ativo"] == "MNQ 09-26"].iloc[0]
checar("apos fechamento parcial, status CONTINUA aberta",
       parcial["status"] == dt.STATUS_POSICAO_ABERTA, f"(deu {parcial['status']})")
checar("volume caiu pra 1 (abs da nova direcao)", parcial["volume"] == 1.0,
       f"(deu {parcial['volume']})")
checar("pnl_usd_final acumulou os US$50 do fechamento parcial",
       abs(parcial["pnl_usd_final"] - 50.0) < 0.001, f"(deu {parcial['pnl_usd_final']})")
checar("nota automatica do fechamento parcial foi gravada",
       len(dt._para_lista(parcial["notas_cronologicas"])) == 1,
       f"(tem {len(dt._para_lista(parcial['notas_cronologicas']))})")
checar("id_posicao sintetico preservado (mesma posicao, nao duplicou)",
       parcial["id_posicao"] == id_pos_sintetico,
       f"(era {id_pos_sintetico}, virou {parcial['id_posicao']})")

# Fechamento FINAL — o ultimo contrato fecha (stop, prejuizo -US$10). A
# posicao some de `posicoes_atuais` (MarketPosition volta a 0).
r3 = dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader",
    {},
    [{"ativo": "MNQ 09-26", "preco_saida": 24202.25, "pnl_usd": -10.0,
      "datetime_execucao": datetime(2026, 8, 12, 12, 30, 0)}],
)
linha = persistencia.carregar_posicoes_abertas()
final = linha[linha["ativo"] == "MNQ 09-26"].iloc[0]
checar("posicao fechada vira fechada_pendente",
       final["status"] == dt.STATUS_POSICAO_FECHADA_PENDENTE, f"(deu {final['status']})")
checar("pnl_usd_final = ACUMULADO das 2 pernas (50 - 10 = 40), nao so a ultima",
       abs(final["pnl_usd_final"] - 40.0) < 0.001, f"(deu {final['pnl_usd_final']})")
checar("preco_saida = da ULTIMA perna (24202.25)", final["preco_saida"] == 24202.25,
       f"(deu {final['preco_saida']})")
checar("pnl_reais_final convertido (nao None)", final["pnl_reais_final"] is not None,
       f"(deu {final['pnl_reais_final']})")
checar("nota do fechamento parcial sobreviveu ate o fechamento final",
       len(dt._para_lista(final["notas_cronologicas"])) == 1,  # só a perna parcial grava nota automática; a perna final não passa pelo branch "ainda aberta" — fica registrada via preco_saida/pnl_usd_final/status mesmo
       f"(tem {len(dt._para_lista(final['notas_cronologicas']))})")


print("\n=== TESTE 4 — sync sem confirmacao de fechamento nao inventa dado ===")
reset()
dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader", {"MNQ 09-26": {"direcao": 1, "preco_entrada": 24000.0}}, [])
# posicao some de posicoes_atuais mas SEM fechamento correspondente em
# fechamentos_novos — deve continuar aberta (tenta de novo no proximo ciclo).
dt.sincronizar_posicoes_ninjatrader("NinjaTrader", {}, [])
linha = persistencia.carregar_posicoes_abertas()
ainda_aberta = linha[linha["ativo"] == "MNQ 09-26"].iloc[0]
checar("sem confirmacao de fechamento, status continua aberta",
       ainda_aberta["status"] == dt.STATUS_POSICAO_ABERTA, f"(deu {ainda_aberta['status']})")


print("\n=== TESTE 5 — auto-cadastro de ativo (gap fechado 2026-08-20) ===")
reset()
import contas_ativos  # noqa: E402
dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader", {"MNQ 09-26": {"direcao": 1, "preco_entrada": 24000.0}}, [])
linha_conhecido = persistencia.carregar_posicoes_abertas()
linha_conhecido = linha_conhecido[linha_conhecido["ativo"] == "MNQ 09-26"].iloc[0]
checar("ativo ja catalogado (MNQ 09-26, seed) nao fica pendente",
       linha_conhecido["ativo_pendente_revisao"] is False or linha_conhecido["ativo_pendente_revisao"] == False,  # noqa: E712
       f"(deu {linha_conhecido['ativo_pendente_revisao']})")

dt.sincronizar_posicoes_ninjatrader(
    "NinjaTrader-Tradeify", {"ES 12-26": {"direcao": -1, "preco_entrada": 5900.0}}, [])
linha_novo = persistencia.carregar_posicoes_abertas()
linha_novo = linha_novo[linha_novo["ativo"] == "ES 12-26"].iloc[0]
checar("ativo NUNCA visto (ES 12-26) fica marcado pendente de revisao",
       linha_novo["ativo_pendente_revisao"] is True or linha_novo["ativo_pendente_revisao"] == True,  # noqa: E712
       f"(deu {linha_novo['ativo_pendente_revisao']})")
catalogo = contas_ativos.listar_ativos(somente_ativos=False, status=None)
linha_catalogo = catalogo[catalogo["nome_broker"] == "ES 12-26"]
checar("ES 12-26 entrou no catalogo de Ativos como pendente_revisao",
       not linha_catalogo.empty and linha_catalogo.iloc[0]["status"] == contas_ativos.STATUS_ATIVO_PENDENTE,
       f"(catalogo vazio={linha_catalogo.empty})")


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
