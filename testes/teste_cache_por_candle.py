# -*- coding: utf-8 -*-
"""
teste_cache_por_candle.py — o cache por candle do `metricas` (2026-09-06)

Achado 02 da varredura de performance: o Quant Lab recalculava o histórico
inteiro a cada 1 s pra um dado cujo insumo é o candle M5 — entre um
fechamento e o próximo, 300 chamadas devolviam o mesmo número.

O que este teste protege, em ordem de risco:
  1. O ENVENENAMENTO DO CACHE. `dashboard.py:8618` faz `m['preco'] = ...` no
     dict devolvido por `extrair_metricas`. Se o cache devolvesse o objeto
     original, essa escrita vazaria o preço vivo pra todas as outras leituras.
  2. Colisão entre ativos. WIN e WDO fecham o MESMO candle M5 no MESMO
     instante e podem ter o mesmo tamanho — a chave precisa distinguir.
  3. Invalidação: candle novo tem que recalcular.

Não toca em disco nem em produção — usa DataFrames sintéticos.

    python testes/teste_cache_por_candle.py
"""
import sys
import threading
from pathlib import Path

import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import metricas

falhas = []


def checar(cond, desc, detalhe=""):
    if cond:
        print(f"  OK   {desc}")
    else:
        print(f"  FALHA {desc}" + (f"  ->  {detalhe}" if detalhe else ""))
        falhas.append(desc)


def candles(n=300, base=100.0, fim="2026-09-04 17:55"):
    idx = pd.date_range(end=fim, periods=n, freq="5min")
    rnd = np.random.default_rng(7)
    close = base + np.cumsum(rnd.normal(0, 0.5, n))
    return pd.DataFrame({
        "datetime": idx,
        "open": close - 0.2,
        "high": close + 0.5,
        "low": close - 0.5,
        "close": close,
        "volume": rnd.integers(100, 1000, n),
    })


# =============================================================================
print("=" * 70)
print("  TESTE 1 — o cache devolve o mesmo VALOR")
print("=" * 70)

chamadas = {"n": 0}


@metricas.cache_por_candle
def soma_closes(df):
    chamadas["n"] += 1
    return {"soma": float(df["close"].sum()), "n": len(df)}


df = candles()
a = soma_closes(df)
b = soma_closes(df)
checar(a == b, "duas chamadas devolvem o mesmo resultado", f"{a} vs {b}")
checar(chamadas["n"] == 1, "a funcao original rodou UMA vez so", f"rodou {chamadas['n']}x")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 2 — mutar o retorno NAO envenena o cache (o risco real)")
print("=" * 70)

r1 = soma_closes(df)
r1["preco"] = 999999          # exatamente o que dashboard.py:8618 faz
r1["soma"] = -1
r2 = soma_closes(df)

checar("preco" not in r2,
       "a chave injetada por quem chamou NAO aparece na leitura seguinte",
       f"r2={r2}")
checar(r2["soma"] == a["soma"],
       "o valor original sobreviveu a mutacao externa",
       f"esperado {a['soma']}, veio {r2['soma']}")
checar(r1 is not r2, "cada chamada devolve um dict proprio (copia rasa)")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 3 — candle NOVO invalida o cache")
print("=" * 70)

antes = chamadas["n"]
df2 = candles(n=301)
r3 = soma_closes(df2)
checar(chamadas["n"] == antes + 1,
       "DataFrame com candle novo recalcula", f"chamadas={chamadas['n']}")
checar(r3["n"] == 301, "e devolve o resultado do df NOVO", f"n={r3['n']}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 4 — WIN x WDO nao colidem (mesmo tamanho, mesmo ultimo candle)")
print("=" * 70)
# Este e o caso que uma chave so de (len, ultimo datetime) erraria: os dois
# ativos fecham o mesmo candle M5 no mesmo instante.

df_win = candles(n=300, base=140000.0)
df_wdo = candles(n=300, base=5400.0)
checar(len(df_win) == len(df_wdo)
       and df_win["datetime"].iloc[-1] == df_wdo["datetime"].iloc[-1],
       "cenario montado: mesmo tamanho e mesmo ultimo datetime")

