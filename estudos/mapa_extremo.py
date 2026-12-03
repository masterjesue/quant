"""
Estudo 1 do `ROTEIRO_ESTUDOS_REGIOES.md` — Mapa de extremo do dia.

A pergunta, em português: **"o preço está aqui, nesta hora, com o dia já tendo
andado tanto. Qual a chance de este ser o ponto mais barato que eu vou ver
hoje?"** É a tradução literal de "está barato" — e vira um número que o
indicador pode escrever na tela, em vez de um score inventado.

ALVO (binário, por barra, e é a definição que importa):

    piso  = o preço NÃO vai mais que `tol` abaixo do fechamento desta barra
            dentro do horizonte
    teto  = o preço NÃO vai mais que `tol` acima
    tol   = 0,10 × ADR do dia

Dois horizontes, de propósito:
  * `60m`   — próximos 60 min. Comparável entre horários; isola o efeito da
              REGIÃO do efeito de "sobrou pouco pregão".
  * `resto` — até o fechamento. É a pergunta operacional de verdade, mas cresce
              sozinha ao longo do dia (às 17h quase tudo é piso do resto do dia).
              Por isso as duas são reportadas, nunca só a segunda.

EIXOS do mapa (todos anti-lookahead — só usam o que já aconteceu):
  * `dist`      distância do fechamento de D-1, em ADR
  * `posicao`   onde o preço está DENTRO do range do dia até agora (0 = no
                fundo do dia, 1 = no topo). Provavelmente o eixo mais forte, e
                é diferente de `dist`.
  * `consumido` quanto do ADR o range do dia já consumiu
  * `hora`      hora do pregão

RIGOR (o que faltou nos estudos anteriores):
  * Barras do mesmo dia NÃO são independentes. Todo IC sai de **bootstrap em
    blocos por dia** — reamostra DIAS inteiros, nunca barras soltas. O número
    de barras engana: 58 mil barras do WIN valem ~530 observações de verdade.
  * Validação **por ano**: a taxa de cada célula é aprendida nos anos
    anteriores e conferida no último. Calibração (previsto × realizado) é o
    que decide se o número pode ir pra tela.
  * O que interessa não é a taxa, é o **lift** sobre a taxa-base do ativo.

READ-ONLY. Saída em `estudos/saida/`.

Uso:
    python estudos/mapa_extremo.py
    python estudos/mapa_extremo.py --ativos WIN WDO
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import comum          # noqa: E402
import price_regions  # noqa: E402   (reaproveita preparar/ESPEC)

PASTA_SAIDA = comum.PASTA_SAIDA

TOL_ADR = 0.10          # "materialmente abaixo" = 0,10 × ADR
MIN_RESTANTES = 6       # barras que precisam sobrar pra pergunta fazer sentido
MIN_N_CELULA = 200      # abaixo disso a célula não é reportada
N_BOOT_DIAS = 600       # reamostragens do bootstrap em blocos por dia

# bordas dos bins (o último é aberto dos dois lados)
BIN_DIST = [-9, -1.5, -1.0, -0.6, -0.3, 0.0, 0.3, 0.6, 1.0, 1.5, 9]
BIN_POS = [0.0, 0.2, 0.4, 0.6, 0.8, 1.0001]
BIN_CONS = [0.0, 0.4, 0.7, 1.0, 9]

ROT_DIST = ["≤ −1,5", "−1,5 a −1,0", "−1,0 a −0,6", "−0,6 a −0,3", "−0,3 a 0",
            "0 a +0,3", "+0,3 a +0,6", "+0,6 a +1,0", "+1,0 a +1,5", "≥ +1,5"]
ROT_POS = ["fundo do dia (0–20%)", "20–40%", "40–60%", "60–80%", "topo do dia (80–100%)"]
ROT_CONS = ["< 0,4 ADR", "0,4–0,7", "0,7–1,0", "> 1,0 ADR"]


# ===========================================================================
# Tabela de observações — uma linha por barra
# ===========================================================================

def _min_futuro(v: np.ndarray, k: int | None) -> np.ndarray:
    """Menor valor de `v` nas barras i+1..i+k (ou até o fim, se k=None)."""
    s = pd.Series(v[::-1])
    if k is None:
        m = s.cummin().values[::-1]
    else:
        m = s.rolling(k, min_periods=1).min().values[::-1]
    return np.append(m[1:], np.nan)


def _max_futuro(v: np.ndarray, k: int | None) -> np.ndarray:
    s = pd.Series(v[::-1])
    if k is None:
        m = s.cummax().values[::-1]
    else:
        m = s.rolling(k, min_periods=1).max().values[::-1]
    return np.append(m[1:], np.nan)


def _closes_por_dia(ativo: str, base: price_regions.Base) -> dict:
    """`price_regions.Base` só guarda (high, low, hora). O fechamento importa
    aqui — a pergunta é "se eu pagar ESTE preço, o mercado vai mais baixo?" —
    então recarrego só a coluna que falta, alinhada ao mesmo recorte de dia."""
    c = comum.carregar_candles(ativo)
    espec = price_regions.ESPEC[ativo]
    c = c.sort_values("datetime").reset_index(drop=True)
    c["dia"] = (c["datetime"] - pd.to_timedelta(espec["virada"], unit="m")).dt.normalize()
    return {d: g["close"].to_numpy() for d, g in c.groupby("dia")}


def montar_tabela(base: price_regions.Base, tf_min: int, ativo: str) -> pd.DataFrame:
    k60 = max(1, 60 // tf_min)
    closes = _closes_por_dia(ativo, base)
    linhas = []
    for dia in base.dias:
        H, L, horas = base.por_dia[dia]
        n = len(H)
        if n < MIN_RESTANTES + 2:
            continue
        C = closes.get(dia)
        if C is None or len(C) != n:
            continue
        B, adr = base.baseline[dia], base.adr[dia]
        tol = TOL_ADR * adr

        max_ate = np.maximum.accumulate(H)
        min_ate = np.minimum.accumulate(L)
        rng_ate = np.maximum(max_ate - min_ate, 1e-9)

        fmin60, fmax60 = _min_futuro(L, k60), _max_futuro(H, k60)
        fminR, fmaxR = _min_futuro(L, None), _max_futuro(H, None)

        restantes = n - 1 - np.arange(n)
        ok = restantes >= MIN_RESTANTES

        linhas.append(pd.DataFrame({
            "dia": dia,
            "ano": dia.year,
            "hora": horas,
            "dist": (C - B) / adr,
            "posicao": np.clip((C - min_ate) / rng_ate, 0, 1),
            "consumido": rng_ate / adr,
            "piso60": (fmin60 >= C - tol).astype(float),
            "teto60": (fmax60 <= C + tol).astype(float),
            "pisoR": (fminR >= C - tol).astype(float),
            "tetoR": (fmaxR <= C + tol).astype(float),
        })[ok])
    if not linhas:
        return pd.DataFrame()
    t = pd.concat(linhas, ignore_index=True).dropna()
    t["b_dist"] = pd.cut(t["dist"], BIN_DIST, labels=ROT_DIST, right=False)
    t["b_pos"] = pd.cut(t["posicao"], BIN_POS, labels=ROT_POS, right=False)
    t["b_cons"] = pd.cut(t["consumido"], BIN_CONS, labels=ROT_CONS, right=False)
    return t


# ===========================================================================
# Bootstrap em blocos por dia
# ===========================================================================

def _ic_blocos(t: pd.DataFrame, col: str, rng: np.random.Generator,
               n_rep: int = N_BOOT_DIAS) -> tuple[float, float]:
    """IC da taxa reamostrando DIAS inteiros. Barras do mesmo dia são
    correlacionadas; reamostrar barras soltas daria um IT falsamente estreito."""
    dias = t["dia"].to_numpy()
    y = t[col].to_numpy()
    unicos, inverso = np.unique(dias, return_inverse=True)
    if len(unicos) < 8:
        return (float("nan"), float("nan"))
    por_dia_soma = np.bincount(inverso, weights=y, minlength=len(unicos))
    por_dia_n = np.bincount(inverso, minlength=len(unicos))
    idx = rng.integers(0, len(unicos), size=(n_rep, len(unicos)))
    somas = por_dia_soma[idx].sum(axis=1)
    ns = por_dia_n[idx].sum(axis=1)
    taxas = np.divide(somas, ns, out=np.zeros_like(somas), where=ns > 0)
    return (float(np.percentile(taxas, 2.5)), float(np.percentile(taxas, 97.5)))


def mapa_vies(t: pd.DataFrame, eixo_a: str, eixo_b: str,
              rng: np.random.Generator, n_rep: int = N_BOOT_DIAS) -> list[dict]:
    """Viés direcional por célula: `P(piso60) − P(teto60)`.

    É a leitura que interessa, e as duas taxas sozinhas enganam: quando as
    DUAS são altas, o preço só está parado (comprimido), não barato. A
    diferença isola a direção — e como as duas vêm das mesmas barras, o ruído
    comum se cancela.

    IC pela reamostragem dos MESMOS dias nas duas taxas (bootstrap pareado em
    blocos), senão o IC da diferença sairia largo demais e conservador à toa.
    Só é reportado o que tem IC fora do zero.
    """
    out = []
    for (a, b), g in t.groupby([eixo_a, eixo_b], observed=True):
        if len(g) < MIN_N_CELULA:
            continue
        dias = g["dia"].to_numpy()
        unicos, inverso = np.unique(dias, return_inverse=True)
        if len(unicos) < 12:
            continue
        yp, yt = g["piso60"].to_numpy(), g["teto60"].to_numpy()
        sp = np.bincount(inverso, weights=yp, minlength=len(unicos))
        st = np.bincount(inverso, weights=yt, minlength=len(unicos))
        nn = np.bincount(inverso, minlength=len(unicos))
        idx = rng.integers(0, len(unicos), size=(n_rep, len(unicos)))
        ns = nn[idx].sum(axis=1)
        dif = (sp[idx].sum(axis=1) - st[idx].sum(axis=1)) / np.maximum(ns, 1)
        lo, hi = float(np.percentile(dif, 2.5)), float(np.percentile(dif, 97.5))
        vies = float(yp.mean() - yt.mean())
        out.append({
            "a": str(a), "b": str(b), "n": int(len(g)), "dias": int(len(unicos)),
            "vies": round(vies, 4), "ic_lo": round(lo, 4), "ic_hi": round(hi, 4),
            "piso": round(float(yp.mean()), 4), "teto": round(float(yt.mean()), 4),
            "significativo": bool(lo > 0 or hi < 0),
            "leitura": ("barato — tende a subir" if lo > 0 else
                        "caro — tende a cair" if hi < 0 else "sem direção clara"),
        })
    return sorted(out, key=lambda c: -c["vies"])


def mapa(t: pd.DataFrame, eixo_a: str, eixo_b: str, alvo: str,
         rng: np.random.Generator) -> list[dict]:
    base_taxa = float(t[alvo].mean())
    out = []
    for (a, b), g in t.groupby([eixo_a, eixo_b], observed=True):
        n = len(g)
        if n < MIN_N_CELULA:
            continue
        taxa = float(g[alvo].mean())
        lo, hi = _ic_blocos(g, alvo, rng)
        out.append({
            "a": str(a), "b": str(b), "n": int(n), "dias": int(g["dia"].nunique()),
            "taxa": round(taxa, 4), "lift": round(taxa / base_taxa, 3),
            "ic_lo": round(lo, 4), "ic_hi": round(hi, 4),
            "significativo": bool(lo > base_taxa or hi < base_taxa),
        })
    return out


# ===========================================================================
# Validação por ano (calibração fora da amostra)
# ===========================================================================

def calibracao(t: pd.DataFrame, alvo: str, eixos=("b_dist", "b_pos")) -> dict:
    """Aprende a taxa de cada célula nos anos anteriores, confere no último."""
    anos = sorted(t["ano"].unique())
    if len(anos) < 2:
        return {"ok": False, "motivo": "menos de 2 anos de base"}
    teste = anos[-1]
    tr = t[t["ano"] < teste]
    te = t[t["ano"] == teste]
    if len(tr) < 3000 or len(te) < 1000:
        return {"ok": False, "motivo": "amostra insuficiente pra separar treino/teste"}

    aprend = (tr.groupby(list(eixos), observed=True)[alvo]
                .agg(["mean", "count"]).rename(columns={"mean": "prev"}))
    aprend = aprend[aprend["count"] >= MIN_N_CELULA]["prev"]
    te = te.join(aprend, on=list(eixos))
    te = te.dropna(subset=["prev"])
    if len(te) < 500:
        return {"ok": False, "motivo": "poucas células com previsão no ano de teste"}

    # curva de calibração em decis da previsão
    te = te.copy()
    te["faixa"] = pd.qcut(te["prev"], 5, duplicates="drop")
    pontos = []
    for faixa, g in te.groupby("faixa", observed=True):
        pontos.append({"previsto": round(float(g["prev"].mean()), 4),
                       "realizado": round(float(g[alvo].mean()), 4),
                       "n": int(len(g))})
    erro = float(np.mean([abs(p["previsto"] - p["realizado"]) for p in pontos]))
    # correlação entre previsto e realizado nas faixas
    prev = np.array([p["previsto"] for p in pontos])
    real = np.array([p["realizado"] for p in pontos])
    return {
        "ok": True, "ano_teste": int(teste), "n_teste": int(len(te)),
        "pontos": pontos,
        "erro_medio_abs": round(erro, 4),
        "amplitude_prevista": round(float(prev.max() - prev.min()), 4),
        "amplitude_realizada": round(float(real.max() - real.min()), 4),
        "monotonico": bool(np.all(np.diff(real) >= -0.02)),
    }


# ===========================================================================
# Pipeline
# ===========================================================================

def rodar(ativo: str, tf: int) -> dict | None:
    base = price_regions.preparar(ativo, tf)
    if base is None:
        return None
    t = montar_tabela(base, tf, ativo)
    if t.empty:
        return None
    rng = np.random.default_rng(20260901)
    print(f"[mapa_extremo] {ativo}: {len(t):,} barras úteis em {t['dia'].nunique()} pregões")

    res = {
        "ativo": ativo, "tf": f"M{tf}", "periodo": base.periodo,
        "n_barras": int(len(t)), "n_dias": int(t["dia"].nunique()),
        "tol": f"{TOL_ADR:.2f}×ADR", "horizonte_curto": "60 min",
        "base_taxa": {a: round(float(t[a].mean()), 4)
                      for a in ("piso60", "teto60", "pisoR", "tetoR")},
    }
    for alvo in ("piso60", "teto60"):
        res[alvo] = {
            "dist_x_posicao": mapa(t, "b_dist", "b_pos", alvo, rng),
            "dist_x_hora": mapa(t, "b_dist", "hora", alvo, rng),
            "dist_x_consumido": mapa(t, "b_dist", "b_cons", alvo, rng),
            "calibracao": calibracao(t, alvo),
        }
        m = res[alvo]["dist_x_posicao"]
        if m:
            melhor = max(m, key=lambda c: c["lift"])
            print(f"[mapa_extremo] {ativo} {alvo}: base {res['base_taxa'][alvo]:.1%} · "
                  f"melhor célula {melhor['taxa']:.1%} (lift {melhor['lift']:.2f}) "
                  f"em [{melhor['a']} | {melhor['b']}]")
        c = res[alvo]["calibracao"]
        if c.get("ok"):
            print(f"[mapa_extremo] {ativo} {alvo}: calibração {c['ano_teste']} — "
                  f"erro médio {c['erro_medio_abs']:.3f}, "
                  f"amplitude prev {c['amplitude_prevista']:.3f} × real {c['amplitude_realizada']:.3f}")
        else:
            print(f"[mapa_extremo] {ativo} {alvo}: sem calibração ({c.get('motivo')})")

    # o mapa que interessa: viés direcional, com IC pareado
    res["vies"] = {
        "dist_x_posicao": mapa_vies(t, "b_dist", "b_pos", rng),
        "dist_x_hora": mapa_vies(t, "b_dist", "hora", rng),
    }
    sig = [c for c in res["vies"]["dist_x_posicao"] if c["significativo"]]
    res["vies_resumo"] = {
        "n_celulas": len(res["vies"]["dist_x_posicao"]),
        "n_significativas": len(sig),
        "baratas": [c for c in sig if c["vies"] > 0][:5],
        "caras": [c for c in sig if c["vies"] < 0][-5:],
    }
    print(f"[mapa_extremo] {ativo} viés: {len(sig)}/{len(res['vies']['dist_x_posicao'])} "
          f"células com direção estatisticamente clara")
    for c in sig[:2] + sig[-2:]:
        print(f"    {c['a']:>13} | {c['b']:<22} viés {c['vies']:+.3f} "
              f"IC[{c['ic_lo']:+.3f},{c['ic_hi']:+.3f}] n={c['n']} — {c['leitura']}")

    pd.DataFrame(res["vies"]["dist_x_posicao"]).to_csv(
        PASTA_SAIDA / f"mapa_extremo_{ativo}_vies.csv", index=False, encoding="utf-8")
    return res


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", type=int, default=5)
    ap.add_argument("--ativos", nargs="*", default=None)
    args = ap.parse_args()
    ativos = args.ativos or list(price_regions.ESPEC.keys())

    print("=" * 78)
    print("  MAPA DE EXTREMO DO DIA — onde o preço está barato/caro")
    print("=" * 78)
    todos = {}
    for a in ativos:
        try:
            r = rodar(a, args.tf)
            if r:
                todos[a] = r
        except Exception as e:
            import traceback
            print(f"[mapa_extremo] {a}: ERRO {e}")
            traceback.print_exc()
    if not todos:
        print("nenhum ativo com base.")
        return
    (PASTA_SAIDA / f"dataset_mapa_extremo_M{args.tf}.json").write_text(
        json.dumps(todos, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print(f"\nOK — dataset_mapa_extremo_M{args.tf}.json")


if __name__ == "__main__":
    main()
