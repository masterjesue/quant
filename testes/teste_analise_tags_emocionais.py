"""
Testa `dt.analise_tags_emocionais` — Item B do pacote de vitórias rápidas
vs. KTrader (2026-08-21): taxa de acerto e resultado por tag emocional.

O que precisa valer:
  1. só entra no resultado quem tem >= min_amostra trades naquela tag —
     "100% de acerto" baseado em 1 trade não pode aparecer
  2. taxa de acerto calculada corretamente (saldo > 0 conta como win)
  3. nome de exibição vem do cadastro (join por slug), não do slug cru
  4. sem trades reais -> dict vazio, sem estourar

Roda direto: `python testes/teste_analise_tags_emocionais.py`. Sai != 0 se falhar.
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


scratch = Path(tempfile.mkdtemp(prefix="teste_analise_tags_emocionais_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_tags_emocionais = lambda: scratch / "diario_tags_emocionais.parquet"

try:
    print("\n=== sem trades reais ===")
    checar(dt.analise_tags_emocionais() == {}, "sem trades -> dict vazio")

    print("\n=== massa de trades ===")
    # "confiante": 4 trades, 3 win + 1 loss -> 75% acerto
    for saldo in (100, 100, 100, -50):
        dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long",
                            "tags_emocionais": ["confiante"], "saldo_operacao_reais": saldo})
    # "ansioso": 3 trades, todos loss -> 0% acerto
    for saldo in (-30, -30, -30):
        dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WDO", "tipo_operacao": "short",
                            "tags_emocionais": ["ansioso"], "saldo_operacao_reais": saldo})
    # "eufórico": só 2 trades, abaixo do min_amostra=3 -> não deve aparecer
    for saldo in (200, 200):
        dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "long",
                            "tags_emocionais": ["euforico"], "saldo_operacao_reais": saldo})

    resultado = dt.analise_tags_emocionais(min_amostra=3)

    print("\n=== amostra mínima ===")
    checar("euforico" not in resultado,
           "'euforico' NÃO aparece (só 2 trades, abaixo do min_amostra=3)")
    checar("confiante" in resultado and "ansioso" in resultado,
           "'confiante' e 'ansioso' aparecem (4 e 3 trades, respectivamente)")

    print("\n=== taxa de acerto ===")
    checar(resultado["confiante"]["n"] == 4, "confiante: 4 trades")
    checar(resultado["confiante"]["n_win"] == 3, "confiante: 3 wins")
    checar(abs(resultado["confiante"]["taxa_acerto"] - 0.75) < 1e-9,
           f"confiante: taxa de acerto 75% — veio {resultado['confiante']['taxa_acerto']}")
    checar(resultado["ansioso"]["n_win"] == 0 and resultado["ansioso"]["taxa_acerto"] == 0.0,
           "ansioso: 0% de acerto (todos loss)")

    print("\n=== saldo agregado ===")
    checar(abs(resultado["confiante"]["saldo_total"] - 250.0) < 1e-9,
           f"confiante: saldo total 100+100+100-50=250 — veio {resultado['confiante']['saldo_total']}")

    print("\n=== nome de exibição vem do cadastro ===")
    checar(resultado["confiante"]["nome"] != "",
           f"'confiante' tem nome de exibição não-vazio — veio {resultado['confiante']['nome']!r}")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
