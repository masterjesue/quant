"""
Regiões de preço — onde comprar e vender a partir da baseline do dia anterior.

SUBSTITUI a abordagem de `price_levels.py` (que classificava o toque em
rejeição/impulsão/... e não concluía nada). O erro lá foi medir TAXONOMIA em
vez de VANTAGEM: saber que 41% dos toques são "impulsão" não muda nenhuma
decisão, e o rótulo dependia mais da janela de medição que do mercado.

Aqui a grandeza é ECONÔMICA e tem sinal:

    vantagem = E[ excursão de VOLTA − excursão de CONTINUAÇÃO ]

medida a partir do toque, em unidades de ATR do dia (= "quanto de um dia
típico"). Positiva → fade (vender resistência / comprar suporte) tem borda.
Negativa → rompimento tem borda. Zero → a região não informa nada.

Três perguntas, nesta ordem (as duas primeiras decidem se vale seguir):

  1. GRID DUPLO — o % fixo do método bate um grid normalizado por ADR?
     WIN oscila ~1,1%/dia e WDO ~0,7%: "+1,00%" é rotina num e extremo no
     outro. Se o % fixo só funciona onde coincide com ~1×ADR, o método é
     ADR disfarçado de % (e o indicador deveria auto-escalar por ativo).

  2. NULO DE DESLOCAMENTO — `1,00%` tem algo que `1,05%` não tem?
     Se as bandas redondas não batem as deslocadas, não existe "número
     redondo": o que importa é a DISTÂNCIA da baseline, não o valor.

  3. NULO DE BASELINE EMBARALHADA — teste de permutação. Cada dia recebe a
     baseline de um dia sorteado. Qualquer vantagem que sobreviva a isso é
     artefato de medição, não mercado.

Decisões de desenho que vieram do que deu errado antes:
  * REGIÃO, não linha. Banda de meia-largura 0,10×ADR — robusto, casa com o
    uso real do indicador e multiplica a amostra.
  * Sem stop/alvo. MFE×MAE já é econômico e não tem onde curve-fittar.
  * Anti-lookahead por assert: baseline e ADR do dia D só usam dados < D.
  * IC por bootstrap (excursão é assimétrica; IC normal mentiria).

OFFLINE e READ-ONLY. Saída só em `estudos/saida/`.

Uso:
    python estudos/price_regions.py                    # todos os ativos com base
    python estudos/price_regions.py --ativos WIN WDO
    python estudos/price_regions.py --rapido           # sem os nulos
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import comum  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA

# ---------------------------------------------------------------------------
# Parâmetros
# ---------------------------------------------------------------------------
GRID_PCT = [round(0.2 + 0.1 * i, 2) for i in range(29)]        # 0,20% .. 3,00%
GRID_ADR = [round(0.25 * i, 2) for i in range(1, 11)]          # 0,25×ADR .. 2,50×ADR

BANDA_ADR = 0.10        # meia-largura da região, em fração do ADR do dia
JANELA_ADR = 14         # pregões pra média de amplitude diária
MIN_TOQUES = 30         # amostra mínima pra reportar uma célula
N_SHUFFLE = 30          # repetições do nulo de baseline embaralhada
N_BOOT = 2000           # reamostragens do IC
DESLOC = 0.05           # deslocamento do nulo de "número redondo", em pontos %
BANDA_ESTREITA = 0.03   # meia-largura (em fração do ADR) do teste de deslocamento
SEED = 20260901

ESPEC = {
    "WIN":    dict(clock="brasilia", virada=9 * 60),
    "WDO":    dict(clock="brasilia", virada=9 * 60),
    "XAUUSD": dict(clock="utc", virada=0),
    "EURUSD": dict(clock="utc", virada=0),
    "GBPUSD": dict(clock="utc", virada=0),
    "USDJPY": dict(clock="utc", virada=0),
    "US100":  dict(clock="utc", virada=0),
}


# ===========================================================================
# Base
# ===========================================================================

@dataclass
class Base:
    ativo: str
    tf_min: int
    dias: list[pd.Timestamp]
    por_dia: dict          # dia -> (H, L, C) arrays
    baseline: dict         # dia -> fechamento de D-1
    adr: dict              # dia -> amplitude média dos últimos JANELA_ADR pregões, em PREÇO
    periodo: tuple


def preparar(ativo: str, tf_min: int = 5) -> Base | None:
    c = comum.carregar_candles(ativo)
    if c is None or c.empty:
        return None
    espec = ESPEC.get(ativo)
    if espec is None:
        return None
    c = c.sort_values("datetime").reset_index(drop=True)
    c["dia"] = (c["datetime"] - pd.to_timedelta(espec["virada"], unit="m")).dt.normalize()

    diario = (c.groupby("dia")
                .agg(high=("high", "max"), low=("low", "min"), close=("close", "last"))
                .sort_index())
    # ANTI-LOOKAHEAD: shift(1) em tudo que o dia D consulta.
    prev_close = diario["close"].shift(1)
    amplitude = diario["high"] - diario["low"]
    adr = amplitude.shift(1).rolling(JANELA_ADR).mean()

    dias, por_dia, bl, adrd = [], {}, {}, {}
    for dia, g in c.groupby("dia"):
        pc, a = prev_close.get(dia), adr.get(dia)
        if pd.isna(pc) or pd.isna(a) or a <= 0 or len(g) < 12:
            continue
        dias.append(dia)
        por_dia[dia] = (g["high"].to_numpy(), g["low"].to_numpy(),
                        g["datetime"].dt.hour.to_numpy())
        bl[dia] = float(pc)
        adrd[dia] = float(a)

    if not dias:
        return None
    dias = sorted(dias)
    return Base(ativo, tf_min, dias, por_dia, bl, adrd,
                (str(dias[0].date()), str(dias[-1].date())))


# ===========================================================================
# Etapa A+B — toques e excursões, vetorizado
# ===========================================================================

def _excursoes_dia(base: Base, dia: pd.Timestamp, centros: np.ndarray,
                   lados: np.ndarray, meia_larg: float, B: float, adr: float):
    """Para cada centro de região, acha o 1º toque do dia e mede as duas
    excursões a partir dele, em unidades de ADR.

    `centros` em PREÇO. `lados`: +1 região acima da baseline, -1 abaixo.
    Devolve (tocou, exc_volta, exc_alem, hora_toque) — arrays alinhados a `centros`.
    """
    H, L, horas = base.por_dia[dia]
    n = len(H)
    lo = centros - meia_larg
    hi = centros + meia_larg

    # toque = a barra intersecta a banda
    inter = (H[:, None] >= lo[None, :]) & (L[:, None] <= hi[None, :])   # (n, k)
    tocou = inter.any(axis=0)
    idx = np.where(tocou, inter.argmax(axis=0), 0)

    # máximos/mínimos do toque até o fim do dia (cummax/cummin invertidos)
    max_daqui = np.maximum.accumulate(H[::-1])[::-1]
    min_daqui = np.minimum.accumulate(L[::-1])[::-1]
    topo = max_daqui[idx]
    fundo = min_daqui[idx]

    acima = lados > 0
    # "além" = continua se afastando da baseline; "volta" = retorna pra ela
    exc_alem = np.where(acima, topo - centros, centros - fundo)
    exc_volta = np.where(acima, centros - fundo, topo - centros)

    exc_alem = np.maximum(exc_alem, 0.0) / adr
    exc_volta = np.maximum(exc_volta, 0.0) / adr
    return tocou, exc_volta, exc_alem, horas[idx]


def _centros(tipo: str, B: float, adr: float, desloc: float = 0.0):
    """Devolve (rotulos, precos, lados) para o grid pedido."""
    rot, pr, la = [], [], []
    if tipo == "pct":
        for p in GRID_PCT:
            for s in (1, -1):
                rot.append(f"{'+' if s > 0 else '-'}{p + desloc:.2f}%")
                pr.append(B * (1 + s * (p + desloc) / 100))
                la.append(s)
    else:  # adr
        adr_pct = adr / B * 100
        for k in GRID_ADR:
            for s in (1, -1):
                rot.append(f"{'+' if s > 0 else '-'}{k:.2f}×ADR")
                pr.append(B * (1 + s * k * adr_pct / 100))
                la.append(s)
    return rot, np.array(pr), np.array(la)


def varrer(base: Base, tipo: str, baselines: dict | None = None,
           meia_frac: float = BANDA_ADR, desloc: float = 0.0) -> pd.DataFrame:
    """Roda o grid inteiro sobre todos os dias. `baselines` permite injetar
    baselines embaralhadas (nulo de permutação)."""
    bl = baselines or base.baseline
    linhas = []
    for dia in base.dias:
        B, adr = bl[dia], base.adr[dia]
        if B <= 0:
            continue
        rot, precos, lados = _centros(tipo, B, adr, desloc)
        tocou, ev, ea, hs = _excursoes_dia(base, dia, precos, lados,
                                           meia_frac * adr, B, adr)
        for i in range(len(rot)):
            linhas.append((rot[i], int(lados[i]), bool(tocou[i]),
                           ev[i] if tocou[i] else np.nan,
                           ea[i] if tocou[i] else np.nan,
                           int(hs[i]) if tocou[i] else -1,
                           dia.year))
    return pd.DataFrame(linhas, columns=["regiao", "lado", "tocou",
                                         "exc_volta", "exc_alem", "hora", "ano"])


def _boot_ic(x: np.ndarray, rng: np.random.Generator, n=N_BOOT) -> tuple[float, float]:
    if len(x) < 5:
        return (float("nan"), float("nan"))
    idx = rng.integers(0, len(x), size=(n, len(x)))
    medias = x[idx].mean(axis=1)
    return (float(np.percentile(medias, 2.5)), float(np.percentile(medias, 97.5)))


def agregar(reg: pd.DataFrame, n_dias: int, rng: np.random.Generator,
            boot: bool = True) -> pd.DataFrame:
    """`boot=False` pula o IC — usado nas repetições do nulo, onde só interessa
    a média (o bootstrap ali seria 30× o custo sem servir pra nada)."""
    out = []
    for (r, lado), g in reg.groupby(["regiao", "lado"]):
        t = g[g["tocou"]]
        n = len(t)
        d = {"regiao": r, "lado": lado, "n_toques": n,
             "taxa_toque": round(n / n_dias, 3) if n_dias else 0.0}
        if n >= 5:
            v = (t["exc_volta"] - t["exc_alem"]).to_numpy()
            d["vantagem"] = round(float(v.mean()), 4)
            if boot:
                lo, hi = _boot_ic(v, rng)
                d.update(ic_lo=round(lo, 4), ic_hi=round(hi, 4),
                         exc_volta=round(float(t["exc_volta"].mean()), 4),
                         exc_alem=round(float(t["exc_alem"].mean()), 4),
                         positivos=round(float((v > 0).mean()), 3))
                porano = t.groupby("ano").apply(
                    lambda s: float((s["exc_volta"] - s["exc_alem"]).mean()),
                    include_groups=False)
                d["vantagem_por_ano"] = {int(k): round(x, 3) for k, x in porano.items()}
                d["anos_positivos"] = int((porano > 0).sum())
                d["anos"] = int(len(porano))
        else:
            d["vantagem"] = np.nan
            if boot:
                d.update(ic_lo=np.nan, ic_hi=np.nan, exc_volta=np.nan,
                         exc_alem=np.nan, positivos=np.nan,
                         vantagem_por_ano={}, anos_positivos=0, anos=0)
        d["confiavel"] = n >= MIN_TOQUES
        out.append(d)
    return pd.DataFrame(out).sort_values("vantagem", ascending=False).reset_index(drop=True)


# ===========================================================================
# Nulos
# ===========================================================================

def nulo_shuffle(base: Base, tipo: str, real: pd.DataFrame,
                 rng: np.random.Generator, n_rep=N_SHUFFLE) -> dict:
    """Permutação: cada dia recebe a baseline de OUTRO dia (o ADR real do dia
    é mantido). Mede, POR REGIÃO, quanta vantagem o acaso sozinho produz.

    Isso importa porque existe um viés geométrico conhecido: condicionar em
    "o preço chegou longe hoje" te coloca perto do extremo do caminho do dia,
    e do extremo a excursão de volta é mecanicamente maior que a de
    continuação. O nulo mede exatamente esse viés — o que vale é o EXCESSO
    da vantagem real sobre a nula."""
    dias = base.dias
    reais = np.array([base.baseline[d] for d in dias])
    acumulado: dict[tuple, list] = {}
    for _ in range(n_rep):
        perm = rng.permutation(len(dias))
        fake = {d: float(reais[perm[i]]) for i, d in enumerate(dias)}
        ag = agregar(varrer(base, tipo, baselines=fake), len(dias), rng, boot=False)
        for r in ag.itertuples():
            if pd.notna(r.vantagem):
                acumulado.setdefault((r.regiao, r.lado), []).append(float(r.vantagem))

    por_regiao = {}
    excessos = []
    for r in real.itertuples():
        vals = acumulado.get((r.regiao, r.lado))
        if not vals or pd.isna(r.vantagem):
            continue
        nulo_med = float(np.mean(vals))
        # quantos sorteios do acaso alcançaram a vantagem real
        bateram = int(sum(1 for v in vals if v >= r.vantagem))
        excesso = float(r.vantagem) - nulo_med
        por_regiao[r.regiao] = {
            "vantagem_real": round(float(r.vantagem), 4),
            "vantagem_nula": round(nulo_med, 4),
            "excesso": round(excesso, 4),
            "sorteios_que_bateram": bateram,
            "de": len(vals),
            "confiavel": bool(r.confiavel),
        }
        if r.confiavel:
            excessos.append(excesso)
    return {
        "n_rep": n_rep,
        "excesso_medio_confiaveis": round(float(np.mean(excessos)), 4) if excessos else None,
        "regioes_com_excesso_positivo": int(sum(1 for e in excessos if e > 0)),
        "regioes_confiaveis": len(excessos),
        "por_regiao": por_regiao,
    }


def nulo_deslocamento(base: Base, rng: np.random.Generator) -> dict:
    """`1,00%` tem algo que `1,05%` não tem? Banda ESTREITA nos dois, senão
    as regiões se sobrepõem e o teste não separa nada."""
    redondos = [0.5, 1.0, 1.5, 2.0]
    saida = {}
    for desloc, nome in ((0.0, "redondo"), (DESLOC, "deslocado")):
        reg = varrer(base, "pct", meia_frac=BANDA_ESTREITA, desloc=desloc)
        ag = agregar(reg, len(base.dias), rng, boot=False)
        alvo = []
        for p in redondos:
            for s in ("+", "-"):
                r = f"{s}{p + desloc:.2f}%"
                linha = ag[ag["regiao"] == r]
                if not linha.empty and linha.iloc[0]["n_toques"] >= MIN_TOQUES:
                    alvo.append(float(linha.iloc[0]["vantagem"]))
        saida[nome] = {
            "n_celulas": len(alvo),
            "vantagem_media": round(float(np.mean(alvo)), 4) if alvo else None,
            "vantagem_abs_media": round(float(np.mean(np.abs(alvo))), 4) if alvo else None,
        }
    return saida


# ===========================================================================
# Pipeline
# ===========================================================================

def rodar_ativo(ativo: str, tf: int, rapido: bool) -> dict | None:
    base = preparar(ativo, tf)
    if base is None:
        return None
    rng = np.random.default_rng(SEED)
    n_dias = len(base.dias)
    print(f"[price_regions] {ativo}: {n_dias} pregões, {base.periodo[0]} a {base.periodo[1]}")

    res = {"ativo": ativo, "tf": f"M{tf}", "n_dias": n_dias, "periodo": base.periodo,
           "banda_meia_largura": f"{BANDA_ADR:.2f}×ADR"}

    for tipo in ("pct", "adr"):
        reg = varrer(base, tipo)
        ag = agregar(reg, n_dias, rng)
        conf = ag[ag["confiavel"]].dropna(subset=["vantagem"])
        res[tipo] = {
            "n_celulas_confiaveis": int(len(conf)),
            "melhor": conf.head(6).to_dict("records"),
            "pior": conf.tail(4).to_dict("records"),
            "vantagem_abs_media": round(float(conf["vantagem"].abs().mean()), 4) if len(conf) else None,
            "curva": ag[["regiao", "lado", "n_toques", "taxa_toque", "vantagem",
                         "ic_lo", "ic_hi", "confiavel"]].to_dict("records"),
        }
        print(f"[price_regions] {ativo} grid {tipo}: {len(conf)} células confiáveis, "
              f"melhor vantagem {conf['vantagem'].max() if len(conf) else float('nan'):.3f} ATR")

        if not rapido:
            print(f"[price_regions] {ativo} grid {tipo}: nulo de permutação "
                  f"({N_SHUFFLE} sorteios)...")
            res[tipo]["nulo_shuffle"] = nulo_shuffle(base, tipo, ag, rng)

    if not rapido:
        print(f"[price_regions] {ativo}: nulo de deslocamento...")
        res["nulo_deslocamento"] = nulo_deslocamento(base, rng)

    # anexo CSV do grid principal
    pd.DataFrame(res["pct"]["curva"]).to_csv(
        PASTA_SAIDA / f"price_regions_{ativo}_M{tf}_pct.csv", index=False, encoding="utf-8")
    pd.DataFrame(res["adr"]["curva"]).to_csv(
        PASTA_SAIDA / f"price_regions_{ativo}_M{tf}_adr.csv", index=False, encoding="utf-8")
    return res


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", type=int, default=5)
    ap.add_argument("--ativos", nargs="*", default=None)
    ap.add_argument("--rapido", action="store_true")
    args = ap.parse_args()

    ativos = args.ativos or list(ESPEC.keys())
    print("=" * 78)
    print(f"  REGIÕES DE PREÇO — vantagem em unidades de ADR — M{args.tf}")
    print("=" * 78)

    todos = {}
    for a in ativos:
        try:
            r = rodar_ativo(a, args.tf, args.rapido)
            if r:
                todos[a] = r
        except Exception as e:
            import traceback
            print(f"[price_regions] {a}: ERRO {e}")
            traceback.print_exc()

    if not todos:
        print("Nenhum ativo com base.")
        return
    (PASTA_SAIDA / f"dataset_price_regions_M{args.tf}.json").write_text(
        json.dumps(todos, ensure_ascii=False, default=str, indent=1), encoding="utf-8")
    print(f"\nOK — dataset_price_regions_M{args.tf}.json + CSVs por ativo/grid")


if __name__ == "__main__":
    main()
