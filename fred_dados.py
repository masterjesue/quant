# =============================================================================
# fred_dados.py — Indicador de Sentimento de Notícia, Bloco 2 (2026-08-07)
# =============================================================================
#
# Surpresa econômica: valor ATUAL oficial dos EUA vs Previsão (a Previsão
# já vem do Forex Factory, ver calendario_economico.py) — nenhuma fonte de
# calendário acessível (Forex Factory, TradingView, FinancialJuice) traz o
# valor Atual, então usamos a API oficial e gratuita do FRED (Federal
# Reserve Bank of St. Louis, fredaccount.stlouisfed.org) só pros tipos
# onde já mapeamos a série certa — nunca "adivinha" mapeamento incerto.
#
# Bloco SEPARADO da Reação Real de Preço (Bloco 1) e do Mentor de IA
# (Bloco 3) — pedido explícito do Jesué, pra poder comparar/achar
# incongruência entre "o número bateu com o esperado" (aqui) e "o mercado
# reagiu forte ou fraco" (Bloco 1).
#
# LIMITAÇÃO CONHECIDA DE V1 (documentada, não escondida): o FRED reflete a
# revisão mais recente da série, não necessariamente o "1º print" que o
# mercado viu no instante do release — pra isso precisaria do endpoint
# ALFRED (realtime_start/realtime_end), não implementado ainda. Pra
# NFP/CPI/Desemprego, a diferença entre 1º print e revisão costuma ser
# pequena, mas existe — não é garantia de precisão cirúrgica.
# =============================================================================

from __future__ import annotations
import datetime as dt
import json
import time
from pathlib import Path

import requests

import config_backtest as cfg

_BASE_URL = "https://api.stlouisfed.org/fred/series/observations"
_TTL_CACHE_SEGUNDOS = 3 * 60 * 60  # 3h, mesmo padrão do cache do Forex Factory
_TIMEOUT_REDE_SEGUNDOS = 8

# (substring do título do evento, case-insensitive) -> (series_id, units,
# rótulo). `units` usa a transformação nativa da API do FRED (resolve
# CPI m/m e y/y sem cálculo manual nosso — 'chg'=variação absoluta,
# 'pch'=% variação do período anterior, 'pc1'=% variação do ano anterior,
# 'lin'=valor puro, sem transformação). Só os 3 tipos confirmados no
# plano — tabela pequena de propósito, expansível depois, nunca um
# mapeamento "provável" sem conferir contra a API de verdade.
_MAPEAMENTO_FRED_POR_TITULO: list[tuple[str, str, str, str]] = [
    ('unemployment rate', 'UNRATE', 'lin', 'Taxa de Desemprego (EUA)'),
    ('non-farm employment change', 'PAYEMS', 'chg', 'Payroll — variação (EUA)'),
    ('cpi m/m', 'CPIAUCSL', 'pch', 'CPI m/m (EUA)'),
    ('cpi y/y', 'CPIAUCSL', 'pc1', 'CPI y/y (EUA)'),
]


def _mapear_evento_fred(nome_evento: str) -> tuple[str, str, str] | None:
    """None se o evento não tiver mapeamento confirmado — nunca tenta
    adivinhar uma série pra um título não conferido."""
    nome_lower = nome_evento.lower()
    for substring, series_id, units, rotulo in _MAPEAMENTO_FRED_POR_TITULO:
        if substring in nome_lower:
            return series_id, units, rotulo
    return None


def _caminho_cache_fred(series_id: str, units: str) -> Path:
    return cfg.PASTA_DATA / f"fred_cache_{series_id}_{units}.json"


def _buscar_observacao_fred_da_rede(series_id: str, units: str) -> dict | None:
    """Busca a observação MAIS RECENTE da série (já com a transformação de
    `units` aplicada pela própria API). None em qualquer falha — chave não
    configurada, rede fora, série sem dado ainda. Nunca levanta exceção
    pro chamador."""
    chave = cfg.FRED_API_KEY
    if not chave or chave == "SUA_API_KEY_AQUI":
        return None
    params = {
        'series_id': series_id, 'api_key': chave, 'file_type': 'json',
        'units': units, 'sort_order': 'desc', 'limit': 1,
    }
    try:
        resp = requests.get(_BASE_URL, params=params, timeout=_TIMEOUT_REDE_SEGUNDOS)
        resp.raise_for_status()
        observacoes = resp.json().get('observations', [])
    except Exception:
        return None
    if not observacoes:
        return None
    obs = observacoes[0]
    if obs.get('value') in (None, '.', ''):  # FRED usa '.' pra "sem dado ainda"
        return None
    return obs


def _obter_observacao_fred(series_id: str, units: str) -> dict | None:
    """Cache em disco (TTL 3h, mesmo padrão do Forex Factory) — o uso real
    aqui é esporádico (só quando há evento recente do tipo mapeado), bem
    abaixo do limite de 120 req/min do FRED, mas cachear evita reconsultar
    a mesma série repetidas vezes no mesmo tick de 30s."""
    caminho = _caminho_cache_fred(series_id, units)
    if caminho.exists():
        try:
            conteudo = json.loads(caminho.read_text(encoding='utf-8'))
            if time.time() - conteudo['buscado_em'] < _TTL_CACHE_SEGUNDOS:
                return conteudo['observacao']
        except Exception:
            pass

    obs = _buscar_observacao_fred_da_rede(series_id, units)
    if obs is None:
        return None
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix('.tmp')
    tmp.write_text(json.dumps({'observacao': obs, 'buscado_em': time.time()}), encoding='utf-8')
    tmp.replace(caminho)
    return obs


