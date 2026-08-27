"""Teste do gancho de auto-cadastro de ativo (Fase 10, 2026-08-15) —
`contas_ativos.garantir_ativo_conhecido`/`ativo_pendente_revisao`.

TODOS os caminhos de persistencia usados aqui apontam pra um scratch dir.
Producao NUNCA e tocada. Ver CLAUDE.md "Testing conventions".
"""
import shutil
import sys
from pathlib import Path

import pandas as pd

SCRATCH = Path(__file__).parent / "_scratch_parquets_garantir_ativo"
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
persistencia._caminho_diario = lambda: SCRATCH / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: SCRATCH / ".diario.lock"

import contas_ativos as ca  # noqa: E402
import diario_trade as dt  # noqa: E402

falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


print("=== TESTE 1 — ativo pendente_revisao cobre pendente E ausente ===")
checar("ativo que nem existe no catalogo = pendente (nunca confundir 'nao sei' com aprovado)",
       ca.ativo_pendente_revisao("ATIVO_QUE_NUNCA_EXISTIU") is True)
checar("ativo do seed (WIN) NAO e pendente", ca.ativo_pendente_revisao("WIN") is False)


print("\n=== TESTE 2 — ativo ja catalogado: no-op, zero lock ===")
chamadas_salvar = {"n": 0}
_salvar_original = persistencia.salvar_ativos


def _salvar_contador(df):
    chamadas_salvar["n"] += 1
    return _salvar_original(df)


persistencia.salvar_ativos = _salvar_contador
ca.garantir_ativo_conhecido("WIN", "MT5")
checar("ativo ja conhecido nao dispara nenhuma escrita", chamadas_salvar["n"] == 0,
       f"(deu {chamadas_salvar['n']} escritas)")
persistencia.salvar_ativos = _salvar_original


print("\n=== TESTE 3 — ativo novo cria linha pendente_revisao ===")
total_antes = len(ca.listar_ativos(somente_ativos=False))
ca.garantir_ativo_conhecido("GBPUSD", "cTrader")
ativos = ca.listar_ativos(somente_ativos=False)
checar("catalogo ganhou exatamente 1 linha nova", len(ativos) == total_antes + 1,
       f"(tinha {total_antes}, agora {len(ativos)})")
linha = ativos[ativos["nome_broker"] == "GBPUSD"]
checar("GBPUSD apareceu no catalogo", not linha.empty)
linha = linha.iloc[0]
checar("GBPUSD entrou pendente_revisao", linha["status"] == ca.STATUS_ATIVO_PENDENTE)
checar("GBPUSD entrou ativo=False (precisa aprovacao)", not bool(linha["ativo"]))
checar("GBPUSD guardou a corretora certa", linha["corretora"] == "cTrader")
checar("ativo_pendente_revisao('GBPUSD') = True", ca.ativo_pendente_revisao("GBPUSD") is True)


print("\n=== TESTE 4 — chamada dupla e idempotente (nao duplica linha) ===")
total_apos_1a = len(ca.listar_ativos(somente_ativos=False))
ca.garantir_ativo_conhecido("GBPUSD", "cTrader")
total_apos_2a = len(ca.listar_ativos(somente_ativos=False))
checar("segunda chamada pro mesmo ativo nao cria linha nova",
       total_apos_1a == total_apos_2a, f"({total_apos_1a} vs {total_apos_2a})")


print("\n=== TESTE 5 — corretora None vira 'Desconhecida' (nunca quebra) ===")
ca.garantir_ativo_conhecido("ATIVO_SEM_CORRETORA", None)
linha = ca.listar_ativos(somente_ativos=False)
linha = linha[linha["nome_broker"] == "ATIVO_SEM_CORRETORA"].iloc[0]
checar("corretora=None vira 'Desconhecida'", linha["corretora"] == "Desconhecida",
       f"(deu {linha['corretora']!r})")


print("\n=== TESTE 6 — apos aprovar, ativo_pendente_revisao vira False ===")
id_gbpusd = ativos[ativos["nome_broker"] == "GBPUSD"].iloc[0]["id"]
ca.aprovar_ativo_pendente(int(id_gbpusd), moeda="USD", unidade_pontuacao="pips", tamanho_pip=0.0001)
checar("apos aprovar, ativo_pendente_revisao('GBPUSD') = False",
       ca.ativo_pendente_revisao("GBPUSD") is False)


print("\n=== TESTE 7 — recalcular_trades_ativo_aprovado (Fase 13) ===")
ca.garantir_ativo_conhecido("EURJPY", "cTrader")
checar("EURJPY entrou pendente_revisao", ca.ativo_pendente_revisao("EURJPY") is True)

id_trade = dt.registrar_trade({
    "ativo": "EURJPY", "tipo_operacao": "long", "preco_entrada": 190.0,
    "preco_saida": 190.5, "resultado_pontos": 50.0, "lote": 1,
    "data_op": "2026-08-15",
    "datetime_entrada": "2026-08-15T09:00:00", "datetime_saida": "2026-08-15T09:30:00",
    "ativo_pendente_revisao": True,
})
checar("registrar_trade devolveu um id_trade", id_trade is not None)
diario = persistencia.carregar_diario()
linha_pendente = diario[diario["id_trade"] == id_trade].iloc[0]
checar("trade gravado com saldo_operacao_reais None (nao 0.0 enganoso)",
       linha_pendente["saldo_operacao_reais"] is None or pd.isna(linha_pendente["saldo_operacao_reais"]))
checar("trade gravado com ativo_pendente_revisao=True",
       bool(linha_pendente["ativo_pendente_revisao"]) is True)

# Aprova o ativo com valor_ponto conhecido (BRL, evita depender de
# taxa_wdo_proxima/candle real pra este teste isolado).
id_eurjpy = ca.listar_ativos(somente_ativos=False)
id_eurjpy = id_eurjpy[id_eurjpy["nome_broker"] == "EURJPY"].iloc[0]["id"]
ca.aprovar_ativo_pendente(int(id_eurjpy), moeda="BRL", unidade_pontuacao="pips", valor_ponto=2.5)

n_recalculados = dt.recalcular_trades_ativo_aprovado("EURJPY")
checar("recalculou exatamente 1 trade", n_recalculados == 1, f"(deu {n_recalculados})")
diario_apos = persistencia.carregar_diario()
linha_apos = diario_apos[diario_apos["id_trade"] == id_trade].iloc[0]
checar("saldo_operacao_reais recalculado = 50.0 * 2.5 * 1 = 125.0",
       abs(float(linha_apos["saldo_operacao_reais"]) - 125.0) < 0.001,
       f"(deu {linha_apos['saldo_operacao_reais']})")
checar("ativo_pendente_revisao zerado apos recalculo",
       bool(linha_apos["ativo_pendente_revisao"]) is False)

n_segunda_chamada = dt.recalcular_trades_ativo_aprovado("EURJPY")
checar("chamada repetida nao recalcula de novo (flag ja False)", n_segunda_chamada == 0,
       f"(deu {n_segunda_chamada})")


print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
