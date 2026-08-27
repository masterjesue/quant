# =============================================================================
# calendario_economico.py — Janelas de notícia de alto impacto (Fase 1 e 2)
# =============================================================================
#
# Registrado em 2026-07-02 (ver CHANGELOG.md): Jesué não opera notícia, mas
# confirmou que janelas de alto impacto (payroll, Copom, FOMC) distorcem
# visivelmente a leitura de S/R — foi exatamente um payroll que "gastou" o
# sinal intradiário no caso real WDO 5.231,50 (01-02/07/2026). Esse módulo
# existe pra marcar essas janelas no dashboard, não pra operar a notícia.
#
# Fase 1 (2026-07-04): só Copom/FOMC/NFP, hardcoded, SEM rede.
#
# Fase 2 (2026-08-07): novo incidente real — stop de Jesué foi acionado
# durante o payroll de 07/08/2026 porque ele deixou ordem pendurada sem saber
# que havia divulgação naquele horário. Pesquisa nesta data mostrou que
# investing.com e financialjuice.com NÃO têm API oficial (scraping frágil,
# risco de ToS, quebra sem aviso) — em vez disso, usamos:
#   - Forex Factory (nfs.faireconomy.media) — feed público oficial que o
#     próprio FF disponibiliza pra EAs de MT4/MT5, sem chave, JSON/CSV/ICS.
#     Cobre USD/EUR/GBP/JPY/AUD/CAD/CHF/NZD/CNY — NÃO cobre BRL.
#   - IBGE (calendário oficial de divulgações) — pro lado Brasil (IPCA,
#     PIB), já que o FF não cobre BRL.
# Isso É uma chamada de rede nova (ver `obter_eventos_dinamicos`), decisão
# consciente do Jesué em 2026-08-07 revertendo a restrição original da Fase
# 1 — com cache local + fallback: se a rede falhar, usa o cache mais recente
# disponível; sem cache nenhum, retorna vazio (nunca derruba o dashboard,
# nunca inventa dado). As listas estáticas abaixo continuam existindo como
# base "sempre funciona offline" — o feed dinâmico só complementa.
#
# CONFERIR periodicamente: Copom, FOMC e IBGE divulgam calendário novo uma
# vez por ano; se faltar o ano corrente numa lista abaixo, a função
# correspondente simplesmente retorna vazio (nunca inventa uma data).
# =============================================================================

from __future__ import annotations
import datetime as dt
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

import config_backtest as cfg

BRT = ZoneInfo("America/Sao_Paulo")
ET = ZoneInfo("America/New_York")

# -----------------------------------------------------------------------------
# COPOM (Banco Central do Brasil) — decisão de Selic
# -----------------------------------------------------------------------------
# Fonte: calendário oficial divulgado pelo BCB em 24/06/2025 para todo 2026,
# confirmado via CNN Brasil, InfoMoney, B3 e Poder360 (pesquisa em
# 2026-07-04). Reunião sempre em 2 dias (terça+quarta); decisão anunciada no
# 2º dia, às 18:30 BRT (horário de Brasília, sem variação de DST desde 2019).
HORA_COPOM_BRT = "18:30"
COPOM_POR_ANO: dict[int, list[str]] = {
    2026: [
        "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
        "2026-08-05", "2026-09-16", "2026-11-04", "2026-12-09",
    ],
}

# -----------------------------------------------------------------------------
# FOMC (Federal Reserve) — decisão de juros dos EUA
# -----------------------------------------------------------------------------
# Fonte: federalreserve.gov/monetarypolicy/fomccalendars.htm (pesquisa em
# 2026-07-04) — as 8 reuniões regulares de 2026. Decisão no 2º dia da
# reunião, anunciada às 14:00 horário de Nova York (ET). Convertida pra BRT
# considerando o horário de verão americano (DST): o Brasil não tem mais
# horário de verão desde 2019, então o offset ET→BRT varia ao longo do ano
# (ver `_horario_evento_brt`, feito via zoneinfo — não precisa de tabela
# separada por época do ano).
HORA_FOMC_ET = "14:00"
FOMC_POR_ANO: dict[int, list[str]] = {
    2026: [
        "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
        "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
    ],
}

# -----------------------------------------------------------------------------
# NFP / Payroll (Bureau of Labor Statistics) — Employment Situation report
# -----------------------------------------------------------------------------
# Regra estável e bem conhecida: 1ª sexta-feira de cada mês, 08:30 ET —
# calculado por fórmula, não por lista fixa (confirmado via pesquisa em
# 2026-07-04: bls.gov confirma "geralmente na 1ª sexta, ou desloca se
# houver feriado federal no meio"). Exceções conhecidas entram em
# `EXCECOES_NFP` abaixo, sobrepondo a fórmula.
HORA_NFP_ET = "08:30"

# Exceção CONFIRMADA (bls.gov/news.release/archives/empsit_07022026.htm,
# pesquisa em 2026-07-04): o relatório de junho/2026 saiu em 02/07/2026
# (quinta-feira), não na "1ª sexta" (03/07/2026) — 04/07/2026 (Independence
# Day) cai numa sexta-feira, empurrando o release um dia pra frente. Essa é
# exatamente a mesma data do payroll que aparece no caso real WDO 5.231,50
# documentado por Jesué (susto de notícia 09:30-09:50 BRT em 02/07/2026) —
# confirma o registro batendo com o dado oficial.
EXCECOES_NFP: dict[str, str] = {
    "2026-07": "2026-07-02",
}

