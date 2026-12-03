"""
Estudo 4 do `ROTEIRO_ESTUDOS_REGIOES.md` — confluência com o motor de features,
com decomposição de borda incremental (Estudo 2 junto, é a mesma máquina).

**A pergunta:** a região vira operável quando coincide com alguma coisa que o
motor de features já calcula? E **quanto cada ingrediente adiciona**?

Vem depois de dois resultados que estreitaram o problema:
  * `price_regions.py` — existe vantagem de reversão real, mas nenhum % é
    especial e a distância não discrimina.
  * `mapa_extremo.py` — posição sozinha (distância da referência + lugar no
    range do dia) NÃO diz barato/caro. Geometria pura não responde.

Logo: para de fatiar por distância, começa a fatiar por CONTEXTO. As regiões
são agrupadas (grid em ADR, os dois lados) e o corte passa a ser o estado do
mercado no momento do toque.

MÉTRICA: a mesma de `price_regions` — `vantagem = excursão de volta − excursão
de continuação`, em ATR do dia. Positiva = compensa operar a favor da volta.

ANTI-LOOKAHEAD: a entrada de referência é o **fechamento da barra do toque**, e
as features usadas são as DESSA barra — que só ficam conhecidas quando ela
fecha. Medir a partir do centro da banda usando o `tipo_candle` da mesma barra
seria vazamento de uma barra.

CONDIÇÕES (pré-registradas, e são só 5 de propósito — o Estudo 1 mostrou que
testar 178 células sem correção produz "significância" que se contradiz entre
ativos):
  1. `sr`        pivô imediato do lado certo a ≤ 0,25×ADR da região
  2. `gatilho`   candle de pin do lado certo (pin_vendedor em região de cima,
                 pin_comprador em região de baixo)
  3. `exaustao`  `fase_tendencia == 'exaustao'`
  4. `esticado`  range do dia já ≥ 0,8×ADR no momento do toque
  5. `primeiro`  é o 1º toque do dia naquela região

TESTE PRINCIPAL: **consistência de sinal entre ativos.** Foi isso — não o
p-valor — que denunciou o mapa do Estudo 1 como ruído. Uma condição só conta se
o sinal da vantagem se repete na maioria dos ativos.

`delta`/`vol_comprador`/`vol_vendedor` ficam FORA: 93% nulos (só há tick
recente), não dá pra estudar multi-ano.

READ-ONLY. Saída em `estudos/saida/`.

Uso:
    python estudos/confluencia.py
    python estudos/confluencia.py --ativos WIN WDO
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

GRID_K = [0.5, 0.75, 1.0, 1.25, 1.5]   # regiões, em múltiplos de ADR
BANDA = 0.10        # meia-largura da região, em ADR
SR_PERTO = 0.25     # "pivô perto da região", em ADR
ESTICADO = 0.80     # range do dia ≥ isto × ADR
MIN_N = 40          # amostra mínima pra reportar uma condição
N_BOOT = 1500

CONDICOES = ["sr", "gatilho", "exaustao", "esticado", "primeiro"]
ROTULOS = {
    "sr": "pivô de S/R junto da região (≤ 0,25×ADR)",
    "gatilho": "candle de pin a favor da volta",
    "exaustao": "fase de tendência = exaustão",
    "esticado": "dia já esticado (≥ 0,8×ADR)",
    "primeiro": "1º toque do dia naquela região",
}


# ===========================================================================
# Coleta dos toques, com contexto
# ===========================================================================

def _features_por_dia(ativo: str) -> dict:
    c = comum_carregar_completo(ativo)
    espec = price_regions.ESPEC[ativo]
    c["dia"] = (c["datetime"] - pd.to_timedelta(espec["virada"], unit="m")).dt.normalize()
    return {d: g.reset_index(drop=True) for d, g in c.groupby("dia")}


def comum_carregar_completo(ativo: str) -> pd.DataFrame:
    """Como `comum.carregar_candles`, mas mantendo as colunas de feature."""
    import persistencia
    c = persistencia.carregar_candles(ativo)
    cols = ["datetime", "open", "high", "low", "close"]
    for extra in ("tipo_candle", "fase_tendencia", "pivo_imediato_acima",
                  "pivo_imediato_abaixo"):
        if extra in c.columns:
            cols.append(extra)
    c = c[cols].copy()
    c["datetime"] = pd.to_datetime(c["datetime"])
    return c.sort_values("datetime").reset_index(drop=True)


def coletar(ativo: str, tf: int = 5) -> pd.DataFrame:
    base = price_regions.preparar(ativo, tf)
    if base is None:
        return pd.DataFrame()
    dias_feat = _features_por_dia(ativo)

    linhas = []
    for dia in base.dias:
        H, L, horas = base.por_dia[dia]
        g = dias_feat.get(dia)
        if g is None or len(g) != len(H):
            continue
        C = g["close"].to_numpy()
        n = len(H)
        B, adr = base.baseline[dia], base.adr[dia]
        meia = BANDA * adr
        perto = SR_PERTO * adr

        max_ate = np.maximum.accumulate(H)
        min_ate = np.minimum.accumulate(L)
        # excursões a partir do FECHAMENTO da barra do toque (sem lookahead)
        fut_max = np.append(np.maximum.accumulate(H[::-1])[::-1][1:], np.nan)
        fut_min = np.append(np.minimum.accumulate(L[::-1])[::-1][1:], np.nan)

        tipo = g.get("tipo_candle", pd.Series([None] * n)).to_numpy()
        fase = g.get("fase_tendencia", pd.Series([None] * n)).to_numpy()
        pv_ac = g.get("pivo_imediato_acima", pd.Series([np.nan] * n)).to_numpy()
        pv_ab = g.get("pivo_imediato_abaixo", pd.Series([np.nan] * n)).to_numpy()

        for k in GRID_K:
            for lado in (1, -1):
                Lc = B * (1 + lado * k * (adr / B))
                dentro = (H >= Lc - meia) & (L <= Lc + meia)
                # TOQUE = CHEGADA na banda, não "barra dentro da banda". Sem
                # isso, um preço que fica meia hora rondando a região vira 6
                # "toques" e a medição passa a ser dominada por quem está
                # parado ali dentro, não por quem acabou de chegar.
                chegada = dentro & ~np.concatenate(([False], dentro[:-1]))
                idx = np.where(chegada)[0]
                idx = idx[idx < n - 3]          # precisa sobrar barra pra medir
                if len(idx) == 0:
                    continue
                for ordem, i in enumerate(idx):
                    ref = C[i]
                    if lado == 1:      # região acima -> a volta é pra baixo
                        volta = (ref - fut_min[i]) / adr
                        alem = (fut_max[i] - ref) / adr
                        pin_ok = tipo[i] == "pin_vendedor"
                        pv = pv_ac[i]
                    else:
                        volta = (fut_max[i] - ref) / adr
                        alem = (ref - fut_min[i]) / adr
                        pin_ok = tipo[i] == "pin_comprador"
                        pv = pv_ab[i]
                    if not np.isfinite(volta) or not np.isfinite(alem):
                        continue
                    linhas.append({
                        "dia": dia, "ano": dia.year, "k": k, "lado": lado,
                        "hora": int(horas[i]),
                        "vantagem": max(volta, 0.0) - max(alem, 0.0),
                        "sr": bool(np.isfinite(pv) and abs(pv - Lc) <= perto),
                        "gatilho": bool(pin_ok),
                        "exaustao": bool(fase[i] == "exaustao"),
                        "esticado": bool((max_ate[i] - min_ate[i]) >= ESTICADO * adr),
                        "primeiro": ordem == 0,
                    })
    return pd.DataFrame(linhas)


# ===========================================================================
# Bootstrap em blocos por dia
# ===========================================================================

def _ic(df: pd.DataFrame, rng: np.random.Generator, n_rep=N_BOOT):
    if len(df) < 10:
        return (float("nan"), float("nan"))
    dias = df["dia"].to_numpy()
    v = df["vantagem"].to_numpy()
    u, inv = np.unique(dias, return_inverse=True)
    if len(u) < 8:
        return (float("nan"), float("nan"))
    soma = np.bincount(inv, weights=v, minlength=len(u))
    cnt = np.bincount(inv, minlength=len(u))
    idx = rng.integers(0, len(u), size=(n_rep, len(u)))
    m = soma[idx].sum(axis=1) / np.maximum(cnt[idx].sum(axis=1), 1)
    return (float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5)))


def _linha(df: pd.DataFrame, rotulo: str, rng) -> dict:
    lo, hi = _ic(df, rng)
    return {"rotulo": rotulo, "n": int(len(df)), "dias": int(df["dia"].nunique()),
            "vantagem": round(float(df["vantagem"].mean()), 4),
            "ic_lo": round(lo, 4), "ic_hi": round(hi, 4),
            "positivo": bool(lo > 0), "negativo": bool(hi < 0)}


def analisar(t: pd.DataFrame, rng: np.random.Generator) -> dict:
    base = _linha(t, "todos os toques (linha de base)", rng)

    # marginal: cada condição sozinha, contra o complemento
    marginal = []
    for c in CONDICOES:
        com, sem = t[t[c]], t[~t[c]]
        if len(com) < MIN_N:
            marginal.append({"condicao": c, "rotulo": ROTULOS[c],
                             "n": int(len(com)), "nota": "amostra insuficiente"})
            continue
        a, b = _linha(com, ROTULOS[c], rng), _linha(sem, "sem", rng)
        marginal.append({"condicao": c, "rotulo": ROTULOS[c],
                         "com": a, "sem": b,
                         "ganho": round(a["vantagem"] - b["vantagem"], 4)})

    # incremental: acumula na ordem do ganho marginal
    ordem = sorted([m for m in marginal if "ganho" in m],
                   key=lambda m: -m["ganho"])
    incremental, mask, usadas = [base], pd.Series(True, index=t.index), []
    for m in ordem:
        c = m["condicao"]
        nova = mask & t[c]
        if nova.sum() < MIN_N:
            incremental.append({"rotulo": f"+ {ROTULOS[c]}", "n": int(nova.sum()),
                                "nota": "amostra insuficiente — parou aqui"})
            break
        mask = nova
        usadas.append(c)
        incremental.append({**_linha(t[mask], f"+ {ROTULOS[c]}", rng),
                            "condicoes": list(usadas)})
    return {"base": base, "marginal": marginal, "incremental": incremental}


# ===========================================================================
# Pipeline
# ===========================================================================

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
    print("  CONFLUÊNCIA — quanto cada ingrediente adiciona à região")
    print("=" * 78)

    rng = np.random.default_rng(20260901)
    todos = {}
    for a in ativos:
        try:
            t = coletar(a, args.tf)
        except Exception as e:
            print(f"[confluencia] {a}: ERRO {e}")
            continue
        if t.empty or len(t) < 200:
            print(f"[confluencia] {a}: toques insuficientes ({len(t)})")
            continue
        r = analisar(t, rng)
        todos[a] = r
        b = r["base"]
        print(f"\n[{a}] {b['n']} toques em {b['dias']} pregões · "
              f"base {b['vantagem']:+.3f} ATR IC[{b['ic_lo']:+.3f},{b['ic_hi']:+.3f}]")
        for m in r["marginal"]:
            if "ganho" not in m:
                print(f"    {m['rotulo']:<42} — {m.get('nota')}")
                continue
            c = m["com"]
            marca = "SIM" if c["positivo"] else ("NEG" if c["negativo"] else " · ")
            print(f"  {marca} {m['rotulo']:<42} {c['vantagem']:+.3f} "
                  f"IC[{c['ic_lo']:+.3f},{c['ic_hi']:+.3f}] n={c['n']:<5} "
                  f"ganho {m['ganho']:+.3f}")

    if not todos:
        print("nada a reportar.")
        return

    # ---- o teste que decide: o sinal se repete entre ativos? ----
    print("\n" + "=" * 78)
    print("  CONSISTÊNCIA ENTRE ATIVOS (o teste que separa sinal de ruído)")
    print("=" * 78)
    consist = {}
    for c in CONDICOES:
        ganhos = {}
        for a, r in todos.items():
            m = next((m for m in r["marginal"] if m["condicao"] == c and "ganho" in m), None)
            if m:
                ganhos[a] = m["ganho"]
        if not ganhos:
            continue
        pos = sum(1 for g in ganhos.values() if g > 0)
        consist[c] = {"ganhos": ganhos, "positivos": pos, "de": len(ganhos),
                      "ganho_medio": round(float(np.mean(list(ganhos.values()))), 4)}
        det = "  ".join(f"{a} {g:+.3f}" for a, g in ganhos.items())
        veredito = ("CONSISTENTE" if pos == len(ganhos) or pos == 0
                    else "misto" if abs(pos - len(ganhos) / 2) > len(ganhos) * 0.2
                    else "INCONSISTENTE")
        print(f"  {ROTULOS[c]:<42} {pos}/{len(ganhos)} positivos · "
              f"média {consist[c]['ganho_medio']:+.3f}  [{veredito}]")
        print(f"      {det}")

    (PASTA_SAIDA / f"dataset_confluencia_M{args.tf}.json").write_text(
        json.dumps({"por_ativo": todos, "consistencia": consist},
                   ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print(f"\nOK — dataset_confluencia_M{args.tf}.json")


if __name__ == "__main__":
    main()
