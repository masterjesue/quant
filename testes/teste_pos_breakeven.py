"""
Testa `replay_tick.avaliar_pos_breakeven`/`avaliar_pos_breakeven_carteira` —
Item D do pacote de vitórias rápidas vs. KTrader (2026-08-21): pra um trade
fechado em breakeven, o preço bateria o stop original ou o alvo original
depois da saída? Automatiza via tick real o que na KTrader é replay manual.

O que precisa valer:
  1. trade que não é breakeven -> indefinido, sem tentar nada
  2. trade breakeven sem stop_pontos/alvo_pontos -> indefinido
  3. trade breakeven em ativo sem pipeline de tick -> indefinido
  4. trade breakeven com tick real: preço bate o STOP original depois da
     saída -> BE_SL
  5. trade breakeven com tick real: preço bate o ALVO original depois da
     saída -> BE_TP
  6. agregação por carteira conta corretamente total/BE_SL/BE_TP e decide
     o veredito pela maioria
  7. fallback manual (`resultado_pos_be`) só entra quando o automático é
     indefinido

Roda direto: `python testes/teste_pos_breakeven.py`. Sai != 0 se falhar.
"""
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402
import diario_trade as dt  # noqa: E402
import replay_tick  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


scratch = Path(tempfile.mkdtemp(prefix="teste_pos_breakeven_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_ticks_dia = lambda ativo, dia: scratch / "ticks" / f"{ativo}_{dia}.parquet"


def _salvar_tick(ativo: str, dia: str, pontos_apos_saida: list):
    """`pontos_apos_saida`: lista de (minutos_apos_saida, preco)."""
    base = pd.Timestamp(f"{dia} 10:30:00")
    df = pd.DataFrame({
        "datetime": [base + pd.Timedelta(minutes=m) for m, _ in pontos_apos_saida],
        "price": [p for _, p in pontos_apos_saida],
    })
    caminho = persistencia._caminho_ticks_dia(ativo, dia)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(caminho, index=False)


try:
    print("\n=== não é breakeven -> indefinido ===")
    trade_gain = {"tipo_saida": "gain", "stop_pontos": 10, "alvo_pontos": 20,
                  "ativo": "WIN", "data_op": "2026-01-05"}
    r = replay_tick.avaliar_pos_breakeven(trade_gain)
    checar(r["resultado"] == replay_tick.POS_BE_INDEFINIDO, "trade 'gain' -> indefinido")

    print("\n=== breakeven sem stop/alvo -> indefinido ===")
    trade_sem_stop = {"tipo_saida": "breakeven", "stop_pontos": None, "alvo_pontos": None,
                       "ativo": "WIN", "data_op": "2026-01-05"}
    r = replay_tick.avaliar_pos_breakeven(trade_sem_stop)
    checar(r["resultado"] == replay_tick.POS_BE_INDEFINIDO, "sem stop_pontos/alvo_pontos -> indefinido")

    print("\n=== ativo sem pipeline de tick -> indefinido ===")
    trade_ativo_sem_tick = {"tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
                             "ativo": "BITCOIN", "data_op": "2026-01-05"}
    r = replay_tick.avaliar_pos_breakeven(trade_ativo_sem_tick)
    checar(r["resultado"] == replay_tick.POS_BE_INDEFINIDO, "ativo fora de ATIVOS_COM_TICK_PERSISTENCIA -> indefinido")

    print("\n=== BE -> bate o STOP original depois da saída ===")
    _salvar_tick("WIN", "2026-01-06", [(1, 95), (2, 91), (3, 89), (4, 85)])  # cai abaixo do stop (90)
    trade_be_sl = {
        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
        "ativo": "WIN", "data_op": "2026-01-06", "tipo_operacao": "long",
        "preco_entrada": 100.0, "datetime_saida": pd.Timestamp("2026-01-06 10:30:00"),
    }
    r = replay_tick.avaliar_pos_breakeven(trade_be_sl)
    checar(r["resultado"] == replay_tick.POS_BE_SL,
           f"long, preço cai até 85 (stop=90) -> BE_SL, veio {r}")

    print("\n=== BE -> bate o ALVO original depois da saída ===")
    _salvar_tick("WIN", "2026-01-07", [(1, 105), (2, 115), (3, 121), (4, 125)])  # sobe acima do alvo (120)
    trade_be_tp = {
        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
        "ativo": "WIN", "data_op": "2026-01-07", "tipo_operacao": "long",
        "preco_entrada": 100.0, "datetime_saida": pd.Timestamp("2026-01-07 10:30:00"),
    }
    r = replay_tick.avaliar_pos_breakeven(trade_be_tp)
    checar(r["resultado"] == replay_tick.POS_BE_TP,
           f"long, preço sobe até 125 (alvo=120) -> BE_TP, veio {r}")

    print("\n=== BE -> tick acaba sem bater nenhum nível -> indefinido ===")
    _salvar_tick("WIN", "2026-01-08", [(1, 99), (2, 100), (3, 101)])  # fica dentro da faixa
    trade_be_indefinido = {
        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
        "ativo": "WIN", "data_op": "2026-01-08", "tipo_operacao": "long",
        "preco_entrada": 100.0, "datetime_saida": pd.Timestamp("2026-01-08 10:30:00"),
    }
    r = replay_tick.avaliar_pos_breakeven(trade_be_indefinido)
    checar(r["resultado"] == replay_tick.POS_BE_INDEFINIDO,
           f"nenhum nível batido no tick disponível -> indefinido, veio {r}")

    print("\n=== agregação por carteira ===")
    dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
                        "preco_entrada": 100.0, "datetime_saida": "2026-01-06 10:30:00",
                        "saldo_operacao_reais": 0.0})
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
                        "preco_entrada": 100.0, "datetime_saida": "2026-01-07 10:30:00",
                        "saldo_operacao_reais": 0.0})
    # 3ª: ativo sem tick, sem fallback manual -> conta como indefinido
    dt.registrar_trade({"data_op": "2026-01-09", "ativo": "BITCOIN", "tipo_operacao": "long",
                        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
                        "saldo_operacao_reais": 0.0})
    # 4ª: ativo sem tick, MAS com fallback manual preenchido -> conta pro fallback
    dt.registrar_trade({"data_op": "2026-01-10", "ativo": "BITCOIN", "tipo_operacao": "long",
                        "tipo_saida": "breakeven", "stop_pontos": 10, "alvo_pontos": 20,
                        "resultado_pos_be": "BE_SL", "saldo_operacao_reais": 0.0})
    # 5ª: trade normal (não-BE), não deve contar em nada
    dt.registrar_trade({"data_op": "2026-01-11", "ativo": "WIN", "tipo_operacao": "long",
                        "tipo_saida": "gain", "saldo_operacao_reais": 300.0})

    agregado = replay_tick.avaliar_pos_breakeven_carteira()
    checar(agregado["total_be"] == 4, f"4 trades marcados como breakeven -> veio {agregado['total_be']}")
    checar(agregado["n_be_sl"] == 2,
           f"2 BE_SL (1 via tick + 1 via fallback manual) -> veio {agregado['n_be_sl']}")
    checar(agregado["n_be_tp"] == 1, f"1 BE_TP (via tick) -> veio {agregado['n_be_tp']}")
    checar(agregado["n_indefinido"] == 1,
           f"1 indefinido (ativo sem tick, sem fallback) -> veio {agregado['n_indefinido']}")
    checar(agregado["veredito"] == "positiva",
           f"maioria BE_SL (2) >= BE_TP (1) -> veredito 'positiva', veio {agregado['veredito']}")

    print("\n=== sem nenhum breakeven -> agregado vazio, sem estourar ===")
    vazio = replay_tick.avaliar_pos_breakeven_carteira(df=dt.listar_trades()[dt.listar_trades()["tipo_saida"] != "breakeven"])
    checar(vazio["total_be"] == 0 and vazio["veredito"] is None, "sem BE no recorte -> tudo zerado, veredito None")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
