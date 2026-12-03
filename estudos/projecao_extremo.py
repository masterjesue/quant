"""
O que desenhar na tela — projeção da região de interesse, atualizada no dia.

Fecha a série. O `perfil_regioes.py` deu o mapa ESTÁTICO (zonas em múltiplos de
ADR a partir do fechamento de ontem), validado por estabilidade entre anos e
entre ativos. O que falta pra virar indicador é a peça que o mapa estático não
tem: **ele não sabe que horas são nem quanto do dia já andou.** Às 15h de um dia
que já esticou 1,3 ADR, a "zona de desconto" lá embaixo é informação morta.

A PERGUNTA: dado o que já aconteceu hoje — quanto do ADR o dia já consumiu, que
horas são, e onde o preço está dentro do range do dia — **até onde o mínimo (e o
máximo) do dia ainda costuma se estender?**

O que se mede, por barra, e é tudo descrição de fato consumado:

    extensao_baixo = (mínima do RESTO do dia − mínima até agora) / ADR   [≤ 0]
    extensao_cima  = (máxima do RESTO do dia − máxima até agora) / ADR   [≥ 0]

E o que vai pra tela é a DISTRIBUIÇÃO dessas extensões, condicionada ao estado
do dia — em percentis, não em média:

    "em dias nesta situação, a mínima final ficou entre X e Y em 50% das vezes"

Isso é a mesma natureza de uma banda de Bollinger ou de um cone de projeção:
descreve a distribuição histórica, não promete retorno. A diferença pro
percentil de tempo (que o Jesué corretamente disse não ser indicador) é que
aqui a régua responde "quanto ainda falta", que é a informação que muda a
decisão de ONDE esperar o preço.

ANTI-LOOKAHEAD: `consumido`, `posicao` e `hora` são conhecidos na barra. O ADR
vem dos 14 pregões anteriores e a referência é o fechamento de D-1. O alvo é o
futuro do dia — e é exatamente por isso que o indicador mostra a distribuição
HISTÓRICA desse futuro, nunca um valor pontual pro dia de hoje.

VALIDAÇÃO: por ano (a distribuição condicional de um ano prevê a do outro?) e
por ativo. Percentis com bootstrap em blocos por dia.

READ-ONLY. Saída em `estudos/saida/`.

Uso:
    python estudos/projecao_extremo.py
    python estudos/projecao_extremo.py --ativos WIN WDO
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
import price_regions  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA

# estado do dia: quanto do ADR o range já consumiu
BIN_CONS = [0.0, 0.35, 0.60, 0.85, 1.15, 9.0]
ROT_CONS = ["< 0,35 ADR", "0,35–0,60", "0,60–0,85", "0,85–1,15", "> 1,15 ADR"]
# fração da sessão já decorrida
BIN_HORA = [0.0, 0.25, 0.50, 0.75, 1.01]
ROT_HORA = ["1º quarto", "2º quarto", "3º quarto", "4º quarto"]

PCTS = [10, 25, 50, 75, 90]
MIN_N = 150
N_BOOT = 800


def montar(ativo: str, tf: int = 5) -> pd.DataFrame:
    base = price_regions.preparar(ativo, tf)
    if base is None:
        return pd.DataFrame()
    c = comum.carregar_candles(ativo)
    espec = price_regions.ESPEC[ativo]
    c["dia"] = (c["datetime"] - pd.to_timedelta(espec["virada"], unit="m")).dt.normalize()
    por_dia = {d: g for d, g in c.groupby("dia")}

    linhas = []
    for dia in base.dias:
        g = por_dia.get(dia)
        if g is None or len(g) < 16:
            continue
        H = g["high"].to_numpy(); L = g["low"].to_numpy(); C = g["close"].to_numpy()
        n = len(H)
        adr = base.adr[dia]

        max_ate = np.maximum.accumulate(H)
        min_ate = np.minimum.accumulate(L)
        # extremos do RESTO do dia (a partir da próxima barra)
        max_resto = np.append(np.maximum.accumulate(H[::-1])[::-1][1:], np.nan)
        min_resto = np.append(np.minimum.accumulate(L[::-1])[::-1][1:], np.nan)

        rng_ate = np.maximum(max_ate - min_ate, 1e-9)
        frac_sessao = (np.arange(n) + 1) / n

        # o quanto o dia AINDA se estende, além do que já fez
        ext_baixo = np.minimum(min_resto - min_ate, 0.0) / adr      # ≤ 0
        ext_cima = np.maximum(max_resto - max_ate, 0.0) / adr       # ≥ 0

        ok = np.isfinite(ext_baixo) & np.isfinite(ext_cima)
        ok &= (np.arange(n) < n - 3)

        linhas.append(pd.DataFrame({
            "dia": dia, "ano": dia.year,
            "consumido": rng_ate / adr,
            "frac": frac_sessao,
            "posicao": np.clip((C - min_ate) / rng_ate, 0, 1),
            "ext_baixo": -ext_baixo,     # positivo = quanto ainda desce
            "ext_cima": ext_cima,
        })[ok])

    if not linhas:
        return pd.DataFrame()
    t = pd.concat(linhas, ignore_index=True)
    t["b_cons"] = pd.cut(t["consumido"], BIN_CONS, labels=ROT_CONS, right=False)
    t["b_hora"] = pd.cut(t["frac"], BIN_HORA, labels=ROT_HORA, right=False)
    return t.dropna(subset=["b_cons", "b_hora"])


def _pct_ic(v: np.ndarray, dias: np.ndarray, p: int, rng, n_rep=N_BOOT):
    """IC do percentil reamostrando DIAS inteiros."""
    u, inv = np.unique(dias, return_inverse=True)
    if len(u) < 10:
        return (float("nan"), float("nan"))
    por = [v[inv == i] for i in range(len(u))]
    saidas = []
    for _ in range(n_rep):
        pick = rng.integers(0, len(u), size=len(u))
        amostra = np.concatenate([por[i] for i in pick])
        saidas.append(np.percentile(amostra, p))
    return (float(np.percentile(saidas, 2.5)), float(np.percentile(saidas, 97.5)))


def tabela(t: pd.DataFrame, rng) -> list[dict]:
    out = []
    for (cons, hora), g in t.groupby(["b_cons", "b_hora"], observed=True):
        if len(g) < MIN_N:
            continue
        linha = {"consumido": str(cons), "hora": str(hora),
                 "n": int(len(g)), "dias": int(g["dia"].nunique())}
        for lado, col in (("baixo", "ext_baixo"), ("cima", "ext_cima")):
            v = g[col].to_numpy()
            # Na maioria das barras o extremo do dia JÁ foi feito, e a extensão
            # é zero por construção — por isso a mediana crua não informa nada.
            # O par que informa é: com que frequência ainda estende, e QUANTO
            # nos casos em que estende.
            estende = v > 0.05
            linha[lado] = {
                "p_estende": round(float(estende.mean()), 3),
                "n_estende": int(estende.sum()),
            }
            if estende.sum() >= 30:
                ve = v[estende]
                linha[lado].update({f"p{p}": round(float(np.percentile(ve, p)), 3)
                                    for p in PCTS})
                lo, hi = _pct_ic(ve, g["dia"].to_numpy()[estende], 50, rng)
                linha[lado]["p50_ic"] = [round(lo, 3), round(hi, 3)]
        out.append(linha)
    return out


def estabilidade(t: pd.DataFrame) -> dict:
    """A mediana condicional de um ano prevê a do outro?"""
    anos = sorted(t["ano"].unique())
    if len(anos) < 2:
        return {"ok": False}
    med = {}
    for a in anos:
        s = t[t["ano"] == a]
        if len(s) < 2000:
            continue
        d = s.groupby(["b_cons", "b_hora"], observed=True)["ext_baixo"].apply(
                lambda v: float((v > 0.05).mean()))
        med[a] = d
    if len(med) < 2:
        return {"ok": False}
    ks = sorted(med)
    pares = []
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            x, y = med[ks[i]].align(med[ks[j]], join="inner")
            if len(x) > 4:
                pares.append({"anos": f"{ks[i]}×{ks[j]}",
                              "corr": round(float(np.corrcoef(x, y)[0, 1]), 3)})
    return {"ok": True, "pares": pares,
            "corr_media": round(float(np.mean([p["corr"] for p in pares])), 3)} if pares else {"ok": False}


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
    print("  PROJEÇÃO DO EXTREMO — quanto o dia ainda costuma se estender")
    print("=" * 78)

    rng = np.random.default_rng(20260902)
    todos = {}
    for a in ativos:
        t = montar(a, args.tf)
        if t.empty or len(t) < 3000:
            print(f"[projecao] {a}: base insuficiente")
            continue
        tb = tabela(t, rng)
        est = estabilidade(t)
        todos[a] = {"ativo": a, "n_barras": int(len(t)),
                    "n_dias": int(t["dia"].nunique()), "tabela": tb,
                    "estabilidade": est}
        print(f"\n[{a}] {len(t):,} barras · {t['dia'].nunique()} pregões"
              + (f" · estabilidade entre anos {est['corr_media']:+.3f}"
                 if est.get("ok") else ""))
        print(f"    {'estado do dia':<32} {'ainda faz nova mín.':>19} {'se fizer, desce':>16} "
              f"{'nova máx.':>10} {'se fizer, sobe':>15}")
        for r in tb:
            if r["hora"] not in ("2º quarto", "3º quarto"):
                continue
            b, c = r["baixo"], r["cima"]
            est_txt = f"{r['consumido']} · {r['hora']}"
            print(f"    {est_txt:<32} {b['p_estende']*100:>17.0f}% "
                  f"{b.get('p50', float('nan')):>15.2f} (p90 {b.get('p90', float('nan')):.2f}) "
                  f"{c['p_estende']*100:>7.0f}% {c.get('p50', float('nan')):>13.2f}")

    if not todos:
        print("nada a reportar.")
        return
    (PASTA_SAIDA / f"dataset_projecao_extremo_M{args.tf}.json").write_text(
        json.dumps(todos, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    for a, r in todos.items():
        pd.json_normalize(r["tabela"]).to_csv(
            PASTA_SAIDA / f"projecao_extremo_{a}_M{args.tf}.csv", index=False, encoding="utf-8")
    print(f"\nOK — dataset_projecao_extremo_M{args.tf}.json + CSV por ativo")


if __name__ == "__main__":
    main()
