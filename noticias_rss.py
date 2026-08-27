# =============================================================================
# noticias_rss.py — Indicador de Sentimento de Notícia, Bloco 3 (2026-08-07)
# =============================================================================
#
# Notícia real e LEGÍVEL por código: RSS oficial do InvestingLive
# (ex-ForexLive, mesmo domínio redirecionado 301 — `investinglive.com/
# feed/`), pesquisado e confirmado como feed de primeira parte (não
# scraping de terceiro), cobre forex/bancos centrais em tempo real.
# Complementa o widget do FinancialJuice já embutido no Quant Lab (iframe
# de outra origem — o navegador nunca deixa ler o texto de dentro dele,
# mesma restrição que já impediu traduzir aquele widget) com manchetes
# que o código PODE realmente ler e passar pro Mentor de IA.
#
# Mesmo padrão de cache disco+memória do feed do Forex Factory
# (`calendario_economico._obter_eventos_brutos_ff`) — nunca martela a
# rede a cada tick do dashboard, nunca inventa manchete quando a rede/
# cache falha.
# =============================================================================

from __future__ import annotations
import json
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import requests

import config_backtest as cfg

_URL_FEED = "https://investinglive.com/feed/"
_TTL_CACHE_DISCO_SEGUNDOS = 15 * 60  # 15min — manchetes mudam mais rápido que o calendário (TTL 3h)
_TTL_CACHE_MEMORIA_SEGUNDOS = 60
_TIMEOUT_REDE_SEGUNDOS = 8


def _caminho_cache() -> Path:
    return cfg.PASTA_DATA / "noticias_rss_cache.json"


def _buscar_manchetes_da_rede(limite: int) -> list[dict] | None:
    """None = falha real (rede fora, timeout, feed mudou de formato).
    Nunca levanta exceção pro chamador — mesmo contrato do fetch do Forex
    Factory em calendario_economico.py."""
    try:
        resp = requests.get(
            _URL_FEED, timeout=_TIMEOUT_REDE_SEGUNDOS,
            headers={'User-Agent': 'Mozilla/5.0'},
        )
        resp.raise_for_status()
        raiz = ET.fromstring(resp.content)
    except Exception:
        return None

    manchetes = []
    for item in raiz.findall('.//item')[:limite]:
        titulo = (item.findtext('title') or '').strip()
        if not titulo:
            continue
        manchetes.append({
            'titulo': titulo,
            'link': (item.findtext('link') or '').strip(),
            'publicado_em': (item.findtext('pubDate') or '').strip(),
        })
    return manchetes


def _ler_cache() -> tuple[list[dict], float] | None:
    caminho = _caminho_cache()
    if not caminho.exists():
        return None
    try:
        conteudo = json.loads(caminho.read_text(encoding='utf-8'))
        return conteudo['manchetes'], conteudo['buscado_em']
    except Exception:
        return None


def _gravar_cache(manchetes: list[dict]) -> None:
    caminho = _caminho_cache()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix('.tmp')
    tmp.write_text(
        json.dumps({'manchetes': manchetes, 'buscado_em': time.time()}, ensure_ascii=False),
        encoding='utf-8',
    )
    tmp.replace(caminho)


# dashboard.py chama isso no tick de 30s (interval-slow) pro card de
# manchetes + toda vez que o Mentor de IA gera uma análise — cache em
# memória absorve ticks repetidos sem re-ler disco a cada 30s.
_cache_memoria: tuple[list[dict], float] | None = None


def obter_manchetes_investinglive(limite: int = 15) -> list[dict]:
    """Manchetes reais mais recentes do RSS do InvestingLive (ex-ForexLive)
    — cache em memória (60s) sobre cache em disco (15min) sobre rede.
    Fallback em cascata igual ao Forex Factory: rede falha → cache velho
    (mesmo vencido) → sem cache nenhum, retorna vazio. Nunca inventa
    manchete."""
    global _cache_memoria
    if _cache_memoria is not None:
        manchetes_cache, buscado_em = _cache_memoria
        if time.time() - buscado_em < _TTL_CACHE_MEMORIA_SEGUNDOS:
            return manchetes_cache[:limite]

    cache_disco = _ler_cache()
    if cache_disco is not None:
        manchetes_disco, buscado_em_disco = cache_disco
        if time.time() - buscado_em_disco < _TTL_CACHE_DISCO_SEGUNDOS:
            _cache_memoria = (manchetes_disco, time.time())
            return manchetes_disco[:limite]

    frescas = _buscar_manchetes_da_rede(limite)
    if frescas is not None:
        _gravar_cache(frescas)
        _cache_memoria = (frescas, time.time())
        return frescas[:limite]

    # Rede falhou: cache velho (em disco) é melhor que nada. Sem cache
    # nenhum ainda, retorna vazio — nunca inventa manchete.
    if cache_disco is not None:
        _cache_memoria = (cache_disco[0], time.time())
        return cache_disco[0][:limite]
    return []
