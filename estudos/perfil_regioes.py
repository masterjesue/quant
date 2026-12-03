"""
Perfil de regiões — onde o preço está BARATO e onde está CARO.

É um estudo de CONTEXTO, não de sinal. Não simula trade, não tem gatilho, não
tem stop nem alvo, e não tenta prever retorno. A pergunta é a de um mapa:

    dada a referência do dia (fechamento de ontem), quais faixas de preço são
    "caras" e quais são "baratas" — no sentido de que o mercado raramente
    aceita negociar ali?

Os estudos anteriores erraram o alvo porque perguntavam "se eu entrar aqui, dá
lucro?" (`price_regions`, `confluencia`) ou "isto vai ser o fundo?"
(`mapa_extremo`). As duas são perguntas de PREVISÃO. "Barato" não é previsão —
é uma afirmação sobre onde o preço está na distribuição, do mesmo tipo que
"acima da Value Area" ou "2 desvios acima da VWAP".

MEDIDAS, todas descritivas, por faixa de 0,1×ADR de distância da referência:

  1. `freq_visita`   % dos pregões em que o preço negocia nessa faixa
  2. `tempo_medio`   % do pregão gasto nessa faixa (ACEITAÇÃO — o coração da
                     ideia: preço que o mercado aceita é preço onde ele fica;
                     preço "caro" ou "barato" é atravessado depressa)
  3. `p_fundo`       % dos pregões em que o MÍNIMO do dia cai nessa faixa
  4. `p_topo`        % dos pregões em que o MÁXIMO do dia cai nessa faixa
  5. `p_fecha`       % dos pregões em que o FECHAMENTO cai nessa faixa
  6. `percentil`     posição da faixa na distribuição empírica de todos os preços
  7. `volta_baseline` dos pregões que alcançaram a faixa, % que fechou do outro
                     lado da referência (rejeição do preço, medida em fato
                     consumado — não é promessa de trade)

VALIDAÇÃO de um mapa descritivo NÃO é walk-forward de lucro — é ESTABILIDADE:
  * o perfil de cada ano se parece com o dos outros? (correlação entre anos)
  * normalizado por ADR, o perfil de WIN se parece com o de XAUUSD? Se sim, é
    regularidade de estrutura de mercado, e é o achado mais forte possível aqui.
IC por bootstrap em blocos por dia (barras do mesmo dia não são independentes).

ANTI-LOOKAHEAD: baseline = fechamento de D-1; ADR = média das amplitudes dos 14
pregões ANTERIORES. O que é descrito dentro do dia (onde o fundo se formou) é
fato histórico consumado — é descrição, não previsão, e o mapa é lido como
"historicamente o fundo cai aqui em X% dos pregões".

READ-ONLY. Saída em `estudos/saida/`.

Uso:
    python estudos/perfil_regioes.py
    python estudos/perfil_regioes.py --ativos WIN WDO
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

PASSO = 0.10                     # largura da faixa, em ADR
LIM = 2.5                        # mapa de −2,5 a +2,5 ADR
BORDAS = np.round(np.arange(-LIM, LIM + PASSO / 2, PASSO), 3)
CENTROS = np.round((BORDAS[:-1] + BORDAS[1:]) / 2, 3)
N_BOOT = 1000


# ===========================================================================
# Coleta — uma passada por dia, tudo vetorizado
# ===========================================================================

def coletar(ativo: str, tf: int = 5) -> dict | None:
    base = price_regions.preparar(ativo, tf)
    if base is None:
        return None
    c = comum.carregar_candles(ativo)
    espec = price_regions.ESPEC[ativo]
    c["dia"] = (c["datetime"] - pd.to_timedelta(espec["virada"], unit="m")).dt.normalize()
    por_dia = {d: g for d, g in c.groupby("dia")}

    nb = len(CENTROS)
    # matrizes dia × faixa
    dias, anos = [], []
    M_tempo, M_visita = [], []
    M_fundo, M_topo, M_fecha = [], [], []
    M_volta = []

    for dia in base.dias:
        g = por_dia.get(dia)
        if g is None or len(g) < 12:
            continue
        H = g["high"].to_numpy(); L = g["low"].to_numpy(); C = g["close"].to_numpy()
        B, adr = base.baseline[dia], base.adr[dia]

        # cada barra ocupa a faixa do seu preço médio; para "tempo na faixa"
        # isso é bom o bastante em M5 e evita distribuir a barra entre faixas
        z = ((H + L) / 2 - B) / adr
        idx = np.digitize(z, BORDAS) - 1
        val = (idx >= 0) & (idx < nb)

        tempo = np.bincount(idx[val], minlength=nb).astype(float)
        tempo = tempo / max(tempo.sum(), 1)          # fração do pregão
        visita = (tempo > 0).astype(float)

        def faixa_de(preco):
            zz = (preco - B) / adr
            i = int(np.digitize([zz], BORDAS)[0]) - 1
            return i if 0 <= i < nb else None

        fundo = np.zeros(nb); topo = np.zeros(nb); fecha = np.zeros(nb)
        i = faixa_de(L.min())
        if i is not None:
            fundo[i] = 1.0
        i = faixa_de(H.max())
        if i is not None:
            topo[i] = 1.0
        i = faixa_de(C[-1])
        if i is not None:
            fecha[i] = 1.0

        # dos pregões que alcançaram a faixa, fechou do outro lado da referência?
        fech_rel = (C[-1] - B) / adr
        volta = np.full(nb, np.nan)
        alcancou = visita > 0
        # faixa acima da referência -> "voltou" = fechou abaixo dela, e vice-versa
        acima = CENTROS > 0
        volta[alcancou & acima] = 1.0 if fech_rel < 0 else 0.0
        volta[alcancou & ~acima] = 1.0 if fech_rel > 0 else 0.0

        dias.append(dia); anos.append(dia.year)
        M_tempo.append(tempo); M_visita.append(visita)
        M_fundo.append(fundo); M_topo.append(topo); M_fecha.append(fecha)
        M_volta.append(volta)

    if not dias:
        return None
    return {
        "ativo": ativo, "dias": dias, "anos": np.array(anos),
        "periodo": (str(dias[0].date()), str(dias[-1].date())),
        "tempo": np.array(M_tempo), "visita": np.array(M_visita),
        "fundo": np.array(M_fundo), "topo": np.array(M_topo),
        "fecha": np.array(M_fecha), "volta": np.array(M_volta),
    }


# ===========================================================================
# Agregação + IC por bootstrap em blocos por dia
# ===========================================================================

def _ic_col(M: np.ndarray, rng: np.random.Generator, n_rep=N_BOOT):
    """M é dia × faixa. Reamostra DIAS inteiros; devolve (lo, hi) por faixa."""
    n = M.shape[0]
    idx = rng.integers(0, n, size=(n_rep, n))
    amostras = np.nanmean(M[idx], axis=1)          # n_rep × faixa
    return (np.nanpercentile(amostras, 2.5, axis=0),
            np.nanpercentile(amostras, 97.5, axis=0))


def perfil(d: dict, rng: np.random.Generator) -> list[dict]:
    tempo = d["tempo"].mean(axis=0)
    visita = d["visita"].mean(axis=0)
    fundo = d["fundo"].mean(axis=0)
    topo = d["topo"].mean(axis=0)
    fecha = d["fecha"].mean(axis=0)
    with np.errstate(invalid="ignore"):
        volta = np.nanmean(d["volta"], axis=0)
    lo_t, hi_t = _ic_col(d["tempo"], rng)
    lo_f, hi_f = _ic_col(d["fundo"], rng)
    lo_p, hi_p = _ic_col(d["topo"], rng)

    # percentil empírico: fração do tempo total gasto ABAIXO da faixa
    acum = np.cumsum(tempo) / max(tempo.sum(), 1e-9)

    linhas = []
    for i, ctr in enumerate(CENTROS):
        linhas.append({
            "faixa": float(ctr),
            "rotulo": f"{ctr:+.2f}×ADR",
            "tempo": round(float(tempo[i]), 5),
            "tempo_ic": [round(float(lo_t[i]), 5), round(float(hi_t[i]), 5)],
            "visita": round(float(visita[i]), 4),
            "p_fundo": round(float(fundo[i]), 4),
            "p_fundo_ic": [round(float(lo_f[i]), 4), round(float(hi_f[i]), 4)],
            "p_topo": round(float(topo[i]), 4),
            "p_topo_ic": [round(float(lo_p[i]), 4), round(float(hi_p[i]), 4)],
            "p_fecha": round(float(fecha[i]), 4),
            "percentil": round(float(acum[i]), 4),
            "volta_baseline": (round(float(volta[i]), 4)
                               if np.isfinite(volta[i]) else None),
        })
    return linhas


def estabilidade_anos(d: dict, campo: str = "tempo") -> dict:
    """O perfil de um ano se parece com o dos outros? Correlação entre os
    vetores anuais — é a validação certa pra um mapa descritivo."""
    M, anos = d[campo], d["anos"]
    uniq = sorted(set(anos.tolist()))
    perfis = {}
    for a in uniq:
        sel = anos == a
        if sel.sum() < 40:
            continue
        perfis[a] = np.nanmean(M[sel], axis=0)
    if len(perfis) < 2:
        return {"ok": False, "motivo": "menos de 2 anos com base suficiente"}
    chaves = sorted(perfis)
    pares = []
    for i in range(len(chaves)):
        for j in range(i + 1, len(chaves)):
            x, y = perfis[chaves[i]], perfis[chaves[j]]
            ok = np.isfinite(x) & np.isfinite(y)
            if ok.sum() > 5:
                pares.append({"anos": f"{chaves[i]}×{chaves[j]}",
                              "corr": round(float(np.corrcoef(x[ok], y[ok])[0, 1]), 3)})
    return {"ok": True, "anos": [int(a) for a in chaves], "pares": pares,
            "corr_media": round(float(np.mean([p["corr"] for p in pares])), 3)}


def resumo_regioes(linhas: list[dict]) -> dict:
    """Traduz o perfil em faixas nomeáveis, que é o que vai pro gráfico."""
    df = pd.DataFrame(linhas)
    tot = df["tempo"].sum()
    # o "miolo" = faixas que acumulam 70% do tempo, crescendo do pico pra fora
    ordem = df.sort_values("tempo", ascending=False)
    acum, miolo = 0.0, []
    for r in ordem.itertuples():
        miolo.append(r.faixa); acum += r.tempo
        if acum >= 0.70 * tot:
            break
    return {
        "miolo_de": float(min(miolo)), "miolo_ate": float(max(miolo)),
        "tempo_no_miolo": round(float(acum / tot), 3),
        "faixa_pico": float(df.loc[df["tempo"].idxmax(), "faixa"]),
        "fundo_moda": float(df.loc[df["p_fundo"].idxmax(), "faixa"]),
        "topo_moda": float(df.loc[df["p_topo"].idxmax(), "faixa"]),
        # onde 80% dos fundos/topos do dia se acumulam
        "fundo_p10": float(np.interp(0.10, df["p_fundo"].cumsum() / df["p_fundo"].sum(), df["faixa"])),
        "fundo_p90": float(np.interp(0.90, df["p_fundo"].cumsum() / df["p_fundo"].sum(), df["faixa"])),
        "topo_p10": float(np.interp(0.10, df["p_topo"].cumsum() / df["p_topo"].sum(), df["faixa"])),
        "topo_p90": float(np.interp(0.90, df["p_topo"].cumsum() / df["p_topo"].sum(), df["faixa"])),
    }


# ===========================================================================
# Main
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
    print("  PERFIL DE REGIÕES — onde o preço é aceito, onde é atravessado")
    print("=" * 78)

    rng = np.random.default_rng(20260901)
    todos, perfis_norm = {}, {}
    for a in ativos:
        d = coletar(a, args.tf)
        if d is None:
            print(f"[perfil] {a}: sem base")
            continue
        linhas = perfil(d, rng)
        est = estabilidade_anos(d)
        res = resumo_regioes(linhas)
        todos[a] = {"ativo": a, "periodo": d["periodo"], "n_dias": len(d["dias"]),
                    "perfil": linhas, "estabilidade": est, "resumo": res}
        perfis_norm[a] = np.array([l["tempo"] for l in linhas])

        print(f"\n[{a}] {len(d['dias'])} pregões · {d['periodo'][0]} a {d['periodo'][1]}")
        print(f"   miolo (70% do tempo): {res['miolo_de']:+.2f} a {res['miolo_ate']:+.2f} ×ADR")
        print(f"   fundo do dia se forma tipicamente em {res['fundo_moda']:+.2f} ×ADR "
              f"(80% entre {res['fundo_p10']:+.2f} e {res['fundo_p90']:+.2f})")
        print(f"   topo  do dia se forma tipicamente em {res['topo_moda']:+.2f} ×ADR "
              f"(80% entre {res['topo_p10']:+.2f} e {res['topo_p90']:+.2f})")
        if est.get("ok"):
            print(f"   estabilidade entre anos: correlação média {est['corr_media']:+.3f} "
                  f"({len(est['anos'])} anos)")

    # o teste mais forte: o perfil normalizado por ADR é o mesmo entre ativos?
    if len(perfis_norm) >= 2:
        print("\n" + "=" * 78)
        print("  MESMO PERFIL ENTRE ATIVOS? (normalizado por ADR)")
        print("=" * 78)
        nomes = list(perfis_norm)
        pares = []
        for i in range(len(nomes)):
            for j in range(i + 1, len(nomes)):
                x, y = perfis_norm[nomes[i]], perfis_norm[nomes[j]]
                ok = np.isfinite(x) & np.isfinite(y)
                cr = float(np.corrcoef(x[ok], y[ok])[0, 1])
                pares.append({"par": f"{nomes[i]}×{nomes[j]}", "corr": round(cr, 3)})
        for p in sorted(pares, key=lambda p: -p["corr"]):
            print(f"   {p['par']:<20} {p['corr']:+.3f}")
        media = float(np.mean([p["corr"] for p in pares]))
        print(f"\n   correlação média entre ativos: {media:+.3f}")
        todos["_entre_ativos"] = {"pares": pares, "corr_media": round(media, 3)}

    (PASTA_SAIDA / f"dataset_perfil_regioes_M{args.tf}.json").write_text(
        json.dumps(todos, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    for a, r in todos.items():
        if a.startswith("_"):
            continue
        pd.DataFrame(r["perfil"]).to_csv(
            PASTA_SAIDA / f"perfil_regioes_{a}_M{args.tf}.csv", index=False, encoding="utf-8")
    print(f"\nOK — dataset_perfil_regioes_M{args.tf}.json + CSV por ativo")


if __name__ == "__main__":
    main()
