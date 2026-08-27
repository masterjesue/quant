"""
Testa `dt.analise_tags_erros` — Item F da Fase 2 vs. KTrader (2026-08-24):
ranking de "Erros Técnicos" por frequência, reaproveitando o catálogo único
Setup/Erro (`tags_setup_erro`) filtrado a `tipo` in ('erro','ambos').

O que precisa valer:
  1. tag com `tipo='setup'` NUNCA aparece no resultado (só erro/ambos)
  2. tag com `tipo='erro'` e `tipo='ambos'` aparecem
  3. amostra mínima filtra tag rara
  4. ordenado por frequência (n) desc, não por saldo
  5. sem tag de erro cadastrada -> {} sem erro

Roda direto: `python testes/teste_analise_tags_erros.py`. Sai != 0 se falhar.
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


scratch = Path(tempfile.mkdtemp(prefix="teste_analise_tags_erros_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"
persistencia._caminho_tags_setup_erro = lambda: scratch / "diario_tags_setup_erro.parquet"
persistencia._caminho_estrategias_lock = lambda: scratch / ".estrategias.lock"

try:
    print("\n=== sem tag de erro cadastrada -> {} sem erro ===")
    checar(dt.analise_tags_erros() == {}, "catálogo vazio -> dict vazio")

    print("\n=== cadastro de tags (setup, erro, ambos) ===")
    dt.criar_tag_setup_erro("Entrada Antecipada", tipo="erro")
    dt.criar_tag_setup_erro("Pavio Não Corpo", tipo="erro")
    dt.criar_tag_setup_erro("Confluência Forte", tipo="setup")  # nunca deve aparecer
    dt.criar_tag_setup_erro("Sem Confirmação", tipo="ambos")

    print("\n=== massa de trades ===")
    # "entrada_antecipada": 5 ocorrências (a mais frequente)
    for i in range(5):
        dt.registrar_trade({"data_op": f"2026-01-{5+i:02d}", "ativo": "WIN", "tipo_operacao": "long",
                            "tags_setup_erro": ["entrada_antecipada"], "saldo_operacao_reais": -50})
    # "pavio_nao_corpo": 3 ocorrências
    for i in range(3):
        dt.registrar_trade({"data_op": f"2026-01-{12+i:02d}", "ativo": "WDO", "tipo_operacao": "short",
                            "tags_setup_erro": ["pavio_nao_corpo"], "saldo_operacao_reais": -30})
    # "confluencia_forte" (setup puro): 5 ocorrências -- NUNCA deve aparecer no resultado
    for i in range(5):
        dt.registrar_trade({"data_op": f"2026-01-{16+i:02d}", "ativo": "WIN", "tipo_operacao": "long",
                            "tags_setup_erro": ["confluencia_forte"], "saldo_operacao_reais": 100})
    # "sem_confirmacao" (tipo='ambos'): só 2 ocorrências, abaixo do min_amostra=3
    for i in range(2):
        dt.registrar_trade({"data_op": f"2026-01-{21+i:02d}", "ativo": "WIN", "tipo_operacao": "long",
                            "tags_setup_erro": ["sem_confirmacao"], "saldo_operacao_reais": -20})

    resultado = dt.analise_tags_erros(min_amostra=3)

    print("\n=== filtro por tipo ===")
    checar("confluencia_forte" not in resultado, "tag tipo='setup' NUNCA aparece")
    checar("entrada_antecipada" in resultado and "pavio_nao_corpo" in resultado,
           f"tags tipo='erro' aparecem — chaves: {list(resultado.keys())}")

    print("\n=== amostra mínima ===")
    checar("sem_confirmacao" not in resultado,
           "'sem_confirmacao' (tipo='ambos') tem só 2 ocorrências, abaixo do min_amostra=3")

    print("\n=== frequência e ordenação ===")
    checar(resultado["entrada_antecipada"]["n"] == 5, f"5 ocorrências — veio {resultado['entrada_antecipada']['n']}")
    checar(resultado["pavio_nao_corpo"]["n"] == 3, f"3 ocorrências — veio {resultado['pavio_nao_corpo']['n']}")
    chaves_ordenadas = list(resultado.keys())
    checar(chaves_ordenadas[0] == "entrada_antecipada",
           f"ordenado por frequência desc (5 > 3) — veio {chaves_ordenadas}")

    print("\n=== custo agregado ===")
    checar(abs(resultado["entrada_antecipada"]["saldo_total"] - (-250.0)) < 1e-9,
           f"saldo total = 5 * -50 = -250 — veio {resultado['entrada_antecipada']['saldo_total']}")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