# -----------------------------------------------------------------------------
# IPCA (IBGE) — Índice Nacional de Preços ao Consumidor Amplo
# -----------------------------------------------------------------------------
# Fonte: calendário oficial do IBGE (ibge.gov.br/calendario/conjunturais.html,
# pesquisa em 2026-08-07) e ibge.gov.br/estatisticas/.../9256 pro horário
# (divulgação confirmada às 9h). Só datas já publicadas pelo IBGE entram
# aqui — meses sem data confirmada ficam de fora (nunca inventar); completar
# a lista conforme o IBGE for divulgando o resto do ano.
HORA_IPCA_BRT = "09:00"
IPCA_POR_ANO: dict[int, list[str]] = {
    2026: [
        "2026-01-08", "2026-02-03", "2026-03-06", "2026-04-02",
        "2026-05-07", "2026-06-03", "2026-07-03", "2026-08-04",
    ],
}

# -----------------------------------------------------------------------------
# PIB Trimestral (IBGE) — Sistema de Contas Nacionais Trimestrais
# -----------------------------------------------------------------------------
# Fonte: agenciadenoticias.ibge.gov.br, pesquisa em 2026-08-07. Só o 1º e 2º
# tri de 2026 confirmados até agora — 3º/4º entram quando o IBGE publicar.
HORA_PIB_BRT = "09:00"
PIB_POR_ANO: dict[int, list[str]] = {
    2026: ["2026-05-29", "2026-09-01"],
}


def _horario_evento_brt(data_str: str, hora_str: str, tz_origem: ZoneInfo) -> dt.datetime:
    ingenuo = dt.datetime.strptime(f"{data_str} {hora_str}", "%Y-%m-%d %H:%M")
    return ingenuo.replace(tzinfo=tz_origem).astimezone(BRT)


def _primeira_sexta(ano: int, mes: int) -> dt.date:
    d = dt.date(ano, mes, 1)
    while d.weekday() != 4:  # 4 = sexta-feira
        d += dt.timedelta(days=1)
    return d


def _montar_eventos(ano: int) -> list[dict]:
    eventos = []
    for data_str in COPOM_POR_ANO.get(ano, []):
        eventos.append({
            'nome': 'Copom — decisão Selic', 'pais': 'BR', 'tipo': 'copom',
            'datetime_brt': _horario_evento_brt(data_str, HORA_COPOM_BRT, BRT),
            'fonte': 'BCB — calendário oficial 2026 (divulgado 24/06/2025)',
        })
    for data_str in FOMC_POR_ANO.get(ano, []):
        eventos.append({
            'nome': 'FOMC — decisão de juros (EUA)', 'pais': 'US', 'tipo': 'fomc',
            'datetime_brt': _horario_evento_brt(data_str, HORA_FOMC_ET, ET),
            'fonte': 'federalreserve.gov/monetarypolicy/fomccalendars.htm',
        })
    for mes in range(1, 13):
        chave_excecao = f'{ano:04d}-{mes:02d}'
        if chave_excecao in EXCECOES_NFP:
            data_str = EXCECOES_NFP[chave_excecao]
            fonte = 'bls.gov (confirmado — deslocado por feriado, ver EXCECOES_NFP)'
        else:
            data_str = _primeira_sexta(ano, mes).strftime('%Y-%m-%d')
            fonte = 'regra BLS (1ª sexta do mês, 08:30 ET) — aproximado, conferir bls.gov se precisão exata importar'
        eventos.append({
            'nome': 'NFP — payroll (EUA)', 'pais': 'US', 'tipo': 'nfp',
            'datetime_brt': _horario_evento_brt(data_str, HORA_NFP_ET, ET),
            'fonte': fonte,
        })
    for data_str in IPCA_POR_ANO.get(ano, []):
        eventos.append({
            'nome': 'IPCA (Brasil)', 'pais': 'BR', 'tipo': 'ipca',
            'datetime_brt': _horario_evento_brt(data_str, HORA_IPCA_BRT, BRT),
            'fonte': 'IBGE — calendário oficial de divulgações',
        })
    for data_str in PIB_POR_ANO.get(ano, []):
        eventos.append({
            'nome': 'PIB Trimestral (Brasil)', 'pais': 'BR', 'tipo': 'pib',
            'datetime_brt': _horario_evento_brt(data_str, HORA_PIB_BRT, BRT),
            'fonte': 'IBGE — Contas Nacionais Trimestrais',
        })
    eventos.sort(key=lambda e: e['datetime_brt'])
    return eventos