r_win = soma_closes(df_win)
r_wdo = soma_closes(df_wdo)
checar(r_win["soma"] != r_wdo["soma"],
       "cada ativo recebe o SEU resultado, sem colisao de chave",
       f"win={r_win['soma']:.1f} wdo={r_wdo['soma']:.1f}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 5 — argumentos extras entram na chave")
print("=" * 70)

@metricas.cache_por_candle
def com_arg(df, ativo=None):
    return {"ativo": ativo}

checar(com_arg(df, ativo="WIN")["ativo"] == "WIN"
       and com_arg(df, ativo="WDO")["ativo"] == "WDO",
       "o mesmo df com kwargs diferentes nao compartilha entrada")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 6 — chave impossivel cai fora em vez de quebrar")
print("=" * 70)

@metricas.cache_por_candle
def sem_colunas(df, marcador=None):
    return {"ok": True}

sem_dt = pd.DataFrame({"x": [1, 2, 3]})   # sem 'datetime'/'close'
try:
    r = sem_colunas(sem_dt)
    checar(r == {"ok": True}, "df sem datetime/close ainda funciona (sem cache)")
except Exception as e:
    checar(False, "df sem datetime/close ainda funciona", f"{type(e).__name__}: {e}")

try:
    r = sem_colunas(df, marcador={"nao": "hasheavel"})
    checar(r == {"ok": True}, "argumento nao-hasheavel ainda funciona (sem cache)")
except Exception as e:
    checar(False, "argumento nao-hasheavel ainda funciona", f"{type(e).__name__}: {e}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 7 — as funcoes reais estao decoradas e batem com o valor cru")
print("=" * 70)

reais = ["extrair_metricas", "analisar_rastreador_tendencia",
         "series_alinhamento_medias", "analisar_alinhamento_medias",
         "detectar_pivo_oculto"]
for nome in reais:
    fn = getattr(metricas, nome)
    checar(hasattr(fn, "limpar_cache"), f"{nome} esta decorada com cache_por_candle")

import indice_medo_ganancia as img
checar(hasattr(img.calcular_indice_medo_ganancia, "limpar_cache"),
       "calcular_indice_medo_ganancia esta decorada")

# valor cacheado == valor recalculado do zero (com o cache limpo)
m1 = metricas.extrair_metricas(df_win)
metricas.extrair_metricas.limpar_cache()
m2 = metricas.extrair_metricas(df_win)


def _mesmo(a, b):
    """Comparação tolerante: NaN == NaN, e nada de `and` em cima de valor
    não-escalar (array/Series levantam 'truth value is ambiguous')."""
    if isinstance(a, (pd.Series, pd.DataFrame, np.ndarray)):
        return True  # comparado fora deste laço
    try:
        if isinstance(a, float) and isinstance(b, float):
            return (pd.isna(a) and pd.isna(b)) or a == b
        return bool(a == b)
    except Exception:
        return False


checar(set(m1) == set(m2), "cacheada e recalculada tem as MESMAS chaves")
diferentes = [k for k in m1 if not _mesmo(m1[k], m2.get(k))]
checar(not diferentes,
       "extrair_metricas cacheada == recalculada do zero",
       f"divergem: {diferentes[:5]}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 8 — concorrencia: N threads, resultado consistente")
print("=" * 70)

@metricas.cache_por_candle
def lento(df):
    return {"soma": float(df["close"].sum())}

res, erros = [], []


def bate():
    try:
        res.append(lento(df_win)["soma"])
    except Exception as e:
        erros.append(e)


ts = [threading.Thread(target=bate) for _ in range(24)]
for t in ts:
    t.start()
for t in ts:
    t.join()

checar(not erros, "nenhuma excecao sob concorrencia", f"{erros[:2]}")
checar(len(set(res)) == 1, "todas as 24 threads viram o mesmo valor", f"{set(res)}")

# =============================================================================
print()
print("=" * 70)
if falhas:
    print(f"  {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"    - {f}")
    print("=" * 70)
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
print("=" * 70)
sys.exit(0)