def _buscar_serie_fred_da_rede(series_id: str, units: str, limite: int) -> list[dict] | None:
    """Variante de `_buscar_observacao_fred_da_rede` que traz as `limite`
    observações MAIS RECENTES (não só a última) — pra indicadores que
    precisam de um histórico curto (ex.: VIX, pra calcular variação dia a
    dia). None em qualquer falha, nunca levanta exceção. Descarta pontos
    '.' (sem dado ainda, ex. feriado) — quem chama recebe só observações
    válidas, já ordenadas mais recente primeiro."""
    chave = cfg.FRED_API_KEY
    if not chave or chave == "SUA_API_KEY_AQUI":
        return None
    params = {
        'series_id': series_id, 'api_key': chave, 'file_type': 'json',
        'units': units, 'sort_order': 'desc', 'limit': limite,
    }
    try:
        resp = requests.get(_BASE_URL, params=params, timeout=_TIMEOUT_REDE_SEGUNDOS)
        resp.raise_for_status()
        observacoes = resp.json().get('observations', [])
    except Exception:
        return None
    return [o for o in observacoes if o.get('value') not in (None, '.', '')]


def obter_serie_recente_fred(series_id: str, units: str = 'lin', limite: int = 5) -> list[dict] | None:
    """Cache em disco (mesmo TTL de 3h de `_obter_observacao_fred`, mesmo
    arquivo-por-série-e-unidade — só o sufixo do nome muda pra não colidir
    com o cache de observação única) — pra séries consultadas todo tick de
    1s/30s (como o VIX), cachear evita bater na API do FRED sem parar; a
    série muda no máximo 1x por dia útil. Retorna mais recente primeiro,
    já sem os pontos '.' (sem dado)."""
    caminho = _caminho_cache_fred(series_id, f'{units}_serie{limite}')
    if caminho.exists():
        try:
            conteudo = json.loads(caminho.read_text(encoding='utf-8'))
            if time.time() - conteudo['buscado_em'] < _TTL_CACHE_SEGUNDOS:
                return conteudo['observacoes']
        except Exception:
            pass

    observacoes = _buscar_serie_fred_da_rede(series_id, units, limite)
    if not observacoes:
        return None
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix('.tmp')
    tmp.write_text(json.dumps({'observacoes': observacoes, 'buscado_em': time.time()}), encoding='utf-8')
    tmp.replace(caminho)
    return observacoes


def _parse_numero_ff(texto: str | None) -> float | None:
    """Converte forecast/previous do Forex Factory ("85K", "0.3%", "4.2%")
    pra float na MESMA unidade que a série FRED mapeada usa (K=milhares,
    igual PAYEMS com units=chg; % vira número puro, igual UNRATE/CPIAUCSL
    com units=pch/pc1/lin). Formatos não usados pelos 3 tipos mapeados
    hoje (ex: "B" de bilhões) ficam de fora de propósito — retorna None
    em vez de inventar uma conversão nunca conferida."""
    if not texto:
        return None
    limpo = texto.strip().replace('%', '').replace('K', '').replace('k', '')
    try:
        return float(limpo)
    except ValueError:
        return None


def calcular_surpresa(evento: dict) -> dict | None:
    """Compara o valor ATUAL oficial (FRED) com a Previsão (já vem no
    `evento`, do Forex Factory) — classifica 'acima_do_esperado'/
    'dentro_do_esperado'/'abaixo_do_esperado' (= expectativa frustrada
    quando abaixo, pro contexto de "sentimento de notícia"). None se o
    evento não tiver mapeamento FRED confirmado, ou se o FRED ainda não
    tiver o valor daquele período publicado — nunca inventa."""
    mapeamento = _mapear_evento_fred(evento['nome'])
    if mapeamento is None:
        return None
    series_id, units, rotulo = mapeamento

    obs = _obter_observacao_fred(series_id, units)
    if obs is None:
        return None
    try:
        valor_atual = float(obs['value'])
    except (TypeError, ValueError):
        return None

    previsao = _parse_numero_ff(evento.get('forecast'))
    resultado = {
        'series_id': series_id, 'rotulo': rotulo, 'valor_atual': valor_atual,
        'data_referencia': obs.get('date'), 'previsao': previsao,
    }
    if previsao is None:
        resultado['classificacao'] = 'sem_previsao'
        return resultado

    diferenca = valor_atual - previsao
    resultado['diferenca'] = diferenca
    if abs(diferenca) < 1e-9:
        resultado['classificacao'] = 'dentro_do_esperado'
    elif diferenca > 0:
        resultado['classificacao'] = 'acima_do_esperado'
    else:
        resultado['classificacao'] = 'abaixo_do_esperado'
    return resultado


def obter_surpresas_recentes(limite: int = 3) -> list[dict]:
    """Pra UI/Mentor de IA: surpresa calculada dos eventos de hoje que têm
    mapeamento FRED confirmado, mais recentes primeiro. Não faz sentido
    cachear por evento aqui (ao contrário da Reação de Preço) — a consulta
    FRED em si já é cacheada em disco por série, e o filtro de "evento de
    hoje com mapeamento" é barato."""
    import calendario_economico as cal_eco

    info = cal_eco.calcular_news_impact_dia()
    candidatos = sorted(info['eventos_do_dia'], key=lambda e: e['datetime_brt'], reverse=True)

    resultados = []
    for evento in candidatos:
        surpresa = calcular_surpresa(evento)
        if surpresa is None:
            continue
        resultados.append({**surpresa, 'nome': evento['nome'], 'datetime_evento': evento['datetime_brt']})
        if len(resultados) >= limite:
            break
    return resultados
