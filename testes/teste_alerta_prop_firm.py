"""
Testa `dt.avaliar_alerta_conta` — Item I da Fase 2 vs. KTrader (2026-08-24):
lê `contas_ativos.regras_prop_firm` (até aqui só cadastro, nenhum motor
consumia) e compara contra o drawdown/perda diária/consistência reais.

O que precisa valer:
  1. conta SEM `regras_prop_firm` -> None, sem erro
  2. conta COM regras -> os 3 `*_pct` batem com a fórmula (valor/limite)
  3. regra não cadastrada (ex: sem `limite_perda_diaria`) -> aquele `*_pct`
     específico vem None, os outros continuam calculando normalmente

Roda direto: `python testes/teste_alerta_prop_firm.py`. Sai != 0 se falhar.
"""
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402
import contas_ativos as ca  # noqa: E402
import diario_trade as dt  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


scratch = Path(tempfile.mkdtemp(prefix="teste_alerta_prop_firm_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_contas = lambda: scratch / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: scratch / ".contas.lock"
persistencia._caminho_carteiras = lambda: scratch / "diario_carteiras.parquet"

try:
    print("\n=== conta sem regras_prop_firm -> None ===")
    id_conta_sem_regras = ca.criar_conta("Conta Comum", "MT5", "real", "hedging")
    ca.criar_carteira("Carteira Comum", id_conta_sem_regras, ["WIN"])
    checar(dt.avaliar_alerta_conta(id_conta_sem_regras) is None, "sem regras cadastradas -> None")

    print("\n=== conta com as 3 regras cadastradas ===")
    id_conta = ca.criar_conta("Conta Tradeify Teste", "NinjaTrader", "real", "hedging")
    ca.editar_conta(id_conta, regras_prop_firm={
        "valor_drawdown_maximo": 500.0, "limite_perda_diaria": 200.0, "percentual_consistencia": 40.0,
    })
    ca.criar_carteira("Carteira Tradeify Teste", id_conta, ["WIN"])

    # Drawdown: pico 500 (dia 1) -> vale 100 (dia 2) = drawdown -400 -> 400/500 = 80%
    dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long",
                        "saldo_operacao_reais": 500.0})
    dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WIN", "tipo_operacao": "short",
                        "saldo_operacao_reais": -400.0})
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "long",
                        "saldo_operacao_reais": 300.0})
    # Perda de HOJE (precisa ser a data real -> avaliar_alerta_conta filtra por date.today())
    dt.registrar_trade({"data_op": date.today().isoformat(), "ativo": "WIN", "tipo_operacao": "short",
                        "saldo_operacao_reais": -150.0})

    resultado = dt.avaliar_alerta_conta(id_conta)
    checar(resultado is not None, "conta com regras -> não é None")
    checar(abs(resultado["drawdown_maximo_reais"] - (-400.0)) < 1e-9,
           f"drawdown máximo = -400 (pico 500 -> vale 100) -> veio {resultado['drawdown_maximo_reais']}")
    checar(abs(resultado["drawdown_pct"] - 0.8) < 1e-9,
           f"400/500 = 80% -> veio {resultado['drawdown_pct']}")
    checar(abs(resultado["saldo_hoje"] - (-150.0)) < 1e-9,
           f"saldo de hoje = -150 -> veio {resultado['saldo_hoje']}")
    checar(abs(resultado["daily_loss_pct"] - 0.75) < 1e-9,
           f"150/200 = 75% -> veio {resultado['daily_loss_pct']}")
    checar(abs(resultado["consistencia_pct"] - 5.0) < 1e-9,
           f"maior dia (500) / saldo total (250) / limite 40% = 5.0 -> veio {resultado['consistencia_pct']}")
    checar(resultado["tipo_drawdown"] is None, "tipo_drawdown não cadastrado neste teste -> None, sem estourar")

    print("\n=== regra parcial: só drawdown cadastrado -> só drawdown_pct calcula ===")
    id_conta_parcial = ca.criar_conta("Conta Parcial Teste", "MT5", "real", "hedging")
    ca.editar_conta(id_conta_parcial, regras_prop_firm={"valor_drawdown_maximo": 1000.0})
    ca.criar_carteira("Carteira Parcial Teste", id_conta_parcial, ["WDO"])
    dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WDO", "tipo_operacao": "long",
                        "saldo_operacao_reais": -100.0})
    resultado_parcial = dt.avaliar_alerta_conta(id_conta_parcial)
    checar(resultado_parcial["drawdown_pct"] is not None, "drawdown_pct calcula (regra cadastrada)")
    checar(resultado_parcial["daily_loss_pct"] is None, "daily_loss_pct = None (limite_perda_diaria não cadastrado)")
    checar(resultado_parcial["consistencia_pct"] is None,
           "consistencia_pct = None (percentual_consistencia não cadastrado)")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
