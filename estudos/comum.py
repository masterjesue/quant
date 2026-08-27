"""
Núcleo reutilizável dos estudos estatísticos offline sobre o journal.

Aqui mora só o que é AGNÓSTICO À HIPÓTESE — as peças que qualquer teste sobre
os trades reais precisa acertar independente do que está sendo testado:

  * carregar o journal registrando POR QUE cada trade ficou de fora
  * descobrir o fuso de cada ativo empiricamente, em vez de assumir
  * recortar candles com regra anti-lookahead
  * classificar tendência maior por estrutura pura (sem indicador)
  * métricas nas mesmas convenções de `diario_trade.py`, com IC de Wilson

O que é específico de uma hipótese (como classificar zonas, quais cenários
"e se" rodar, o texto do veredito) fica no módulo do estudo, não aqui.

Regras invioláveis destes estudos, ver `estudos/README.md`:
  1. READ-ONLY: nada aqui escreve em produção.
  2. Nenhuma exclusão silenciosa — todo trade descartado entra no diagnóstico.
  3. Anti-lookahead verificado por assert, não por convenção de código.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402  (usado apenas para leitura)

PASTA_SAIDA = Path(__file__).resolve().parent / "saida"

# Ativos que têm base de candles processada em data/base_processada/
ATIVOS_COM_CANDLES = ["WIN", "WDO", "XAUUSD", "EURUSD"]

# Faixas de confiabilidade de amostra (Seção 10 do roteiro de zonas de preço;
# valem como padrão para qualquer estudo). MIN_CONCLUSIVO foi baixado de 30
# para 20 em 2026-08-25 — ver a nota de alteração no roteiro antes de usar
# este limiar para destravar uma conclusão POSITIVA.
MIN_AMOSTRA_INDICATIVO = 20
MIN_AMOSTRA_CONCLUSIVO = 20


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------

def carregar_trades_elegiveis(
    exigir_hora_e_preco: bool = True,
    ativos: list[str] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Journal + ledger de exclusões.

    Devolve `(df, diagnostico)`. O diagnóstico é obrigatório na saída de
    qualquer estudo: sem ele não dá para saber que fração do histórico a
    conclusão cobre (Seção 10 — viés de seleção).
    """
    df = persistencia.carregar_diario()
    diag = {"total_journal": len(df), "exclusoes": {}}

    if exigir_hora_e_preco:
        ruim = df["datetime_entrada"].isna() | df["preco_entrada"].isna()
        diag["exclusoes"]["sem_datahora_ou_preco_de_entrada"] = int(ruim.sum())
        df = df[~ruim].copy()

    permitidos = ativos if ativos is not None else ATIVOS_COM_CANDLES
    sem_base = ~df["ativo"].isin(permitidos)
    diag["exclusoes"]["ativo_sem_base_de_candles"] = int(sem_base.sum())
    diag["exclusoes"]["ativos_sem_base"] = sorted(df.loc[sem_base, "ativo"].unique().tolist())
    df = df[~sem_base].copy()

    df["datetime_entrada"] = pd.to_datetime(df["datetime_entrada"])
    return df, diag


def carregar_candles(ativo: str) -> pd.DataFrame | None:
    """OHLC ordenado, só as colunas que um estudo precisa."""
    c = persistencia.carregar_candles(ativo)
    if c is None or c.empty:
        return None
    c = c[["datetime", "open", "high", "low", "close"]].copy()
    c["datetime"] = pd.to_datetime(c["datetime"])
    return c.sort_values("datetime").reset_index(drop=True)


# ---------------------------------------------------------------------------
# Fuso horário — descoberto, nunca assumido
# ---------------------------------------------------------------------------

