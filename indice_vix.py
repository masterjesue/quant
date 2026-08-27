# =============================================================================
# indice_vix.py — VIX (CBOE Volatility Index), gauge do Hero (2026-08-19)
# =============================================================================
# Diferente de indice_medo_ganancia.py (3 fatores PRÓPRIOS, "primeiro
# palpite" adaptado): aqui é o VIX OFICIAL do CBOE, via FRED (série
# VIXCLS) — sem adaptação nenhuma, é o número real que o mercado
# acompanha. Mede a volatilidade implícita de 30 dias do S&P 500 (opções)
# — quanto MAIS ALTO, mais volatilidade e medo o mercado está
# precificando, nunca o contrário (é por isso que o mercado chama de
# "índice do medo"/"fear gauge"). Faixas de leitura = consenso de
# mercado/CBOE, não calibração própria deste projeto (ver
# config_backtest.py pro comentário completo com as referências
# históricas de crise).
#
# NÃO é B3-específico (ao contrário de indice_medo_ganancia/correlação/
# big players) — é um índice global (S&P 500), então o gauge do Hero
# mostra ele pra qualquer ativo selecionado, WIN/WDO ou XAUUSD/EURUSD.
# =============================================================================

from __future__ import annotations

import config_backtest as cfg
import fred_dados

# Limiares ASCENDENTES — o valor do VIX entra na primeira faixa onde é
# MENOR que o limite; acima do último limite (40) cai em "Pânico". Mesmo
# princípio de "chave de cor" das outras faixas do projeto (SENTIMENTO_
# MERCADO_FAIXAS em diario_trade.py) — strings que batem com as chaves do
# dict `C` do dashboard ('green'/'yellow'/'red'/'text2').
FAIXAS_VIX = [
    (12, 'Calmaria Extrema', 'green'),
    (20, 'Normal', 'text2'),
    (25, 'Cautela', 'yellow'),
    (30, 'Medo', 'yellow'),
    (40, 'Medo Alto', 'red'),
]


def _classificar_vix(valor: float) -> tuple[str, str]:
    for limite, nome, cor in FAIXAS_VIX:
        if valor < limite:
            return nome, cor
    return 'Pânico', 'red'


def obter_vix_atual() -> dict | None:
    """Busca as observações mais recentes do VIX (FRED, série VIXCLS,
    disk-cache de 3h já embutido em `fred_dados.obter_serie_recente_fred`)
    e monta o dict pro gauge do Hero:

    - `valor`: último fechamento do VIX (ex.: 18.4 = ~18.4% de
      volatilidade anualizada implícita).
    - `variacao`: diferença em pontos vs a observação anterior (pra seta
      ▲/▼ no gauge) — `None` se só houver 1 observação válida disponível.
    - `pct_gauge`: 0-100 pro anel, mapeado LINEAR entre
      `cfg.VIX_GAUGE_MINIMO`/`MAXIMO` (não é percentil histórico — faixa
      fixa e conhecida, não precisa de janela longa), saturado nas
      pontas, nunca 0 cravado (mesmo princípio dos outros gauges: 0
      renderiza como anel ausente, pareceria "sem dado").
    - `nivel_nome`/`cor`: classificação via `_classificar_vix`.

    `None` se a API do FRED não tiver dado (chave não configurada, rede
    fora, série sem observação recente) — nunca inventa valor.
    """
    observacoes = fred_dados.obter_serie_recente_fred(cfg.VIX_SERIES_ID, 'lin', limite=5)
    if not observacoes:
        return None
    try:
        valor_atual = float(observacoes[0]['value'])
    except (TypeError, ValueError, KeyError, IndexError):
        return None

    variacao = None
    variacao_pct = None
    if len(observacoes) > 1:
        try:
            valor_anterior = float(observacoes[1]['value'])
            variacao = valor_atual - valor_anterior
            if valor_anterior != 0:
                variacao_pct = (variacao / valor_anterior) * 100
        except (TypeError, ValueError, KeyError):
            variacao = None
            variacao_pct = None

    nome, cor = _classificar_vix(valor_atual)
    faixa = cfg.VIX_GAUGE_MAXIMO - cfg.VIX_GAUGE_MINIMO
    pct_bruto = 0.0 if faixa <= 0 else (valor_atual - cfg.VIX_GAUGE_MINIMO) / faixa * 100
    pct_gauge = max(2.0, min(100.0, pct_bruto))

    return {
        'valor': round(valor_atual, 2),
        'variacao': round(variacao, 2) if variacao is not None else None,
        'variacao_pct': round(variacao_pct, 2) if variacao_pct is not None else None,
        'data_referencia': observacoes[0].get('date'),
        'nivel_nome': nome,
        'cor': cor,
        'pct_gauge': pct_gauge,
    }
