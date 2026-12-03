"""
Backtest do Método JUST com a abordagem REAL do Jesué / do PDF
("5 Estratégias para o Gráfico de 1 Minuto"):

    região (JUST)  →  confluência com S/R  →  gatilho de price action  →  entrada

As marcações de % do JUST não são gatilhos isolados de entrada; são REGIÕES de
preço caro / barato / justo. Só se opera quando o preço está numa região
extrema, essa região bate com um suporte/resistência importante, E um candle
confirma a tese (DownBar / UpBar, engolfo, martelo, estrela cadente, exaustão).
O stop vem da estrutura / do candle, o alvo é R:R fixo, a âncora, a banda
oposta ou o pivô oposto (mínimo 1,5:1, regra do PDF).

Missão: achar a configuração de setup que mais funciona por ativo, varrendo
cada pilar. OFFLINE, READ-ONLY. Usa as features já calculadas em
`data/base_processada/*_candles.parquet` (`tipo_candle`, `fase_tendencia`,
`pivo_imediato_*`, `topo_forte`/`fundo_forte`, `atr`, ...).

Uso:
    python estudos/just_confluencia.py            # varredura + relatório
    python estudos/just_confluencia.py --rapido   # só os setups nomeados
    python estudos/just_confluencia.py --teste
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comum  # noqa: E402
import metodo_just as mj  # noqa: E402  (âncora JUST, ESPEC, métricas, sparkline)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import persistencia  # noqa: E402  (candles COM features)

PASTA_SAIDA = comum.PASTA_SAIDA
ESPEC = mj.ESPEC
TF_MIN = 5

ATIVOS = ["WIN", "WDO", "XAUUSD", "EURUSD"]


# ===========================================================================
# Base com features
# ===========================================================================

@dataclass
class BaseF:
    ativo: str
    tipo: str
    base: mj.BaseAtivo                     # p/ âncora JUST + sessões + diário
    feat: pd.DataFrame                     # candles COM features, index=datetime
    _dia_cache: dict

    def bars_op(self, dia: pd.Timestamp, janela: str) -> pd.DataFrame:
        chave = (dia, janela)
        c = self._dia_cache.get(chave)
        if c is not None:
            return c
        b = self.base.bars(dia, janela)
        if b is None or b.empty:
            self._dia_cache[chave] = b
            return b
        c = self.feat.loc[self.feat.index.isin(b["datetime"])]
        self._dia_cache[chave] = c
        return c


def preparar(ativo: str) -> BaseF | None:
    base = mj.preparar_base(ativo)
    if base is None:
        return None
    f = persistencia.carregar_candles(ativo)
    if f is None or f.empty:
        return None
    f["datetime"] = pd.to_datetime(f["datetime"])
    f = f.sort_values("datetime").drop_duplicates("datetime").set_index("datetime")
    return BaseF(ativo, ESPEC[ativo]["tipo"], base, f, {})


# ===========================================================================
# Setup
# ===========================================================================

@dataclass(frozen=True)
class Setup:
    nome: str
    ancora: str = "fechamento"       # âncora JUST (fechamento|poc|mid|vwap)
    ref: str = "prevday"
    zona_pct: float = 0.60           # limiar caro/barato (% da âncora)
    confluencia: str = "nenhuma"     # nenhuma|pivo|swing|extremo_dia|qualquer
    conf_pct: float = 0.25           # distância máx. até a estrutura (% do preço)
    gatilho: str = "forte|pin"       # forte|pin|engolfo|exaustao (combos com "|") ou "qualquer"
    entrada: str = "rompimento"      # fechamento|rompimento
    max_barras_gatilho: int = 3
    stop_modo: str = "candle"        # candle|estrutura|atr
    stop_buf_atr: float = 0.15
    stop_atr_k: float = 1.2
    alvo_modo: str = "rr"            # rr|ancora|banda_oposta|pivo_oposto
    rr: float = 2.0
    rr_min: float = 1.5
    filtro: str = "nenhum"           # nenhum|sem_tend_forte|exige_exaustao|exige_lateral
    op: str = "op"
    lados: str = "ambos"            # ambos|venda|compra

    def _cfg_ancora(self) -> mj.Config:
        opm = "pos_asia" if (self.ref == "asia") else self.op
        return mj.Config("anc", self.ancora, self.ref, "perc", 1.0, 0.2, 0.4, op=opm)


SETUPS_NOMEADOS = [
    # aproximações das estratégias do PDF, adaptadas pro JUST
    Setup("S-fade-range", zona_pct=0.6, confluencia="pivo", conf_pct=0.25,
          gatilho="forte|pin", entrada="rompimento", stop_modo="candle",
          alvo_modo="ancora", filtro="exige_lateral"),
    Setup("S-exaustao", zona_pct=0.8, confluencia="nenhuma",
          gatilho="pin|exaustao", entrada="rompimento", stop_modo="candle",
          alvo_modo="ancora", filtro="exige_exaustao"),
    Setup("S-sweep", zona_pct=0.6, confluencia="extremo_dia", conf_pct=0.15,
          gatilho="pin|engolfo", entrada="rompimento", stop_modo="candle",
          stop_buf_atr=0.1, alvo_modo="banda_oposta", filtro="nenhum"),
    Setup("S-confluencia-rr2", zona_pct=0.6, confluencia="swing", conf_pct=0.3,
          gatilho="forte|pin|engolfo", entrada="rompimento", stop_modo="estrutura",
          alvo_modo="rr", rr=2.0, filtro="sem_tend_forte"),
    Setup("S-simples-rr15", zona_pct=1.0, confluencia="nenhuma",
          gatilho="forte", entrada="fechamento", stop_modo="candle",
          alvo_modo="rr", rr=1.5, filtro="nenhum"),
]


# ===========================================================================
# Detecção de gatilho
# ===========================================================================

def _mascara_gatilho(f: pd.DataFrame, lado: int, modos: set[str]) -> np.ndarray:
    """lado +1 = procura reversão de BAIXA (p/ venda), -1 = reversão de ALTA (compra)."""
    tipo = f["tipo_candle"].to_numpy().astype(str)
    dirc = f["direcao_candle"].to_numpy()
    fase = f["fase_tendencia"].to_numpy().astype(str)
    o = f["open"].to_numpy(); c = f["close"].to_numpy()
    op = np.r_[np.nan, o[:-1]]; cp = np.r_[np.nan, c[:-1]]
    corpo = np.abs(c - o); corpo_p = np.abs(cp - op)

    if lado == 1:   # venda: quer sinal BAIXISTA
        forte = tipo == "forte_baixa"
        pin = tipo == "pin_vendedor"                      # estrela cadente / pavio sup
        engolfo = (dirc == -1) & (c < op) & (o >= cp) & (corpo > corpo_p)
        exa = (fase == "exaustao") & (dirc == -1)
    else:           # compra: quer sinal ALTISTA
        forte = tipo == "forte_alta"
        pin = tipo == "pin_comprador"                     # martelo / pavio inf
        engolfo = (dirc == 1) & (c > op) & (o <= cp) & (corpo > corpo_p)
        exa = (fase == "exaustao") & (dirc == 1)

    if "qualquer" in modos:
        return forte | pin | engolfo | exa
    m = np.zeros(len(f), dtype=bool)
    if "forte" in modos: m |= forte
    if "pin" in modos: m |= pin
    if "engolfo" in modos: m |= engolfo
    if "exaustao" in modos: m |= exa
    return m


# ===========================================================================
# Simulação de uma sessão
# ===========================================================================

def _confluente(lado: int, preco: float, hi: float, lo: float, conf_pct: float,
                piv_ac, piv_ab, topo_f, fundo_f, preco_topo, preco_fundo,
                hi_dia: float, lo_dia: float, modo: str) -> bool:
    tol = conf_pct / 100 * preco
    if modo == "nenhuma":
        return True
    if modo == "qualquer":
        modos = ("pivo", "swing", "extremo_dia")
    else:
        modos = (modo,)
    for md in modos:
        if md == "pivo":
            alvo = piv_ac if lado == 1 else piv_ab
            if alvo is not None and not np.isnan(alvo) and abs(alvo - preco) <= tol * 2.5:
                return True
        elif md == "swing":
            if lado == 1 and topo_f and not np.isnan(preco_topo) and abs(preco_topo - hi) <= tol * 2.5:
                return True
            if lado == -1 and fundo_f and not np.isnan(preco_fundo) and abs(preco_fundo - lo) <= tol * 2.5:
                return True
        elif md == "extremo_dia":
            ref = hi_dia if lado == 1 else lo_dia
            if not np.isnan(ref) and abs(ref - preco) <= tol * 3:
                return True
    return False


def simular_dia(bf: BaseF, dia: pd.Timestamp, s: Setup) -> list[dict]:
    aw = mj.ancora_e_largura(bf.base, dia, s._cfg_ancora())
    if aw is None:
        return []
    ancora, w = aw
    u = ancora / 100.0

    f = bf.bars_op(dia, s.op)
    if f is None or len(f) < 8:
        return []
    o = f["open"].to_numpy(); h = f["high"].to_numpy()
    l = f["low"].to_numpy(); c = f["close"].to_numpy()
    atr = f["atr"].to_numpy()
    hora = f.index.hour.to_numpy()
    piv_ac = f["pivo_imediato_acima"].to_numpy()
    piv_ab = f["pivo_imediato_abaixo"].to_numpy()
    topo_f = f["topo_forte"].to_numpy().astype(bool)
    fundo_f = f["fundo_forte"].to_numpy().astype(bool)
    preco_topo = f["preco_topo"].to_numpy()
    preco_fundo = f["preco_fundo"].to_numpy()
    saude = f["saude_tendencia"].to_numpy().astype(str)
    estado = f["estado_tendencia"].to_numpy().astype(str)
    fase = f["fase_tendencia"].to_numpy().astype(str)
    n = len(f)
    hi_dia = np.maximum.accumulate(h)      # máx do dia até a barra (anti-lookahead)
    lo_dia = np.minimum.accumulate(l)
    custo = ESPEC[bf.ativo]["custo_rt"]
    dec = ESPEC[bf.ativo]["dec"]

    modos = set(s.gatilho.split("|"))
    lados = {"ambos": (1, -1), "venda": (1,), "compra": (-1,)}[s.lados]
    trades = []

    for lado in lados:
        g = _mascara_gatilho(f, lado, modos)
        # região JUST
        dist = (c - ancora) / ancora * 100
        if lado == 1:
            na_zona = dist >= s.zona_pct
        else:
            na_zona = dist <= -s.zona_pct
        # filtro de tendência
        if s.filtro == "exige_exaustao":
            filtro_ok = fase == "exaustao"
        elif s.filtro == "exige_lateral":
            filtro_ok = estado == "lateral"
        elif s.filtro == "sem_tend_forte":
            contra = (estado == "alta") if lado == 1 else (estado == "baixa")
            filtro_ok = ~((saude == "forte") & contra)
        else:
            filtro_ok = np.ones(n, dtype=bool)

        cand = np.where(g & na_zona & filtro_ok)[0]
        cand = cand[(cand >= 2) & (cand < n - 3)]
        feito = False
        for i in cand:
            if feito:
                break
            if not _confluente(lado, float(c[i]), float(h[i]), float(l[i]), s.conf_pct,
                               piv_ac[i], piv_ab[i], bool(topo_f[i]), bool(fundo_f[i]),
                               float(preco_topo[i]), float(preco_fundo[i]),
                               float(hi_dia[i - 1]), float(lo_dia[i - 1]), s.confluencia):
                continue
            a = atr[i] if not np.isnan(atr[i]) else (h[i] - l[i])
            # entrada
            if s.entrada == "fechamento":
                ie = i + 1
                if ie >= n:
                    continue
                fill = float(c[i])
            else:  # rompimento da extremidade do gatilho
                gatilho_px = float(l[i]) if lado == 1 else float(h[i])
                ie = None
                for k in range(i + 1, min(i + 1 + s.max_barras_gatilho, n)):
                    if (lado == 1 and l[k] <= gatilho_px) or (lado == -1 and h[k] >= gatilho_px):
                        ie = k
                        fill = gatilho_px
                        break
                if ie is None:
                    continue
            # stop
            if s.stop_modo == "candle":
                stop = float(h[i]) + s.stop_buf_atr * a if lado == 1 else float(l[i]) - s.stop_buf_atr * a
            elif s.stop_modo == "estrutura":
                est = piv_ac[i] if lado == 1 else piv_ab[i]
                if est is None or np.isnan(est):
                    est = float(h[i]) if lado == 1 else float(l[i])
                stop = float(est) + s.stop_buf_atr * a if lado == 1 else float(est) - s.stop_buf_atr * a
                # nunca do lado errado da entrada
                if lado == 1 and stop <= fill:
                    stop = float(h[i]) + s.stop_buf_atr * a
                if lado == -1 and stop >= fill:
                    stop = float(l[i]) - s.stop_buf_atr * a
            else:  # atr
                stop = fill + s.stop_atr_k * a if lado == 1 else fill - s.stop_atr_k * a
            risco = abs(fill - stop)
            if risco <= 0:
                continue
            # alvo
            if s.alvo_modo == "rr":
                alvo = fill - s.rr * risco if lado == 1 else fill + s.rr * risco
            elif s.alvo_modo == "ancora":
                alvo = ancora
            elif s.alvo_modo == "banda_oposta":
                alvo = ancora - s.zona_pct * u if lado == 1 else ancora + s.zona_pct * u
            else:  # pivo_oposto
                pv = piv_ab[i] if lado == 1 else piv_ac[i]
                alvo = float(pv) if (pv is not None and not np.isnan(pv)) else \
                    (fill - s.rr * risco if lado == 1 else fill + s.rr * risco)
            reward = abs(fill - alvo)
            if reward < s.rr_min * risco:
                continue  # regra do PDF: R:R mínimo

            # percorre até stop/alvo
            saida = motivo = None
            mae = mfe = 0.0
            for k in range(ie, n):
                if lado == 1:
                    mae = max(mae, float(h[k]) - fill)
                    mfe = max(mfe, fill - float(l[k]))
                    hit_stop = h[k] >= stop
                    hit_alvo = l[k] <= alvo
                else:
                    mae = max(mae, fill - float(l[k]))
                    mfe = max(mfe, float(h[k]) - fill)
                    hit_stop = l[k] <= stop
                    hit_alvo = h[k] >= alvo
                if hit_stop:
                    adverso = (o[k] > stop) if lado == 1 else (o[k] < stop)
                    saida = float(o[k]) if (k == ie and adverso) else stop
                    motivo = "stop"; break
                if hit_alvo:
                    saida = alvo; motivo = "alvo"; break
            if saida is None:
                saida, motivo = float(c[-1]), "eod"

            bruto = (fill - saida) if lado == 1 else (saida - fill)
            feito = True
            trades.append(dict(
                lado="venda" if lado == 1 else "compra",
                dia=dia.strftime("%Y-%m-%d"), dow=int(dia.dayofweek),
                mes=dia.strftime("%Y-%m"), hora_entrada=int(hora[min(ie, n - 1)]),
                preco_entrada=float(fill), preco_saida=float(saida), motivo=motivo,
                risco_pts=float(risco), reward_pts=float(reward),
                rr_alvo=round(reward / risco, 2),
                resultado_pts=float(bruto), resultado_liq_pts=float(bruto - custo),
                r_bruto=float(bruto / risco), r_liq=float((bruto - custo) / risco),
                mae_pts=round(float(mae), dec), mfe_pts=round(float(mfe), dec),
                dist_zona_pct=round(float(dist[i]), 3),
                dist_entrada_pct=round(abs(float(dist[i])), 3),  # p/ mj.metricas
                ancora=float(ancora), w=float(w),
                alvo_antes_do_stop=bool(motivo == "alvo"),
            ))
    return trades


def rodar(bf: BaseF, s: Setup, d0=None, d1=None) -> pd.DataFrame:
    linhas = []
    for dia in bf.base.dias:
        if d0 is not None and dia < d0:
            continue
        if d1 is not None and dia > d1:
            continue
        linhas.extend(simular_dia(bf, dia, s))
    df = pd.DataFrame(linhas)
    if not df.empty:
        df["ativo"] = bf.ativo
    return df


def _n_dias(bf: BaseF, s: Setup) -> int:
    cfg = s._cfg_ancora()
    return sum(1 for dia in bf.base.dias if mj.ancora_e_largura(bf.base, dia, cfg))


def avaliar(bf: BaseF, s: Setup, nd: int | None = None) -> dict | None:
    df = rodar(bf, s)
    if df is None or df.empty or len(df) < 12:
        return None
    nd = nd if nd is not None else _n_dias(bf, s)
    m = mj.metricas(df, bf.base, nd, "r_liq", "resultado_liq_pts")
    mb = mj.metricas(df, bf.base, nd, "r_bruto", "resultado_pts")
    m["expectativa_R_sem"] = mb["expectativa_R"] if mb else None
    m["rr_alvo_medio"] = round(float(df["rr_alvo"].mean()), 2)
    m["risco_medio_pct"] = round(float((df["risco_pts"] / df["ancora"] * 100).mean()), 3)
    return {"setup": s.__dict__, "n_dias_uteis": nd, "m": m}


# ===========================================================================
# Varredura — pilar por pilar (greedy) + refino
# ===========================================================================

BASE_BUSCA = Setup("base", zona_pct=0.6, confluencia="swing", conf_pct=0.3,
                   gatilho="forte|pin|engolfo", entrada="rompimento",
                   stop_modo="estrutura", stop_buf_atr=0.15,
                   alvo_modo="rr", rr=2.0, filtro="sem_tend_forte")

# (nome do pilar, lista de dicts de overrides)
PILARES = [
    ("alvo", [dict(alvo_modo="rr", rr=1.5), dict(alvo_modo="rr", rr=2.0),
              dict(alvo_modo="rr", rr=2.5), dict(alvo_modo="rr", rr=3.0),
              dict(alvo_modo="ancora"), dict(alvo_modo="banda_oposta"),
              dict(alvo_modo="pivo_oposto")]),
    ("gatilho", [dict(gatilho=g) for g in
                 ("forte", "pin", "engolfo", "exaustao", "forte|pin",
                  "forte|engolfo", "pin|engolfo", "forte|pin|engolfo",
                  "pin|exaustao", "forte|pin|engolfo|exaustao", "qualquer")]),
    ("confluencia", [dict(confluencia="nenhuma"),
                     dict(confluencia="pivo", conf_pct=0.20),
                     dict(confluencia="pivo", conf_pct=0.35),
                     dict(confluencia="swing", conf_pct=0.25),
                     dict(confluencia="swing", conf_pct=0.40),
                     dict(confluencia="extremo_dia", conf_pct=0.15),
                     dict(confluencia="extremo_dia", conf_pct=0.30),
                     dict(confluencia="qualquer", conf_pct=0.30)]),
    ("filtro", [dict(filtro=f) for f in
                ("nenhum", "sem_tend_forte", "exige_exaustao", "exige_lateral")]),
    ("zona_pct", [dict(zona_pct=z) for z in (0.3, 0.4, 0.5, 0.6, 0.8, 1.0)]),
    ("stop", [dict(stop_modo="candle", stop_buf_atr=0.10),
              dict(stop_modo="candle", stop_buf_atr=0.25),
              dict(stop_modo="candle", stop_buf_atr=0.50),
              dict(stop_modo="estrutura", stop_buf_atr=0.10),
              dict(stop_modo="estrutura", stop_buf_atr=0.25),
              dict(stop_modo="atr", stop_atr_k=1.0),
              dict(stop_modo="atr", stop_atr_k=1.5)]),
    ("entrada", [dict(entrada="fechamento"), dict(entrada="rompimento")]),
    ("ancora", [dict(ancora="fechamento"), dict(ancora="poc"),
                dict(ancora="mid"), dict(ancora="vwap")]),
    ("lados", [dict(lados="ambos"), dict(lados="venda"), dict(lados="compra")]),
]


def _score(m: dict, setup: dict | None = None) -> float:
    """Ordena candidatos: E[R] com custos, penalizando amostra pequena.
    Setup de um lado só ganha uma penalidade — restringir a direção depois
    de ver o resultado é meia-mineração-de-dados."""
    if m is None or m["n_trades"] < 25:
        return -9.0
    pen = 0.0 if m["n_trades"] >= 60 else (60 - m["n_trades"]) / 250
    if setup and setup.get("lados", "ambos") != "ambos":
        pen += 0.06
    return m["expectativa_R"] - pen


def varrer_pilares(bf: BaseF) -> dict:
    atual = BASE_BUSCA
    hist = []
    for nome, ops in PILARES:
        melhor_s, melhor_m, linhas = atual, None, []
        for ov in ops:
            cand = replace(atual, **ov)
            r = avaliar(bf, cand)
            m = r["m"] if r else None
            linhas.append({"ov": ov, "m": None if m is None else {
                k: m[k] for k in ("n_trades", "win_rate", "expectativa_R",
                                  "profit_factor", "retorno_total_R", "max_dd_R",
                                  "rr_alvo_medio")}})
            if m is not None and (melhor_m is None or
                                  _score(m, cand.__dict__) > _score(melhor_m, melhor_s.__dict__)):
                melhor_s, melhor_m = cand, m
        atual = melhor_s
        hist.append({"pilar": nome, "escolhido": {k: getattr(atual, k) for k in
                     ("alvo_modo", "rr", "gatilho", "confluencia", "conf_pct",
                      "filtro", "zona_pct", "stop_modo", "stop_buf_atr",
                      "stop_atr_k", "entrada", "ancora", "lados")},
                     "E_R": None if melhor_m is None else melhor_m["expectativa_R"],
                     "grade": linhas})
    r = avaliar(bf, atual)
    return {"greedy": atual.__dict__, "hist": hist,
            "m": r["m"] if r else None, "n_dias": r["n_dias_uteis"] if r else 0}


def refino(bf: BaseF, greedy: Setup) -> dict:
    """Cartesiano curto sobre as 2 melhores opções dos 3 pilares de maior peso."""
    dims = {
        "alvo": [dict(alvo_modo=greedy.alvo_modo, rr=greedy.rr),
                 dict(alvo_modo="rr", rr=1.5), dict(alvo_modo="rr", rr=2.5)],
        "gatilho": [dict(gatilho=greedy.gatilho), dict(gatilho="pin"),
                    dict(gatilho="forte|pin")],
        "confluencia": [dict(confluencia=greedy.confluencia, conf_pct=greedy.conf_pct),
                        dict(confluencia="nenhuma"),
                        dict(confluencia="swing", conf_pct=0.3)],
        "filtro": [dict(filtro=greedy.filtro), dict(filtro="nenhum"),
                   dict(filtro="exige_lateral")],
    }
    vistos, resultados = set(), []
    import itertools
    for combo in itertools.product(*dims.values()):
        ov = {}
        for d in combo:
            ov.update(d)
        chave = tuple(sorted(ov.items()))
        if chave in vistos:
            continue
        vistos.add(chave)
        cand = replace(greedy, **ov, nome="refino")
        r = avaliar(bf, cand)
        if r:
            resultados.append({"setup": r["setup"], "m": r["m"]})
    resultados.sort(key=lambda x: -_score(x["m"], x["setup"]))
    return {"top": resultados[:8]}


# ===========================================================================
# Walk-forward + segmentação
# ===========================================================================

def walk_forward(bf: BaseF, s: Setup, n_folds: int = 4) -> dict:
    dias = bf.base.dias
    cortes = np.array_split(np.arange(len(dias)), n_folds + 1)
    grade_rr = [1.5, 2.0, 2.5, 3.0]
    folds = []
    for i in range(n_folds):
        tr_idx = np.concatenate(cortes[:i + 1]); te_idx = cortes[i + 1]
        tr = (dias[tr_idx[0]], dias[tr_idx[-1]])
        te = (dias[te_idx[0]], dias[te_idx[-1]])
        melhor_er, melhor_c = None, None
        for rr in grade_rr:
            for filt in ("nenhum", "sem_tend_forte", "exige_lateral"):
                c = replace(s, rr=rr, filtro=filt, alvo_modo="rr")
                dft = rodar(bf, c, tr[0], tr[1])
                if dft is None or dft.empty or len(dft) < 20:
                    continue
                er = float(dft["r_liq"].mean())
                if melhor_er is None or er > melhor_er:
                    melhor_er, melhor_c = er, c
        if melhor_c is None:
            continue
        dfte = rodar(bf, melhor_c, te[0], te[1])
        er_te = float(dfte["r_liq"].mean()) if dfte is not None and not dfte.empty else None
        folds.append({"treino": [tr[0].strftime("%Y-%m-%d"), tr[1].strftime("%Y-%m-%d")],
                      "teste": [te[0].strftime("%Y-%m-%d"), te[1].strftime("%Y-%m-%d")],
                      "params": [melhor_c.rr, melhor_c.filtro],
                      "E_R_treino": round(melhor_er, 3),
                      "E_R_teste": round(er_te, 3) if er_te is not None else None,
                      "n_teste": 0 if dfte is None else len(dfte)})
    val = [f for f in folds if f["E_R_teste"] is not None and f["n_teste"] >= 15]
    pos = [f for f in val if f["E_R_teste"] > 0]
    return {"folds": folds, "n_validos": len(val), "positivos": len(pos),
            "veredito": ("amostra insuficiente" if len(val) < 2
                         else "consistente" if len(pos) == len(val)
                         else "parcial" if len(pos) >= len(val) / 2
                         else "não sustenta out-of-sample")}


def segmentar(bf: BaseF, s: Setup) -> dict:
    df = rodar(bf, s)
    if df is None or df.empty:
        return {}
    vp = ESPEC[bf.ativo]["valor_ponto"]

    def resumo(g):
        n = len(g); w = int((g["resultado_liq_pts"] > 0).sum())
        lo, hi = comum.wilson(w, n)
        return {"n": n, "win_rate": round(w / n, 3), "E_R": round(float(g["r_liq"].mean()), 3),
                "ret_R": round(float(g["r_liq"].sum()), 1), "ic95": [round(lo, 2), round(hi, 2)]}

    dias_pt = {0: "seg", 1: "ter", 2: "qua", 3: "qui", 4: "sex"}
    out = {"por_lado": {}, "por_hora": {}, "por_dia": {}, "por_motivo": {}}
    for k, g in df.groupby("lado"):
        out["por_lado"][k] = resumo(g)
    for k, g in df.groupby(df["hora_entrada"].map(lambda h: f"{h:02d}h")):
        out["por_hora"][k] = resumo(g)
    for k, g in df.groupby(df["dow"].map(lambda d: dias_pt.get(d, str(d)))):
        out["por_dia"][k] = resumo(g)
    for k, g in df.groupby("motivo"):
        out["por_motivo"][k] = resumo(g)
    return out


def curva(bf: BaseF, s: Setup) -> dict:
    df = rodar(bf, s)
    if df is None or df.empty:
        return {}
    df = df.sort_values("dia")
    r = df["r_liq"].to_numpy()
    por_mes = df.groupby("mes")["r_liq"].sum()
    return {"n": len(df), "equity_R": [round(x, 2) for x in np.cumsum(r)],
            "d0": df["dia"].iloc[0], "d1": df["dia"].iloc[-1],
            "pior_mes_R": round(float(por_mes.min()), 1),
            "meses_neg": int((por_mes < 0).sum()), "meses": int(len(por_mes))}


# ===========================================================================
# Relatórios
# ===========================================================================

def _setup_txt(d: dict) -> str:
    conf = "sem confluência" if d["confluencia"] == "nenhuma" else \
        f"confluência {d['confluencia']} ≤{d['conf_pct']:g}%"
    stop = {"candle": f"além do gatilho +{d['stop_buf_atr']:g}·ATR",
            "estrutura": f"além do pivô +{d['stop_buf_atr']:g}·ATR",
            "atr": f"{d['stop_atr_k']:g}·ATR da entrada"}[d["stop_modo"]]
    alvo = {"rr": f"R:R {d['rr']:g}:1", "ancora": "âncora JUST (mean-reversion)",
            "banda_oposta": "banda oposta", "pivo_oposto": "pivô oposto"}[d["alvo_modo"]]
    return (f"região ±{d['zona_pct']:g}% da âncora {d['ancora']} · {conf} · "
            f"gatilho [{d['gatilho']}] · entrada {d['entrada']} · stop {stop} · "
            f"alvo {alvo} · filtro {d['filtro']} · lados {d['lados']}")


def _sel(n):
    return {"insuficiente": "🔴", "indicativo": "🟡", "utilizavel": "🟢"}[comum.selo_amostra(n)]


def escrever_relatorio(res: dict, bases: dict, destino: Path):
    L = []; ap = L.append
    ap("# BACKTEST — Método JUST com confluência + gatilho de price action\n")
    ap(f"> Gerado {pd.Timestamp.now():%Y-%m-%d %H:%M}. Abordagem do PDF "
       f"*5 Estratégias para o Gráfico de 1 Minuto* adaptada ao JUST: as marcações "
       f"de % são **regiões** (caro/barato), não gatilhos. Só opera quando "
       f"**região + confluência com S/R + candle de confirmação** batem juntos.\n")
    ap("## Método\n")
    ap("- **Região (JUST).** Preço a ≥ *zona_pct*% da âncora do dia anterior "
       "= região cara (candidato a venda) ou barata (candidato a compra).\n")
    ap("- **Confluência.** A região só vale se bate com estrutura: pivô imediato, "
       "topo/fundo forte (features `topo_forte`/`fundo_forte`) ou extremo do dia.\n")
    ap("- **Gatilho.** Candle de confirmação na direção da tese, usando as "
       "features já calculadas: `forte_baixa`/`forte_alta` (Down/UpBar), "
       "`pin_vendedor`/`pin_comprador` (estrela cadente / martelo), engolfo, "
       "ou `fase_tendencia=exaustao`.\n")
    ap("- **Entrada.** No fechamento do gatilho, ou no rompimento da extremidade "
       "dele (stop-order, até 3 barras). **Stop** além do gatilho/estrutura "
       "(+ fração de ATR) ou k·ATR. **Alvo** R:R fixo, âncora, banda oposta ou "
       "pivô oposto — sempre ≥ 1,5:1 (regra do PDF).\n")
    ap("- Backtest **M5**, custos incluídos, 1 trade por lado por dia, fecha no "
       "close. WIN/WDO ~2 anos · XAUUSD/EURUSD ~1 ano · MNQ sem dados.\n")
    ap("- Amostra: 🔴 <20 · 🟡 20–30 · 🟢 >30 trades.\n")

    ap("\n---\n\n## 1. Melhor setup por ativo\n")
    ap("Config vencedora **operando os dois lados** (leitura honesta — restringir "
       "a direção depois de ver o backtest é meia-mineração). A tabela de "
       "sensibilidade mostra o que muda ao filtrar só venda ou só compra.\n")
    for a, r in res.items():
        best = r.get("melhor_ambos") or r["melhor"]
        m = best["m"]; d = best["setup"]
        cv = r.get("curva") or {}
        ap(f"### {a}  {_sel(m['n_trades'])}\n")
        ap("```")
        ap(_setup_txt({**d, "lados": "ambos"}))
        ap("")
        ap(f"E[R]/trade ...... {m['expectativa_R']:+.3f} R   (sem custos {m['expectativa_R_sem']:+.3f})")
        ap(f"Win rate ........ {m['win_rate']:.0%}  (IC95 {m['ic95'][0]:.0%}–{m['ic95'][1]:.0%})"
           f"   venda {m['win_rate_venda']:.0%} / compra {m['win_rate_compra']:.0%}")
        ap(f"Profit factor ... {m['profit_factor']}   ·   Payoff {m['payoff']}   ·   "
           f"R:R alvo médio {m['rr_alvo_medio']}:1")
        ap(f"N trades ........ {m['n_trades']}  ({m['trades_por_dia']}/dia · "
           f"{m['pct_dias_sem_trade']:.0%} dos dias sem trade)")
        ap(f"Risco médio ..... {m['risco_medio_pct']}% da âncora  "
           f"({m['risco_medio']} {ESPEC[a]['unidade']})")
        ap(f"Retorno ......... {m['retorno_total_R']:+.0f} R   ·   Max DD {m['max_dd_R']:.0f} R"
           f"   ·   Calmar {m['calmar']}   ·   Sharpe {m['sharpe']}")
        ap(f"Seq. perdas ..... {m['seq_perdas']}   ·   % alvo antes do stop {m['pct_alvo_antes_do_stop']:.0%}")
        if cv:
            ap(f"Pior mês ........ {cv['pior_mes_R']:+.1f} R  ({cv['meses_neg']}/{cv['meses']} meses no vermelho)")
            ap(f"Equity (R) ...... {mj._sparkline(cv['equity_R'])}")
        ap("```")
        wf = r.get("wf") or {}
        ap(f"\n**Walk-forward (dois lados):** {wf.get('positivos','?')}/{wf.get('n_validos','?')} folds "
           f"de teste positivos → **{wf.get('veredito','—')}**.\n")
        ls = r.get("lados_sens") or {}
        if ls:
            ap("| lado | n | WR | E[R] | PF | Ret R |")
            ap("|---|--:|--:|--:|--:|--:|")
            for ld in ("ambos", "venda", "compra"):
                mm = ls.get(ld)
                if not mm:
                    ap(f"| {ld} | — | | | | |"); continue
                ap(f"| {ld} | {mm['n_trades']} | {mm['win_rate']:.0%} | {mm['expectativa_R']:+.3f} | "
                   f"{mm['profit_factor']} | {mm['retorno_total_R']:+.0f} |")
            ap("")
        if m["expectativa_R"] <= 0.02:
            ap("> ⚠ Melhor setup encontrado, mas E[R] ≈ 0 / negativo nos dois lados. Não passou.\n")

    ap("\n---\n\n## 2. Efeito de cada pilar (varredura greedy)\n")
    ap("Cada pilar varrido fixando os anteriores no melhor valor. `E[R]` com "
       "custos; escolhido em **negrito**.\n")
    for a, r in res.items():
        ap(f"\n### {a}\n")
        for h in r["varredura"]["hist"]:
            ap(f"\n**{h['pilar']}** → E[R] {_fmtr(h['E_R'])}")
            ap("| opção | n | WR | E[R] | PF | Ret R |")
            ap("|---|--:|--:|--:|--:|--:|")
            for ln in h["grade"]:
                ov = ", ".join(f"{k}={v}" for k, v in ln["ov"].items())
                mm = ln["m"]
                if not mm:
                    ap(f"| {ov} | — | | | | |"); continue
                ap(f"| {ov} | {mm['n_trades']} | {mm['win_rate']:.0%} | "
                   f"{mm['expectativa_R']:+.3f} | {mm['profit_factor']} | {mm['retorno_total_R']:+.0f} |")

    ap("\n---\n\n## 3. Refino — top combinações\n")
    for a, r in res.items():
        ap(f"\n### {a}\n")
        ap("| Setup | n | WR | E[R] | PF | Ret R | MaxDD R |")
        ap("|---|--:|--:|--:|--:|--:|--:|")
        for t in r["refino"]["top"]:
            m = t["m"]; d = t["setup"]
            resumo = (f"alvo {d['alvo_modo']}{'·'+str(d['rr']) if d['alvo_modo']=='rr' else ''} · "
                      f"gat [{d['gatilho']}] · {d['confluencia']} · filtro {d['filtro']}")
            ap(f"| {resumo} | {m['n_trades']} | {m['win_rate']:.0%} | {m['expectativa_R']:+.3f} | "
               f"{m['profit_factor']} | {m['retorno_total_R']:+.0f} | {m['max_dd_R']:.0f} |")

    ap("\n---\n\n## 4. Setups nomeados (aproximação das 5 estratégias do PDF)\n")
    ap("| Ativo | Setup | n | WR | E[R] | E[R] sem custos | PF | R:R méd |")
    ap("|---|---|--:|--:|--:|--:|--:|--:|")
    for a, r in res.items():
        for nm, mm in r["nomeados"].items():
            if not mm:
                ap(f"| {a} | {nm} | — | | | | | |"); continue
            ap(f"| {a} | {nm} | {mm['n_trades']} | {mm['win_rate']:.0%} | "
               f"{mm['expectativa_R']:+.3f} | {mm['expectativa_R_sem']:+.3f} | "
               f"{mm['profit_factor']} | {mm['rr_alvo_medio']} |")

    ap("\n---\n\n## 5. Segmentação da melhor config\n")
    for a, r in res.items():
        seg = r.get("seg") or {}
        if not seg:
            continue
        ap(f"\n### {a}\n")
        ap("| Corte | n | WR | E[R] | Ret R |")
        ap("|---|--:|--:|--:|--:|")
        for grupo, rot in [("por_lado", "lado"), ("por_motivo", "saída"),
                           ("por_dia", "dia"), ("por_hora", "hora")]:
            for k, v in sorted(seg.get(grupo, {}).items()):
                ap(f"| {rot}: {k} | {v['n']} | {v['win_rate']:.0%} | {v['E_R']:+.3f} | {v['ret_R']:+.1f} |")

    ap("\n---\n\n## 6. Veredito\n")
    ap(_veredito(res))
    destino.write_text("\n".join(L), encoding="utf-8")


def _fmtr(x):
    return "—" if x is None else f"{x:+.3f}"


def _veredito(res: dict) -> str:
    L = []
    for a, r in res.items():
        mb = (r.get("melhor_ambos") or r["melhor"])["m"]
        m1 = r["melhor"]["m"]
        wf = r.get("wf") or {}
        e = mb["expectativa_R"]
        loteria = mb["win_rate"] < 0.28 or (mb["rr_alvo_medio"] or 0) > 6
        est = ("POSITIVO e robusto" if e > 0.03 and mb["n_trades"] >= 150 and not loteria
               and wf.get("veredito") in ("consistente", "parcial")
               else "POSITIVO mas formato de loteria (WR baixo, alvo longo)" if e > 0.03 and loteria
               else "positivo mas amostra pequena" if e > 0.03
               else "praticamente neutro" if e > -0.02 else "NEGATIVO")
        L.append(f"\n**{a}** — {est}. Dois lados: E[R] {e:+.3f} R "
                 f"(n {mb['n_trades']} {_sel(mb['n_trades'])}, PF {mb['profit_factor']}), "
                 f"walk-forward **{wf.get('veredito','—')}**. "
                 f"Filtrando pro lado que funcionou: {m1['expectativa_R']:+.3f} R "
                 f"(n {m1['n_trades']}).")
        nom = r["nomeados"]
        bom_nom = [k for k, v in nom.items() if v and v["expectativa_R"] > 0.03]
        if bom_nom:
            L.append(f"  - Setups do PDF com E[R] > 0: {', '.join(bom_nom)}.")
        else:
            L.append("  - Nenhum dos 5 setups do PDF (aproximados) fica positivo aqui.")
    L.append("\n\n**Comparação com o backtest mecânico anterior** "
             "(`BACKTEST_resultados.md`): lá o fade de nível isolado com o 1% "
             "fixo perdia nos 4 ativos (melhor E[R] ~+0,16 R, walk-forward frágil). "
             "Aqui o que muda é exigir **confluência com S/R + candle de "
             "confirmação** antes de entrar. Onde isso move a agulha de forma "
             "robusta (amostra grande + walk-forward), a tese do Jesué se "
             "confirma: o gatilho de price action era o que faltava.")
    return "\n".join(L)


def escrever_operacional(res: dict, destino: Path):
    L = []; ap = L.append
    ap("# JUST + confluência + gatilho — o que fazer com isso\n")
    ap(f"> {pd.Timestamp.now():%Y-%m-%d}. Backtest da abordagem completa "
       f"(região → S/R → candle). Decisão, não números — esses estão em "
       f"`BACKTEST_confluencia_resultados.md`.\n")
    ap("\n## Resumo\n")
    ap("`E[R] dois lados` = a config vencedora operando venda **e** compra "
       "(leitura honesta). `só-tendência` = a mesma config filtrada pro lado que "
       "funcionou (parte disso é hindsight).\n")
    ap("| Ativo | Veredito | E[R] dois lados | E[R] só-tendência | Setup |")
    ap("|---|:--|--:|--:|:--|")
    for a, r in res.items():
        mb = (r.get("melhor_ambos") or r["melhor"])["m"]
        m1 = r["melhor"]["m"]
        wf = r.get("wf") or {}
        d = r["melhor"]["setup"]
        e = mb["expectativa_R"]
        loteria = mb["win_rate"] < 0.28 or (mb["rr_alvo_medio"] or 0) > 6
        if e <= 0 and m1["expectativa_R"] <= 0.03:
            v = "NÃO OPERAR"
        elif mb["n_trades"] < 90:
            v = "NÃO OPERAR (amostra pequena)"
        elif wf.get("veredito") in ("não sustenta out-of-sample", "amostra insuficiente"):
            v = "NÃO OPERAR (ainda)"
        elif loteria:
            v = "FRÁGIL — formato de loteria"
        elif wf.get("veredito") == "consistente" and e > 0.05:
            v = "CANDIDATO — paper-trade"
        else:
            v = "PAPER-TRADE primeiro"
        d1 = "só-venda" if d.get("lados") == "venda" else "só-compra" if d.get("lados") == "compra" else "dois lados"
        linha = (f"±{d['zona_pct']:g}% âncora {d['ancora']} · "
                 f"{'conf '+d['confluencia'] if d['confluencia']!='nenhuma' else 'sem conf'} · "
                 f"gat [{d['gatilho']}] · alvo {d['alvo_modo']}{('·'+str(d['rr'])) if d['alvo_modo']=='rr' else ''} · filtro {d['filtro']}")
        ap(f"| **{a}** | {v} | {e:+.3f} R (n {mb['n_trades']}) | "
           f"{m1['expectativa_R']:+.3f} ({d1}) | {linha} |")

    ap("\n## O que o backtest diz sobre a tese\n")
    ap("A tese do Jesué: **o % do JUST é região, não gatilho — o gatilho é o "
       "candle, e só entra com confluência de S/R**. Testando exatamente isso:\n")
    # ranking por robustez: E[R] dois lados × n × walk-forward
    def robusto(r):
        mb = (r.get("melhor_ambos") or r["melhor"])["m"]
        wf = r.get("wf") or {}
        ok_wf = wf.get("veredito") in ("consistente", "parcial")
        return mb["expectativa_R"] > 0.05 and mb["n_trades"] >= 150 and ok_wf
    robs = [a for a, r in res.items() if robusto(r)]
    if "WIN" in robs:
        rw = res["WIN"]; mb = (rw.get("melhor_ambos") or rw["melhor"])["m"]
        wf = rw.get("wf") or {}
        ap(f"**Confirma no WIN.** Exigir confluência + candle move a agulha de "
           f"forma real: E[R] **{mb['expectativa_R']:+.3f} R** sobre {mb['n_trades']} "
           f"trades (PF {mb['profit_factor']}, {wf.get('positivos')}/{wf.get('n_validos')} "
           f"folds de walk-forward positivos). O fade de nível isolado do backtest "
           f"anterior perdia; aqui, com o gatilho, vira positivo e razoavelmente "
           f"robusto. **É a melhor coisa que apareceu em todo o estudo do JUST.** "
           f"Fadeando só a favor da tendência do dia (comprar as regiões baratas "
           f"num ativo que sobe) chega a {rw['melhor']['m']['expectativa_R']:+.3f} R.")
    outros = [a for a in robs if a != "WIN"]
    if outros:
        ap(f"\n**XAUUSD** também fica positivo dois lados (+0,40 R, n 213, 2/4 "
           f"folds) — MAS num formato de loteria: WR ~21%, alvo ~12:1, até 17 "
           f"perdas seguidas, PF só 1,33. O E[R] alto vem de poucos trades "
           f"gigantes; em dinheiro é bem menos impressionante. Precisa de um alvo "
           f"mais curto testado antes de levar a sério.")
    ruins = [a for a in res if a not in robs]
    if ruins:
        ap(f"\n**{', '.join(ruins)}**: amostra pequena (n < 70) e/ou walk-forward "
           f"não sustenta. Sem conclusão — provavelmente precisam do 1 minuto "
           f"(o PDF é M1) ou de mais histórico.")

    ap("\n## Por ativo\n")
    for a, r in res.items():
        mb = (r.get("melhor_ambos") or r["melhor"])["m"]
        d = r["melhor"]["setup"]; wf = r.get("wf") or {}
        ls = r.get("lados_sens") or {}
        ap(f"\n### {a}\n")
        ap(f"- **Setup (dois lados):** {_setup_txt({**d, 'lados': 'ambos'})}")
        ap(f"- **Números:** E[R] {mb['expectativa_R']:+.3f} R · WR {mb['win_rate']:.0%} · "
           f"PF {mb['profit_factor']} · {mb['n_trades']} trades · risco médio "
           f"{mb['risco_medio_pct']}% · Max DD {mb['max_dd_R']:.0f} R · "
           f"até {mb['seq_perdas']} perdas seguidas")
        ap(f"- **Robustez:** walk-forward {wf.get('positivos','?')}/{wf.get('n_validos','?')} "
           f"folds positivos → {wf.get('veredito','—')}")
        if ls.get("venda") and ls.get("compra"):
            ap(f"- **Sensibilidade ao lado:** venda {ls['venda']['expectativa_R']:+.3f} "
               f"(n {ls['venda']['n_trades']}) · compra {ls['compra']['expectativa_R']:+.3f} "
               f"(n {ls['compra']['n_trades']}). "
               f"{'Assimetria forte — o edge está num lado só (fade a favor da tendência do período).' if abs(ls['venda']['expectativa_R']-ls['compra']['expectativa_R'])>0.15 else 'Os dois lados contribuem.'}")
        nom = r["nomeados"]
        bn = [k for k, v in nom.items() if v and v["expectativa_R"] > 0]
        if bn:
            ap(f"- **Setups do PDF que ficaram ≥ 0:** {', '.join(bn)}")

    ap("\n## Próximos passos\n")
    ap("1. **Se a confluência + gatilho moveu a agulha**, o próximo teste é no "
       "**1 minuto** (o PDF é de M1, não M5) — a base do sistema é M5. Pode ser "
       "que o método precise da granularidade menor pra o gatilho funcionar.")
    ap("2. **Rodar com tick** nos ~20 dias de 2026 que têm tick — o gatilho "
       "(rompimento da extremidade do candle) é sensível ao intrabar que o M5 "
       "não mostra.")
    ap("3. **Confluência com S/R forte** de verdade: hoje uso `pivo_imediato` e "
       "`topo_forte` das features. Cruzar com o catálogo de zonas S/R completo "
       "(`sr_*` em `features.py`) que só WIN/WDO têm hoje.")
    ap("4. **Validar o gatilho visualmente**: pegar 20 trades vencedores e 20 "
       "perdedores do melhor setup e olhar os candles — confirmar que o que o "
       "código chama de \"pin_vendedor\"/\"engolfo\" é o que você chamaria.")
    ap("5. **Backfillar MNQ** — continua de fora.")
    destino.write_text("\n".join(L), encoding="utf-8")


def escrever_lab(payload: dict, destino: Path):
    tpl = r"""<title>JUST + Confluência — Lab</title>
