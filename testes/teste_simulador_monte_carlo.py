"""
Testa `simulador_monte_carlo.simular_performance_monte_carlo` — Item 8 da
priorização de gaps vs. KTrader (2026-08-22): ferramenta isolada, não toca
nenhum dado real de trade, só matemática de simulação.

O que precisa valer:
  1. taxa de vitória 0% -> capital sempre cai (perde risco% em toda operação)
  2. taxa de vitória 100% -> capital sempre sobe (ganha risco%×RR em toda op.)
  3. resultado bate com fórmula fechada nos 2 extremos acima (sem
     aleatoriedade real envolvida quando taxa é 0 ou 1)
  4. melhor_resultado >= capital_final_medio >= pior_resultado (percentis
     coerentes)
  5. evolução tem N_operações+1 pontos (inclui o ponto inicial)
  6. validação de parâmetros inválidos (taxa fora de [0,1], risco%
     fora de (0,1), capital <= 0, n_operacoes < 1) levanta ValueError
  7. seed fixa -> resultado determinístico (reprodutível)

Roda direto: `python testes/teste_simulador_monte_carlo.py`. Sai != 0 se falhar.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import simulador_monte_carlo as smc  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


print("\n=== taxa de vitória 0% -> capital sempre cai, fórmula fechada ===")
r0 = smc.simular_performance_monte_carlo(0.0, 3.0, 0.02, 10, 1000.0, n_simulacoes=200, seed=1)
esperado0 = 1000.0 * (1 - 0.02) ** 10
checar(abs(r0["capital_final_medio"] - esperado0) < 1e-6,
       f"esperado {esperado0:.4f}, veio {r0['capital_final_medio']:.4f}")
checar(r0["ganho_medio"] == 0.0, "sem vitória nenhuma -> ganho_medio = 0")
checar(r0["perda_media"] > 0, "toda operação é derrota -> perda_media > 0")

print("\n=== taxa de vitória 100% -> capital sempre sobe, fórmula fechada ===")
r1 = smc.simular_performance_monte_carlo(1.0, 3.0, 0.02, 10, 1000.0, n_simulacoes=200, seed=1)
esperado1 = 1000.0 * (1 + 0.02 * 3.0) ** 10
checar(abs(r1["capital_final_medio"] - esperado1) < 1e-6,
       f"esperado {esperado1:.4f}, veio {r1['capital_final_medio']:.4f}")
checar(r1["perda_media"] == 0.0, "sem derrota nenhuma -> perda_media = 0")

print("\n=== percentis coerentes (melhor >= médio >= pior) ===")
r = smc.simular_performance_monte_carlo(0.40, 3.0, 0.02, 15, 5000.0, n_simulacoes=2000, seed=42)
checar(r["melhor_resultado"] >= r["capital_final_medio"] >= r["pior_resultado"],
       f"melhor={r['melhor_resultado']:.2f} médio={r['capital_final_medio']:.2f} pior={r['pior_resultado']:.2f}")
checar(r["drawdown_maximo_pct"] >= 0, "drawdown máximo não pode ser negativo")

print("\n=== evolução tem N+1 pontos (inclui capital inicial) ===")
checar(len(r["evolucao_mais_provavel"]) == 16, f"15 operações -> 16 pontos, veio {len(r['evolucao_mais_provavel'])}")
checar(r["evolucao_mais_provavel"][0] == 5000.0, "1º ponto é o capital inicial, sem variação")

print("\n=== validação de parâmetros ===")
for kwargs, motivo in [
    (dict(taxa_vitoria=1.5, risco_retorno=3, risco_por_operacao_pct=0.02, n_operacoes=10, capital_inicial=1000), "taxa > 1"),
    (dict(taxa_vitoria=-0.1, risco_retorno=3, risco_por_operacao_pct=0.02, n_operacoes=10, capital_inicial=1000), "taxa < 0"),
    (dict(taxa_vitoria=0.5, risco_retorno=3, risco_por_operacao_pct=0, n_operacoes=10, capital_inicial=1000), "risco% = 0"),
    (dict(taxa_vitoria=0.5, risco_retorno=3, risco_por_operacao_pct=1.5, n_operacoes=10, capital_inicial=1000), "risco% > 1"),
    (dict(taxa_vitoria=0.5, risco_retorno=3, risco_por_operacao_pct=0.02, n_operacoes=0, capital_inicial=1000), "n_operacoes = 0"),
    (dict(taxa_vitoria=0.5, risco_retorno=3, risco_por_operacao_pct=0.02, n_operacoes=10, capital_inicial=0), "capital = 0"),
]:
    try:
        smc.simular_performance_monte_carlo(**kwargs)
        checar(False, f"{motivo} deveria levantar ValueError, não levantou")
    except ValueError:
        checar(True, f"{motivo} levanta ValueError corretamente")

print("\n=== seed fixa -> determinístico ===")
ra = smc.simular_performance_monte_carlo(0.45, 2.5, 0.015, 20, 3000.0, n_simulacoes=500, seed=7)
rb = smc.simular_performance_monte_carlo(0.45, 2.5, 0.015, 20, 3000.0, n_simulacoes=500, seed=7)
checar(ra["capital_final_medio"] == rb["capital_final_medio"], "mesma seed -> mesmo resultado exato")

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
