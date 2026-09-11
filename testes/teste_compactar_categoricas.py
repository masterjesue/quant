# -*- coding: utf-8 -*-
"""
teste_compactar_categoricas.py — colunas de rótulo do candle como `category`
(2026-09-06, achado 04 da varredura de performance)

`estado['bases']` do `dashboard.py` ocupava **541 MB** com as 6 bases, e 8
colunas de texto respondiam por ~69% disso — todas com no máximo 7 valores
distintos. Como `category`: **541 -> 181 MB**.

SINCERIDADE: isto é footprint, NÃO velocidade. Medi o antes/depois ao vivo e a
latência não mudou — a lentidão era o achado 01 (MT5 congelando o processo).

O que este teste protege, em ordem de risco:
  1. O CONTEÚDO tem que ser idêntico — é base de trade, não cache.
  2. O caminho INCREMENTAL: `features.py` reescreve essas colunas como
     `object`, então sem compactar também no `salvar_candles` o ganho
     evaporava em 30 s.
  3. Atribuição de coluna inteira com valor NOVO tem que continuar funcionando
     (é o padrão usado em `features.py`/`csv_loader`/`mt5_loader`).

Nunca toca em produção: o round-trip usa `_caminho_candles` redirecionado.

    python testes/teste_compactar_categoricas.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia

falhas = []


def checar(cond, desc, detalhe=""):
    if cond:
        print(f"  OK   {desc}")
    else:
        print(f"  FALHA {desc}" + (f"  ->  {detalhe}" if detalhe else ""))
        falhas.append(desc)


def obj(s):
    return s.astype(object) if str(s.dtype) == "category" else s


def base_falsa(n=800):
    rnd = np.random.default_rng(11)
    idx = pd.date_range("2026-01-02 09:00", periods=n, freq="5min")
    close = 130000 + np.cumsum(rnd.normal(0, 15, n))
    return pd.DataFrame({
        "datetime": idx,
        "open": close - 5, "high": close + 20, "low": close - 20, "close": close,
        "volume": rnd.integers(100, 9000, n),
        # as 8 colunas de rótulo
        "sessao": rnd.choice(["manha", "tarde"], n),
        "janela_pregao": rnd.choice(["abertura", "meio", "fechamento"], n),
        "tipo_candle": rnd.choice(["doji", "martelo", "forte_alta", "forte_baixa"], n),
        "fonte": ["csv"] * n,
        "fase_tendencia": rnd.choice(["impulso", "correcao", "lateral"], n),
        "dia_semana": rnd.choice(["Monday", "Tuesday", "Friday"], n),
        "saude_tendencia": rnd.choice(["saudavel", "fraca"], n),
        "estado_tendencia": rnd.choice(["alta", "baixa", "neutro"], n),
        # texto livre: NÃO deve virar category
        "observacao_livre": [f"nota unica numero {i}" for i in range(n)],
    })


# =============================================================================
print("=" * 70)
print("  TESTE 1 — converte as 8 colunas de rotulo, e so elas")
print("=" * 70)

df = base_falsa()
antes_mb = df.memory_usage(deep=True).sum() / 1048576
comp = persistencia._compactar_categoricas(df.copy())
depois_mb = comp.memory_usage(deep=True).sum() / 1048576

viraram = sorted(c for c in comp.columns if str(comp[c].dtype) == "category")
checar(viraram == sorted(persistencia._COLUNAS_CATEGORICAS_CANDLE),
       "exatamente as 8 colunas da lista viraram category", f"{viraram}")
checar(str(comp["observacao_livre"].dtype) == "object",
       "texto livre (800 valores distintos) NAO virou category — passa do teto")
checar(depois_mb < antes_mb,
       f"memoria caiu ({antes_mb:.2f} -> {depois_mb:.2f} MB)")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 2 — o CONTEUDO e identico (e base de trade, nao cache)")
print("=" * 70)

difs = [c for c in df.columns if not obj(df[c]).equals(obj(comp[c]))]
checar(not difs, "nenhuma coluna mudou de conteudo", f"divergem: {difs}")
checar(len(df) == len(comp), "nenhuma linha perdida")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 3 — round-trip salvar/carregar (em scratch, nunca producao)")
print("=" * 70)

scratch = Path(tempfile.mkdtemp(prefix="teste_cat_"))
orig_caminho = persistencia._caminho_candles
try:
    persistencia._caminho_candles = lambda ativo: scratch / f"{ativo}_candles.parquet"
    persistencia.salvar_candles("TESTE", df.copy())
    voltou = persistencia.carregar_candles("TESTE")

    checar(voltou is not None and len(voltou) == len(df), "carregou o que foi salvo")
    difs_rt = [c for c in df.columns if not obj(df[c]).equals(obj(voltou[c]))]
    checar(not difs_rt, "round-trip preserva o conteudo de TODAS as colunas",
           f"divergem: {difs_rt}")
    cat_rt = sorted(c for c in voltou.columns if str(voltou[c].dtype) == "category")
    checar(cat_rt == sorted(persistencia._COLUNAS_CATEGORICAS_CANDLE),
           "e volta do disco ja como category", f"{cat_rt}")
finally:
    persistencia._caminho_candles = orig_caminho
    shutil.rmtree(scratch, ignore_errors=True)

# =============================================================================
print()
print("=" * 70)
print("  TESTE 4 — o caminho INCREMENTAL nao perde o ganho")
print("=" * 70)
# `features.py` reescreve essas colunas como object e o df volta pro
# `estado['bases']`. Compactar tambem no salvar_candles e o que segura isso.

scratch = Path(tempfile.mkdtemp(prefix="teste_cat2_"))
orig_caminho = persistencia._caminho_candles
try:
    persistencia._caminho_candles = lambda ativo: scratch / f"{ativo}_candles.parquet"
    df_pos_features = comp.copy()
    for col in persistencia._COLUNAS_CATEGORICAS_CANDLE:      # o que features.py faz
        df_pos_features[col] = df_pos_features[col].astype(object)
    checar(not any(str(df_pos_features[c].dtype) == "category"
                   for c in persistencia._COLUNAS_CATEGORICAS_CANDLE),
           "cenario montado: apos features, as colunas voltaram a object")

    persistencia.salvar_candles("TESTE2", df_pos_features)
    ainda_cat = sorted(c for c in df_pos_features.columns
                       if str(df_pos_features[c].dtype) == "category")
    checar(ainda_cat == sorted(persistencia._COLUNAS_CATEGORICAS_CANDLE),
           "salvar_candles recompacta o df de QUEM CHAMOU (e o que vai pro estado)",
           f"{ainda_cat}")
finally:
    persistencia._caminho_candles = orig_caminho
    shutil.rmtree(scratch, ignore_errors=True)

# =============================================================================
print()
print("=" * 70)
print("  TESTE 5 — atribuir coluna inteira com valor NOVO continua funcionando")
print("=" * 70)
# E o padrao real de features.py/csv_loader/mt5_loader/dukascopy_loader.

c2 = persistencia._compactar_categoricas(base_falsa().copy())
try:
    c2["fonte"] = "mt5:WINV26"          # valor que NAO existia nas categorias
    ok = (c2["fonte"] == "mt5:WINV26").all()
    checar(ok, "substituir a coluna inteira por um valor novo funciona")
except Exception as e:
    checar(False, "substituir a coluna inteira por um valor novo funciona",
           f"{type(e).__name__}: {e}")

# comparacao e filtro seguem funcionando
c3 = persistencia._compactar_categoricas(base_falsa().copy())
try:
    n_manha = int((c3["sessao"] == "manha").sum())
    n_isin = int(c3["tipo_candle"].isin(["doji", "martelo"]).sum())
    checar(n_manha > 0 and n_isin > 0,
           "comparacao (==) e .isin continuam funcionando em category")
except Exception as e:
    checar(False, "comparacao e .isin em category", f"{type(e).__name__}: {e}")

# =============================================================================
print()
print("=" * 70)
print("  TESTE 6 — nunca pode ser motivo de uma base nao carregar")
print("=" * 70)

sem_colunas = pd.DataFrame({"datetime": [1, 2, 3], "close": [1.0, 2.0, 3.0]})
try:
    r = persistencia._compactar_categoricas(sem_colunas.copy())
    checar(len(r) == 3, "df sem nenhuma das 8 colunas passa intacto")
except Exception as e:
    checar(False, "df sem as 8 colunas passa intacto", f"{type(e).__name__}: {e}")

ja_numerica = pd.DataFrame({"sessao": [1, 2, 3]})       # dtype errado de proposito
try:
    r = persistencia._compactar_categoricas(ja_numerica.copy())
    checar(str(r["sessao"].dtype) != "category",
           "coluna com dtype inesperado (numerica) fica como esta")
except Exception as e:
    checar(False, "coluna com dtype inesperado fica como esta", f"{type(e).__name__}: {e}")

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