# -----------------------------------------------------------------------------
# Feed dinâmico (Forex Factory, nfs.faireconomy.media) — eventos USD de alto
# impacto (CPI, PPI, Retail Sales, ISM, Jobless Claims, GDP, discursos do
# Fed etc.), além do próprio NFP (já coberto acima pela fórmula estática —
# ele também aparece aqui, é redundância inofensiva, os dois batem). Só
# cobre semana atual + próxima (é tudo que o feed público disponibiliza),
# por isso COMPLEMENTA as listas estáticas acima, não as substitui.
#
# Confirmado em 2026-08-07 que o feed traz exatamente o payroll do incidente
# real que motivou essa Fase 2 (Non-Farm Employment Change / Unemployment
# Rate / Average Hourly Earnings, todos USD/High, 08:30 ET = 09:30 BRT).
#
# Investing.com e financialjuice.com foram avaliados e descartados como
# fonte de dado estruturado: nenhum tem API oficial, só scraping de
# terceiros (risco de ToS + quebra sem aviso) — inaceitável pra algo que
# precisa ser confiável justamente no momento em que mais importa.
# -----------------------------------------------------------------------------
_URLS_FEED_FF = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
_TTL_CACHE_FF_SEGUNDOS = 3 * 60 * 60  # 3h — bem acima do throttle do FF (2 downloads/5min)
_TIMEOUT_REDE_FF_SEGUNDOS = 6


def _caminho_cache_ff() -> Path:
    return cfg.PASTA_DATA / "calendario_ff_cache.json"


def _buscar_feed_ff_da_rede() -> list[dict] | None:
    """None = falha real (rede fora, timeout, 429, 500...). Um 404 em
    `nextweek` NÃO conta como falha — é comportamento normal e documentado
    do CDN do Forex Factory: o arquivo da próxima semana só é publicado
    perto da virada, então 404 só significa "ainda não publicado", não
    "quebrado" (achado real em 2026-08-07, confirmado batendo nisso ao
    vivo — sem esse tratamento, o fetch inteiro falhava toda vez que
    `nextweek` ainda não existia, silenciosamente). Nunca levanta exceção
    pro chamador."""
    eventos_brutos: list[dict] = []
    try:
        for url in _URLS_FEED_FF:
            resp = requests.get(url, timeout=_TIMEOUT_REDE_FF_SEGUNDOS)
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            eventos_brutos.extend(resp.json())
    except Exception:
        return None
    return eventos_brutos


def _ler_cache_ff() -> tuple[list[dict], float] | None:
    caminho = _caminho_cache_ff()
    if not caminho.exists():
        return None
    try:
        conteudo = json.loads(caminho.read_text(encoding='utf-8'))
        return conteudo['eventos'], conteudo['buscado_em']
    except Exception:
        return None


def _gravar_cache_ff(eventos_brutos: list[dict]) -> None:
    caminho = _caminho_cache_ff()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix('.tmp')
    tmp.write_text(
        json.dumps({'eventos': eventos_brutos, 'buscado_em': time.time()}, ensure_ascii=False),
        encoding='utf-8',
    )
    tmp.replace(caminho)


def _obter_eventos_brutos_ff() -> list[dict]:
    cache = _ler_cache_ff()
    if cache is not None:
        eventos_cache, buscado_em = cache
        if time.time() - buscado_em < _TTL_CACHE_FF_SEGUNDOS:
            return eventos_cache
    frescos = _buscar_feed_ff_da_rede()
    if frescos is not None:
        _gravar_cache_ff(frescos)
        return frescos
    # Rede falhou (offline, timeout, feed fora do ar): cache velho é melhor
    # que nada — evento de amanhã cedo ainda aparece mesmo com o fetch de
    # hoje falhando. Sem cache nenhum ainda, retorna vazio (nunca inventa).
    return cache[0] if cache is not None else []


# dashboard.py chama proximos_eventos()/janela_de_noticia_ativa() a cada 1s
# (interval-live) — sem esse cache em memória, cada tick faria leitura+parse
# do JSON em disco pra sempre. TTL curto só pra absorver o tick de 1s; quem
# garante frescor real dos dados é o TTL de 3h do cache em disco acima.
_TTL_MEMORIA_DINAMICOS_SEGUNDOS = 60
_cache_memoria_dinamicos_todos: tuple[list[dict], float] | None = None


def _eventos_dinamicos_todos_niveis() -> list[dict]:
    """Todos os eventos USD do feed (High/Medium/Low, exclui 'Holiday' e
    similares), com `impacto` no dict — base compartilhada por
    `obter_eventos_dinamicos()` (filtra só High, pro alerta de janela) e
    `calcular_news_impact_dia()` (usa todos os níveis, pra contar
    quantidade+importância do dia). Mesmo cache em memória (60s) de
    sempre — só um lugar bate no disco/rede por tick."""
    global _cache_memoria_dinamicos_todos
    if _cache_memoria_dinamicos_todos is not None:
        eventos_cache, buscado_em = _cache_memoria_dinamicos_todos
        if time.time() - buscado_em < _TTL_MEMORIA_DINAMICOS_SEGUNDOS:
            return eventos_cache

    eventos = []
    for bruto in _obter_eventos_brutos_ff():
        impacto = bruto.get('impact')
        if bruto.get('country') != 'USD' or impacto not in ('High', 'Medium', 'Low'):
            continue
        try:
            data_evento = dt.datetime.fromisoformat(bruto['date']).astimezone(BRT)
        except Exception:
            continue
        eventos.append({
            'nome': f"{bruto.get('title', '?')} (EUA)", 'pais': 'US',
            'tipo': f'ff_{impacto.lower()}', 'impacto': impacto,
            'datetime_brt': data_evento,
            # forecast/previous propagados do feed bruto (2026-08-07,
            # achado real: faltavam aqui, então fred_dados.calcular_surpresa
            # nunca conseguia comparar Atual vs Previsão — sempre "sem
            # dado" mesmo quando o FF tinha a previsão).
            'forecast': bruto.get('forecast') or None, 'previous': bruto.get('previous') or None,
            'fonte': f'Forex Factory (nfs.faireconomy.media) — impacto {impacto}',
        })
    eventos.sort(key=lambda e: e['datetime_brt'])
    _cache_memoria_dinamicos_todos = (eventos, time.time())
    return eventos


