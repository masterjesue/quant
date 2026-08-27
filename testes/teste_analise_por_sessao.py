"""
Testa `dt.analise_por_sessao` — Item E da Fase 2 vs. KTrader (2026-08-24):
taxa de acerto e resultado por Sessão de mercado (Ásia/Londres/NY/etc),
catálogo distinto de "Janela" (recorte tático B3).

O que precisa valer:
  1. catálogo de Sessão vazio (nunca cadastrado) -> {} sem erro
  2. trade dentro do horário de uma sessão cadastrada -> entra no bucket certo
  3. trade fora de qualquer sessão cadastrada -> não aparece em nenhum bucket
  4. sessão que cruza meia-noite (Sydney-like) casa corretamente
  5. amostra mínima (min_amostra) filtra sessão com poucos trades

Roda direto: `python testes/teste_analise_por_sessao.py`. Sai != 0 se falhar.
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


scratch = Path(tempfile.mkdtemp(prefix="teste_analise_por_sessao_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_sessoes = lambda: scratch / "diario_sessoes.parquet"
persistencia._caminho_janelas = lambda: scratch / "diario_janelas.parquet"
persistencia._caminho_estrategias_lock = lambda: scratch / ".estrategias.lock"

try:
    print("\n=== sem sessão cadastrada -> {} sem erro ===")
    checar(dt.analise_por_sessao() == {}, "catálogo vazio -> dict vazio")

    print("\n=== cadastro de sessões ===")
    dt.criar_sessao("Londres", "05:00", "14:00")
    dt.criar_sessao("Ásia", "21:00", "06:00")  # cruza meia-noite

    print("\n=== massa de trades ===")
    # Londres (05:00-14:00): 3 trades, 2 win + 1 loss
    for hora, saldo in (("06:00:00", 100), ("10:00:00", 100), ("13:30:00", -50)):
        dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long",
                            "datetime_entrada": f"2026-01-05 {hora}", "saldo_operacao_reais": saldo})
    # Ásia (21:00-06:00, cruza meia-noite): 3 trades, todos win
    for hora, saldo in (("22:00:00", 80), ("23:30:00", 80), ("02:00:00", 80)):
        dt.registrar_trade({"data_op": "2026-01-06", "ativo": "EURUSD", "tipo_operacao": "short",
                            "datetime_entrada": f"2026-01-06 {hora}", "saldo_operacao_reais": saldo})
    # Fora de qualquer sessão cadastrada (15:00, entre Londres e Ásia)
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "long",
                        "datetime_entrada": "2026-01-07 15:30:00", "saldo_operacao_reais": 999})

    resultado = dt.analise_por_sessao(min_amostra=3)

    print("\n=== bucket correto ===")
    checar("londres" in resultado, f"'londres' aparece no resultado — chaves: {list(resultado.keys())}")
    checar("asia" in resultado, f"'asia' aparece (cruza meia-noite corretamente) — chaves: {list(resultado.keys())}")
    checar(resultado["londres"]["n"] == 3, f"Londres: 3 trades — veio {resultado['londres']['n']}")
    checar(resultado["asia"]["n"] == 3, f"Ásia: 3 trades — veio {resultado['asia']['n']}")

    print("\n=== taxa de acerto ===")
    checar(abs(resultado["londres"]["taxa_acerto"] - 2 / 3) < 1e-9,
           f"Londres: 2/3 win — veio {resultado['londres']['taxa_acerto']}")
    checar(resultado["asia"]["taxa_acerto"] == 1.0, f"Ásia: 100% win — veio {resultado['asia']['taxa_acerto']}")

    print("\n=== trade fora de qualquer sessão não contamina bucket nenhum ===")
    total_trades_nos_buckets = sum(v["n"] for v in resultado.values())
    checar(total_trades_nos_buckets == 6,
           f"só os 6 trades dentro de sessão cadastrada entram — veio {total_trades_nos_buckets}")

    print("\n=== amostra mínima filtra ===")
    resultado_amostra_alta = dt.analise_por_sessao(min_amostra=10)
    checar(resultado_amostra_alta == {}, "min_amostra=10 -> nenhuma sessão tem trades suficientes")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
