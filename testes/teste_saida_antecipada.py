"""
Testa `dt.avaliou_saida_antecipada` + a agregação equivalente dentro de
`dt.calcular_estatisticas` — Item G da Fase 2 vs. KTrader (2026-08-24):
"Abortou o Plano" medido por RESULTADO real (`tipo_saida=='manual'`), não
por checklist de processo.

O que precisa valer:
  1. `tipo_saida` != 'manual' -> None (stop/breakeven/gain nunca contam)
  2. saída manual no LUCRO -> a_favor=True, pct_capturado = resultado/alvo
  3. saída manual no PREJUÍZO -> a_favor=False, pct_capturado = |resultado|/stop
  4. falta alvo_pontos (caso a_favor) ou stop_pontos (caso contrário) -> None
  5. `calcular_estatisticas` agrega corretamente: n_saida_antecipada,
     pct_saida_antecipada, media_pct_alvo_capturado, media_pct_stop_evitado

Roda direto: `python testes/teste_saida_antecipada.py`. Sai != 0 se falhar.
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402
import diario_trade as dt  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


print("\n=== avaliou_saida_antecipada — função pura, sem parquet ===")
checar(dt.avaliou_saida_antecipada({"tipo_saida": "stop", "resultado_pontos": -10,
                                     "stop_pontos": 10, "alvo_pontos": 30}) is None,
       "tipo_saida='stop' -> None")
checar(dt.avaliou_saida_antecipada({"tipo_saida": "breakeven", "resultado_pontos": 0,
                                     "stop_pontos": 10, "alvo_pontos": 30}) is None,
       "tipo_saida='breakeven' -> None")
checar(dt.avaliou_saida_antecipada({"tipo_saida": "gain", "resultado_pontos": 30,
                                     "stop_pontos": 10, "alvo_pontos": 30}) is None,
       "tipo_saida='gain' -> None")

r_favor = dt.avaliou_saida_antecipada({"tipo_saida": "manual", "resultado_pontos": 15,
                                        "stop_pontos": 10, "alvo_pontos": 30})
checar(r_favor is not None and r_favor["a_favor"] is True, f"lucro manual -> a_favor=True — veio {r_favor}")
checar(abs(r_favor["pct_capturado"] - 0.5) < 1e-9, f"15/30 = 50% do alvo — veio {r_favor['pct_capturado']}")

r_contra = dt.avaliou_saida_antecipada({"tipo_saida": "manual", "resultado_pontos": -4,
                                         "stop_pontos": 10, "alvo_pontos": 30})
checar(r_contra is not None and r_contra["a_favor"] is False, f"prejuízo manual -> a_favor=False — veio {r_contra}")
checar(abs(r_contra["pct_capturado"] - 0.4) < 1e-9, f"4/10 = 40% do stop — veio {r_contra['pct_capturado']}")

print("\n=== dado faltando -> None ===")
checar(dt.avaliou_saida_antecipada({"tipo_saida": "manual", "resultado_pontos": 15,
                                     "stop_pontos": 10, "alvo_pontos": None}) is None,
       "lucro manual sem alvo_pontos -> None")
checar(dt.avaliou_saida_antecipada({"tipo_saida": "manual", "resultado_pontos": -4,
                                     "stop_pontos": None, "alvo_pontos": 30}) is None,
       "prejuízo manual sem stop_pontos -> None")

scratch = Path(tempfile.mkdtemp(prefix="teste_saida_antecipada_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"

try:
    print("\n=== agregação via calcular_estatisticas ===")
    # 2 stops normais (não contam)
    dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "stop", "stop_pontos": 10, "alvo_pontos": 30,
                        "resultado_pontos": -10, "saldo_operacao_reais": -100.0})
    dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "gain", "stop_pontos": 10, "alvo_pontos": 30,
                        "resultado_pontos": 30, "saldo_operacao_reais": 300.0})
    # 2 saídas manuais no lucro (50% e 100% do alvo -> média 75%)
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "manual", "stop_pontos": 10, "alvo_pontos": 30,
                        "resultado_pontos": 15, "saldo_operacao_reais": 150.0})
    dt.registrar_trade({"data_op": "2026-01-08", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "manual", "stop_pontos": 10, "alvo_pontos": 30,
                        "resultado_pontos": 30, "saldo_operacao_reais": 300.0})
    # 1 saída manual no prejuízo (40% do stop)
    dt.registrar_trade({"data_op": "2026-01-09", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "manual", "stop_pontos": 10, "alvo_pontos": 30,
                        "resultado_pontos": -4, "saldo_operacao_reais": -40.0})

    stats = dt.calcular_estatisticas()
    checar(stats["num_operacoes"] == 5, f"5 trades no total -> veio {stats['num_operacoes']}")
    checar(stats["n_saida_antecipada"] == 3, f"3 saídas manuais -> veio {stats['n_saida_antecipada']}")
    checar(abs(stats["pct_saida_antecipada"] - 0.6) < 1e-9,
           f"3/5 = 60% do total -> veio {stats['pct_saida_antecipada']}")
    checar(abs(stats["media_pct_alvo_capturado"] - 0.75) < 1e-9,
           f"média (50%+100%)/2 = 75% -> veio {stats['media_pct_alvo_capturado']}")
    checar(abs(stats["media_pct_stop_evitado"] - 0.4) < 1e-9,
           f"só 1 saída manual no prejuízo, 40% -> veio {stats['media_pct_stop_evitado']}")

    print("\n=== sem saída manual nenhuma -> None, não 0 artificial ===")
    persistencia._caminho_diario = lambda: scratch / "diario_trades_vazio.parquet"
    stats_vazio = dt.calcular_estatisticas()
    checar(stats_vazio["n_saida_antecipada"] == 0, "0 saídas manuais")
    checar(stats_vazio["media_pct_alvo_capturado"] is None and stats_vazio["media_pct_stop_evitado"] is None,
           "sem saída manual -> médias None, não 0")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