def obter_eventos_dinamicos() -> list[dict]:
    """Eventos USD de alto impacto vindos do feed público do Forex Factory.
    Complementa (não substitui) `obter_eventos()` — cobre só ~2 semanas."""
    return [e for e in _eventos_dinamicos_todos_niveis() if e['impacto'] == 'High']


_cache_por_ano: dict[int, list[dict]] = {}


def obter_eventos(ano: int) -> list[dict]:
    """Todos os eventos conhecidos de um ano. Vazio (não erro) se o ano
    ainda não tiver calendário oficial carregado acima."""
    if ano not in _cache_por_ano:
        _cache_por_ano[ano] = _montar_eventos(ano)
    return _cache_por_ano[ano]


def proximos_eventos(agora: dt.datetime, janela_horas_antes: int = 6,
                      janela_horas_depois: int = 48) -> list[dict]:
    """Eventos dentro de uma janela ao redor de `agora`. `agora` sem
    timezone é tratado como BRT (mesma convenção do resto do sistema).
    Mescla a base estática (Copom/FOMC/NFP/IPCA/PIB, sempre disponível
    offline) com o feed dinâmico do Forex Factory (CPI/PPI/Retail
    Sales/ISM/Jobless Claims/GDP/Fed etc., só ~2 semanas à frente).
    Nota: o NFP estático e o "Non-Farm Employment Change" do FF têm nomes
    diferentes e aparecem como dois eventos distintos de propósito — é
    redundância inofensiva (os dois batem no mesmo horário), não um bug.
    A dedupe por (nome, minuto) abaixo existe pro caso real de o próprio FF
    repetir um evento de fronteira de semana entre thisweek/nextweek."""
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=BRT)
    eventos = obter_eventos(agora.year) + obter_eventos(agora.year + 1) + obter_eventos_dinamicos()
    vistos = set()
    deduplicados = []
    for e in eventos:
        chave = (e['nome'].split(' (')[0].strip().lower(), e['datetime_brt'].replace(second=0, microsecond=0))
        if chave in vistos:
            continue
        vistos.add(chave)
        deduplicados.append(e)
    ini = agora - dt.timedelta(hours=janela_horas_antes)
    fim = agora + dt.timedelta(hours=janela_horas_depois)
    return sorted(
        (e for e in deduplicados if ini <= e['datetime_brt'] <= fim),
        key=lambda e: e['datetime_brt'],
    )


def janela_de_noticia_ativa(agora: dt.datetime, margem_minutos: int = 30) -> dict | None:
    """Retorna o evento se `agora` cair dentro de `margem_minutos` (antes ou
    depois) de um evento de alto impacto — usado pro badge no dashboard."""
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=BRT)
    candidatos = proximos_eventos(agora, janela_horas_antes=2, janela_horas_depois=2)
    margem = dt.timedelta(minutes=margem_minutos)
    for e in candidatos:
        if abs(e['datetime_brt'] - agora) <= margem:
            return e
    return None


# -----------------------------------------------------------------------------
# NEWS IMPACT DO DIA — score de quantidade+importância de notícia, com
# recomendação de postura e sinalização de dias especiais (2026-08-07,
# pedido do Jesué). Continua não sendo pra operar notícia — é o mesmo
# espírito do resto do módulo, só resumido num indicador único por dia em
# vez de uma lista de eventos crua.
#
# Fórmula (primeira calibração, ajustável depois de ver contra dias reais
# — mesmo espírito de `SCORE_CAP_*`/`ANTICOVARDIA_CAP_*` em
# diario_trade.py, nenhum destes números é definitivo): soma de pontos por
# evento do dia (High=3, Medium=1, Low=0) + PISO garantido pros dias que
# sabidamente sempre mexem com WIN/WDO — Payroll ou Super Quarta nunca
# caem abaixo de ALTO, FOMC ou Copom isolado nunca caem abaixo de MÉDIO —
# pra um Payroll não virar "médio" só por falta de mais notícia no dia.
# Confirmado com Jesué via AskUserQuestion em 2026-08-07 (dias especiais:
# Payroll/Super Quarta/FOMC isolado/Copom isolado/CPI/IPCA; fórmula:
# somatório + piso).
#
# Discursos de autoridade (2026-08-07, pedido do Jesué) — o Forex Factory
# classifica "FOMC Member X Speaks"/"President X Speaks" como impacto Low
# (não é dado agendado, é uma fala), mas isso SUBESTIMA o risco real: é
# justamente o tipo de evento IMPREVISÍVEL (um governador do Fed solta uma
# frase hawkish/dovish fora do script e o mercado reage na hora, sem
# aviso). Tratado como categoria própria, pontuação própria — não fica
# escondido junto com Low de verdade (ex: "Construction Spending m/m").
#
# PMI (2026-08-21, achado real: dia com Flash Manufacturing PMI + Flash
# Services PMI classificado "baixo" pelo sistema, com o Jesué vendo os 2
# no calendário e discordando) — o Forex Factory rotula a versão "Flash"
# do S&P Global como Low (pra eles, a leitura "oficial" que conta é o ISM,
# publicado depois), mas WIN/WDO reagem no Flash também. Mesmo tratamento
# de exceção nomeada que já existe pra discurso: PMI nunca conta como Low
# de verdade, tem piso de Medium — não sobe pra High (FF já marca ISM como
# Medium/High quando é o caso; a exceção só existe pra não perder o Flash
# subestimado).
# -----------------------------------------------------------------------------
PONTOS_POR_IMPACTO_NEWS = {'High': 3, 'Medium': 1, 'Low': 0}
PONTOS_POR_DISCURSO = 1
PISO_PONTOS_NEWS_ALTO = 6
PISO_PONTOS_NEWS_MEDIO = 3
THRESHOLD_NEWS_ALTO = 6
THRESHOLD_NEWS_MEDIO = 3


