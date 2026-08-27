"""
Testa o Item C revisado do pacote de vitórias rápidas vs. KTrader
(2026-08-21): R:R mínimo cadastrado NA CARTEIRA (`contas_ativos.
criar_carteira`/`editar_carteira`) + R EXECUTADO real por trade
(`dt.r_multiple_trade`, via `dt.calcular_estatisticas(id_carteira=...)`).

O que precisa valer:
  1. carteira criada com `risco_retorno_minimo` -> `calcular_estatisticas`
     devolve esse valor fixo em `risco_retorno_minimo`, mesmo sem trade
     nenhum ainda (n=0)
  2. `media_r_win`/`media_r_loss` calculados corretamente a partir de
     `resultado_pontos`/`stop_pontos` reais (não digitados)
  3. trade sem `stop_pontos` é excluído da média (`.dropna()`), não vira 0
  4. sem `id_carteira` passado -> `risco_retorno_minimo` vem None, sem estourar
  5. `editar_carteira` consegue atualizar `risco_retorno_minimo` depois

Roda direto: `python testes/teste_risco_retorno_carteira.py`. Sai != 0 se falhar.
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
import persistencia  # noqa: E402
import contas_ativos as ca  # noqa: E402
import diario_trade as dt  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


scratch = Path(tempfile.mkdtemp(prefix="teste_risco_retorno_carteira_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_ativos = lambda: scratch / "diario_ativos.parquet"
persistencia._caminho_ativos_lock = lambda: scratch / ".ativos.lock"
persistencia._caminho_contas = lambda: scratch / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: scratch / ".contas.lock"
persistencia._caminho_carteiras = lambda: scratch / "diario_carteiras.parquet"

try:
    print("\n=== carteira com R:R mínimo, sem trade nenhum ainda ===")
    id_conta = ca.criar_conta("Conta Teste", "MT5", "real", "hedging")
    id_carteira = ca.criar_carteira("Carteira Teste", id_conta, ["WIN"], risco_retorno_minimo=3.0)
    stats_vazio = dt.calcular_estatisticas(id_carteira=id_carteira)
    checar(stats_vazio["risco_retorno_minimo"] == 3.0,
           f"carteira vazia já mostra R:R mínimo cadastrado (3.0) — veio {stats_vazio['risco_retorno_minimo']}")
    checar(stats_vazio["media_r_win"] is None and stats_vazio["media_r_loss"] is None,
           "sem trade nenhum -> médias de R vêm None, não 0")

    print("\n=== sem id_carteira -> risco_retorno_minimo None, sem estourar ===")
    stats_sem_carteira = dt.calcular_estatisticas()
    checar(stats_sem_carteira["risco_retorno_minimo"] is None, "sem id_carteira -> None")

    print("\n=== massa de trades com R conhecido ===")
    # 2 wins: R=3.0 (30/10) e R=5.0 (50/10) -> média 4.0
    dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long",
                        "stop_pontos": 10, "resultado_pontos": 30, "saldo_operacao_reais": 300.0})
    dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WIN", "tipo_operacao": "long",
                        "stop_pontos": 10, "resultado_pontos": 50, "saldo_operacao_reais": 500.0})
    # 1 loss: R=-1.0 (-10/10)
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "short",
                        "stop_pontos": 10, "resultado_pontos": -10, "saldo_operacao_reais": -100.0})
    # 1 win SEM stop_pontos -> não pode contaminar a média (~30% da base real assim)
    dt.registrar_trade({"data_op": "2026-01-08", "ativo": "WIN", "tipo_operacao": "long",
                        "stop_pontos": None, "resultado_pontos": None, "saldo_operacao_reais": 150.0})

    stats = dt.calcular_estatisticas(id_carteira=id_carteira)
    checar(stats["num_operacoes"] == 4, f"4 trades no total -> veio {stats['num_operacoes']}")
    checar(abs(stats["media_r_win"] - 4.0) < 1e-9,
           f"media_r_win = (3.0+5.0)/2 = 4.0 (trade sem stop excluído) — veio {stats['media_r_win']}")
    checar(abs(stats["media_r_loss"] - (-1.0)) < 1e-9,
           f"media_r_loss = -1.0 (só 1 loss) — veio {stats['media_r_loss']}")
    checar(stats["risco_retorno_minimo"] == 3.0, "R:R mínimo da carteira continua 3.0")

    print("\n=== editar_carteira atualiza risco_retorno_minimo ===")
    ca.editar_carteira(id_carteira, risco_retorno_minimo=2.0)
    stats_editado = dt.calcular_estatisticas(id_carteira=id_carteira)
    checar(stats_editado["risco_retorno_minimo"] == 2.0,
           f"depois de editar_carteira(risco_retorno_minimo=2.0) -> veio {stats_editado['risco_retorno_minimo']}")

    print("\n=== Item H (Fase 2, 2026-08-24): carteira com moeda/saldo/meta ===")
    id_conta_usd = ca.criar_conta("Conta cTrader Teste", "cTrader", "real", "netting")
    id_carteira_usd = ca.criar_carteira("Carteira USD Teste", id_conta_usd, ["XAUUSD"],
                                         moeda="USD", saldo_inicial=1000.0, meta_lucro=500.0)
    carteiras = ca.listar_carteiras(somente_ativas=False)
    linha_usd = carteiras[carteiras["id"] == id_carteira_usd].iloc[0]
    checar(linha_usd["moeda"] == "USD", f"moeda persistida -> veio {linha_usd['moeda']}")
    checar(linha_usd["saldo_inicial"] == 1000.0, f"saldo_inicial persistido -> veio {linha_usd['saldo_inicial']}")
    checar(linha_usd["meta_lucro"] == 500.0, f"meta_lucro persistido -> veio {linha_usd['meta_lucro']}")

    print("\n=== carteira sem moeda/saldo/meta -> None (não quebra parquet antigo) ===")
    carteira_sem_moeda = carteiras[carteiras["id"] == id_carteira].iloc[0]
    checar(pd.isna(carteira_sem_moeda["moeda"]), "carteira antiga sem moeda -> NaN/None, não erro")

    print("\n=== card de status usa saldo NATIVO da carteira (USD, não BRL) ===")
    dt.registrar_trade({"data_op": "2026-01-10", "ativo": "XAUUSD", "tipo_operacao": "long",
                        "saldo_operacao_reais": 500.0, "saldo_operacao_usd": 100.0})
    stats_usd = dt.calcular_estatisticas(ativos=["XAUUSD"], id_carteira=id_carteira_usd)
    checar(stats_usd["moeda"] == "USD", f"calcular_estatisticas resolve moeda USD pelo ativo -> veio {stats_usd['moeda']}")
    checar(abs(stats_usd["saldo_total"] - 100.0) < 1e-9,
           f"saldo_total usa saldo_operacao_usd (100.0), não saldo_operacao_reais (500.0) -> veio {stats_usd['saldo_total']}")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
