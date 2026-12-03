# =============================================================================
# dukascopy_loader.py — Motor forex: candle histórico via arquivo bi5 público
# =============================================================================
# Responsabilidade: candle M5 histórico FUNDO pros ativos forex/índice do
# Quant Lab (XAUUSD, EURUSD, US100, GBPUSD, USDJPY), a partir do arquivo
# público `datafeed.dukascopy.com` — sem login, sem conta.
#
# Por que existe (2026-09-01): o cTrader/IC Markets só tem XAU/EUR desde 2020
# e o MT5/BTG só cobre B3. A Dukascopy tem XAU/EUR desde 2003 e o índice
# Nasdaq (USATECHIDXUSD) desde 2011. Ver FONTES_DADOS_BACKTEST_PriceLevels.md
# e o plano em .claude/plans/. Feed spot/CFD (não futuro de bolsa) —
# irrelevante pro estudo de % de reação, que é o tipo de referência do método.
#
# Contrato de saída IDÊNTICO ao `ctrader_openapi_loader.buscar_historico`:
# `{ativo: DataFrame[datetime, open, high, low, close, fonte]}`, `datetime`
# naive-UTC, pronto pra `feat.calcular_todos_features` + `persistencia.salvar_candles`.
#
# ---------------------------------------------------------------------------
# FORMATO DO ARQUIVO (validado ao vivo no "Passo 0", 2026-09-01)
# ---------------------------------------------------------------------------
# URL:  {BASE}/{SIMBOLO}/{AAAA}/{MM}/{DD}/BID_candles_min_1.bi5
#   - MM é 0-INDEXADO (janeiro = "00"). Bug clássico de downloader caseiro.
#   - Um arquivo por DIA (UTC), sempre 1440 registros (1 por minuto), mesmo
#     em fim de semana/feriado (minutos sem trade vêm com volume 0 e OHLC
#     repetindo o último fechamento — filtramos por volume > 0).
#   - `_candles_min_5.bi5` NÃO existe (404) — M5 é agregado de M1 aqui.
# Payload: LZMA (stdlib `lzma`). Registros de 24 bytes, big-endian:
#     >i i i i i f  =  (offset_segundos, open, close, low, high, volume)
#   - offset em SEGUNDOS desde 00:00:00 UTC do dia.
#   - preços são INTEIROS — dividir por `cfg.DUKASCOPY_ESCALA_PRECO[ativo]`
#     (EURUSD/GBPUSD 1e5; XAUUSD/USDJPY/US100 1e3 — confirmar cada um).
#   - ordem O, C, L, H (NÃO OHLC).
#   - volume é float (unidade da corretora — não usamos de forma crítica).
# ---------------------------------------------------------------------------
# v1: SÓ M5, SÓ candle. Tick / 5m-1m-15s / painel Forex dedicado = Fase 2
# (ver `baixar_ticks` stub no fim e PENDENCIAS.md).
# =============================================================================

import datetime as dt
import lzma
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

import config_backtest as cfg

# -----------------------------------------------------------------------------
# Rede
# -----------------------------------------------------------------------------
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36")

_TENTATIVAS = 6
_BACKOFF_BASE_S = 3.0          # 3, 6, 12, 24, 48, 96 s — a Dukascopy dá 429/503 sob rajada
_MAX_WORKERS = 4              # teto de concorrência — acima disso o 503 vira regra
_PAUSA_ENTRE_DIAS_S = 0.05    # politeness entre requisições dentro de um worker

# Registro de candle bi5: 24 bytes big-endian = 5 int32 + 1 float32
#   (offset_segundos, open, close, low, high, volume)
_SESSAO_LOCAL = threading.local()

# Sentinela: dia que esgotou as tentativas. Diferente de None (404, arquivo não
# existe) e de b'' (arquivo vazio, dia sem trade) — este é "não deu pra saber".
FALHA_DIA = object()