def _eh_discurso(nome: str) -> bool:
    """Discurso de autoridade (Fed, banco central, presidente etc.) —
    heurística confirmada contra o feed real: todo evento desse tipo no
    Forex Factory termina o título com "Speaks" ("FOMC Member Barkin
    Speaks", "President Trump Speaks")."""
    return 'speaks' in nome.lower()


def _eh_pmi(nome: str) -> bool:
    """PMI (ISM ou S&P Global/Flash) — ver comentário acima de
    PONTOS_POR_IMPACTO_NEWS. Heurística conferida contra o feed real:
    "Flash Manufacturing PMI", "Flash Services PMI", "ISM Manufacturing
    PMI", "ISM Services PMI" — todos têm "pmi" no título."""
    return 'pmi' in nome.lower()

_RECOMENDACAO_NEWS_IMPACT = {
    'alto': 'Dia de alto impacto — evite deixar ordem pendurada nas janelas marcadas abaixo. Considere reduzir tamanho ou ficar de fora nesses horários.',
    'medio': 'Impacto moderado — opere normalmente, mas fique de olho nas janelas de notícia marcadas.',
    'baixo': 'Dia tranquilo — sem eventos de alto impacto previstos.',
}


def calcular_news_impact_dia(data: dt.date | None = None) -> dict:
    """Score do dia (`nivel`: 'alto'/'medio'/'baixo') a partir da
    quantidade+importância dos eventos do dia (base estática
    Copom/FOMC/NFP/IPCA/PIB + feed dinâmico do Forex Factory em TODOS os
    níveis de impacto), com piso garantido pros dias especiais e uma
    recomendação de postura em texto. `data` default = hoje (BRT).
    Retorna também `dias_especiais` (lista de chaves:
    payroll/super_quarta/fomc/copom/cpi/ipca) e `eventos_do_dia` (lista
    completa, ordenada, pra exibir o detalhe)."""
    if data is None:
        data = dt.datetime.now(BRT).date()

    eventos_do_dia = [
        e for e in (obter_eventos(data.year) + _eventos_dinamicos_todos_niveis())
        if e['datetime_brt'].date() == data
    ]

    pontos = 0
    for e in eventos_do_dia:
        impacto = e.get('impacto')
        if impacto:
            if _eh_discurso(e['nome']):
                pontos += PONTOS_POR_DISCURSO
            elif _eh_pmi(e['nome']):
                pontos += max(PONTOS_POR_IMPACTO_NEWS.get(impacto, 0), PONTOS_POR_IMPACTO_NEWS['Medium'])
            else:
                pontos += PONTOS_POR_IMPACTO_NEWS.get(impacto, 0)
        elif e['tipo'] in ('nfp', 'fomc', 'copom'):
            pontos += PONTOS_POR_IMPACTO_NEWS['High']
        elif e['tipo'] in ('ipca', 'pib'):
            pontos += PONTOS_POR_IMPACTO_NEWS['Medium']

    tipos_do_dia = {e['tipo'] for e in eventos_do_dia}
    tem_payroll = 'nfp' in tipos_do_dia
    tem_fomc = 'fomc' in tipos_do_dia
    tem_copom = 'copom' in tipos_do_dia
    tem_super_quarta = tem_fomc and tem_copom
    tem_cpi = any('cpi' in e['nome'].lower() for e in eventos_do_dia)
    tem_ipca = 'ipca' in tipos_do_dia
    n_discursos = sum(1 for e in eventos_do_dia if _eh_discurso(e['nome']))
    # 2+ autoridades falando no mesmo dia é sinal de mais chance de
    # comentário fora do script — vira dia especial próprio; 1 discurso
    # isolado só soma ponto, não vira badge (senão vira ruído, quase todo
    # dia tem 1).
    tem_discursos_fed = n_discursos >= 2

    dias_especiais = []
    if tem_payroll:
        dias_especiais.append('payroll')
    if tem_super_quarta:
        dias_especiais.append('super_quarta')
    elif tem_fomc:
        dias_especiais.append('fomc')
    elif tem_copom:
        dias_especiais.append('copom')
    if tem_cpi:
        dias_especiais.append('cpi')
    if tem_ipca:
        dias_especiais.append('ipca')
    if tem_discursos_fed:
        dias_especiais.append('discursos_fed')

    if tem_payroll or tem_super_quarta:
        pontos = max(pontos, PISO_PONTOS_NEWS_ALTO)
    elif tem_fomc or tem_copom:
        pontos = max(pontos, PISO_PONTOS_NEWS_MEDIO)

    if pontos >= THRESHOLD_NEWS_ALTO:
        nivel = 'alto'
    elif pontos >= THRESHOLD_NEWS_MEDIO:
        nivel = 'medio'
    else:
        nivel = 'baixo'

    return {
        'data': data, 'nivel': nivel, 'pontos': pontos,
        'dias_especiais': dias_especiais,
        'recomendacao': _RECOMENDACAO_NEWS_IMPACT[nivel],
        'eventos_do_dia': sorted(eventos_do_dia, key=lambda e: e['datetime_brt']),
    }


