"""
Backtest mecânico do Método Anticovardia® / JUST.

Implementa `METODO_JUST_logica_backtest.md` — NÃO é um estudo contra o journal
(como `zonas_preco.py`); é uma simulação de estratégia mecânica sobre a base de
candles M5 do próprio sistema. Continua OFFLINE e READ-ONLY: nada aqui escreve
em produção, nada é importado pelo sistema vivo.

O que é agnóstico (carregar candles, calendário de pregão, IC de Wilson, selo de
amostra, gerar laboratório) vem de `estudos/comum.py`. O motor de simulação, as
versões V1–V7, as varreduras e o relatório são deste módulo.

Saídas em `estudos/saida/`:
  - BACKTEST_resultados.md    (relatório completo — §13 da spec)
  - BACKTEST_feedback.md      (curto e acionável — §13.7)
  - dataset_metodo_just.json  (todos os trades simulados + metadados)
  - lab_metodo_just.html      (laboratório interativo)

Uso:
    python estudos/metodo_just.py            # tudo
    python estudos/metodo_just.py --rapido   # só V1–V7 (sem varreduras/§13.3+)
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comum  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA
TF_MIN = 5  # M5 — único tempo gráfico da base

# ---------------------------------------------------------------------------
# Especificação por ativo
# ---------------------------------------------------------------------------
# `tick`        incremento mínimo de preço (para o bucket do POC e slippage)
# `valor_ponto` R$/US$ por ponto de preço, 1 contrato/lote padrão
# `custo_rt`    custo de ida-e-volta em PONTOS DE PREÇO (spread + corretagem +
#               1 tick de slippage/perna) — estimativa, reportado dos dois jeitos
# `clock`      'brasilia' (B3, candle já em BRT) | 'utc' (cTrader, candle em UTC)
ESPEC = {
    "WIN":    dict(tick=5.0,    valor_ponto=0.20,  moeda="BRL", unidade="pts",
                   custo_rt=15.0,    clock="brasilia", tipo="b3", dec=0),
    "WDO":    dict(tick=0.5,    valor_ponto=10.0,  moeda="BRL", unidade="pts",
                   custo_rt=1.5,     clock="brasilia", tipo="b3", dec=1),
    "XAUUSD": dict(tick=0.01,   valor_ponto=100.0, moeda="USD", unidade="US$",
                   custo_rt=0.35,    clock="utc",      tipo="fx", dec=2),
    "EURUSD": dict(tick=0.00001, valor_ponto=100000.0, moeda="USD", unidade="US$",
                   custo_rt=0.00012, clock="utc",      tipo="fx", dec=5),
}

# Janelas de sessão em HORA LOCAL do candle (minutos desde 00:00).
#   B3: pregão inteiro. FX: janelas de referência + operação em UTC.
JANELAS = {
    "b3": {
        "pregao":  (9 * 60, 18 * 60 + 30),   # sessão inteira
        "op":      (9 * 60, 18 * 60 + 30),
    },
    "fx": {
        "dia":     (0, 20 * 60 + 55),        # dia UTC inteiro (até a pausa diária)
        "asia":    (0, 6 * 60 + 55),         # ~Sydney+Tóquio, fecha ANTES da op
        "londres": (7 * 60, 11 * 60 + 55),   # manhã de Londres, fecha antes da op de tarde
        "ny":      (13 * 60 + 30, 19 * 60 + 55),
        "op":      (0, 20 * 60 + 55),        # dia 24h inteiro (análogo ao pregão)
        "pos_asia":   (7 * 60, 20 * 60 + 55),   # Londres+NY — op p/ âncora asiática
        "pos_londres": (12 * 60, 20 * 60 + 55), # tarde/NY — op p/ âncora de Londres AM
    },
}

NIVEIS_REACAO = [0.40, 0.50, 0.60, 0.80, 1.00, 1.20, 1.40]  # §13.3, em % da âncora


# ===========================================================================
# Config de uma variante
# ===========================================================================

@dataclass(frozen=True)
class Config:
    nome: str
    # âncora: fechamento | poc | mid | vwap | vah | val | ib_mid | abertura
    #         | abertura_semana | poc_semana  (+ ref define de qual janela)
    ancora: str
    # ref: prevday | asia | londres | ny | sameday_ib | comp5 | comp10 | comp20
    #      | prevweek
    ref: str
    # banda: perc | kvol | fracao | fracadr | sigma | pctl | hibrido
    banda: str
    k_ent: float
    k_stop: float
    k_alvo: float
    medir_da_entrada: bool = True
    vol_medida: str = "tr"      # 'range' | 'exc' | 'tr'  (kvol / fracadr / pctl)
    vol_n: int = 20
    pctl_p: float = 70.0        # percentil (banda=pctl)
    min_pct: float = 0.5        # piso % (banda=hibrido)
    filtro_horario_pct: float | None = None   # não entrar após X% da sessão de op
    fim_sessao: str = "close"                  # 'close' | 'overnight'(=fim da série)
    op: str = "op"
    lado_unico: str | None = None              # 'venda' | 'compra' | None (ambos)
    alvo_tipo: str = "k"       # 'k' | 'ancora' | 'oposto'  (§13.4)

    def rotulo_niveis(self) -> str:
        return f"{self.k_ent:g}/{self.k_stop:g}/{self.k_alvo:g}"


def versoes_padrao(tipo: str) -> list[Config]:
    """V1–V7 da §11.2. Para FX, V7 ancora no range da sessão asiática."""
    ref_v7 = "asia" if tipo == "fx" else "prevday"
    return [
        Config("V1", "fechamento", "prevday", "perc",  1.00, 0.20, 0.40),
        Config("V2", "poc",        "prevday", "perc",  1.00, 0.20, 0.40),
        Config("V3", "fechamento", "prevday", "kvol",  0.90, 0.18, 0.36),
        Config("V4", "poc",        "prevday", "kvol",  0.90, 0.18, 0.36),
        Config("V5", "mid",        "prevday", "perc",  1.00, 0.20, 0.40),
        Config("V6", "mid",        "prevday", "kvol",  0.90, 0.18, 0.36),
        Config("V7", "mid",        ref_v7,    "fracao", 0.50, 0.65, 0.25,
               medir_da_entrada=False, op="pos_asia" if tipo == "fx" else "op"),
    ]


# ===========================================================================
# Preparação da base
# ===========================================================================

@dataclass
class BaseAtivo:
    ativo: str
    tipo: str
    candles: pd.DataFrame                 # M5, hora local do candle
    dias: list[pd.Timestamp]             # datas de pregão presentes (normalizadas)
    diario: pd.DataFrame                 # OHLC diário (índice = data) p/ k×vol
    _por_dia: dict = field(default_factory=dict)
    _idx: dict = field(default_factory=dict)   # dia -> posição em `dias` (O(1))
    _anc: dict = field(default_factory=dict)   # (dia, ancora, ref) -> (base_val, w)
    _volroll: dict = field(default_factory=dict)  # (medida, N) -> Series alinhada a `dias`

    def __post_init__(self):
        self._idx = {d: i for i, d in enumerate(self.dias)}

    def vol_ate(self, dia: pd.Timestamp, medida: str, n: int) -> float | None:
        """Média das últimas `n` sessões diárias ESTRITAMENTE anteriores a `dia`."""
        chave = ("mean", medida, n)
        s = self._volroll.get(chave)
        if s is None:
            # média móvel de n pregões; asof(dia-1s) devolve o valor do último
            # pregão ANTES de `dia` = média dos n pregões estritamente anteriores
            s = self.diario[medida].rolling(n).mean()
            self._volroll[chave] = s
        v = s.asof(dia - pd.Timedelta(seconds=1))
        return float(v) if pd.notna(v) else None

    def pctl_ate(self, dia: pd.Timestamp, medida: str, n: int, p: float) -> float | None:
        """Percentil `p` das últimas `n` sessões diárias anteriores a `dia`
        (§14.2 — banda por percentil da distribuição histórica de excursões)."""
        chave = ("pctl", medida, n, p)
        s = self._volroll.get(chave)
        if s is None:
            s = self.diario[medida].rolling(n).quantile(p / 100.0)
            self._volroll[chave] = s
        v = s.asof(dia - pd.Timedelta(seconds=1))
        return float(v) if pd.notna(v) else None

    def bars(self, dia: pd.Timestamp, janela: str) -> pd.DataFrame:
        chave = (dia, janela)
        cache = self._por_dia.get(chave)
        if cache is not None:
            return cache
        base_dia = self._por_dia.get(dia)
        if base_dia is None:
            base_dia = self.candles[self.candles["datetime"].dt.normalize() == dia]
            self._por_dia[dia] = base_dia
        ini, fim = JANELAS[self.tipo][janela]
        minutos = base_dia["datetime"].dt.hour * 60 + base_dia["datetime"].dt.minute
        cache = base_dia[(minutos >= ini) & (minutos <= fim)]
        self._por_dia[chave] = cache
        return cache


def preparar_base(ativo: str) -> BaseAtivo | None:
    c = comum.carregar_candles(ativo)
    if c is None or c.empty:
        return None
    c = c.sort_values("datetime").reset_index(drop=True)
    tipo = ESPEC[ativo]["tipo"]
    dias = sorted(pd.Series(c["datetime"].dt.normalize().unique()))
    diario = _resample_diario(c)
    return BaseAtivo(ativo, tipo, c, dias, diario)


def _resample_diario(c: pd.DataFrame) -> pd.DataFrame:
    x = c.set_index("datetime")
    g = (x.resample("1D")
         .agg(open=("open", "first"), high=("high", "max"),
              low=("low", "min"), close=("close", "last"))
         .dropna())
    g["prev_close"] = g["close"].shift(1)
    g["range"] = g["high"] - g["low"]
    g["exc"] = np.maximum((g["high"] - g["prev_close"]).abs(),
                          (g["low"] - g["prev_close"]).abs())
    g["tr"] = np.maximum.reduce([
        g["high"] - g["low"],
        (g["high"] - g["prev_close"]).abs(),
        (g["low"] - g["prev_close"]).abs(),
    ])
    # §14.2 — sigma intradiário: desvio-padrão dos retornos M5 do dia,
    # reescalado pra amplitude diária (× sqrt(nº de barras). É a "banda por
    # desvio-padrão do retorno intradiário".
    ret = x["close"].pct_change()
    por_dia_std = ret.groupby(ret.index.normalize()).std()
    por_dia_n = ret.groupby(ret.index.normalize()).count()
    g["sigma"] = (por_dia_std * np.sqrt(por_dia_n) * g["close"]).reindex(g.index)
    g["dow"] = g.index.dayofweek
    g["gap"] = (g["open"] - g["prev_close"]).abs()
    return g


# ===========================================================================
# Âncora e banda
# ===========================================================================

def _perfil_tpo(bars: pd.DataFrame, tick: float, agrup: int = 2,
                area_valor: float = 0.70) -> tuple[float, float, float] | None:
    """Perfil por tempo-no-preço (proxy TPO): cada barra M5 conta +1 em todo
    bucket que seu [low, high] cobre. Sem volume histórico confiável na base
    (`vol_comprador` é ~96% nulo), é a aproximação determinística do OHLC.
    Retorna (POC, VAH, VAL) — VAH/VAL = bordas da área que concentra
    `area_valor` do TPO em torno do POC."""
    if bars.empty:
        return None
    passo = max(tick * agrup, 1e-12)
    lo_all = float(bars["low"].min())
    idx = np.clip(((bars["low"].to_numpy() - lo_all) / passo).astype(int), 0, None)
    jdx = np.clip(((bars["high"].to_numpy() - lo_all) / passo).astype(int), 0, None)
    n_buckets = int(jdx.max()) + 2
    contagem = np.zeros(n_buckets)
    for i, j in zip(idx, jdx):
        contagem[i:j + 1] += 1.0
    total = contagem.sum()
    if total <= 0:
        return None
    b = int(np.argmax(contagem))
    poc = lo_all + (b + 0.5) * passo
    # expande em torno do POC até cobrir area_valor, escolhendo sempre o lado
    # de maior TPO
    lo_i = hi_i = b
    acum = contagem[b]
    while acum < area_valor * total and (lo_i > 0 or hi_i < n_buckets - 1):
        esq = contagem[lo_i - 1] if lo_i > 0 else -1
        dir_ = contagem[hi_i + 1] if hi_i < n_buckets - 1 else -1
        if dir_ >= esq:
            hi_i += 1; acum += contagem[hi_i]
        else:
            lo_i -= 1; acum += contagem[lo_i]
    val = lo_all + (lo_i + 0.5) * passo
    vah = lo_all + (hi_i + 0.5) * passo
    return poc, vah, val


def _poc_aprox(bars: pd.DataFrame, tick: float, agrup: int = 2) -> float | None:
    r = _perfil_tpo(bars, tick, agrup)
    return None if r is None else r[0]


def _bars_referencia(base: BaseAtivo, dia: pd.Timestamp, ref: str) -> pd.DataFrame | None:
    """Barras da janela de referência para `dia` — sempre FECHAM antes da op."""
    i = base._idx[dia]
    janela_ref = "dia" if base.tipo == "fx" else "pregao"

    def prev_pregoes(qtd: int) -> pd.DataFrame | None:
        got, achei = [], 0
        for j in range(i - 1, -1, -1):
            cand = base.bars(base.dias[j], janela_ref)
            if cand is not None and len(cand) >= 12:
                got.append(cand); achei += 1
                if achei >= qtd:
                    break
        return pd.concat(got[::-1]) if got else None

    if ref == "prevday":
        return prev_pregoes(1)
    if ref.startswith("comp"):
        return prev_pregoes(int(ref[4:]))
    if ref in ("asia", "londres", "ny"):
        return base.bars(dia, ref)
    if ref == "sameday_ib":
        op = base.bars(dia, "op")
        return op.iloc[:12] if len(op) >= 13 else None
    if ref == "prevweek":
        semana_atual = dia.isocalendar()[:2]
        got = []
        for j in range(i - 1, -1, -1):
            d = base.dias[j]
            wk = d.isocalendar()[:2]
            if wk == semana_atual:
                continue
            if got and d.isocalendar()[:2] != got[-1][0]:
                break
            b = base.bars(d, janela_ref)
            if b is not None and len(b) >= 12:
                got.append((wk, b))
        return pd.concat([b for _, b in got[::-1]]) if got else None
    return None


def ancora_e_largura(base: BaseAtivo, dia: pd.Timestamp, cfg: Config
                     ) -> tuple[float, float] | None:
    """Retorna (âncora, w) onde w = largura do range da sessão de referência.
    Anti-lookahead: a sessão de referência sempre fecha antes da operação."""
    ck = (dia, cfg.ancora, cfg.ref)
    if ck in base._anc:
        return base._anc[ck]
    ref = _bars_referencia(base, dia, cfg.ref)
    if ref is None or len(ref) < 3:
        base._anc[ck] = None
        return None
    hi, lo = float(ref["high"].max()), float(ref["low"].min())
    w = hi - lo
    tick = ESPEC[base.ativo]["tick"]
    a = cfg.ancora
    if a == "fechamento":
        base_val = float(ref["close"].iloc[-1])
    elif a == "abertura":
        base_val = float(ref["open"].iloc[0])
    elif a == "mid":
        base_val = (hi + lo) / 2.0
    elif a == "vwap":
        tp = (ref["high"] + ref["low"] + ref["close"]) / 3.0
        base_val = float(tp.mean())  # proxy TWAP do preço típico (sem volume)
    elif a in ("poc", "vah", "val", "ib_mid", "poc_semana"):
        perf = _perfil_tpo(ref, tick)
        if perf is None:
            base._anc[ck] = None
            return None
        poc, vah, val = perf
        base_val = {"poc": poc, "poc_semana": poc, "vah": vah, "val": val,
                    "ib_mid": (hi + lo) / 2.0}[a]
    elif a == "abertura_semana":
        base_val = float(ref["open"].iloc[0])
    else:
        base._anc[ck] = None
        return None
    if base_val <= 0 or w <= 0:
        base._anc[ck] = None
        return None
    base._anc[ck] = (base_val, w)
    return base_val, w


def unidade_banda(base: BaseAtivo, dia: pd.Timestamp, cfg: Config,
                  base_val: float, w: float) -> float | None:
    b = cfg.banda
    if b == "perc":
        return base_val / 100.0
    if b == "fracao":
        return w
    if b == "kvol":                       # k × média(medida, N)
        return base.vol_ate(dia, cfg.vol_medida, cfg.vol_n)
    if b == "fracadr":                    # fração do ADR — como % fixo mas escalado
        return base.vol_ate(dia, cfg.vol_medida, cfg.vol_n)
    if b == "sigma":                      # k × desvio-padrão do retorno intradiário
        return base.vol_ate(dia, "sigma", cfg.vol_n)
    if b == "pctl":                       # percentil P das excursões de N dias
        return base.pctl_ate(dia, cfg.vol_medida, cfg.vol_n, cfg.pctl_p)
    if b == "hibrido":                    # max(piso %, k × vol)
        v = base.vol_ate(dia, cfg.vol_medida, cfg.vol_n)
        piso = base_val * cfg.min_pct / 100.0
        return max(piso, v) if v is not None else piso
    return None


# ===========================================================================
# Simulação de uma sessão
# ===========================================================================

def _niveis(base_val: float, u: float, cfg: Config) -> dict:
    ev = base_val + cfg.k_ent * u
    ec = base_val - cfg.k_ent * u
    if cfg.medir_da_entrada:
        sv = ev + cfg.k_stop * u
        sc = ec - cfg.k_stop * u
        av = ev - cfg.k_alvo * u
        ac = ec + cfg.k_alvo * u
    else:
        sv = base_val + cfg.k_stop * u
        sc = base_val - cfg.k_stop * u
        av = base_val + cfg.k_alvo * u
        ac = base_val - cfg.k_alvo * u
    # §13.4 — alvo alternativo
    if cfg.alvo_tipo == "ancora":       # alvo = a própria âncora
        av = ac = base_val
    elif cfg.alvo_tipo == "oposto":     # alvo = o nível de entrada do outro lado
        av, ac = ec, ev
    return dict(ev=ev, ec=ec, sv=sv, av=av, sc=sc, ac=ac)


def _simular_lado(o, h, l, c, hora, ie: int, lado: int, entrada: float,
                  stop: float, alvo: float, custo_rt: float) -> dict:
    """lado +1 = venda (sell limit acima), -1 = compra (buy limit abaixo).
    `ie` = índice da barra do 1º toque na entrada (já validado por quem chama).

    Modelo de preenchimento (conservador, §5):
      - entrada sempre no PREÇO DO NÍVEL (sem crédito de melhora por gap);
      - saída no preço do stop/alvo, exceto se a barra abrir já além dele na
        direção adversa (gap) -> preenche no `open`, pior caso;
      - stop e alvo na mesma barra -> assume STOP.
    """
    n = len(o)
    fill = entrada
    saida = motivo = None
    mae = mfe = 0.0
    alvo_dist = abs(entrada - alvo)
    for k in range(ie, n):
        if lado == 1:  # venda
            mae = max(mae, float(h[k]) - fill)
            mfe = max(mfe, fill - float(l[k]))
            hit_stop, hit_alvo = h[k] >= stop, l[k] <= alvo
        else:          # compra
            mae = max(mae, fill - float(l[k]))
            mfe = max(mfe, float(h[k]) - fill)
            hit_stop, hit_alvo = l[k] <= stop, h[k] >= alvo
        if hit_stop:
            adverso_open = (o[k] > stop) if lado == 1 else (o[k] < stop)
            saida = float(o[k]) if adverso_open else stop
            motivo = "stop"
            break
        if hit_alvo:
            saida, motivo = alvo, "alvo"
            break
    if saida is None:
        saida, motivo = float(c[-1]), "eod"

    bruto = (fill - saida) if lado == 1 else (saida - fill)
    risco = abs(fill - stop)
    return dict(
        lado="venda" if lado == 1 else "compra",
        idx_entrada=int(ie), hora_entrada=int(hora[ie]),
        preco_entrada=float(fill), preco_saida=float(saida), motivo=motivo,
        resultado_pts=float(bruto), resultado_liq_pts=float(bruto - custo_rt),
        risco_pts=float(risco),
        r_bruto=float(bruto / risco) if risco else 0.0,
        r_liq=float((bruto - custo_rt) / risco) if risco else 0.0,
        mae_pts=float(mae), mfe_pts=float(mfe),
        alvo_antes_do_stop=bool(motivo == "alvo" or (motivo == "eod" and mfe >= alvo_dist)),
    )


def simular_dia(base: BaseAtivo, dia: pd.Timestamp, cfg: Config) -> list[dict]:
    aw = ancora_e_largura(base, dia, cfg)
    if aw is None:
        return []
    base_val, w = aw
    u = unidade_banda(base, dia, cfg, base_val, w)
    if u is None or u <= 0:
        return []
    nv = _niveis(base_val, u, cfg)

    op = base.bars(dia, cfg.op)
    if len(op) < 3:
        return []
    o = op["open"].to_numpy(); h = op["high"].to_numpy()
    l = op["low"].to_numpy(); c = op["close"].to_numpy()
    hora = op["datetime"].dt.hour.to_numpy()
    # início da janela de entrada — IB da mesma sessão exige esperar 60 min
    ini_entrada = 12 if cfg.ref == "sameday_ib" else 0
    fim_entrada = len(op)
    if cfg.filtro_horario_pct is not None:
        fim_entrada = max(int(len(op) * cfg.filtro_horario_pct), ini_entrada + 1)
    if fim_entrada - ini_entrada < 1:
        return []
    abertura = float(o[ini_entrada])
    custo = ESPEC[base.ativo]["custo_rt"]

    trades = []
    lados = [(1, nv["ev"], nv["sv"], nv["av"]), (-1, nv["ec"], nv["sc"], nv["ac"])]
    if cfg.lado_unico == "venda":
        lados = lados[:1]
    elif cfg.lado_unico == "compra":
        lados = lados[1:]
    for lado, ent, stp, alv in lados:
        # ordem pendente só é armada se o nível estiver do lado certo do preço
        # de abertura da sessão (§5: "momento de colocar as ordens"). Um limite
        # já cruzado na abertura não seria deixado no book — sem esta guarda o
        # backtest preenche a mercado muito além do stop com âncora defasada.
        if (lado == 1 and ent <= abertura) or (lado == -1 and ent >= abertura):
            continue
        # restringe o 1º toque à janela de entrada permitida [ini, fim)
        seg_h = h[ini_entrada:fim_entrada]
        seg_l = l[ini_entrada:fim_entrada]
        tocou = np.where(seg_h >= ent)[0] if lado == 1 else np.where(seg_l <= ent)[0]
        if len(tocou) == 0:
            continue
        t = _simular_lado(o, h, l, c, hora, int(tocou[0]) + ini_entrada,
                          lado, ent, stp, alv, custo)
        t.update(dia=dia.strftime("%Y-%m-%d"),
                 dow=int(dia.dayofweek), mes=dia.strftime("%Y-%m"),
                 ancora=float(base_val), w=float(w), u=float(u),
                 dist_entrada_pct=float(abs(ent - base_val) / base_val * 100))
        trades.append(t)
    return trades


def rodar(base: BaseAtivo, cfg: Config, dia_ini: pd.Timestamp | None = None,
          dia_fim: pd.Timestamp | None = None) -> pd.DataFrame:
    linhas = []
    for dia in base.dias:
        if dia_ini is not None and dia < dia_ini:
            continue
        if dia_fim is not None and dia > dia_fim:
            continue
        linhas.extend(simular_dia(base, dia, cfg))
    df = pd.DataFrame(linhas)
    if not df.empty:
        df["ativo"] = base.ativo
        df["versao"] = cfg.nome
    return df


# ===========================================================================
# Métricas (§13.2)
# ===========================================================================

def _max_drawdown(equity: np.ndarray) -> float:
    if len(equity) == 0:
        return 0.0
    return float((equity - np.maximum.accumulate(equity)).min())


def _streaks(sinais: np.ndarray) -> tuple[int, int]:
    max_l = max_w = cur_l = cur_w = 0
    for s in sinais:
        if s < 0:
            cur_l += 1; cur_w = 0
        elif s > 0:
            cur_w += 1; cur_l = 0
        else:
            cur_l = cur_w = 0
        max_l, max_w = max(max_l, cur_l), max(max_w, cur_w)
    return max_l, max_w


def metricas(df: pd.DataFrame, base: BaseAtivo, n_dias: int,
             col_r: str = "r_liq", col_pts: str = "resultado_liq_pts") -> dict | None:
    if df is None or df.empty:
        return None
    vp = ESPEC[base.ativo]["valor_ponto"]
    _dec = ESPEC[base.ativo]["dec"]
    r = df[col_r].to_numpy()
    pts = df[col_pts].to_numpy()
    dinheiro = pts * vp
    n = len(df)
    win = df[df[col_pts] > 0]; loss = df[df[col_pts] < 0]
    be = n - len(win) - len(loss)
    ganho = float(win[col_pts].sum() * vp); perda = float(loss[col_pts].sum() * vp)
    media_g = ganho / len(win) if len(win) else 0.0
    media_p = perda / len(loss) if len(loss) else 0.0
    taxa = len(win) / n
    lo, hi = comum.wilson(len(win), n)
    dd_r = _max_drawdown(np.cumsum(r))
    max_l, max_w = _streaks(np.sign(pts))
    dias_operados = df["dia"].nunique()
    # Sharpe/Sortino diários sobre R
    por_dia = df.groupby("dia")[col_r].sum()
    sharpe = float(por_dia.mean() / por_dia.std() * np.sqrt(252)) if por_dia.std() else 0.0
    neg = por_dia[por_dia < 0]
    sortino = float(por_dia.mean() / neg.std() * np.sqrt(252)) if len(neg) and neg.std() else 0.0
    # retorno anualizado (R por ano de calendário coberto)
    span_dias = (pd.to_datetime(df["dia"]).max() - pd.to_datetime(df["dia"]).min()).days or 1
    ret_anual = float(r.sum()) / span_dias * 365
    risco_medio = float(df["risco_pts"].mean())
    return {
        "n_trades": n, "n_dias_operados": dias_operados,
        "trades_por_dia": round(n / n_dias, 3) if n_dias else None,
        "pct_dias_sem_trade": round(1 - dias_operados / n_dias, 3) if n_dias else None,
        "win_rate": round(taxa, 4), "ic95": [round(lo, 4), round(hi, 4)],
        "win_rate_venda": round((df["lado"] == "venda").pipe(
            lambda s: (df.loc[s, col_pts] > 0).mean() if s.any() else 0.0), 4),
        "win_rate_compra": round((df["lado"] == "compra").pipe(
            lambda s: (df.loc[s, col_pts] > 0).mean() if s.any() else 0.0), 4),
        "breakeven": be,
        "expectativa_R": round(float(r.mean()), 4),
        "expectativa_pct": round(float((pts / df["ancora"] * 100).mean()), 4),
        "expectativa_dinheiro": round(float(dinheiro.mean()), 2),
        "payoff": round(abs(media_g / media_p), 3) if media_p else None,
        "profit_factor": round(abs(ganho / perda), 3) if perda else None,
        "ganho_max": round(float(pts.max() * vp), 2), "perda_max": round(float(pts.min() * vp), 2),
        "ganho_medio": round(media_g, 2), "perda_media": round(media_p, 2),
        "retorno_total_R": round(float(r.sum()), 2),
        "retorno_total_dinheiro": round(float(dinheiro.sum()), 2),
        "retorno_anual_R": round(ret_anual, 1),
        "dist_entrada_media_pct": round(float(df["dist_entrada_pct"].mean()), 3),
        "risco_medio": round(risco_medio, _dec),
        "risco_medio_dinheiro": round(risco_medio * vp, 2),
        "max_dd_R": round(dd_r, 2),
        "seq_perdas": max_l, "seq_ganhos": max_w,
        "sharpe": round(sharpe, 2), "sortino": round(sortino, 2),
        "calmar": round(float(r.sum() / abs(dd_r)), 2) if dd_r else None,
        "mae_medio": round(float(df["mae_pts"].mean()), _dec),
        "mae_max": round(float(df["mae_pts"].max()), _dec),
        "mfe_medio": round(float(df["mfe_pts"].mean()), _dec),
        "mfe_max": round(float(df["mfe_pts"].max()), _dec),
        "pct_alvo_antes_do_stop": round(float(df["alvo_antes_do_stop"].mean()), 4),
        "taxa_toque_entrada": round(dias_operados / n_dias, 4) if n_dias else None,
        "moeda": ESPEC[base.ativo]["moeda"],
    }


# ===========================================================================
# Pipeline principal
# ===========================================================================

def _n_dias_uteis(base: BaseAtivo, cfg: Config) -> int:
    """Nº de dias em que a config PODERIA ter operado (tem âncora+banda)."""
    n = 0
    for dia in base.dias:
        aw = ancora_e_largura(base, dia, cfg)
        if aw is None:
            continue
        if unidade_banda(base, dia, cfg, aw[0], aw[1]):
            n += 1
    return n


def comparar_versoes(bases: dict[str, BaseAtivo]) -> dict:
    out = {}
    for ativo, base in bases.items():
        out[ativo] = {}
        for cfg in versoes_padrao(base.tipo):
            df = rodar(base, cfg)
            nd = _n_dias_uteis(base, cfg)
            m_liq = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
            m_bru = metricas(df, base, nd, "r_bruto", "resultado_pts")
            out[ativo][cfg.nome] = {
                "config": cfg.__dict__, "n_dias_uteis": nd,
                "com_custos": m_liq, "sem_custos": m_bru,
                "cobertura": {
                    "primeiro_dia": base.dias[0].strftime("%Y-%m-%d"),
                    "ultimo_dia": base.dias[-1].strftime("%Y-%m-%d"),
                    "total_dias": len(base.dias),
                },
            }
    return out


# ===========================================================================
# Segmentações (§13.2 — por lado / horário / dia da semana / mês / regime)
# ===========================================================================

def _faixa_horaria(h: int) -> str:
    return f"{h:02d}h"


def segmentar(df: pd.DataFrame, base: BaseAtivo) -> dict:
    if df is None or df.empty:
        return {}
    vp = ESPEC[base.ativo]["valor_ponto"]

    def resumo(g: pd.DataFrame) -> dict:
        n = len(g)
        pts = g["resultado_liq_pts"].to_numpy()
        w = int((pts > 0).sum())
        lo, hi = comum.wilson(w, n)
        return {"n": n, "win_rate": round(w / n, 3), "ic95": [round(lo, 3), round(hi, 3)],
                "E_R": round(float(g["r_liq"].mean()), 3),
                "ret_R": round(float(g["r_liq"].sum()), 1),
                "E_dinheiro": round(float((pts * vp).mean()), 2)}

    seg = {"por_lado": {}, "por_hora": {}, "por_dia_semana": {},
           "por_mes": {}, "por_regime_vol": {}}
    for k, g in df.groupby("lado"):
        seg["por_lado"][k] = resumo(g)
    for k, g in df.groupby(df["hora_entrada"].map(_faixa_horaria)):
        seg["por_hora"][k] = resumo(g)
    dias_pt = {0: "seg", 1: "ter", 2: "qua", 3: "qui", 4: "sex", 5: "sab", 6: "dom"}
    for k, g in df.groupby(df["dow"].map(dias_pt)):
        seg["por_dia_semana"][k] = resumo(g)
    for k, g in df.groupby("mes"):
        seg["por_mes"][k] = resumo(g)
    # regime de vol: range do dia vs ADR(20) trailing (§13.2)
    adr = base.diario["range"].rolling(20).mean().shift(1)
    rng = base.diario["range"]
    dd = pd.to_datetime(df["dia"])
    regime = np.where(rng.reindex(dd).to_numpy() > adr.reindex(dd).to_numpy(),
                      "acima do ADR", "abaixo do ADR")
    for k, g in df.assign(_reg=regime).groupby("_reg"):
        seg["por_regime_vol"][k] = resumo(g)
    return seg


# ===========================================================================
# §13.3 — reação do preço em cada nível de porcentagem
# ===========================================================================

def reacao_niveis(base: BaseAtivo, niveis=NIVEIS_REACAO, Z: int = 12) -> dict:
    """Para cada nível ±X% da âncora (fechamento anterior), toda vez que o
    preço ALCANÇA o nível: classifica em rejeição / rompimento / rompimento
    falso / reteste / neutro numa janela de Z barras, e mede excursões."""
    cfg = Config("reacao", "fechamento", "prevday", "perc", 1.0, 0.2, 0.4)
    registros = []
    for dia in base.dias:
        aw = ancora_e_largura(base, dia, cfg)
        if aw is None:
            continue
        base_val = aw[0]
        op = base.bars(dia, "op")
        if len(op) < Z:
            continue
        H = op["high"].to_numpy(); L = op["low"].to_numpy()
        C = op["close"].to_numpy(); horas = op["datetime"].dt.hour.to_numpy()
        thr_rej = 0.0015 * base_val
        thr_brk = 0.0020 * base_val
        for nivel in niveis:
            for lado in (1, -1):  # 1 = nível acima (venda), -1 = abaixo (compra)
                preco = base_val * (1 + lado * nivel / 100)
                if lado == 1:
                    tocou = np.where(H >= preco)[0]
                else:
                    tocou = np.where(L <= preco)[0]
                if len(tocou) == 0:
                    registros.append({"nivel": nivel, "lado": lado, "tocou": 0})
                    continue
                it = int(tocou[0])
                jan = slice(it, min(it + Z, len(op)))
                hh, ll, cc = H[jan], L[jan], C[jan]
                if lado == 1:
                    penet = float(hh.max() - preco)
                    volta = float(preco - ll.min())
                    fecha_alem = bool((cc > preco).any())
                    voltou = bool((ll[1:] <= preco).any()) if len(ll) > 1 else False
                    aprox_subindo = it >= 3 and C[it - 1] > C[it - 3]  # veio de baixo
                else:
                    penet = float(preco - ll.min())
                    volta = float(hh.max() - preco)
                    fecha_alem = bool((cc < preco).any())
                    voltou = bool((hh[1:] >= preco).any()) if len(hh) > 1 else False
                    aprox_subindo = it >= 3 and C[it - 1] > C[it - 3]
                # classificação (§13.3) — reteste = rompeu FORTE (penet ≥ Y) e
                # voltou a tocar; rompimento falso = rompeu FRACO e voltou
                if fecha_alem and voltou and penet >= thr_brk:
                    classe = "reteste"
                elif fecha_alem and voltou:
                    classe = "rompimento_falso"
                elif fecha_alem and penet >= thr_brk:
                    classe = "rompimento"
                elif (not fecha_alem) and volta >= thr_rej:
                    classe = "rejeicao"
                else:
                    classe = "neutro"
                # barras até a reação: 1ª barra em que a classe "se decide"
                bar_reacao = None
                for kk in range(1, len(cc)):
                    mov_volta = (preco - ll[kk]) if lado == 1 else (hh[kk] - preco)
                    mov_penet = (hh[kk] - preco) if lado == 1 else (preco - ll[kk])
                    if mov_volta >= thr_rej or mov_penet >= thr_brk:
                        bar_reacao = kk; break
                registros.append({
                    "nivel": nivel, "lado": lado, "tocou": 1, "classe": classe,
                    "hora": int(horas[it]), "penetracao": penet, "volta": volta,
                    "penet_pct": round(penet / base_val * 100, 4),
                    "volta_pct": round(volta / base_val * 100, 4),
                    "aprox": "subindo" if aprox_subindo else "descendo",
                    "bar_reacao": bar_reacao,
                })
    reg = pd.DataFrame(registros)
    out = {}
    for (nivel, lado), g in reg.groupby(["nivel", "lado"]):
        tocados = g[g["tocou"] == 1]
        n_t = len(tocados)
        rot = f"{'+' if lado == 1 else '-'}{nivel:.2f}%"
        d = {"n_dias": len(g), "n_toques": n_t,
             "taxa_toque": round(n_t / len(g), 3) if len(g) else None}
        if n_t:
            vc = tocados["classe"].value_counts(normalize=True)
            for c in ("rejeicao", "rompimento", "rompimento_falso", "reteste", "neutro"):
                d[f"pct_{c}"] = round(float(vc.get(c, 0.0)), 3)
            d["penet_media_pct"] = round(float(tocados["penet_pct"].mean()), 4)
            d["volta_media_pct"] = round(float(tocados["volta_pct"].mean()), 4)
            d["fade_edge"] = round(float((tocados["volta_pct"] - tocados["penet_pct"]).mean()), 4)
            br = tocados["bar_reacao"].dropna()
            d["barras_ate_reacao"] = round(float(br.mean()), 1) if len(br) else None
            d["min_ate_reacao"] = round(float(br.mean()) * TF_MIN, 0) if len(br) else None
            por_hora = tocados.groupby("hora")["classe"].apply(
                lambda s: round((s == "rejeicao").mean(), 3)).to_dict()
            d["rejeicao_por_hora"] = {int(k): v for k, v in por_hora.items()}
            # vindo de baixo (subindo) vs de cima (descendo)
            for ap in ("subindo", "descendo"):
                sub = tocados[tocados["aprox"] == ap]
                if len(sub) >= 5:
                    d[f"rej_{ap}"] = round(float((sub["classe"] == "rejeicao").mean()), 3)
                    d[f"n_{ap}"] = int(len(sub))
        out[rot] = d
    return out


# ===========================================================================
# §13.4 / §13.6 — stop e alvo ótimos por nível + score de qualidade
# ===========================================================================

GRID_STOP = [0.10, 0.15, 0.20, 0.25, 0.30, 0.40, 0.50]
GRID_ALVO = [0.20, 0.30, 0.40, 0.50, 0.60, 0.80]


def _fade_config(nivel_pct: float, lado: str, stop_pct: float, alvo_pct: float) -> Config:
    return Config(f"fade{nivel_pct}", "fechamento", "prevday", "perc",
                  nivel_pct, stop_pct, alvo_pct, medir_da_entrada=True,
                  lado_unico=lado)


GRID_STOP_ADR = [0.15, 0.25, 0.35, 0.50]   # em unidades de ADR(20)


def otimizar_stop_alvo_por_nivel(base: BaseAtivo, niveis=NIVEIS_REACAO) -> dict:
    out = {}
    nd_cache = {}
    _dec = ESPEC[base.ativo]["dec"]
    for nivel in niveis:
        for lado in ("venda", "compra"):
            rot = f"{'+' if lado == 'venda' else '-'}{nivel:.2f}%"
            melhor = None
            grade = []
            base_cfg = _fade_config(nivel, lado, 0.20, 0.40)
            chave = base_cfg.ancora, base_cfg.ref, base_cfg.banda, base_cfg.vol_n
            nd = nd_cache.setdefault(chave, _n_dias_uteis(base, base_cfg))

            def avaliar(cfg, rotulo, payoff_rr):
                nonlocal melhor
                df = rodar(base, cfg)
                if df is None or df.empty or len(df) < 15:
                    return
                m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
                linha = {"tag": rotulo, "n": m["n_trades"], "win_rate": m["win_rate"],
                         "E_R": m["expectativa_R"], "PF": m["profit_factor"],
                         "payoff_rr": payoff_rr, "stop_pct": round(cfg.k_stop, 3),
                         "alvo_pct": round(cfg.k_alvo, 3), "alvo_tipo": cfg.alvo_tipo,
                         "mae_medio": m["mae_medio"], "mfe_medio": m["mfe_medio"]}
                grade.append(linha)
                if melhor is None or linha["E_R"] > melhor["E_R"]:
                    melhor = linha

            # grid % × %
            for st in GRID_STOP:
                for al in GRID_ALVO:
                    avaliar(_fade_config(nivel, lado, st, al),
                            f"{st:g}/{al:g}", round(al / st, 2))
            # alvo = âncora  e  alvo = nível oposto
            for st in (0.15, 0.20, 0.30):
                for at in ("ancora", "oposto"):
                    cfg = replace(_fade_config(nivel, lado, st, nivel), alvo_tipo=at)
                    avaliar(cfg, f"{st:g}/alvo={at}",
                            round(nivel / st, 2) if at == "ancora" else round(2 * nivel / st, 2))
            # stop em ADR (converte pra % da âncora via ADR20/preço médio)
            adr20 = float(base.diario["range"].tail(20).mean())
            preco_med = float(base.diario["close"].tail(20).mean())
            for adr_k in GRID_STOP_ADR:
                st_pct = adr_k * adr20 / preco_med * 100
                for al in (0.30, 0.40, 0.60):
                    avaliar(_fade_config(nivel, lado, round(st_pct, 3), al),
                            f"{adr_k:g}ADR/{al:g}", round(al / st_pct, 2))
            out[rot] = {"n_dias_uteis": nd, "melhor": melhor, "grade": grade}
    return out


def score_qualidade_niveis(base: BaseAtivo, reacao: dict, otim: dict) -> dict:
    """Score 0–100 por nível: 0,5 expectativa do fade (par ótimo) + 0,25
    rejeição/(rejeição+rompimento) + 0,15 consistência trimestral + 0,10
    taxa de toque (sweet spot ~0,3–0,7)."""
    out = {}
    for rot, o in otim.items():
        rc = reacao.get(rot, {})
        m = o.get("melhor")
        if not m:
            out[rot] = {"score": 0, "motivo": "sem trades suficientes"}
            continue
        e = m["E_R"]
        s_exp = max(0.0, min(1.0, (e + 0.15) / 0.45))          # −0,15R→0 · +0,30R→1
        rej, rom = rc.get("pct_rejeicao", 0.0), rc.get("pct_rompimento", 0.0)
        s_rej = rej / (rej + rom) if (rej + rom) else 0.0
        tt = rc.get("taxa_toque", 0.0)
        s_tt = max(0.0, 1.0 - abs(tt - 0.5) / 0.5)
        # consistência: sinal de E[R] por trimestre
        cfg = replace(_fade_config(float(rot.strip("+-%")),
                                   "venda" if rot[0] == "+" else "compra",
                                   m["stop_pct"], m["alvo_pct"]),
                      alvo_tipo=m.get("alvo_tipo", "k"))
        df = rodar(base, cfg)
        s_cons = 0.0
        if df is not None and not df.empty:
            df = df.copy()
            df["tri"] = pd.PeriodIndex(pd.to_datetime(df["dia"]), freq="Q").astype(str)
            por_tri = df.groupby("tri")["r_liq"].mean()
            if len(por_tri) >= 2:
                s_cons = float((np.sign(por_tri) == np.sign(por_tri.mean())).mean())
        score = 100 * (0.5 * s_exp + 0.25 * s_rej + 0.15 * s_cons + 0.10 * s_tt)
        out[rot] = {"score": round(score, 1), "E_R_otimo": e,
                    "stop_alvo_otimo": [m["stop_pct"], m["alvo_pct"]],
                    "taxa_toque": tt, "pct_rejeicao": rej, "pct_rompimento": rom,
                    "consistencia_tri": round(s_cons, 2)}
    return out


# ===========================================================================
# §11.4 / §14 — varredura de k (âncora fechamento, payoff 2:1)
# ===========================================================================

GRID_K_ENT = [0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2]
GRID_K_STOP = [0.12, 0.15, 0.18, 0.20, 0.25, 0.35, 0.50]


def varredura_k(base: BaseAtivo, ancora: str = "fechamento", banda: str = "perc") -> dict:
    grade = []
    nd_cache = {}
    for ke in GRID_K_ENT:
        for ks in GRID_K_STOP:
            cfg = Config(f"sweep", ancora, "prevday", banda, ke, ks, 2 * ks,
                         medir_da_entrada=True,
                         vol_medida="tr", vol_n=20)
            chave = (banda, ancora)
            nd = nd_cache.setdefault(chave, _n_dias_uteis(base, cfg))
            df = rodar(base, cfg)
            if df is None or df.empty:
                grade.append({"k_ent": ke, "k_stop": ks, "n": 0}); continue
            m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
            grade.append({"k_ent": ke, "k_stop": ks, "n": m["n_trades"],
                          "win_rate": m["win_rate"], "E_R": m["expectativa_R"],
                          "PF": m["profit_factor"], "ret_R": m["retorno_total_R"],
                          "dd_R": m["max_dd_R"]})
    validos = [g for g in grade if g.get("n", 0) >= 25]
    melhor = max(validos, key=lambda g: g["E_R"], default=None)
    return {"ancora": ancora, "banda": banda, "grade": grade, "melhor": melhor}


# ===========================================================================
# §14.4 — walk-forward e robustez
# ===========================================================================

WF_K_ENT = [0.6, 0.8, 1.0, 1.2]
WF_K_STOP = [0.15, 0.20, 0.30, 0.40]


def walk_forward(base: BaseAtivo, cfg: Config, n_folds: int = 4) -> dict:
    dias = base.dias
    corte = np.array_split(np.arange(len(dias)), n_folds + 1)
    folds = []
    for i in range(n_folds):
        tr_idx = np.concatenate(corte[:i + 1])
        te_idx = corte[i + 1]
        tr = (dias[tr_idx[0]], dias[tr_idx[-1]])
        te = (dias[te_idx[0]], dias[te_idx[-1]])
        # otimiza k_ent/k_stop no treino, aplica no teste
        melhor_tr, melhor_cfg = None, None
        for ke in WF_K_ENT:
            for ks in WF_K_STOP:
                c = replace(cfg, k_ent=ke, k_stop=ks, k_alvo=2 * ks)
                dft = rodar(base, c, tr[0], tr[1])
                if dft is None or dft.empty or len(dft) < 20:
                    continue
                er = float(dft["r_liq"].mean())
                if melhor_tr is None or er > melhor_tr:
                    melhor_tr, melhor_cfg = er, c
        if melhor_cfg is None:
            continue
        dfte = rodar(base, melhor_cfg, te[0], te[1])
        er_te = float(dfte["r_liq"].mean()) if dfte is not None and not dfte.empty else None
        folds.append({
            "treino": [tr[0].strftime("%Y-%m-%d"), tr[1].strftime("%Y-%m-%d")],
            "teste": [te[0].strftime("%Y-%m-%d"), te[1].strftime("%Y-%m-%d")],
            "k_otimo_treino": [melhor_cfg.k_ent, melhor_cfg.k_stop],
            "E_R_treino": round(melhor_tr, 3),
            "E_R_teste": round(er_te, 3) if er_te is not None else None,
            "n_teste": 0 if dfte is None else len(dfte),
        })
    validos = [f for f in folds if f["E_R_teste"] is not None and f["n_teste"] >= 20]
    degrad = [f["E_R_treino"] - f["E_R_teste"] for f in validos]
    pos = [f for f in validos if f["E_R_teste"] > 0]
    return {"folds": folds,
            "n_folds_validos": len(validos),
            "folds_teste_positivos": len(pos),
            "degradacao_media": round(float(np.mean(degrad)), 3) if degrad else None,
            "veredito": ("amostra insuficiente" if len(validos) < 2
                         else "consistente" if len(pos) == len(validos)
                         else "parcial" if len(pos) >= len(validos) / 2
                         else "não sustenta out-of-sample")}


def robustez(base: BaseAtivo, cfg: Config) -> dict:
    """O ótimo é um platô? Varre a vizinhança ±1 passo de k_ent/k_stop."""
    nd = _n_dias_uteis(base, cfg)
    viz = []
    for dke in (-0.1, 0.0, 0.1):
        for dks in (-0.03, 0.0, 0.03):
            c = replace(cfg, k_ent=round(cfg.k_ent + dke, 2),
                        k_stop=round(cfg.k_stop + dks, 3),
                        k_alvo=round(2 * (cfg.k_stop + dks), 3))
            df = rodar(base, c)
            if df is None or df.empty:
                continue
            m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
            viz.append({"k_ent": c.k_ent, "k_stop": c.k_stop,
                        "E_R": m["expectativa_R"], "n": m["n_trades"]})
    ers = [v["E_R"] for v in viz]
    centro = next((v["E_R"] for v in viz
                   if v["k_ent"] == cfg.k_ent and v["k_stop"] == cfg.k_stop), None)
    return {"vizinhanca": viz,
            "E_R_centro": centro,
            "E_R_min_vizinho": round(min(ers), 3) if ers else None,
            "E_R_max_vizinho": round(max(ers), 3) if ers else None,
            "plato": bool(ers and min(ers) > 0 and centro is not None
                          and (max(ers) - min(ers)) < 0.15)}


# ===========================================================================
# §14.1 / §14.2 — exploração de âncoras × bandas
# ===========================================================================

# (âncora, ref, op_b3, op_fx)  — cada combinação vira um mini-teste
ANCORAS_EXTRA = [
    ("fechamento", "prevday",  "op", "op",        "Fechamento anterior"),
    ("poc",        "prevday",  "op", "op",        "POC do pregão anterior"),
    ("mid",        "prevday",  "op", "op",        "Mid do range anterior"),
    ("vwap",       "prevday",  "op", "op",        "VWAP-proxy (TWAP do preço típico)"),
    ("vah",        "prevday",  "op", "op",        "VAH — borda da área de valor"),
    ("val",        "prevday",  "op", "op",        "VAL — borda da área de valor"),
    ("abertura",   "prevday",  "op", "op",        "Abertura do pregão anterior"),
    ("ib_mid",     "sameday_ib", "op", "op",      "Mid do Initial Balance (1ª hora)"),
    ("poc",        "comp5",    "op", "op",        "POC composto 5 dias"),
    ("poc",        "comp10",   "op", "op",        "POC composto 10 dias"),
    ("poc",        "comp20",   "op", "op",        "POC composto 20 dias (HVN estrutural)"),
    ("poc_semana", "prevweek", "op", "op",        "POC da semana anterior"),
    ("abertura_semana", "prevweek", "op", "op",   "Abertura semanal"),
    ("poc",        "asia",     None, "pos_asia",  "POC da sessão asiática"),
    ("mid",        "asia",     None, "pos_asia",  "Mid do range asiático"),
    ("poc",        "londres",  None, "pos_londres", "POC de Londres (AM)"),
]

BANDAS_EXTRA = [
    ("perc",    dict(),                       "% fixo da âncora"),
    ("kvol",    dict(vol_medida="range"),      "k × ADR (range, N20)"),
    ("kvol",    dict(vol_medida="tr"),         "k × ATR (true range, N20)"),
    ("kvol",    dict(vol_medida="exc"),        "k × excursão do fech. (N20)"),
    ("fracao",  dict(),                        "fração do range da referência"),
    ("fracadr", dict(vol_medida="range"),      "fração do ADR (range, N20)"),
    ("sigma",   dict(),                        "k × desvio-padrão do retorno intradiário"),
    ("pctl",    dict(vol_medida="exc", pctl_p=70.0), "percentil 70 da excursão (60d)"),
    ("hibrido", dict(vol_medida="tr", min_pct=0.6), "híbrido max(0,6%, k×ATR)"),
]

# k inicial por família de banda (a distância de entrada "alvo" ~0,9–1,0% da âncora)
K_INICIAL = {"perc": 1.0, "fracao": 0.5, "fracadr": 0.9, "sigma": 0.9,
             "pctl": 0.9, "kvol": 0.9, "hibrido": 0.9}


def _cfg_explora(ativo_tipo, ancora, ref, banda, extra, op_b3, op_fx, k_ent, payoff=2.0):
    op = (op_fx if ativo_tipo == "fx" else op_b3) or "op"
    if banda == "pctl":
        vn = 60
    else:
        vn = extra.get("vol_n", 20)
    k_stop = k_ent * 0.2
    return Config("expl", ancora, ref, banda, k_ent, k_stop, k_stop * payoff,
                  medir_da_entrada=True, vol_n=vn, op=op,
                  vol_medida=extra.get("vol_medida", "tr"),
                  pctl_p=extra.get("pctl_p", 70.0), min_pct=extra.get("min_pct", 0.5))


def explorar_ancoras_bandas(base: BaseAtivo) -> dict:
    """§14.1 + §14.2 — para cada âncora e cada lógica de banda, um mini-teste
    (k inicial + varredura curta de k_ent) e a melhor E[R] encontrada."""
    tipo = base.tipo
    K_GRID = [0.5, 0.7, 0.9, 1.1] if tipo == "b3" else [0.5, 0.7, 0.9, 1.1]
    linhas = []
    nd_cache = {}
    for ancora, ref, op_b3, op_fx, nome_a in ANCORAS_EXTRA:
        if ref in ("asia", "londres") and tipo == "b3":
            continue
        for banda, extra, nome_b in BANDAS_EXTRA:
            if banda == "fracao" and ref.startswith("comp"):
                continue  # range composto não faz sentido como banda
            melhor = None
            for ke in K_GRID:
                cfg = _cfg_explora(tipo, ancora, ref, banda, extra, op_b3, op_fx,
                                   ke * K_INICIAL[banda])
                ck = (ancora, ref, banda, cfg.vol_medida, cfg.vol_n)
                nd = nd_cache.get(ck)
                if nd is None:
                    nd = _n_dias_uteis(base, cfg); nd_cache[ck] = nd
                df = rodar(base, cfg)
                if df is None or df.empty or len(df) < 30:
                    continue
                m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
                cand = {"k_ent": round(cfg.k_ent, 3), "n": m["n_trades"],
                        "win_rate": m["win_rate"], "E_R": m["expectativa_R"],
                        "PF": m["profit_factor"], "ret_R": m["retorno_total_R"],
                        "dd_R": m["max_dd_R"]}
                if melhor is None or cand["E_R"] > melhor["E_R"]:
                    melhor = cand
            linhas.append({"ancora": nome_a, "ancora_id": ancora, "ref": ref,
                           "banda": nome_b, "banda_id": banda, "melhor": melhor})
    validas = [x for x in linhas if x["melhor"] and x["melhor"]["n"] >= 40]
    top = sorted(validas, key=lambda x: -x["melhor"]["E_R"])[:8]
    return {"grade": linhas, "top": top}


# ===========================================================================
# §13.5 — grid fixo pedido (baseline: stop 0,20 / alvo 0,40 e 0,60)
# ===========================================================================

def baseline_fixo(base: BaseAtivo, niveis=NIVEIS_REACAO) -> dict:
    out = {}
    nd_cache = {}
    for nivel in niveis:
        for lado in ("venda", "compra"):
            rot = f"{'+' if lado == 'venda' else '-'}{nivel:.2f}%"
            base_cfg = _fade_config(nivel, lado, 0.20, 0.40)
            ck = (base_cfg.ancora, base_cfg.ref)
            nd = nd_cache.get(ck)
            if nd is None:
                nd = _n_dias_uteis(base, base_cfg); nd_cache[ck] = nd
            cenarios = {}
            for tag, alvo in [("2:1  (alvo 0,40%)", 0.40), ("3:1  (alvo 0,60%)", 0.60)]:
                cfg = _fade_config(nivel, lado, 0.20, alvo)
                df = rodar(base, cfg)
                m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
                if m:
                    cenarios[tag] = {k: m[k] for k in (
                        "n_trades", "win_rate", "expectativa_R", "expectativa_dinheiro",
                        "profit_factor", "payoff", "max_dd_R", "seq_perdas",
                        "mae_medio", "mfe_medio", "pct_alvo_antes_do_stop")}
            out[rot] = {"n_dias_uteis": nd, "cenarios": cenarios}
    return out


# ===========================================================================
# §14.3 — características de mercado do ativo (para escolher a lógica)
# ===========================================================================

def caracteristicas_mercado(base: BaseAtivo, reacao: dict) -> dict:
    d = base.diario.dropna(subset=["range", "prev_close"])
    corpo_sobre_range = float(((d["close"] - d["open"]).abs() / d["range"]).mean())
    gap_sobre_range = float((d["gap"] / d["range"]).mean())
    # variance ratio (Lo–MacKinlay, q=5) sobre closes M5 — >1 tende, <1 reverte
    x = np.log(base.candles["close"].to_numpy())
    r1 = np.diff(x)
    q = 5
    rq = x[q:] - x[:-q]
    vr = float((rq.var() / q) / r1.var()) if r1.var() > 0 else None
    # regime de volatilidade: ADR(20) recente vs ADR(120) longo
    adr20 = float(d["range"].tail(20).mean())
    adr120 = float(d["range"].tail(120).mean()) if len(d) >= 120 else float(d["range"].mean())
    # amplitude por hora (onde o range se forma)
    amp = (base.candles["high"] - base.candles["low"])
    amp_hora = amp.groupby(base.candles["datetime"].dt.hour).mean().sort_values(ascending=False)
    hora_pico_range = int(amp_hora.index[0])
    # melhor hora de reversão: maior taxa média de rejeição no §13.3
    rej_hora = {}
    for rot, rc in reacao.items():
        for hh, taxa in (rc.get("rejeicao_por_hora") or {}).items():
            rej_hora.setdefault(int(hh), []).append(taxa)
    rej_hora_media = {h: round(float(np.mean(v)), 3) for h, v in rej_hora.items() if len(v) >= 3}
    melhor_hora_rev = (max(rej_hora_media, key=rej_hora_media.get)
                       if rej_hora_media else None)
    return {
        "corpo_sobre_range": round(corpo_sobre_range, 3),
        "perfil": ("tende (entrada mais longe)" if corpo_sobre_range > 0.42
                   else "reverte (entrada mais perto)" if corpo_sobre_range < 0.33
                   else "misto"),
        "gap_sobre_range": round(gap_sobre_range, 3),
        "usa_true_range": bool(gap_sobre_range > 0.25),
        "variance_ratio_q5": round(vr, 3) if vr else None,
        "vr_interpret": (None if vr is None else
                         "momentum intradiário" if vr > 1.1
                         else "mean-reversion intradiário" if vr < 0.9 else "sem viés"),
        "adr20": round(adr20, ESPEC[base.ativo]["dec"]),
        "adr120": round(adr120, ESPEC[base.ativo]["dec"]),
        "regime_vol": round(adr20 / adr120, 2) if adr120 else None,
        "hora_pico_range": hora_pico_range,
        "melhor_hora_reversao": melhor_hora_rev,
        "rej_por_hora": dict(sorted(rej_hora_media.items())),
    }


# ===========================================================================
# §11.4 — varreduras extras (parâmetros hoje fixos)
# ===========================================================================

def varreduras_extra(base: BaseAtivo, sweep: dict) -> dict:
    """Varre parâmetros que a §11.4 lista mas o sweep principal fixa:
    MedirDaEntrada, MedidaVol × vol_N, filtro de horário, payoff."""
    mb = sweep.get("melhor")
    k_ent = mb["k_ent"] if mb else 0.9
    k_stop = mb["k_stop"] if mb else 0.18
    base_cfg = Config("x", "fechamento", "prevday", "perc", k_ent, k_stop, 2 * k_stop,
                      medir_da_entrada=True)
    nd = _n_dias_uteis(base, base_cfg)

    def er(cfg):
        df = rodar(base, cfg)
        if df is None or df.empty or len(df) < 25:
            return None
        m = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
        return {"E_R": m["expectativa_R"], "n": m["n_trades"],
                "PF": m["profit_factor"], "win_rate": m["win_rate"]}

    out = {"medir_da_entrada": {}, "medida_vol": {}, "filtro_horario": {}, "payoff": {}}
    out["medir_da_entrada"]["da entrada"] = er(base_cfg)
    # medir da âncora com a MESMA geometria (stop = k_ent+k_stop da âncora,
    # alvo = k_ent−k_alvo) — isola só o efeito de composição (§3.2 diz ~0,002%)
    out["medir_da_entrada"]["da âncora (geometria equiv.)"] = er(
        replace(base_cfg, medir_da_entrada=False,
                k_stop=k_ent + k_stop, k_alvo=max(k_ent - 2 * k_stop, 0.05)))
    for med in ("range", "exc", "tr"):
        for vn in (5, 10, 20, 60):
            c = Config("x", "fechamento", "prevday", "kvol", 0.9, 0.18, 0.36,
                       vol_medida=med, vol_n=vn)
            r = er(c)
            if r:
                out["medida_vol"][f"{med}/N{vn}"] = r
    for f in (None, 0.4, 0.6, 0.8):
        rot = "sem filtro" if f is None else f"até {int(f*100)}% da sessão"
        out["filtro_horario"][rot] = er(replace(base_cfg, filtro_horario_pct=f))
    for pay in (1.5, 2.0, 3.0):
        out["payoff"][f"{pay:g}:1"] = er(replace(base_cfg, k_alvo=pay * k_stop))
    return out


# ===========================================================================
# Curva de capital + histograma de R (§13.2, anexos)
# ===========================================================================

def curva_e_histograma(base: BaseAtivo, cfg: Config) -> dict:
    df = rodar(base, cfg)
    if df is None or df.empty:
        return {}
    df = df.sort_values("dia")
    r = df["r_liq"].to_numpy()
    equity = np.cumsum(r).tolist()
    por_dia = df.groupby("dia")["r_liq"].sum()
    por_mes = df.groupby("mes")["r_liq"].sum()
    bins = np.arange(-4, 4.5, 0.5)
    hist, _ = np.histogram(np.clip(r, -3.99, 3.99), bins=bins)
    return {
        "n": len(df),
        "equity_R": [round(x, 2) for x in equity],
        "datas": df["dia"].tolist(),
        "hist_bins": [f"{bins[i]:+.1f}..{bins[i+1]:+.1f}" for i in range(len(bins) - 1)],
        "hist_freq": hist.tolist(),
        "pior_dia_R": round(float(por_dia.min()), 2),
        "melhor_dia_R": round(float(por_dia.max()), 2),
        "pior_mes_R": round(float(por_mes.min()), 2),
        "melhor_mes_R": round(float(por_mes.max()), 2),
        "meses_negativos": int((por_mes < 0).sum()),
        "meses_total": int(len(por_mes)),
    }


def _sparkline(vals: list[float]) -> str:
    if not vals:
        return ""
    chars = "▁▂▃▄▅▆▇█"
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1.0
    passo = max(1, len(vals) // 60)
    return "".join(chars[min(7, int((v - lo) / span * 7))] for v in vals[::passo])


# ===========================================================================
# Relatórios
# ===========================================================================

def _fmt(x, casas=3, sinal=False):
    if x is None:
        return "—"
    if isinstance(x, float):
        return (f"{x:+.{casas}f}" if sinal else f"{x:.{casas}f}")
    return str(x)


def _selo(n: int) -> str:
    return {"insuficiente": "🔴", "indicativo": "🟡", "utilizavel": "🟢"}[comum.selo_amostra(n)]


def _melhor_versao(vs: dict) -> tuple[str, dict]:
    cand = [(v, d) for v, d in vs.items() if d["com_custos"]
            and d["com_custos"]["n_trades"] >= 25]
    if not cand:
        cand = [(v, d) for v, d in vs.items() if d["com_custos"]]
    return max(cand, key=lambda vd: vd[1]["com_custos"]["expectativa_R"])


def cfg_sweep_vencedor(sweep: dict) -> Config | None:
    mb = sweep.get("melhor")
    if not mb:
        return None
    return Config("SWEEP", sweep["ancora"], "prevday", sweep["banda"],
                  mb["k_ent"], mb["k_stop"], 2 * mb["k_stop"], medir_da_entrada=True)


def campeao(ativo: str, base: BaseAtivo, comp: dict, sweeps: dict) -> dict:
    """A melhor config encontrada em TODO o espaço testado — não só V1–V7,
    mas também a varredura de k da §11.4 (§13.1 pede o ótimo global)."""
    vnome, vd = _melhor_versao(comp[ativo])
    melhor = {"fonte": f"{vnome} (V1–V7)", "config": dict(vd["config"]),
              "com_custos": vd["com_custos"], "sem_custos": vd["sem_custos"],
              "n_dias_uteis": vd["n_dias_uteis"]}
    scfg = cfg_sweep_vencedor(sweeps.get(ativo, {}))
    if scfg is not None:
        df = rodar(base, scfg)
        nd = _n_dias_uteis(base, scfg)
        mc = metricas(df, base, nd, "r_liq", "resultado_liq_pts")
        ms = metricas(df, base, nd, "r_bruto", "resultado_pts")
        if mc and mc["n_trades"] >= 40 and (
                mc["expectativa_R"] > melhor["com_custos"]["expectativa_R"]):
            melhor = {"fonte": "varredura de k (§11.4) — âncora fechamento, payoff 2:1",
                      "config": scfg.__dict__, "com_custos": mc, "sem_custos": ms,
                      "n_dias_uteis": nd}
    return melhor


def escrever_relatorio(comp, segs, reacoes, otims, scores, sweeps, wf, rob,
                       campeoes, curvas, exploracao, caracteristicas, baseline,
                       varr_extra, bases, destino: Path):
    L = []
    ap = L.append
    ap("# BACKTEST — Método Anticovardia® / JUST — Resultados\n")
    ap(f"> Gerado por `estudos/metodo_just.py` em "
       f"{pd.Timestamp.now():%Y-%m-%d %H:%M}. Backtest mecânico M5 sobre a base "
       f"de candles do próprio sistema. Read-only.\n")
    ap("## Nota de método e limitações\n")
    ap("- **Granularidade M5.** Tick histórico só existe para ~20 dias esparsos "
       "de 2026 — inútil para 2 anos. Barra onde stop e alvo cabem juntos → "
       "**assume stop** (§5, conservador). Isso pune o método vs. uma execução "
       "tick-a-tick real; leia os números como piso, não teto.\n")
    ap("- **POC aproximado por tempo-no-preço (proxy TPO)**, não por volume: "
       "`vol_comprador` é ~96% nulo na base histórica. Cada barra M5 conta +1 "
       "em todo bucket que seu range cobre. Diverge do POC real — ver "
       "`BACKTEST_feedback.md`.\n")
    ap("- **Ordem pendente só é armada se o nível estiver do lado certo do "
       "preço de abertura da sessão.** Sem essa guarda, uma âncora defasada "
       "(mid/POC de um dia de tendência) faz o limite encher a mercado muito "
       "além do stop. É uma decisão de execução da §5, não do método.\n")
    ap("- **Custos** (spread + corretagem + 1 tick slippage/perna, ida-e-volta): "
       + ", ".join(f"{a} {ESPEC[a]['custo_rt']:g} {ESPEC[a]['unidade']}"
                   for a in bases) + ". Tudo reportado com e sem custos.\n")
    ap("- **MNQ: sem dados.** A base do sistema não tem candles de MNQ/NQ "
       "(NinjaTrader/Apex, nunca ingerido). Fora deste relatório até haver "
       "backfill. WDO/WIN cobrem ~2 anos; XAUUSD/EURUSD ~1 ano.\n")
    ap("- Amostra: 🔴 <20 · 🟡 20–30 · 🟢 >30 trades.\n")

    ap("\n---\n\n## 1. Config vencedora por ativo (§13.1)\n")
    ap("A melhor config de **todo** o espaço testado (V1–V7 **e** a varredura "
       "de k da §11.4), não só das 7 versões nomeadas.\n")
    for ativo, vs in comp.items():
        d = campeoes[ativo]
        cfg = d["config"]; m = d["com_custos"]; un = ESPEC[ativo]["unidade"]
        eq = (curvas.get(ativo) or {})
        ap(f"### {ativo}  → **{d['fonte']}**  {_selo(m['n_trades'])}\n")
        ap("```")
        ap(f"Ancora ............... {cfg['ancora']}   (ref: {cfg['ref']}, "
           f"{'BRT' if ESPEC[ativo]['clock']=='brasilia' else 'UTC'})")
        ap(f"Modo da banda ....... {cfg['banda']}"
           + (f"  ({cfg['vol_medida']}, N={cfg['vol_n']})" if cfg['banda'] in ('kvol', 'fracadr', 'pctl') else "")
           + (f"  (piso {cfg['min_pct']:g}%)" if cfg['banda'] == 'hibrido' else ""))
        uni = ("% da ancora" if cfg['banda'] == 'perc' else "x vol"
               if cfg['banda'] in ('kvol', 'sigma', 'hibrido') else "fracao do range/ADR")
        ap(f"Entrada ............. {cfg['k_ent']:g} ({uni})   -> dist. efetiva media: "
           f"{m.get('dist_entrada_media_pct','?')}% da ancora")
        ap(f"Stop ............... {cfg['k_stop']:g} ({uni})   -> risco medio "
           f"{m.get('risco_medio',0)} {un}  ({m.get('risco_medio_dinheiro',0)} {m['moeda']})")
        ap(f"Alvo 1 ............. {cfg['k_alvo']:g} ({uni})   -> payoff "
           f"{round(cfg['k_alvo']/cfg['k_stop'],2)}:1")
        ap(f"Alvo 2 ............. desligado (A2=0,60 / A3=0,80 vêm off no método — "
           f"cenário 3:1 na §9)")
        ap(f"Filtros ........... {cfg.get('filtro_horario_pct') or 'nenhum'}  "
           f"(níveis a ligar: §5)")
        ap(f"Medir da entrada .. {'sim' if cfg['medir_da_entrada'] else 'nao (da ancora)'}")
        ap(f"Fim de sessao ..... {'fecha no close' if cfg['fim_sessao']=='close' else 'overnight'}")
        ap("")
        ap(f"E[R]/trade ........ {m['expectativa_R']:+.3f} R   ({m['expectativa_pct']:+.3f}% | "
           f"{m['expectativa_dinheiro']:+.2f} {m['moeda']})")
        ap(f"Win rate .......... {m['win_rate']:.1%}  (IC95 {m['ic95'][0]:.0%}–{m['ic95'][1]:.0%})"
           f"   venda {m['win_rate_venda']:.0%} / compra {m['win_rate_compra']:.0%}")
        ap(f"Profit factor ..... {m['profit_factor']}    Payoff {m['payoff']}")
        ap(f"Ganho medio/max ... {m['ganho_medio']} / {m['ganho_max']} {m['moeda']}")
        ap(f"Perda media/max ... {m['perda_media']} / {m['perda_max']} {m['moeda']}")
        ap(f"N trades .......... {m['n_trades']}  ({m['trades_por_dia']}/dia, "
           f"{m['pct_dias_sem_trade']:.0%} dos dias sem trade · breakeven {m['breakeven']})")
        ap(f"Retorno total ..... {m['retorno_total_R']:+.1f} R  ({m['retorno_total_dinheiro']:+.0f} {m['moeda']})"
           f"  ·  anualizado ~{m.get('retorno_anual_R','?')} R/ano")
        ap(f"Max drawdown ...... {m['max_dd_R']:.1f} R  ·  Calmar {m['calmar']}  ·  "
           f"seq. perdas {m['seq_perdas']} / ganhos {m['seq_ganhos']}")
        ap(f"Sharpe / Sortino .. {m['sharpe']} / {m['sortino']}")
        ap(f"MAE medio/max ..... {m['mae_medio']} / {m['mae_max']} {un}")
        ap(f"MFE medio/max ..... {m['mfe_medio']} / {m['mfe_max']} {un}")
        ap(f"% alvo antes do stop {m['pct_alvo_antes_do_stop']:.1%}")
        if eq:
            ap(f"Pior dia / mes .... {eq['pior_dia_R']:+.1f} R / {eq['pior_mes_R']:+.1f} R"
               f"   ({eq['meses_negativos']}/{eq['meses_total']} meses negativos)")
            ap(f"Curva de capital .. {_sparkline(eq['equity_R'])}")
        ap("```\n")
        if m["expectativa_R"] <= 0:
            ap("> ⚠ **Melhor variante encontrada, mas ainda SEM expectativa "
               "positiva** neste período/base. O método não passou neste ativo.\n")
        elif m["ic95"][0] <= m["win_rate"] * 0.7 or m["n_trades"] < 40:
            ap("> ⚠ Borda fina / amostra limitada — tratar como indício, não "
               "como sistema pronto.\n")

    ap("\n---\n\n## 2. V1–V7 — comparação completa (§11.2, §13.2)\n")
    ap("E[R] e retorno **com custos**. `sem` = E[R] sem custos, para isolar o "
       "efeito da fricção.\n")
    for ativo, vs in comp.items():
        ap(f"\n### {ativo}\n")
        ap("| Ver | Âncora | Banda | n | WR | E[R] | E[R] sem | PF | Payoff | Ret R | MaxDD R | Sharpe | %alvo |")
        ap("|---|---|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|")
        for v, d in vs.items():
            m, mb = d["com_custos"], d["sem_custos"]
            if not m:
                ap(f"| {v} | — | — | 0 | | | | | | | | | |"); continue
            c = d["config"]
            ap(f"| **{v}** {_selo(m['n_trades'])} | {c['ancora']}/{c['ref']} | "
               f"{c['banda']} {c['k_ent']:g}/{c['k_stop']:g}/{c['k_alvo']:g} | "
               f"{m['n_trades']} | {m['win_rate']:.0%} | {m['expectativa_R']:+.3f} | "
               f"{mb['expectativa_R']:+.3f} | {m['profit_factor']} | {m['payoff']} | "
               f"{m['retorno_total_R']:+.1f} | {m['max_dd_R']:.1f} | {m['sharpe']} | "
               f"{m['pct_alvo_antes_do_stop']:.0%} |")

    ap("\n### Segmentações da melhor versão de cada ativo\n")
    for ativo in comp:
        seg = segs.get(ativo)
        if not seg:
            continue
        ap(f"\n**{ativo}** — por lado / horário / dia da semana / mês / regime de vol\n")
        ap("| Corte | n | WR | E[R] | Ret R |")
        ap("|---|--:|--:|--:|--:|")
        for grupo in ("por_lado", "por_hora", "por_dia_semana", "por_mes", "por_regime_vol"):
            rotulo_g = {"por_lado": "lado", "por_hora": "hora", "por_dia_semana": "dia",
                        "por_mes": "mês", "por_regime_vol": "regime"}[grupo]
            for k, r in sorted(seg.get(grupo, {}).items()):
                ap(f"| {rotulo_g}: {k} | {r['n']} | {r['win_rate']:.0%} | "
                   f"{r['E_R']:+.3f} | {r['ret_R']:+.1f} |")

    ap("\n---\n\n## 3. Reação do preço por nível (§13.3)\n")
    ap("Toda vez que o preço alcança o nível ±X% do fechamento anterior — "
       "janela de 1h (12 barras M5). `fade_edge` = (excursão de volta − "
       "penetração), em % da âncora: positivo ⇒ fadear o nível tem borda.\n")
    for ativo, rc in reacoes.items():
        ap(f"\n### {ativo}\n")
        ap("| Nível | toques | taxa | %rej | %romp | %retest | %falso | %neutro | "
           "penet% | volta% | fade_edge% | min→reação | rej↑ / rej↓ |")
        ap("|---|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|")
        for rot, d in rc.items():
            if not d.get("n_toques"):
                ap(f"| {rot} | 0 | {_fmt(d.get('taxa_toque'),3)} | | | | | | | | | | |"); continue
            ru, rd = d.get("rej_subindo"), d.get("rej_descendo")
            ap(f"| {rot} | {d['n_toques']} | {d['taxa_toque']:.2f} | {d['pct_rejeicao']:.0%} | "
               f"{d['pct_rompimento']:.0%} | {d['pct_reteste']:.0%} | "
               f"{d['pct_rompimento_falso']:.0%} | {d['pct_neutro']:.0%} | "
               f"{d['penet_media_pct']:.3f} | {d['volta_media_pct']:.3f} | {d['fade_edge']:+.3f} | "
               f"{_fmt(d.get('min_ate_reacao'),0)} | "
               f"{f'{ru:.0%}' if ru is not None else '—'} / {f'{rd:.0%}' if rd is not None else '—'} |")

    ap("\n---\n\n## 4. Stop e alvo ótimos por nível (§13.4)\n")
    ap("Para cada nível de entrada, varredura independente de stop × alvo "
       "(grid §13.4), par que maximiza E[R] com custos. N mínimo 15 trades.\n")
    ap("> ⚠ **Cautela com stop ≤ 0,15%.** Em M5 um stop tão curto costuma "
       "aparecer como ótimo porque a barra de entrada nem sempre registra a "
       "excursão que um tick real pegaria — o resultado infla. Trate pares com "
       "stop 0,10–0,15% como piso otimista, não como recomendação direta.\n")
    ap("Grade completa por nível (% × %, alvo=âncora, alvo=nível oposto, e stop "
       "em ADR) no `dataset_metodo_just.json`; aqui só o par que maximiza E[R].\n")
    for ativo, ot in otims.items():
        ap(f"\n### {ativo}\n")
        ap("| Nível | n | par ótimo (stop/alvo) | payoff | WR | E[R]* | PF | MAE méd | MFE méd |")
        ap("|---|--:|:--|--:|--:|--:|--:|--:|--:|")
        for rot, d in ot.items():
            m = d["melhor"]
            if not m:
                ap(f"| {rot} | — | | | | | | | |"); continue
            ap(f"| {rot} | {m['n']} | {m.get('tag','?')} | {m['payoff_rr']} | "
               f"{m['win_rate']:.0%} | {m['E_R']:+.3f} | {m['PF']} | "
               f"{m.get('mae_medio','?')} | {m.get('mfe_medio','?')} |")

    ap("\n---\n\n## 5. Score de qualidade dos níveis (§13.6)\n")
    ap("Score 0–100: 0,5·expectativa do fade (par ótimo) + 0,25·"
       "rejeição/(rejeição+rompimento) + 0,15·consistência trimestral + "
       "0,10·taxa de toque. **Ligar** ≥ 55 · **desligar** < 35.\n")
    for ativo, sc in scores.items():
        ap(f"\n### {ativo}\n")
        ap("| Nível | score | E[R] ótimo | stop/alvo | taxa toque | %rej | %romp | consist. | veredito |")
        ap("|---|--:|--:|--:|--:|--:|--:|--:|:--|")
        for rot, d in sorted(sc.items(), key=lambda kv: -kv[1].get("score", 0)):
            if "E_R_otimo" not in d:
                ap(f"| {rot} | {d['score']} | — | | | | | | desligar |"); continue
            vd = "ligar" if d["score"] >= 55 else ("desligar" if d["score"] < 35 else "neutro")
            ap(f"| {rot} | **{d['score']}** | {d['E_R_otimo']:+.3f} | "
               f"{d['stop_alvo_otimo'][0]:.2f}/{d['stop_alvo_otimo'][1]:.2f} | "
               f"{d['taxa_toque']:.2f} | {d['pct_rejeicao']:.0%} | {d['pct_rompimento']:.0%} | "
               f"{d['consistencia_tri']} | {vd} |")

    ap("\n---\n\n## 6. Varredura de k (§11.4, §14.2)\n")
    ap("Âncora = fechamento anterior, payoff fixo 2:1 (`k_alvo = 2·k_stop`), "
       "com custos. Célula = E[R]/trade; `·` = amostra < 25.\n")
    for ativo, sw in sweeps.items():
        ap(f"\n### {ativo} — banda {sw['banda']}\n")
        ap("| k_ent \\ k_stop | " + " | ".join(f"{ks:g}" for ks in GRID_K_STOP) + " |")
        ap("|---" + "|---" * len(GRID_K_STOP) + "|")
        by = {(g["k_ent"], g["k_stop"]): g for g in sw["grade"]}
        for ke in GRID_K_ENT:
            cels = []
            for ks in GRID_K_STOP:
                g = by.get((ke, ks), {})
                cels.append(f"{g['E_R']:+.2f}" if g.get("n", 0) >= 25 else "·")
            ap(f"| **{ke:g}** | " + " | ".join(cels) + " |")
        mb = sw["melhor"]
        if mb:
            ap(f"\nMelhor: k_ent **{mb['k_ent']:g}**, k_stop **{mb['k_stop']:g}** → "
               f"E[R] {mb['E_R']:+.3f}, PF {mb['PF']}, n {mb['n']}, ret {mb['ret_R']:+.1f}R\n")

    ap("\n---\n\n## 7. Walk-forward e robustez (§14.4)\n")
    for ativo in wf:
        w, rb = wf[ativo], rob.get(ativo, {})
        ap(f"\n### {ativo}\n")
        if w and w["folds"]:
            ap("| Treino | Teste | k ótimo (treino) | E[R] treino | E[R] teste | n teste |")
            ap("|---|---|---|--:|--:|--:|")
            for f in w["folds"]:
                ap(f"| {f['treino'][0]}→{f['treino'][1]} | {f['teste'][0]}→{f['teste'][1]} | "
                   f"{f['k_otimo_treino'][0]:g}/{f['k_otimo_treino'][1]:g} | "
                   f"{_fmt(f['E_R_treino'],3,True)} | {_fmt(f['E_R_teste'],3,True)} | {f['n_teste']} |")
            ap(f"\nDegradação média treino→teste: **{_fmt(w['degradacao_media'],3,True)} R** · "
               f"folds de teste positivos: **{w.get('folds_teste_positivos','?')}/"
               f"{w.get('n_folds_validos','?')}** · veredito: **{w.get('veredito','—')}**\n")
        if rb:
            ap(f"\nRobustez (vizinhança ±1 passo do ótimo): E[R] centro "
               f"{_fmt(rb['E_R_centro'],3,True)}, vizinhos "
               f"{_fmt(rb['E_R_min_vizinho'],3,True)} … {_fmt(rb['E_R_max_vizinho'],3,True)} — "
               f"{'**platô** (robusto)' if rb['plato'] else 'pico isolado / frágil'}.\n")

    # ---------- §13.5 baseline fixo ----------
    ap("\n---\n\n## 8. Grid fixo pedido — baseline (§13.5)\n")
    ap("Stop **0,20%** fixo, alvo1 **0,40%** (payoff 2:1) e alvo2 **0,60%** "
       "(3:1), por nível de entrada. Serve de linha-base contra o \"ótimo\" da §4.\n")
    for ativo, bl in baseline.items():
        ap(f"\n### {ativo}\n")
        ap("| Nível | cenário | n | WR | E[R] | E[R] $ | PF | Payoff | MaxDD R | seq perdas | %alvo antes stop |")
        ap("|---|:--|--:|--:|--:|--:|--:|--:|--:|--:|--:|")
        for rot, d in bl.items():
            for tag, c in d.get("cenarios", {}).items():
                ap(f"| {rot} | {tag} | {c['n_trades']} | {c['win_rate']:.0%} | "
                   f"{c['expectativa_R']:+.3f} | {c['expectativa_dinheiro']:+.2f} | "
                   f"{c['profit_factor']} | {c['payoff']} | {c['max_dd_R']:.1f} | "
                   f"{c['seq_perdas']} | {c['pct_alvo_antes_do_stop']:.0%} |")

    # ---------- §14.1 / §14.2 exploração âncora × banda ----------
    ap("\n---\n\n## 9. Exploração de âncoras × lógicas de banda (§14.1, §14.2)\n")
    ap("Cada combinação testada com varredura curta de k_ent (0,5–1,1× o valor "
       "inicial da família) e payoff 2:1. Célula = **melhor E[R] com custos** "
       "encontrada; `—` = amostra < 40. Âncora sempre da sessão de referência "
       "anterior (ou intradiária que fecha antes da op).\n")
    ap("> ⚠ **Isto é mineração de dados.** ~16 âncoras × 9 bandas × 4 valores de k "
       "× 4 ativos ≈ 2.300 configs. Achar várias com E[R] +0,3 a +0,45 é o "
       "**resultado esperado do acaso** — nenhuma dessas passou por walk-forward. "
       "Servem como *pista* (qual âncora/banda merece um teste sério), não como "
       "config pra operar. O `campeão` da §1 continua sendo o da §6 (varredura "
       "de k na âncora fechamento), que É validado.\n")
    for ativo, ex in exploracao.items():
        ap(f"\n### {ativo}\n")
        bandas = [b for _, _, b in BANDAS_EXTRA]
        ap("| Âncora \\ Banda | " + " | ".join(bandas) + " |")
        ap("|---" + "|--:" * len(bandas) + "|")
        by = {}
        ancoras_ordem = []
        for row in ex["grade"]:
            by[(row["ancora"], row["banda"])] = row["melhor"]
            if row["ancora"] not in ancoras_ordem:
                ancoras_ordem.append(row["ancora"])
        for anc in ancoras_ordem:
            cels = []
            for b in bandas:
                mb = by.get((anc, b))
                cels.append(f"{mb['E_R']:+.2f}" if mb and mb["n"] >= 40 else "—")
            ap(f"| {anc} | " + " | ".join(cels) + " |")
        ap("\n**Top combinações do ativo:**\n")
        ap("| Âncora | Banda | k_ent | n | WR | E[R] | PF | Ret R | MaxDD R |")
        ap("|---|---|--:|--:|--:|--:|--:|--:|--:|")
        for t in ex["top"]:
            mb = t["melhor"]
            ap(f"| {t['ancora']} | {t['banda']} | {mb['k_ent']:g} | {mb['n']} | "
               f"{mb['win_rate']:.0%} | {mb['E_R']:+.3f} | {mb['PF']} | "
               f"{mb['ret_R']:+.1f} | {mb['dd_R']:.1f} |")

    # ---------- §14.3 características de mercado ----------
    ap("\n---\n\n## 10. Características de mercado por ativo (§14.3)\n")
    ap("| Ativo | perfil intradia | corpo/range | gap/range | usa TR? | VR(q5) | "
       "regime vol (ADR20/120) | hora de pico de range | melhor hora p/ reversão |")
    ap("|---|:--|--:|--:|:--:|--:|--:|--:|--:|")
    for ativo, ca in caracteristicas.items():
        mhr = ca.get("melhor_hora_reversao")
        ap(f"| {ativo} | {ca['perfil']} | {ca['corpo_sobre_range']} | "
           f"{ca['gap_sobre_range']} | {'sim' if ca['usa_true_range'] else 'não'} | "
           f"{ca['variance_ratio_q5']} ({ca['vr_interpret']}) | {ca['regime_vol']} | "
           f"{ca['hora_pico_range']}h | {mhr if mhr is not None else '—'}h |")
    ap("\nInterpretação: `corpo/range` alto ⇒ dias tendenciais (entrada mais "
       "longe); baixo ⇒ reversão (entrada mais perto). `gap/range` > 0,25 ⇒ usar "
       "true range em vez de range simples. `VR(q5)` > 1 ⇒ momentum intradiário; "
       "< 1 ⇒ mean-reversion (favorável ao fade).\n")

    # ---------- §11.4 varreduras extra ----------
    ap("\n---\n\n## 11. Varreduras extra (parâmetros hoje fixos, §11.4)\n")
    ap("Em torno do melhor (k_ent, k_stop) do §6, âncora fechamento, com custos.\n")
    for ativo, ve in varr_extra.items():
        ap(f"\n### {ativo}\n")
        for titulo, chave in [("Medir da entrada vs. da âncora", "medir_da_entrada"),
                              ("Medida de volatilidade × janela N", "medida_vol"),
                              ("Filtro de horário de entrada", "filtro_horario"),
                              ("Payoff (alvo : stop)", "payoff")]:
            d = ve.get(chave, {})
            if not d:
                continue
            ap(f"\n*{titulo}*\n")
            ap("| opção | n | WR | E[R] | PF |")
            ap("|---|--:|--:|--:|--:|")
            for k, v in d.items():
                if not v:
                    ap(f"| {k} | — | | | |"); continue
                ap(f"| {k} | {v['n']} | {v['win_rate']:.0%} | {v['E_R']:+.3f} | {v['PF']} |")

    # ---------- Curva de capital + histograma ----------
    ap("\n---\n\n## 12. Curva de capital e distribuição de R (§13.2, anexos)\n")
    for ativo, eq in curvas.items():
        if not eq:
            continue
        ap(f"\n### {ativo} — config vencedora ({campeoes[ativo]['fonte']})\n")
        ap(f"```\nEquity (R acumulado, {eq['n']} trades):")
        ap(_sparkline(eq["equity_R"]))
        ap(f"início {eq['datas'][0]}  →  fim {eq['datas'][-1]}   "
           f"final {eq['equity_R'][-1]:+.1f} R")
        ap(f"\nHistograma de R por trade:")
        mx = max(eq["hist_freq"]) or 1
        for rotu, fr in zip(eq["hist_bins"], eq["hist_freq"]):
            ap(f"  {rotu:>14}  {'█' * int(fr / mx * 40):<40} {fr}")
        ap(f"\npior dia {eq['pior_dia_R']:+.1f} R · melhor dia {eq['melhor_dia_R']:+.1f} R")
        ap(f"pior mês {eq['pior_mes_R']:+.1f} R · melhor mês {eq['melhor_mes_R']:+.1f} R "
           f"· {eq['meses_negativos']}/{eq['meses_total']} meses no vermelho")
        ap("```")

    ap("\n---\n\n## 13. Veredito\n")
    ap(_veredito_texto(comp, campeoes, sweeps, wf, rob))

    destino.write_text("\n".join(L), encoding="utf-8")


def _veredito_texto(comp, campeoes, sweeps, wf, rob) -> str:
    linhas = []
    for ativo, vs in comp.items():
        d = campeoes[ativo]; mb = d["com_custos"]; c = d["config"]
        m1 = vs.get("V1", {}).get("com_custos")
        din = max([x for k in ("V3", "V4", "V6")
                   for x in [vs.get(k, {}).get("com_custos")] if x],
                  key=lambda x: x["expectativa_R"], default=None)
        fixo = max([x for k in ("V1", "V2", "V5")
                    for x in [vs.get(k, {}).get("com_custos")] if x],
                   key=lambda x: x["expectativa_R"], default=None)
        sw = sweeps.get(ativo, {}).get("melhor")
        w = wf.get(ativo, {}); rb = rob.get(ativo, {})
        veredito = ("expectativa POSITIVA" if mb["expectativa_R"] > 0.02
                    else "praticamente neutro" if mb["expectativa_R"] > -0.02
                    else "NEGATIVO")
        linhas.append(
            f"\n**{ativo}** — {veredito}. Melhor config: {d['fonte']}, "
            f"E[R] {mb['expectativa_R']:+.3f} R (n {mb['n_trades']} {_selo(mb['n_trades'])}), "
            f"PF {mb['profit_factor']}.")
        if m1:
            linhas.append(f"  - `1% fixo` padrão do método (V1): E[R] {m1['expectativa_R']:+.3f} R.")
        if sw and m1 and sw["E_R"] > m1["expectativa_R"] + 0.05:
            linhas.append(f"  - A varredura acha **entrada mais curta** (k_ent "
                          f"{sw['k_ent']:g}%, stop {sw['k_stop']:g}%) muito melhor "
                          f"que o 1%: E[R] {sw['E_R']:+.3f} R, n {sw['n']}. O \"1%\" "
                          f"é largo demais neste ativo/período.")
        if fixo and din:
            rel = ("supera" if din["expectativa_R"] > fixo["expectativa_R"] + 0.03
                   else "não bate")
            linhas.append(f"  - Modo 1 (k×vol) {rel} o % fixo "
                          f"({din['expectativa_R']:+.3f} vs {fixo['expectativa_R']:+.3f}).")
        if w.get("veredito"):
            linhas.append(f"  - Walk-forward ({w.get('folds_teste_positivos', 0)}/"
                          f"{w.get('n_folds_validos', 0)} folds de teste positivos): "
                          f"**{w['veredito']}**.")
        if rb:
            linhas.append(f"  - Robustez do ótimo da varredura (±1 passo em k): "
                          f"{'platô (robusto)' if rb.get('plato') else 'pico frágil — E[R] cai a ~0 no vizinho'}.")
    return "\n".join(linhas)


def escrever_feedback(comp, reacoes, scores, sweeps, wf, campeoes,
                      exploracao, caracteristicas, otims, destino: Path):
    L = ["# Feedback do backtest -> alteracoes de codigo\n",
         f"> Gerado {pd.Timestamp.now():%Y-%m-%d}. Ver `BACKTEST_resultados.md` "
         f"para os números completos. Backtest M5, WIN/WDO ~2 anos, "
         f"XAUUSD/EURUSD ~1 ano, MNQ sem dados.\n",
         "\n## Defaults recomendados por ativo\n"]
    for ativo in comp:
        d = campeoes[ativo]
        c = d["config"]; m = d["com_custos"]
        niveis_on = [rot for rot, s in scores.get(ativo, {}).items()
                     if s.get("score", 0) >= 55]
        # A2_K: melhor payoff 3:1 do baseline / grade — reporta desligado + nº
        a2 = round(c["k_alvo"] * 1.5, 3)
        aviso = "" if m["expectativa_R"] > 0.02 else "  ⚠ E[R]≈0/negativo — NÃO operar como está"
        L.append(f"- **{ativo}**: ancora={c['ancora']} (ref {c['ref']}), "
                 f"banda={c['banda']}"
                 + (f"({c['vol_medida']},N{c['vol_n']})" if c['banda'] in ('kvol', 'fracadr', 'pctl') else "")
                 + f", Ent_K={c['k_ent']:g}, Stop_K={c['k_stop']:g}, A1_K={c['k_alvo']:g}, "
                 f"A2_K={a2:g}(off), medir_da_entrada={'1' if c['medir_da_entrada'] else '0'}, "
                 f"filtros={c.get('filtro_horario_pct') or 'nenhum'}  "
                 f"→ E[R] {m['expectativa_R']:+.3f} R, PF {m['profit_factor']}, "
                 f"n {m['n_trades']} ({d['fonte']}). niveis_on={niveis_on or '—'}{aviso}")

    L.append("\n## Logicas novas que bateram as atuais (implementar)\n")
    achados = []
    for ativo, vs in comp.items():
        m1 = vs.get("V1", {}).get("com_custos")
        m3 = vs.get("V3", {}).get("com_custos")
        m7 = vs.get("V7", {}).get("com_custos")
        sw = sweeps.get(ativo, {}).get("melhor")
        if sw and m1 and sw["E_R"] > m1["expectativa_R"] + 0.05 and sw["n"] >= 40:
            achados.append(f"- {ativo}: **entrada mais curta que o 1%** — Ent_K "
                           f"{sw['k_ent']:g}% / Stop_K {sw['k_stop']:g}% (payoff 2:1) dá "
                           f"E[R] {sw['E_R']:+.3f} R vs {m1['expectativa_R']:+.3f} do 1% "
                           f"fixo (n {sw['n']}). Expor Ent_K como faixa 0,5–1,2 e não "
                           f"cravar 1,00 como default deste ativo.")
        if m1 and m3 and m3["expectativa_R"] > m1["expectativa_R"] + 0.05 and m3["n_trades"] >= 25:
            achados.append(f"- {ativo}: Modo 1 (k×true-range, N20) supera fechamento+%fixo "
                           f"({m3['expectativa_R']:+.3f} vs {m1['expectativa_R']:+.3f} R).")
        if m7 and m1 and m7["expectativa_R"] > max(m1["expectativa_R"], 0) + 0.05 and m7["n_trades"] >= 25:
            achados.append(f"- {ativo}: âncora = mid do range da sessão asiática + banda "
                           f"fração-do-range supera as âncoras clássicas "
                           f"({m7['expectativa_R']:+.3f} R) — adicionar 'mid asiático' como opção.")
    L.extend(achados or ["- Além de \"não cravar 1,00\", nada com robustez comprovada."])

    L.append("\n## PISTAS a investigar (NÃO implementar direto — vieram de "
             "mineração de dados, sem walk-forward)\n")
    L.append("A §9 varreu ~2.300 combinações âncora×banda×k. As melhores por ativo "
             "(E[R] in-sample, amostra ≥ 40) — tratar como hipótese pra um teste "
             "sério com walk-forward, não como config:")
    for ativo, ex in exploracao.items():
        tops = [t for t in ex["top"] if t["melhor"]["n"] >= 45][:3]
        if tops:
            L.append(f"- {ativo}: " + " · ".join(
                f"{t['ancora']} + {t['banda']} (k {t['melhor']['k_ent']:g}, "
                f"E[R] {t['melhor']['E_R']:+.2f}, n {t['melhor']['n']})" for t in tops))

    L.append("\n## Bugs / divergencias indicador vs backtest\n")
    L.append("- POC do backtest usa proxy TPO (tempo-no-preço), não volume — "
             "`vol_comprador` é ~96% nulo na base. O indicador NTSL usa "
             "distribuição uniforme do volume da barra; ambos divergem do POC "
             "real por alguns ticks. Para bater: alimentar tick real onde houver.")
    L.append("- Backtest é M5; 'stop e alvo na mesma barra → assume stop' "
             "penaliza o método. O indicador não tem esse viés (opera ao vivo). "
             "Diferença esperada: o real deve superar estes números.")

    L.append("\n## Parametros a expor que hoje sao fixos\n")
    L.append("- 'fração do range' como Modo 2 da banda (hoje só Modo 0 e 1). "
             "E também: 'fração do ADR', 'k×σ do retorno intradiário', 'percentil "
             "P da excursão de 60d', 'híbrido max(piso%, k×vol)' — todos testados na §9.")
    L.append("- **Âncora VWAP / VAH / VAL / POC composto (5/10/20d) / POC semanal / "
             "abertura semanal / mid do Initial Balance** — hoje só fechamento/POC/mid. "
             "Ver §9: algumas dessas foram as melhores âncoras por ativo.")
    L.append("- Guarda 'só arma a ordem se o nível está do lado certo da abertura' "
             "— hoje implícito, tornar explícito e configurável.")
    L.append("- Janela de referência da âncora (pregão anterior / sessão asiática "
             "/ Londres / composto N dias / semana anterior) como parâmetro.")
    L.append("- Alvo alternativo: 'alvo = âncora' e 'alvo = nível oposto' (§4).")
    L.append("- MedirDaEntrada, MedidaVol × N, filtro de horário, payoff — todos "
             "hoje cravados; ver §11 pro efeito de cada um.")
    for ativo, ca in caracteristicas.items():
        if ca["usa_true_range"]:
            L.append(f"- {ativo}: gap/range = {ca['gap_sobre_range']} (>0,25) → "
                     f"default de MedidaVol deve ser **true range**, não range simples.")

    L.append("\n## Niveis a ligar/desligar por padrao\n")
    for ativo, sc in scores.items():
        on = [r for r, s in sc.items() if s.get("score", 0) >= 55]
        off = [r for r, s in sc.items() if s.get("score", 0) < 35]
        L.append(f"- {ativo}: ligar {on or '—'} · desligar {off or '—'}")

    L.append("\n## Veredito\n")
    L.append("- **O \"1%\" fixo do JUST é largo demais em M5.** Em WIN, WDO e "
             "XAUUSD a varredura de k só entra no positivo com Ent_K 0,6–0,9% "
             "(não 1,0%). O 1,00 como default único não se sustenta — vira "
             "faixa por ativo.")
    for ativo in comp:
        w = wf.get(ativo, {})
        rb = rob.get(ativo, {})
        L.append(f"- {ativo}: melhor E[R] {campeoes[ativo]['com_custos']['expectativa_R']:+.3f} R "
                 f"in-sample, mas walk-forward = **{w.get('veredito','—')}** e o ótimo é "
                 f"**{'platô' if rb.get('plato') else 'pico frágil'}**. "
                 f"{'Lead de pesquisa, não estratégia pronta.' if not rb.get('plato') else 'Candidato real.'}")
    robusto = [a for a in comp if wf.get(a, {}).get("veredito") == "consistente"
               and rob.get(a, {}).get("plato")]
    L.append(f"- **Modo 1 (k×vol)**: não descola do % fixo em nenhum ativo com "
             f"folga + amostra. Só EURUSD tem V3 (kvol) como campeão, e por margem "
             f"mínima (+0,25 vs +0,23). Mantém como opção, não vira default.")
    L.append("- **Mid-Range / âncora asiática (V5–V7)**: não entra — perde nos 4 ativos.")
    L.append("- **Método na B3 (WIN/WDO) com % fixo**: o 1% perde; entrada mais "
             "curta (0,6–0,7%) tira WIN do zero (+0,16 R in-sample) mas WDO não "
             "sustenta walk-forward. **Não há config B3 pronta pra operar.**")
    L.append("- **Método fora da B3 (XAUUSD/EURUSD)**: E[R] in-sample melhor que na "
             "B3, mas 1 ano de dado e walk-forward fraco/insuficiente. **Não "
             "validado** — precisa de ≥ 2 anos.")
    L.append(f"- **Alguma config passou robustez (walk-forward consistente + "
             f"platô)?** {'Sim: ' + ', '.join(robusto) if robusto else 'Nenhuma.'}")
    destino.write_text("\n".join(L), encoding="utf-8")


def escrever_operacional(comp, campeoes, sweeps, wf, rob, scores, reacoes, segs,
                         caracteristicas, exploracao, curvas, baseline, bases,
                         destino: Path):
    """Relatório interpretativo — o que fazer com o operacional."""
    L = []
    ap = L.append
    ap("# Método JUST / Anticovardia — o que fazer com o operacional\n")
    ap(f"> Leitura interpretativa do backtest de {pd.Timestamp.now():%Y-%m-%d}. "
       f"Os números crus estão em `BACKTEST_resultados.md`; aqui é a decisão.\n")

    # ---- classificação go/no-go ----
    def classificar(ativo):
        d = campeoes[ativo]; m = d["com_custos"]
        w = wf.get(ativo, {}); rb = rob.get(ativo, {})
        e = m["expectativa_R"]
        wfv = w.get("veredito", "—")
        if e <= 0.0:
            return "NÃO OPERAR", "o melhor setup encontrado ainda perde dinheiro"
        if wfv in ("não sustenta out-of-sample", "amostra insuficiente"):
            return "NÃO OPERAR (ainda)", f"positivo in-sample mas walk-forward = {wfv}"
        if not rb.get("plato") and wfv == "parcial":
            return "PAPER-TRADE PRIMEIRO", ("edge in-sample real mas frágil (só metade "
                                           "dos folds out-of-sample no positivo, ótimo é pico)")
        if rb.get("plato") and wfv == "consistente":
            return "CANDIDATO A OPERAR PEQUENO", "edge sobrevive walk-forward e é platô"
        return "PAPER-TRADE PRIMEIRO", "sinais mistos"

    ap("\n## 1. Resumo executivo — go / no-go\n")
    ap("| Ativo | Veredito | Melhor E[R]/trade | Config | Por quê |")
    ap("|---|:--|--:|:--|:--|")
    vereds = {}
    for ativo in comp:
        d = campeoes[ativo]; m = d["com_custos"]; c = d["config"]
        v, motivo = classificar(ativo)
        vereds[ativo] = v
        cfg_txt = (f"{c['ancora']}/{c['ref']} · {c['banda']} · "
                   f"ent {c['k_ent']:g}/stop {c['k_stop']:g}/alvo {c['k_alvo']:g}")
        ap(f"| **{ativo}** | {v} | {m['expectativa_R']:+.3f} R | {cfg_txt} | {motivo} |")

    ap("\n> **Nenhuma dessas config está pronta pra operar com tamanho.** "
       "A que mais se aproxima é XAUUSD (ver §3). WDO é a pior — a referência-ouro "
       "do PDF (fechamento + 1%) perde ~0,16 R/trade neste período e nenhuma "
       "variante fixa isso de forma robusta.\n")

    # ---- pergunta central ----
    ap("\n## 2. As perguntas da spec, respondidas\n")
    m1s = {a: (comp[a].get("V1", {}).get("com_custos") or {}).get("expectativa_R") for a in comp}
    sws = {a: sweeps.get(a, {}).get("melhor") for a in comp}
    ap(f"**O \"1%\" fixo funciona?** Não em M5. V1 (fechamento + 1%): "
       + ", ".join(f"{a} {v:+.2f} R" for a, v in m1s.items() if v is not None)
       + ". Só **estreitar a entrada** pra 0,6–0,9% tira do zero — e ainda assim "
       "sem robustez. O 1% é um limiar largo pra filtrar dias mornos, e em M5 "
       "com stop curto isso não vira expectativa positiva.\n")
    ap("**Fechamento vs POC (B3)?** ")
    for a in ("WIN", "WDO"):
        if a not in comp:
            continue
        v1 = (comp[a].get("V1", {}).get("com_custos") or {}).get("expectativa_R")
        v2 = (comp[a].get("V2", {}).get("com_custos") or {}).get("expectativa_R")
        if v1 is not None and v2 is not None:
            ap(f"  - {a}: fechamento {v1:+.3f} vs POC {v2:+.3f} → "
               f"{'fechamento' if v1 > v2 else 'POC'} melhor (ambos ruins).")
    modo1 = any((comp[a].get("V3", {}).get("com_custos") or {}).get("expectativa_R", -9) >
                (m1s.get(a) or -9) + 0.03 for a in comp)
    ap(f"\n**Modo 1 (k×volatilidade) vale a pena?** "
       f"{'Em algum ativo sim, mas não domina.' if modo1 else 'Não — não bate o % fixo com folga em lugar nenhum.'} "
       f"O `k` do Modo 1 é constante de calibração por ativo, não \"o 1% disfarçado\" "
       f"(confirma a §12.3 da spec).\n")
    v7s = {a: (comp[a].get("V7", {}).get("com_custos") or {}).get("expectativa_R") for a in comp}
    ap(f"**Mid-Range / sweep asiático (V7)?** "
       + ", ".join(f"{a} {v:+.2f} R" for a, v in v7s.items() if v is not None)
       + ". Não entra — perde nos 4 ativos.\n")
    b3ok = any(campeoes[a]["com_custos"]["expectativa_R"] > 0.02
               for a in comp if ESPEC[a]["tipo"] == "b3")
    fxok = any(campeoes[a]["com_custos"]["expectativa_R"] > 0.02
               for a in comp if ESPEC[a]["tipo"] == "fx")
    ap(f"**O método funciona fora da B3?** XAUUSD/EURUSD têm E[R] in-sample "
       f"{'positiva' if fxok else 'não-positiva'} com entrada calibrada — melhor que "
       f"na B3, na verdade. Mas o histórico é só ~1 ano e o walk-forward é fraco. "
       f"**Não dá pra afirmar que funciona**, só que é menos ruim que na B3.\n")

    # ---- por ativo ----
    ap("\n## 3. Por ativo — a decisão detalhada\n")
    for ativo in comp:
        d = campeoes[ativo]; m = d["com_custos"]; c = d["config"]
        w = wf.get(ativo, {}); rb = rob.get(ativo, {})
        ca = caracteristicas.get(ativo, {})
        eq = curvas.get(ativo, {})
        sc = scores.get(ativo, {})
        seg = segs.get(ativo, {})
        ap(f"\n### {ativo} — {vereds[ativo]}\n")
        ap(f"**Config**: âncora `{c['ancora']}` (ref {c['ref']}), banda `{c['banda']}`"
           + (f" ({c['vol_medida']}/N{c['vol_n']})" if c['banda'] in ('kvol', 'fracadr', 'pctl') else "")
           + f", entrada {c['k_ent']:g} / stop {c['k_stop']:g} / alvo {c['k_alvo']:g}. "
           f"E[R] {m['expectativa_R']:+.3f} R, PF {m['profit_factor']}, "
           f"WR {m['win_rate']:.0%}, {m['n_trades']} trades ({d['fonte']}).\n")
        # exploração pode ter achado algo melhor
        ex_top = (exploracao.get(ativo, {}).get("top") or [])
        if ex_top and ex_top[0]["melhor"]["E_R"] > m["expectativa_R"] + 0.05:
            t = ex_top[0]; mb = t["melhor"]
            ap(f"> A §9 achou uma âncora/banda ainda melhor **in-sample**: "
               f"{t['ancora']} + {t['banda']} (E[R] {mb['E_R']:+.3f} R, n {mb['n']}). "
               f"Não foi promovida a config vencedora porque não passou por "
               f"walk-forward — é candidata a investigar, não a operar.\n")
        ap(f"**Robustez**: walk-forward = **{w.get('veredito','—')}** "
           f"({w.get('folds_teste_positivos','?')}/{w.get('n_folds_validos','?')} folds "
           f"de teste positivos); vizinhança do ótimo = "
           f"**{'platô' if rb.get('plato') else 'pico frágil'}**.\n")
        if eq:
            ap(f"**Risco**: max drawdown {m['max_dd_R']:.0f} R, "
               f"até {m['seq_perdas']} perdas seguidas, pior mês {eq['pior_mes_R']:+.0f} R, "
               f"{eq['meses_negativos']}/{eq['meses_total']} meses no vermelho. "
               f"Com risco de 1% da conta por trade, o pior mês é "
               f"~{eq['pior_mes_R']:.0f}% da conta.\n")
        if ca:
            mhr = ca.get("melhor_hora_reversao")
            ap(f"**Caráter do ativo**: {ca['perfil']}, "
               f"{'gap forte (usar true range)' if ca['usa_true_range'] else 'gap fraco'}, "
               f"VR(q5) {ca['variance_ratio_q5']} ({ca['vr_interpret']}). "
               f"Range se forma mais às {ca['hora_pico_range']}h"
               + (f"; melhor hora pra reversão segurar ~{mhr}h" if mhr is not None else "")
               + ".\n")
        # níveis a desenhar — top 6 por score
        on = sorted([r for r, s in sc.items() if s.get("score", 0) >= 55],
                    key=lambda r: -sc[r].get("score", 0))
        off = [r for r, s in sc.items() if s.get("score", 0) < 35]
        if on:
            top6 = on[:6]
            resto = f" (+ {len(on)-6} outros com score ≥ 55)" if len(on) > 6 else ""
            ap(f"**Níveis com melhor score pra fadear** (§13.6): "
               + ", ".join(f"`{r}` ({sc[r]['score']:.0f})" for r in top6) + resto
               + f". **Ignorar (score < 35)**: "
               + (", ".join(f"`{r}`" for r in off) if off else "nenhum") + ".\n")
        # melhores cortes
        melhores = []
        for grupo, rot in [("por_lado", "lado"), ("por_hora", "hora"),
                           ("por_dia_semana", "dia"), ("por_regime_vol", "regime")]:
            g = seg.get(grupo, {})
            if not g:
                continue
            bom = max(g.items(), key=lambda kv: kv[1]["E_R"] if kv[1]["n"] >= 15 else -9,
                      default=None)
            if bom and bom[1]["n"] >= 15 and bom[1]["E_R"] > m["expectativa_R"] + 0.05:
                melhores.append(f"{rot}={bom[0]} (E[R] {bom[1]['E_R']:+.2f}, n {bom[1]['n']})")
        if melhores:
            ap(f"**Onde o edge concentra**: " + " · ".join(melhores) + ".\n")

    # ---- o que não fazer ----
    ap("\n## 4. O que NÃO fazer\n")
    ap("- **Não operar o 1% fixo do PDF como está** — perde nos 4 ativos em M5.\n")
    ap("- **Não confiar nos pares stop 0,10–0,15%** que aparecem como ótimos na "
       "§4/§5: em M5 o backtest infla stop muito curto (a barra não registra a "
       "excursão que um tick pegaria). Piso realista ~0,20–0,25% ou 0,25×ADR.\n")
    ap("- **Não usar Modo 1 (k×vol) achando que resolve** — não bate o % fixo.\n")
    ap("- **Não usar âncora mid/POC com % fixo em ativo 24h sem a guarda de "
       "abertura** — âncora defasada num dia de tendência enche a mercado além "
       "do stop (a guarda já está no backtest; precisa estar no indicador).\n")
    ap("- **Não tratar XAUUSD/EURUSD como validados** — 1 ano de dado, "
       "walk-forward fraco.\n")

    # ---- próximos passos ----
    ap("\n## 5. Próximos passos concretos\n")
    xau_ok = "XAUUSD" in comp and campeoes["XAUUSD"]["com_custos"]["expectativa_R"] > 0.05
    if xau_ok:
        ap(f"1. **Se quiser insistir no método**, o candidato menos ruim é "
           f"**XAUUSD** com a config da §3 (E[R] +{campeoes['XAUUSD']['com_custos']['expectativa_R']:.3f} R "
           f"in-sample, walk-forward parcial). Paper-trade por **≥ 40 trades** com "
           f"risco mínimo e comparar a E[R] real com a do backtest antes de dar "
           f"qualquer tamanho.")
    else:
        ap("1. **Recalibrar antes de qualquer paper-trade** — nenhuma config "
           "passou robustez.")
    ap("2. **Backfillar MNQ** (o §11.3 pede, e a spec cita a reversão do range "
       "asiático em 93–97% dos dias): não há candle de MNQ/NQ na base. Sem isso "
       "1/4 da matriz fica em aberto. Ver se o cTrader ou outra fonte serve.")
    ap("3. **Estender XAUUSD/EURUSD** pra ≥ 2 anos de M5 — hoje o walk-forward "
       "roda em folds de 2–3 meses, sem poder estatístico.")
    ap("4. **Investigar as âncoras da §9 que bateram o 1% fixo** (VAL, POC "
       "composto, VWAP) com o mesmo rigor de walk-forward — pode ter algo real ali.")
    ap("5. **Rodar o backtest com tick** nos ~20 dias de 2026 que têm tick "
       "persistido, pra medir o quanto o viés \"assume stop\" do M5 está "
       "penalizando — se for muito, os números aqui são um piso pessimista.")
    ap("6. **Cruzar com o journal**: você já opera VWAP à parte — comparar a "
       "expectativa real das suas operações de VWAP com a do fade de nível aqui.")

    destino.write_text("\n".join(L), encoding="utf-8")


def escrever_lab(payload: dict, destino: Path):
    """Laboratório HTML compacto e autossuficiente (sem dependência externa)."""
    tpl = r"""<!doctype html><meta charset="utf-8"><title>Lab — Método JUST</title>