def descobrir_offset_fuso(trades: pd.DataFrame, candles: pd.DataFrame,
                          timeframe_min: int = 5) -> tuple[int, float]:
    """Acha o deslocamento em horas entre o relógio do journal e o das candles.

    O teste é físico, não documental: o offset certo é aquele em que o preço
    de entrada do trade cai dentro do [low, high] da candle que contém aquele
    horário. Um erro de fuso aqui invalidaria o estudo inteiro em silêncio —
    já aconteceu de verdade (XAUUSD estava +3h, candles em UTC contra journal
    em Brasília).

    Retorna `(offset_horas, taxa_de_acerto)`. Quem chama DEVE tratar taxa
    baixa como falha dura, não seguir com o melhor palpite.
    """
    melhor, melhor_taxa = 0, -1.0
    for shift in range(-6, 7):
        dentro = total = 0
        for _, r in trades.iterrows():
            t = r["datetime_entrada"] + pd.Timedelta(hours=shift)
            m = candles[candles["datetime"] == t.floor(f"{timeframe_min}min")]
            if m.empty:
                continue
            total += 1
            if m.iloc[0]["low"] <= r["preco_entrada"] <= m.iloc[0]["high"]:
                dentro += 1
        taxa = dentro / total if total else 0.0
        if taxa > melhor_taxa:
            melhor, melhor_taxa = shift, taxa
    return melhor, melhor_taxa


# ---------------------------------------------------------------------------
# Anti-lookahead
# ---------------------------------------------------------------------------

def janela_fechada_antes(candles: pd.DataFrame, t: pd.Timestamp,
                         timeframe_min: int = 5) -> pd.DataFrame:
    """Só candles JÁ FECHADAS estritamente antes de `t`.

    `datetime` é o horário de ABERTURA da candle (convenção MT5), então a
    candle só está disponível a partir de `datetime + timeframe`. Usar
    `datetime < t` deixaria vazar a candle em formação — o erro mais fácil
    de cometer e o mais destrutivo para a validade do estudo.
    """
    return candles[candles["datetime"] + pd.Timedelta(minutes=timeframe_min) <= t]


def afirmar_sem_lookahead(t_ultima_candle: pd.Timestamp, t_entrada: pd.Timestamp,
                          timeframe_min: int = 5, contexto: str = "") -> None:
    """Assert explícito por trade. Chamar SEMPRE, mesmo quando "obviamente" ok."""
    assert t_ultima_candle + pd.Timedelta(minutes=timeframe_min) <= t_entrada, (
        f"LOOKAHEAD{' em ' + contexto if contexto else ''}: candle {t_ultima_candle} "
        f"usada para entrada {t_entrada}"
    )


def pregoes_ate(candles: pd.DataFrame, n: int) -> pd.DataFrame:
    """Recorta as últimas `n` sessões de pregão presentes em `candles`.

    O calendário vem dos próprios dados, não de um número fixo de candles —
    assim feriado e meio-expediente entram certos sem tabela externa.
    """
    if candles.empty:
        return candles
    datas = np.sort(candles["datetime"].dt.normalize().unique())[-n:]
    if len(datas) == 0:
        return candles.iloc[0:0]
    return candles[candles["datetime"] >= datas[0]]


# ---------------------------------------------------------------------------
# Tendência maior por estrutura pura (variável de controle)
# ---------------------------------------------------------------------------

def detectar_swings(df: pd.DataFrame, k: int) -> list[dict]:
    """Topos/fundos estruturais por fractal de `k` candles de cada lado."""
    highs, lows = df["high"].to_numpy(), df["low"].to_numpy()
    tempos = df["datetime"].to_numpy()
    swings = []
    for i in range(k, len(df) - k):
        jan_h = highs[i - k:i + k + 1]
        jan_l = lows[i - k:i + k + 1]
        if highs[i] == jan_h.max() and jan_h.argmax() == k:
            swings.append({"tipo": "topo", "preco": float(highs[i]), "t": tempos[i]})
        elif lows[i] == jan_l.min() and jan_l.argmin() == k:
            swings.append({"tipo": "fundo", "preco": float(lows[i]), "t": tempos[i]})
    return swings