def obter_proximo_evento_relevante(agora: dt.datetime | None = None) -> dict | None:
    """O próximo evento de impacto Médio/Alto — ou um discurso de
    autoridade (ver `_eh_discurso`), mesmo classificado como Low pelo
    Forex Factory — a partir de `agora` (cruza base estática + feed
    dinâmico). Low "de verdade" fica de fora de propósito, é ruído demais
    pra virar destaque (ex: "Loan Officer Survey", "RCM/TIPP Economic
    Optimism"). `agora` sem timezone é tratado como BRT. None se não
    houver nenhum candidato no alcance do feed dinâmico (~2 semanas)."""
    if agora is None:
        agora = dt.datetime.now(BRT)
    if agora.tzinfo is None:
        agora = agora.replace(tzinfo=BRT)

    candidatos = (
        obter_eventos(agora.year) + obter_eventos(agora.year + 1)
        + [e for e in _eventos_dinamicos_todos_niveis()
           if e.get('impacto') in ('High', 'Medium') or _eh_discurso(e['nome'])]
    )
    futuros = [e for e in candidatos if e['datetime_brt'] > agora]
    if not futuros:
        return None
    return min(futuros, key=lambda e: e['datetime_brt'])


def montar_resumo_para_mentor_ia(data: dt.date | None = None) -> str:
    """Formata `calcular_news_impact_dia()` em texto legível pro prompt do
    Mentor de IA (`ai_analyst.gerar_analise_noticias_dia`) — mesma
    convenção de `diario_trade.montar_resumo_para_mentor_ia`: dado
    estruturado formatado como texto, nenhuma lógica de IA aqui."""
    info = calcular_news_impact_dia(data)
    linhas = [f"Nível de impacto do dia: {info['nivel'].upper()} ({info['pontos']} pontos)"]
    if info['dias_especiais']:
        linhas.append(f"Dias especiais: {', '.join(info['dias_especiais'])}")
    if not info['eventos_do_dia']:
        linhas.append("Nenhum evento econômico registrado pra hoje.")
    else:
        linhas.append("Eventos do dia:")
        for e in info['eventos_do_dia']:
            impacto = e.get('impacto') or (
                'High' if e['tipo'] in ('nfp', 'fomc', 'copom')
                else 'Medium' if e['tipo'] in ('ipca', 'pib') else '—'
            )
            # Discurso marcado à parte do impacto oficial (Low do FF
            # subestima o risco real — ver _eh_discurso) pro Mentor de IA
            # não tratar como dado de rotina no prompt.
            marca = ' [DISCURSO — imprevisível, sem horário de reação previsível]' if _eh_discurso(e['nome']) else ''
            linhas.append(f"- {e['datetime_brt'].strftime('%H:%M')} · {e['nome']} · impacto {impacto}{marca}")

    # Reação REAL de preço (Bloco 1, 2026-08-07) — conecta a leitura do
    # calendário com o que o WIN/WDO efetivamente fez, pro Mentor poder
    # comentar se a reação bateu com o esperado ou destoou (pedido do
    # Jesué: "mais análises sobre o dia"). Só entra se já houver reação
    # medida (evento com janela fechada) — nunca inventa antes da hora.
    try:
        reacoes = obter_reacoes_recentes(ativo='WIN', limite=3) + obter_reacoes_recentes(ativo='WDO', limite=3)
    except Exception:
        reacoes = []  # MT5 pode estar indisponível no momento — nunca derruba o resumo por isso
    if reacoes:
        linhas.append("\nReação real de preço medida hoje (tick real do MT5):")
        for r in reacoes:
            comp = r['comparacao']
            detalhe_comp = f"percentil {comp['percentil']:.0f} do histórico" if comp['status'] == 'ok' else 'sem histórico suficiente ainda pra comparar'
            pico_txt = f" — {comp['pico'].upper()}" if comp.get('pico') else ''
            linhas.append(f"- {r['ativo']}: {r['variacao_pontos']:+.0f} pts em {r['janela_minutos']}min após \"{r['nome']}\" ({detalhe_comp}{pico_txt})")

    return '\n'.join(linhas)