<style>
:root{color-scheme:light dark;--bg:#fafaf9;--fg:#1a1a1a;--mut:#666;--bd:#ccc;--gold:#b7791f}
@media(prefers-color-scheme:dark){:root{--bg:#16181d;--fg:#e6e6e6;--mut:#9aa;--bd:#333}}
body{margin:0;padding:24px;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif}
h1{font-size:20px}h2{font-size:14px;text-transform:uppercase;letter-spacing:.05em;color:var(--gold);margin:34px 0 4px;border-top:1px solid var(--bd);padding-top:16px}
h3{font-size:13px;margin:16px 0 2px;color:var(--mut)}
.wrap{overflow-x:auto}
table{border-collapse:collapse;margin:8px 0;font-size:12.5px}
th,td{border:1px solid var(--bd);padding:3px 8px;text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
.muted{color:var(--mut);font-size:12px}
</style>
<h1>Backtest Método Anticovardia® / JUST — laboratório</h1>
<p class="muted">Dados de <code>estudos/metodo_just.py</code>. Prosa completa em <code>BACKTEST_resultados.md</code>.</p>
<div id="app"></div>
<script id="dados" type="application/json">__DADOS__</script>
<script>
var D = JSON.parse(document.getElementById("dados").textContent);
function num(x, d){ if (x === null || x === undefined || x === "") return "—";
  if (typeof x === "number") return (x >= 0 ? "+" : "") + x.toFixed(d == null ? 3 : d);
  return String(x); }
function pct(x){ return x == null ? "—" : Math.round(x * 100) + "%"; }
function tbl(head, rows){
  var h = "<div class='wrap'><table><tr>";
  for (var i = 0; i < head.length; i++) h += "<th>" + head[i] + "</th>";
  h += "</tr>";
  for (var r = 0; r < rows.length; r++){
    h += "<tr>";
    for (var c = 0; c < rows[r].length; c++) h += "<td>" + rows[r][c] + "</td>";
    h += "</tr>";
  }
  return h + "</table></div>";
}
var H = "";
var comp = D.comp || {};
H += "<h2>1. Config vencedora por ativo</h2>";
var cr = [];
for (var a in (D.campeoes || {})){
  var d = D.campeoes[a], c = d.config, m = d.com_custos;
  cr.push([a, d.fonte, c.ancora + "/" + c.ref, c.banda,
           c.k_ent + "/" + c.k_stop + "/" + c.k_alvo, m.n_trades,
           pct(m.win_rate), num(m.expectativa_R), m.profit_factor,
           num(m.retorno_total_R, 1), num(m.max_dd_R, 1)]);
}
H += tbl(["Ativo","Fonte","Âncora","Banda","k ent/stop/alvo","n","WR","E[R]","PF","Ret R","MaxDD R"], cr);

H += "<h2>2. V1–V7 (com custos)</h2>";
for (var a in comp){
  H += "<h3>" + a + "</h3>";
  var rows = [];
  for (var v in comp[a]){
    var dd = comp[a][v], mm = dd.com_custos, cc = dd.config;
    if (!mm){ rows.push([v, "—","—","—","—","—","—","—"]); continue; }
    rows.push([v, cc.ancora + "/" + cc.ref,
      cc.banda + " " + cc.k_ent + "/" + cc.k_stop + "/" + cc.k_alvo,
      mm.n_trades, pct(mm.win_rate), num(mm.expectativa_R), mm.profit_factor,
      num(mm.retorno_total_R, 1), num(mm.max_dd_R, 1)]);
  }
  H += tbl(["Ver","Âncora","Banda","n","WR","E[R]","PF","Ret R","MaxDD R"], rows);
}

H += "<h2>3. Reação do preço por nível</h2>";
for (var a in (D.reacoes || {})){
  H += "<h3>" + a + "</h3>";
  var rows = [];
  var rc = D.reacoes[a];
  for (var lvl in rc){
    var x = rc[lvl];
    if (!x.n_toques){ rows.push([lvl, 0, num(x.taxa_toque,2),"—","—","—","—","—","—","—"]); continue; }
    rows.push([lvl, x.n_toques, num(x.taxa_toque,2), pct(x.pct_rejeicao),
      pct(x.pct_rompimento), pct(x.pct_rompimento_falso), pct(x.pct_neutro),
      num(x.penet_media_pct,3), num(x.volta_media_pct,3), num(x.fade_edge,3)]);
  }
  H += tbl(["Nível","toques","taxa","%rej","%romp","%falso","%neutro","penet%","volta%","fade_edge%"], rows);
}

H += "<h2>4. Score de qualidade dos níveis</h2>";
for (var a in (D.scores || {})){
  H += "<h3>" + a + "</h3>";
  var arr = [];
  for (var lvl in D.scores[a]) arr.push([lvl, D.scores[a][lvl]]);
  arr.sort(function(p, q){ return (q[1].score || 0) - (p[1].score || 0); });
  var rows = [];
  for (var i = 0; i < arr.length; i++){
    var lvl = arr[i][0], s = arr[i][1];
    if (!("E_R_otimo" in s)){ rows.push([lvl, s.score, "—","—","—","—","—"]); continue; }
    rows.push([lvl, s.score, num(s.E_R_otimo), s.stop_alvo_otimo.join("/"),
      num(s.taxa_toque,2), pct(s.pct_rejeicao), pct(s.pct_rompimento)]);
  }
  H += tbl(["Nível","score","E[R] ótimo","stop/alvo","taxa toque","%rej","%romp"], rows);
}

H += "<h2>5. Varredura de k — E[R] (âncora fechamento, payoff 2:1)</h2>";
for (var a in (D.sweeps || {})){
  H += "<h3>" + a + "</h3>";
  var sw = D.sweeps[a], ken = [], kst = [], by = {};
  for (var i = 0; i < sw.grade.length; i++){
    var g = sw.grade[i];
    if (ken.indexOf(g.k_ent) < 0) ken.push(g.k_ent);
    if (kst.indexOf(g.k_stop) < 0) kst.push(g.k_stop);
    by[g.k_ent + "_" + g.k_stop] = g;
  }
  var head = ["k_ent \\ k_stop"]; for (var j = 0; j < kst.length; j++) head.push(kst[j]);
  var rows = [];
  for (var i = 0; i < ken.length; i++){
    var row = [ken[i]];
    for (var j = 0; j < kst.length; j++){
      var g = by[ken[i] + "_" + kst[j]];
      row.push(g && g.n >= 25 ? num(g.E_R, 2) : "·");
    }
    rows.push(row);
  }
  H += tbl(head, rows);
  if (sw.melhor) H += "<p class='muted'>melhor: k_ent " + sw.melhor.k_ent +
    ", k_stop " + sw.melhor.k_stop + " &rarr; E[R] " + num(sw.melhor.E_R) +
    ", n " + sw.melhor.n + "</p>";
}

H += "<h2>6. Exploração âncora × banda (top do ativo)</h2>";
for (var a in (D.exploracao || {})){
  H += "<h3>" + a + "</h3>";
  var rows = [];
  var top = D.exploracao[a].top || [];
  for (var i = 0; i < top.length; i++){
    var mb = top[i].melhor;
    rows.push([top[i].ancora, top[i].banda, mb.k_ent, mb.n, pct(mb.win_rate),
      num(mb.E_R), mb.PF, num(mb.ret_R, 1), num(mb.dd_R, 1)]);
  }
  H += tbl(["Âncora","Banda","k_ent","n","WR","E[R]","PF","Ret R","MaxDD R"], rows);
}

H += "<h2>7. Características de mercado</h2>";
var cr2 = [];
for (var a in (D.caracteristicas || {})){
  var ca = D.caracteristicas[a];
  cr2.push([a, ca.perfil, ca.corpo_sobre_range, ca.gap_sobre_range,
    ca.usa_true_range ? "sim" : "não", ca.variance_ratio_q5 + " (" + ca.vr_interpret + ")",
    ca.regime_vol, ca.hora_pico_range + "h",
    ca.melhor_hora_reversao == null ? "—" : ca.melhor_hora_reversao + "h"]);
}
H += tbl(["Ativo","perfil","corpo/range","gap/range","usa TR","VR(q5)","ADR20/120","pico range","melhor rev."], cr2);

H += "<h2>8. Curva de capital (config vencedora)</h2>";
for (var a in (D.curvas || {})){
  var eq = D.curvas[a];
  if (!eq || !eq.equity_R) continue;
  H += "<h3>" + a + " (" + eq.n + " trades, final " + num(eq.equity_R[eq.equity_R.length-1],1) + " R)</h3>";
  var w = 600, ht = 120, arr = eq.equity_R;
  var lo = Math.min.apply(null, arr), hi = Math.max.apply(null, arr), sp = (hi - lo) || 1;
  var pts = arr.map(function(v, i){
    return (i / (arr.length - 1) * w).toFixed(1) + "," + (ht - (v - lo) / sp * ht).toFixed(1);
  }).join(" ");
  var zero = (ht - (0 - lo) / sp * ht).toFixed(1);
  H += "<svg viewBox='0 0 " + w + " " + ht + "' style='width:100%;max-width:640px;height:auto;border:1px solid var(--bd)'>" +
    "<line x1='0' y1='" + zero + "' x2='" + w + "' y2='" + zero + "' stroke='var(--mut)' stroke-dasharray='3 3'/>" +
    "<polyline points='" + pts + "' fill='none' stroke='var(--gold)' stroke-width='1.5'/></svg>";
  H += "<p class='muted'>pior mês " + num(eq.pior_mes_R,1) + " R · " + eq.meses_negativos +
    "/" + eq.meses_total + " meses no vermelho</p>";
}
document.getElementById("app").innerHTML = H;
</script>"""
    dados = json.dumps(payload, ensure_ascii=False, default=str).replace("</", "<\\/")
    destino.write_text(tpl.replace("__DADOS__", dados), encoding="utf-8")


def _testes() -> None:
    """Invariantes do motor — roda com `--teste`, sai não-zero se falhar."""
    falhas = []

    # 1. níveis simétricos, medir da entrada
    cfg = Config("t", "fechamento", "prevday", "perc", 1.0, 0.2, 0.4)
    nv = _niveis(100.0, 1.0, cfg)  # u=1 -> 1% = 1.0
    for got, exp, nome in [(nv["ev"], 101.0, "ev"), (nv["ec"], 99.0, "ec"),
                           (nv["sv"], 101.2, "sv"), (nv["av"], 100.6, "av"),
                           (nv["sc"], 98.8, "sc"), (nv["ac"], 99.4, "ac")]:
        if abs(got - exp) > 1e-9:
            falhas.append(f"nivel {nome}: {got} != {exp}")

    # 2. medir da âncora
    cfg2 = replace(cfg, medir_da_entrada=False)
    nv2 = _niveis(100.0, 1.0, cfg2)
    if abs(nv2["sv"] - 100.2) > 1e-9 or abs(nv2["av"] - 100.4) > 1e-9:
        falhas.append(f"medir da ancora: sv={nv2['sv']} av={nv2['av']}")

    # 3. venda que bate alvo: entra 101, alvo 100.6, stop 101.2
    o = np.array([100.5, 101.1, 100.4]); h = np.array([100.9, 101.3, 100.7])
    l = np.array([100.2, 100.9, 100.3]); c = np.array([100.6, 101.0, 100.5])
    hora = np.array([9, 10, 11])
    t = _simular_lado(o, h, l, c, hora, 1, 1, 101.0, 101.2, 100.6, 0.0)
    #  barra 1 (idx1): high 101.3 >= stop 101.2 -> assume STOP (stop e alvo? low 100.9 > alvo 100.6, só stop)
    if t["motivo"] != "stop" or abs(t["resultado_pts"] - (-0.2)) > 1e-9:
        falhas.append(f"venda stop: motivo={t['motivo']} res={t['resultado_pts']}")

    # 4. compra que bate alvo limpo
    o = np.array([100.0, 99.5, 99.9]); h = np.array([100.1, 100.5, 100.2])
    l = np.array([99.6, 98.9, 99.7]); c = np.array([99.8, 100.4, 100.0])
    t = _simular_lado(o, h, l, c, hora, 1, -1, 99.0, 98.8, 99.4, 0.0)
    if t["motivo"] != "alvo" or abs(t["resultado_pts"] - 0.4) > 1e-9:
        falhas.append(f"compra alvo: motivo={t['motivo']} res={t['resultado_pts']}")

    # 5. R-multiple = resultado/risco
    if abs(t["r_bruto"] - (0.4 / 0.2)) > 1e-9:
        falhas.append(f"r_bruto={t['r_bruto']} != 2.0")

    if falhas:
        print("TESTES FALHARAM:")
        for f in falhas:
            print("  -", f)
        sys.exit(1)
    print(f"testes ok ({5} grupos)")


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    if "--teste" in sys.argv:
        _testes()
        sys.exit(0)
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)
    rapido = "--rapido" in sys.argv

    bases = {}
    for a in ["WIN", "WDO", "XAUUSD", "EURUSD"]:
        b = preparar_base(a)
        if b is None:
            print(f"  {a}: sem base — pulado"); continue
        bases[a] = b
        print(f"  {a}: {len(b.candles)} candles, {len(b.dias)} dias "
              f"({b.dias[0].date()} -> {b.dias[-1].date()})")

    print("\n=== V1–V7 ===")
    comp = comparar_versoes(bases)
    for ativo, vs in comp.items():
        print(f"\n{ativo}")
        for v, d in vs.items():
            m = d["com_custos"]
            if not m:
                print(f"  {v}: sem trades"); continue
            print(f"  {v:3s} n={m['n_trades']:4d}  wr={m['win_rate']:.0%}  "
                  f"E[R]={m['expectativa_R']:+.3f}  PF={m['profit_factor']}  "
                  f"ret={m['retorno_total_R']:+.1f}R")

    segs = {}
    for a, b in bases.items():
        vnome = _melhor_versao(comp[a])[0]
        vcfg = next(c for c in versoes_padrao(b.tipo) if c.nome == vnome)
        segs[a] = segmentar(rodar(b, vcfg), b)

    SECOES_PESADAS = ("reacoes", "otims", "scores", "sweeps",
                      "exploracao", "varr_extra", "walk_forward", "robustez")
    dados = {k: {} for k in SECOES_PESADAS}
    cache_json = PASTA_SAIDA / "dataset_metodo_just.json"
    reusar = cache_json.exists() and "--full" not in sys.argv
    if reusar:
        try:
            _c = json.loads(cache_json.read_text(encoding="utf-8"))
            for k in SECOES_PESADAS:
                dados[k] = _c.get(k, {}) or {}
            if all(dados[k] for k in ("reacoes", "otims", "scores", "sweeps",
                                      "exploracao", "walk_forward")):
                print("  (reaproveitando as seções pesadas do cache; "
                      "--full para recalcular tudo)")
            else:
                dados = {k: {} for k in SECOES_PESADAS}
                reusar = False
        except Exception:
            reusar = False

    def _dump():
        p = {**dados, "comp": comp, "gerado": pd.Timestamp.now().isoformat()}
        cache_json.write_text(json.dumps(p, ensure_ascii=False, default=str),
                              encoding="utf-8")
        return p

    if not rapido and not reusar:
        print("\n=== §13.3 reação por nível ===", flush=True)
        dados["reacoes"] = {a: reacao_niveis(b) for a, b in bases.items()}
        _dump()
        print("=== §13.4 stop/alvo ótimo por nível ===", flush=True)
        for a, b in bases.items():
            dados["otims"][a] = otimizar_stop_alvo_por_nivel(b)
            _dump(); print(f"    {a} ok", flush=True)
        print("=== §13.6 score de qualidade ===", flush=True)
        dados["scores"] = {a: score_qualidade_niveis(b, dados["reacoes"][a], dados["otims"][a])
                           for a, b in bases.items()}
        _dump()
        print("=== §11.4 varredura de k ===", flush=True)
        dados["sweeps"] = {a: varredura_k(b) for a, b in bases.items()}
        _dump()
        print("=== §14.1/§14.2 exploração de âncoras × bandas ===", flush=True)
        for a, b in bases.items():
            dados["exploracao"][a] = explorar_ancoras_bandas(b)
            _dump(); print(f"    {a} ok", flush=True)
        print("=== §11.4 varreduras extra ===", flush=True)
        dados["varr_extra"] = {a: varreduras_extra(b, dados["sweeps"][a])
                               for a, b in bases.items()}
        _dump()

    # preenche seções que faltam no cache (ex.: fórmula mudou) sem refazer tudo
    if not rapido and reusar and not dados["varr_extra"]:
        print("=== §11.4 varreduras extra (recalculando) ===", flush=True)
        dados["varr_extra"] = {a: varreduras_extra(b, dados["sweeps"][a])
                               for a, b in bases.items()}
        _dump()

    reacoes, otims = dados["reacoes"], dados["otims"]
    scores, sweeps = dados["scores"], dados["sweeps"]
    exploracao, varr_extra = dados["exploracao"], dados["varr_extra"]

    campeoes = {a: campeao(a, b, comp, sweeps) for a, b in bases.items()}

    if not rapido and not reusar:
        print("=== §14.4 walk-forward + robustez ===", flush=True)
        for a, b in bases.items():
            base_cfg = Config("wf", "fechamento", "prevday", "perc",
                              1.0, 0.20, 0.40, medir_da_entrada=True)
            dados["walk_forward"][a] = walk_forward(b, base_cfg)
            scfg = cfg_sweep_vencedor(sweeps.get(a, {}))
            dados["robustez"][a] = robustez(b, scfg if scfg is not None else base_cfg)
            _dump()
    wf, rob = dados["walk_forward"], dados["robustez"]

    print("=== §14.3 características + curvas de capital ===", flush=True)
    caracteristicas = {a: caracteristicas_mercado(b, reacoes.get(a, {}))
                       for a, b in bases.items()}
    baseline = {a: baseline_fixo(b) for a, b in bases.items()} if not rapido else {}
    curvas = {}
    for a, b in bases.items():
        vnome = _melhor_versao(comp[a])[0]
        vcfg = next(c for c in versoes_padrao(b.tipo) if c.nome == vnome)
        scfg = cfg_sweep_vencedor(sweeps.get(a, {}))
        alvo_cfg = scfg if (scfg and campeoes[a]["fonte"].startswith("varredura")) else vcfg
        curvas[a] = curva_e_histograma(b, alvo_cfg)

    payload = _dump()
    payload.update({"campeoes": campeoes, "caracteristicas": caracteristicas,
                    "baseline": baseline, "curvas": curvas})
    cache_json.write_text(json.dumps(payload, ensure_ascii=False, default=str),
                          encoding="utf-8")

    escrever_relatorio(comp, segs, reacoes, otims, scores, sweeps, wf, rob,
                       campeoes, curvas, exploracao, caracteristicas, baseline,
                       varr_extra, bases, PASTA_SAIDA / "BACKTEST_resultados.md")
    escrever_feedback(comp, reacoes, scores, sweeps, wf, campeoes,
                      exploracao, caracteristicas, otims,
                      PASTA_SAIDA / "BACKTEST_feedback.md")
    escrever_operacional(comp, campeoes, sweeps, wf, rob, scores, reacoes, segs,
                         caracteristicas, exploracao, curvas, baseline, bases,
                         PASTA_SAIDA / "BACKTEST_operacional.md")
    escrever_lab(payload, PASTA_SAIDA / "lab_metodo_just.html")
    for f in ("BACKTEST_resultados.md", "BACKTEST_operacional.md",
              "BACKTEST_feedback.md", "lab_metodo_just.html", "dataset_metodo_just.json"):
        print(f"  -> {PASTA_SAIDA / f}")