def _sessao() -> requests.Session:
    s = getattr(_SESSAO_LOCAL, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update({"User-Agent": _UA})
        _SESSAO_LOCAL.s = s
    return s


def _url_dia(simbolo: str, dia: dt.date) -> str:
    return (f"{cfg.DUKASCOPY_BASE_URL}/{simbolo}/"
            f"{dia.year:04d}/{dia.month - 1:02d}/{dia.day:02d}/"
            f"BID_candles_min_1.bi5")


def _baixar_bytes(url: str) -> bytes | None:
    """Baixa um arquivo bi5. Retorna:
      - bytes não-vazios: arquivo com dados
      - b''           : arquivo existe mas vazio (dia sem trade nenhum)
      - None          : 404 (arquivo não existe — antes da origem do símbolo)
      - FALHA_DIA     : esgotou as tentativas (503/timeout) — PULA SÓ ESTE DIA

    Não levanta: um dia ruim não pode derrubar o ativo inteiro. Incidente real
    2026-09-01: EURUSD e GBPUSD foram descartados por completo (940 dias cada)
    porque UM dia deu 503 depois de 6 tentativas."""
    ultimo = None
    for i in range(_TENTATIVAS):
        try:
            r = _sessao().get(url, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code in (429, 500, 502, 503, 504):
                ultimo = f"HTTP {r.status_code}"
                time.sleep(_BACKOFF_BASE_S * (2 ** i))
                continue
            r.raise_for_status()
            return r.content
        except requests.RequestException as e:
            ultimo = repr(e)
            time.sleep(_BACKOFF_BASE_S * (2 ** i))
    print(f"[dukascopy] AVISO: dia pulado apos {_TENTATIVAS} tentativas "
          f"({ultimo}) -> {url.split('/datafeed/')[-1]}")
    return FALHA_DIA


# -----------------------------------------------------------------------------
# Decode
# -----------------------------------------------------------------------------
def _decodificar_m1(raw: bytes, dia: dt.date, escala: float) -> pd.DataFrame:
    """bi5 cru -> DataFrame M1 [datetime, open, high, low, close, volume].
    Minutos sem trade (volume 0, OHLC achatado) são descartados."""
    colunas = ["datetime", "open", "high", "low", "close", "volume"]
    if not raw:
        return pd.DataFrame(columns=colunas)
    try:
        dec = lzma.decompress(raw)
    except lzma.LZMAError:
        return pd.DataFrame(columns=colunas)

    n = len(dec) // 24
    if n == 0:
        return pd.DataFrame(columns=colunas)

    buf = dec[: n * 24]
    ints = np.frombuffer(buf, dtype=">i4").reshape(n, 6)
    offset_s = ints[:, 0].astype("int64")
    o = ints[:, 1].astype("float64") / escala
    c = ints[:, 2].astype("float64") / escala
    low = ints[:, 3].astype("float64") / escala
    high = ints[:, 4].astype("float64") / escala
    vol = np.frombuffer(buf, dtype=">f4").reshape(n, 6)[:, 5].astype("float64")

    base = pd.Timestamp(dia)  # naive, meia-noite UTC do dia
    df = pd.DataFrame({
        "datetime": base + pd.to_timedelta(offset_s, unit="s"),
        "open": o, "high": high, "low": low, "close": c, "volume": vol,
    })
    df = df[df["volume"] > 0].reset_index(drop=True)
    return df


def _agregar_m5(df_m1: pd.DataFrame) -> pd.DataFrame:
    """M1 -> M5 OHLC + soma de volume. Índice do bin M5 = borda ESQUERDA
    (mesma convenção dos candles WIN/WDO/cTrader do projeto)."""
    if df_m1.empty:
        return df_m1
    g = (df_m1.set_index("datetime")
              .resample("5min", label="left", closed="left")
              .agg(open=("open", "first"), high=("high", "max"),
                   low=("low", "min"), close=("close", "last"),
                   volume=("volume", "sum"))
              .dropna(subset=["open"]))
    return g.reset_index()


# -----------------------------------------------------------------------------
# API pública
# -----------------------------------------------------------------------------
def _dias_uteis(desde: dt.date, ate: dt.date):
    """Seg-Sex + Domingo. Sábado é o único dia realmente sem forex; o pregão
    de domingo abre ~22:00 UTC, então o arquivo de domingo tem candles.
    Feriado / dia flat: o arquivo vem vazio ou só com padding (volume 0),
    tratado no decode."""
    d = desde
    um = dt.timedelta(days=1)
    while d <= ate:
        if d.weekday() != 5:          # 5 = sábado
            yield d
        d += um


def _baixar_ativo(ativo: str, simbolo: str, desde: dt.date, ate: dt.date,
                  log=print) -> pd.DataFrame:
    escala = cfg.DUKASCOPY_ESCALA_PRECO.get(ativo)
    if escala is None:
        raise ValueError(f"dukascopy: sem DUKASCOPY_ESCALA_PRECO pra {ativo!r}")
    # não pedir antes da origem do símbolo — poupa milhares de 404
    origem = cfg.DUKASCOPY_ORIGEM.get(ativo)
    if origem:
        desde = max(desde, pd.Timestamp(origem).date())
    dias = list(_dias_uteis(desde, ate))
    log(f"[dukascopy] {ativo} ({simbolo}): {len(dias)} dias de {desde} a {ate}")

    partes: list[pd.DataFrame] = []
    n_vazio = 0    # arquivo existe mas sem candle com trade (fim de semana / feriado)
    n_404 = 0      # arquivo nao existe (antes da origem do simbolo)
    dias_falhos: list[dt.date] = []   # esgotou tentativas — buraco conhecido

    def _um_dia(dia: dt.date):
        time.sleep(_PAUSA_ENTRE_DIAS_S)
        raw = _baixar_bytes(_url_dia(simbolo, dia))
        if raw is None:
            return dia, None
        if raw is FALHA_DIA:
            return dia, FALHA_DIA
        return dia, _decodificar_m1(raw, dia, escala)

    with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as ex:
        futuros = {ex.submit(_um_dia, dia): dia for dia in dias}
        for k, fut in enumerate(as_completed(futuros), 1):
            dia, df_dia = fut.result()
            if df_dia is None:
                n_404 += 1
            elif df_dia is FALHA_DIA:
                dias_falhos.append(dia)
            elif not df_dia.empty:
                partes.append(df_dia)
            else:
                n_vazio += 1
            if k % 500 == 0:
                log(f"[dukascopy] {ativo}: {k}/{len(dias)} dias  "
                    f"(com dados: {len(partes)}, vazios: {n_vazio}, "
                    f"sem arquivo: {n_404}, falhos: {len(dias_falhos)})")

    if dias_falhos:
        log(f"[dukascopy] {ativo}: {len(dias_falhos)} dia(s) PULADO(S) por falha de rede "
            f"— buraco conhecido na serie. Rode --atualizar-dukascopy depois pra tapar. "
            f"Primeiros: {[str(d) for d in sorted(dias_falhos)[:5]]}")

    if not partes:
        return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "fonte"])

    m1 = (pd.concat(partes, ignore_index=True)
            .drop_duplicates(subset="datetime")
            .sort_values("datetime")
            .reset_index(drop=True))
    m5 = _agregar_m5(m1)
    m5["fonte"] = "dukascopy"
    return m5[["datetime", "open", "high", "low", "close", "fonte"]]