# =============================================================================
# REAÇÃO REAL DE PREÇO — Indicador de Sentimento de Notícia, Bloco 1
# (2026-08-07). Mede quanto o WIN/WDO REALMENTE se moveu depois de um
# evento, usando tick real do MT5 — não depende de saber o valor "Atual"
# (que nenhuma fonte de calendário acessível nos dá), só o efeito real no
# book. Complementa o Bloco 2 (FRED, "SE surpreendeu") e o Bloco 3 (RSS,
# "o que a imprensa está dizendo") como blocos SEPARADOS, pra permitir
# comparar/achar incongruência entre eles (pedido explícito do Jesué).
#
# Convenção de direção "pânico/empolgação" (documentada, não é invenção
# arbitrária — mesma lógica macro já usada em `indice_medo_ganancia.py`,
# "dólar × ações" como par risk-off/risk-on): pro WIN (índice), alta =
# empolgação, baixa = pânico. Pro WDO (dólar), alta = pânico (fuga pro
# dólar), baixa = empolgação (risk-on). Isso é convenção MACRO padrão, não
# julgamento sobre o resultado pessoal do Jesué na operação.
# =============================================================================
PERCENTIL_PICO_REACAO = 90  # calibração inicial, ajustável — confirmado com Jesué em 2026-08-07
MINIMO_AMOSTRA_COMPARACAO = 5  # nunca compara contra amostra menor que isso

_DIRECAO_PANICO_EMPOLGACAO = {
    'WIN': {'alta': 'empolgacao', 'baixa': 'panico'},
    'WDO': {'alta': 'panico', 'baixa': 'empolgacao'},
}


def medir_reacao_evento(evento: dict, ativo: str, janela_minutos: int = 15) -> dict | None:
    """Mede a reação REAL de preço do `ativo` (WIN/WDO) nos
    `janela_minutos` seguintes ao horário do evento, via tick real do MT5
    (`mt5_loader.buscar_ticks_periodo`) — nunca candle agregado, resolução
    melhor pra capturar o movimento logo após o release. Retorna `None`
    graciosamente se não houver contrato vigente ou tick suficiente
    (mercado fechado, feriado, evento muito no passado pra ter tick
    salvo) — nunca inventa uma reação sem dado real. Import de
    `mt5_loader`/`persistencia` fica LOCAL (não no topo do módulo) — só
    quem efetivamente mede reação paga o custo de puxar a dependência MT5;
    o resto de `calendario_economico.py` continua usável sem MT5 conectado
    (ex.: testes que só exercitam o motor de calendário)."""
    import mt5_loader
    import persistencia

    contrato = mt5_loader.detectar_contrato_mais_recente(ativo)
    if contrato is None:
        return None

    inicio = evento['datetime_brt'].replace(tzinfo=None)
    fim = inicio + dt.timedelta(minutes=janela_minutos)
    ticks = mt5_loader.buscar_ticks_periodo(contrato, inicio, fim)
    if ticks is None or ticks.empty:
        return None

    preco_inicial = float(ticks.iloc[0]['price'])
    preco_final = float(ticks.iloc[-1]['price'])
    preco_max = float(ticks['price'].max())
    preco_min = float(ticks['price'].min())
    variacao_pontos = preco_final - preco_inicial
    amplitude_pontos = preco_max - preco_min
    direcao = 'alta' if variacao_pontos > 0 else ('baixa' if variacao_pontos < 0 else 'neutro')

    amplitude_vs_atr = None
    df_candles = persistencia.carregar_candles(ativo)
    if df_candles is not None and 'atr' in df_candles.columns:
        candles_do_dia = df_candles[df_candles['datetime'].dt.date == inicio.date()]
        if not candles_do_dia.empty:
            atr_do_dia = candles_do_dia['atr'].mean()
            if atr_do_dia and atr_do_dia > 0:
                amplitude_vs_atr = amplitude_pontos / atr_do_dia

    return {
        'data': inicio.date(), 'datetime_evento': evento['datetime_brt'],
        'tipo_evento': evento['tipo'], 'nome': evento['nome'], 'ativo': ativo,
        'preco_inicial': preco_inicial, 'preco_final': preco_final,
        'variacao_pontos': variacao_pontos, 'amplitude_pontos': amplitude_pontos,
        'amplitude_vs_atr': amplitude_vs_atr, 'direcao': direcao,
        'janela_minutos': janela_minutos, 'n_ticks': len(ticks),
    }


def comparar_reacao_historica(tipo_evento: str, reacao_atual: dict) -> dict:
    """Compara a amplitude de `reacao_atual` contra a distribuição
    histórica de reações do MESMO `tipo_evento` (`eventos_reacao.parquet`,
    via `persistencia.carregar_eventos_reacao`). `pico` vira 'panico'/
    'empolgacao' (ver `_DIRECAO_PANICO_EMPOLGACAO`) quando a amplitude
    atual está no percentil `PERCENTIL_PICO_REACAO` ou acima do histórico
    do tipo. Com amostra menor que `MINIMO_AMOSTRA_COMPARACAO`, retorna
    status 'sem_base' — nunca compara contra amostra pequena demais pra
    significar algo."""
    import persistencia
    historico = persistencia.carregar_eventos_reacao()
    if historico is None or historico.empty:
        return {'status': 'sem_base', 'percentil': None, 'pico': None, 'n_amostra': 0}

    mesmo_tipo = historico[
        (historico['tipo_evento'] == tipo_evento) & (historico['ativo'] == reacao_atual['ativo'])
    ]
    if len(mesmo_tipo) < MINIMO_AMOSTRA_COMPARACAO:
        return {'status': 'sem_base', 'percentil': None, 'pico': None, 'n_amostra': len(mesmo_tipo)}

    amplitude_atual = reacao_atual['amplitude_pontos']
    percentil = float((mesmo_tipo['amplitude_pontos'] < amplitude_atual).mean() * 100)

    pico = None
    if percentil >= PERCENTIL_PICO_REACAO and reacao_atual['direcao'] != 'neutro':
        pico = _DIRECAO_PANICO_EMPOLGACAO.get(reacao_atual['ativo'], {}).get(reacao_atual['direcao'])

    return {'status': 'ok', 'percentil': round(percentil, 1), 'pico': pico, 'n_amostra': len(mesmo_tipo)}


