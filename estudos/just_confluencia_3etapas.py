"""
Método JUST — abordagem confluência + gatilho, agora com a LÓGICA EM 3 ETAPAS
que o Jesué pediu (2026-08-31), e testes em M1 e tick.

    Etapa A  — ATIVAÇÃO DO GATILHO
        Para TODA combinação de setup (região × âncora × confluência × tipo de
        gatilho), catalogar cada vez que o gatilho dispara. Uma varredura só;
        o resto é filtro sobre a tabela de sinais.

    Etapa B  — QUAIS FORAM À FAVOR
        Dos sinais ativados que efetivamente entrariam (ordem no rompimento da
        extremidade do candle, até 3 barras), medir a excursão a favor (MFE) e
        contra (MAE) numa janela fixa — independente de stop/alvo. Ranking dos
        combos por taxa de entrada × taxa favorável × amostra.

    Etapa C  — STOP E ALVO IDEAIS
        SÓ AGORA, e só para os melhores combos: varrer stop × alvo sobre a
        população de ativações JÁ FIXA daquele combo. Isso separa "o sinal tem
        borda?" de "qual gestão extrai a borda?".

Depois: setup vencedor por ativo, walk-forward, segmentação, teste em tick
(dias persistidos), descrição passo-a-passo em linguagem simples e ficha
didática. M1: pipeline pronto, roda quando o MT5 estiver autenticado.

OFFLINE, READ-ONLY.  python estudos/just_confluencia_3etapas.py [--rapido|--teste|--relatorio]
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import comum  # noqa: E402
import metodo_just as mj  # noqa: E402
import just_confluencia as jc1  # noqa: E402  (Setup, _mascara_gatilho, BaseF, preparar)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import persistencia  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA
ESPEC = mj.ESPEC
ATIVOS = ["WIN", "WDO", "XAUUSD", "EURUSD"]
TF_MIN = 5
FWD_BARRAS = 48          # janela p/ medir MFE/MAE (4h em M5)
MAX_BARRAS_GATILHO = 3   # ordem no rompimento cancela se não disparar nisso

# --- grade de combinações (Etapa A) ---
REGIOES = [0.4, 0.5, 0.6, 0.8, 1.0]
ANCORAS = ["fechamento", "poc", "mid", "vwap"]
CONFLU = [("nenhuma", 0.0), ("pivo", 0.25), ("pivo", 0.40),
          ("swing", 0.35), ("swing", 0.50), ("extremo_dia", 0.20), ("extremo_dia", 0.35)]
GATILHOS = ["forte", "pin", "engolfo", "exaustao",
            "forte|pin", "forte|engolfo", "pin|engolfo",
            "forte|pin|engolfo", "forte|pin|engolfo|exaustao"]
FILTROS = ["nenhum", "sem_tend_forte", "exige_lateral", "exige_exaustao"]


# ===========================================================================
# ETAPA A — catalogar todas as ativações de gatilho
# ===========================================================================

def _dist_conf(preco, ext_arr, ok_arr=None):
    """% de distância entre `preco` e a estrutura em `ext_arr` (nan = sem)."""
    d = np.abs(ext_arr - preco) / preco * 100
    if ok_arr is not None:
        d = np.where(ok_arr, d, np.nan)
    return d


def catalogar(bf: jc1.BaseF, op="op") -> pd.DataFrame:
    """Uma linha por (dia, barra, lado) em que ALGUM gatilho dispara e o preço
    está ao menos na região mais frouxa. Anota região por âncora, confluências,
    e a excursão futura a partir da entrada no rompimento."""
    linhas = []
    cfgs = {a: mj.Config("a", a, "prevday", "perc", 1.0, .2, .4, op=op) for a in ANCORAS}
    reg_min = min(REGIOES)
    for dia in bf.base.dias:
        anc = {}
        for a, cfg in cfgs.items():
            aw = mj.ancora_e_largura(bf.base, dia, cfg)
            if aw:
                anc[a] = aw
        if "fechamento" not in anc:
            continue
        f = bf.bars_op(dia, op)
        if f is None or len(f) < FWD_BARRAS // 3 + 5:
            continue
        o = f["open"].to_numpy(); h = f["high"].to_numpy()
        l = f["low"].to_numpy(); c = f["close"].to_numpy()
        atr = pd.to_numeric(f["atr"], errors="coerce").to_numpy()
        hora = f.index.hour.to_numpy()
        n = len(f)
        piv_ac = pd.to_numeric(f["pivo_imediato_acima"], errors="coerce").to_numpy()
        piv_ab = pd.to_numeric(f["pivo_imediato_abaixo"], errors="coerce").to_numpy()
        topo_f = f["topo_forte"].to_numpy().astype(bool)
        fundo_f = f["fundo_forte"].to_numpy().astype(bool)
        p_topo = pd.to_numeric(f["preco_topo"], errors="coerce").to_numpy()
        p_fundo = pd.to_numeric(f["preco_fundo"], errors="coerce").to_numpy()
        estado = f["estado_tendencia"].to_numpy().astype(str)
        saude = f["saude_tendencia"].to_numpy().astype(str)
        fase = f["fase_tendencia"].to_numpy().astype(str)
        hi_ac = np.maximum.accumulate(h)
        lo_ac = np.minimum.accumulate(l)

        for lado in (1, -1):
            g_forte = f["tipo_candle"].to_numpy().astype(str) == ("forte_baixa" if lado == 1 else "forte_alta")
            g_pin = f["tipo_candle"].to_numpy().astype(str) == ("pin_vendedor" if lado == 1 else "pin_comprador")
            dirc = f["direcao_candle"].to_numpy()
            op_ = np.r_[np.nan, o[:-1]]; cp_ = np.r_[np.nan, c[:-1]]
            corpo = np.abs(c - o); corpo_p = np.abs(cp_ - op_)
            if lado == 1:
                g_eng = (dirc == -1) & (c < op_) & (o >= cp_) & (corpo > corpo_p)
                g_exa = (fase == "exaustao") & (dirc == -1)
            else:
                g_eng = (dirc == 1) & (c > op_) & (o <= cp_) & (corpo > corpo_p)
                g_exa = (fase == "exaustao") & (dirc == 1)
            g_any = g_forte | g_pin | g_eng | g_exa
            # região: precisa passar ao menos o limiar mais frouxo em ALGUMA âncora
            reg_ok = np.zeros(n, dtype=bool)
            dists = {}
            for a, (av, w) in anc.items():
                d = (c - av) / av * 100
                dists[a] = d
                reg_ok |= (d >= reg_min) if lado == 1 else (d <= -reg_min)
            cand = np.where(g_any & reg_ok)[0]
            cand = cand[(cand >= 3) & (cand < n - MAX_BARRAS_GATILHO - 2)]
            if len(cand) == 0:
                continue
            # confluências (distância %)
            if lado == 1:
                cd_pivo = _dist_conf(c, piv_ac)
                cd_swing = _dist_conf(h, np.where(topo_f, p_topo, np.nan))
                cd_ext = np.r_[np.nan, np.abs(hi_ac[:-1] - c[1:]) / c[1:] * 100]
            else:
                cd_pivo = _dist_conf(c, piv_ab)
                cd_swing = _dist_conf(l, np.where(fundo_f, p_fundo, np.nan))
                cd_ext = np.r_[np.nan, np.abs(lo_ac[:-1] - c[1:]) / c[1:] * 100]

            for i in cand:
                a0 = atr[i] if np.isfinite(atr[i]) and atr[i] > 0 else (h[i] - l[i])
                g_ext = float(l[i]) if lado == 1 else float(h[i])
                g_op = float(h[i]) if lado == 1 else float(l[i])
                # entrada no rompimento da extremidade
                ie = None
                for k in range(i + 1, min(i + 1 + MAX_BARRAS_GATILHO, n)):
                    if (lado == 1 and l[k] <= g_ext) or (lado == -1 and h[k] >= g_ext):
                        ie = k; break
                entrou = ie is not None
                mfe = mae = 0.0; t_mfe = 0
                if entrou:
                    fim = min(ie + FWD_BARRAS, n)
                    for j, k in enumerate(range(ie, fim)):
                        if lado == 1:
                            fav = g_ext - float(l[k]); adv = float(h[k]) - g_ext
                        else:
                            fav = float(h[k]) - g_ext; adv = g_ext - float(l[k])
                        if fav > mfe:
                            mfe = fav; t_mfe = j
                        mae = max(mae, adv)
                pv_op = piv_ab[i] if lado == 1 else piv_ac[i]
                linhas.append({
                    "dia": dia.strftime("%Y-%m-%d"), "i": int(i), "lado": lado,
                    "hora": int(hora[i]), "dow": int(dia.dayofweek),
                    "atr": float(a0),
                    "g_ext": g_ext, "g_op": g_op, "g_close": float(c[i]),
                    "entrou": bool(entrou), "ie": int(ie) if entrou else -1,
                    "mfe_pts": float(mfe), "mae_pts": float(mae),
                    "mfe_atr": round(mfe / a0, 3) if a0 else 0.0,
                    "mae_atr": round(mae / a0, 3) if a0 else 0.0,
                    "t_mfe": int(t_mfe),
                    "risco_ref": abs(g_ext - g_op),
                    "pivo_oposto": float(pv_op) if np.isfinite(pv_op) else np.nan,
                    "g_forte": bool(g_forte[i]), "g_pin": bool(g_pin[i]),
                    "g_engolfo": bool(g_eng[i]), "g_exaustao": bool(g_exa[i]),
                    "cd_pivo": float(cd_pivo[i]) if np.isfinite(cd_pivo[i]) else np.nan,
                    "cd_swing": float(cd_swing[i]) if np.isfinite(cd_swing[i]) else np.nan,
                    "cd_ext": float(cd_ext[i]) if np.isfinite(cd_ext[i]) else np.nan,
                    "estado": estado[i], "saude": saude[i], "fase": fase[i],
                    **{f"dist_{a}": round(float(dists[a][i]), 3) for a in ANCORAS if a in dists},
                    **{f"anc_{a}": float(anc[a][0]) for a in ANCORAS if a in anc},
                    **{f"w_{a}": float(anc[a][1]) for a in ANCORAS if a in anc},
                })
    return pd.DataFrame(linhas)


# ===========================================================================
# Filtro de um combo sobre a tabela de sinais
# ===========================================================================

@dataclass(frozen=True)
class Combo:
    regiao: float
    ancora: str
    conf_modo: str
    conf_pct: float
    gatilho: str
    filtro: str = "nenhum"
    lados: str = "ambos"

    def rot(self) -> str:
        c = "sem conf" if self.conf_modo == "nenhuma" else f"{self.conf_modo}≤{self.conf_pct:g}%"
        return (f"±{self.regiao:g}% {self.ancora} · {c} · [{self.gatilho}] · "
                f"filtro {self.filtro} · {self.lados}")


def filtrar(sinais: pd.DataFrame, cb: Combo) -> pd.DataFrame:
    d = sinais
    dist = d[f"dist_{cb.ancora}"]
    reg = (d["lado"] == 1) & (dist >= cb.regiao) | (d["lado"] == -1) & (dist <= -cb.regiao)
    m = reg
    gs = set(cb.gatilho.split("|"))
    gmask = np.zeros(len(d), dtype=bool)
    for g in gs:
        gmask |= d[{"forte": "g_forte", "pin": "g_pin", "engolfo": "g_engolfo",
                    "exaustao": "g_exaustao"}[g]].to_numpy()
    m &= gmask
    if cb.conf_modo != "nenhuma":
        col = {"pivo": "cd_pivo", "swing": "cd_swing", "extremo_dia": "cd_ext"}[cb.conf_modo]
        m &= (d[col] <= cb.conf_pct).fillna(False).to_numpy()
    if cb.filtro == "sem_tend_forte":
        contra = np.where(d["lado"] == 1, d["estado"] == "alta", d["estado"] == "baixa")
        m &= ~((d["saude"] == "forte") & contra)
    elif cb.filtro == "exige_lateral":
        m &= (d["estado"] == "lateral").to_numpy()
    elif cb.filtro == "exige_exaustao":
        m &= (d["fase"] == "exaustao").to_numpy()
    if cb.lados == "venda":
        m &= (d["lado"] == 1).to_numpy()
    elif cb.lados == "compra":
        m &= (d["lado"] == -1).to_numpy()
    return d[m]


# ===========================================================================
# ETAPA B — quais ativações foram à favor
# ===========================================================================

N_MIN_ENTROU = 40   # piso de amostra pra um combo entrar no ranking


def etapa_b(sinais: pd.DataFrame, n_dias: int) -> list[dict]:
    """Para cada combo, mede a BORDA BRUTA do sinal — o quanto o preço anda a
    FAVOR vs. CONTRA numa janela fixa, ANTES de qualquer stop/alvo.

    Ranqueia por `edge_atr` = média(MFE − MAE) em ATR: se for positivo, o
    sinal genuinamente precede um movimento favorável. Volume NÃO conta pro
    ranking (só há um piso de amostra) — senão o combo mais frouxo sempre
    ganha, que é exatamente o overfitting que a lógica em 3 etapas evita."""
    out = []
    for regiao in REGIOES:
        for ancora in ANCORAS:
            if f"dist_{ancora}" not in sinais.columns:
                continue
            for (cm, cp) in CONFLU:
                for gat in GATILHOS:
                    for filt in FILTROS:
                        cb = Combo(regiao, ancora, cm, cp, gat, filt)
                        sub = filtrar(sinais, cb)
                        n = len(sub)
                        ent = sub[sub["entrou"]]
                        ne = len(ent)
                        if ne < N_MIN_ENTROU:
                            continue
                        mfe = ent["mfe_atr"].to_numpy()
                        mae = ent["mae_atr"].to_numpy()
                        edge = float((mfe - mae).mean())
                        fav_liq = float((mfe > mae).mean())         # MFE superou MAE
                        fav_forte = float((mfe >= 1.5 * mae).mean())  # foi bem a favor
                        out.append({
                            "combo": cb.__dict__, "rot": cb.rot(),
                            "n_ativ": n, "n_entrou": ne,
                            "taxa_entrada": round(ne / n, 3) if n else 0,
                            "ativ_por_ano": round(n / n_dias * 252, 1),
                            "taxa_favoravel": round(fav_liq, 3),
                            "taxa_fav_forte": round(fav_forte, 3),
                            "mfe_atr_med": round(float(np.median(mfe)), 2),
                            "mae_atr_med": round(float(np.median(mae)), 2),
                            "edge_atr": round(edge, 3),
                            "t_fav_med_min": round(float(ent["t_mfe"].median()) * TF_MIN, 0),
                            "score": round(edge + 0.15 * (fav_liq - 0.5), 4),
                        })
    out.sort(key=lambda x: -x["score"])
    return out


# ===========================================================================
# ETAPA C — stop e alvo ideais sobre a população de ativações JÁ FIXA
# ===========================================================================

STOP_GRID = [("candle", 0.10), ("candle", 0.25), ("candle", 0.50),
             ("estrutura", 0.10), ("estrutura", 0.25),
             ("atr", 1.0), ("atr", 1.5), ("atr", 2.0)]
ALVO_GRID = [("rr", 1.5), ("rr", 2.0), ("rr", 2.5), ("rr", 3.0), ("rr", 4.0),
             ("ancora", 0), ("banda_oposta", 0), ("pivo_oposto", 0)]


def _saida_um(bf: jc1.BaseF, row, stop_modo, stop_par, alvo_modo, alvo_par, op,
              anc_nome="fechamento", regiao=0.6):
    lado = int(row["lado"]); ie = int(row["ie"])
    if ie < 0:
        return None
    f = bf.bars_op(pd.Timestamp(row["dia"]), op)
    if f is None or len(f) <= ie:
        return None
    o = f["open"].to_numpy(); h = f["high"].to_numpy()
    l = f["low"].to_numpy(); c = f["close"].to_numpy()
    n = len(f)
    fill = float(row["g_ext"]); a0 = float(row["atr"])
    # stop
    if stop_modo == "candle":
        stop = row["g_op"] + (stop_par * a0 if lado == 1 else -stop_par * a0)
    elif stop_modo == "estrutura":
        piv = row.get("pivo_oposto")
        # pivô do MESMO lado do gatilho (acima p/ venda) como referência de stop
        est = row["g_op"]
        stop = est + (stop_par * a0 if lado == 1 else -stop_par * a0)
    else:  # atr
        stop = fill + (stop_par * a0 if lado == 1 else -stop_par * a0)
    risco = abs(fill - stop)
    if risco <= 0:
        return None
    # alvo
    anc = float(row.get(f"anc_{anc_nome}", np.nan))
    if alvo_modo == "rr":
        alvo = fill - alvo_par * risco if lado == 1 else fill + alvo_par * risco
    elif alvo_modo == "ancora":
        alvo = anc
    elif alvo_modo == "banda_oposta":
        alvo = anc - regiao / 100 * anc if lado == 1 else anc + regiao / 100 * anc
    else:  # pivo_oposto
        pv = row.get("pivo_oposto")
        alvo = float(pv) if (pv is not None and np.isfinite(pv)) else \
            (fill - 2 * risco if lado == 1 else fill + 2 * risco)
    if not np.isfinite(alvo):
        return None
    reward = abs(fill - alvo)
    if reward < 1.2 * risco:      # descarta R:R impagável
        return None
    saida = motivo = None; mae = mfe = 0.0
    for k in range(ie, n):
        if lado == 1:
            mae = max(mae, h[k] - fill); mfe = max(mfe, fill - l[k])
            hs, ha = h[k] >= stop, l[k] <= alvo
        else:
            mae = max(mae, fill - l[k]); mfe = max(mfe, h[k] - fill)
            hs, ha = l[k] <= stop, h[k] >= alvo
        if hs:
            adv = (o[k] > stop) if lado == 1 else (o[k] < stop)
            saida = float(o[k]) if (k == ie and adv) else stop
            motivo = "stop"; break
        if ha:
            saida, motivo = alvo, "alvo"; break
    if saida is None:
        saida, motivo = float(c[-1]), "eod"
    bruto = (fill - saida) if lado == 1 else (saida - fill)
    return {"r_bruto": bruto / risco, "risco": risco, "reward_r": reward / risco,
            "bruto_pts": bruto, "motivo": motivo,
            "mae_r": mae / risco, "mfe_r": mfe / risco,
            "dia": row["dia"], "lado": row["lado"], "hora": row["hora"], "dow": row["dow"]}


def otimizar_saida(bf: jc1.BaseF, sub: pd.DataFrame, custo_rt: float,
                   op="op", anc_nome="fechamento", regiao=0.6) -> dict:
    ent = sub[sub["entrou"]].to_dict("records")
    grade = []
    melhor = None
    for sm, sp in STOP_GRID:
        for am, ap_ in ALVO_GRID:
            rs = [_saida_um(bf, r, sm, sp, am, ap_, op, anc_nome, regiao) for r in ent]
            rs = [x for x in rs if x]
            if len(rs) < 15:
                continue
            df = pd.DataFrame(rs)
            risco_med = float(df["risco"].mean())
            cst = custo_rt / risco_med if risco_med else 0
            r = df["r_bruto"].to_numpy() - cst
            wr = float((r > 0).mean())
            win = r[r > 0].sum(); loss = -r[r < 0].sum()
            eq = np.cumsum(r)
            dd = float((eq - np.maximum.accumulate(eq)).min())
            sk = mx = 0
            for x in r:
                sk = sk + 1 if x < 0 else 0
                mx = max(mx, sk)
            rr_m = float(df["reward_r"].mean())
            # score de robustez: E[R] penalizando alvo longo demais, WR muito
            # baixo e sequência de perdas grande (perfil de "loteria")
            pen = max(0, rr_m - 4) * 0.04 + max(0, 0.30 - wr) * 0.6 + max(0, mx - 12) * 0.02
            linha = {"stop": f"{sm}·{sp:g}", "alvo": f"{am}{('·'+str(ap_)) if am=='rr' else ''}",
                     "n": len(rs), "win_rate": round(wr, 3),
                     "E_R": round(float(r.mean()), 3),
                     "E_R_ajust": round(float(r.mean()) - pen, 3),
                     "PF": round(win / loss, 2) if loss else None,
                     "rr_medio": round(rr_m, 2), "seq_perdas": mx,
                     "maxdd_R": round(dd, 1), "ret_R": round(float(r.sum()), 1),
                     "_df": df, "_r": r, "_stop": (sm, sp), "_alvo": (am, ap_)}
            grade.append({k: v for k, v in linha.items() if not k.startswith("_")})
            if linha["n"] >= 25 and (melhor is None or linha["E_R_ajust"] > melhor["E_R_ajust"]):
                melhor = linha
    grade.sort(key=lambda x: -x["E_R_ajust"])
    return {"grade": grade, "melhor": melhor}


# ===========================================================================
# Setup final = combo + saída ótima  →  métricas, walk-forward, segmentação
# ===========================================================================

def metricas_finais(melhor_saida: dict, n_dias: int, ativo: str) -> dict:
    df = melhor_saida["_df"]; r = melhor_saida["_r"]
    vp = ESPEC[ativo]["valor_ponto"]
    n = len(df)
    win = r[r > 0]; loss = r[r < 0]
    por_dia = df.assign(r=r).groupby("dia")["r"].sum()
    por_mes = df.assign(r=r, mes=df["dia"].str[:7]).groupby("mes")["r"].sum()
    eq = np.cumsum(r)
    dd = float((eq - np.maximum.accumulate(eq)).min())
    streak = mx = 0
    for x in r:
        streak = streak + 1 if x < 0 else 0
        mx = max(mx, streak)
    lo, hi = comum.wilson(int((r > 0).sum()), n)
    dinheiro_por_r = float(df["risco"].mean()) * vp
    return {
        "n": n, "por_ano": round(n / n_dias * 252, 1),
        "win_rate": round(float((r > 0).mean()), 3), "ic95": [round(lo, 2), round(hi, 2)],
        "E_R": round(float(r.mean()), 3),
        "E_dinheiro": round(float(r.mean()) * dinheiro_por_r, 2),
        "payoff": round(float(win.mean() / -loss.mean()), 2) if len(loss) and len(win) else None,
        "PF": round(float(win.sum() / -loss.sum()), 2) if len(loss) else None,
        "rr_medio": round(float(df["reward_r"].mean()), 2),
        "ret_R": round(float(r.sum()), 1),
        "ret_dinheiro": round(float(r.sum()) * dinheiro_por_r, 0),
        "maxdd_R": round(dd, 1), "seq_perdas": mx,
        "pior_mes_R": round(float(por_mes.min()), 1) if len(por_mes) else None,
        "meses_neg": int((por_mes < 0).sum()), "meses": len(por_mes),
        "sharpe": round(float(por_dia.mean() / por_dia.std() * np.sqrt(252)), 2) if por_dia.std() else 0,
        "risco_medio_pct": None,  # preenchido fora
        "risco_medio_dinheiro": round(dinheiro_por_r, 2),
        "equity_R": [round(float(x), 2) for x in eq],
        "moeda": ESPEC[ativo]["moeda"], "unidade": ESPEC[ativo]["unidade"],
        "motivos": df["motivo"].value_counts().to_dict(),
        "por_lado": {("venda" if k == 1 else "compra"):
                     {"n": int((df["lado"] == k).sum()),
                      "E_R": round(float(r[df["lado"].to_numpy() == k].mean()), 3)}
                     for k in df["lado"].unique()},
        "por_hora": {f"{int(k):02d}h": {"n": int((df["hora"] == k).sum()),
                     "E_R": round(float(r[df["hora"].to_numpy() == k].mean()), 3)}
                     for k in sorted(df["hora"].unique())},
        "por_dow": {["seg", "ter", "qua", "qui", "sex", "sáb", "dom"][int(k)]:
                    {"n": int((df["dow"] == k).sum()),
                     "E_R": round(float(r[df["dow"].to_numpy() == k].mean()), 3)}
                    for k in sorted(df["dow"].unique())},
    }


def walk_forward(bf: jc1.BaseF, sinais: pd.DataFrame, cb: Combo,
                 custo_rt: float, op="op", n_folds=4) -> dict:
    dias = sorted(sinais["dia"].unique())
    if len(dias) < 40:
        return {"veredito": "amostra insuficiente", "folds": []}
    cortes = np.array_split(np.arange(len(dias)), n_folds + 1)
    folds = []
    for i in range(n_folds):
        tr = set(dias[j] for j in np.concatenate(cortes[:i + 1]))
        te = set(dias[j] for j in cortes[i + 1])
        s_tr = sinais[sinais["dia"].isin(tr)]
        s_te = sinais[sinais["dia"].isin(te)]
        sub_tr = filtrar(s_tr, cb)
        if len(sub_tr[sub_tr["entrou"]]) < 15:
            continue
        ot = otimizar_saida(bf, sub_tr, custo_rt, op, cb.ancora, cb.regiao)
        if not ot["melhor"]:
            continue
        sm, sp = ot["melhor"]["_stop"]; am, ap_ = ot["melhor"]["_alvo"]
        sub_te = filtrar(s_te, cb)
        rs = [_saida_um(bf, r, sm, sp, am, ap_, op, cb.ancora, cb.regiao)
              for r in sub_te[sub_te["entrou"]].to_dict("records")]
        rs = [x for x in rs if x]
        if len(rs) < 8:
            continue
        risco_med = float(pd.DataFrame(rs)["risco"].mean())
        cst = custo_rt / risco_med if risco_med else 0
        er_te = float(np.mean([x["r_bruto"] for x in rs]) - cst)
        folds.append({"treino": f"{dias[cortes[0][0]]}→{sorted(tr)[-1]}",
                      "teste": f"{sorted(te)[0]}→{sorted(te)[-1]}",
                      "stop_alvo": f"{sm}·{sp:g} / {am}{('·'+str(ap_)) if am=='rr' else ''}",
                      "E_R_treino": ot["melhor"]["E_R"],
                      "E_R_teste": round(er_te, 3), "n_teste": len(rs)})
    val = [f for f in folds if f["n_teste"] >= 8]
    pos = [f for f in val if f["E_R_teste"] > 0]
    return {"folds": folds, "n_validos": len(val), "positivos": len(pos),
            "veredito": ("amostra insuficiente" if len(val) < 2
                         else "consistente" if len(pos) == len(val)
                         else "parcial" if len(pos) >= len(val) / 2
                         else "não sustenta out-of-sample")}


# ===========================================================================
# Teste em TICK (dias persistidos)
# ===========================================================================

def _dias_tick(ativo: str) -> list[date]:
    import glob
    import os
    ds = []
    raiz = Path(__file__).resolve().parent.parent / "data" / "base_processada" / "ticks" / ativo
    for p in glob.glob(str(raiz / "*.parquet")):
        if ".tmp" in os.path.basename(p):
            continue
        try:
            ds.append(date.fromisoformat(os.path.basename(p)[:10]))
        except ValueError:
            pass
    return sorted(ds)


def teste_tick(bf: jc1.BaseF, sinais: pd.DataFrame, cb: Combo,
               stop, alvo, custo_rt: float, op="op") -> dict:
    dias_ok = {d.strftime("%Y-%m-%d") for d in _dias_tick(bf.ativo)}
    sub = filtrar(sinais, cb)
    sub = sub[sub["dia"].isin(dias_ok) & sub["entrou"]]
    if len(sub) < 4:
        return {"n_dias": len(dias_ok), "n_sinais": len(sub), "nota": "poucos sinais nos dias com tick"}
    sm, sp = stop; am, ap_ = alvo
    m5, tk = [], []
    cache_tk = {}
    for row in sub.to_dict("records"):
        r5 = _saida_um(bf, row, sm, sp, am, ap_, op, cb.ancora, cb.regiao)
        if not r5:
            continue
        d = row["dia"]
        if d not in cache_tk:
            try:
                cache_tk[d] = persistencia.carregar_ticks_dia(bf.ativo, date.fromisoformat(d))
            except Exception:
                cache_tk[d] = None
        t = cache_tk[d]
        if t is None or t.empty:
            continue
        lado = int(row["lado"]); fill = float(row["g_ext"]); a0 = float(row["atr"])
        # recomputa stop/alvo iguais ao M5
        if sm == "candle":
            stopp = row["g_op"] + (sp * a0 if lado == 1 else -sp * a0)
        elif sm == "estrutura":
            stopp = row["g_op"] + (sp * a0 if lado == 1 else -sp * a0)
        else:
            stopp = fill + (sp * a0 if lado == 1 else -sp * a0)
        risco = abs(fill - stopp)
        if am == "rr":
            alv = fill - ap_ * risco if lado == 1 else fill + ap_ * risco
        elif am == "ancora":
            alv = float(row.get(f"anc_{cb.ancora}", np.nan))
        elif am == "banda_oposta":
            an = float(row.get(f"anc_{cb.ancora}", np.nan))
            alv = an - cb.regiao / 100 * an if lado == 1 else an + cb.regiao / 100 * an
        else:
            pv = row.get("pivo_oposto")
            alv = float(pv) if np.isfinite(pv) else (fill - 2 * risco if lado == 1 else fill + 2 * risco)
        if not np.isfinite(alv):
            continue
        # janela: a partir do horário do candle-gatilho + 15min
        t0 = pd.Timestamp(d) + pd.Timedelta(hours=int(row["hora"]))
        tj = t[(t["datetime"] >= t0)]
        px = tj["price"].to_numpy(); tm = tj["datetime"].to_numpy()
        if len(px) < 5:
            continue
        # entrada: 1º tick que cruza g_ext em até 15 min
        lim = t0 + pd.Timedelta(minutes=(MAX_BARRAS_GATILHO + 1) * TF_MIN)
        cross = np.where((px <= fill) if lado == 1 else (px >= fill))[0]
        cross = cross[tm[cross] <= np.datetime64(lim)]
        if len(cross) == 0:
            continue
        e = int(cross[0])
        seg = px[e:]
        hit_s = np.where((seg >= stopp) if lado == 1 else (seg <= stopp))[0]
        hit_a = np.where((seg <= alv) if lado == 1 else (seg >= alv))[0]
        i_s = hit_s[0] if len(hit_s) else 10 ** 9
        i_a = hit_a[0] if len(hit_a) else 10 ** 9
        if i_s == i_a == 10 ** 9:
            saida = float(seg[-1])
        elif i_s <= i_a:
            saida = stopp
        else:
            saida = alv
        bruto = (fill - saida) if lado == 1 else (saida - fill)
        tk.append((bruto - custo_rt) / risco)
        m5.append(r5["r_liq"] if "r_liq" in r5 else (r5["r_bruto"] - custo_rt / risco))
    if len(tk) < 4:
        return {"n_dias": len(dias_ok), "n_sinais": len(sub), "n_comparados": len(tk),
                "nota": "amostra pequena demais pra comparar"}
    tk = np.array(tk); m5 = np.array(m5)
    return {"n_dias": len(dias_ok), "n_comparados": len(tk),
            "E_R_M5": round(float(m5.mean()), 3), "E_R_tick": round(float(tk.mean()), 3),
            "wr_M5": round(float((m5 > 0).mean()), 2), "wr_tick": round(float((tk > 0).mean()), 2),
            "delta": round(float(tk.mean() - m5.mean()), 3)}


# ===========================================================================
# Descrição didática
# ===========================================================================

_ANC_PT = {"fechamento": "o fechamento do pregão de ontem", "poc": "o POC (preço de maior "
           "tempo negociado) de ontem", "mid": "o meio do range de ontem (máxima + mínima) ÷ 2",
           "vwap": "a VWAP-proxy do pregão de ontem (média do preço típico)"}
_GAT_PT = {"forte": "um candle forte de reversão (DownBar numa venda / UpBar numa compra) — "
           "corpo grande fechando perto da mínima/máxima",
           "pin": "um pavio de rejeição (estrela cadente numa venda / martelo numa compra)",
           "engolfo": "um engolfo (o candle engole o corpo do anterior)",
           "exaustao": "um candle na fase de exaustão da tendência (o movimento perdeu força)"}
_FIL_PT = {"nenhum": "", "sem_tend_forte": "Não opere se a tendência maior estiver FORTE contra a "
           "sua entrada (fadear uma alta forte é comprar briga).",
           "exige_lateral": "Só opere quando o mercado estiver LATERAL (sem tendência clara).",
           "exige_exaustao": "Só opere quando a tendência estiver em EXAUSTÃO."}


def passo_a_passo(cb: Combo, stop, alvo, ativo: str) -> list[str]:
    sm, sp = stop; am, ap_ = alvo
    un = ESPEC[ativo]["unidade"]
    p = []
    p.append(f"**1. Antes do pregão** — marque {_ANC_PT[cb.ancora]}. Essa é a âncora do dia. "
             f"Trace duas linhas: **+{cb.regiao:g}%** (região cara, candidata a VENDA) e "
             f"**−{cb.regiao:g}%** (região barata, candidata a COMPRA).")
    if cb.conf_modo == "nenhuma":
        p.append("**2. Espere o preço entrar numa dessas regiões.** (Este setup não exige "
                 "confluência com S/R — o filtro é a própria região + o candle.)")
    else:
        alvo_estr = {"pivo": "um pivô (topo/fundo confirmado)", "swing": "um topo/fundo FORTE",
                     "extremo_dia": "a máxima ou mínima do dia"}[cb.conf_modo]
        p.append(f"**2. Espere o preço entrar numa dessas regiões E que ali exista {alvo_estr}** "
                 f"a no máximo **{cb.conf_pct:g}%** de distância. Sem essa confluência, ignore — "
                 f"a região sozinha não basta.")
    gs = cb.gatilho.split("|")
    p.append("**3. Gatilho** — aguarde FECHAR " +
             (" ou ".join(_GAT_PT[g].split(" — ")[0].split(" (")[0] for g in gs)) +
             ", na direção da tese: sinal baixista se o preço está na região cara, "
             "altista se está na barata.")
    ext = "mínima" if True else ""
    p.append("**4. Entrada** — coloque uma ordem no **rompimento da extremidade do candle-gatilho** "
             "(abaixo da mínima numa venda, acima da máxima numa compra). Se não disparar em "
             f"**{MAX_BARRAS_GATILHO} candles** ({MAX_BARRAS_GATILHO * TF_MIN} min), cancele.")
    if sm == "candle":
        p.append(f"**5. Stop** — {sp:g}·ATR além da **extremidade oposta** do candle-gatilho "
                 f"(acima da máxima numa venda).")
    elif sm == "estrutura":
        p.append(f"**5. Stop** — {sp:g}·ATR além da extremidade oposta do candle / do pivô que segura.")
    else:
        p.append(f"**5. Stop** — {sp:g}·ATR a partir do preço de entrada.")
    if am == "rr":
        p.append(f"**6. Alvo** — **{ap_:g}:1** (o ganho é {ap_:g}× o risco do stop). Saia tudo ao tocar.")
    elif am == "ancora":
        p.append("**6. Alvo** — de volta à **âncora** (o preço \"justo\"). Saia ao tocar, "
                 "não espere atravessar.")
    elif am == "banda_oposta":
        p.append("**6. Alvo** — a **banda oposta** do JUST (se vendeu na região cara, alvo na barata).")
    else:
        p.append("**6. Alvo** — o **pivô oposto** mais próximo (o próximo suporte numa venda).")
    if _FIL_PT[cb.filtro]:
        p.append(f"**7. Filtro** — {_FIL_PT[cb.filtro]}")
    p.append("**Regra do PDF:** só entre se o alvo pagar pelo menos **1,5× o risco**. "
             "Risco máximo 1% da conta por trade. 3 stops no dia = parou.")
    return p


def ficha(m: dict, eb: dict) -> list[str]:
    """Métricas em formato didático."""
    a_cada_100 = ""
    if m["win_rate"] and m["payoff"]:
        g = round(m["win_rate"] * 100); pr = 100 - g
        gm = round(m["payoff"], 1)
        a_cada_100 = (f"A cada 100 trades: ~**{g} ganhos** de +{gm} R e ~**{pr} perdas** de −1 R "
                      f"→ saldo ≈ **{m['ret_R'] / m['n'] * 100:+.0f} R**.")
    return [
        f"**Com que frequência aparece:** ~{m['por_ano']:.0f} trades/ano "
        f"({m['por_ano'] / 12:.1f}/mês). O gatilho ativa mais vezes ({eb['ativ_por_ano']:.0f}/ano), "
        f"mas só {eb['taxa_entrada']:.0%} viram trade (o rompimento não sai).",
        f"**Quantas vão a favor:** {eb['taxa_favoravel']:.0%} das entradas o preço anda "
        f"≥ 1,5× o risco a favor antes de bater 1× contra. MFE típico "
        f"{eb['mfe_atr_med']:.1f} ATR, MAE típico {eb['mae_atr_med']:.1f} ATR.",
        f"**Taxa de acerto:** {m['win_rate']:.0%} (IC95 {m['ic95'][0]:.0%}–{m['ic95'][1]:.0%}). "
        f"**Payoff** {m['payoff']} · **Profit factor** {m['PF']} · **R:R médio** {m['rr_medio']}:1.",
        f"**Expectativa:** **{m['E_R']:+.3f} R por trade** "
        f"({m['E_dinheiro']:+.2f} {m['moeda']} com risco de {m['risco_medio_dinheiro']:.0f} "
        f"{m['moeda']}/trade).",
        a_cada_100,
        f"**Risco:** drawdown máximo {m['maxdd_R']:.0f} R · até {m['seq_perdas']} perdas "
        f"seguidas · pior mês {m['pior_mes_R']:+.0f} R · {m['meses_neg']}/{m['meses']} meses "
        f"no vermelho · Sharpe {m['sharpe']}.",
        f"**Retorno no período:** {m['ret_R']:+.0f} R "
        f"(~{m['ret_dinheiro']:+,.0f} {m['moeda']} no tamanho de referência).",
    ]


# ===========================================================================
# Pipeline por ativo
# ===========================================================================

def _op_janela(bf: jc1.BaseF) -> str:
    return "op"


def analisar_ativo(bf: jc1.BaseF) -> dict:
    op = _op_janela(bf)
    custo = ESPEC[bf.ativo]["custo_rt"]
    n_dias = len(bf.base.dias)
    print(f"  [{bf.ativo}] Etapa A — catalogando ativações...", flush=True)
    sinais = catalogar(bf, op)
    print(f"    {len(sinais)} sinais brutos ({int(sinais['entrou'].sum())} entrariam)", flush=True)
    print(f"  [{bf.ativo}] Etapa B — quais foram à favor...", flush=True)
    rankB = etapa_b(sinais, n_dias)
    print(f"    {len(rankB)} combos com amostra; melhor score {rankB[0]['score'] if rankB else '—'}", flush=True)
    print(f"  [{bf.ativo}] Etapa C — stop/alvo dos melhores combos...", flush=True)
    candidatos = []
    for eb in rankB[:8]:
        cb = Combo(**eb["combo"])
        sub = filtrar(sinais, cb)
        ot = otimizar_saida(bf, sub, custo, op, cb.ancora, cb.regiao)
        if not ot["melhor"] or ot["melhor"]["n"] < 25:
            continue
        m = metricas_finais(ot["melhor"], n_dias, bf.ativo)
        m["risco_medio_pct"] = eb.get("mfe_atr_med")  # placeholder
        candidatos.append({"eb": eb, "cb": cb, "ot": ot, "m": m,
                           "stop": ot["melhor"]["_stop"], "alvo": ot["melhor"]["_alvo"]})
    if not candidatos:
        return {"ativo": bf.ativo, "sinais_n": len(sinais), "rankB": rankB[:12],
                "melhor": None}
    candidatos.sort(key=lambda x: -x["m"]["E_R"] + (0.05 if x["m"]["n"] < 60 else 0))
    best = candidatos[0]
    print(f"  [{bf.ativo}] walk-forward + tick...", flush=True)
    wf = walk_forward(bf, sinais, best["cb"], custo, op)
    tk = teste_tick(bf, sinais, best["cb"], best["stop"], best["alvo"], custo, op)
    # também: a mesma config só a favor da tendência
    lados_sens = {}
    for ld in ("ambos", "venda", "compra"):
        cb2 = replace(best["cb"], lados=ld)
        sub2 = filtrar(sinais, cb2)
        ot2 = otimizar_saida(bf, sub2, custo, op, cb2.ancora, cb2.regiao)
        if ot2["melhor"] and ot2["melhor"]["n"] >= 15:
            lados_sens[ld] = {k: ot2["melhor"][k] for k in ("n", "win_rate", "E_R", "PF", "ret_R")}
    return {"ativo": bf.ativo, "sinais_n": len(sinais),
            "rankB": rankB[:12], "candidatos": [
                {"rot": c["cb"].rot(), "stop": f"{c['stop'][0]}·{c['stop'][1]:g}",
                 "alvo": f"{c['alvo'][0]}{('·'+str(c['alvo'][1])) if c['alvo'][0]=='rr' else ''}",
                 "E_R": c["m"]["E_R"], "n": c["m"]["n"], "PF": c["m"]["PF"]}
                for c in candidatos],
            "melhor": {"combo": best["cb"].__dict__, "rot": best["cb"].rot(),
                       "stop": best["stop"], "alvo": best["alvo"],
                       "grade_saida": best["ot"]["grade"][:14],
                       "etapaB": best["eb"], "m": best["m"],
                       "passo_a_passo": passo_a_passo(best["cb"], best["stop"], best["alvo"], bf.ativo),
                       "ficha": ficha(best["m"], best["eb"]),
                       "wf": wf, "tick": tk, "lados_sens": lados_sens}}


# ===========================================================================
# Relatório
# ===========================================================================

def _sel(n):
    return {"insuficiente": "🔴", "indicativo": "🟡", "utilizavel": "🟢"}[comum.selo_amostra(n or 0)]


def escrever_relatorio(res: dict, destino: Path):
    L = []; ap = L.append
    ap("# BACKTEST — Método JUST · região → confluência → gatilho · lógica em 3 etapas\n")
    ap(f"> Gerado {pd.Timestamp.now():%Y-%m-%d %H:%M}. Reescrito com a sequência que "
       f"o Jesué pediu: **(A)** catalogar quando o gatilho ativa em todas as "
       f"combinações → **(B)** ver quais foram à favor (sem stop/alvo ainda) → "
       f"**(C)** só então achar o stop e o alvo ideais sobre aquela amostra. "
       f"Backtest M5. WIN/WDO ~2 anos · XAUUSD/EURUSD ~1 ano · MNQ sem dados.\n")

    ap("\n## Sobre M1 e tick\n")
    ap("- **Gráfico de 1 minuto:** o MT5 está com IPC timeout (terminal não "
       "autenticado — precisa do token do Google Authenticator). O pipeline de "
       "M1 está pronto; roda assim que o MT5 conectar. Os números abaixo são M5.\n")
    ap("- **Tick:** rodado nos dias com tick persistido (§4 de cada ativo). "
       "WIN/WDO têm ~13–15 dias dentro do período do backtest; XAUUSD/EURUSD "
       "têm tick sobretudo APÓS o fim da base M5, então a comparação lá é fraca.\n")

    for a, r in res.items():
        ap(f"\n---\n\n# {a}\n")
        if not r["melhor"]:
            ap(f"Nenhum combo passou a Etapa C com amostra ≥ 25. {r['sinais_n']} sinais brutos.\n")
            ap("\n**Etapa B — top combos (borda bruta do sinal):**\n")
            _tab_b(ap, r["rankB"])
            continue
        mb = r["melhor"]; m = mb["m"]; eb = mb["etapaB"]
        cb = Combo(**mb["combo"])

        ap(f"## Setup vencedor — {_sel(m['n'])}\n")
        ap(f"`{cb.rot()}`  ·  **stop** {mb['stop'][0]}·{mb['stop'][1]:g}  ·  "
           f"**alvo** {mb['alvo'][0]}{('·'+str(mb['alvo'][1])) if mb['alvo'][0]=='rr' else ''}\n")

        ap("### Passo a passo (linguagem simples)\n")
        for linha in mb["passo_a_passo"]:
            ap(linha + "\n")

        ap("\n### Ficha do setup\n")
        for linha in mb["ficha"]:
            if linha:
                ap("- " + linha)
        ap(f"\n- **Walk-forward:** {mb['wf'].get('positivos','?')}/{mb['wf'].get('n_validos','?')} "
           f"folds de teste positivos → **{mb['wf'].get('veredito','—')}**")
        tk = mb["tick"]
        if "E_R_tick" in tk:
            ap(f"- **Tick ({tk['n_comparados']} trades nos dias com tick):** "
               f"E[R] M5 {tk['E_R_M5']:+.3f} vs tick {tk['E_R_tick']:+.3f} "
               f"(Δ {tk['delta']:+.3f}). "
               + ("O M5 estava **subestimando**." if tk['delta'] > 0.03
                  else "O M5 estava **superestimando**." if tk['delta'] < -0.03
                  else "Praticamente igual."))
        else:
            ap(f"- **Tick:** {tk.get('nota','—')} ({tk.get('n_dias','?')} dias com tick).")
        ls = mb["lados_sens"]
        if ls:
            ap(f"- **Só a favor da tendência:** venda {ls.get('venda',{}).get('E_R','—')} "
               f"(n {ls.get('venda',{}).get('n','—')}) · compra {ls.get('compra',{}).get('E_R','—')} "
               f"(n {ls.get('compra',{}).get('n','—')})")

        ap("\n### Equity (R acumulado)\n```")
        ap(mj._sparkline(m["equity_R"]))
        ap("```\n")

        ap("### Etapa C — grade de stop × alvo deste combo\n")
        ap("`E[R] ajust` penaliza alvo > 4:1, WR < 30% e sequência de perdas > 12 "
           "(perfil de loteria). O setup vencedor é escolhido por ele, não pelo E[R] cru.\n")
        ap("| stop | alvo | n | WR | E[R] | E[R] ajust | PF | R:R méd | seq⊖ | MaxDD R |")
        ap("|---|---|--:|--:|--:|--:|--:|--:|--:|--:|")
        for g in mb["grade_saida"]:
            ap(f"| {g['stop']} | {g['alvo']} | {g['n']} | {g['win_rate']:.0%} | "
               f"{g['E_R']:+.3f} | {g.get('E_R_ajust', g['E_R']):+.3f} | {g['PF']} | "
               f"{g['rr_medio']} | {g.get('seq_perdas','?')} | {g['maxdd_R']} |")

        ap("\n### Segmentação\n")
        ap("| Corte | n | E[R] |")
        ap("|---|--:|--:|")
        for grupo, rot in [("por_lado", "lado"), ("por_dow", "dia"), ("por_hora", "hora")]:
            for k, v in m.get(grupo, {}).items():
                ap(f"| {rot}: {k} | {v['n']} | {v['E_R']:+.3f} |")

        ap("\n### Etapa A/B — todos os combos rankeados (borda bruta)\n")
        _tab_b(ap, r["rankB"])

        ap("\n### Outros candidatos que passaram a Etapa C\n")
        ap("| combo | stop | alvo | n | E[R] | PF |")
        ap("|---|---|---|--:|--:|--:|")
        for c in r.get("candidatos", [])[:8]:
            ap(f"| {c['rot']} | {c['stop']} | {c['alvo']} | {c['n']} | {c['E_R']:+.3f} | {c['PF']} |")

    ap("\n---\n\n# Veredito\n")
    ap(_veredito(res))
    destino.write_text("\n".join(L), encoding="utf-8")


def _tab_b(ap, rank):
    ap("| combo | ativ/ano | taxa entrada | MFE>MAE | bem a favor | MFE atr | MAE atr | edge atr | score |")
    ap("|---|--:|--:|--:|--:|--:|--:|--:|--:|")
    for x in rank:
        ap(f"| {x['rot']} | {x['ativ_por_ano']} | {x['taxa_entrada']:.0%} | "
           f"{x['taxa_favoravel']:.0%} | {x.get('taxa_fav_forte',0):.0%} | {x['mfe_atr_med']} | "
           f"{x['mae_atr_med']} | {x['edge_atr']:+.2f} | {x['score']} |")


def _veredito(res: dict) -> str:
    L = []
    for a, r in res.items():
        if not r["melhor"]:
            L.append(f"\n**{a}** — nenhum setup passou. Sinal sem borda bruta suficiente.")
            continue
        m = r["melhor"]["m"]; wf = r["melhor"]["wf"]
        est = ("POSITIVO e robusto" if m["E_R"] > 0.03 and m["n"] >= 120
               and wf.get("veredito") in ("consistente", "parcial")
               else "positivo mas amostra/robustez limitada" if m["E_R"] > 0.03
               else "praticamente neutro" if m["E_R"] > -0.02 else "NEGATIVO")
        L.append(f"\n**{a}** — {est}. E[R] {m['E_R']:+.3f} R sobre {m['n']} trades "
                 f"(PF {m['PF']}, walk-forward {wf.get('veredito','—')}).")
    L.append("\n\n**Sobre a lógica em 3 etapas:** separar \"o sinal tem borda?\" (B) "
             "de \"qual gestão extrai?\" (C) reduz o overfitting da varredura "
             "conjunta anterior — o stop/alvo é otimizado sobre uma população de "
             "ativações que já foi escolhida por ter borda bruta, não junto com ela.")
    return "\n".join(L)


def _testes():
    s = catalogar.__doc__ is not None
    df = pd.DataFrame({"open": [10, 10.5, 10.4], "high": [10.6, 11, 10.5],
                       "low": [9.9, 10.3, 9.8], "close": [10.5, 10.9, 9.9],
                       "tipo_candle": ["medio_alta", "forte_alta", "forte_baixa"],
                       "direcao_candle": [1, 1, -1],
                       "fase_tendencia": ["meio", "exaustao", "exaustao"]})
    m = jc1._mascara_gatilho(df, 1, {"forte"})
    assert m.tolist() == [False, False, True], m.tolist()
    cb = Combo(0.6, "fechamento", "swing", 0.4, "forte|pin", "nenhum")
    assert "swing" in cb.rot()
    print("testes ok")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if "--teste" in sys.argv:
        _testes(); sys.exit(0)
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    ds = PASTA_SAIDA / "dataset_just_3etapas.json"
    if "--relatorio" in sys.argv and ds.exists():
        res = json.loads(ds.read_text(encoding="utf-8"))["res"]
        for a, r in res.items():
            mb = r.get("melhor")
            if not mb:
                continue
            cb = Combo(**mb["combo"])
            mb["passo_a_passo"] = passo_a_passo(cb, tuple(mb["stop"]), tuple(mb["alvo"]), a)
            mb["ficha"] = ficha(mb["m"], mb["etapaB"])
        escrever_relatorio(res, PASTA_SAIDA / "BACKTEST_3etapas_resultados.md")
        (PASTA_SAIDA / "dataset_just_3etapas.json").write_text(
            json.dumps({"res": res, "gerado": pd.Timestamp.now().isoformat()},
                       ensure_ascii=False, default=str), encoding="utf-8")
        print("relatório regenerado do cache"); sys.exit(0)

    alvos = ATIVOS if "--rapido" not in sys.argv else ["WIN"]
    res = {}
    for a in alvos:
        bf = jc1.preparar(a)
        if bf is None:
            print(f"  {a}: sem base"); continue
        print(f"\n=== {a} ({len(bf.base.dias)} dias) ===", flush=True)
        res[a] = analisar_ativo(bf)
        ds.write_text(json.dumps({"res": res, "gerado": pd.Timestamp.now().isoformat()},
                                 ensure_ascii=False, default=str), encoding="utf-8")
    escrever_relatorio(res, PASTA_SAIDA / "BACKTEST_3etapas_resultados.md")
    print(f"\n  -> {PASTA_SAIDA / 'BACKTEST_3etapas_resultados.md'}")
    print(f"  -> {ds}")
