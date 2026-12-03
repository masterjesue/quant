"""
Backtest — Price Levels Anticovardia®.

Implementa `BACKTEST_Price_Levels_Anticovardia.md`. NÃO simula trade: mede em
quais variações percentuais fixas de uma baseline (fechamento do pregão
anterior) o preço mais reage, e como (rejeição / impulsão / reteste /
consolidação / rompimento falso / neutro).

OFFLINE e READ-ONLY — nada aqui escreve em produção, nada é importado pelo
sistema vivo. Saída só em `estudos/saida/`.

Baseline B (preço de ajuste) NÃO roda: não há série de settlement no sistema
(ver FONTES_DADOS_BACKTEST_PriceLevels.md). Roda só a Baseline A (fechamento),
que a própria spec §13 diz ser a origem do método (Paulinho Lima).

Timeframe: parametrizável (`--tf 5` ou `--tf 1`). M5 vem do parquet; M1 vem
dos CSVs do ProfitChart (`data/*_1min.csv`) via `csv_loader`. O 15s da spec
depende de tick — bloqueado até a Fase 2 do motor Dukascopy (PENDENCIAS.md).

Saídas em `estudos/saida/`:
  - PRICE_LEVELS_resultados.md   (relatório em linguagem simples — spec §11)
  - PRICE_LEVELS_feedback.md     (o que ligar/desligar no indicador — spec §12)
  - price_levels_<ativo>_<tf>.csv (tabela completa por nível — anexo)
  - dataset_price_levels.json    (agregados + metadados, p/ inspeção)

Uso:
    python estudos/price_levels.py                 # todos os ativos com base, M5
    python estudos/price_levels.py --tf 1          # M1 (só WIN/WDO hoje)
    python estudos/price_levels.py --ativos WIN WDO
    python estudos/price_levels.py --rapido        # sem sweep de robustez / walk-forward
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import comum  # noqa: E402
import config_backtest as cfg  # noqa: E402
import csv_loader  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA

# ---------------------------------------------------------------------------
# Especificação por ativo
# ---------------------------------------------------------------------------
# `tick`  incremento mínimo de preço (tolerância T do toque)
# `clock` 'brasilia' (B3, candle já BRT) | 'utc' (cTrader/Dukascopy)
# `virada` minuto do dia (hora local do candle) em que o "dia de operação"
#          começa — a baseline do dia D vale a partir daqui. B3 abre 09:00
#          BRT; FX o "dia" da Dukascopy vira 00:00 UTC (domingo 22:00 abre).
ESPEC = {
    "WIN":    dict(tick=5.0,     clock="brasilia", dec=0, virada=9 * 60),
    "WDO":    dict(tick=0.5,     clock="brasilia", dec=1, virada=9 * 60),
    "XAUUSD": dict(tick=0.01,    clock="utc",      dec=2, virada=0),
    "EURUSD": dict(tick=0.00001, clock="utc",      dec=5, virada=0),
    "GBPUSD": dict(tick=0.00001, clock="utc",      dec=5, virada=0),
    "USDJPY": dict(tick=0.001,   clock="utc",      dec=3, virada=0),
    "US100":  dict(tick=0.1,     clock="utc",      dec=1, virada=0),
}

# ---------------------------------------------------------------------------
# Grid de níveis (spec §4)
# ---------------------------------------------------------------------------
GRID_P = [round(0.20 + 0.10 * i, 2) for i in range(29)]   # 0.20 .. 3.00, passo 0.10

# ---------------------------------------------------------------------------
# Parâmetros de sensibilidade (spec §6)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Params:
    T_ticks: float = 1.0        # tolerância do toque, em ticks
    X_pct: float = 0.25         # afastamento que conta como reação, % da baseline
    Y_pct: float = 0.25         # continuação que confirma impulsão, % da baseline
    Z_min: int = 60             # janela de observação após o toque, minutos
    C_bars: int = 20            # barras mínimas p/ consolidação

CENTRAL = Params()

# varreduras de robustez (spec §6) — só X/Y/Z/C, versão em % (ATR fica p/ depois)
SWEEP = {
    "X_pct": [0.10, 0.15, 0.25, 0.40],
    "Y_pct": [0.15, 0.25, 0.40],
    "Z_min": [15, 30, 60, 120],
    "C_bars": [10, 20, 30],
}

CLASSES = ["impulsao", "reteste", "rompimento_falso", "rejeicao", "consolidacao", "neutro"]
PRIORIDADE = {c: i for i, c in enumerate(CLASSES)}   # menor índice = ganha


# ===========================================================================
# Preparação da base
# ===========================================================================

@dataclass
class BaseAtivo:
    ativo: str
    tf_min: int
    candles: pd.DataFrame          # datetime(hora local), open, high, low, close
    dias: list[pd.Timestamp]       # datas de "dia de operação" presentes
    baseline: dict                 # dia -> fechamento do dia anterior (Baseline A)
    atr_pct: dict                  # dia -> ATR(14) diário em % do preço
    _por_dia: dict = field(default_factory=dict)

    def bars_dia(self, dia: pd.Timestamp) -> pd.DataFrame:
        c = self._por_dia.get(dia)
        if c is None:
            c = self.candles[self.candles["dia_op"] == dia].reset_index(drop=True)
            self._por_dia[dia] = c
        return c


def _carregar_candles_tf(ativo: str, tf_min: int) -> pd.DataFrame | None:
    """M5 -> parquet da base processada. M1 -> CSV do ProfitChart."""
    if tf_min == 5:
        c = comum.carregar_candles(ativo)
        return c
    if tf_min == 1:
        # CSVs de 1 min ficam em data/ (não em data/csv/); nome *_1min.csv
        alvo = {"WIN": "WINFUT", "WDO": "WDOFUT"}.get(ativo)
        if alvo is None:
            return None
        cand = sorted(cfg.PASTA_DATA.glob(f"*{alvo}*1min*.csv"))
        if not cand:
            return None
        partes = [csv_loader.carregar_csv_individual(p, ativo) for p in cand]
        c = pd.concat(partes, ignore_index=True)
        c = (c[["datetime", "open", "high", "low", "close"]]
             .drop_duplicates(subset="datetime")
             .sort_values("datetime").reset_index(drop=True))
        return c
    raise ValueError(f"timeframe não suportado: {tf_min}")


def _dia_operacao(dt_series: pd.Series, virada_min: int) -> pd.Series:
    """Rótulo do 'dia de operação': tudo antes de `virada` (hora local) conta
    como o dia anterior. B3 vira 09:00, então na prática nunca separa (pregão
    começa depois). FX vira 00:00 = data do calendário direto."""
    minutos = dt_series.dt.hour * 60 + dt_series.dt.minute
    return (dt_series - pd.to_timedelta(virada_min, unit="m")).dt.normalize()


def preparar_base(ativo: str, tf_min: int) -> BaseAtivo | None:
    c = _carregar_candles_tf(ativo, tf_min)
    if c is None or c.empty:
        return None
    c = c.sort_values("datetime").reset_index(drop=True)
    espec = ESPEC.get(ativo)
    if espec is None:
        print(f"[price_levels] {ativo}: sem ESPEC — pulando")
        return None

    c["dia_op"] = _dia_operacao(c["datetime"], espec["virada"])
    dias = sorted(pd.Series(c["dia_op"].unique()))

    # OHLC diário -> Baseline A (fechamento do dia anterior) + ATR% diário.
    diario = (c.set_index("datetime").groupby(c["dia_op"].values)
              .agg(open=("open", "first"), high=("high", "max"),
                   low=("low", "min"), close=("close", "last")))
    diario.index = pd.DatetimeIndex(diario.index)
    diario = diario.sort_index()
    prev_close = diario["close"].shift(1)
    tr = np.maximum.reduce([
        diario["high"] - diario["low"],
        (diario["high"] - prev_close).abs(),
        (diario["low"] - prev_close).abs(),
    ])
    atr = pd.Series(tr, index=diario.index).rolling(14).mean()
    atr_pct = (atr / diario["close"] * 100)

    baseline = {d: float(prev_close.loc[d]) for d in diario.index if pd.notna(prev_close.loc[d])}
    atr_pct_d = {d: float(atr_pct.loc[d]) for d in diario.index if pd.notna(atr_pct.loc[d])}

    return BaseAtivo(ativo, tf_min, c, dias, baseline, atr_pct_d)


# ===========================================================================
# Classificação do 1º toque (spec §5)
# ===========================================================================

def _classificar(L: float, sinal: int, B: float, jan: pd.DataFrame,
                 it: int, p: Params, tick: float) -> tuple[str, dict, dict]:
    """`jan` = barras do toque (índice 0) até o fim da janela Z (ou fim do dia).
    `it` seria 0 aqui (a fatia já começa no toque). Devolve (classe, flags, métricas)."""
    H = jan["high"].to_numpy(); Lw = jan["low"].to_numpy(); C = jan["close"].to_numpy()
    n = len(jan)
    X = p.X_pct / 100 * B
    Y = p.Y_pct / 100 * B

    dir_afasta = sinal            # +1: acima da baseline, afastar = subir
    if sinal == 1:
        fechou_alem_idx = np.where(C > L)[0]
        excursao_alem = float(max(H.max() - L, 0.0))
        excursao_volta = float(max(L - Lw.min(), 0.0))
    else:
        fechou_alem_idx = np.where(C < L)[0]
        excursao_alem = float(max(L - Lw.min(), 0.0))
        excursao_volta = float(max(H.max() - L, 0.0))

    fechou_alem = len(fechou_alem_idx) > 0
    flags = set()

    # margem mínima que o preço tem que se AFASTAR de L (na direção do
    # rompimento) antes de um retorno contar como reteste — senão o próprio
    # pavio da barra de rompimento, que costuma encostar em L, dispararia
    # "reteste" em quase todo rompimento (era o vazamento: reteste ~45%).
    margem = max(X / 2, 5 * tick)

    classe = "neutro"
    if fechou_alem:
        i0 = int(fechou_alem_idx[0])
        if sinal == 1:
            avancou_Y = bool((H[i0:] >= L + Y).any())
            deixou_L = np.where(Lw[i0:] >= L + margem)[0]   # barra que saiu de vez
        else:
            avancou_Y = bool((Lw[i0:] <= L - Y).any())
            deixou_L = np.where(H[i0:] <= L - margem)[0]
        voltou_L = False
        j = None
        if len(deixou_L):
            id_saiu = i0 + int(deixou_L[0])
            if sinal == 1:
                volta_idx = np.where(Lw[id_saiu:] <= L)[0]
            else:
                volta_idx = np.where(H[id_saiu:] >= L)[0]
            if len(volta_idx):
                voltou_L = True
                j = id_saiu + int(volta_idx[0])

        if voltou_L:
            if sinal == 1:
                reafastou = bool((H[j:] >= L + X).any())
            else:
                reafastou = bool((Lw[j:] <= L - X).any())
            classe = "reteste" if reafastou else "rompimento_falso"
        elif avancou_Y:
            classe = "impulsao"
        else:
            # fechou além mas não avançou Y nem retestou de verdade
            volta_baseline = bool((Lw[i0:] <= L).any()) if sinal == 1 else bool((H[i0:] >= L).any())
            classe = "rompimento_falso" if volta_baseline else "neutro"
    else:
        # nenhuma barra fechou além de L
        if sinal == 1:
            afastou_baseline = bool((L - Lw >= X).any())
        else:
            afastou_baseline = bool((H - L >= X).any())
        # consolidação: maior sequência de barras CONSECUTIVAS com todo o
        # range dentro de ±X de L (spec §5.1)
        dentro = (H <= L + X) & (Lw >= L - X)
        run = maxrun = 0
        for v in dentro:
            run = run + 1 if v else 0
            maxrun = max(maxrun, run)
        if afastou_baseline:
            classe = "rejeicao"
        elif maxrun >= p.C_bars:
            classe = "consolidacao"
        else:
            classe = "neutro"

    # flags secundários (§5.2) — o que também ocorreu na janela
    if classe != "rejeicao" and not fechou_alem:
        if sinal == 1 and (L - Lw >= X).any():
            flags.add("rejeitou_tambem")
        elif sinal == -1 and (H - L >= X).any():
            flags.add("rejeitou_tambem")
    if fechou_alem and classe not in ("impulsao", "reteste", "rompimento_falso"):
        flags.add("fechou_alem")

    # tempo até reação: 1ª barra em que |mov| alcança X (volta) ou Y (além)
    bar_reacao = None
    for kk in range(1, n):
        if sinal == 1:
            mov_volta = L - Lw[kk]; mov_alem = H[kk] - L
        else:
            mov_volta = H[kk] - L; mov_alem = L - Lw[kk]
        if mov_volta >= X or mov_alem >= Y:
            bar_reacao = kk
            break

    met = {
        "excursao_alem_pct": round(excursao_alem / B * 100, 4),
        "excursao_volta_pct": round(excursao_volta / B * 100, 4),
        "bar_reacao": bar_reacao,
    }
    return classe, flags, met


def _z_barras(tf_min: int, z_min: int) -> int:
    return max(1, z_min // tf_min)


def varrer_dia(base: BaseAtivo, dia: pd.Timestamp, p: Params) -> list[dict]:
    B = base.baseline.get(dia)
    if B is None or B <= 0:
        return []
    bars = base.bars_dia(dia)
    if len(bars) < 3:
        return []
    H = bars["high"].to_numpy(); Lw = bars["low"].to_numpy()
    O = bars["open"].to_numpy()
    horas = bars["datetime"].dt.hour.to_numpy()
    tol = p.T_ticks * ESPEC[base.ativo]["tick"]
    z_bars = _z_barras(base.tf_min, p.Z_min)
    atrp = base.atr_pct.get(dia)

    out = []
    for p_pct in GRID_P:
        for sinal in (1, -1):
            L = B * (1 + sinal * p_pct / 100)
            if sinal == 1:
                toques = np.where(H >= L - tol)[0]
            else:
                toques = np.where(Lw <= L + tol)[0]
            if len(toques) == 0:
                out.append({"dia": dia, "p": p_pct, "sinal": sinal, "tocou": 0})
                continue
            it = int(toques[0])
            gap = it == 0 and ((O[0] > L) if sinal == 1 else (O[0] < L))
            jan = bars.iloc[it: it + z_bars] if p.Z_min else bars.iloc[it:]
            if len(jan) < 2:
                out.append({"dia": dia, "p": p_pct, "sinal": sinal, "tocou": 0})
                continue
            classe, flags, met = _classificar(L, sinal, B, jan, 0, p, tol)
            # direção de aproximação (§5.4): veio da baseline (afastando) ou voltando?
            if it >= 2:
                antes = bars["close"].to_numpy()[max(0, it - 3):it]
                if len(antes) >= 2:
                    subindo = antes[-1] > antes[0]
                else:
                    subindo = True
            else:
                subindo = True
            aprox = "afastando" if (subindo == (sinal == 1)) else "voltando"
            out.append({
                "dia": dia, "p": p_pct, "sinal": sinal, "tocou": 1,
                "classe": classe, "flags": sorted(flags),
                "hora": int(horas[it]), "gap": bool(gap),
                "aprox": aprox, "atr_pct": atrp,
                "n_toques_extra": int(len(toques) - 1),
                **met,
            })
    return out


# ===========================================================================
# Agregação por nível (spec §7) + score (spec §8)
# ===========================================================================

def agregar(registros: list[dict], base: BaseAtivo) -> pd.DataFrame:
    reg = pd.DataFrame(registros)
    reg["ano"] = pd.to_datetime(reg["dia"]).dt.year
    linhas = []
    for (p_pct, sinal), g in reg.groupby(["p", "sinal"]):
        n_dias = len(g)
        toc = g[g["tocou"] == 1]
        n_t = len(toc)
        d = {
            "ativo": base.ativo, "tf": f"M{base.tf_min}", "baseline": "fechamento",
            "lado": "+" if sinal == 1 else "-", "p": p_pct,
            "n_dias": n_dias, "n_toques": n_t,
            "taxa_toque": round(n_t / n_dias, 4) if n_dias else 0.0,
        }
        for c in CLASSES:
            d[f"pct_{c}"] = round(float((toc["classe"] == c).mean()), 4) if n_t else 0.0
        d["selo"] = comum.selo_amostra(n_t)
        # IC de Wilson na proporção "reação útil" (rej + reteste + consol)
        k_util = int(toc["classe"].isin(["rejeicao", "reteste", "consolidacao"]).sum()) if n_t else 0
        lo, hi = comum.wilson(k_util, n_t)
        d["reacao_util"] = round(k_util / n_t, 4) if n_t else 0.0
        d["reacao_util_ic"] = [round(lo, 3), round(hi, 3)]
        if n_t:
            d["excursao_alem_pct"] = round(float(toc["excursao_alem_pct"].mean()), 4)
            d["excursao_volta_pct"] = round(float(toc["excursao_volta_pct"].mean()), 4)
            br = toc["bar_reacao"].dropna()
            d["min_ate_reacao"] = round(float(br.mean()) * base.tf_min, 1) if len(br) else None
            d["pct_gap"] = round(float(toc["gap"].mean()), 4)
            # consistência temporal: reacao_util (rej+reteste+consol) por ano
            porano = toc.groupby("ano")["classe"].apply(
                lambda s: float(s.isin(["rejeicao", "reteste", "consolidacao"]).mean()))
            d["reacao_util_por_ano"] = {int(k): round(v, 3) for k, v in porano.items()}
            d["desvio_ano"] = round(float(porano.std()), 4) if len(porano) > 1 else 0.0
        else:
            for k in ("excursao_alem_pct", "excursao_volta_pct", "min_ate_reacao", "pct_gap", "desvio_ano"):
                d[k] = None
            d["reacao_util_por_ano"] = {}
        linhas.append(d)
    return pd.DataFrame(linhas)


def _norm(s: pd.Series) -> pd.Series:
    lo, hi = s.min(), s.max()
    if pd.isna(lo) or hi == lo:
        return pd.Series(0.5, index=s.index)
    return (s - lo) / (hi - lo)


N_TOQUES_MIN = 20   # abaixo disso o nível não entra no ranking "confiável"
                    # (estudos/README §5 — selo de amostra em toda métrica)


def pontuar(ag: pd.DataFrame) -> pd.DataFrame:
    """Score 0–100 por (lado, p), normalizado DENTRO do ativo (spec §8).

    Ajuste sobre a fórmula da spec (pesos são "ajustáveis, se mudar registrar"):
    `relevancia` deixa de ser componente aditivo e vira GATE — nível com
    taxa de toque muito baixa não pode encabeçar o ranking (era o vazamento:
    ±3% tocado em 2% dos dias, n=10, ganhando por amostra minúscula)."""
    ag = ag.copy()
    eps = 1e-6
    reacao_util = ag["pct_rejeicao"] + ag["pct_reteste"] + ag["pct_consolidacao"]
    nitidez = (ag["pct_rejeicao"] + ag["pct_reteste"]) / (ag["pct_neutro"] + ag["pct_rompimento_falso"] + eps)
    tt = ag["taxa_toque"].fillna(0)
    # relevância: 0 se quase nunca tocado ou tocado demais; rampa nas pontas
    relevancia = np.where(tt < 0.05, 0.0,
                 np.where(tt < 0.15, (tt - 0.05) / 0.10,
                 np.where(tt > 0.95, 0.0,
                 np.where(tt > 0.85, (0.95 - tt) / 0.10, 1.0))))
    relevancia = pd.Series(relevancia, index=ag.index)
    consistencia = 1 - _norm(ag["desvio_ano"].fillna(ag["desvio_ano"].max()))
    retorno = ag["excursao_volta_pct"].fillna(0)
    # gate: nível raramente tocado (ou tocado demais) e/ou amostra pequena não
    # entra no ranking "confiável" — era o vazamento (±3% tocado em 2% dos
    # dias, n=10, encabeçando por amostra minúscula).
    confiavel = (ag["n_toques"] >= N_TOQUES_MIN) & (relevancia > 0.2)

    ag["comp_reacao_util"] = reacao_util.round(3)
    ag["comp_nitidez"] = nitidez.round(3)
    ag["comp_relevancia"] = relevancia.round(3)
    ag["comp_consistencia"] = consistencia.round(3)
    ag["confiavel"] = confiavel

    score = (0.35 * _norm(reacao_util)
             + 0.25 * _norm(nitidez)
             + 0.15 * relevancia
             + 0.15 * consistencia
             + 0.10 * _norm(retorno))
    ag["score"] = (100 * score).round(1)
    # não-confiáveis vão pro fim, ordenados por score entre si
    ag = ag.sort_values(["confiavel", "score"], ascending=[False, False]).reset_index(drop=True)
    return ag


# ===========================================================================
# Robustez (spec §6/§10) e walk-forward (spec §10)
# ===========================================================================

def _top_n_niveis(ag_pont: pd.DataFrame, n: int = 6) -> list[str]:
    conf = ag_pont[ag_pont["confiavel"]] if "confiavel" in ag_pont.columns else ag_pont
    return [f"{r.lado}{r.p:.2f}" for r in conf.head(n).itertuples()]


def _plato(ag_pont: pd.DataFrame) -> dict:
    """spec §10: nível bom é um PLATÔ — os vizinhos (p ± 0,10/0,20) têm score
    parecido. Nível bom isolado entre vizinhos ruins = suspeito."""
    sc = {(r.lado, round(r.p, 2)): r.score for r in ag_pont.itertuples()}
    out = {}
    for r in ag_pont[ag_pont["confiavel"]].head(10).itertuples():
        viz = [sc.get((r.lado, round(r.p + d, 2)))
               for d in (-0.20, -0.10, 0.10, 0.20)]
        viz = [v for v in viz if v is not None]
        rot = f"{r.lado}{r.p:.2f}"
        if not viz:
            out[rot] = "sem vizinhos"
        else:
            media_viz = sum(viz) / len(viz)
            out[rot] = ("platô" if media_viz >= r.score - 15 else "isolado (suspeito)")
    return out


def robustez(base: BaseAtivo, registros_central: list[dict], top_central: list[str]) -> dict:
    """Roda o estudo nas combinações de X/Y/Z/C e checa se o top-N se mantém."""
    resultado = {}
    for par, valores in SWEEP.items():
        for v in valores:
            if getattr(CENTRAL, par) == v:
                continue
            p = Params(**{**CENTRAL.__dict__, par: v})
            regs = []
            for dia in base.dias:
                regs.extend(varrer_dia(base, dia, p))
            ag = pontuar(agregar(regs, base))
            top = _top_n_niveis(ag)
            inter = len(set(top) & set(top_central))
            resultado[f"{par}={v}"] = {
                "top_n": top,
                "coincide_com_central": inter,
                "de": len(top_central),
            }
    return resultado


def walk_forward(base: BaseAtivo, registros: list[dict]) -> dict:
    """Divide em blocos anuais; top-N por bloco vs top-N geral (spec §10)."""
    reg = pd.DataFrame(registros)
    reg["ano"] = pd.to_datetime(reg["dia"]).dt.year
    geral = _top_n_niveis(pontuar(agregar(registros, base)))
    por_ano = {}
    for ano, g in reg.groupby("ano"):
        if g["tocou"].sum() < 50:
            continue
        top = _top_n_niveis(pontuar(agregar(g.to_dict("records"), base)))
        por_ano[int(ano)] = {"top_n": top, "coincide": len(set(top) & set(geral))}
    return {"geral": geral, "por_ano": por_ano}


def confundidor_tendencia(base: BaseAtivo, registros: list[dict]) -> dict:
    """Controla pelo regime de tendência maior (H1) — a lição do estudo de
    zonas: todo efeito aparente tem que sobreviver DENTRO de cada regime."""
    h1 = comum.resample_h1(base.candles.rename(columns={"datetime": "datetime"})[
        ["datetime", "open", "high", "low", "close"]])
    swings_all = comum.detectar_swings(h1, k=3)
    # tendência no fim de cada dia de operação
    tend_por_dia = {}
    for dia in base.dias:
        corte = pd.Timestamp(dia)
        sw = [s for s in swings_all if pd.Timestamp(s["t"]) < corte]
        tend_por_dia[dia] = comum.classificar_tendencia(sw) if len(sw) >= 4 else "lateral"
    reg = pd.DataFrame(registros)
    reg["tend"] = reg["dia"].map(tend_por_dia)
    out = {}
    for tend, g in reg.groupby("tend"):
        toc = g[g["tocou"] == 1]
        if len(toc) < 30:
            out[tend] = {"n": int(len(toc)), "nota": "amostra insuficiente"}
            continue
        util = float(toc["classe"].isin(["rejeicao", "reteste", "consolidacao"]).mean())
        out[tend] = {"n": int(len(toc)), "reacao_util": round(util, 3)}
    return out


# ===========================================================================
# Pipeline por ativo
# ===========================================================================

def rodar_ativo(ativo: str, tf_min: int, rapido: bool) -> dict | None:
    base = preparar_base(ativo, tf_min)
    if base is None:
        return None
    diag = {
        "ativo": ativo, "tf": f"M{tf_min}",
        "clock": ESPEC[ativo]["clock"],
        "dias_total": len(base.dias),
        "dias_com_baseline": len(base.baseline),
        "periodo": [str(base.dias[0].date()), str(base.dias[-1].date())],
        "candles": len(base.candles),
        "excluidos": {
            "dias_sem_baseline": len(base.dias) - len(base.baseline),
        },
    }
    print(f"[price_levels] {ativo} M{tf_min}: {diag['dias_com_baseline']} dias com baseline, "
          f"{diag['periodo'][0]} a {diag['periodo'][1]}")

    registros = []
    for dia in base.dias:
        registros.extend(varrer_dia(base, dia, CENTRAL))

    ag = pontuar(agregar(registros, base))
    top_central = _top_n_niveis(ag)
    conf = ag[ag["confiavel"]]
    ruido = ag[~ag["confiavel"]].sort_values("taxa_toque")

    res = {
        "diag": diag,
        "central": {"params": CENTRAL.__dict__},
        "niveis": ag.to_dict("records"),
        "top_n": top_central,
        "n_confiaveis": int(conf.shape[0]),
        "plato": _plato(ag),
        "raramente_tocado": [f"{r.lado}{r.p:.2f}" for r in ruido.head(10).itertuples()],
        "piores_confiaveis": [f"{r.lado}{r.p:.2f}" for r in conf.tail(6).itertuples()],
    }
    if not rapido:
        print(f"[price_levels] {ativo} M{tf_min}: robustez...")
        res["robustez"] = robustez(base, registros, top_central)
        print(f"[price_levels] {ativo} M{tf_min}: walk-forward...")
        res["walk_forward"] = walk_forward(base, registros)
        print(f"[price_levels] {ativo} M{tf_min}: confundidor tendência...")
        res["confundidor_tendencia"] = confundidor_tendencia(base, registros)

    # anexo CSV por ativo
    csv_path = PASTA_SAIDA / f"price_levels_{ativo}_M{tf_min}.csv"
    ag_csv = ag.drop(columns=["reacao_util_por_ano"], errors="ignore")
    ag_csv.to_csv(csv_path, index=False, encoding="utf-8")
    res["anexo_csv"] = csv_path.name
    return res


# ===========================================================================
# Relatórios (spec §11 e §12)
# ===========================================================================

def _fmt_nivel(r: dict) -> str:
    ic = r.get("reacao_util_ic", [0, 0])
    return (f"    {r['lado']}{r['p']:.2f}%   score {r['score']:>5.1f}   "
            f"reação útil {r['reacao_util']*100:.0f}% (IC {ic[0]*100:.0f}–{ic[1]*100:.0f}%) — "
            f"rejeita {r['pct_rejeicao']*100:.0f}% · reteste {r['pct_reteste']*100:.0f}% · "
            f"impulsão {r['pct_impulsao']*100:.0f}% · fura {r['excursao_alem_pct']:.2f}%   "
            f"[toca {r['taxa_toque']*100:.0f}% dos dias, n={r['n_toques']}, {r['selo']}]")


def _veredito_ativo(res: dict) -> tuple[str, str]:
    """(rótulo, frase) na escala do estudos/README."""
    niveis = [r for r in res["niveis"] if r["confiavel"]]
    if not niveis:
        return "inconclusivo", "nenhum nível com amostra suficiente."
    util_medio = float(np.mean([r["reacao_util"] for r in niveis]))
    imp_medio = float(np.mean([r["pct_impulsao"] for r in niveis]))
    wf = res.get("walk_forward", {}).get("por_ano", {})
    anos_ok = sum(1 for v in wf.values() if v["coincide"] >= 4)
    # dispersão dos scores entre os confiáveis (todos parecidos = nenhum nível especial)
    scores = [r["score"] for r in niveis]
    amplitude = max(scores) - min(scores)
    if imp_medio > util_medio + 0.10:
        return ("premissa não sustentada",
                f"o preço IMPULSA através dos níveis mais do que os respeita "
                f"(impulsão {imp_medio*100:.0f}% vs reação útil {util_medio*100:.0f}%). "
                f"Nenhum % fixo se destaca (amplitude de score entre os confiáveis: "
                f"{amplitude:.0f} pts). Walk-forward: {anos_ok}/{len(wf)} anos coincidem.")
    if len(wf) < 2:
        return ("inconclusivo por amostra temporal",
                f"reação útil {util_medio*100:.0f}% (impulsão {imp_medio*100:.0f}%), "
                f"mas só {len(wf)} bloco anual de walk-forward — sem como testar "
                f"estabilidade. Ampliar histórico antes de concluir.")
    if anos_ok < max(1, len(wf) - 1):
        return ("indício instável",
                f"há reação útil ({util_medio*100:.0f}%) mas o top-N não se mantém "
                f"entre anos ({anos_ok}/{len(wf)}). Indicativo, não confiável.")
    return ("indício a favor",
            f"reação útil {util_medio*100:.0f}%, top-N estável ({anos_ok}/{len(wf)} anos).")


def relatorio_resultados(todos: dict, tf_min: int) -> str:
    L = []
    L.append("# Resultados do backtest — Price Levels Anticovardia")
    L.append("")
    L.append(f"Timeframe: **M{tf_min}**. Baseline: **fechamento do pregão anterior** "
             "(Baseline A). Baseline B / preço de ajuste NÃO rodou — não há série "
             "de settlement no sistema (ver `FONTES_DADOS_BACKTEST_PriceLevels.md`).")
    L.append("")
    L.append("## Veredito")
    for ativo, res in todos.items():
        if not res:
            continue
        rot, frase = _veredito_ativo(res)
        L.append(f"- **{ativo} — {rot}.** {frase}")
    L.append("")
    L.append("## Resumo")
    for ativo, res in todos.items():
        if not res:
            continue
        top = ", ".join(f"{t}%" for t in res["top_n"][:5]) or "(nenhum nível confiável)"
        L.append(f"- **{ativo}**: dos {res['n_confiaveis']} níveis com amostra suficiente "
                 f"(≥ {N_TOQUES_MIN} toques e 5–95% de dias tocados), o preço mais "
                 f"respeita {top}.")
    L.append("")
    L.append("## Como foi medido")
    L.append(f"Para cada dia, a baseline é o fechamento do dia anterior. A partir dela "
             f"traça-se 58 linhas (± {GRID_P[0]}% a {GRID_P[-1]}%, passo 0,10%, os dois "
             f"lados medidos separado). No 1º toque de cada linha no dia, classifica-se "
             f"a reação numa janela de {CENTRAL.Z_min} min: **rejeição** (o preço se "
             f"afasta ≥ {CENTRAL.X_pct}% de volta pra baseline sem fechar além da linha), "
             f"**impulsão** (fecha além e avança mais ≥ {CENTRAL.Y_pct}%), **reteste** "
             f"(rompe, volta a tocar, e segue), **rompimento falso** (rompe fraco e "
             f"volta), **consolidação** (fica de lado ± {CENTRAL.X_pct}% da linha por "
             f"≥ {CENTRAL.C_bars} barras), **neutro** (atravessa sem reação medível). "
             f"O score 0–100 pesa reação útil (0,35), nitidez (0,25), relevância da "
             f"taxa de toque (0,15), consistência entre anos (0,15) e retorno médio "
             f"em direção à baseline (0,10), tudo normalizado dentro do ativo.")
    L.append("")
    L.append("## Por ativo")
    for ativo, res in todos.items():
        if not res:
            continue
        d = res["diag"]
        L.append("")
        L.append(f"### {ativo}")
        L.append(f"- Período analisado: {d['periodo'][0]} a {d['periodo'][1]}  "
                 f"({d['dias_com_baseline']} pregões)")
        L.append(f"- Relógio dos candles: {d['clock']}")
        conf = [r for r in res["niveis"] if r["confiavel"]]
        L.append(f"- Níveis CONFIÁVEIS que o preço mais respeita (melhor → pior):")
        for r in conf[:8]:
            L.append(_fmt_nivel(r))
        if res.get("plato"):
            isolados = [k for k, v in res["plato"].items() if "isolado" in v]
            L.append(f"- Teste de platô (nível bom deve ter vizinhos parecidos): "
                     + (f"suspeitos por estarem isolados: {', '.join(isolados)}"
                        if isolados else "todos os do topo formam platô com os vizinhos"))
        L.append(f"- Piores níveis entre os confiáveis (marcar por último): "
                 f"{', '.join(res['piores_confiaveis'])}")
        L.append(f"- Níveis raramente tocados / tocados demais (fora do ranking): "
                 f"{', '.join(res['raramente_tocado'])}")
        # assimetria + / −
        ag = pd.DataFrame(res["niveis"])
        mais = ag[ag["lado"] == "+"]["score"].mean()
        menos = ag[ag["lado"] == "-"]["score"].mean()
        L.append(f"- Diferença entre subir e cair: score médio lado + = {mais:.1f}, "
                 f"lado − = {menos:.1f} "
                 f"({'assimétrico' if abs(mais - menos) > 8 else 'simétrico'})")
        if "walk_forward" in res:
            wf = res["walk_forward"]
            linhas_wf = []
            for ano, info in sorted(wf["por_ano"].items()):
                linhas_wf.append(f"{ano}: {info['coincide']}/{len(wf['geral'])}")
            L.append(f"- Walk-forward (top-6 por ano vs geral): {', '.join(linhas_wf)}")
        if "confundidor_tendencia" in res:
            ct = res["confundidor_tendencia"]
            partes = [f"{k} n={v['n']}"
                      + (f" útil={v['reacao_util']}" if "reacao_util" in v else "")
                      for k, v in ct.items()]
            L.append(f"- Reação útil por regime de tendência (H1): {'; '.join(partes)}")
        if "robustez" in res:
            rb = res["robustez"]
            fracos = [k for k, v in rb.items() if v["coincide_com_central"] <= 3]
            L.append(f"- Robustez: dos {len(rb)} ajustes testados de X/Y/Z/C, "
                     f"{len(rb) - len(fracos)} mantêm ≥ 4 dos 6 níveis do topo. "
                     + (f"Sensível a: {', '.join(fracos)}." if fracos else "Estável."))
        L.append(f"- Tabela completa (todos os %): anexo `{res['anexo_csv']}`")
    L.append("")
    L.append("## Ressalvas metodológicas")
    L.append("- Anti-lookahead: a baseline do dia D usa só o fechamento de D-1.")
    L.append("- Sem custo (a spec não simula trade, só mede reação).")
    L.append("- Baseline B (ajuste) fora de escopo — sem série de settlement.")
    L.append("- 15s da spec depende de tick (Fase 2 do motor Dukascopy).")
    return "\n".join(L) + "\n"


def relatorio_feedback(todos: dict, tf_min: int) -> str:
    L = []
    L.append("# Feedback do backtest → configuração do indicador")
    L.append("")
    L.append(f"(Timeframe M{tf_min}, Baseline A / fechamento anterior.)")
    L.append("")
    L.append("## Veredito geral")
    for ativo, res in todos.items():
        if not res:
            continue
        rot, frase = _veredito_ativo(res)
        L.append(f"- **{ativo} — {rot}.** {frase}")
    L.append("")
    L.append("> Onde o veredito é *premissa não sustentada* / *indício instável*, "
             "a lista de níveis abaixo é o \"menos ruim\", não uma recomendação de "
             "ligar por padrão. O ranking de score é raso (níveis muito parecidos).")
    L.append("")
    L.append("## Baseline padrão por ativo")
    L.append("- Todos: **Fechamento** — Baseline B (ajuste) não testada (sem série).")
    L.append("")
    L.append("## Níveis que o indicador NÃO PODE deixar de marcar (ligar por padrão)")
    for ativo, res in todos.items():
        if not res:
            continue
        top = res["top_n"]
        scores = {f"{r['lado']}{r['p']:.2f}": r["score"] for r in res["niveis"]}
        marcados = "  ".join(f"{t} (score {scores.get(t, 0):.0f})" for t in top)
        L.append(f"- **{ativo}**: {marcados}")
    L.append("")
    L.append("## Níveis a deixar DESLIGADOS por padrão (raramente tocados / só ruído)")
    for ativo, res in todos.items():
        if not res:
            continue
        L.append(f"- **{ativo}**: {', '.join(res['raramente_tocado'])}")
    L.append("")
    L.append("## Veredito")
    for ativo, res in todos.items():
        if not res:
            continue
        wf = res.get("walk_forward", {})
        n_ok = sum(1 for v in wf.get("por_ano", {}).values()
                   if v["coincide"] >= 4)
        n_anos = len(wf.get("por_ano", {}))
        estavel = n_anos and n_ok >= max(1, n_anos - 1)
        L.append(f"- **{ativo}**: top-6 {'ESTÁVEL' if estavel else 'INSTÁVEL'} no "
                 f"walk-forward ({n_ok}/{n_anos} anos coincidem ≥4/6). "
                 + ("Confiável pra ligar por padrão." if estavel
                    else "Tratar como indicativo, não travar no indicador."))
    L.append("")
    L.append("## Assimetria + / −")
    for ativo, res in todos.items():
        if not res:
            continue
        ag = pd.DataFrame(res["niveis"])
        mais = ag[ag["lado"] == "+"]["score"].mean()
        menos = ag[ag["lado"] == "-"]["score"].mean()
        rel = "relevante" if abs(mais - menos) > 8 else "desprezível"
        L.append(f"- **{ativo}**: {rel} (score médio + {mais:.1f} vs − {menos:.1f}).")
    return "\n".join(L) + "\n"


# ===========================================================================
# Main
# ===========================================================================

def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", type=int, default=5, choices=(1, 5))
    ap.add_argument("--ativos", nargs="*", default=None)
    ap.add_argument("--rapido", action="store_true")
    args = ap.parse_args()

    ativos = args.ativos or list(ESPEC.keys())
    print("=" * 80)
    print(f"  BACKTEST Price Levels Anticovardia — M{args.tf}")
    print(f"  Ativos: {ativos}")
    print("=" * 80)

    todos = {}
    for ativo in ativos:
        try:
            todos[ativo] = rodar_ativo(ativo, args.tf, args.rapido)
        except Exception as e:
            import traceback
            print(f"[price_levels] {ativo}: ERRO — {e}")
            traceback.print_exc()
            todos[ativo] = None

    com_dado = {k: v for k, v in todos.items() if v}
    if not com_dado:
        print("\nNenhum ativo com base de candles. Rode --setup / --setup-dukascopy antes.")
        return

    sufixo = f"_M{args.tf}"
    (PASTA_SAIDA / f"PRICE_LEVELS_resultados{sufixo}.md").write_text(
        relatorio_resultados(com_dado, args.tf), encoding="utf-8")
    (PASTA_SAIDA / f"PRICE_LEVELS_feedback{sufixo}.md").write_text(
        relatorio_feedback(com_dado, args.tf), encoding="utf-8")
    (PASTA_SAIDA / f"dataset_price_levels{sufixo}.json").write_text(
        json.dumps(com_dado, ensure_ascii=False, default=str, indent=1), encoding="utf-8")

    print("\n" + "=" * 80)
    print("  CONCLUÍDO. Saídas em estudos/saida/:")
    print(f"   - PRICE_LEVELS_resultados{sufixo}.md")
    print(f"   - PRICE_LEVELS_feedback{sufixo}.md")
    for ativo, res in com_dado.items():
        print(f"   - {res['anexo_csv']}")
    print("=" * 80)


if __name__ == "__main__":
    main()