def backfill_reacoes_estaticas(ativos: tuple[str, ...] = ('WIN', 'WDO'), janela_minutos: int = 15) -> int:
    """Popula `eventos_reacao.parquet` com a reação histórica dos tipos
    ESTÁTICOS recorrentes (nfp/fomc/copom/ipca/pib) usando as datas já
    conhecidas (`COPOM_POR_ANO`/`FOMC_POR_ANO`/fórmula NFP/`IPCA_POR_ANO`/
    `PIB_POR_ANO`) + tick histórico real do MT5 — roda 1x (chamado
    manualmente, nunca automático no startup: pode ser lento, é fetch
    real de tick pro MT5), sem precisar esperar o sistema acumular dado
    novo dia a dia. Idempotente — pula (data, tipo, ativo) já presentes
    no histórico, seguro rodar de novo. Eventos sem tick disponível
    (fora da retenção do MT5, feriado, mercado fechado) são pulados
    silenciosamente, nunca inventados. Retorna quantas reações novas
    foram gravadas."""
    import persistencia

    historico = persistencia.carregar_eventos_reacao()
    ja_medidos = set()
    if historico is not None and not historico.empty:
        ja_medidos = set(zip(historico['data'], historico['tipo_evento'], historico['ativo']))

    hoje = dt.datetime.now(BRT).date()
    novas_linhas = []
    for ano in (hoje.year - 1, hoje.year):
        for evento in obter_eventos(ano):
            if evento['datetime_brt'].date() >= hoje:
                continue  # só passado — evento futuro não tem reação pra medir ainda
            for ativo in ativos:
                chave = (evento['datetime_brt'].date(), evento['tipo'], ativo)
                if chave in ja_medidos:
                    continue
                reacao = medir_reacao_evento(evento, ativo, janela_minutos)
                if reacao is not None:
                    novas_linhas.append(reacao)

    if not novas_linhas:
        return 0
    persistencia.salvar_reacao_evento_append(pd.DataFrame(novas_linhas))
    return len(novas_linhas)


_cache_reacoes_hoje: dict[tuple, dict | None] = {}


def obter_reacoes_recentes(ativo: str = 'WIN', limite: int = 3, janela_minutos: int = 15) -> list[dict]:
    """Pra UI: reação medida (ao vivo, cacheada em memória por evento —
    nunca re-busca tick do MT5 pro mesmo evento 2x, já que a reação de um
    evento passado nunca muda depois que a janela fecha) dos últimos
    eventos relevantes já OCORRIDOS hoje (janela já fechada, senão a
    medição ficaria incompleta), com comparação histórica embutida. Não
    persiste em disco aqui — isso é papel de `backfill_reacoes_estaticas`
    (uma vez) ou de uma rotina diária futura, não de toda leitura de UI."""
    agora = dt.datetime.now(BRT)
    info = calcular_news_impact_dia()
    candidatos = [
        e for e in info['eventos_do_dia']
        if e['datetime_brt'] + dt.timedelta(minutes=janela_minutos) < agora
        and (e.get('impacto') in ('High', 'Medium') or e['tipo'] in ('nfp', 'fomc', 'copom', 'ipca', 'pib'))
    ]
    candidatos.sort(key=lambda e: e['datetime_brt'], reverse=True)

    resultados = []
    for evento in candidatos[:limite]:
        # Chave por NOME, não só tipo — vários eventos do feed dinâmico
        # (ex: NFP change/Unemployment Rate/Average Hourly Earnings, todos
        # 'ff_high') caem no MESMO minuto com o MESMO tipo genérico; usar
        # só (datetime, tipo, ativo) colidia os 3 numa única entrada de
        # cache, escondendo 2 deles (achado real, 2026-08-07).
        chave = (evento['datetime_brt'], evento['nome'], ativo)
        # Só cacheia SUCESSO (a reação de um evento passado não muda mais).
        # Um None pode ser falha transitória (MT5 reconectando, achado real
        # de ambiente já documentado no projeto) — nunca cacheado, sempre
        # tenta de novo no próximo tick em vez de ficar preso num "sem
        # dado" permanente por causa de um hiccup passageiro.
        reacao = _cache_reacoes_hoje.get(chave)
        if reacao is None:
            reacao = medir_reacao_evento(evento, ativo, janela_minutos)
            if reacao is not None:
                _cache_reacoes_hoje[chave] = reacao
        if reacao is None:
            continue
        resultados.append({**reacao, 'comparacao': comparar_reacao_historica(evento['tipo'], reacao)})
    return resultados