def classificar_tendencia(swings: list[dict], n_swings: int = 4) -> str:
    """'alta' | 'baixa' | 'lateral' — sem indicador, só sequência de swings."""
    recentes = swings[-n_swings:]
    topos = [s["preco"] for s in recentes if s["tipo"] == "topo"]
    fundos = [s["preco"] for s in recentes if s["tipo"] == "fundo"]
    if len(topos) < 2 or len(fundos) < 2:
        return "lateral"
    sobe = lambda xs: all(b > a for a, b in zip(xs, xs[1:]))  # noqa: E731
    desce = lambda xs: all(b < a for a, b in zip(xs, xs[1:]))  # noqa: E731
    if sobe(topos) and sobe(fundos):
        return "alta"
    if desce(topos) and desce(fundos):
        return "baixa"
    return "lateral"


def resample_h1(candles: pd.DataFrame) -> pd.DataFrame:
    """M5 -> H1. Não há base H1 própria; a tendência maior é lida daqui."""
    return (candles.set_index("datetime")
                   .resample("1h")
                   .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
                   .dropna()
                   .reset_index())


# ---------------------------------------------------------------------------
# Métricas — mesmas convenções de diario_trade.py
# ---------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """IC de proporção. Correto em amostra pequena, onde o IC normal mente."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centro = p + z * z / (2 * n)
    margem = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((centro - margem) / den, (centro + margem) / den)


def metricas(rows: pd.DataFrame | list, col_saldo: str = "saldo_operacao_reais") -> dict | None:
    """Taxa de acerto, IC, fator lucro, saldo e expectativa de um segmento.

    Breakeven entra no DENOMINADOR da taxa de acerto e não conta como win nem
    loss — mesma convenção de `diario_trade.calcular_estatisticas`. ~20% da
    base morre em zero; tratar isso de outro jeito muda toda comparação.
    """
    df = pd.DataFrame(rows) if not isinstance(rows, pd.DataFrame) else rows
    n = len(df)
    if n == 0:
        return None
    saldo = df[col_saldo].astype(float)
    win, loss = df[saldo > 0], df[saldo < 0]
    ganho = float(win[col_saldo].sum()) if len(win) else 0.0
    perda = float(loss[col_saldo].sum()) if len(loss) else 0.0
    taxa = len(win) / n
    media_g = ganho / len(win) if len(win) else 0.0
    media_p = perda / len(loss) if len(loss) else 0.0
    lo, hi = wilson(len(win), n)
    return {
        "n": n, "win": len(win), "loss": len(loss), "breakeven": n - len(win) - len(loss),
        "taxa_acerto": taxa, "ic95": (lo, hi),
        "profit_factor": abs(ganho / perda) if perda else None,
        "payoff": abs(media_g / media_p) if media_p else None,
        "saldo": ganho + perda,
        "expectativa": taxa * media_g + (1 - taxa) * media_p,
    }


def selo_amostra(n: int, min_conclusivo: int = MIN_AMOSTRA_CONCLUSIVO) -> str:
    """Rótulo de confiabilidade que DEVE acompanhar toda métrica reportada."""
    if n < min_conclusivo:
        return "insuficiente"
    if n < 30:
        return "indicativo"
    return "utilizavel"


def ic_sobrepoe(a: dict, b: dict) -> bool:
    """Dois segmentos são estatisticamente indistinguíveis?

    Sobreposição de IC é teste conservador: se sobrepõe, NÃO dá para afirmar
    diferença. Não sobrepor não prova causa — só que a diferença não cabe
    confortavelmente no acaso.
    """
    return a["ic95"][0] <= b["ic95"][1] and b["ic95"][0] <= a["ic95"][1]


def gerar_lab(template: Path, dados: dict, destino: Path) -> Path:
    """Injeta o dataset no template HTML do laboratório e grava o arquivo."""
    import json
    html = template.read_text(encoding="utf-8")
    payload = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")
    destino.write_text(html.replace("__DADOS__", payload), encoding="utf-8")
    return destino