def buscar_historico(pares: list[tuple[str, str]], desde, ate,
                     timeframe: str = "M5", log=print) -> dict[str, pd.DataFrame]:
    """
    `pares`: [(ativo_interno, simbolo_dukascopy), ...]
        ex.: [("XAUUSD", "XAUUSD"), ("US100", "USATECHIDXUSD")]
        (normalmente montado de `cfg.DUKASCOPY_SIMBOLO`).
    `desde`/`ate`: date | datetime (só a parte de data conta).
    Retorno: {ativo: DataFrame[datetime, open, high, low, close, fonte]},
        candle M5, `datetime` naive-UTC, `fonte`="dukascopy". Mesmo schema
        que `merge_fontes`/`run_backtest` já consomem.
    """
    if timeframe != "M5":
        raise NotImplementedError("dukascopy_loader v1 só entrega M5 (ver Fase 2)")
    desde = pd.Timestamp(desde).date()
    ate = pd.Timestamp(ate).date()

    resultado: dict[str, pd.DataFrame] = {}
    for ativo, simbolo in pares:
        t0 = time.time()
        try:
            resultado[ativo] = _baixar_ativo(ativo, simbolo, desde, ate, log=log)
            log(f"[dukascopy] {ativo}: {len(resultado[ativo])} candles M5 "
                f"em {time.time() - t0:.1f}s")
        except Exception as e:
            log(f"[dukascopy] {ativo}: FALHOU ({e}) — pulando")
            resultado[ativo] = pd.DataFrame(
                columns=["datetime", "open", "high", "low", "close", "fonte"])
    return resultado


# -----------------------------------------------------------------------------
# Fase 2 — NÃO implementado
# -----------------------------------------------------------------------------
def baixar_ticks(pares: list[tuple[str, str]], desde, ate, log=print) -> dict[str, pd.DataFrame]:
    """STUB (Fase 2 — painel Forex / timeframe de 15s).

    A Dukascopy tem tick bid/ask no MESMO arquivo bi5 (`{HH}h_ticks.bi5`,
    um por hora, 20 bytes/registro: `>3i2f` = offset_ms, ask, bid, ask_vol,
    bid_vol; ask/bid inteiros na mesma escala do candle). Daqui monta-se
    qualquer timeframe abaixo de M1 — inclusive os 15s do backtest Price
    Levels. Ver `BACKTEST_Price_Levels_Anticovardia.md` §3 e
    `FONTES_DADOS_BACKTEST_PriceLevels.md` §4.
    """
    raise NotImplementedError(
        "dukascopy_loader.baixar_ticks: Fase 2 (multi-timeframe / painel Forex). "
        "Ver PENDENCIAS.md.")
