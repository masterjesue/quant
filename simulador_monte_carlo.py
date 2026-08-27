# =============================================================================
# simulador_monte_carlo.py — Simulador de Performance (Item 8 da priorização
# de gaps vs. KTrader, 2026-08-22). Ferramenta isolada: recebe só parâmetros
# hipotéticos do usuário (taxa de vitória, risco:retorno, risco por operação,
# nº de operações, capital inicial), roda N cenários aleatórios de moedas
# viciadas e devolve a distribuição de capital final — não lê nem escreve
# nenhum dado real de trade (diferente de todo o resto do Diário).
#
# Modelo: em cada operação, o risco arriscado é uma FRAÇÃO DO CAPITAL ATUAL
# (position sizing padrão, não um valor fixo em R$) — vitória multiplica o
# capital por (1 + risco% × R:R), derrota multiplica por (1 - risco%). Isso
# compõe (juros compostos), igual a qualquer gerenciamento de risco real.
# =============================================================================

import numpy as np

N_SIMULACOES_PADRAO = 1000


def simular_performance_monte_carlo(
    taxa_vitoria: float,
    risco_retorno: float,
    risco_por_operacao_pct: float,
    n_operacoes: int,
    capital_inicial: float,
    n_simulacoes: int = N_SIMULACOES_PADRAO,
    seed: int | None = None,
) -> dict:
    """Roda `n_simulacoes` cenários aleatórios independentes de `n_operacoes`
    operações cada, com taxa de vitória e risco:retorno fixos, e devolve a
    distribuição do resultado.

    `taxa_vitoria`: 0-1 (ex: 0.40 = 40%).
    `risco_retorno`: múltiplo de R (ex: 3.0 = arrisca 1, ganha 3 quando acerta).
    `risco_por_operacao_pct`: fração do capital ATUAL arriscada por operação,
    0-1 (ex: 0.02 = 2%). Position sizing composto, não valor fixo em R$.

    Retorna médias/percentis (não um único número "mágico") — a mesma
    filosofia de Monte Carlo do card equivalente na KTrader: a média de
    milhares de cenários é a expectativa real, não uma previsão única.
    """
    if n_operacoes < 1:
        raise ValueError("n_operacoes precisa ser >= 1")
    if not (0 <= taxa_vitoria <= 1):
        raise ValueError("taxa_vitoria precisa estar entre 0 e 1")
    if not (0 < risco_por_operacao_pct < 1):
        raise ValueError("risco_por_operacao_pct precisa estar entre 0 e 1 (exclusive)")
    if capital_inicial <= 0:
        raise ValueError("capital_inicial precisa ser positivo")

    rng = np.random.default_rng(seed)
    vitorias = rng.random((n_simulacoes, n_operacoes)) < taxa_vitoria

    fator_win = 1 + risco_por_operacao_pct * risco_retorno
    fator_loss = 1 - risco_por_operacao_pct
    fatores = np.where(vitorias, fator_win, fator_loss)
    capital_path = capital_inicial * np.cumprod(fatores, axis=1)
    capital_com_inicial = np.concatenate(
        [np.full((n_simulacoes, 1), capital_inicial), capital_path], axis=1)

    capitais_finais = capital_path[:, -1]
    capital_final_medio = float(capitais_finais.mean())
    retorno_medio_pct = (capital_final_medio - capital_inicial) / capital_inicial

    # Drawdown máximo por caminho (pico-a-vale, % do pico) — mediana entre
    # os cenários, mesmo espírito do "Drawdown Máx." real do Diário
    # (drawdown_maximo_reais em diario_trade.calcular_estatisticas), só que
    # aqui é distribuição de cenários hipotéticos, não histórico real.
    running_max = np.maximum.accumulate(capital_com_inicial, axis=1)
    drawdowns_pct = (running_max - capital_com_inicial) / running_max
    drawdown_maximo_pct = float(np.median(drawdowns_pct.max(axis=1)))

    valores_arriscados = capital_com_inicial[:, :-1] * risco_por_operacao_pct
    ganhos = valores_arriscados[vitorias] * risco_retorno
    perdas = valores_arriscados[~vitorias]

    return {
        "capital_final_medio": capital_final_medio,
        "retorno_medio_pct": retorno_medio_pct,
        # 95º percentil = só 5% dos cenários fazem melhor que isso (mesma
        # leitura que a KTrader usa: "cenário otimista, 5% dos casos").
        "melhor_resultado": float(np.percentile(capitais_finais, 95)),
        "pior_resultado": float(np.percentile(capitais_finais, 5)),
        "drawdown_maximo_pct": drawdown_maximo_pct,
        "ganho_medio": float(ganhos.mean()) if ganhos.size else 0.0,
        "perda_media": float(perdas.mean()) if perdas.size else 0.0,
        "evolucao_mais_provavel": np.percentile(capital_com_inicial, 50, axis=0).tolist(),
        "evolucao_melhor_cenario": np.percentile(capital_com_inicial, 95, axis=0).tolist(),
        "evolucao_pior_cenario": np.percentile(capital_com_inicial, 5, axis=0).tolist(),
    }