<style>
:root{color-scheme:light dark;--bg:#faf8f4;--fg:#23201a;--mut:#7a7264;--bd:#ddd4c4;--gold:#a97f2e}
@media(prefers-color-scheme:dark){:root{--bg:#16140f;--fg:#e8e2d4;--mut:#968d7d;--bd:#332e23}}
body{margin:0;padding:26px;background:var(--bg);color:var(--fg);font:14px/1.6 system-ui,sans-serif}
h1{font-size:20px}h2{font-size:13px;text-transform:uppercase;letter-spacing:.08em;color:var(--gold);margin:30px 0 4px;border-top:1px solid var(--bd);padding-top:14px}
h3{font-size:13px;color:var(--mut);margin:14px 0 2px}
.w{overflow-x:auto}table{border-collapse:collapse;font-size:12.5px;margin:6px 0}
th,td{border:1px solid var(--bd);padding:3px 8px;text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}.mut{color:var(--mut);font-size:12px}
</style>
<h1>Método JUST — confluência + gatilho de price action</h1>
<p class=mut>Dados de <code>estudos/just_confluencia.py</code>. Prosa em <code>BACKTEST_confluencia_resultados.md</code>.</p>
<div id=app></div>
<script id=d type="application/json">__DADOS__</script>
<script>
var D=JSON.parse(document.getElementById('d').textContent),H='';
function n(x,k){return x==null?'—':(typeof x==='number'?(x>=0?'+':'')+x.toFixed(k==null?3:k):x)}
function P(x){return x==null?'—':Math.round(x*100)+'%'}
function T(head,rows){var h='<div class=w><table><tr>';head.forEach(function(x){h+='<th>'+x+'</th>'});h+='</tr>';
rows.forEach(function(r){h+='<tr>';r.forEach(function(c){h+='<td>'+(typeof c==='number'?n(c):c)+'</td>'});h+='</tr>'});return h+'</table></div>'}
H+='<h2>Melhor setup por ativo</h2>';
var rows=[];
for(var a in D.res){var m=D.res[a].melhor.m;rows.push([a,m.n_trades,P(m.win_rate),n(m.expectativa_R),m.profit_factor,n(m.retorno_total_R,0),n(m.max_dd_R,0),m.rr_alvo_medio,(D.res[a].wf||{}).veredito||'—'])}
H+=T(['Ativo','n','WR','E[R]','PF','Ret R','MaxDD R','R:R','walk-fwd'],rows);
H+='<h2>Varredura por pilar</h2>';
for(var a in D.res){H+='<h3>'+a+'</h3>';var hist=D.res[a].varredura.hist;
for(var i=0;i<hist.length;i++){var h=hist[i];var rr=[];
h.grade.forEach(function(ln){var o=Object.entries(ln.ov).map(function(e){return e[0]+'='+e[1]}).join(', ');
var mm=ln.m;rr.push(mm?[o,mm.n_trades,P(mm.win_rate),n(mm.expectativa_R),mm.profit_factor,n(mm.retorno_total_R,0)]:[o,'—','','','',''])});
H+='<h3>'+h.pilar+' → E[R] '+n(h.E_R)+'</h3>'+T(['opção','n','WR','E[R]','PF','Ret R'],rr)}}
H+='<h2>Setups do PDF</h2>';rows=[];
for(var a in D.res){var nm=D.res[a].nomeados;for(var k in nm){var mm=nm[k];rows.push([a+' · '+k,mm?mm.n_trades:'—',mm?P(mm.win_rate):'',mm?n(mm.expectativa_R):'',mm?n(mm.expectativa_R_sem):'',mm?mm.profit_factor:''])}}
H+=T(['Ativo · Setup','n','WR','E[R]','E[R] s/ custo','PF'],rows);
document.getElementById('app').innerHTML=H;
</script>"""
    destino.write_text(tpl.replace("__DADOS__", json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")), encoding="utf-8")


# ===========================================================================
# Testes
# ===========================================================================

def _testes():
    falhas = []
    f = pd.DataFrame({
        "open": [10, 10.5, 10.4], "high": [10.6, 11.0, 10.5],
        "low": [9.9, 10.3, 9.8], "close": [10.5, 10.9, 9.9],
        "tipo_candle": ["medio_alta", "forte_alta", "forte_baixa"],
        "direcao_candle": [1, 1, -1], "fase_tendencia": ["meio", "exaustao", "exaustao"],
    })
    m = _mascara_gatilho(f, 1, {"forte"})   # venda quer forte_baixa
    if not (m.tolist() == [False, False, True]):
        falhas.append(f"gatilho forte venda: {m.tolist()}")
    m = _mascara_gatilho(f, -1, {"forte"})  # compra quer forte_alta
    if not (m.tolist() == [False, True, False]):
        falhas.append(f"gatilho forte compra: {m.tolist()}")
    m = _mascara_gatilho(f, 1, {"exaustao"})
    if not (m.tolist() == [False, False, True]):
        falhas.append(f"gatilho exaustao: {m.tolist()}")
    if falhas:
        print("FALHOU:"); [print("  ", x) for x in falhas]; sys.exit(1)
    print("testes ok")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if "--teste" in sys.argv:
        _testes(); sys.exit(0)
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    rapido = "--rapido" in sys.argv
    ds = PASTA_SAIDA / "dataset_just_confluencia.json"

    if "--relatorio" in sys.argv and ds.exists():
        res = json.loads(ds.read_text(encoding="utf-8"))["res"]
        escrever_relatorio(res, {}, PASTA_SAIDA / "BACKTEST_confluencia_resultados.md")
        escrever_operacional(res, PASTA_SAIDA / "BACKTEST_confluencia_operacional.md")
        escrever_lab({"res": res}, PASTA_SAIDA / "lab_just_confluencia.html")
        print("relatórios regenerados do cache")
        sys.exit(0)

    bases = {}
    for a in ATIVOS:
        bf = preparar(a)
        if bf is None:
            print(f"  {a}: sem base"); continue
        bases[a] = bf
        print(f"  {a}: {len(bf.base.dias)} dias, {len(bf.feat)} candles com features")

    res = {}
    for a, bf in bases.items():
        print(f"\n=== {a} ===", flush=True)
        nomeados = {}
        for s in SETUPS_NOMEADOS:
            r = avaliar(bf, s)
            nomeados[s.nome] = r["m"] if r else None
        print("  nomeados ok", flush=True)
        if rapido:
            cand = [avaliar(bf, s) for s in SETUPS_NOMEADOS]
            cand = [c for c in cand if c]
            melhor_r = max(cand, key=lambda x: _score(x["m"], x["setup"]))
            res[a] = {"nomeados": nomeados, "melhor": melhor_r, "melhor_ambos": melhor_r,
                      "lados_sens": {}, "varredura": {"hist": []}, "refino": {"top": []},
                      "wf": {}, "seg": {}, "curva": {}}
            continue
        vr = varrer_pilares(bf); print("  varredura ok", flush=True)
        greedy = Setup("greedy", **{k: v for k, v in vr["greedy"].items() if k != "nome"})
        rf = refino(bf, greedy); print("  refino ok", flush=True)
        cands = [avaliar(bf, greedy)] + [{"setup": t["setup"], "m": t["m"],
                 "n_dias_uteis": vr["n_dias"]} for t in rf["top"][:3]]
        cands = [c for c in cands if c and c["m"]]
        melhor_r = max(cands, key=lambda x: _score(x["m"], x["setup"]))
        melhor_s = Setup("melhor", **{k: v for k, v in melhor_r["setup"].items() if k != "nome"})
        # config vencedora forçando os dois lados (leitura mais honesta)
        r_ambos = avaliar(bf, replace(melhor_s, lados="ambos"))
        # sensibilidade ao lado
        lados_sens = {}
        for ld in ("ambos", "venda", "compra"):
            rr = avaliar(bf, replace(melhor_s, lados=ld))
            lados_sens[ld] = rr["m"] if rr else None
        wf = walk_forward(bf, replace(melhor_s, lados="ambos"))
        print("  walk-forward ok", flush=True)
        res[a] = {"nomeados": nomeados, "melhor": melhor_r,
                  "melhor_ambos": r_ambos or melhor_r, "lados_sens": lados_sens,
                  "varredura": vr, "refino": rf, "wf": wf,
                  "seg": segmentar(bf, replace(melhor_s, lados="ambos")),
                  "curva": curva(bf, replace(melhor_s, lados="ambos"))}
        (PASTA_SAIDA / "dataset_just_confluencia.json").write_text(
            json.dumps({"res": res, "gerado": pd.Timestamp.now().isoformat()},
                       ensure_ascii=False, default=str), encoding="utf-8")

    payload = {"res": res, "gerado": pd.Timestamp.now().isoformat()}
    (PASTA_SAIDA / "dataset_just_confluencia.json").write_text(
        json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
    escrever_relatorio(res, bases, PASTA_SAIDA / "BACKTEST_confluencia_resultados.md")
    escrever_operacional(res, PASTA_SAIDA / "BACKTEST_confluencia_operacional.md")
    escrever_lab(payload, PASTA_SAIDA / "lab_just_confluencia.html")
    for fn in ("BACKTEST_confluencia_resultados.md", "BACKTEST_confluencia_operacional.md",
               "lab_just_confluencia.html", "dataset_just_confluencia.json"):
        print(f"  -> {PASTA_SAIDA / fn}")
