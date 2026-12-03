# =============================================================================
# diario_trade.py — Diário de Trade: lógica pura, sem Dash/HTML
# =============================================================================
# Mesmo espírito de `metricas.py`/`calendario_economico.py`: módulo de dados
# compartilhado pelos dois front-ends (dashboard.py e dashboard_98.py), zero
# construção de HTML aqui. Planejado em 08/07/2026 — ver
# `C:\Users\jesue\.claude\plans\t-tulo-super-quant-eager-knuth.md`.
#
# Uma operação = uma linha em `data/base_processada/diario_trades.parquet`
# (via `persistencia.salvar_diario`/`carregar_diario`). Vem de duas fontes:
# migração única do `diario.xlsm` (`fonte_registro='importado_xlsm'`,
# ver `migrar_diario_xlsm.py`) ou lançamento manual no app
# (`fonte_registro='manual'`).
# =============================================================================

from __future__ import annotations

import io
import json
import logging
import math

# Mesmo logger nomeado configurado em dashboard.py/dashboard_98.py (que já
# rodou e anexou o FileHandler antes desta função ser chamada — ver
# `_sincronizar_posicoes_background` nos dois arquivos). Pegar pelo nome
# aqui reaproveita o handler existente sem reconfigurar nada.
_log_sync = logging.getLogger('sync_posicoes')
from datetime import datetime, date, time, timedelta
from time import monotonic
from pathlib import Path

import pandas as pd
from PIL import Image

import config_backtest as cfg
import persistencia
import mt5_loader
import contas_ativos

# -----------------------------------------------------------------------------
# VOCABULÁRIOS CANÔNICOS
# -----------------------------------------------------------------------------
# `Estratégia`/`Sala Op.\Análise` na planilha original são texto livre com
# deriva de acentuação (~26 grafias pra ~15-18 conceitos reais, ver
# CHANGELOG.md da migração) — aqui viram um vocabulário fechado, revisado
# pelo Jesué via `migrar_diario_xlsm.py --dry-run` antes da escrita real.

ESTRATEGIA_TAGS_CANONICAS = [
    "suporte_resistencia",
    "lta_ltb",
    "canal",
    "inversao_polaridade",
    "bandeira",
    "pullback_mme21",
    "medias_moveis",
    "triangulo",
    "fibonacci",
    "rompimento",
    "reteste",
    "topo_fundo_duplo",
    "ombro_cabeca_ombro",
    "abc",
    "outro",
]

SALA_ANALISE_CANONICA = [
    "btv_igor",
    "btv_marquinhos",
    "btv_kita",
    "analise_propria",
    "outro",
]

TIPO_OPERACAO = ["long", "short"]

# 'Simulador' NÃO entra aqui — vira a flag `is_simulated` própria (unifica
# o que a planilha original espalhava entre a aba Diario e a aba Sim).
TIPO_SAIDA = ["stop", "breakeven", "gain", "manual"]
# Nomeado porque `status_do_dia` conta stops do dia — comparar com a string
# solta em outro arquivo é o tipo de acoplamento que quebra em silêncio.
TIPO_SAIDA_STOP = "stop"

# Vocabulário ABERTO (não travado) — a UI permite adicionar tags novas além
# desta lista inicial, que só serve de sugestão/autocomplete.
TAGS_SETUP_ERRO_INICIAIS = [
    "entrada_antecipada",
    "entrada_atrasada",
    "sem_confirmacao",
    "contra_tendencia",
    "protecao_tardia",
    "alvo_mal_dimensionado",
    "operou_fora_da_janela",
    "gerenciamento_correto",
    "disciplina_apos_loss",
]

# Vocabulário ABERTO pra "Print Emocional" (mapa emocional, feedback
# diário.txt 2026-07-11) — mesmo espírito de TAGS_SETUP_ERRO_INICIAIS,
# semente inicial pro cadastro de `tags_emocionais` (ver seção de CRUD
# de Estratégias/R:R/Tags mais abaixo).
TAGS_EMOCIONAIS_INICIAIS = [
    "ansiedade",
    "euforia",
    "medo",
    "confianca_excessiva",
    "raiva",
    "frustracao",
    "calma",
    "impaciencia",
    "duvida",
    "foco",
]

# Faixas do "Sentimento de Mercado" (0-100) — mesma escala do Fear & Greed
# Index pesquisado (CNN): 0-24 Medo Extremo, 25-49 Medo, 50 Neutro,
# 51-75 Ganância, 76-100 Ganância Extrema.
# Bug real 2026-07-21 (achado testando o slider ao vivo): as marcas visuais
# do componente ficam em 0/25/50/75/100 (ver `_MARCAS_SENTIMENTO_MERCADO`),
# mas o corte original entre Ganância/Ganância Extrema caía em 74/75 — o
# valor exato 75 (onde a marca diz "Ganância") classificava como "Ganância
# Extrema". As outras 2 marcas (25 e 50) já batiam certinho com o corte de
# faixa; só essa ficou 1 ponto deslocada. Corrigido movendo o corte pra
# 75/76, incluindo a marca na faixa que ela nomeia.
SENTIMENTO_MERCADO_FAIXAS = [
    (0, 24, "Medo Extremo", "red"),
    (25, 49, "Medo", "yellow"),
    (50, 50, "Neutro", "text2"),
    (51, 75, "Ganância", "yellow"),
    (76, 100, "Ganância Extrema", "green"),
]


def classificar_sentimento_mercado(valor) -> tuple[str, str] | None:
    """(nome_da_faixa, chave_de_cor) pro valor 0-100 do slider de
    Sentimento de Mercado — `None` se `valor` não for um número válido
    (campo ainda não preenchido)."""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return None
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return None
    for minimo, maximo, nome, cor in SENTIMENTO_MERCADO_FAIXAS:
        if minimo <= v <= maximo:
            return nome, cor
    return None

# -----------------------------------------------------------------------------
# ESTRATÉGIAS / PRESETS R:R / TAGS SETUP-ERRO — cadastro editável (aba
# "Estratégias", feedback diário.txt 2026-07-11). Substitui as listas fixas
# acima (`ESTRATEGIA_TAGS_CANONICAS`/`TAGS_SETUP_ERRO_INICIAIS`) por tabelas
# persistidas que o usuário cria/edita/desativa — na 1ª chamada, cada tabela
# é semeada (bootstrap) a partir da lista antiga correspondente, pra todo
# trade histórico continuar resolvendo o mesmo slug de sempre. Nunca
# DELETA de verdade (`ativo=False`): trades antigos podem referenciar o
# slug, sumir da tabela quebraria o Histórico.
# -----------------------------------------------------------------------------

COLUNAS_ESTRATEGIAS = [
    "id", "slug", "nome", "descricao", "checklist", "categoria", "ativo", "criado_em",
    # Upgrade 2026-08-28 (ebook "5 Estratégias para o Gráfico de 1 Minuto",
    # trazido pelo Jesué de `referencia/`) — campos que espelham a estrutura
    # de cada capítulo do ebook (Ativo ideal / Janela / Stop / Alvo / Passo a
    # passo / Quando NÃO operar / Erro mais comum), generalizados pra
    # qualquer estratégia cadastrada, não só as 5 novas. Todos opcionais/
    # retrocompatíveis — `listar_estrategias`/`criar_estrategia`/
    # `editar_estrategia` já fazem `reindex(columns=COLUNAS_ESTRATEGIAS)`
    # antes de ler ou escrever, então um parquet antigo sem estas colunas
    # nunca dá KeyError (mesmo cuidado já documentado no bug de
    # Gerenciamento de Risco, 2026-08-05).
    "ativo_ideal", "janela_ideal", "regra_stop", "regra_alvo",
    "passo_a_passo", "quando_nao_operar", "erro_mais_comum",
    # Mídia — mesma disciplina "nome do arquivo em disco, nunca o path
    # completo" já usada em `imagem_arquivo`/`imagens_adicionais` do trade.
    "imagem_capa", "imagens_ilustracao", "anexos",
]

# Colunas de lista dentro do schema acima — voltam do parquet como numpy
# array (mesma pegadinha de `_para_lista`/`COLUNAS_LISTA_TRADE`); usado por
# `criar_estrategia`/`editar_estrategia` pra normalizar antes de gravar.
COLUNAS_LISTA_ESTRATEGIA = ["checklist", "passo_a_passo", "quando_nao_operar", "imagens_ilustracao", "anexos"]

# Categoria da estratégia (2026-07-30, "upgrade diario.docx") — característica
# do SETUP em si (definição padrão dos livros de price action), não do
# resultado nem da direção. Serve pra agrupar "melhor estratégia por
# categoria" no bloco Análise de Estratégia.
#   tendencia    = opera a CONTINUAÇÃO de um movimento (rompimento, pullback
#                  a favor da tendência, bandeira/canal, alinhamento de médias)
#   reversao     = opera a REJEIÇÃO de um nível ou a virada de um padrão
#                  (bounce, OCO, topo/fundo duplo)
#   lateralidade = setup que só faz sentido em mercado sem direção definida
#                  (range, compressão, indecisão)
CATEGORIA_ESTRATEGIA_OPCOES = ["tendencia", "reversao", "lateralidade"]
ROTULO_CATEGORIA_ESTRATEGIA = {
    "tendencia": "Tendência", "reversao": "Reversão", "lateralidade": "Lateralidade",
}
COLUNAS_TAGS_SETUP_ERRO = ["id", "slug", "nome", "tipo", "ativo", "criado_em"]

# Checklist Pré-Trade (Playbook, 2026-08-02) — cadastro geral de itens de
# checklist, NÃO ligado a estratégia (é o ritual diário de pré-mercado,
# igual pra qualquer setup). `padrao=True` marca qual checklist o guarda-
# corpo de Posição usa quando não há escolha explícita — só 1 por vez.
# 2026-08-03 (pedido do Jesué): os limites de "quantos trades por dia" do
# guarda-corpo (`status_do_dia`) eram constantes fixas do sistema
# (`cfg.DIARIO_LIMITE_TRADES_DIA`/`DIARIO_TRADES_DIA_CRITICO`/
# `DIARIO_LIMITE_STOPS_DIA`) — agora viram campos editáveis AQUI, no
# cadastro do Checklist Pré-Trade (o "plano" do Jesué, não uma regra do
# sistema). `None` num checklist antigo (criado antes desta migração) cai
# pro valor de `config_backtest.py` como default — ver `status_do_dia`.
COLUNAS_CHECKLIST_PRETRADE = [
    "id", "slug", "nome", "itens", "padrao", "ativo", "criado_em",
    "limite_trades_dia", "limite_critico_trades_dia", "limite_stops_dia",
    # 2026-08-06 — 3 requisitos pedidos junto (ver [[project_reorg_cadastro_
    # checklist_pretrade]] na memória): (1) limite de trades/dia por ATIVO
    # (dict {ativo: limite} — TETO PRÓPRIO por ativo, checado JUNTO com
    # `limite_trades_dia`, não mais em vez dele — ver `status_do_dia`.
    # Corrigido 2026-08-07: até então a soma substituía o limite geral,
    # pedido do Jesué pra virarem duas coisas independentes); (2)/(3) metas
    # em R$ do dia — prejuízo (peso MÁXIMO de alerta, sobrepõe os outros
    # motivos) e ganho (conquista, não é alerta). `None`/`{}` em qualquer
    # um destes cai pro comportamento anterior (sem essas metas ativas).
    "limite_trades_por_ativo", "meta_prejuizo_dia", "meta_ganho_dia",
    # Metas semanais (2026-08-07, mesmo pedido, janela domingo-a-sábado —
    # ver `status_da_semana`) — mesma convenção de opt-in por `None`.
    "meta_prejuizo_semanal", "meta_ganho_semanal",
]

# Gerenciamento de Risco (Playbook, 2026-08-02; corrigido 2026-08-03) —
# cadastro SEPARADO e reutilizável (substitui os antigos R:R Presets).
# Correção do Jesué: NÃO é vinculado à Estratégia — é definido PRIMEIRO por
# ATIVO (WIN/WDO têm parâmetros de pontuação/volatilidade diferentes).
# `ativo_mercado` guarda o instrumento ("WIN"/"WDO" — nome deliberadamente
# diferente da coluna `ativo` de ativo/inativo do cadastro, que todo outro
# registro deste arquivo usa pro mesmo propósito). `padrao` é escopado POR
# `ativo_mercado` (WIN tem seu próprio padrão, WDO o seu — ver
# `definir_gerenciamento_risco_padrao`), não um padrão global único.
COLUNAS_GERENCIAMENTO_RISCO = [
    "id", "slug", "nome", "ativo_mercado", "alvo_pontos", "stop_pontos", "breakeven_pontos",
    "regra_saida", "regra_conduta", "justificativa", "padrao", "ativo", "criado_em",
]


def _slugificar(nome: str) -> str:
    """snake_case (minúsculas, sem acento — 'á'->'a' via NFKD, espaço/hífen
    vira underscore, remove o que sobrar fora de a-z0-9_) — mesma convenção
    das listas hardcoded originais (ex. 'suporte_resistencia'), mas sem
    simplesmente descartar a letra acentuada (nomes em português têm
    acento o tempo todo; descartar em vez de dobrar pra ascii deixaria o
    slug corrompido, ex. 'estratgia' em vez de 'estrategia')."""
    import re
    import unicodedata
    sem_acento = unicodedata.normalize("NFKD", nome.strip().lower())
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    s = re.sub(r"[\s\-]+", "_", sem_acento)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s or "sem_nome"


# Seed dos 5 setups do ebook "5 Estratégias para o Gráfico de 1 Minuto"
# (referencia/5-estrategias-mercado-internacional.pdf, trazido pelo Jesué
# 2026-08-28) — todo o texto abaixo é PARÁFRASE PRÓPRIA da lógica de cada
# setup, nunca transcrição do PDF, e os títulos já são termos genéricos de
# mercado (nenhum atrelado a curso/professor específico — mesmo cuidado de
# direitos autorais do caso "Método Prime", ver CHANGELOG 2026-08-19).
# Inserido de forma ADITIVA e IDEMPOTENTE (`_seed_estrategias_ebook_se_
# necessario`, abaixo) — só grava os que ainda não existem pelo `slug`.
_SEED_ESTRATEGIAS_EBOOK = [
    {
        "nome": "Rompimento da Abertura", "categoria": "tendencia",
        "descricao": "Marca o range dos primeiros candles da sessão e entra na direção do rompimento "
                     "confirmado por fechamento fora dele — funciona melhor na abertura de Nova York.",
        "ativo_ideal": "US100 (também funciona em XAUUSD na abertura de NY)",
        "janela_ideal": "Primeiros 30–45 min da sessão de Nova York",
        "regra_stop": "No lado oposto do range de abertura",
        "regra_alvo": "Altura do range projetada na direção do rompimento (mínimo 1:1,5) — realizar "
                      "parcial e proteger o restante na entrada",
        "passo_a_passo": [
            "Marcar a máxima e a mínima dos primeiros candles da sessão — esse é o range de abertura",
            "Aguardar um candle fechar fora do range (fechamento, não só pavio)",
            "Entrar no início do candle seguinte, na direção do rompimento",
            "Stop no lado oposto do range — se ficar largo demais, pular a operação",
            "Alvo: altura do range projetada; realizar parcial e mover o stop pra entrada",
        ],
        "quando_nao_operar": [
            "Range de abertura estreito demais (rompimento sem força) ou largo demais (stop impagável)",
            "Dias de decisão de juros/payroll — a abertura vira ruído",
            "Depois que a força inicial da abertura já se dissipou",
        ],
        "erro_mais_comum": "Entrar no pavio que fura o range sem esperar o fechamento do candle — "
                           "metade desses furos volta pra dentro.",
    },
    {
        "nome": "Pullback na Estrutura", "categoria": "tendencia",
        "descricao": "Price action puro: lê topos e fundos direto no gráfico e entra na retomada da "
                     "tendência após o pullback até a estrutura rompida, sem nenhum indicador.",
        "ativo_ideal": "Qualquer ativo com tendência clara em andamento",
        "janela_ideal": None,
        "regra_stop": "Abaixo do fundo mais recente (compra) / acima do topo mais recente (venda)",
        "regra_alvo": "Projeção do último impulso a partir da zona de entrada (mínimo 1:1,5)",
        "passo_a_passo": [
            "Ler a estrutura: topos e fundos ascendentes = tendência de alta (invertido pra baixa)",
            "Marcar o último topo rompido — essa região vira piso após o rompimento",
            "Aguardar o pullback até essa região sem formar um fundo abaixo do anterior",
            "Esperar um candle de força na direção da tendência dentro da zona",
            "Entrar no rompimento da máxima do candle de força; stop abaixo do fundo do pullback",
        ],
        "quando_nao_operar": [
            "Estrutura ilegível (topos/fundos desencontrados, mercado de lado)",
            "Pullback que devora mais de 70% do impulso anterior",
            "Contra a estrutura de um tempo gráfico maior",
        ],
        "erro_mais_comum": "Entrar no meio do pullback só por 'ter chegado na zona' — sem o candle de "
                           "força, ainda não há confirmação.",
    },
    {
        "nome": "Rejeição na VWAP", "categoria": "reversao",
        "descricao": "Opera a volta do preço até a VWAP quando ele estica demais e mostra exaustão — "
                     "o preço como um elástico preso na média do dia.",
        "ativo_ideal": "XAUUSD (também funciona no US100 fora da abertura)",
        "janela_ideal": "Fora da 1ª hora de pregão (VWAP ainda instável)",
        "regra_stop": "Acima da máxima do candle de exaustão (venda) / abaixo da mínima (compra)",
        "regra_alvo": "A própria linha da VWAP — sair ao tocar, sem esperar atravessar",
        "passo_a_passo": [
            "Identificar o preço esticado longe da VWAP (banda de desvio, ou 5+ candles seguidos sem recuo)",
            "Aguardar um candle de exaustão (pavio longo contra o movimento, ou reversão engolfando o anterior)",
            "Entrar na direção da VWAP, no rompimento do candle de exaustão",
            "Stop no lado oposto do candle de exaustão",
            "Sair ao tocar a VWAP",
        ],
        "quando_nao_operar": [
            "Tendência forte com preço grudado numa banda — pode esticar por horas",
            "Perto de rompimento de máxima/mínima do dia — exaustão pode virar continuação",
            "Primeira hora de pregão, VWAP ainda com poucos dados",
        ],
        "erro_mais_comum": "Vender só porque 'subiu demais' — sem o candle de exaustão confirmando, "
                           "esticado pode esticar mais.",
    },
    {
        "nome": "Sweep de Topo e Fundo (Caça de Liquidez)", "categoria": "reversao",
        "descricao": "Entra depois que o preço varre os stops acumulados num topo/fundo óbvio e fecha "
                     "de volta pra dentro — opera o movimento real que vem depois da caçada.",
        "ativo_ideal": "BTCUSD e XAUUSD",
        "janela_ideal": None,
        "regra_stop": "Alguns pontos além do pavio da caçada",
        "regra_alvo": "Lado oposto do range varrido (mínimo 1:1,5), parcial no meio do caminho",
        "passo_a_passo": [
            "Marcar um topo ou fundo óbvio (máxima/mínima do dia anterior, sessão asiática, range recente)",
            "Aguardar o preço furar o nível com um pavio e FECHAR de volta pra dentro",
            "Entrar na direção contrária ao furo, no rompimento do candle de varredura",
            "Stop alguns pontos além do pavio",
            "Alvo no extremo oposto do range, parcial no meio",
        ],
        "quando_nao_operar": [
            "Candle fecha ALÉM do nível (não só o pavio) — isso é rompimento real, não varredura",
            "Nível 'inventado' que ninguém mais enxerga",
            "BTCUSD em fim de semana — liquidez baixa gera pavios aleatórios",
        ],
        "erro_mais_comum": "Antecipar a entrada antes do candle fechar de volta pra dentro — metade "
                           "das varreduras vira rompimento de verdade.",
    },
    {
        "nome": "Operando o Range (Lateralidade)", "categoria": "lateralidade",
        "descricao": "Vende o teto e compra o piso de uma consolidação bem definida, sempre com candle "
                     "de rejeição confirmando — a estratégia pros momentos sem direção que as outras evitam.",
        "ativo_ideal": "XAUUSD/BTCUSD fora da abertura; US100 no horário de almoço americano",
        "janela_ideal": "Fora de horários de abertura/notícias",
        "regra_stop": "Alguns pontos além do extremo do range",
        "regra_alvo": "Extremo oposto do range, parcial no meio, mover stop pra entrada na parcial",
        "passo_a_passo": [
            "Identificar a consolidação: teto e piso com pelo menos 2 toques cada",
            "Medir a altura do range — precisa caber pelo menos 1,5x o stop",
            "Aguardar o preço chegar num extremo e formar um candle de rejeição",
            "Entrar na direção oposta ao extremo, no rompimento do candle de rejeição",
            "Stop além do extremo; alvo no lado oposto, parcial no meio",
        ],
        "quando_nao_operar": [
            "Range recém-formado com só 1 toque de cada lado",
            "Perto de horários de abertura ou notícias — ranges se rompem exatamente aí",
            "Depois de 4-5 idas e vindas completas — quanto mais velho, mais perto da ruptura",
        ],
        "erro_mais_comum": "Continuar vendendo o topo depois que o candle FECHOU acima dele — isso já "
                           "é rompimento, não rejeição.",
    },
]


def _seed_estrategias_ebook_se_necessario(df: pd.DataFrame) -> pd.DataFrame:
    """Insere os 5 setups de `_SEED_ESTRATEGIAS_EBOOK` que ainda não existem
    no catálogo (checagem por `slug`) — auto-terminante: depois da 1ª
    escrita bem-sucedida (em qualquer processo), os slugs já estão no
    parquet e esta função não escreve mais nada, só faz um `in` barato a
    cada leitura fria (cache TTL de `listar_estrategias` cobre o resto)."""
    df = df.reindex(columns=COLUNAS_ESTRATEGIAS)
    existentes = set(df["slug"]) if not df.empty else set()
    faltando = [item for item in _SEED_ESTRATEGIAS_EBOOK if _slugificar(item["nome"]) not in existentes]
    if not faltando:
        return df
    criado_em = datetime.now()
    proximo_id = _proximo_id(df)
    novas = []
    for i, item in enumerate(faltando):
        novas.append({
            "id": proximo_id + i, "slug": _slugificar(item["nome"]), "nome": item["nome"],
            "descricao": item["descricao"], "checklist": [], "categoria": item["categoria"],
            "ativo": True, "criado_em": criado_em,
            "ativo_ideal": item["ativo_ideal"], "janela_ideal": item["janela_ideal"],
            "regra_stop": item["regra_stop"], "regra_alvo": item["regra_alvo"],
            "passo_a_passo": item["passo_a_passo"], "quando_nao_operar": item["quando_nao_operar"],
            "erro_mais_comum": item["erro_mais_comum"],
            "imagem_capa": None, "imagens_ilustracao": [], "anexos": [],
        })
    df = pd.concat([df, pd.DataFrame(novas, columns=COLUNAS_ESTRATEGIAS)], ignore_index=True)
    persistencia.salvar_estrategias(df)
    return df


def _proximo_id(df: pd.DataFrame | None) -> int:
    if df is None or df.empty:
        return 1
    return int(df["id"].max()) + 1


# Cache curto (TTL, mesmo padrão de contas_ativos.py) — bug real
# 2026-08-15 (hard test): `_construir_diario_estrategias` chama
# `listar_estrategias` 6x num único render (tabela, mapa de nomes, mapa de
# categorias x2, score de confiabilidade, tags a pontuar) — cada chamada
# relia o parquet do disco E refazia `reindex`/filtro/`sort_values` do
# zero. Medido: ~95ms cumulativos só nisso. `_invalidar_cache_estrategias`
# é chamado pelos 3 escritores (seed/criar/editar) — quem acabou de
# escrever vê o resultado na hora; TTL curto cobre o resto.
_CACHE_TTL_ESTRATEGIAS_S = 5.0
_cache_estrategias: dict[bool, tuple[float, pd.DataFrame]] = {}


def _invalidar_cache_estrategias():
    _cache_estrategias.clear()


def listar_estrategias(somente_ativas: bool = True) -> pd.DataFrame:
    """Cadastro de estratégias — semeia a partir de `ESTRATEGIA_TAGS_
    CANONICAS` na 1ª chamada (tabela ainda não existe em disco)."""
    agora = monotonic()
    cache = _cache_estrategias.get(somente_ativas)
    if cache is not None and (agora - cache[0]) < _CACHE_TTL_ESTRATEGIAS_S:
        # `.copy()` por segurança (mesmo cuidado aplicado em
        # persistencia.carregar_diario, 2026-08-15) — nenhum chamador atual
        # muta o df em memória, mas devolver o objeto cacheado cru deixaria
        # qualquer mutação futura vazar pros outros 6+ call-sites que
        # compartilham este cache dentro da mesma janela de TTL.
        return cache[1].copy()
    df = persistencia.carregar_estrategias()
    if df is None:
        criado_em = datetime.now()
        df = pd.DataFrame([
            {"id": i + 1, "slug": slug, "nome": slug.replace("_", " ").title(),
             "descricao": "", "checklist": [], "categoria": None, "ativo": True, "criado_em": criado_em}
            for i, slug in enumerate(ESTRATEGIA_TAGS_CANONICAS)
        ], columns=COLUNAS_ESTRATEGIAS)
        persistencia.salvar_estrategias(df)
    df = _seed_estrategias_ebook_se_necessario(df)
    df = df.reindex(columns=COLUNAS_ESTRATEGIAS)
    if somente_ativas:
        df = df[df["ativo"].astype(bool)]
    resultado = df.sort_values("nome").reset_index(drop=True)
    _cache_estrategias[somente_ativas] = (agora, resultado)
    return resultado.copy()


def criar_estrategia(nome: str, descricao: str = "", checklist: list[str] | None = None,
                      categoria: str | None = None, ativo_ideal: str | None = None,
                      janela_ideal: str | None = None, regra_stop: str | None = None,
                      regra_alvo: str | None = None, passo_a_passo: list[str] | None = None,
                      quando_nao_operar: list[str] | None = None,
                      erro_mais_comum: str | None = None) -> int | None:
    """Imagem/anexos NÃO entram aqui de propósito — só existem depois que a
    estratégia já tem um `slug` estável (o nome de arquivo em disco é
    derivado dele), então a UI só habilita upload depois deste 1º save. Ver
    `salvar_imagem_ilustracao_estrategia`/`salvar_anexo_estrategia`."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_estrategias()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_ESTRATEGIAS)
        df = df.reindex(columns=COLUNAS_ESTRATEGIAS)
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome), "nome": nome.strip(),
            "descricao": descricao or "", "checklist": list(checklist or []),
            "categoria": categoria, "ativo": True, "criado_em": datetime.now(),
            "ativo_ideal": ativo_ideal or None, "janela_ideal": janela_ideal or None,
            "regra_stop": regra_stop or None, "regra_alvo": regra_alvo or None,
            "passo_a_passo": list(passo_a_passo or []), "quando_nao_operar": list(quando_nao_operar or []),
            "erro_mais_comum": erro_mais_comum or None,
            "imagem_capa": None, "imagens_ilustracao": [], "anexos": [],
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_estrategias(df.reindex(columns=COLUNAS_ESTRATEGIAS))
        _invalidar_cache_estrategias()
        return nova["id"]


def editar_estrategia(id_estrategia: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_estrategias()
        if df is None or id_estrategia not in set(df["id"]):
            return False
        # `reindex` ANTES de mutar (2026-08-28) — sem isso, `.at[idx, chave]`
        # numa coluna que ainda não existe no parquet (schema antigo, antes
        # do upgrade do ebook) tem comportamento não garantido em pandas;
        # `.reindex` já cria a coluna cheia de NaN de forma segura, mesmo
        # princípio defensivo do bug real de Gerenciamento de Risco.
        df = df.reindex(columns=COLUNAS_ESTRATEGIAS)
        idx = df.index[df["id"] == id_estrategia][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_ESTRATEGIAS:
                if chave in COLUNAS_LISTA_ESTRATEGIA:
                    valor = _para_lista(valor) if not isinstance(valor, list) else valor
                    if df[chave].dtype != object:
                        df[chave] = df[chave].astype(object)
                df.at[idx, chave] = valor
        persistencia.salvar_estrategias(df)
        _invalidar_cache_estrategias()
        return True


def desativar_estrategia(id_estrategia: int) -> bool:
    return editar_estrategia(id_estrategia, ativo=False)


def listar_checklists_pretrade(somente_ativos: bool = True) -> pd.DataFrame:
    """Semeia a partir de `cfg.DIARIO_CHECKLIST_PRE_TRADE` na 1ª chamada
    (tabela ainda não existe em disco) — mesmo idioma de `listar_estrategias`."""
    df = persistencia.carregar_checklist_pretrade()
    if df is None:
        df = pd.DataFrame([{
            "id": 1, "slug": "padrao", "nome": "Checklist Padrão",
            "itens": list(cfg.DIARIO_CHECKLIST_PRE_TRADE),
            "padrao": True, "ativo": True, "criado_em": datetime.now(),
            "limite_trades_dia": cfg.DIARIO_LIMITE_TRADES_DIA,
            "limite_critico_trades_dia": cfg.DIARIO_TRADES_DIA_CRITICO,
            "limite_stops_dia": cfg.DIARIO_LIMITE_STOPS_DIA,
        }], columns=COLUNAS_CHECKLIST_PRETRADE)
        persistencia.salvar_checklist_pretrade(df)
    df = df.reindex(columns=COLUNAS_CHECKLIST_PRETRADE)
    if somente_ativos:
        df = df[df["ativo"].astype(bool)]
    return df.sort_values("nome").reset_index(drop=True)


def obter_checklist_pretrade(id_checklist=None) -> dict | None:
    """Sem `id_checklist`, retorna o checklist `padrao=True` (ou o primeiro
    ativo, se nenhum estiver marcado como padrão)."""
    df = listar_checklists_pretrade(somente_ativos=True)
    if df.empty:
        return None
    if id_checklist is not None:
        try:
            linhas = df[df["id"] == int(id_checklist)]
        except (TypeError, ValueError):
            return None
        return linhas.iloc[0].to_dict() if not linhas.empty else None
    padrao = df[df["padrao"].astype(bool)]
    return (padrao if not padrao.empty else df).iloc[0].to_dict()


def criar_checklist_pretrade(nome: str, itens: list[str] | None = None, padrao: bool = False,
                              limite_trades_dia: int | None = None,
                              limite_critico_trades_dia: int | None = None,
                              limite_stops_dia: int | None = None,
                              limite_trades_por_ativo: dict | None = None,
                              meta_prejuizo_dia: float | None = None,
                              meta_ganho_dia: float | None = None,
                              meta_prejuizo_semanal: float | None = None,
                              meta_ganho_semanal: float | None = None) -> int | None:
    """`limite_*` em branco cai pro default de `config_backtest.py` — só
    existe pra quem quiser um plano diferente do default do sistema.

    `limite_trades_por_ativo` ({ativo: limite}, 2026-08-06): teto PRÓPRIO
    por ativo, checado JUNTO com `limite_trades_dia` — não é mais uma
    substituição da soma (corrigido 2026-08-07, pedido do Jesué: são duas
    coisas independentes). `meta_prejuizo_dia`/`meta_ganho_dia`/
    `meta_prejuizo_semanal`/`meta_ganho_semanal` (R$, sempre positivos
    aqui — o sinal de prejuízo é aplicado na comparação, não no cadastro)
    ficam `None` por padrão (metas opcionais, sem essas o guarda-corpo se
    comporta como antes)."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_checklist_pretrade()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CHECKLIST_PRETRADE)
        eh_primeiro = df.empty
        if padrao or eh_primeiro:
            df["padrao"] = False
        limite_por_ativo_limpo = {k: int(v) for k, v in (limite_trades_por_ativo or {}).items() if v}
        _num_ou_none = lambda v: float(v) if v not in (None, "") else None
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome), "nome": nome.strip(),
            "itens": list(itens or []), "padrao": bool(padrao or eh_primeiro),
            "ativo": True, "criado_em": datetime.now(),
            "limite_trades_dia": limite_trades_dia if limite_trades_dia is not None else cfg.DIARIO_LIMITE_TRADES_DIA,
            "limite_critico_trades_dia": limite_critico_trades_dia if limite_critico_trades_dia is not None else cfg.DIARIO_TRADES_DIA_CRITICO,
            "limite_stops_dia": limite_stops_dia if limite_stops_dia is not None else cfg.DIARIO_LIMITE_STOPS_DIA,
            # `None` (não `{}`) quando vazio — um dict vazio em TODAS as
            # linhas faz o pyarrow falhar ao gravar Parquet ("Cannot write
            # struct type with no child field"), já que não há nenhuma
            # chave em lugar nenhum pra inferir o schema da coluna.
            "limite_trades_por_ativo": limite_por_ativo_limpo or None,
            "meta_prejuizo_dia": _num_ou_none(meta_prejuizo_dia),
            "meta_ganho_dia": _num_ou_none(meta_ganho_dia),
            "meta_prejuizo_semanal": _num_ou_none(meta_prejuizo_semanal),
            "meta_ganho_semanal": _num_ou_none(meta_ganho_semanal),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_checklist_pretrade(df.reindex(columns=COLUNAS_CHECKLIST_PRETRADE))
        return nova["id"]


def editar_checklist_pretrade(id_checklist: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_checklist_pretrade()
        if df is None or id_checklist not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_checklist][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_CHECKLIST_PRETRADE:
                df.at[idx, chave] = valor
        persistencia.salvar_checklist_pretrade(df)
        return True


def definir_checklist_pretrade_padrao(id_checklist: int) -> bool:
    """Zera `padrao` em todas as linhas, marca True só em `id_checklist` —
    só 1 checklist padrão por vez."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_checklist_pretrade()
        if df is None or id_checklist not in set(df["id"]):
            return False
        df["padrao"] = df["id"] == id_checklist
        persistencia.salvar_checklist_pretrade(df)
        return True


def desativar_checklist_pretrade(id_checklist: int) -> bool:
    return editar_checklist_pretrade(id_checklist, ativo=False)


def listar_gerenciamentos_risco(somente_ativos: bool = True, ativo_mercado: str | None = None) -> pd.DataFrame:
    """`ativo_mercado` ('WIN'/'WDO') filtra pra só as linhas daquele
    instrumento — usado pelo seletor no trade, que mostra primeiro as
    opções do ativo corrente."""
    df = persistencia.carregar_gerenciamento_risco()
    if df is None:
        df = pd.DataFrame(columns=COLUNAS_GERENCIAMENTO_RISCO)
        persistencia.salvar_gerenciamento_risco(df)
    df = df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO)
    if somente_ativos:
        df = df[df["ativo"].astype(bool)]
    if ativo_mercado is not None:
        df = df[df["ativo_mercado"] == ativo_mercado]
    return df.sort_values("nome").reset_index(drop=True)


def obter_gerenciamento_risco(id_gerenciamento) -> dict | None:
    """Aceita id (int/float/string numérica); `None` se `id_gerenciamento`
    for `None` ou não existir."""
    if id_gerenciamento is None or (isinstance(id_gerenciamento, float) and math.isnan(id_gerenciamento)):
        return None
    df = persistencia.carregar_gerenciamento_risco()
    if df is None or df.empty:
        return None
    df = df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO)
    try:
        linhas = df[df["id"] == int(id_gerenciamento)]
    except (TypeError, ValueError):
        return None
    return linhas.iloc[0].to_dict() if not linhas.empty else None


def obter_gerenciamento_risco_padrao(ativo_mercado: str | None) -> dict | None:
    """O gerenciamento `padrao=True` PARA AQUELE ATIVO (WIN e WDO têm cada
    um o seu próprio padrão — nunca um padrão global único, já que os
    parâmetros de pontuação/volatilidade diferem entre os dois). Cai pro
    primeiro ativo daquele instrumento se nenhum estiver marcado padrão;
    `None` se não houver nenhum gerenciamento cadastrado pra esse ativo."""
    if not ativo_mercado:
        return None
    df = listar_gerenciamentos_risco(somente_ativos=True, ativo_mercado=ativo_mercado)
    if df.empty:
        return None
    padrao = df[df["padrao"].astype(bool)]
    return (padrao if not padrao.empty else df).iloc[0].to_dict()


def criar_gerenciamento_risco(nome: str, ativo_mercado: str, alvo_pontos: float, stop_pontos: float,
                               breakeven_pontos: float | None = None, regra_saida: str = "",
                               regra_conduta: str = "", justificativa: str = "",
                               padrao: bool = False) -> int | None:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_gerenciamento_risco()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_GERENCIAMENTO_RISCO)
        # Reindex antes de qualquer acesso por coluna — parquets criados
        # antes de 2026-08-03 (pré "risco por ATIVO") não têm
        # `ativo_mercado`/`padrao` e quebravam aqui com KeyError → 500
        # (bug real "gerenciamento de risco não salva", achado 2026-08-05).
        df = df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO)
        eh_primeiro_do_ativo = df.empty or not (df["ativo_mercado"] == ativo_mercado).any()
        vira_padrao = bool(padrao or eh_primeiro_do_ativo)
        if vira_padrao and not df.empty:
            # Zera `padrao` só nas linhas do MESMO ativo_mercado — WIN e WDO
            # têm padrões independentes.
            df.loc[df["ativo_mercado"] == ativo_mercado, "padrao"] = False
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome), "nome": nome.strip(),
            "ativo_mercado": ativo_mercado,
            "alvo_pontos": float(alvo_pontos), "stop_pontos": float(stop_pontos),
            "breakeven_pontos": float(breakeven_pontos) if breakeven_pontos not in (None, "") else None,
            "regra_saida": regra_saida or "", "regra_conduta": regra_conduta or "",
            "justificativa": justificativa or "", "padrao": vira_padrao,
            "ativo": True, "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_gerenciamento_risco(df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO))
        return nova["id"]


def editar_gerenciamento_risco(id_gerenciamento: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_gerenciamento_risco()
        if df is None or id_gerenciamento not in set(df["id"]):
            return False
        df = df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO)
        idx = df.index[df["id"] == id_gerenciamento][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_GERENCIAMENTO_RISCO:
                df.at[idx, chave] = valor
        persistencia.salvar_gerenciamento_risco(df)
        return True


def definir_gerenciamento_risco_padrao(id_gerenciamento: int) -> bool:
    """Zera `padrao` nas outras linhas do MESMO `ativo_mercado` (não em
    todas — WIN e WDO têm padrões independentes), marca True só em
    `id_gerenciamento`."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_gerenciamento_risco()
        if df is None or id_gerenciamento not in set(df["id"]):
            return False
        df = df.reindex(columns=COLUNAS_GERENCIAMENTO_RISCO)
        ativo_mercado = df.loc[df["id"] == id_gerenciamento, "ativo_mercado"].iloc[0]
        df.loc[df["ativo_mercado"] == ativo_mercado, "padrao"] = False
        df.loc[df["id"] == id_gerenciamento, "padrao"] = True
        persistencia.salvar_gerenciamento_risco(df)
        return True


def desativar_gerenciamento_risco(id_gerenciamento: int) -> bool:
    return editar_gerenciamento_risco(id_gerenciamento, ativo=False)


def resolver_estrategia_unica(estrategia_tags: list[str] | None) -> dict | None:
    """Retorna a linha de `listar_estrategias()` cujo slug bate, SÓ quando
    exatamente 1 estratégia estiver selecionada — 0 ou 2+ não permitem
    resolver de forma inequívoca qual checklist/gerenciamento de risco
    mostrar (não adivinha)."""
    if not estrategia_tags or len(estrategia_tags) != 1:
        return None
    df = listar_estrategias(somente_ativas=False)
    linhas = df[df["slug"] == estrategia_tags[0]]
    return linhas.iloc[0].to_dict() if not linhas.empty else None


def avaliar_risco_seguido(alvo_pontos, stop_pontos, gerenciamento: dict | None,
                           tolerancia_pct: float = cfg.PLAYBOOK_TOLERANCIA_RISCO_PCT) -> bool | None:
    """`gerenciamento` já deve vir RESOLVIDO (ver `resolver_risco_da_
    estrategia`) — `None` se a estratégia não tiver gerenciamento vinculado
    (não fabrica dado). Senão, True se Alvo E Stop do trade estão dentro de
    `tolerancia_pct` do alvo_pontos/stop_pontos cadastrados no perfil."""
    if not gerenciamento:
        return None
    risco_alvo = gerenciamento.get("alvo_pontos")
    risco_stop = gerenciamento.get("stop_pontos")
    if risco_alvo in (None, 0) or risco_stop in (None, 0):
        return None
    if alvo_pontos is None or stop_pontos is None:
        return None
    try:
        alvo_pontos, stop_pontos = float(alvo_pontos), float(stop_pontos)
        risco_alvo, risco_stop = float(risco_alvo), float(risco_stop)
    except (TypeError, ValueError):
        return None
    dentro_alvo = abs(alvo_pontos - risco_alvo) / risco_alvo <= tolerancia_pct
    dentro_stop = abs(stop_pontos - risco_stop) / risco_stop <= tolerancia_pct
    return bool(dentro_alvo and dentro_stop)


def listar_tags_setup_erro(somente_ativas: bool = True) -> pd.DataFrame:
    df = persistencia.carregar_tags_setup_erro()
    if df is None:
        agora = datetime.now()
        df = pd.DataFrame([
            {"id": i + 1, "slug": slug, "nome": slug.replace("_", " ").title(),
             "tipo": "ambos", "ativo": True, "criado_em": agora}
            for i, slug in enumerate(TAGS_SETUP_ERRO_INICIAIS)
        ], columns=COLUNAS_TAGS_SETUP_ERRO)
        persistencia.salvar_tags_setup_erro(df)
    df = df.reindex(columns=COLUNAS_TAGS_SETUP_ERRO)
    if somente_ativas:
        df = df[df["ativo"].astype(bool)]
    return df.sort_values("nome").reset_index(drop=True)


def criar_tag_setup_erro(nome: str, tipo: str = "ambos") -> int | None:
    """Reaproveita a tag existente se o slug já foi cadastrado (pode ter
    sido criada ad-hoc na hora de um lançamento, antes deste cadastro
    central existir) — nunca duplica."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_tags_setup_erro()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_TAGS_SETUP_ERRO)
        slug = _slugificar(nome)
        existente = df[df["slug"] == slug] if not df.empty else df
        if not existente.empty:
            return int(existente.iloc[0]["id"])
        nova = {
            "id": _proximo_id(df), "slug": slug, "nome": nome.strip(),
            "tipo": tipo, "ativo": True, "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_tags_setup_erro(df.reindex(columns=COLUNAS_TAGS_SETUP_ERRO))
        return nova["id"]


def editar_tag_setup_erro(id_tag: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_tags_setup_erro()
        if df is None or id_tag not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_tag][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_TAGS_SETUP_ERRO:
                df.at[idx, chave] = valor
        persistencia.salvar_tags_setup_erro(df)
        return True


def desativar_tag_setup_erro(id_tag: int) -> bool:
    return editar_tag_setup_erro(id_tag, ativo=False)


COLUNAS_TAGS_EMOCIONAIS = ["id", "slug", "nome", "ativo", "criado_em"]


def listar_tags_emocionais(somente_ativas: bool = True) -> pd.DataFrame:
    """Cadastro de tags de "Print Emocional" (mapa emocional, feedback
    diário.txt 2026-07-11) — semeia de `TAGS_EMOCIONAIS_INICIAIS` na 1ª
    chamada, mesmo padrão de `listar_tags_setup_erro`."""
    df = persistencia.carregar_tags_emocionais()
    if df is None:
        agora = datetime.now()
        df = pd.DataFrame([
            {"id": i + 1, "slug": slug, "nome": slug.replace("_", " ").title(),
             "ativo": True, "criado_em": agora}
            for i, slug in enumerate(TAGS_EMOCIONAIS_INICIAIS)
        ], columns=COLUNAS_TAGS_EMOCIONAIS)
        persistencia.salvar_tags_emocionais(df)
    df = df.reindex(columns=COLUNAS_TAGS_EMOCIONAIS)
    if somente_ativas:
        df = df[df["ativo"].astype(bool)]
    return df.sort_values("nome").reset_index(drop=True)


def criar_tag_emocional(nome: str) -> int | None:
    """Reaproveita a tag existente se o slug já foi cadastrado — nunca
    duplica (mesmo padrão de `criar_tag_setup_erro`)."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_tags_emocionais()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_TAGS_EMOCIONAIS)
        slug = _slugificar(nome)
        existente = df[df["slug"] == slug] if not df.empty else df
        if not existente.empty:
            return int(existente.iloc[0]["id"])
        nova = {
            "id": _proximo_id(df), "slug": slug, "nome": nome.strip(),
            "ativo": True, "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_tags_emocionais(df.reindex(columns=COLUNAS_TAGS_EMOCIONAIS))
        return nova["id"]


def editar_tag_emocional(id_tag: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_tags_emocionais()
        if df is None or id_tag not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_tag][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_TAGS_EMOCIONAIS:
                df.at[idx, chave] = valor
        persistencia.salvar_tags_emocionais(df)
        return True


def desativar_tag_emocional(id_tag: int) -> bool:
    return editar_tag_emocional(id_tag, ativo=False)


# Sessão (Londres, NY, Tóquio etc) / Janela (recorte tático de horário —
# substitui `cfg.JANELAS_PREGAO`), 2026-08-04. Cadastro editável na aba
# Estratégias, mesmo idioma CRUD do resto desta seção — vale pra
# WIN/WDO/BIT também, não só pros ativos cTrader (XAUUSD/EURUSD). A
# detecção de qual Sessão/Janela um candle/trade cai é SEMPRE automática
# por timestamp (ver `features.calcular_temporal`) — nunca seleção manual
# do usuário; `ativos` aqui só filtra quais linhas do catálogo entram na
# comparação de horário pra um dado ativo. `ativos=[]` (lista vazia)
# significa "vale pra qualquer ativo".
COLUNAS_SESSOES = ["id", "slug", "nome", "hora_inicio", "hora_fim", "ativos", "ativo", "criado_em"]
COLUNAS_JANELAS = ["id", "slug", "nome", "hora_inicio", "hora_fim", "sessao_id", "ativos", "ativo", "criado_em"]

# Seed migrado de `cfg.JANELAS_PREGAO` na 1ª chamada de `listar_janelas` —
# preserva o `janela_pregao` de qualquer trade/candle já existente de
# WIN/WDO/BIT byte a byte, sem exigir recadastro manual. Sessão fica SEM
# seed (lista vazia) de propósito: o Jesué ainda não tem uma rotina de
# forex definida, cadastra Londres/NY/etc pela UI conforme for descobrindo
# o que funciona — não é a este código inventar isso por ele.
_JANELAS_SEED_ATIVOS = ["WIN", "WDO", "BIT"]


def _filtrar_por_ativo(df: pd.DataFrame, ativo: str | None) -> pd.DataFrame:
    """Uma linha vale pro `ativo` pedido se `ativos` está vazio (= todos) ou
    contém `ativo`. `ativo=None` não filtra nada (usado pela UI de cadastro,
    que lista tudo independente de ativo)."""
    if ativo is None or df.empty:
        return df
    # `len(linha) == 0` em vez de `not linha` — depois de um round-trip por
    # Parquet, a coluna de lista volta como numpy array, e `not array` com
    # mais de 1 elemento levanta ValueError (verdade ambígua).
    return df[df["ativos"].apply(lambda linha: len(linha) == 0 or ativo in linha)]


def listar_sessoes(somente_ativas: bool = True, ativo: str | None = None) -> pd.DataFrame:
    df = persistencia.carregar_sessoes()
    if df is None:
        df = pd.DataFrame(columns=COLUNAS_SESSOES)
        persistencia.salvar_sessoes(df)
    df = df.reindex(columns=COLUNAS_SESSOES)
    if somente_ativas:
        df = df[df["ativo"].astype(bool)]
    return _filtrar_por_ativo(df, ativo).sort_values("hora_inicio").reset_index(drop=True)


def criar_sessao(nome: str, hora_inicio: str, hora_fim: str, ativos: list[str] | None = None) -> int | None:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_sessoes()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_SESSOES)
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome), "nome": nome.strip(),
            "hora_inicio": hora_inicio, "hora_fim": hora_fim, "ativos": list(ativos or []),
            "ativo": True, "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_sessoes(df.reindex(columns=COLUNAS_SESSOES))
        return nova["id"]


def editar_sessao(id_sessao: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_sessoes()
        if df is None or id_sessao not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_sessao][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_SESSOES:
                df.at[idx, chave] = valor
        persistencia.salvar_sessoes(df)
        return True


def desativar_sessao(id_sessao: int) -> bool:
    return editar_sessao(id_sessao, ativo=False)


def listar_janelas(somente_ativas: bool = True, ativo: str | None = None) -> pd.DataFrame:
    """Semeia as 5 janelas de `cfg.JANELAS_PREGAO` na 1ª chamada (tabela
    ainda não existe em disco), escopadas a WIN/WDO/BIT — mesmo padrão de
    `listar_estrategias`.

    O rótulo (`nome`) sempre passa por `cfg.NOMES_JANELA_DISPLAY` DEPOIS de
    carregar — não só no momento do seed (2026-08-19, des-vinculação de
    nomenclatura de curso: "prime" → "Pós-Abertura"). Necessário porque o
    `nome` já foi gravado em disco por chamadas anteriores desta função
    (antes desse override existir); aplicar na leitura, não só na escrita,
    corrige o rótulo exibido sem precisar migrar o parquet já salvo."""
    df = persistencia.carregar_janelas()
    if df is None:
        agora = datetime.now()
        df = pd.DataFrame([
            {"id": i + 1, "slug": slug, "nome": slug.replace("_", " ").title(),
             "hora_inicio": inicio, "hora_fim": fim, "sessao_id": None,
             "ativos": list(_JANELAS_SEED_ATIVOS), "ativo": True, "criado_em": agora}
            for i, (slug, (inicio, fim)) in enumerate(cfg.JANELAS_PREGAO.items())
        ], columns=COLUNAS_JANELAS)
        persistencia.salvar_janelas(df)
    df = df.reindex(columns=COLUNAS_JANELAS)
    if not df.empty:
        df["nome"] = df["slug"].map(cfg.NOMES_JANELA_DISPLAY).fillna(df["nome"])
    if somente_ativas:
        df = df[df["ativo"].astype(bool)]
    return _filtrar_por_ativo(df, ativo).sort_values("hora_inicio").reset_index(drop=True)


def criar_janela(nome: str, hora_inicio: str, hora_fim: str, sessao_id: int | None = None,
                  ativos: list[str] | None = None) -> int | None:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_janelas()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_JANELAS)
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome), "nome": nome.strip(),
            "hora_inicio": hora_inicio, "hora_fim": hora_fim, "sessao_id": sessao_id,
            "ativos": list(ativos or []), "ativo": True, "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_janelas(df.reindex(columns=COLUNAS_JANELAS))
        return nova["id"]


def editar_janela(id_janela: int, **campos) -> bool:
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_janelas()
        if df is None or id_janela not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_janela][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_JANELAS:
                df.at[idx, chave] = valor
        persistencia.salvar_janelas(df)
        return True


def desativar_janela(id_janela: int) -> bool:
    return editar_janela(id_janela, ativo=False)


def _excluir_registro(carregar_fn, salvar_fn, colunas: list, id_registro: int) -> bool:
    """Hard-delete genérico (2026-08-06, pedido do Jesué: nos cadastros que
    só tinham "Desativar", o novo botão "Excluir" apaga de vez — sem
    checagem de uso prévio, decisão explícita dele, não "só se nunca foi
    usado"). Estratégias fica DE FORA — continua só Editar/Desativar, não
    foi pedido trocar essa (é referenciada por muito mais trades que os
    outros 6 cadastros)."""
    with persistencia.lock_estrategias() as adquirida:
        if not adquirida:
            return False
        df = carregar_fn()
        if df is None or id_registro not in set(df["id"]):
            return False
        df = df[df["id"] != id_registro]
        salvar_fn(df.reindex(columns=colunas))
        return True


def excluir_gerenciamento_risco(id_gerenciamento: int) -> bool:
    return _excluir_registro(persistencia.carregar_gerenciamento_risco, persistencia.salvar_gerenciamento_risco,
                              COLUNAS_GERENCIAMENTO_RISCO, id_gerenciamento)


def excluir_checklist_pretrade(id_checklist: int) -> bool:
    return _excluir_registro(persistencia.carregar_checklist_pretrade, persistencia.salvar_checklist_pretrade,
                              COLUNAS_CHECKLIST_PRETRADE, id_checklist)


def excluir_tag_setup_erro(id_tag: int) -> bool:
    return _excluir_registro(persistencia.carregar_tags_setup_erro, persistencia.salvar_tags_setup_erro,
                              COLUNAS_TAGS_SETUP_ERRO, id_tag)


def excluir_tag_emocional(id_tag: int) -> bool:
    return _excluir_registro(persistencia.carregar_tags_emocionais, persistencia.salvar_tags_emocionais,
                              COLUNAS_TAGS_EMOCIONAIS, id_tag)


def excluir_sessao(id_sessao: int) -> bool:
    return _excluir_registro(persistencia.carregar_sessoes, persistencia.salvar_sessoes,
                              COLUNAS_SESSOES, id_sessao)


def excluir_janela(id_janela: int) -> bool:
    return _excluir_registro(persistencia.carregar_janelas, persistencia.salvar_janelas,
                              COLUNAS_JANELAS, id_janela)


# -----------------------------------------------------------------------------
# CHECK-IN DIÁRIO / RODA DA VIDA / ESCALA HAWKINS (aba "Bem-Estar", feedback
# diário.txt 2026-07-11) — primeiro caso do projeto de tabela chaveada por
# DATA (não `id_trade`/slug). Check-in é upsert (1 linha por dia, editável
# se o usuário reabrir no mesmo dia); Roda da Vida é append-only (cada
# registro é um retrato no tempo, a Roda "atual" é sempre o mais recente).
# Hawkins não persiste valor calculado — sempre recomputado a partir do
# check-in + trades do dia (mesmo espírito de `avaliar_aderencia_tracados`: nunca
# guardar um número derivado que pode ficar desatualizado).
# -----------------------------------------------------------------------------

COLUNAS_CHECKIN_DIARIO = [
    "data", "sono_qualidade", "sono_hora_dormir", "sono_hora_acordar",
    "sono_duracao_horas", "cafe_qualidade",
    # Água/Exercício Físico/Alimentação (2026-08-03, pedido do Jesué) —
    # mesma escala 1-5 de sono/café, só com ícone próprio na UI em vez de
    # estrela (ver `_icone_rating` em diario_app_classico.py).
    "agua_qualidade", "exercicio_qualidade", "alimentacao_qualidade",
    "autocuidado_minutos",
    "meditacao_minutos", "gratidao_1", "gratidao_2", "gratidao_3",
    "gratidao_4", "gratidao_5", "observacoes",
]


def obter_checkin_dia(data) -> dict | None:
    """`data` aceita `date` ou string ISO. `None` se não houver check-in
    salvo pra esse dia."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    df = persistencia.carregar_checkin_diario()
    if df is None or df.empty:
        return None
    linhas = df[df["data"] == data]
    return linhas.iloc[0].to_dict() if not linhas.empty else None


COLUNAS_CHECKLIST_PRETRADE_DIA = ["data", "id_checklist", "marcados", "total", "criado_em"]


def obter_checklist_pretrade_dia(data) -> dict | None:
    """O 'foi feito hoje?' do guarda-corpo — ritual diário, igual ao
    check-in emocional (não é por-trade). `None` se ainda não preenchido
    nesse dia."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    df = persistencia.carregar_checklist_pretrade_dia()
    if df is None or df.empty:
        return None
    linhas = df[df["data"] == data]
    return linhas.iloc[0].to_dict() if not linhas.empty else None


def salvar_checklist_pretrade_dia(data, id_checklist: int, marcados: list[int], total: int) -> bool:
    """Upsert por data — mesmo idioma de `salvar_checkin_dia`, nunca duplica
    linha do mesmo dia."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    with persistencia.lock_checklist_pretrade_dia() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_checklist_pretrade_dia()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CHECKLIST_PRETRADE_DIA)
        df = df[df["data"] != data]
        nova = {
            "data": data, "id_checklist": int(id_checklist),
            "marcados": list(marcados or []), "total": int(total),
            "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_checklist_pretrade_dia(df.reindex(columns=COLUNAS_CHECKLIST_PRETRADE_DIA))
        return True


COLUNAS_CONQUISTAS_DIA = ["data", "tipo", "valor_referencia", "criado_em"]


def registrar_conquista_dia(data, tipo: str, valor_referencia: float | None = None) -> bool:
    """Log append-only de conquistas do plano (2026-08-06, pedido do Jesué:
    "contabilizar as conquistas de meta batida") — HOJE só alimenta
    `status_do_dia` (meta de ganho do dia batida); base pra gamificação
    FUTURA (score/ranking) que ele quer construir depois — não constrói a
    gamificação agora, só deixa a conquista registrada pra não precisar de
    migração retroativa quando ela vier. Idempotente por (data, tipo):
    `status_do_dia` é chamado repetidamente (poll a cada 6s do guarda-
    corpo) e não deve duplicar a mesma conquista do mesmo dia."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    with persistencia.lock_conquistas_dia() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_conquistas_dia()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CONQUISTAS_DIA)
        if not df.empty and ((df["data"] == data) & (df["tipo"] == tipo)).any():
            return True
        nova = {
            "data": data, "tipo": tipo,
            "valor_referencia": float(valor_referencia) if valor_referencia is not None else None,
            "criado_em": datetime.now(),
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_conquistas_dia(df.reindex(columns=COLUNAS_CONQUISTAS_DIA))
        return True


def listar_conquistas_dia(data=None) -> pd.DataFrame:
    df = persistencia.carregar_conquistas_dia()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_CONQUISTAS_DIA)
    df = df.reindex(columns=COLUNAS_CONQUISTAS_DIA)
    if data is not None:
        if isinstance(data, str):
            data = date.fromisoformat(data)
        df = df[df["data"] == data]
    return df.sort_values("criado_em").reset_index(drop=True)


def _calcular_duracao_sono(hora_dormir, hora_acordar) -> float | None:
    """Duração do sono em horas a partir de texto 'HH:MM' — assume que
    cruza a meia-noite se a hora de acordar for numericamente menor (ex.:
    dormiu 23:00, acordou 07:00 -> 8h)."""
    if not hora_dormir or not hora_acordar:
        return None
    try:
        h1, m1 = (int(x) for x in str(hora_dormir).strip().split(':'))
        h2, m2 = (int(x) for x in str(hora_acordar).strip().split(':'))
    except (ValueError, AttributeError):
        return None
    diferenca = (h2 * 60 + m2) - (h1 * 60 + m1)
    if diferenca <= 0:
        diferenca += 24 * 60
    return round(diferenca / 60, 1)


def salvar_checkin_dia(data, campos: dict) -> bool:
    """Upsert por data — atualiza o check-in existente daquele dia (se
    houver) e grava o resultado, nunca duplica linha.

    BUG REAL corrigido em 2026-08-03: a versão anterior fazia um REPLACE
    cego — começava de um dict todo `None` e só sobrepunha as chaves
    presentes em `campos`, então qualquer campo que a chamada não
    mencionasse (ex.: `gratidao_1..5`, que o callback do formulário nem
    inclui) era APAGADO, mesmo já tendo um valor salvo. Um teste feito
    direto contra o parquet de produção (só com `observacoes='teste'` no
    `campos`) apagou o check-in real de 2026-08-02/03 do Jesué (sono, café,
    água, exercício, alimentação, gratidão — tudo virou `None`, sem
    backup). Agora funde com a linha existente: só os campos PRESENTES em
    `campos` (mesmo que `None`, se explicitamente passado) sobrescrevem;
    qualquer campo ausente do dict mantém o valor já salvo."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    with persistencia.lock_checkin_diario() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_checkin_diario()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CHECKIN_DIARIO)
        linha_existente = df[df["data"] == data]
        nova = (linha_existente.iloc[0].to_dict() if not linha_existente.empty
                else {coluna: None for coluna in COLUNAS_CHECKIN_DIARIO})
        df = df[df["data"] != data]
        nova["data"] = data
        nova.update({k: v for k, v in campos.items() if k in COLUNAS_CHECKIN_DIARIO})
        nova["sono_duracao_horas"] = _calcular_duracao_sono(nova.get("sono_hora_dormir"), nova.get("sono_hora_acordar"))
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_checkin_diario(df.reindex(columns=COLUNAS_CHECKIN_DIARIO))
        return True


def listar_checkins(data_ini=None, data_fim=None) -> pd.DataFrame:
    df = persistencia.carregar_checkin_diario()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_CHECKIN_DIARIO)
    df = df.reindex(columns=COLUNAS_CHECKIN_DIARIO)
    if data_ini is not None:
        if isinstance(data_ini, str):
            data_ini = date.fromisoformat(data_ini)
        df = df[df["data"] >= data_ini]
    if data_fim is not None:
        if isinstance(data_fim, str):
            data_fim = date.fromisoformat(data_fim)
        df = df[df["data"] <= data_fim]
    return df.sort_values("data", ascending=False).reset_index(drop=True)


def calcular_medias_emocionais_dia(data) -> dict | None:
    """Média das notas emocionais (Confiança/Humor/Energia/Presença/
    Equilíbrio/Disciplina — "Atenção" saiu da UI em 2026-08-03, mantida
    aqui só pra trades antigos que ainda têm o campo preenchido continuarem
    contribuindo) dos trades do dia — entrada auxiliar de
    `calcular_nivel_hawkins`. `None` se não houver trade nenhum trade
    naquele dia com nota emocional preenchida."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    df = listar_trades(data_ini=data, data_fim=data)
    if df is None or df.empty:
        return None
    medias = {}
    for campo in ("emo_confianca", "emo_humor", "emo_energia", "emo_atencao", "emo_presenca",
                  "emo_equilibrio", "emo_disciplina"):
        if campo in df.columns:
            serie = pd.to_numeric(df[campo], errors="coerce").dropna()
            if not serie.empty:
                medias[campo] = float(serie.mean())
    return medias or None


# Lista fixa por enquanto (sem CRUD) — modelo clássico do Wheel of Life,
# pesquisado (SistemizeCoach). Roda da Vida é append-only: ver
# `criar_registro_roda_vida`.
AREAS_RODA_VIDA = [
    "saude", "carreira", "financas", "familia",
    "relacionamentos", "lazer", "desenvolvimento_pessoal", "espiritualidade",
]
NOMES_AREAS_RODA_VIDA = {
    "saude": "Saúde", "carreira": "Carreira", "financas": "Finanças",
    "familia": "Família", "relacionamentos": "Relacionamentos",
    "lazer": "Lazer", "desenvolvimento_pessoal": "Desenvolvimento Pessoal",
    "espiritualidade": "Espiritualidade",
}
COLUNAS_RODA_VIDA = ["id", "data", *AREAS_RODA_VIDA, "observacoes"]


def criar_registro_roda_vida(data, campos: dict) -> int | None:
    """Append-only — cada chamada cria um NOVO retrato no tempo, nunca
    sobrescreve um registro anterior (ao contrário do check-in)."""
    if isinstance(data, str):
        data = date.fromisoformat(data)
    with persistencia.lock_checkin_diario() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_roda_vida()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_RODA_VIDA)
        nova = {"id": _proximo_id(df), "data": data, "observacoes": campos.get("observacoes", "")}
        for area in AREAS_RODA_VIDA:
            nova[area] = campos.get(area)
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_roda_vida(df.reindex(columns=COLUNAS_RODA_VIDA))
        return nova["id"]


def listar_registros_roda_vida() -> pd.DataFrame:
    df = persistencia.carregar_roda_vida()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_RODA_VIDA)
    df = df.reindex(columns=COLUNAS_RODA_VIDA)
    return df.sort_values("data", ascending=False).reset_index(drop=True)


def obter_ultimo_registro_roda_vida() -> dict | None:
    df = listar_registros_roda_vida()
    return df.iloc[0].to_dict() if not df.empty else None


# 17 níveis da Escala Hawkins (PDFs em `diario/`, escala logarítmica de
# consciência, 20-1000), cor do gradiente vermelho/laranja/amarelo -> verde
# -> azul -> violeta. Limiar crítico de Coragem (200): abaixo disso a
# pessoa "perde poder", segundo a teoria original.
NIVEIS_HAWKINS = [
    (20, "Vergonha", "#4a0000"),
    (30, "Culpa", "#6b0000"),
    (50, "Apatia", "#8b0000"),
    (75, "Tristeza", "#b22222"),
    (100, "Medo", "#d2691e"),
    (125, "Desejo", "#e08214"),
    (150, "Raiva", "#f4a300"),
    (175, "Orgulho", "#f7d117"),
    (200, "Coragem", "#a3d900"),
    (250, "Neutralidade", "#6fcf3f"),
    (310, "Boa Vontade", "#3fbf6f"),
    (350, "Aceitação", "#2f9e8f"),
    (400, "Razão", "#2f7ea3"),
    (500, "Amor", "#2f5fbf"),
    (540, "Alegria", "#4040bf"),
    (600, "Paz", "#6a3fbf"),
    (700, "Iluminação", "#8f3fd9"),
]
LIMIAR_HAWKINS_CORAGEM = 200


def posicao_normalizada_hawkins(valor: float) -> float:
    """Posição 0-1 de `valor` na MESMA escala logarítmica usada por
    `calcular_nivel_hawkins` (`valor = 20 * 50 ** composto`, invertida aqui:
    `composto = log(valor/20, 50)`). Existe pra garantir que o marcador do
    nível atual e os 17 rótulos fixos de `NIVEIS_HAWKINS` fiquem plotados na
    mesma escala no funil visual (ver
    diario_app_classico.py::_funil_hawkins/diario_app_98.py::_funil_hawkins_98,
    2026-07-15 — substitui o velocímetro/gauge circular anterior)."""
    return math.log(max(valor, 20) / 20) / math.log(50)


def calcular_nivel_hawkins(checkin: dict | None, medias_emocionais_dia: dict | None = None) -> dict | None:
    """
    Proxy NÃO-OFICIAL, "primeiro palpite" — não existe fórmula publicada
    pra combinar autoavaliação numérica num nível de Hawkins; é uma
    adaptação própria, a recalibrar com uso real (mesmo espírito dos
    outros scores do Diário: nunca apresentar como certeza/calibrado).

    Composição: média simples dos campos 1-5 disponíveis (sono_qualidade,
    cafe_qualidade, agua_qualidade, exercicio_qualidade,
    alimentacao_qualidade do check-in, mais confianca/humor/energia/
    presenca/equilibrio/disciplina médios dos trades do dia quando
    existirem), normalizada pra 0-1; autocuidado/meditação entram só como
    pequeno bônus aditivo (não como nota de peso igual às demais).
    Mapeamento contínuo pra escala log de Hawkins via `valor = 20 * 50 **
    composto` (composto=0 -> 20, composto=1 -> 1000); nome do nível = mais
    próximo em `NIVEIS_HAWKINS`. Retorna `None` se não houver check-in do
    dia — sem dado, sem gauge, nunca um valor inventado.
    """
    if not checkin:
        return None
    notas = []
    for campo in ("sono_qualidade", "cafe_qualidade", "agua_qualidade",
                  "exercicio_qualidade", "alimentacao_qualidade"):
        v = checkin.get(campo)
        if v is not None and not (isinstance(v, float) and pd.isna(v)):
            notas.append(float(v))
    if medias_emocionais_dia:
        for v in medias_emocionais_dia.values():
            if v is not None and not (isinstance(v, float) and pd.isna(v)):
                notas.append(float(v))
    if not notas:
        return None
    composto = (sum(notas) / len(notas) - 1) / 4  # normaliza escala 1-5 -> 0-1
    composto = min(max(composto, 0.0), 1.0)

    bonus = 0.0
    autocuidado = checkin.get("autocuidado_minutos")
    if autocuidado is not None and not (isinstance(autocuidado, float) and pd.isna(autocuidado)):
        bonus += min(float(autocuidado) / 60.0, 1.0) * 0.05
    meditacao = checkin.get("meditacao_minutos")
    if meditacao is not None and not (isinstance(meditacao, float) and pd.isna(meditacao)):
        bonus += min(float(meditacao) / 30.0, 1.0) * 0.05
    composto = min(composto + bonus, 1.0)

    valor = 20 * (50 ** composto)
    nivel_nome, cor = min(NIVEIS_HAWKINS, key=lambda item: abs(item[0] - valor))[1:]
    return {"valor": round(valor, 1), "nivel_nome": nivel_nome, "cor": cor, "normalizado": composto}


FONTE_MANUAL = "manual"
FONTE_IMPORTADO = "importado_xlsm"
# Extrato "Histórico" da plataforma cTrader/Spotware (2026-08-05) — ver
# `ctrader_importar_extrato.py`. Distinto de `FONTE_IMPORTADO` (que é a
# migração única e congelada do `diario.xlsm`).
FONTE_IMPORTADO_CTRADER = "importado_ctrader"
# Export "Operações" do ProfitPro (2026-08-05) — ver `profit_importar_extrato.py`.
# Preparado defensivamente a pedido do Jesué ("caso seja necessário"): o
# WIN/WDO já é sincronizado ao vivo via MT5 hoje, então este caminho serve
# pra backfill/reconciliação manual, não é o fluxo do dia a dia.
FONTE_IMPORTADO_PROFIT = "importado_profit"
# Sync ao vivo cTrader (Fase 3, 2026-08-11) — via Open API
# (`ctrader_openapi_loader.escutar_execucoes`), distinto de
# `FONTE_IMPORTADO_CTRADER` (extrato importado manualmente em lote).
FONTE_SYNC_CTRADER = "sync_ctrader"

# Idem, pro sync ao vivo via ATI do NinjaTrader (treino Apex, 2026-08-12).
FONTE_SYNC_NINJATRADER = "sync_ninjatrader"

# Ordem canônica de colunas de `diario_trades.parquet` — mantém o schema
# estável entre migração e lançamento manual.
COLUNAS_DIARIO = [
    "id_trade", "data_op", "datetime_entrada", "datetime_saida",
    "ativo", "contrato", "tempo_grafico", "janela_pregao",
    "estrategia_tags", "estrategia_raw",
    "sala_analise", "sala_analise_raw",
    "tipo_operacao", "alvo_pontos", "stop_pontos", "lote",
    "preco_entrada", "preco_saida", "tipo_saida", "is_simulated",
    "resultado_pontos", "saldo_operacao_reais",
    # USD nativo (2026-08-05, ativos cTrader) — `saldo_operacao_reais`
    # continua SEMPRE preenchido (convertido via `converter_usd_para_reais`,
    # proxy WDO) pra estatísticas consolidadas não precisarem saber de
    # moeda; esta coluna só preserva o valor original em dólar. None pra
    # todo trade BRL (WIN/WDO/BIT).
    "saldo_operacao_usd",
    # Auto-cadastro de ativo (2026-08-15) — congelado no momento da escrita
    # (nunca recomputado sozinho depois, ver contas_ativos.ativo_pendente_
    # revisao/garantir_ativo_conhecido). True quando o ativo do trade era
    # desconhecido/pendente de revisão no catálogo — usado pra excluir
    # este trade das somas financeiras (calcular_estatisticas etc) até o
    # Jesué aprovar o ativo e um recálculo explícito zerar a flag.
    "ativo_pendente_revisao",
    "resumo_operacional", "obs",
    "imagem_arquivo",
    "nivel_sr_referencia", "nivel_sr_tipo", "nivel_sr_forte",
    "snapshot_mercado_json",
    "imagens_adicionais",
    "tags_setup_erro",
    # Fundação do módulo emocional/comportamental (feedback diário.txt,
    # 2026-07-11) — autoavaliação 1-5 estrelas, tags de "print emocional"
    # (mesmo padrão de vocabulário aberto de tags_setup_erro) e Sentimento
    # de Mercado (0-100, mesmas faixas do Fear & Greed Index).
    "emo_confianca", "emo_humor", "emo_energia", "emo_atencao", "emo_presenca",
    # "Equilíbrio"/"Disciplina" (2026-08-03) — "Atenção" saiu da UI mas
    # continua no schema (trades antigos ainda a têm preenchida).
    "emo_equilibrio", "emo_disciplina",
    "tags_emocionais", "sentimento_mercado",
    "conta", "data_replay",
    # BUG REAL corrigido 2026-08-23 (Jesué: filtro de Carteira "Tradeify"
    # no calendário do Dashboard mostrava trades de 13/08, dias antes de
    # ele sequer ter aberto a conta Tradeify) — `Carteira.ativos` é só uma
    # lista de nomes de ativo; quando 2 Contas da MESMA corretora operam o
    # MESMO instrumento (aqui: Sim101/treino Apex e Tradeify, ambas "MNQ
    # 09-26"), filtrar só por ativo devolve os trades das DUAS contas
    # misturados — não tem como saber de qual Conta um trade específico
    # veio, já que a coluna `conta` acima significa "real vs simulado",
    # sem relação nenhuma com qual conexão gerou o trade. `id_conta_origem`
    # resolve isso: o `id` da Conta (catálogo `contas_ativos.py`) no
    # momento em que o trade foi finalizado, quando conhecível
    # (`contas_ativos.id_conta_por_login`, a partir do `conta` — login —
    # gravado no rascunho em `posicoes_abertas.parquet`). `None`/NaN pra
    # todo trade anterior a este fix ou de corretora sem ambiguidade
    # (MT5/cTrader continuam single-connection-por-vez hoje) — nesses
    # casos o filtro de Carteira continua só por ativo, comportamento
    # idêntico a antes.
    "id_conta_origem",
    "fonte_registro", "criado_em",
    # PLAYBOOK — snapshot de aderência no momento do save (2026-08-02).
    # Congelado, nunca uma referência viva ao cadastro (reordenar/editar um
    # checklist depois não reescreve a história de um trade já lançado).
    # checklist_pretrade_* vem do registro DIÁRIO (ritual único, antes de
    # operar) — não é escolhido por trade. checklist_estrategia_* só é
    # populado quando exatamente 1 estratégia foi selecionada no trade.
    "checklist_estrategia_slug", "checklist_estrategia_marcados", "checklist_estrategia_total",
    "checklist_pretrade_marcados_dia", "checklist_pretrade_total_dia",
    "risco_gerenciamento_seguido", "coaching_checkin_feito",
    # Item D do pacote de vitórias rápidas vs. KTrader (2026-08-21) —
    # fallback manual do Pós-Breakeven (`replay_tick.avaliar_pos_breakeven`)
    # pros casos sem tick disponível pro cálculo automático (ativo fora de
    # ATIVOS_COM_TICK_PERSISTENCIA, dia sem backfill, etc). Valores:
    # 'BE_SL'/'BE_TP'/None — só editável quando tipo_saida=='breakeven'.
    "resultado_pos_be",
]

# Tabela separada da principal (não colunas extras em COLUNAS_DIARIO) —
# mantém o log de trades append-only/imutável; reconciliação é recomputável
# a qualquer momento via `reconciliar_com_mt5`, não é histórico do trade.
COLUNAS_RECONCILIACAO = [
    "id_trade", "mt5_position_id", "mt5_ticket_entrada", "mt5_ticket_saida",
    "mt5_divergencia_reais", "confianca", "mt5_match_status",
    "ativo", "data", "saldo_estimado",
    # Campos completos (2026-07-21) só preenchidos pra `sem_correspondencia_
    # diario` — pré-carregam o pop-up de edição de pendência no Histórico
    # (ver `materializar_pendencia_como_rascunho`) com o que o MT5 já
    # capturou, sem o usuário precisar redigitar nada.
    "contrato", "tipo_operacao", "volume",
    "preco_entrada", "preco_saida", "datetime_entrada", "datetime_saida",
]

# Idem — recomputável via `avaliar_aderencia_tracados`, não é histórico do trade.
COLUNAS_ADERENCIA_TRACADOS = [
    "id_trade", "data_op", "ativo", "nivel_sr_referencia", "nivel_sr_tipo_informado",
    "lado_geometrico", "tracado_preco", "tracado_id", "diferenca_atr",
    "forte", "toques", "prob_bounce", "postura", "magnitude_esperada",
    "combustivel_score", "aproximacao_score", "rejeicao_score", "classificacao",
]


def _proximo_id_trade(df: pd.DataFrame | None) -> int:
    if df is None or df.empty:
        return 1
    return int(df["id_trade"].max()) + 1


def _corretora_provavel(trade: dict) -> str:
    """Heurística (não fato) usada só pelo gancho universal de auto-
    cadastro de ativo em `novo_trade` — a maioria dos caminhos que
    escrevem `ativo` diretamente (sync MT5/cTrader) já sabem a corretora
    de verdade e chamam `garantir_ativo_conhecido` antes de chegar aqui;
    esta função só cobre o resto (trade manual — nunca tem ativo
    desconhecido, o dropdown já é fechado — e import de extrato, que
    pode). Corretora errada aqui só afeta o campo cosmético `corretora`
    de um ativo `pendente_revisao`, corrigível na aprovação."""
    fonte = trade.get("fonte_registro")
    if fonte in (FONTE_SYNC_CTRADER, FONTE_IMPORTADO_CTRADER):
        return "cTrader"
    if fonte == FONTE_SYNC_NINJATRADER:
        return "NinjaTrader"
    return "MT5"


def novo_trade(**campos) -> dict:
    """
    Monta um dict com todas as colunas do schema (default None/valor neutro
    onde o chamador não informar), pronto pra virar uma linha de
    `diario_trades.parquet`. Não grava nada em disco — ver `registrar_trade`.
    """
    # Base com None em toda coluna do schema, sobrescrita pelos defaults REAIS
    # (não dá pra usar dict.setdefault depois — a linha de baixo já teria
    # deixado a chave "presente" com valor None, e setdefault só age quando a
    # chave está AUSENTE, nunca aplicaria nada) e por fim pelo que o
    # chamador passou de verdade em `campos`.
    trade = {coluna: None for coluna in COLUNAS_DIARIO}
    trade.update({
        "tempo_grafico": "5 min.",
        "lote": 1,
        "is_simulated": False,
        "estrategia_tags": [],
        "tags_setup_erro": [],
        "fonte_registro": FONTE_MANUAL,
        "criado_em": datetime.now(),
    })
    trade.update(campos)
    # Bug real 2026-08-13: um trade MANUAL de "MNQ 09-26" (Novo Trade,
    # `fonte_registro='manual'`) ficou com `is_simulated=False` — a
    # exclusividade NinjaTrader→simulado só existia no caminho de sync
    # (`finalizar_posicao`), não aqui. Como não existe caminho de trade
    # NENHUM que não passe por aqui (manual, import futuro), força depois
    # do `campos.update` pra nenhum escapar.
    #
    # Gerenciamento de Contas e Carteiras (2026-08-14) — generaliza o
    # hardcode antigo (`ativo in cfg.ATIVOS_NINJATRADER`) pra qualquer
    # corretora que algum dia tenha conta simulador/demo, não só
    # NinjaTrader: resolve via Carteira→Conta→`tipo_conta`
    # (`contas_ativos.tipo_conta_por_ativo`). Um trade MANUAL só tem
    # `ativo`, nunca `conta` explícita — se a resolução for ambígua
    # (nenhuma Carteira cadastrada ainda pra esse ativo, ou carteiras
    # conflitantes), cai no comportamento antigo pra não regredir.
    tipo_conta_resolvido = contas_ativos.tipo_conta_por_ativo(trade.get("ativo"))
    if tipo_conta_resolvido == contas_ativos.TIPO_CONTA_SIMULADOR:
        trade["is_simulated"] = True
    elif tipo_conta_resolvido is None and trade.get("ativo") in cfg.ATIVOS_NINJATRADER:
        trade["is_simulated"] = True
    # `dcc.Input(type='date')` devolve string ISO ('YYYY-MM-DD'), mas as
    # linhas migradas do xlsm têm `datetime.date` de verdade nessa coluna —
    # concatenar os dois tipos misturados quebra a inferência de schema do
    # pyarrow no `to_parquet` (arrow tenta serializar a coluna toda como
    # date32/int32 e trava na primeira string). Normaliza aqui, na origem.
    for campo_data in ("data_op", "data_replay"):
        valor = trade.get(campo_data)
        if isinstance(valor, str):
            trade[campo_data] = date.fromisoformat(valor)
    # Auto-cadastro de ativo (2026-08-15) — rede de segurança universal:
    # cobre importação de extrato (não passa por rascunho de posição,
    # onde o gancho já roda antes) e qualquer outro caminho que chegue
    # até aqui sem ter passado por sincronizar_posicoes_abertas/ctrader.
    if trade.get("ativo") and trade.get("ativo_pendente_revisao") is None:
        contas_ativos.garantir_ativo_conhecido(trade["ativo"], _corretora_provavel(trade))
        trade["ativo_pendente_revisao"] = contas_ativos.ativo_pendente_revisao(trade["ativo"])
    return trade


def registrar_trade(
    campos: dict, imagem_bytes: bytes | None = None,
    snapshot_mercado: dict | None = None,
) -> int | None:
    """
    Atribui `id_trade` sequencial e grava um trade novo no diário. Retorna o
    `id_trade` atribuído, ou None se a trava estava ocupada (chamador —
    tipicamente um callback de botão "Salvar" na UI — deve mostrar um erro/
    retry visível, ao contrário do update de candle que pula em silêncio).

    Se `imagem_bytes` for fornecido, salva a imagem e preenche
    `imagem_arquivo` ANTES de gravar a linha — tudo dentro da mesma trava,
    pra nunca deixar um trade órfão sem imagem (ou vice-versa) se algo falhar
    no meio do caminho.

    `snapshot_mercado`, se fornecido, é um dict JSON-serializável (montado
    por `metricas.montar_snapshot_diario()` a partir do estado do motor de
    quant no momento do save) — serializado aqui como string JSON e gravado
    em `snapshot_mercado_json`, imutável, junto da linha do trade. Este
    módulo não sabe de onde o dict veio (zero import do motor ao vivo/
    `estado` global) — só aceita um dict pronto ou None e serializa. Escopo
    desta v1: só CAPTURA — comparação/validação contra `nivel_sr_referencia`
    fica para um ciclo futuro.
    """
    with persistencia.lock_diario() as adquirida:
        if not adquirida:
            return None
        df_atual = persistencia.carregar_diario()
        extra = {}
        if snapshot_mercado is not None:
            extra["snapshot_mercado_json"] = json.dumps(snapshot_mercado, ensure_ascii=False)
        trade = novo_trade(**campos, **extra)
        trade["id_trade"] = _proximo_id_trade(df_atual)
        if imagem_bytes is not None:
            trade["imagem_arquivo"] = salvar_imagem(
                imagem_bytes, trade["id_trade"], trade["ativo"], trade["data_op"]
            )
        df_novo = pd.DataFrame([trade])[COLUNAS_DIARIO]
        df_final = (
            pd.concat([df_atual, df_novo], ignore_index=True)
            if df_atual is not None else df_novo
        )
        persistencia.salvar_diario(df_final)
        return trade["id_trade"]


# ---------------------------------------------------------------------------
# Moeda/câmbio (2026-08-05) — parte mínima da Fase 4 do plano de integração
# cTrader trazida pra agora: Jesué já opera XAUUSD e precisa lançar esses
# trades no Diário antes da conversão dupla-moeda completa (seletor de
# ativo, cards em US$ etc.) existir. Decisão travada com ele nesta mesma
# integração: taxa de câmbio USD->BRL usa o preço do WDO como proxy (não
# API externa), no horário mais próximo do trade — nunca recalculada depois.
# ---------------------------------------------------------------------------

def taxa_wdo_proxima(momento) -> float | None:
    """Preço do WDO (fechamento do candle M5 mais próximo de `momento`),
    convertido pra reais-por-dólar. Escala /1000 confirmada empiricamente
    (WDO fechando a 5162.0 pontos == R$5,162/USD, condizente com a cotação
    real do dólar). None se não houver candle de WDO carregado."""
    if momento is None:
        return None
    df_wdo = persistencia.carregar_candles("WDO")
    if df_wdo is None or df_wdo.empty:
        return None
    alvo = pd.Timestamp(momento)
    idx = (df_wdo["datetime"] - alvo).abs().idxmin()
    return float(df_wdo.loc[idx, "close"]) / 1000.0


def converter_usd_para_reais(valor_usd, momento) -> float | None:
    """`saldo_operacao_reais` pra um trade em ativo USD — ver `taxa_wdo_proxima`.
    None se `valor_usd` for None ou não houver taxa disponível (nunca grava
    um zero enganoso no lugar de "não sei converter")."""
    if valor_usd is None:
        return None
    taxa = taxa_wdo_proxima(momento)
    if taxa is None:
        return None
    return round(float(valor_usd) * taxa, 2)


def _faixas_horarias(catalogo: pd.DataFrame) -> list[tuple[str, time, time]]:
    """Materializa um catálogo de Janela/Sessão numa lista simples de
    (slug, inicio, fim) — parseado UMA vez, pra não repetir `split(':')` +
    `iterrows()` a cada timestamp testado. Ver `_match_faixa` abaixo."""
    faixas = []
    for _, linha in catalogo.iterrows():
        h_i, m_i = map(int, linha['hora_inicio'].split(':'))
        h_f, m_f = map(int, linha['hora_fim'].split(':'))
        faixas.append((linha['slug'], time(h_i, m_i), time(h_f, m_f)))
    return faixas


def _match_faixa(faixas: list[tuple[str, time, time]], t: time) -> str | None:
    """Primeira faixa que contém `t`, ou None. Sessões de forex cruzam
    meia-noite (Sydney 19:00-04:00 etc, 2026-08-06) — mesmo tratamento de
    wraparound de `features.calcular_temporal._primeiro_match`."""
    for slug, inicio, fim in faixas:
        if (inicio <= t < fim) if inicio <= fim else (t >= inicio or t < fim):
            return slug
    return None


def resolver_janela_sessao(ativo: str, momento) -> tuple[str | None, str | None]:
    """Mesmo casamento hora_inicio<=t<hora_fim de `features.calcular_temporal`,
    mas pra um único timestamp — usado pela Importação de extrato (que já
    tem o horário exato de fechamento do trade, ao contrário do Novo Trade
    manual, que só pede a Janela por dropdown). Duplica a lógica de matching
    em vez de importar `features.py` aqui (import circular: `features.py`
    já importa `diario_trade`). (None, None) se `momento` for None/NaT
    (bug real corrigido 2026-08-24: `pd.Timestamp(NaT).time()` levanta
    `ValueError`, não vira uma comparação "falsy" — trade real sem
    `datetime_entrada` derrubava o processo inteiro no startup, não só a
    chamada).

    ATENÇÃO ao chamar isto em laço: cada chamada relê os DOIS catálogos do
    disco. Pra varrer um DataFrame inteiro, resolva o catálogo por ativo
    UMA vez e use `_faixas_horarias`/`_match_faixa` direto — foi o que
    `analise_por_sessao` passou a fazer em 2026-08-25 (2.000 ms -> ~30 ms
    sobre 287 trades; era o maior custo isolado do startup do dashboard)."""
    if momento is None or pd.isna(momento):
        return None, None
    t = pd.Timestamp(momento).time()
    return (_match_faixa(_faixas_horarias(listar_janelas(ativo=ativo)), t),
            _match_faixa(_faixas_horarias(listar_sessoes(ativo=ativo)), t))


# ---------------------------------------------------------------------------
# Importação de extrato cTrader (2026-08-05) — ver `ctrader_importar_extrato.py`
# pro parsing do arquivo em si. Este bloco só cuida de gravar no Diário o
# que já foi parseado/revisado.
# ---------------------------------------------------------------------------

def trade_ja_importado(ativo: str, datetime_saida, preco_entrada: float,
                        preco_saida: float, lote: float) -> bool:
    """True se um trade com esses mesmos fatos de execução já existe no
    Diário — evita duplicar ao reimportar um extrato/CSV que já cobre um
    período parcialmente conhecido. Casamento por preços+lote exatos e
    horário de saída a até 1 minuto de diferença (a fonte tem milissegundos;
    tolerância cobre qualquer arredondamento no round-trip pelo parquet).

    Checa contra QUALQUER trade já gravado, não só os de uma importação
    anterior — WIN/WDO já chegam ao Diário sozinhos via sincronização MT5
    ao vivo (`fonte_registro='manual'`, igual a um lançamento manual, sem
    tag própria), então um import de CSV do ProfitPro precisa enxergar
    esses também pra não duplicar. Filtrar por `fonte_registro` aqui seria
    um furo de segurança pra esse caso."""
    df = listar_trades(ativo=ativo)
    if df is None or df.empty:
        return False
    candidatos = df[
        (df["preco_entrada"].round(5) == round(float(preco_entrada), 5))
        & (df["preco_saida"].round(5) == round(float(preco_saida), 5))
        & (df["lote"].round(4) == round(float(lote), 4))
    ]
    if candidatos.empty:
        return False
    alvo = pd.Timestamp(datetime_saida)
    datas = pd.to_datetime(candidatos["datetime_saida"], errors="coerce")
    return bool((datas - alvo).abs().le(pd.Timedelta(minutes=1)).any())


def importar_trades_lote(linhas: list[dict]) -> list[int]:
    """Grava em lote trades já revisados no módulo de Importação (cTrader ou
    ProfitPro — ver `ctrader_importar_extrato.py`/`profit_importar_extrato.py`)
    — mesma tabela do Novo Trade manual (`novo_trade`/`registrar_trade`), mas
    com UMA única trava pro lote inteiro (ao contrário de N chamadas a
    `registrar_trade`, que adquiririam/liberariam a trava uma vez por
    trade). Cada item de `linhas` é um dict de campos prontos pra
    `novo_trade(**campos)` — já deve trazer o `fonte_registro` certo pra
    origem (`FONTE_IMPORTADO_CTRADER`/`FONTE_IMPORTADO_PROFIT`). Retorna a
    lista de `id_trade` atribuídos, na mesma ordem de `linhas` (vazia se a
    trava estava ocupada)."""
    if not linhas:
        return []
    with persistencia.lock_diario() as adquirida:
        if not adquirida:
            return []
        df_atual = persistencia.carregar_diario()
        proximo = _proximo_id_trade(df_atual)
        novos = []
        ids = []
        for campos in linhas:
            trade = novo_trade(**campos)
            trade["id_trade"] = proximo
            ids.append(proximo)
            proximo += 1
            novos.append(trade)
        df_novo = pd.DataFrame(novos)[COLUNAS_DIARIO]
        df_final = (
            pd.concat([df_atual, df_novo], ignore_index=True)
            if df_atual is not None else df_novo
        )
        persistencia.salvar_diario(df_final)
        return ids


# Campos que a edição de um trade JÁ GRAVADO pode tocar (ver
# `atualizar_trade`). É uma allowlist de propósito, não uma denylist: tudo
# que descreve a EXECUÇÃO (preços, resultado, saldo, lote, datas, tickets,
# `snapshot_mercado_json`) vem do MT5/da corretora e é fato, não opinião —
# reescrever isso pela UI abriria a porta pro Diário divergir do relatório
# de performance, exatamente o problema que a auditoria anual de 2026-07-28
# levou uma sessão inteira pra fechar. Só entra aqui o que é LEITURA do
# trade: classificação, texto, contexto emocional.
CAMPOS_EDITAVEIS_TRADE = (
    "estrategia_tags", "janela_pregao", "sala_analise",
    "resumo_operacional", "obs",
    "nivel_sr_referencia", "nivel_sr_tipo", "nivel_sr_forte",
    "tags_setup_erro", "tags_emocionais", "sentimento_mercado",
    "emo_confianca", "emo_humor", "emo_energia", "emo_atencao", "emo_presenca",
    "emo_equilibrio", "emo_disciplina",
    # 2026-08-06, pedido do Jesué ("preciso poder inserir prints ao editar
    # um trade importado") — só o NOME do arquivo já salvo em disco por
    # `salvar_imagem` (a imagem em si nunca passa por aqui). Diferente do
    # resto desta lista, isto não é "leitura/opinião" no sentido estrito,
    # mas também não é um FATO DE EXECUÇÃO vindo do MT5/corretora (a
    # justificativa do porquê esta allowlist existe) — é um anexo do
    # usuário, seguro de reescrever a qualquer momento.
    "imagem_arquivo",
    # 2026-08-06, pedido do Jesué ("ao selecionar a estratégia [no editar
    # trade], carregue o checklist do setup, assim como acontece em
    # posição") — normalmente um snapshot CONGELADO no momento do
    # finalize (ver `_snapshot_playbook_trade`), nunca reescrito depois.
    # Editar Trade já reescreve `estrategia_tags` pra reclassificação
    # retroativa (pedido de 2026-07-30); se a estratégia muda, o
    # checklist antigo (de OUTRO setup) ficaria com dado errado grudado
    # no trade pra sempre sem isto — mesmo precedente de "correção
    # manual explícita do usuário", não escrita automática do motor.
    "checklist_estrategia_slug", "checklist_estrategia_marcados", "checklist_estrategia_total",
    # Item D do pacote de vitórias rápidas vs. KTrader (2026-08-21) —
    # classificação manual do Pós-Breakeven quando o cálculo automático
    # (`replay_tick.avaliar_pos_breakeven`) não tem tick disponível.
    "resultado_pos_be",
)

# Subconjunto de `CAMPOS_EDITAVEIS_TRADE` guardado como lista no parquet.
COLUNAS_LISTA_TRADE = ("estrategia_tags", "tags_setup_erro", "tags_emocionais", "checklist_estrategia_marcados")


def recalcular_trades_ativo_aprovado(nome_broker: str) -> int:
    """Auto-cadastro de ativo (2026-08-15) — recalcula `saldo_operacao_
    reais`/`saldo_operacao_usd` dos trades gravados com `ativo_pendente_
    revisao=True` pro ativo `nome_broker`, a partir de `resultado_pontos`
    (sempre preenchido, nunca dependeu do catálogo) + o `valor_ponto`/
    `moeda` AGORA completos (`contas_ativos.valor_ponto`/`moeda_ativo`).

    NUNCA automático — só roda quando o Jesué aprova o ativo pela UI
    (`gerenciar_ativos` em diario_app_classico.py), mesma filosofia de
    `corrigir_saida_rascunho`: nunca reescreve histórico sozinho. Só toca
    as 2 colunas de dinheiro + a flag, nunca preço/data/pontos. Trade cujo
    `resultado_pontos` ainda esteja vazio, ou cujo ativo continue sem
    `valor_ponto` (aprovação incompleta), fica como está — não conta no
    retorno. Retorna quantos trades foram corrigidos de fato.
    """
    with persistencia.lock_diario(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return 0
        df = persistencia.carregar_diario()
        if df is None or df.empty:
            return 0
        df = df.reindex(columns=COLUNAS_DIARIO)
        if "ativo_pendente_revisao" not in df.columns:
            return 0
        alvo = df.index[(df["ativo"] == nome_broker) & (df["ativo_pendente_revisao"] == True)]  # noqa: E712
        if len(alvo) == 0:
            return 0

        valor_ponto = contas_ativos.valor_ponto(nome_broker)
        moeda = contas_ativos.moeda_ativo(nome_broker)
        corrigidos = 0
        for idx in alvo:
            pontos = df.at[idx, "resultado_pontos"]
            if valor_ponto is None or pd.isna(pontos):
                continue
            lote = df.at[idx, "lote"]
            lote = float(lote) if pd.notna(lote) else 1.0
            valor_nativo = round(float(pontos) * valor_ponto * lote, 2)
            if moeda == "USD":
                df.at[idx, "saldo_operacao_usd"] = valor_nativo
                df.at[idx, "saldo_operacao_reais"] = converter_usd_para_reais(
                    valor_nativo, df.at[idx, "datetime_saida"])
            else:
                df.at[idx, "saldo_operacao_usd"] = None
                df.at[idx, "saldo_operacao_reais"] = valor_nativo
            df.at[idx, "ativo_pendente_revisao"] = False
            corrigidos += 1
        if corrigidos:
            persistencia.salvar_diario(df)
        return corrigidos


def atualizar_trade(id_trade: int, campos: dict) -> bool:
    """
    Edita um trade JÁ FINALIZADO em `diario_trades.parquet` — a contraparte
    de `atualizar_rascunho`, que só mexe em `posicoes_abertas.parquet` e
    portanto não alcança nada que já virou registro permanente.

    Pedido do Jesué em 2026-07-30, junto da classificação retroativa das
    estratégias: "implemente o botão Editar dentro do histórico para que eu
    possa posteriormente avaliar os trades fora das estratégias e
    reclassificá-las". Sem isto, uma classificação errada (ou uma proposta
    automática que ele quisesse corrigir) só teria conserto editando o
    parquet na mão.

    Só aceita as chaves de `CAMPOS_EDITAVEIS_TRADE` — as demais são
    ignoradas em silêncio (o chamador é a UI, que nunca deveria mandar
    outras; se mandar, é bug dela e não pode corromper o histórico).

    Retorna False se a trava estava ocupada ou se `id_trade` não existe.
    """
    campos_validos = {k: v for k, v in (campos or {}).items() if k in CAMPOS_EDITAVEIS_TRADE}
    if not campos_validos:
        return False

    with persistencia.lock_diario(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_diario()
        if df is None or df.empty:
            return False
        df = df.reindex(columns=COLUNAS_DIARIO)
        alvo = df.index[df["id_trade"] == int(id_trade)]
        if len(alvo) == 0:
            return False
        idx = alvo[0]

        for chave, valor in campos_validos.items():
            if chave in COLUNAS_LISTA_TRADE:
                # Colunas de lista voltam do parquet como numpy array —
                # normaliza pra não gravar uma string solta onde o resto do
                # código itera esperando lista. E força dtype=object ANTES do
                # `.at`: se a coluna estiver 100% vazia ela vem como float64,
                # e atribuir uma lista nela levanta ValueError.
                valor = _para_lista(valor)
                if df[chave].dtype != object:
                    df[chave] = df[chave].astype(object)
            df.at[idx, chave] = valor

        persistencia.salvar_diario(df)
        return True


def salvar_imagem(conteudo_bytes: bytes, id_trade: int, ativo: str, data_op: date | datetime) -> str:
    """
    Salva um print (upload ou colado do clipboard) em
    `data/base_processada/diario_imagens/`, redimensionando pra no máximo
    `cfg.DIARIO_IMAGEM_LARGURA_MAX` de largura (evita crescimento sem
    controle do volume a cada print colado em resolução nativa). Retorna só
    o NOME do arquivo (não o path completo) — resolver o path sempre via
    `cfg.PASTA_DIARIO_IMAGENS / nome`.
    """
    cfg.PASTA_DIARIO_IMAGENS.mkdir(parents=True, exist_ok=True)

    imagem = Image.open(io.BytesIO(conteudo_bytes)).convert("RGB")
    if imagem.width > cfg.DIARIO_IMAGEM_LARGURA_MAX:
        nova_altura = int(imagem.height * cfg.DIARIO_IMAGEM_LARGURA_MAX / imagem.width)
        imagem = imagem.resize((cfg.DIARIO_IMAGEM_LARGURA_MAX, nova_altura), Image.LANCZOS)

    data_str = pd.Timestamp(data_op).strftime("%Y%m%d")
    nome_arquivo = f"{id_trade:04d}_{ativo}_{data_str}.png"
    imagem.save(cfg.PASTA_DIARIO_IMAGENS / nome_arquivo, format="PNG")
    return nome_arquivo


# -----------------------------------------------------------------------------
# MÍDIA DO CADASTRO DE ESTRATÉGIAS (2026-08-28) — ilustrações (galeria de
# diagramas do setup) e anexos (PDF/doc de estudo), espelhando o padrão de
# `salvar_imagem`/`_salvar_imagem_rascunho` acima, mas escopado por `slug` em
# vez de `id_trade`/`id_posicao`. Funções próprias (não reaproveitam as de
# trade/posição de propósito — mesmo motivo já documentado em
# `_salvar_imagem_rascunho`: nomeação diferente, zero risco de colisão com
# mudanças feitas em paralelo por outra sessão no domínio de trade).
# -----------------------------------------------------------------------------

def salvar_imagem_ilustracao_estrategia(conteudo_bytes: bytes, slug: str, sequencia: int) -> str:
    """Salva um diagrama/ilustração da estratégia em `PASTA_ESTRATEGIA_
    IMAGENS`, mesmo redimensionamento de `salvar_imagem` (máx.
    `DIARIO_IMAGEM_LARGURA_MAX` de largura). Retorna só o NOME do arquivo."""
    cfg.PASTA_ESTRATEGIA_IMAGENS.mkdir(parents=True, exist_ok=True)
    imagem = Image.open(io.BytesIO(conteudo_bytes)).convert("RGB")
    if imagem.width > cfg.DIARIO_IMAGEM_LARGURA_MAX:
        nova_altura = int(imagem.height * cfg.DIARIO_IMAGEM_LARGURA_MAX / imagem.width)
        imagem = imagem.resize((cfg.DIARIO_IMAGEM_LARGURA_MAX, nova_altura), Image.LANCZOS)
    nome_arquivo = f"estrategia_{slug}_ilus_{sequencia:02d}.png"
    imagem.save(cfg.PASTA_ESTRATEGIA_IMAGENS / nome_arquivo, format="PNG")
    return nome_arquivo


def remover_imagem_ilustracao_estrategia(id_estrategia: int, nome_arquivo: str) -> bool:
    """Tira uma ilustração da galeria da estratégia e apaga o arquivo (não
    há outro registro que possa citar este nome — diferente da imagem de
    trade/posição, o nome já embute o `slug` da própria estratégia, então
    não precisa do cheque de "em uso" que `_imagem_em_uso` faz)."""
    df = persistencia.carregar_estrategias()
    if df is None or id_estrategia not in set(df["id"]):
        return False
    linha = df[df["id"] == id_estrategia].iloc[0]
    imagens = _para_lista(linha.get("imagens_ilustracao"))
    if nome_arquivo not in imagens:
        return False
    restantes = [i for i in imagens if i != nome_arquivo]
    capa_atual = linha.get("imagem_capa")
    nova_capa = capa_atual if capa_atual in restantes else (restantes[-1] if restantes else None)
    if not editar_estrategia(id_estrategia, imagens_ilustracao=restantes, imagem_capa=nova_capa):
        return False
    try:
        (cfg.PASTA_ESTRATEGIA_IMAGENS / nome_arquivo).unlink()
    except (FileNotFoundError, OSError):
        pass
    return True


def escolher_capa_estrategia(id_estrategia: int, nome_arquivo: str) -> bool:
    """Escolhe qual imagem da galeria de ilustrações vira a capa do card
    (`imagem_capa`) — mesmo princípio de `_campo_imagem_principal`
    (trade/posição), aqui aplicado à estratégia."""
    df = persistencia.carregar_estrategias()
    if df is None or id_estrategia not in set(df["id"]):
        return False
    linha = df[df["id"] == id_estrategia].iloc[0]
    if nome_arquivo not in _para_lista(linha.get("imagens_ilustracao")):
        return False
    return editar_estrategia(id_estrategia, imagem_capa=nome_arquivo)


def salvar_anexo_estrategia(conteudo_bytes: bytes, nome_original: str, slug: str, sequencia: int) -> str | None:
    """Salva um arquivo de estudo (PDF/doc/txt/imagem) em `PASTA_ESTRATEGIA_
    ANEXOS`, validando extensão (`EXTENSOES_ANEXO_ESTRATEGIA_PERMITIDAS`) e
    tamanho (`ANEXO_ESTRATEGIA_TAMANHO_MAX_MB`) antes de gravar QUALQUER
    byte em disco — não existia mecanismo de anexo genérico (não-imagem) em
    lugar nenhum do sistema antes disto, então a validação aqui é a única
    linha de defesa. Ao contrário de `salvar_imagem_ilustracao_estrategia`,
    não faz nenhum resize/decode — grava os bytes exatamente como vieram
    (pode não ser uma imagem). Retorna `None` (sem gravar nada) se a
    extensão não for permitida ou o arquivo passar do teto de tamanho.

    Nome em disco: `estrategia_{slug}_anexo_{seq:02d}_{stem_sanitizado}
    {ext}` — o prefixo garante nome único e rastreável à estratégia; o
    stem sanitizado do nome original preserva algo legível pra exibir na
    UI (a rota Flask que serve o arquivo strippa esse prefixo de volta).
    """
    tamanho_mb = len(conteudo_bytes) / (1024 * 1024)
    if tamanho_mb > cfg.ANEXO_ESTRATEGIA_TAMANHO_MAX_MB:
        return None
    stem_original = Path(nome_original).stem
    ext = Path(nome_original).suffix.lower()
    if ext not in cfg.EXTENSOES_ANEXO_ESTRATEGIA_PERMITIDAS:
        return None
    stem_sanitizado = _slugificar(stem_original) or "anexo"
    cfg.PASTA_ESTRATEGIA_ANEXOS.mkdir(parents=True, exist_ok=True)
    nome_arquivo = f"estrategia_{slug}_anexo_{sequencia:02d}_{stem_sanitizado}{ext}"
    (cfg.PASTA_ESTRATEGIA_ANEXOS / nome_arquivo).write_bytes(conteudo_bytes)
    return nome_arquivo


def remover_anexo_estrategia(id_estrategia: int, nome_arquivo: str) -> bool:
    df = persistencia.carregar_estrategias()
    if df is None or id_estrategia not in set(df["id"]):
        return False
    linha = df[df["id"] == id_estrategia].iloc[0]
    anexos = _para_lista(linha.get("anexos"))
    if nome_arquivo not in anexos:
        return False
    if not editar_estrategia(id_estrategia, anexos=[a for a in anexos if a != nome_arquivo]):
        return False
    try:
        (cfg.PASTA_ESTRATEGIA_ANEXOS / nome_arquivo).unlink()
    except (FileNotFoundError, OSError):
        pass
    return True


def listar_trades(
    ativo: str | None = None,
    janela: str | None = None,
    estrategia_tag: str | None = None,
    data_ini=None,
    data_fim=None,
    is_simulated: bool | None = None,
    ativos: list[str] | None = None,
) -> pd.DataFrame:
    """Carrega o diário e aplica filtros opcionais. DataFrame vazio se nada existir ainda.

    `ativos` (Filtro por Carteira, 2026-08-18) é ADITIVO a `ativo` — mesmo
    campo, versão multi-valor, pra suportar o MultiSelect do Histórico
    (`diario-hist-ativo`). Os ~10 call sites existentes que passam `ativo`
    (string única) continuam funcionando idênticos; passar os dois ao
    mesmo tempo aplica ambos os filtros (interseção), caso incomum, nunca
    disparado pela UI."""
    df = persistencia.carregar_diario()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_DIARIO)

    # `COLUNAS_DIARIO` pode ganhar colunas novas (ex: `snapshot_mercado_json`)
    # depois que o parquet em disco já foi escrito pela última vez — o union
    # de schema do `pd.concat` em `registrar_trade` só preenche a coluna nova
    # quando um trade NOVO é gravado, não retroativamente no arquivo parado.
    # `reindex` garante que toda coluna do schema atual sempre exista aqui
    # (preenchida com NaN/None onde faltar), sem exigir gravar nada em disco.
    df = df.reindex(columns=COLUNAS_DIARIO)

    if ativo is not None:
        df = df[df["ativo"] == ativo]
    if ativos:
        df = df[df["ativo"].isin(ativos)]
    if janela is not None:
        df = df[df["janela_pregao"] == janela]
    if estrategia_tag is not None:
        # `estrategia_tags` volta do parquet como numpy array, não list Python
        # (arrow serializa listas assim) — `isinstance(tags, list)` nunca é
        # True pra dado real, o filtro sempre voltava vazio. `in` funciona
        # igual sobre array ou list, só a checagem de tipo precisa mudar.
        df = df[df["estrategia_tags"].apply(
            lambda tags: hasattr(tags, "__iter__") and estrategia_tag in tags
        )]
    if data_ini is not None or data_fim is not None:
        # `data_op` guarda `datetime.date` puro — comparar direto com
        # `pd.Timestamp` levanta TypeError (date vs datetime não compara em
        # Python puro). Normaliza os dois lados pra `date` antes de comparar.
        datas = df["data_op"].apply(lambda d: pd.Timestamp(d).date() if d is not None else None)
        if data_ini is not None:
            df = df[datas >= pd.Timestamp(data_ini).date()]
            datas = datas[df.index]
        if data_fim is not None:
            df = df[datas <= pd.Timestamp(data_fim).date()]
    if is_simulated is not None:
        df = df[df["is_simulated"] == is_simulated]

    return df.sort_values("data_op").reset_index(drop=True)


def _maior_sequencia(sinais: pd.Series, alvo: int) -> int:
    """Maior número de ocorrências consecutivas de `alvo` (1=win, -1=loss) na série, em ordem cronológica."""
    maior = atual = 0
    for s in sinais:
        if s == alvo:
            atual += 1
            maior = max(maior, atual)
        else:
            atual = 0
    return maior


def sequencia_atual(df: pd.DataFrame | None = None, ativos: list[str] | None = None) -> dict:
    """Sequência ATUAL de win/loss, contando de trás pra frente a partir do
    trade mais recente — distinto de `maior_sequencia_win/loss`
    (`calcular_estatisticas`), que é o MÁXIMO histórico. Usado no card
    "Current Streak" do redesenho TradeZella (item F). Breakeven quebra a
    sequência (nem conta como win nem como loss).

    Deliberadamente ALL-TIME em relação a período (nunca cortado por mês/
    ano — um streak real pode atravessar a virada do mês), mas RESPEITA
    `ativos` (2026-08-06, achado real do Jesué: filtrar "Ativo" pra um
    subconjunto e ver o streak GLOBAL, incluindo ativos que nem estavam
    selecionados, contradizia o resto da tela).

    Retorna `{'tipo': 'win'|'loss'|None, 'trades': n, 'dias': n_dias}` —
    `dias` é a contagem de dias de pregão DISTINTOS cobertos pela
    sequência (um dia com vários trades da mesma sequência conta 1x).
    `tipo=None` quando não há trades reais ou o último trade foi
    breakeven (sequência de tamanho zero)."""
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    if ativos:
        reais = reais[reais["ativo"].isin(ativos)]
    if reais.empty:
        return {"tipo": None, "trades": 0, "dias": 0}

    # BUG REAL corrigido 2026-08-06 (achado pelo Jesué, "Sequência Atual me
    # parece errado"): ordenar só por `data_op` (DATA, sem hora) deixa
    # todo trade do MESMO DIA empatado — `sort_values` não é estável por
    # padrão (`kind='quicksort'`), então a ordem relativa entre trades do
    # mesmo dia não é garantida bater com a ordem real de fechamento (crítico
    # justamente pra "qual foi o ÚLTIMO trade", a base inteira do cálculo).
    # Ordena por `datetime_saida` de verdade quando existe (import
    # cTrader/Profit/manual recente sempre têm); cai pra `data_op` só pra
    # linhas antigas sem hora (import xlsm legado). `id_trade` como
    # desempate final — 2 trades fechados no MESMO instante (par de hedge
    # fechado por uma única ordem) mantêm a ordem real de inserção.
    chave_tempo = pd.to_datetime(reais["datetime_saida"], errors="coerce")
    chave_tempo = chave_tempo.fillna(pd.to_datetime(reais["data_op"], errors="coerce"))
    reais = reais.assign(_chave_ordem_streak=chave_tempo).sort_values(["_chave_ordem_streak", "id_trade"])
    saldo = reais["saldo_operacao_reais"].astype(float)
    sinais = saldo.apply(lambda v: 1 if v > 0 else (-1 if v < 0 else 0)).tolist()
    dias = reais["data_op"].astype(str).tolist()

    ultimo = sinais[-1]
    if ultimo == 0:
        return {"tipo": None, "trades": 0, "dias": 0}

    n_trades = 0
    dias_cobertos = set()
    for sinal, dia in zip(reversed(sinais), reversed(dias)):
        if sinal != ultimo:
            break
        n_trades += 1
        dias_cobertos.add(dia)

    return {"tipo": "win" if ultimo == 1 else "loss", "trades": n_trades, "dias": len(dias_cobertos)}


def r_multiple_trade(trade) -> float | None:
    """R-multiple de um trade — resultado em unidades de risco inicial
    (`resultado_pontos / stop_pontos`). Como os dois já estão na mesma
    unidade (pontos do próprio ativo/lote do trade), `valor_ponto` cancela
    e não entra na conta. Retorna `None` quando falta `stop_pontos` (nulo
    ou zero) ou `resultado_pontos` — cerca de 30% da base real não tem
    `stop_pontos` preenchido (trades antigos, sem registro completo), então
    quem consome isto precisa tratar `None` como "sem dado", não como 0."""
    stop = trade.get("stop_pontos") if hasattr(trade, "get") else trade["stop_pontos"]
    resultado = trade.get("resultado_pontos") if hasattr(trade, "get") else trade["resultado_pontos"]
    if stop is None or resultado is None or pd.isna(stop) or pd.isna(resultado) or stop == 0:
        return None
    return float(resultado) / float(stop)


def avaliou_saida_antecipada(trade) -> dict | None:
    """
    "Abortou o Plano" por trade (Item G da Fase 2 vs. KTrader, 2026-08-24)
    — distinto de `calcular_playbook_adherence_trade`/`calcular_
    discipline_score` (checklist de PROCESSO, nunca leem resultado). Aqui é
    puro RESULTADO: `tipo_saida=='manual'` já é, por definição do próprio
    enum (`TIPO_SAIDA`), "saiu antes de bater stop ou alvo, e não foi
    breakeven" — não precisa de campo novo.

    `resultado_pontos` já vem com o sinal do resultado (positivo=lucro,
    negativo=prejuízo, independente de compra/venda — mesma convenção de
    `r_multiple_trade`), então a direção não precisa de `tipo_operacao`.

    Retorna `None` quando não é saída manual, ou quando falta o dado pra
    calcular (`alvo_pontos`/`stop_pontos`/`resultado_pontos`). Caso
    contrário: `{'a_favor': bool, 'pct_capturado': float | None}` —
    `a_favor=True` = saiu no lucro antes do alvo (`pct_capturado` = quanto
    do alvo levou); `a_favor=False` = saiu no prejuízo antes do stop
    (`pct_capturado` = quanto do stop evitou — dado bruto, não julga se foi
    bom ou ruim, quem interpreta é o agregado)."""
    get = trade.get if hasattr(trade, "get") else lambda k: trade[k]
    if get("tipo_saida") != "manual":
        return None
    alvo, stop, resultado = get("alvo_pontos"), get("stop_pontos"), get("resultado_pontos")
    if resultado is None or pd.isna(resultado):
        return None
    resultado = float(resultado)
    if resultado > 0:
        if alvo is None or pd.isna(alvo) or alvo == 0:
            return None
        return {"a_favor": True, "pct_capturado": resultado / float(alvo)}
    if resultado < 0:
        if stop is None or pd.isna(stop) or stop == 0:
            return None
        return {"a_favor": False, "pct_capturado": abs(resultado) / float(stop)}
    return None


def duracao_minutos_trade(trade) -> float | None:
    """Duração de um trade em minutos (`datetime_saida - datetime_entrada`).
    Retorna `None` quando falta um dos dois timestamps — cerca de 63% da
    base real não tem os dois preenchidos (trades antigos, importados sem
    o detalhe de horário), então "Trade Duration Performance" (item F)
    nasce com amostra parcial, não com 100% dos trades."""
    entrada = trade.get("datetime_entrada") if hasattr(trade, "get") else trade["datetime_entrada"]
    saida = trade.get("datetime_saida") if hasattr(trade, "get") else trade["datetime_saida"]
    if entrada is None or saida is None or pd.isna(entrada) or pd.isna(saida):
        return None
    return (pd.Timestamp(saida) - pd.Timestamp(entrada)).total_seconds() / 60.0


def trades_recentes(n: int = 8, df: pd.DataFrame | None = None) -> list[dict]:
    """Os N trades reais mais recentes (bloco "Trades Recentes" do
    dashboard, item F — espelha a lista condensada equivalente do
    TradeZella, 2026-07-31: "você não está mostrando o bloco de trades
    recentes"). Só trades reais (`is_simulated=False`), mesma convenção
    do resto do módulo de estatísticas.

    Ordena por `data_op` e desempata por `id_trade` (monotônico na ordem
    de registro) — não há timestamp de execução confiável em ~100% da
    base (`datetime_entrada`/`datetime_saida` faltam em boa parte dos
    trades antigos, ver `duracao_minutos_trade`), então isto é a melhor
    aproximação de "ordem cronológica real" disponível sem exigir dado
    que a maioria dos trades não tem."""
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    if reais.empty:
        return []
    reais = reais.sort_values(["data_op", "id_trade"], ascending=[False, False]).head(n)

    linhas = []
    for _, row in reais.iterrows():
        tags = row.get("estrategia_tags")
        primeira_tag = tags[0] if hasattr(tags, "__iter__") and not isinstance(tags, str) and len(tags) > 0 else None
        linhas.append({
            "id_trade": int(row["id_trade"]),
            "data_op": str(row["data_op"]),
            "ativo": row["ativo"],
            "tipo_operacao": row["tipo_operacao"],
            "saldo_operacao_reais": float(row["saldo_operacao_reais"]) if pd.notna(row["saldo_operacao_reais"]) else 0.0,
            "estrategia": primeira_tag,
            "r_multiple": r_multiple_trade(row),
            "duracao_minutos": duracao_minutos_trade(row),
        })
    return linhas


def dados_duracao_performance(df: pd.DataFrame | None = None) -> list[dict]:
    """Duração × resultado de cada trade real (item F, fase 5 — "Trade
    Duration Performance" do TradeZella, scatter duração × P&L). Só
    trades com AMBOS os timestamps preenchidos (`duracao_minutos_trade`
    retorna `None` senão) — boa parte da base real não tem os dois, então
    este gráfico nasce com amostra parcial, não 100% dos trades (mesma
    ressalva já documentada em `duracao_minutos_trade`)."""
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)]
    linhas = []
    for _, row in reais.iterrows():
        duracao = duracao_minutos_trade(row)
        if duracao is None:
            continue
        linhas.append({
            "duracao_minutos": duracao,
            "saldo_operacao_reais": float(row["saldo_operacao_reais"]) if pd.notna(row["saldo_operacao_reais"]) else 0.0,
            "ativo": row["ativo"],
            "tipo_operacao": row["tipo_operacao"],
            "data_op": str(row["data_op"]),
        })
    return linhas


def feedback_progress_tracker(por_dia: dict) -> dict:
    """Veredito DINÂMICO pro card Progress Tracker (item F, 2026-07-31,
    pedido: "coloque um feedback dinâmico... o nosso famoso 'o que fazer
    com isso'") — mesmo padrão já usado em `dashboard.py::
    _balao_big_players` pros velocímetros do hero (fato calculado do dado
    real, não texto genérico fixo). Limiar de overtrading (5+ trades/dia)
    é o mesmo já usado em `_opacidade_progress_tracker`/no estudo de
    estratégias vencedoras."""
    hoje = date.today()
    limite = (hoje - timedelta(days=29)).isoformat()
    hoje_str = hoje.isoformat()
    dias_no_periodo = {d: info for d, info in por_dia.items() if limite <= d <= hoje_str}
    if not dias_no_periodo:
        return {"tem_dado": False, "mensagem": "Sem trades reais nos últimos 30 dias."}
    dias_operados = len(dias_no_periodo)
    dias_overtrading = sum(1 for info in dias_no_periodo.values() if info["n"] >= 5)
    pct_overtrading = dias_overtrading / dias_operados * 100
    if pct_overtrading >= 30:
        acao = (f"{dias_overtrading} de {dias_operados} dias operados nos últimos 30 dias tiveram 5+ trades "
                f"({pct_overtrading:.0f}%) — overtrading recorrente, considere um limite diário de operações.")
        cor = "red"
    elif dias_overtrading > 0:
        acao = (f"{dias_overtrading} de {dias_operados} dias operados nos últimos 30 dias tiveram 5+ trades "
                f"— pontual, mas vale observar se vira padrão.")
        cor = "yellow"
    else:
        acao = f"Nenhum dia com 5+ trades nos últimos {dias_operados} dias operados — frequência sob controle."
        cor = "green"
    return {"tem_dado": True, "dias_operados": dias_operados, "dias_overtrading": dias_overtrading,
            "pct_overtrading": pct_overtrading, "acao_texto": acao, "cor_acao": cor}


def evolucao_metricas_expandida(df: pd.DataFrame | None = None,
                                 ano: int | None = None, mes: int | None = None,
                                 ativos: list[str] | None = None,
                                 is_simulated: bool = False, id_carteira: int | None = None) -> dict:
    """Evolução dia-a-dia (janela EXPANSIVA — cada ponto usa todos os
    trades até aquele dia inclusive, dentro do recorte ano/mês) de Payoff/
    Fator de Recuperação/Expectativa — pro mini-gráfico + variação % dos
    cards de "Detalhes" (2026-07-31, pedido: "esse mini gráfico, e a
    setinha indicando a % de aumento ou de queda... adicione nas taxas e
    também na expectativa"). Não é um valor POR dia, é o agregado
    recalculado a cada dia novo — mostra como a métrica convergiu conforme
    mais trades entraram na base. `ano`/`mes` seguem a MESMA convenção de
    `calcular_estatisticas` (mesmo recorte do período selecionado no
    calendário), pra sparkline e número grande sempre falarem do mesmo
    período. `saldo_total` não precisa disso — já usa
    `stats['evolucao_saldo_acumulado']`, que já é expansivo.

    `is_simulated` (2026-08-13, "Modo simulador" — toggle irmão do de
    `calcular_estatisticas`): `False` (padrão) mantém só trades reais;
    `True` inverte pra só trades simulados (NinjaTrader/Sim101 ou legado
    do import XLSM) — nunca mistura os dois."""
    if df is None:
        df = listar_trades()
    reais = df[df["is_simulated"].astype(bool) == is_simulated].copy()
    if ano is not None or mes is not None:
        data_op_dt = pd.to_datetime(reais["data_op"], errors="coerce")
        mascara = pd.Series(True, index=reais.index)
        if ano is not None:
            mascara &= data_op_dt.dt.year == ano
        if mes is not None:
            mascara &= data_op_dt.dt.month == mes
        reais = reais[mascara]
    col_valor = "saldo_operacao_reais"
    if ativos:
        reais = reais[reais["ativo"].isin(ativos)]
        moedas_selecionadas = {cfg.MOEDA_ATIVO.get(a, "BRL") for a in ativos}
        if len(moedas_selecionadas) == 1 and moedas_selecionadas == {"USD"}:
            col_valor = "saldo_operacao_usd"
    # Mesmo fix de `calcular_estatisticas` (2026-08-23, ver docstring de
    # `contas_ativos.id_conta_por_login`).
    if id_carteira is not None and "id_conta_origem" in reais.columns:
        carteiras_df = contas_ativos.listar_carteiras(somente_ativas=False)
        candidatas = carteiras_df[carteiras_df["id"] == id_carteira]
        if not candidatas.empty:
            conta_id_carteira = candidatas.iloc[0].get("conta_id")
            if pd.notna(conta_id_carteira):
                mask_outra_conta = reais["id_conta_origem"].notna() & (reais["id_conta_origem"] != conta_id_carteira)
                reais = reais[~mask_outra_conta]
    # Auto-cadastro de ativo (2026-08-15) — mesmo motivo de
    # calcular_estatisticas: saldo None de um ativo pendente_revisao vira
    # 0.0 silencioso no `.where(is_win, 0.0)` abaixo (não crasha, mas
    # reintroduz o mesmo R$0,00 enganoso), e ainda infla o denominador de
    # taxa_acerto_cum sem nunca contar como win nem loss.
    if "ativo_pendente_revisao" in reais.columns:
        reais = reais[reais["ativo_pendente_revisao"] != True]  # noqa: E712
    if reais.empty:
        return {"datas": [], "payoff": [], "fator_recuperacao": [], "expectativa": [], "profit_factor": []}

    # 2026-08-02, bug real de performance: a versão anterior chamava
    # `calcular_estatisticas()` UMA VEZ POR DIA distinto do período — cada
    # chamada refaz o pipeline inteiro (win/loss split, groupbys de
    # ativo/janela/sala/estratégia, explode de tags) sobre o sub-histórico
    # "até aquele dia", só pra extrair 3 números (payoff/fator_recuperacao/
    # expectativa). Perfilado ao vivo: 17 chamadas de `calcular_estatisticas`
    # somando ~550ms num único clique de troca de mês — a causa real da
    # lentidão relatada ("lentidão ao clicar, carregar informações quando
    # mudamos o calendário"). Reescrito como UMA passada vetorizada
    # (cumsum/cummax/cummin do pandas) que reproduz exatamente a mesma
    # fórmula de `calcular_estatisticas` (mesmas linhas ~1365-1404 acima),
    # sem recomputar os breakdowns que este resultado nem usa.
    reais = reais.copy()
    reais["data_op"] = pd.to_datetime(reais["data_op"])
    reais = reais.sort_values("data_op")
    saldo = reais[col_valor].astype(float)
    is_win = saldo > 0
    is_loss = saldo < 0

    n_cum = pd.Series(range(1, len(reais) + 1), index=reais.index)
    n_win_cum = is_win.cumsum()
    n_loss_cum = is_loss.cumsum()
    soma_ganhos_cum = saldo.where(is_win, 0.0).cumsum()
    soma_perdas_cum = saldo.where(is_loss, 0.0).cumsum()

    media_ganho_cum = (soma_ganhos_cum / n_win_cum.replace(0, pd.NA)).fillna(0.0).astype(float)
    media_perda_cum = (soma_perdas_cum / n_loss_cum.replace(0, pd.NA)).fillna(0.0).astype(float)
    taxa_acerto_cum = n_win_cum / n_cum

    payoff_cum = (media_ganho_cum / media_perda_cum.replace(0, pd.NA)).abs()
    expectativa_cum = taxa_acerto_cum * media_ganho_cum + (1 - taxa_acerto_cum) * media_perda_cum
    # Fator de Lucro (2026-08-06, pedido do Jesué: seta de variação % no
    # card "Fator de Lucro", mesmo padrão de Payoff/Fator de Recuperação
    # acima) — mesma fórmula de `calcular_estatisticas` (soma dos
    # vencedores / |soma dos perdedores|), só que expansiva dia a dia.
    profit_factor_cum = (soma_ganhos_cum / soma_perdas_cum.replace(0, pd.NA)).abs()

    saldo_acumulado = saldo.cumsum()
    pico_corrente = saldo_acumulado.cummax()
    drawdown_maximo_cum = (saldo_acumulado - pico_corrente).cummin()
    fator_recuperacao_cum = saldo_acumulado / drawdown_maximo_cum.replace(0, pd.NA).abs()

    # Nota: `payoff`/`expectativa` batem EXATO com a versão antiga (agregados
    # puros, independentes de ordem). `fator_recuperacao` pode variar no
    # dígito menos significativo em dias com 2+ trades, porque `data_op` só
    # tem granularidade de DIA (sem horário) — quando há empate de data, a
    # trajetória intradiária pico/vale depende da ordem relativa desses
    # trades, e a versão antiga já era não-determinística nisso (cada
    # chamada de `calcular_estatisticas(df=ate_aqui)` re-ordenava com
    # `sort_values` default, que não é estável e podia reordenar o empate
    # de forma diferente a cada tamanho de fatia). Testado: com sort
    # explicitamente estável nos dois lados, a diferença PERSISTE — ou
    # seja, a ambiguidade já vinha do design (data sem hora), não é
    # regressão desta reescrita. Afeta só o desenho da sparkline histórica,
    # nunca o valor ATUAL exibido (que vem direto de `calcular_estatisticas`
    # sobre o período inteiro, sem passar por aqui).
    reais = reais.assign(
        _dia=reais["data_op"].dt.date,
        _payoff=payoff_cum, _fator_recuperacao=fator_recuperacao_cum, _expectativa=expectativa_cum,
        _profit_factor=profit_factor_cum,
    )
    # Um ponto por dia — snapshot no ÚLTIMO trade daquele dia (mesma
    # semântica do loop original: "todos os trades até aquele dia
    # inclusive"). `reais` já está ordenado por `data_op`, então `tail(1)`
    # por grupo preserva a ordem cronológica sem precisar reordenar depois.
    ultimo_por_dia = reais.groupby("_dia", sort=True).tail(1)

    def _ou_none(v):
        return None if pd.isna(v) else float(v)

    return {
        "datas": [d.isoformat() for d in ultimo_por_dia["_dia"]],
        "payoff": [_ou_none(v) for v in ultimo_por_dia["_payoff"]],
        "fator_recuperacao": [_ou_none(v) for v in ultimo_por_dia["_fator_recuperacao"]],
        "expectativa": [float(v) for v in ultimo_por_dia["_expectativa"]],
        "profit_factor": [_ou_none(v) for v in ultimo_por_dia["_profit_factor"]],
    }


def feedback_expectativa(valores: list, moeda: str = "BRL") -> dict:
    """Veredito DINÂMICO pro card Expectativa Matemática (2026-07-31,
    pedido: "se ainda sobrar espaço vazio, coloque um breve feedback") —
    compara o valor ATUAL contra o melhor/pior nível já alcançado na
    série expansiva (mesmo espírito de `feedback_duracao_performance`,
    nunca texto fixo).

    `moeda` (Fase 4 da integração cTrader, 2026-08-06) — símbolo montado
    inline (não importa `metricas.formatar_moeda` aqui de propósito:
    `features.py` importa `diario_trade`, e `metricas.py` importa
    `features` — importar `metricas` neste módulo criaria import circular)."""
    simbolo = {"BRL": "R$", "USD": "US$"}.get(moeda, moeda)
    validos = [v for v in valores if v is not None]
    if len(validos) < 2:
        return {"tem_dado": False, "mensagem": "Amostra insuficiente ainda."}
    atual, melhor, pior = validos[-1], max(validos), min(validos)
    if atual >= melhor - 1e-9:
        acao = f"Expectativa no MELHOR nível já registrado ({simbolo} {atual:+.2f}/trade) — o que está funcionando agora."
        cor = "green"
    elif atual <= pior + 1e-9:
        acao = (f"Expectativa no PIOR nível já registrado ({simbolo} {atual:+.2f}/trade, contra {simbolo} {melhor:+.2f} no "
                f"melhor momento) — reavalie setup e gestão antes de continuar operando.")
        cor = "red"
    elif atual > 0:
        acao = f"Expectativa positiva ({simbolo} {atual:+.2f}/trade) — ainda distante do melhor nível ({simbolo} {melhor:+.2f})."
        cor = "green"
    else:
        acao = f"Expectativa negativa ({simbolo} {atual:+.2f}/trade) — nem no pior nível ({simbolo} {pior:+.2f}), mas exige atenção."
        cor = "yellow"
    return {"tem_dado": True, "atual": atual, "melhor": melhor, "pior": pior, "acao_texto": acao, "cor_acao": cor}


def feedback_duracao_performance(linhas: list[dict]) -> dict:
    """Veredito DINÂMICO pro card Desempenho por Duração da Operação (item
    F) — compara duração média dos trades vencedores x perdedores (mesmo
    espírito de `feedback_progress_tracker`, calculado do dado real de
    `dados_duracao_performance`, não texto fixo)."""
    if not linhas:
        return {"tem_dado": False, "mensagem": "Sem trades com os 2 horários registrados ainda."}
    vencedores = [t["duracao_minutos"] for t in linhas if t["saldo_operacao_reais"] > 0]
    perdedores = [t["duracao_minutos"] for t in linhas if t["saldo_operacao_reais"] < 0]
    if not vencedores or not perdedores:
        return {"tem_dado": False, "mensagem": "Amostra insuficiente pra comparar vencedores x perdedores ainda."}
    media_venc = sum(vencedores) / len(vencedores)
    media_perd = sum(perdedores) / len(perdedores)
    if media_perd > media_venc * 1.3:
        acao = (f"Perdas duram em média {media_perd:.0f} min contra {media_venc:.0f} min nos ganhos — "
                f"sinal de segurar trade perdedor esperando reverter. Considere um stop de tempo.")
        cor = "red"
    elif media_venc > media_perd * 1.3:
        acao = (f"Ganhos duram em média {media_venc:.0f} min contra {media_perd:.0f} min nas perdas — "
                f"padrão saudável (corta perda rápido, deixa ganho correr).")
        cor = "green"
    else:
        acao = f"Duração média parecida entre ganhos ({media_venc:.0f} min) e perdas ({media_perd:.0f} min) — sem sinal claro aqui."
        cor = "yellow"
    return {"tem_dado": True, "media_vencedores": media_venc, "media_perdedores": media_perd,
            "acao_texto": acao, "cor_acao": cor}


def avaliar_expectativa_risco_retorno(taxa_acerto: float | None, payoff: float | None) -> dict:
    """
    Posição do operador na matriz Risco×Retorno×Taxa de Acerto — mesmo
    espírito de `feedback_duracao_performance`/`feedback_progress_
    tracker`: veredito DINÂMICO calculado do dado real, nunca texto fixo.

    Referência de mercado: uma tabela LOSS/0x0/GAIN cruzando "Risco x
    Retorno" (ex: 4x1, 3x1, 2x1, 1x1, 1x2, 1x3, 1x4, 1x5) contra "Taxa de
    Acerto" (20% a 90%). A fronteira de equilíbrio de cada linha bate
    exatamente com a fórmula fechada de equilíbrio risco:retorno:

        taxa_equilibrio = risco / (risco + retorno)

    (ex: linha "4 x 1" → 4/(4+1) = 80% = exatamente onde a tabela marca
    0x0; linha "1 x 1" → 50%; linha "1 x 4" → 20%). Como `payoff` (ver
    `calcular_estatisticas`) já é "retorno por 1 unidade de risco" —
    |média ganho ÷ média perda| — normalizar risco=1 dá:

        taxa_equilibrio = 1 / (1 + payoff)

    Uso da fórmula fechada em vez de encaixar numa das 8 linhas fixas da
    tabela de referência é deliberado: dá a taxa de acerto (ou o payoff)
    EXATO necessário pra virar positivo, não só "está entre a linha 1x1 e
    a 1x2". Retorna `tem_dado=False` sem payoff calculável (precisa de
    ganhos E perdas registrados no período) — nunca inventa um payoff."""
    if taxa_acerto is None or payoff is None or payoff <= 0:
        return {"tem_dado": False,
                "mensagem": "Sem payoff calculável ainda (precisa de operações com ganho E com perda no período)."}

    taxa_equilibrio = 1.0 / (1.0 + payoff)
    # payoff_equilibrio: resolvendo taxa_acerto = 1/(1+payoff_equilibrio) pra
    # payoff_equilibrio -- bug real encontrado testando contra dado real
    # (2026-08-13): a primeira versão tinha essa fração invertida
    # (taxa/(1-taxa) em vez de (1-taxa)/taxa), recomendando REDUZIR o
    # payoff quando o operador precisava AUMENTAR — conferido de novo com
    # round-trip (taxa_equilibrio(payoff_equilibrio) tem que devolver a
    # taxa_acerto original).
    payoff_equilibrio = ((1.0 - taxa_acerto) / taxa_acerto) if taxa_acerto > 0.001 else None
    expectativa_r = taxa_acerto * payoff - (1.0 - taxa_acerto)
    folga_pp = (taxa_acerto - taxa_equilibrio) * 100.0

    if expectativa_r > 0.02:
        zona, cor = "positiva", "green"
        acao = (f"Taxa de acerto de {taxa_acerto * 100:.0f}% com payoff {payoff:.2f}:1 rende expectativa de "
                f"{expectativa_r:+.2f}R por trade — {folga_pp:+.0f} p.p. acima do equilíbrio "
                f"({taxa_equilibrio * 100:.0f}%). Faixa positiva, mantenha o gerenciamento atual.")
    elif expectativa_r < -0.02:
        zona, cor = "negativa", "red"
        complemento = (f" ou o payoff pra {payoff_equilibrio:.2f}:1 (mantendo a taxa de acerto)"
                       if payoff_equilibrio is not None else "")
        acao = (f"Taxa de acerto de {taxa_acerto * 100:.0f}% com payoff {payoff:.2f}:1 rende expectativa de "
                f"{expectativa_r:+.2f}R por trade — {abs(folga_pp):.0f} p.p. abaixo do equilíbrio. Pra virar "
                f"positivo: suba a taxa de acerto pra {taxa_equilibrio * 100:.0f}% (mantendo o payoff){complemento}.")
    else:
        zona, cor = "neutra", "yellow"
        acao = (f"Taxa de acerto de {taxa_acerto * 100:.0f}% com payoff {payoff:.2f}:1 está bem em cima do "
                f"equilíbrio ({taxa_equilibrio * 100:.0f}%) — expectativa perto de zero, qualquer piora pequena "
                f"empurra pra negativo.")

    return {
        "tem_dado": True, "zona": zona, "cor_acao": cor, "acao_texto": acao,
        "taxa_acerto": taxa_acerto, "payoff": payoff,
        "taxa_equilibrio": taxa_equilibrio, "payoff_equilibrio": payoff_equilibrio,
        "expectativa_r": expectativa_r, "folga_pp": folga_pp,
    }


# Grade visual Risco×Retorno×Taxa de Acerto (2026-08-21, pedido do Jesué
# depois de ver a 1ª versão: "você acabou repetindo alguns indicadores que
# já existiam no dashboard, e eu esperava uma representação gráfica,
# parecida com essa tabela que o professor mostrou" — a 1ª versão só
# mostrava a posição calculada em mini-stats de texto, repetindo Taxa de
# Acerto/Payoff que já têm card próprio no Dashboard/Diário). Réplica
# fiel da tabela de referência (8 razões de risco:retorno × 8 faixas de
# taxa de acerto, LOSS/0x0/GAIN, conferida célula a célula contra a
# fórmula fechada) — mas com a linha e a coluna REAIS do operador
# inseridas na posição ordenada certa entre as 8 canônicas de cada eixo,
# marcadas como destaque. Não é um ponto solto fora da grade: aparece
# exatamente onde ficaria se fosse mais uma linha/coluna da tabela
# original, e a célula onde as duas se cruzam é a posição real do
# operador agora.
_RAZOES_RISCO_RETORNO_CANONICAS = [(4, 1), (3, 1), (2, 1), (1, 1), (1, 2), (1, 3), (1, 4), (1, 5)]
_TAXAS_ACERTO_CANONICAS_PCT = [20, 30, 40, 50, 60, 70, 80, 90]
_TOLERANCIA_MERGE_PAYOFF = 0.02   # payoff real praticamente IGUAL a uma razão canônica não vira linha duplicada
_TOLERANCIA_MERGE_TAXA_PP = 0.5   # idem pra taxa de acerto (pontos percentuais)


def _estado_celula_risco_retorno(taxa_acerto: float, payoff: float) -> str:
    """'loss'/'0x0'/'gain' de 1 célula da grade — MESMA fórmula fechada de
    `avaliar_expectativa_risco_retorno` (taxa_equilibrio = 1/(1+payoff)),
    nunca uma tabela de valores fixos: cada célula é recalculada, então a
    grade inteira sai correta pra qualquer combinação, não só as 64
    conferidas manualmente contra a aula."""
    taxa_equilibrio = 1.0 / (1.0 + payoff)
    diff = taxa_acerto - taxa_equilibrio
    if abs(diff) < 0.001:
        return '0x0'
    return 'gain' if diff > 0 else 'loss'


def montar_grade_risco_retorno(taxa_acerto: float | None, payoff: float | None) -> dict | None:
    """Monta a grade completa pra render visual (réplica estilizada da
    tabela de referência) — `None` se não houver payoff calculável (mesmo
    critério de `avaliar_expectativa_risco_retorno`). Retorna
    `{'colunas': [{'label','taxa','destaque'}], 'linhas': [{'label',
    'payoff','destaque','celulas': [{'estado','destaque'}]}]}` — puro
    dado, sem nenhum componente Dash (cada front-end renderiza do seu
    jeito, mesmo padrão de `avaliar_expectativa_risco_retorno`).

    A linha/coluna REAL do operador é inserida ORDENADA entre as
    canônicas (nunca anexada no fim) — se o payoff/taxa real cair muito
    perto de uma razão/faixa já existente (ver `_TOLERANCIA_*`), funde
    nela (marca a canônica como destaque) em vez de duplicar uma
    linha/coluna quase idêntica lado a lado."""
    if taxa_acerto is None or payoff is None or payoff <= 0:
        return None

    linhas_base = [
        {'label': f'{r}x{s}', 'payoff': s / r, 'destaque': False}
        for r, s in _RAZOES_RISCO_RETORNO_CANONICAS
    ]
    mais_proxima = min(linhas_base, key=lambda l: abs(payoff - l['payoff']))
    if abs(payoff - mais_proxima['payoff']) < _TOLERANCIA_MERGE_PAYOFF:
        mais_proxima['destaque'] = True
    else:
        linhas_base.append({'label': f'{payoff:.2f}:1', 'payoff': payoff, 'destaque': True})
    linhas_base.sort(key=lambda l: l['payoff'])

    colunas_base = [
        {'label': f'{c}%', 'taxa': c / 100.0, 'destaque': False}
        for c in _TAXAS_ACERTO_CANONICAS_PCT
    ]
    taxa_pct = taxa_acerto * 100.0
    mais_proxima_col = min(colunas_base, key=lambda c: abs(taxa_pct - c['taxa'] * 100.0))
    if abs(taxa_pct - mais_proxima_col['taxa'] * 100.0) < _TOLERANCIA_MERGE_TAXA_PP:
        mais_proxima_col['destaque'] = True
    else:
        rotulo_taxa = f'{taxa_pct:.0f}%' if abs(taxa_pct - round(taxa_pct)) < 0.05 else f'{taxa_pct:.1f}%'
        colunas_base.append({'label': rotulo_taxa, 'taxa': taxa_acerto, 'destaque': True})
    colunas_base.sort(key=lambda c: c['taxa'])

    linhas = []
    for linha in linhas_base:
        celulas = [
            {'estado': _estado_celula_risco_retorno(coluna['taxa'], linha['payoff']),
             'destaque': linha['destaque'] and coluna['destaque']}
            for coluna in colunas_base
        ]
        linhas.append({'label': linha['label'], 'destaque': linha['destaque'], 'celulas': celulas})

    return {'colunas': colunas_base, 'linhas': linhas}


# Caps do Anticovardia Score (item F, redesenho TradeZella) — primeiro
# palpite, mesmo espírito de SCORE_CAP_*/SCORE_PESO_* acima: ajustar depois
# de ver o número real na tela. CAP_DRAWDOWN é em R$ FIXO, não em % do pico
# de saldo acumulado — `calcular_estatisticas` já abandonou drawdown em %
# de propósito (comentário logo abaixo de `pico_corrente` nesta função:
# o pico inicial da série é pequeno, drawdown/pico explode sem sentido,
# ex: -1185%, porque o projeto não rastreia saldo de conta, só P&L
# acumulado a partir de zero). Repetir esse erro aqui reintroduziria o
# mesmo bug já corrigido — por isso um cap em R$ absoluto, calibrado contra
# o maior drawdown histórico real da base (R$ -1.152,00 em 2026-07-30).
ANTICOVARDIA_CAP_RECOVERY = 5.0
ANTICOVARDIA_CAP_DRAWDOWN_REAIS = 1500.0


def calcular_anticovardia_score(df: pd.DataFrame | None = None) -> dict:
    """Anticovardia Score (item F, redesenho TradeZella — nome trocado do
    "Zella Score" original) — 0-100 combinando 6 eixos EM NÍVEL DE CONTA
    (não por estratégia, como `calcular_score_confiabilidade`): Win Rate,
    Profit Factor, Avg Win/Loss, Recovery Factor, Max Drawdown,
    Consistency. Pesos iguais (1/6 cada), mesmo espírito do score por
    estratégia.

    NÃO inclui "disciplina/aderência a regras" — mesma razão documentada em
    `calcular_score_confiabilidade`: não há Playbook/regra formal
    cadastrada ainda, fabricar esse componente sem dado real seria pior que
    omiti-lo. O radar real do TradeZella (`image1.png` do docx de
    referência) usa "Recovery Factor" no lugar, não disciplina — os 6 eixos
    aqui batem com essa referência visual, não com a descrição textual
    genérica do produto.

    Retorna `{'score': float|None, 'eixos': {nome: valor_0_a_100}}` —
    `score=None` só quando não há nenhum trade real (`num_operacoes == 0`).
    """
    stats = calcular_estatisticas(df=df)
    if stats["num_operacoes"] == 0:
        return {"score": None, "eixos": {}}

    win_rate = stats["taxa_acerto"] * 100

    profit_factor = stats["profit_factor"]
    eixo_profit_factor = min((profit_factor or SCORE_CAP_PROFIT_FACTOR) / SCORE_CAP_PROFIT_FACTOR, 1.0) * 100

    payoff = stats["payoff"]
    eixo_avg_win_loss = min((payoff or SCORE_CAP_PAYOFF) / SCORE_CAP_PAYOFF, 1.0) * 100

    drawdown = abs(stats["drawdown_maximo_reais"])
    recovery_factor = stats["fator_recuperacao"] or 0.0
    eixo_recovery = min(max(recovery_factor, 0.0) / ANTICOVARDIA_CAP_RECOVERY, 1.0) * 100

    eixo_drawdown = 100.0 - min(drawdown / ANTICOVARDIA_CAP_DRAWDOWN_REAIS * 100, 100.0)

    por_dia = stats["por_dia"]
    dias_operados = len(por_dia)
    dias_positivos = sum(1 for v in por_dia.values() if v["saldo"] > 0)
    eixo_consistencia = (dias_positivos / dias_operados * 100) if dias_operados else 0.0

    eixos = {
        "win_rate": win_rate,
        "profit_factor": eixo_profit_factor,
        "avg_win_loss": eixo_avg_win_loss,
        "recovery_factor": eixo_recovery,
        "max_drawdown": eixo_drawdown,
        "consistencia": eixo_consistencia,
    }
    score = sum(eixos.values()) / len(eixos)
    return {"score": score, "eixos": eixos}


# Limiares do "nível" visual no rodapé do menu lateral (item 1 do upgrade
# de 2026-08-04, "upgrade geral parte 1.docx") — Starter/Pro/Black/
# Platinum, cruzando dias de uso (desde `config_operacional.garantir_
# primeiro_uso`) e quantidade de trades reais. É "capricho visual"
# (pedido explícito do Jesué, sem sistema de login de verdade ainda) —
# limiares são um primeiro palpite, revisáveis depois de ver na tela,
# mesmo espírito de ANTICOVARDIA_CAP_*/SCORE_CAP_* acima.
NIVEL_CAP_TRADES = {"starter": 0, "pro": 50, "black": 150, "platinum": 300}
NIVEL_CAP_DIAS = {"starter": 0, "pro": 14, "black": 45, "platinum": 90}
_NIVEL_ORDEM = ["platinum", "black", "pro", "starter"]
_NIVEL_ROTULO = {"starter": "Starter", "pro": "Pro", "black": "Black", "platinum": "Platinum"}


def nivel_conta(dias_de_uso: int, n_trades: int) -> dict:
    """Tier visual (Starter/Pro/Black/Platinum) — sobe de nível quando AMBOS
    os limiares (dias de uso E nº de trades) do próximo nível são batidos,
    não só um dos dois (evita subir de nível só por tempo passado sem
    operar, ou só por volume de trade num único dia)."""
    for chave in _NIVEL_ORDEM:
        if dias_de_uso >= NIVEL_CAP_DIAS[chave] and n_trades >= NIVEL_CAP_TRADES[chave]:
            return {"chave": chave, "rotulo": _NIVEL_ROTULO[chave]}
    return {"chave": "starter", "rotulo": _NIVEL_ROTULO["starter"]}


# -----------------------------------------------------------------------------
# PLAYBOOK — SCORE DE ADERÊNCIA (2026-08-02). Substitui `_score_qualidade_setup`
# (aderência a traçado de S/R) como fonte da coluna "Score" do Histórico —
# aderência a traçado continua existindo/rodando (`avaliar_aderencia_tracados`),
# só deixou de contar pra qualidade do trade: virou dado de bastidores pro
# Quant Lab/backtesting/treino do motor de price action.
# -----------------------------------------------------------------------------

PLAYBOOK_PESO_CHECKLIST_PRETRADE = 0.30
PLAYBOOK_PESO_CHECKLIST_ESTRATEGIA = 0.30
PLAYBOOK_PESO_RISCO = 0.25
PLAYBOOK_PESO_COACHING_CHECKIN = 0.15

TRADESCORE_PESO_ANTICOVARDIA = 0.5
TRADESCORE_PESO_PLAYBOOK = 0.5


def _pct_checklist(marcados, total) -> float | None:
    """None se total for None/0/NaN (checklist inexistente nesse trade —
    trade anterior a esta feature, ou nenhuma estratégia/checklist
    resolvida). Nunca fabrica dado que falta."""
    if total is None or (isinstance(total, float) and math.isnan(total)) or not total:
        return None
    marcados = marcados if isinstance(marcados, (list, tuple)) else []
    return min(len(marcados) / total, 1.0) * 100


def calcular_playbook_adherence_trade(trade: dict) -> dict:
    """Aderência ao Playbook de UM trade, 0-100. Combina os 4 componentes
    (checklist pré-trade do dia, checklist da estratégia, gerenciamento de
    risco seguido, check-in de coaching feito) com os pesos `PLAYBOOK_PESO_*`,
    mas RENORMALIZA entre os componentes disponíveis quando algum é `None`
    (nunca fabrica dado que falta, nunca zera o score todo por 1 componente
    ausente). `adherence=None` só quando os 4 estiverem ausentes.
    Retorna `{'adherence': float|None, 'componentes': {chave: float|None}}`."""
    componentes = {
        "checklist_pretrade": _pct_checklist(
            trade.get("checklist_pretrade_marcados_dia"), trade.get("checklist_pretrade_total_dia")),
        "checklist_estrategia": _pct_checklist(
            trade.get("checklist_estrategia_marcados"), trade.get("checklist_estrategia_total")),
        "risco": (100.0 if trade.get("risco_gerenciamento_seguido") is True else
                  0.0 if trade.get("risco_gerenciamento_seguido") is False else None),
        "coaching_checkin": (100.0 if trade.get("coaching_checkin_feito") is True else
                              0.0 if trade.get("coaching_checkin_feito") is False else None),
    }
    pesos = {
        "checklist_pretrade": PLAYBOOK_PESO_CHECKLIST_PRETRADE,
        "checklist_estrategia": PLAYBOOK_PESO_CHECKLIST_ESTRATEGIA,
        "risco": PLAYBOOK_PESO_RISCO,
        "coaching_checkin": PLAYBOOK_PESO_COACHING_CHECKIN,
    }
    disponiveis = {k: v for k, v in componentes.items() if v is not None}
    if not disponiveis:
        return {"adherence": None, "componentes": componentes}
    peso_total = sum(pesos[k] for k in disponiveis)
    adherence = sum(v * pesos[k] for k, v in disponiveis.items()) / peso_total
    return {"adherence": adherence, "componentes": componentes}


def calcular_trade_score(trade: dict, anticovardia_score_atual: float | None = None) -> float | None:
    """Nova fonte da coluna 'Score' do Histórico — 0.5 * Anticovardia Score
    (nível de conta, valor ATUAL passado por `anticovardia_score_atual`,
    tipicamente `calcular_anticovardia_score()['score']` calculado 1x fora
    de um loop de linhas, nunca recalculado retroativamente por trade) +
    0.5 * Aderência ao Playbook (nível do trade). Se só 1 lado existir, usa
    só ele; `None` se os dois forem `None`."""
    adherence = calcular_playbook_adherence_trade(trade)["adherence"]
    if anticovardia_score_atual is None and adherence is None:
        return None
    if anticovardia_score_atual is None:
        return adherence
    if adherence is None:
        return anticovardia_score_atual
    return anticovardia_score_atual * TRADESCORE_PESO_ANTICOVARDIA + adherence * TRADESCORE_PESO_PLAYBOOK


def calcular_discipline_score(df: pd.DataFrame | None = None, dias: int | None = None) -> dict:
    """'Pontos de Disciplina' — métrica AGREGADA (não é o TradeScore: aquele
    mede 1 trade, este mede o hábito ao longo de um período). Média de
    `calcular_playbook_adherence_trade()` sobre os trades reais do período
    (todos, se `dias=None`). Retorna `{'score': float|None, 'eixos': {...}}`
    — MESMO formato de `calcular_anticovardia_score`, de propósito, pra
    reaproveitar o layout de card/radar já existente."""
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)] if "is_simulated" in df.columns else df
    if dias is not None and not reais.empty:
        limite = pd.Timestamp.now().normalize() - pd.Timedelta(days=dias)
        reais = reais[pd.to_datetime(reais["data_op"]) >= limite]
    if reais.empty:
        return {"score": None, "eixos": {}}

    resultados = [calcular_playbook_adherence_trade(linha.to_dict()) for _, linha in reais.iterrows()]
    chaves = ["checklist_pretrade", "checklist_estrategia", "risco", "coaching_checkin"]
    eixos = {}
    for chave in chaves:
        valores = [r["componentes"][chave] for r in resultados if r["componentes"][chave] is not None]
        if valores:
            eixos[chave] = sum(valores) / len(valores)
    adherencias = [r["adherence"] for r in resultados if r["adherence"] is not None]
    score = sum(adherencias) / len(adherencias) if adherencias else None
    return {"score": score, "eixos": eixos}


def _agrupar_soma_contagem(df: pd.DataFrame, coluna: str, coluna_valor: str = "saldo_operacao_reais") -> dict:
    """`{valor_da_coluna: {'n': contagem, 'saldo': soma de `coluna_valor`}}`, ordenado por saldo desc."""
    agrupado = df.groupby(coluna)[coluna_valor].agg(["count", "sum"])
    agrupado = agrupado.sort_values("sum", ascending=False)
    return {
        str(indice): {"n": int(linha["count"]), "saldo": float(linha["sum"])}
        for indice, linha in agrupado.iterrows()
    }


def calcular_estatisticas(
    df: pd.DataFrame | None = None,
    ano: int | None = None,
    mes: int | None = None,
    ativos: list[str] | None = None,
    is_simulated: bool = False,
    incluir_simulados: bool = False,
    id_carteira: int | None = None,
) -> dict:
    """
    Estatísticas agregadas equivalentes à aba "Dashboard" da planilha
    original — win rate, payoff, expectância matemática, sequências,
    breakdowns por ativo/janela/sala/estratégia, evolução de saldo. Por
    padrão (`is_simulated=False`), trades simulados são SEMPRE excluídos,
    mesmo critério da planilha (`COUNTIFS(...,"<>Simulador")`) —
    estatística real de performance não deve incluir prática/replay.

    `is_simulated=True` ("Modo simulador", 2026-08-13 — toggle na aba
    Estatísticas do Dashboard, espelhando o do Histórico do Diário)
    INVERTE o filtro pra mostrar só os trades simulados isolados (hoje:
    treino NinjaTrader/Sim101 pra aprovação Apex + legado do import XLSM)
    — nunca uma mistura real+simulado no mesmo número.

    `incluir_simulados=True` (2026-08-21, toggle "Real + Simulador" do
    módulo Estratégias) é um eixo DIFERENTE do `is_simulated` acima — em
    vez de trocar QUAL grupo aparece (real xor simulado), inclui os DOIS
    juntos no mesmo agregado (ignora `is_simulated` quando `True`). Único
    lugar hoje que pede essa mistura de propósito: a análise de
    confiabilidade por estratégia se beneficia de mais amostra, e o
    Jesué decide explicitamente se quer incluir prática/treino ali.

    `ano`/`mes` filtram `data_op` antes de agregar (usado pelo seletor de
    mês do calendário e pelo toggle "Ano Corrente" da aba Estatísticas).
    Sem os dois, o cálculo é sobre o histórico inteiro (comportamento
    anterior, preservado).

    `ativos` (Fase 4 da integração cTrader — 2026-08-06; generalizado de um
    único ativo pra uma LISTA no mesmo dia, pedido do Jesué: seletor de
    ativo virou multi-select com checkbox) filtra pra qualquer subconjunto.
    A moeda da agregação é decidida pelo subconjunto:
    - Vazio/`None` ("Todos") ou uma mistura de ativos BRL+USD (ex:
      WIN+XAUUSD junto): cai no consolidado de sempre, tudo em BRL via
      `saldo_operacao_reais` (já homogêneo entre ativos — conversão travada
      no momento de cada trade, ver `converter_usd_para_reais`).
    - Um único ativo, ou vários do MESMO lado (ex: WIN+WDO, ou
      XAUUSD+EURUSD): agrega direto na moeda nativa deles (`saldo_operacao_
      usd` pro lado USD), sem passar pela conversão — mais preciso que cair
      no consolidado quando não precisa.
    Em qualquer um dos casos, `saldo_usd_nativo`/`saldo_brl_nativo` (soma
    nativa de cada lado, sempre calculada) deixam a quebra visível pra quem
    renderiza, mesmo quando o resultado principal já está em BRL.

    Se `df` não for passado, carrega o diário inteiro via `listar_trades()`.

    `id_carteira` (Item C do pacote de vitórias rápidas vs. KTrader,
    2026-08-21) só alimenta `risco_retorno_minimo` no retorno — a meta de
    R:R CADASTRADA na carteira (`contas_ativos.COLUNAS_CARTEIRAS`), não uma
    média calculada. Comparado contra `media_r_win`/`media_r_loss`
    (R EXECUTADO real, via `r_multiple_trade` por trade) — mesmo trio de
    números que a KTrader mostra no card "Risco Retorno".
    """
    if df is None:
        df = listar_trades()

    reais = df.copy() if incluir_simulados else df[df["is_simulated"].astype(bool) == is_simulated].copy()

    if ano is not None or mes is not None:
        data_op_dt = pd.to_datetime(reais["data_op"], errors="coerce")
        mascara = pd.Series(True, index=reais.index)
        if ano is not None:
            mascara &= data_op_dt.dt.year == ano
        if mes is not None:
            mascara &= data_op_dt.dt.month == mes
        reais = reais[mascara]

    moeda = "BRL"
    if ativos:
        reais = reais[reais["ativo"].isin(ativos)]
        moedas_selecionadas = {cfg.MOEDA_ATIVO.get(a, "BRL") for a in ativos}
        if len(moedas_selecionadas) == 1:
            moeda = moedas_selecionadas.pop()
        # len > 1 (mistura BRL+USD) mantém moeda="BRL" (consolidado) de propósito.
    col_valor = "saldo_operacao_usd" if moeda == "USD" else "saldo_operacao_reais"

    # BUG REAL corrigido 2026-08-23 (Jesué: calendário filtrado pela
    # Carteira "Tradeify" mostrava trade de dias ANTES da conta Tradeify
    # existir) — `ativos` sozinho não basta quando 2 Contas da MESMA
    # corretora compartilham o mesmo instrumento (Sim101/treino e
    # Tradeify, ambas "MNQ 09-26"): filtrar só por ativo devolve as duas
    # misturadas. Exclui aqui um trade cujo `id_conta_origem` é CONHECIDO
    # e DIFERENTE da conta desta carteira — nunca exclui um trade com
    # origem desconhecida (`None`/NaN, ex: qualquer trade anterior a este
    # campo existir), então carteiras sem ambiguidade real (hoje: B3/
    # Forex, cada uma com ativos exclusivos) continuam se comportando
    # exatamente como antes.
    linha_carteira = None
    if id_carteira is not None:
        carteiras_df = contas_ativos.listar_carteiras(somente_ativas=False)
        candidatas = carteiras_df[carteiras_df["id"] == id_carteira]
        if not candidatas.empty:
            linha_carteira = candidatas.iloc[0]
            conta_id_carteira = linha_carteira.get("conta_id")
            if pd.notna(conta_id_carteira) and "id_conta_origem" in reais.columns:
                mask_outra_conta = reais["id_conta_origem"].notna() & (reais["id_conta_origem"] != conta_id_carteira)
                reais = reais[~mask_outra_conta]

    # Auto-cadastro de ativo (2026-08-15) — trade num ativo ainda
    # pendente_revisao tem saldo_operacao_reais/usd = None (ver
    # finalizar_posicao). Excluído inteiro daqui, não só da soma: um None
    # no meio da série faria `cumsum()` (evolução de saldo) propagar NaN
    # pro resto do gráfico a partir dali. Volta a contar normalmente
    # depois que o Jesué aprovar o ativo (`recalcular_trades_ativo_
    # aprovado` zera a flag).
    if "ativo_pendente_revisao" in reais.columns:
        reais = reais[reais["ativo_pendente_revisao"] != True]  # noqa: E712

    # Quebra nativa USD/BRL (2026-08-06, pedido do Jesué pra visão "Todos os
    # Ativos": ver o saldo USD puro, o saldo BRL puro (WIN/WDO/BIT) e a soma
    # consolidada em R$ lado a lado — não só o consolidado sozinho). Sempre
    # calculada, mesmo com `ativo` filtrado pra um único ativo (aí um dos
    # dois lados fica trivialmente zero, sem problema).
    mask_usd_nativo = reais["ativo"].map(cfg.MOEDA_ATIVO) == "USD"
    tem_usd_nativo = bool(mask_usd_nativo.any())
    saldo_usd_nativo = float(reais.loc[mask_usd_nativo, "saldo_operacao_usd"].sum())
    saldo_brl_nativo = float(reais.loc[~mask_usd_nativo, "saldo_operacao_reais"].sum())

    n = len(reais)

    # Item C do pacote de vitórias rápidas vs. KTrader (2026-08-21) — a meta
    # de R:R é lida do CADASTRO da carteira, nunca calculada; independe de
    # `n` (uma carteira sem trade nenhum ainda mostra sua meta cadastrada).
    risco_retorno_minimo = None
    if linha_carteira is not None:
        valor_rr = linha_carteira.get("risco_retorno_minimo")
        risco_retorno_minimo = float(valor_rr) if pd.notna(valor_rr) else None

    vazio = {
        "num_operacoes": 0, "saldo_total": 0.0, "max_gain": 0.0, "max_loss": 0.0,
        "ganho_total": 0.0, "perda_total": 0.0,
        "taxa_acerto": 0.0, "payoff": None, "profit_factor": None, "expectativa": 0.0,
        "media_ganho_reais": 0.0, "media_perda_reais": 0.0,
        "n_win": 0, "n_loss": 0, "n_breakeven": 0,
        "maior_sequencia_win": 0, "maior_sequencia_loss": 0,
        "por_ativo": {}, "por_janela": {}, "por_sala": {}, "por_estrategia": {},
        "por_tags_setup_erro": {}, "por_dia": {}, "por_mes": {}, "por_ano": {},
        "drawdown_maximo_reais": 0.0, "fator_recuperacao": None,
        "evolucao_data": [], "evolucao_saldo_acumulado": [],
        "moeda": moeda,
        "saldo_usd_nativo": saldo_usd_nativo, "saldo_brl_nativo": saldo_brl_nativo,
        "tem_usd_nativo": tem_usd_nativo,
        "media_r_win": None, "media_r_loss": None, "risco_retorno_minimo": risco_retorno_minimo,
        "n_saida_antecipada": 0, "pct_saida_antecipada": 0.0,
        "media_pct_alvo_capturado": None, "media_pct_stop_evitado": None,
    }
    if n == 0:
        return vazio

    reais = reais.sort_values("data_op")
    saldo = reais[col_valor].astype(float)

    vencedoras = reais[saldo > 0]
    perdedoras = reais[saldo < 0]

    n_win = len(vencedoras)
    n_loss = len(perdedoras)
    n_be = n - n_win - n_loss

    taxa_acerto = n_win / n
    media_ganho = float(vencedoras[col_valor].mean()) if n_win else 0.0
    media_perda = float(perdedoras[col_valor].mean()) if n_loss else 0.0
    payoff = abs(media_ganho / media_perda) if media_perda else None
    soma_ganhos = float(vencedoras[col_valor].sum()) if n_win else 0.0
    soma_perdas = float(perdedoras[col_valor].sum()) if n_loss else 0.0
    profit_factor = abs(soma_ganhos / soma_perdas) if soma_perdas else None

    # Item C do pacote de vitórias rápidas vs. KTrader (2026-08-21) — R
    # EXECUTADO real (não digitado, calculado de `resultado_pontos`/
    # `stop_pontos` via `r_multiple_trade`), separado por vitória/derrota
    # igual ao "RR Win"/"RR Loss" da KTrader. `.dropna()` explícito, nunca
    # 0 — falta stop_pontos em ~30% da base (ver docstring de
    # `r_multiple_trade`), tratar como 0 derrubaria a média artificialmente.
    r_vencedoras = vencedoras.apply(r_multiple_trade, axis=1).dropna() if n_win else pd.Series(dtype=float)
    r_perdedoras = perdedoras.apply(r_multiple_trade, axis=1).dropna() if n_loss else pd.Series(dtype=float)
    media_r_win = float(r_vencedoras.mean()) if len(r_vencedoras) else None
    media_r_loss = float(r_perdedoras.mean()) if len(r_perdedoras) else None
    expectativa = taxa_acerto * media_ganho + (1 - taxa_acerto) * media_perda

    # Item G da Fase 2 vs. KTrader (2026-08-24) — "Abortou o Plano": saída
    # manual (não bateu stop/alvo, não foi breakeven), medida por resultado
    # real, não por checklist de processo (ver `avaliou_saida_antecipada`).
    # Filtro explícito (não `.dropna()`) — a Series é de dict|None, evita
    # depender de como `isna()` trataria objetos não-escalares.
    saidas_antecipadas = [d for d in reais.apply(avaliou_saida_antecipada, axis=1) if d is not None]
    n_saida_antecipada = len(saidas_antecipadas)
    pct_saida_antecipada = (n_saida_antecipada / n) if n else 0.0
    pcts_a_favor = [d["pct_capturado"] for d in saidas_antecipadas if d["a_favor"]]
    pcts_contra = [d["pct_capturado"] for d in saidas_antecipadas if not d["a_favor"]]
    media_pct_alvo_capturado = float(pd.Series(pcts_a_favor).mean()) if pcts_a_favor else None
    media_pct_stop_evitado = float(pd.Series(pcts_contra).mean()) if pcts_contra else None

    sinais = saldo.apply(lambda v: 1 if v > 0 else (-1 if v < 0 else 0))

    tags_explodidas = reais.explode("estrategia_tags")
    tags_explodidas = tags_explodidas[tags_explodidas["estrategia_tags"].notna()]

    tags_erro_explodidas = reais.explode("tags_setup_erro")
    tags_erro_explodidas = tags_erro_explodidas[tags_erro_explodidas["tags_setup_erro"].notna()]

    data_op_dt_agrupamento = pd.to_datetime(reais["data_op"], errors="coerce")
    reais["mes_op"] = data_op_dt_agrupamento.dt.strftime("%Y-%m")
    reais["ano_op"] = data_op_dt_agrupamento.dt.strftime("%Y")

    evolucao = reais[["data_op", col_valor]].copy()
    evolucao["saldo_acumulado"] = evolucao[col_valor].astype(float).cumsum()

    # Drawdown máximo pico-vale em R$, não em % (desvio deliberado do plano
    # original, que seguia a definição textual do Zella Score). Testado
    # contra o parquet real: a versão em % explode pra valores sem sentido
    # (ex: -1185%) porque o "pico" nos primeiros dias da série é um saldo
    # acumulado pequeno (dezenas de R$), e o TradeZella só consegue expressar
    # essa métrica em % porque eles têm saldo de CONTA sincronizado do
    # corretor como denominador — este projeto não rastreia capital/conta,
    # só P&L acumulado a partir de zero. R$ é robusto a isso e já é a
    # unidade de todo o resto do dict (saldo_total/max_gain/max_loss).
    pico_corrente = evolucao["saldo_acumulado"].cummax()
    drawdown_maximo_reais = float((evolucao["saldo_acumulado"] - pico_corrente).min())
    # Fator de Recuperação = saldo total / |drawdown máximo| — quantas
    # vezes o lucro líquido "paga" o pior tombo da conta (usado como um
    # dos 6 eixos do Anticovardia Score, mas também exposto cru aqui pra
    # aparecer no dashboard, não só normalizado 0-100 no radar).
    fator_recuperacao = (float(saldo.sum()) / abs(drawdown_maximo_reais)) if drawdown_maximo_reais else None

    return {
        "num_operacoes": n,
        "saldo_total": float(saldo.sum()),
        "max_gain": float(saldo.max()),
        "max_loss": float(saldo.min()),
        # Ganho Total / Perda Total (2026-07-30, pedido do Jesué: "está
        # faltando"): soma de TODOS os trades vencedores/perdedores, distinto
        # de max_gain/max_loss (o melhor/pior trade ÚNICO). saldo_total já
        # existia, mas sem os dois lados separados não dá pra ver, por
        # exemplo, se o total positivo é grande e os losses é que destroem —
        # ou o contrário.
        "ganho_total": float(vencedoras[col_valor].sum()) if n_win else 0.0,
        "perda_total": float(perdedoras[col_valor].sum()) if n_loss else 0.0,
        "taxa_acerto": taxa_acerto,
        "payoff": payoff,
        "profit_factor": profit_factor,
        "expectativa": expectativa,
        "media_ganho_reais": media_ganho, "media_perda_reais": media_perda,
        "n_win": n_win, "n_loss": n_loss, "n_breakeven": n_be,
        "maior_sequencia_win": _maior_sequencia(sinais, 1),
        "maior_sequencia_loss": _maior_sequencia(sinais, -1),
        "por_ativo": _agrupar_soma_contagem(reais, "ativo", col_valor),
        "por_janela": _agrupar_soma_contagem(reais, "janela_pregao", col_valor),
        "por_sala": _agrupar_soma_contagem(reais, "sala_analise", col_valor),
        "por_estrategia": _agrupar_soma_contagem(tags_explodidas, "estrategia_tags", col_valor),
        "por_tags_setup_erro": _agrupar_soma_contagem(tags_erro_explodidas, "tags_setup_erro", col_valor),
        "por_dia": _agrupar_soma_contagem(reais, "data_op", col_valor),
        "por_mes": _agrupar_soma_contagem(reais, "mes_op", col_valor),
        "por_ano": _agrupar_soma_contagem(reais, "ano_op", col_valor),
        "drawdown_maximo_reais": drawdown_maximo_reais,
        "fator_recuperacao": fator_recuperacao,
        "evolucao_data": evolucao["data_op"].astype(str).tolist(),
        "evolucao_saldo_acumulado": evolucao["saldo_acumulado"].tolist(),
        "moeda": moeda,
        "saldo_usd_nativo": saldo_usd_nativo, "saldo_brl_nativo": saldo_brl_nativo,
        "tem_usd_nativo": tem_usd_nativo,
        "media_r_win": media_r_win, "media_r_loss": media_r_loss,
        "risco_retorno_minimo": risco_retorno_minimo,
        "n_saida_antecipada": n_saida_antecipada, "pct_saida_antecipada": pct_saida_antecipada,
        "media_pct_alvo_capturado": media_pct_alvo_capturado, "media_pct_stop_evitado": media_pct_stop_evitado,
    }


# Pesos/caps de `calcular_score_confiabilidade` — primeiro palpite (pesos
# iguais entre os 4 componentes, caps de payoff/profit_factor em 2.5),
# mesmo espírito das constantes ADERENCIA_SR_ATR_* acima: ajustar depois
# de conferir os setups com amostra real contra o que Jesué já sabe
# empiricamente sobre cada um.
SCORE_MIN_AMOSTRA = 10
SCORE_PESO_TAXA_ACERTO = 0.25
SCORE_PESO_PAYOFF = 0.25
SCORE_PESO_PROFIT_FACTOR = 0.25
SCORE_PESO_CONSISTENCIA = 0.25
SCORE_CAP_PAYOFF = 2.5
SCORE_CAP_PROFIT_FACTOR = 2.5


def _tags_para_pontuar() -> list[str]:
    """Vocabulário que o Score de Confiabilidade percorre.

    BUG REAL corrigido em 2026-07-30: isto era `ESTRATEGIA_TAGS_CANONICAS`
    — a lista de BOOTSTRAP, congelada no código, usada só pra semear a
    tabela de estratégias na primeira execução. Como o cadastro é editável
    desde então (criar/desativar pela aba Estratégias), as duas listas
    divergiram: "Score de Confiabilidade" mostrava o vocabulário velho e
    "Por Estratégia" mostrava o cadastro, com nomes diferentes para os
    mesmos trades — exatamente a discordância entre painéis que o Jesué
    reportou. Depois da reclassificação de 2026-07-30 seria pior ainda: a
    tabela de score listaria 15 slugs todos com n=0.

    Fonte da verdade agora é o cadastro ATIVO, mais qualquer slug que
    apareça nos trades (para nunca esconder resultado de um setup que foi
    desativado depois de já ter sido usado).
    """
    ativas = [str(s) for s in listar_estrategias()["slug"]]
    return ativas


def calcular_score_confiabilidade(df: pd.DataFrame | None = None, min_amostra: int = SCORE_MIN_AMOSTRA,
                                   incluir_simulados: bool = False) -> dict:
    """
    Score de Confiabilidade 0-100 por `estrategia_tags` (não por conta
    inteira, como o Zella Score original que inspirou isso — ver
    `analise-tradezella-para-super-quant.md` seção 3). Combina taxa de
    acerto, payoff, profit factor e um proxy de consistência (maior
    sequência de perdas relativa à amostra), em peso igual.

    Setups com `n < min_amostra` voltam com `score=None` e
    `amostra_suficiente=False` — os números brutos aparecem mesmo assim
    (referência), só o score não é calculado. Com o volume atual de
    trades, isso é a maioria dos casos, não uma borda rara.

    NÃO inclui "disciplina/aderência a regras" (6º componente do Zella
    Score original) — não há Playbook/regra formal cadastrada ainda,
    fabricar esse componente sem dado real seria pior que omiti-lo.

    Por padrão (`incluir_simulados=False`) só conta trades REAIS — nunca
    contou simulado antes disso ser configurável (2026-08-21, pedido do
    Jesué: "verifique se está contabilizando todos os trades... coloque
    um toggle"). `incluir_simulados=True` inclui real+simulado JUNTOS no
    mesmo cálculo (mais amostra, não uma troca de grupo como o toggle
    "Modo Simulador" do resto do app — ver docstring de `calcular_
    estatisticas`)."""
    if df is None:
        df = listar_trades()
    reais = df.copy() if incluir_simulados else df[~df["is_simulated"].astype(bool)].copy()
    reais = reais.sort_values("data_op")
    tags_explodidas = reais.explode("estrategia_tags")
    tags_explodidas = tags_explodidas[tags_explodidas["estrategia_tags"].notna()]

    # Slug usado em algum trade mas já desativado no cadastro continua
    # aparecendo — esconder resultado real seria pior que uma linha a mais.
    usadas = {str(t) for t in tags_explodidas["estrategia_tags"].unique()}
    vocabulario = list(dict.fromkeys(_tags_para_pontuar() + sorted(usadas)))

    resultado = {}
    for tag in vocabulario:
        subset = tags_explodidas[tags_explodidas["estrategia_tags"] == tag]
        n = len(subset)
        if n == 0:
            resultado[tag] = {
                "n": 0, "taxa_acerto": None, "payoff": None, "profit_factor": None,
                "maior_sequencia_loss": 0, "score": None, "amostra_suficiente": False,
            }
            continue

        saldo = subset["saldo_operacao_reais"].astype(float)
        vencedoras = saldo[saldo > 0]
        perdedoras = saldo[saldo < 0]
        n_win = len(vencedoras)
        n_loss = len(perdedoras)

        taxa_acerto = n_win / n
        media_ganho = float(vencedoras.mean()) if n_win else 0.0
        media_perda = float(perdedoras.mean()) if n_loss else 0.0
        payoff = abs(media_ganho / media_perda) if media_perda else None
        soma_ganhos = float(vencedoras.sum())
        soma_perdas = float(perdedoras.sum())
        profit_factor = abs(soma_ganhos / soma_perdas) if soma_perdas else None

        sinais = saldo.apply(lambda v: 1 if v > 0 else (-1 if v < 0 else 0))
        maior_sequencia_loss = _maior_sequencia(sinais, -1)

        amostra_suficiente = n >= min_amostra
        score = None
        if amostra_suficiente:
            comp_taxa_acerto = taxa_acerto * 100
            comp_payoff = min((payoff or SCORE_CAP_PAYOFF) / SCORE_CAP_PAYOFF, 1.0) * 100
            comp_profit_factor = min((profit_factor or SCORE_CAP_PROFIT_FACTOR) / SCORE_CAP_PROFIT_FACTOR, 1.0) * 100
            comp_consistencia = (1 - maior_sequencia_loss / n) * 100
            score = (
                comp_taxa_acerto * SCORE_PESO_TAXA_ACERTO
                + comp_payoff * SCORE_PESO_PAYOFF
                + comp_profit_factor * SCORE_PESO_PROFIT_FACTOR
                + comp_consistencia * SCORE_PESO_CONSISTENCIA
            )

        resultado[tag] = {
            "n": n, "taxa_acerto": taxa_acerto, "payoff": payoff, "profit_factor": profit_factor,
            "maior_sequencia_loss": maior_sequencia_loss, "score": score,
            "amostra_suficiente": amostra_suficiente,
        }
    return resultado


def detalhe_dias_calendario(df: pd.DataFrame | None = None, ano: int | None = None,
                             mes: int | None = None, ativos: list[str] | None = None,
                             is_simulated: bool = False, id_carteira: int | None = None) -> dict:
    """Detalhe por dia pro calendário configurável (item F, fase 4,
    `spec_redesenho_tradezella.md`) — além do saldo que `calcular_estatisticas
    ()['por_dia']` já dá, calcula R-multiple médio do dia, taxa de acerto do
    dia (Day Winrate, distinta da taxa de acerto por TRADE) e pontos totais
    do dia. `ano`/`mes` filtram igual a `calcular_estatisticas`.

    Retorna `{'YYYY-MM-DD': {'n', 'saldo', 'taxa_acerto', 'r_multiple_medio',
    'pontos_dia'}}`. `r_multiple_medio` é `None` quando NENHUM trade do dia
    tem `stop_pontos` utilizável (ver `r_multiple_trade`) — não confundir
    com 0.0 (que seria um dia real de R-multiple médio zero).

    Bug real 2026-08-06 (reportado com print do Calendário, 2 rodadas):
    1ª rodada corrigiu uma soma ÚNICA e sem sentido de `resultado_pontos`
    do dia inteiro (WIN/WDO/BIT contam em PONTOS, XAUUSD/EURUSD em PIPS,
    ver `cfg.UNIDADE_PONTUACAO_ATIVO`) agrupando por unidade. Pedido do
    Jesué na 2ª rodada foi além: "quando tem vários ativos não mostre pts
    nem pips" — mesmo 2 ativos DA MESMA unidade (ex: WIN+WDO, ambos "pts")
    não são comparáveis entre si (10pts de WDO != 10pts de WIN, valores de
    ponto diferentes) — só faz sentido mostrar uma pontuação do dia quando
    o dia INTEIRO é 1 único ativo. `pontos_dia` é `None` quando o dia tem
    2+ ativos distintos; senão `{'ativo', 'unidade', 'total'}` do ativo
    único daquele dia. `is_simulated` — mesma convenção de
    `calcular_estatisticas`."""
    if df is None:
        df = listar_trades()
    reais = df[df["is_simulated"].astype(bool) == is_simulated].copy()

    if ano is not None or mes is not None:
        data_op_dt = pd.to_datetime(reais["data_op"], errors="coerce")
        mascara = pd.Series(True, index=reais.index)
        if ano is not None:
            mascara &= data_op_dt.dt.year == ano
        if mes is not None:
            mascara &= data_op_dt.dt.month == mes
        reais = reais[mascara]

    if ativos:
        reais = reais[reais["ativo"].isin(ativos)]

    # Mesmo fix de `calcular_estatisticas` (2026-08-23, ver docstring de
    # `contas_ativos.id_conta_por_login`) — exclui só trade com origem
    # CONHECIDA e de OUTRA conta, nunca um com origem desconhecida.
    if id_carteira is not None and "id_conta_origem" in reais.columns:
        carteiras_df = contas_ativos.listar_carteiras(somente_ativas=False)
        candidatas = carteiras_df[carteiras_df["id"] == id_carteira]
        if not candidatas.empty:
            conta_id_carteira = candidatas.iloc[0].get("conta_id")
            if pd.notna(conta_id_carteira):
                mask_outra_conta = reais["id_conta_origem"].notna() & (reais["id_conta_origem"] != conta_id_carteira)
                reais = reais[~mask_outra_conta]

    if reais.empty:
        return {}

    resultado = {}
    for data_iso, grupo in reais.groupby("data_op"):
        saldo = grupo["saldo_operacao_reais"].astype(float)
        n = len(grupo)
        n_win = int((saldo > 0).sum())
        r_multiples_validos = [r for r in (r_multiple_trade(row) for _, row in grupo.iterrows())
                                if r is not None]
        ativos_no_dia = grupo["ativo"].unique()
        if len(ativos_no_dia) == 1:
            ativo_unico = ativos_no_dia[0]
            pontos_dia = {
                "ativo": ativo_unico,
                "unidade": cfg.UNIDADE_PONTUACAO_ATIVO.get(ativo_unico, "pts"),
                "total": float(grupo["resultado_pontos"].fillna(0).astype(float).sum()),
            }
        else:
            pontos_dia = None

        resultado[str(data_iso)] = {
            "n": n,
            "saldo": float(saldo.sum()),
            "taxa_acerto": n_win / n if n else 0.0,
            "r_multiple_medio": (sum(r_multiples_validos) / len(r_multiples_validos)
                                  if r_multiples_validos else None),
            "pontos_dia": pontos_dia,
        }
    return resultado


def pontuacao_por_ativo(df: pd.DataFrame | None = None, ano: int | None = None,
                         mes: int | None = None, ativos: list[str] | None = None,
                         is_simulated: bool = False, id_carteira: int | None = None) -> dict:
    """Total de pontos/pips por ativo no período/filtro dado — pedido do
    Jesué 2026-08-06, na sequência do bug de `detalhe_dias_calendario`
    (calendário nunca soma pts com pips, nem entre ativos diferentes da
    MESMA unidade): "mostre a pontuação de cada ativo em um novo bloco".

    Cada ativo é uma linha PRÓPRIA, nunca combinada com outro — a mesma
    razão de `detalhe_dias_calendario['pontos_dia']` ser `None` quando o
    dia tem 2+ ativos (10pts de WDO != 10pts de WIN, e WIN/WDO contam em
    pontos enquanto XAUUSD/EURUSD contam em pips, ver `cfg.
    UNIDADE_PONTUACAO_ATIVO`). Aqui não há esse problema por construção —
    o agrupamento já É por ativo.

    `df` (opcional) permite passar uma base JÁ filtrada por outros
    critérios (ex: `diario_app_classico.py::atualizar_historico` já filtra
    por ativo/janela/estratégia/data antes de chamar) — mesmo padrão de
    `df`/`ano`/`mes`/`ativos` que `calcular_estatisticas`/`detalhe_dias_
    calendario` já usam; `ano`/`mes`/`ativos` só se aplicam quando `df`
    não é passado.

    Retorna `{ativo: {'unidade', 'total', 'n', 'media'}}`."""
    if df is None:
        df = listar_trades()
        reais = df[df["is_simulated"].astype(bool) == is_simulated].copy()
        if ano is not None or mes is not None:
            data_op_dt = pd.to_datetime(reais["data_op"], errors="coerce")
            mascara = pd.Series(True, index=reais.index)
            if ano is not None:
                mascara &= data_op_dt.dt.year == ano
            if mes is not None:
                mascara &= data_op_dt.dt.month == mes
            reais = reais[mascara]
        if ativos:
            reais = reais[reais["ativo"].isin(ativos)]
        # Mesmo fix de `calcular_estatisticas` (2026-08-23, ver docstring
        # de `contas_ativos.id_conta_por_login`).
        if id_carteira is not None and "id_conta_origem" in reais.columns:
            carteiras_df = contas_ativos.listar_carteiras(somente_ativas=False)
            candidatas = carteiras_df[carteiras_df["id"] == id_carteira]
            if not candidatas.empty:
                conta_id_carteira = candidatas.iloc[0].get("conta_id")
                if pd.notna(conta_id_carteira):
                    mask_outra_conta = reais["id_conta_origem"].notna() & (reais["id_conta_origem"] != conta_id_carteira)
                    reais = reais[~mask_outra_conta]
    else:
        reais = df[df["is_simulated"].astype(bool) == is_simulated].copy()

    if reais.empty:
        return {}

    resultado = {}
    for ativo, grupo in reais.groupby("ativo"):
        pontos = grupo["resultado_pontos"].fillna(0).astype(float)
        n = len(grupo)
        resultado[ativo] = {
            "unidade": cfg.UNIDADE_PONTUACAO_ATIVO.get(ativo, "pts"),
            "total": float(pontos.sum()),
            "n": n,
            "media": float(pontos.mean()) if n else 0.0,
        }
    return resultado


# Amostra mínima pra "melhor estratégia por X" e pra Estratégia Vencedora/
# Perdedora (bloco Análise de Estratégia, 2026-07-30) — mais baixa que
# SCORE_MIN_AMOSTRA (10) de propósito: um recorte como "melhor estratégia
# na janela da tarde" naturalmente tem menos trades que o score geral do
# setup, e exigir 10 ali deixaria quase todo grupo sem resposta nenhuma. 3
# ainda descarta "melhor por 1 trade de sorte", sem also ficar vazio demais.
ANALISE_ESTRATEGIA_MIN_AMOSTRA = 3


def analise_estrategia(df: pd.DataFrame | None = None, min_amostra: int = ANALISE_ESTRATEGIA_MIN_AMOSTRA) -> dict:
    """
    Dado pro bloco "Análise de Estratégia" (2026-07-30, "upgrade
    diario.docx"): pra cada contexto (janela, direção, ativo, categoria),
    qual estratégia teve o melhor saldo? Mais a Estratégia Vencedora/
    Perdedora geral (destaque ilustrado no topo do bloco).

    Só entra no páreo quem tem pelo menos `min_amostra` trades NAQUELE
    recorte — "melhor estratégia na janela X" baseado em 1 trade de sorte
    seria ruído travestido de insight. Se nenhuma estratégia atingir a
    amostra mínima num grupo, aquele grupo simplesmente não aparece no
    resultado (a UI mostra "amostra insuficiente" em vez de inventar uma
    resposta).
    """
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    tags_explodidas = reais.explode("estrategia_tags")
    tags_explodidas = tags_explodidas[tags_explodidas["estrategia_tags"].notna()]

    vazio = {
        "melhor_por_janela": {}, "melhor_por_direcao": {}, "melhor_por_ativo": {},
        "melhor_por_categoria": {}, "vencedora": None, "perdedora": None,
    }
    if tags_explodidas.empty:
        return vazio

    mapa_categoria = {
        str(r["slug"]): r.get("categoria")
        for _, r in listar_estrategias(somente_ativas=False).iterrows()
    }
    tags_explodidas = tags_explodidas.copy()
    tags_explodidas["categoria"] = tags_explodidas["estrategia_tags"].map(mapa_categoria)

    def melhor_por(coluna: str) -> dict:
        sub = tags_explodidas.dropna(subset=[coluna])
        if sub.empty:
            return {}
        agrupado = sub.groupby([coluna, "estrategia_tags"])["saldo_operacao_reais"].agg(["sum", "count"])
        resultado = {}
        for chave in agrupado.index.get_level_values(0).unique():
            fatia = agrupado.loc[chave]
            fatia = fatia[fatia["count"] >= min_amostra]
            if fatia.empty:
                continue
            slug_melhor = fatia["sum"].idxmax()
            resultado[str(chave)] = {
                "estrategia": slug_melhor,
                "saldo": float(fatia.loc[slug_melhor, "sum"]),
                "n": int(fatia.loc[slug_melhor, "count"]),
            }
        return resultado

    geral = tags_explodidas.groupby("estrategia_tags")["saldo_operacao_reais"].agg(["sum", "count"])
    geral = geral[geral["count"] >= min_amostra]
    vencedora = perdedora = None
    if not geral.empty:
        idx_v, idx_p = geral["sum"].idxmax(), geral["sum"].idxmin()
        vencedora = {"estrategia": idx_v, "saldo": float(geral.loc[idx_v, "sum"]), "n": int(geral.loc[idx_v, "count"])}
        perdedora = {"estrategia": idx_p, "saldo": float(geral.loc[idx_p, "sum"]), "n": int(geral.loc[idx_p, "count"])}

    return {
        "melhor_por_janela": melhor_por("janela_pregao"),
        "melhor_por_direcao": melhor_por("tipo_operacao"),
        "melhor_por_ativo": melhor_por("ativo"),
        "melhor_por_categoria": melhor_por("categoria"),
        "vencedora": vencedora,
        "perdedora": perdedora,
    }


# Amostra mínima pro breakdown de sentimento por tag emocional (Item B do
# pacote de vitórias rápidas vs. KTrader, 2026-08-21) — mesmo valor e mesmo
# raciocínio de ANALISE_ESTRATEGIA_MIN_AMOSTRA acima (evita "100% de acerto"
# baseado em 1 trade isolado).
ANALISE_TAGS_EMOCIONAIS_MIN_AMOSTRA = 3


def analise_tags_emocionais(df: pd.DataFrame | None = None,
                             min_amostra: int = ANALISE_TAGS_EMOCIONAIS_MIN_AMOSTRA) -> dict:
    """
    Taxa de acerto e resultado por tag emocional (Item B do pacote de
    vitórias rápidas vs. KTrader, 2026-08-21 — a KTrader chama isso de
    "Sentimento" no dashboard: quais emoções te fazem ganhar/perder).

    Mesmo padrão explode+groupby de `analise_estrategia`: só entra no
    resultado quem tem pelo menos `min_amostra` trades naquela tag — uma
    tag com 1 trade e 100% de acerto seria ruído, não insight.
    """
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    explodido = reais.explode("tags_emocionais")
    explodido = explodido[explodido["tags_emocionais"].notna()]
    if explodido.empty:
        return {}

    mapa_nomes = {str(r["slug"]): r["nome"] for _, r in listar_tags_emocionais(somente_ativas=False).iterrows()}
    resultado = {}
    for tag, grupo in explodido.groupby("tags_emocionais"):
        n = len(grupo)
        if n < min_amostra:
            continue
        saldo = grupo["saldo_operacao_reais"].astype(float)
        n_win = int((saldo > 0).sum())
        resultado[str(tag)] = {
            "nome": mapa_nomes.get(str(tag), str(tag)),
            "n": n,
            "n_win": n_win,
            "taxa_acerto": n_win / n,
            "saldo_total": float(saldo.sum()),
            "saldo_medio": float(saldo.mean()),
        }
    return resultado


def analise_por_sessao(df: pd.DataFrame | None = None,
                        min_amostra: int = ANALISE_TAGS_EMOCIONAIS_MIN_AMOSTRA) -> dict:
    """
    Taxa de acerto e resultado por Sessão de mercado (Ásia/Londres/NY/etc —
    Item E da Fase 2 vs. KTrader, 2026-08-24). Distinto de "Janela" (recorte
    tático B3, `por_janela` em `calcular_estatisticas`) — Sessão é o
    catálogo internacional (`listar_sessoes`), cadastrado pelo Jesué via UI
    (aba Estratégias). Fica vazio por padrão de propósito (ver comentário
    em `_JANELAS_SEED_ATIVOS` acima) — não é a este código inventar
    horário de sessão por ele, então sem sessão cadastrada devolve `{}`
    (a UI orienta a cadastrar, isso não é um erro).
    """
    sessoes = listar_sessoes(somente_ativas=True)
    if sessoes.empty:
        return {}
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    if reais.empty:
        return {}
    # Catálogo resolvido UMA vez por ativo distinto, não por trade
    # (2026-08-25): `resolver_janela_sessao` relê os DOIS catálogos do disco
    # a cada chamada — com 287 trades isso eram 574 leituras e ~2.000 ms,
    # o maior custo isolado do startup do dashboard. Aqui só a Sessão
    # interessa (a Janela é outro recorte, vive em `calcular_estatisticas`),
    # e ativos distintos são meia dúzia.
    faixas_por_ativo: dict[str, list] = {}

    def _sessao_do_trade(row):
        momento = row["datetime_entrada"]
        if momento is None or pd.isna(momento):
            return None
        ativo = row["ativo"]
        if ativo not in faixas_por_ativo:
            faixas_por_ativo[ativo] = _faixas_horarias(listar_sessoes(ativo=ativo))
        return _match_faixa(faixas_por_ativo[ativo], pd.Timestamp(momento).time())

    reais["_sessao_slug"] = reais.apply(_sessao_do_trade, axis=1)
    reais = reais[reais["_sessao_slug"].notna()]
    if reais.empty:
        return {}

    mapa_nomes = {str(r["slug"]): r["nome"] for _, r in listar_sessoes(somente_ativas=False).iterrows()}
    resultado = {}
    for slug, grupo in reais.groupby("_sessao_slug"):
        n = len(grupo)
        if n < min_amostra:
            continue
        saldo = grupo["saldo_operacao_reais"].astype(float)
        n_win = int((saldo > 0).sum())
        resultado[str(slug)] = {
            "nome": mapa_nomes.get(str(slug), str(slug)),
            "n": n,
            "n_win": n_win,
            "taxa_acerto": n_win / n,
            "saldo_total": float(saldo.sum()),
            "saldo_medio": float(saldo.mean()),
        }
    return resultado


def analise_tags_erros(df: pd.DataFrame | None = None,
                        min_amostra: int = ANALISE_TAGS_EMOCIONAIS_MIN_AMOSTRA) -> dict:
    """
    Ranking de "Erros Técnicos" por frequência e custo (Item F da Fase 2
    vs. KTrader, 2026-08-24) — reaproveita o catálogo único Setup/Erro
    (`tags_setup_erro`), filtrado às tags com `tipo` in ('erro','ambos').
    Evita 2ª fonte de verdade quase idêntica a `por_tags_setup_erro`
    (mesmo cuidado do Item C, que evitou duplicar R executado).

    Ordenado por `n` desc de propósito — o objetivo é achar o erro mais
    RECORRENTE pra revisar primeiro, não o "pior" em taxa de acerto (um
    erro raro que sempre dá certo por sorte não é prioridade de revisão).
    """
    catalogo = listar_tags_setup_erro(somente_ativas=False)
    slugs_erro = set(catalogo[catalogo["tipo"].isin(["erro", "ambos"])]["slug"].astype(str))
    if not slugs_erro:
        return {}
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    explodido = reais.explode("tags_setup_erro")
    explodido = explodido[explodido["tags_setup_erro"].isin(slugs_erro)]
    if explodido.empty:
        return {}

    mapa_nomes = {str(r["slug"]): r["nome"] for _, r in catalogo.iterrows()}
    resultado = {}
    for tag, grupo in explodido.groupby("tags_setup_erro"):
        n = len(grupo)
        if n < min_amostra:
            continue
        saldo = grupo["saldo_operacao_reais"].astype(float)
        resultado[str(tag)] = {
            "nome": mapa_nomes.get(str(tag), str(tag)),
            "n": n,
            "saldo_total": float(saldo.sum()),
            "saldo_medio": float(saldo.mean()),
        }
    return dict(sorted(resultado.items(), key=lambda kv: -kv[1]["n"]))


def detalhe_estrategia(tag: str, df: pd.DataFrame | None = None) -> dict:
    """
    Tudo o que a linha EXPANDIDA do bloco "Confiabilidade por Estratégia"
    mostra sobre um setup — pedido do Jesué em 2026-07-30: "coloque uma seta
    no canto da linha para expandir os detalhes da estratégia, trazendo mais
    estatísticas (as mesmas do cabeçalho e outras que você achar
    importante)".

    Mora aqui, e não na UI, porque os dois skins renderizam o MESMO bloco —
    é a regra da arquitetura: lógica de dado em `diario_trade`, só a
    construção visual em `diario_app_*`.

    Além do que o cabeçalho de Estatísticas já traz (saldo, W/L/BE, taxa de
    acerto, payoff, expectativa, max gain/loss, drawdown, sequências),
    devolve três recortes que a amostra atual mostrou serem os que mais
    discriminam resultado neste Diário:
      - **por direção** (compra × venda): o mesmo setup pode ser lucrativo
        de um lado e ruinoso do outro — foi o achado mais forte do estudo
        de 2026-07-30;
      - **por janela de pregão**: `almoco` é a única janela positiva;
      - **por ativo**.
    Mais o `zero_a_zero`: 31% dos trades morrem exatamente em R$ 0,00
    (breakeven), então essa contagem é indispensável pra ler a taxa de
    acerto sem se enganar.
    """
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()
    reais = reais[reais["estrategia_tags"].apply(
        lambda tags: hasattr(tags, "__iter__") and not isinstance(tags, str) and tag in list(tags)
    )]
    reais = reais.sort_values("data_op")

    vazio = {
        "n": 0, "saldo_total": 0.0, "n_win": 0, "n_loss": 0, "n_breakeven": 0,
        "taxa_acerto": None, "payoff": None, "expectativa": None,
        "max_gain": None, "max_loss": None, "drawdown_maximo_reais": 0.0,
        "maior_sequencia_win": 0, "maior_sequencia_loss": 0,
        "zero_a_zero": 0, "primeiro": None, "ultimo": None,
        "por_direcao": {}, "por_janela": {}, "por_ativo": {},
        "melhor_trade": None, "pior_trade": None,
    }
    if reais.empty:
        return vazio

    saldo = reais["saldo_operacao_reais"].astype(float)
    vencedoras, perdedoras = saldo[saldo > 0], saldo[saldo < 0]
    n, n_win, n_loss = len(reais), len(vencedoras), len(perdedoras)
    media_perda = float(perdedoras.mean()) if n_loss else 0.0

    acumulado = saldo.cumsum()
    drawdown = float((acumulado - acumulado.cummax()).min()) if n else 0.0
    sinais = saldo.apply(lambda v: 1 if v > 0 else (-1 if v < 0 else 0))

    def recorte(coluna: str) -> dict:
        sub = reais.copy()
        sub[coluna] = sub[coluna].fillna("(sem)")
        agrupado = sub.groupby(coluna)["saldo_operacao_reais"].agg(["count", "sum", "mean"])
        return {
            str(k): {"n": int(v["count"]), "saldo": float(v["sum"]), "media": float(v["mean"])}
            for k, v in agrupado.sort_values("sum", ascending=False).iterrows()
        }

    def extremo(indice) -> dict | None:
        if indice is None:
            return None
        linha = reais.loc[indice]
        return {
            "id_trade": int(linha["id_trade"]), "data_op": str(linha["data_op"]),
            "ativo": str(linha["ativo"]), "saldo": float(linha["saldo_operacao_reais"]),
        }

    return {
        "n": n,
        "saldo_total": float(saldo.sum()),
        "n_win": n_win, "n_loss": n_loss, "n_breakeven": int((saldo == 0).sum()),
        "taxa_acerto": n_win / n,
        "payoff": abs(float(vencedoras.mean()) / media_perda) if (n_win and media_perda) else None,
        "expectativa": float(saldo.mean()),
        "max_gain": float(saldo.max()), "max_loss": float(saldo.min()),
        "drawdown_maximo_reais": drawdown,
        "maior_sequencia_win": _maior_sequencia(sinais, 1),
        "maior_sequencia_loss": _maior_sequencia(sinais, -1),
        "zero_a_zero": int((saldo == 0).sum()),
        "primeiro": str(reais["data_op"].iloc[0]),
        "ultimo": str(reais["data_op"].iloc[-1]),
        "por_direcao": recorte("tipo_operacao"),
        "por_janela": recorte("janela_pregao"),
        "por_ativo": recorte("ativo"),
        "melhor_trade": extremo(saldo.idxmax()),
        "pior_trade": extremo(saldo.idxmin()),
    }


def status_do_dia(data=None, df: pd.DataFrame | None = None) -> dict:
    """
    Guarda-corpo operacional: quantas operações já saíram HOJE, quantos stops,
    qual o saldo, e o veredito ('livre' / 'atencao' / 'critico').

    Existe por causa do maior achado do estudo de 2026-07-30: dias com 1-2
    operações somaram +R$ 328, dias com 3-4 somaram -R$ 137, e dias com 5 ou
    mais destruíram R$ 627 em apenas 12 dias — mais do que a perda do ano
    inteiro. O plano do mês vira letra morta se esse número só aparecer no
    relatório do dia seguinte; ele precisa estar na tela ANTES da próxima
    entrada.

    É AVISO, não bloqueio — o sistema não impede nada. Mesmo princípio do
    Modo Aprendizagem: mede e mostra, quem decide é o Jesué.

    Conta trades JÁ FINALIZADOS (`diario_trades.parquet`) do dia, sem
    simulados. Posições ainda abertas não entram: a decisão que este bloco
    apoia é "abro mais uma?", e uma posição viva ainda não é uma operação
    concluída — mas ela aparece na tela logo acima, então o Jesué a vê.

    2026-08-03 (pedido do Jesué): os limites não são mais constantes fixas
    do sistema — vêm do Checklist Pré-Trade `padrao` (o "plano" editável
    pelo próprio Jesué, ver `criar_checklist_pretrade`/
    `editar_checklist_pretrade`). Um checklist antigo sem esses campos
    (`None`) cai pro default de `config_backtest.py`, pra nunca quebrar
    quem já tinha um checklist cadastrado antes desta migração.
    """
    dia = pd.Timestamp(data).date() if data is not None else date.today()
    if df is None:
        df = listar_trades(is_simulated=False)
    if df.empty:
        do_dia = df
    else:
        datas = df["data_op"].apply(lambda d: pd.Timestamp(d).date() if d is not None else None)
        do_dia = df[datas == dia]

    checklist = obter_checklist_pretrade()
    def _limite(chave, default):
        valor = checklist.get(chave) if checklist else None
        return int(valor) if valor is not None and not (isinstance(valor, float) and pd.isna(valor)) else default
    limite_trades_dia = _limite("limite_trades_dia", cfg.DIARIO_LIMITE_TRADES_DIA)
    limite_critico = _limite("limite_critico_trades_dia", cfg.DIARIO_TRADES_DIA_CRITICO)
    limite_stops = _limite("limite_stops_dia", cfg.DIARIO_LIMITE_STOPS_DIA)

    # Metas em R$ do plano (2026-08-06, pedido do Jesué — ver
    # [[project_reorg_cadastro_checklist_pretrade]]): opcionais, `None`
    # quando o checklist não define nenhuma (comportamento idêntico ao
    # anterior a esta migração).
    def _meta(chave):
        valor = checklist.get(chave) if checklist else None
        return float(valor) if valor is not None and not (isinstance(valor, float) and pd.isna(valor)) else None
    meta_prejuizo = _meta("meta_prejuizo_dia")
    meta_ganho = _meta("meta_ganho_dia")

    n = len(do_dia)
    saldo = float(do_dia["saldo_operacao_reais"].fillna(0).sum()) if n else 0.0
    stops = int((do_dia["tipo_saida"] == TIPO_SAIDA_STOP).sum()) if n else 0

    # Teto por ativo (2026-08-06, corrigido 2026-08-07 — pedido do Jesué:
    # deixou de SUBSTITUIR `limite_trades_dia` e virou uma checagem
    # INDEPENDENTE, checada junto — "serão duas coisas diferentes, o
    # limite de trade do ativo e o limite geral"). `limite_trades_dia`
    # continua contando TODOS os ativos somados, como sempre contou.
    limite_por_ativo = checklist.get("limite_trades_por_ativo") if checklist else None
    limite_por_ativo = limite_por_ativo if isinstance(limite_por_ativo, dict) else {}
    contagem_por_ativo = do_dia["ativo"].value_counts().to_dict() if n else {}
    ativos_estourados = [
        (ativo, contagem_por_ativo.get(ativo, 0), int(teto))
        for ativo, teto in limite_por_ativo.items()
        if teto and contagem_por_ativo.get(ativo, 0) >= teto
    ]

    # Meta de prejuízo tem peso MÁXIMO — "isso sim é motivo de alerta
    # máximo, tem mais peso do que o número de trades no dia" (palavras do
    # Jesué): sobrepõe o `estado` calculado por contagem, e o motivo lidera
    # a lista em vez de só se somar aos outros.
    prejuizo_estourado = meta_prejuizo is not None and saldo <= -meta_prejuizo
    ganho_batido = meta_ganho is not None and saldo >= meta_ganho

    if prejuizo_estourado or n >= limite_critico or stops >= limite_stops:
        estado = "critico"
    elif n >= limite_trades_dia or ativos_estourados:
        estado = "atencao"
    else:
        estado = "livre"

    motivos = []
    if prejuizo_estourado:
        motivos.append(
            f"Meta de prejuízo do dia (R$ {meta_prejuizo:.0f}) estourada — saldo em "
            f"R$ {saldo:+.0f}. Pesa mais que o número de trades: pare por hoje."
        )
    if stops >= limite_stops:
        motivos.append(f"{stops} stops no dia — o plano manda encerrar aqui.")
    if n >= limite_critico:
        motivos.append(
            f"{n}ª operação do dia. Seu plano define {limite_critico}+ trades "
            f"como o limite crítico do dia."
        )
    elif n >= limite_trades_dia:
        motivos.append(
            f"Limite de {limite_trades_dia} operações/dia (definido no seu plano) atingido."
        )
    for ativo, contagem, teto in ativos_estourados:
        motivos.append(f"{contagem} operações em {ativo} hoje — seu limite por ativo pra {ativo} é {teto}.")

    # Conquista: meta de ganho batida é positiva, nunca um "motivo" de
    # alerta — só registrada pra consulta futura (gamificação), sem afetar
    # `estado`/`motivos`. Meta de prejuízo RESPEITADA fica de fora por ora:
    # só é conhecível no fim do pregão, e este guarda-corpo é consultado
    # continuamente ao longo do dia (sem um evento claro de "dia encerrou"
    # pra disparar o registro sem risco de declarar vitória cedo demais).
    if ganho_batido:
        registrar_conquista_dia(dia, "meta_ganho_dia", valor_referencia=saldo)

    return {
        "data": str(dia),
        "n_trades": n,
        "n_stops": stops,
        "saldo": saldo,
        "limite": limite_trades_dia,
        "restantes": max(limite_trades_dia - n, 0),
        "estado": estado,
        "motivos": motivos,
        "meta_prejuizo_dia": meta_prejuizo,
        "meta_ganho_dia": meta_ganho,
        "prejuizo_estourado": prejuizo_estourado,
        "ganho_batido": ganho_batido,
        "ativos_estourados": ativos_estourados,
    }


def avaliar_alerta_conta(id_conta: int) -> dict | None:
    """
    Alertas de limite de mesa proprietária (Item I da Fase 2 vs. KTrader,
    2026-08-24) — lê `contas_ativos.regras_prop_firm`, até aqui puro
    cadastro sem nenhum motor consumindo. `None` quando a conta não tem
    `regras_prop_firm` preenchido (a maioria hoje) — a UI simplesmente não
    mostra o bloco, isso não é um erro.

    Cada `*_pct` devolvido é `valor_atual / limite` (>=1.0 = estourou),
    mesma convenção nos 3 — `None` quando aquele limite específico não está
    cadastrado (nem toda mesa define os 3).

    "Consistência": regra citada no material fonte mas sem definição
    detalhada — adotada a leitura padrão de mesa proprietária (a mesma que
    o nome da chave já cadastrada `percentual_consistencia` sugere):
    nenhum dia isolado do período pode responder por mais que X% do lucro
    TOTAL do período, pra evitar que 1 dia de sorte carregue a aprovação.

    Drawdown/saldo são calculados sobre TODO o histórico de trades da
    conta (via `ativos` das Carteiras vinculadas) — não escopado a "desde o
    início da avaliação/financiamento" (a conta não guarda essa data hoje).
    """
    contas = contas_ativos.listar_contas(somente_ativas=False)
    linha = contas[contas["id"] == id_conta]
    if linha.empty:
        return None
    regras = linha.iloc[0].get("regras_prop_firm")
    if not isinstance(regras, dict) or not regras:
        return None

    carteiras = contas_ativos.listar_carteiras(somente_ativas=False, conta_id=id_conta)
    ativos_da_conta = sorted({a for lista in carteiras["ativos"] for a in (lista or [])}) if not carteiras.empty else []

    stats = calcular_estatisticas(ativos=ativos_da_conta or None)
    drawdown_maximo_reais = stats["drawdown_maximo_reais"]

    df_trades = listar_trades(is_simulated=False)
    if ativos_da_conta:
        df_trades = df_trades[df_trades["ativo"].isin(ativos_da_conta)]

    hoje = date.today()
    datas = df_trades["data_op"].apply(lambda d: pd.Timestamp(d).date() if d is not None else None)
    df_hoje = df_trades[datas == hoje]
    stats_hoje = calcular_estatisticas(df=df_hoje, ativos=ativos_da_conta or None) if not df_hoje.empty else None
    saldo_hoje = stats_hoje["saldo_total"] if stats_hoje else 0.0

    if df_trades.empty:
        saldo_por_dia = pd.Series(dtype=float)
    else:
        saldo_por_dia = df_trades.groupby("data_op")["saldo_operacao_reais"].sum()
    saldo_total_periodo = float(saldo_por_dia.sum()) if len(saldo_por_dia) else 0.0
    positivos = saldo_por_dia[saldo_por_dia > 0]
    maior_dia_positivo = float(positivos.max()) if len(positivos) else 0.0

    valor_drawdown_maximo = regras.get("valor_drawdown_maximo")
    limite_perda_diaria = regras.get("limite_perda_diaria")
    percentual_consistencia = regras.get("percentual_consistencia")

    drawdown_pct = (abs(drawdown_maximo_reais) / float(valor_drawdown_maximo)) if valor_drawdown_maximo else None
    daily_loss_pct = None
    if limite_perda_diaria:
        daily_loss_pct = (abs(saldo_hoje) / float(limite_perda_diaria)) if saldo_hoje < 0 else 0.0
    consistencia_pct = None
    if percentual_consistencia and saldo_total_periodo > 0:
        consistencia_pct = (maior_dia_positivo / saldo_total_periodo) / (float(percentual_consistencia) / 100)

    return {
        "moeda": stats.get("moeda", "BRL"),
        "tipo_drawdown": regras.get("tipo_drawdown"),
        "drawdown_maximo_reais": drawdown_maximo_reais,
        "valor_drawdown_maximo": valor_drawdown_maximo,
        "drawdown_pct": drawdown_pct,
        "saldo_hoje": saldo_hoje,
        "limite_perda_diaria": limite_perda_diaria,
        "daily_loss_pct": daily_loss_pct,
        "percentual_consistencia": percentual_consistencia,
        "consistencia_pct": consistencia_pct,
    }


def status_da_semana(data_ref=None, df: pd.DataFrame | None = None) -> dict:
    """Mesma ideia de `status_do_dia`, mas pra semana (domingo-a-sábado,
    mesma convenção de `_intervalo_ultima_semana` em diario_app_classico.py)
    — metas semanais são independentes das diárias (2026-08-07, pedido do
    Jesué). Só cobre saldo/metas por ora, sem limite de operações/semana
    (não pedido) — mesma filosofia de aviso não-bloqueante do guarda-corpo
    diário."""
    ref = pd.Timestamp(data_ref).date() if data_ref is not None else date.today()
    inicio_semana = ref - timedelta(days=(ref.weekday() + 1) % 7)
    fim_semana = inicio_semana + timedelta(days=6)
    if df is None:
        df = listar_trades(is_simulated=False)
    if df.empty:
        da_semana = df
    else:
        datas = df["data_op"].apply(lambda d: pd.Timestamp(d).date() if d is not None else None)
        da_semana = df[(datas >= inicio_semana) & (datas <= fim_semana)]

    checklist = obter_checklist_pretrade()
    def _meta(chave):
        valor = checklist.get(chave) if checklist else None
        return float(valor) if valor is not None and not (isinstance(valor, float) and pd.isna(valor)) else None
    meta_prejuizo = _meta("meta_prejuizo_semanal")
    meta_ganho = _meta("meta_ganho_semanal")

    n = len(da_semana)
    saldo = float(da_semana["saldo_operacao_reais"].fillna(0).sum()) if n else 0.0
    prejuizo_estourado = meta_prejuizo is not None and saldo <= -meta_prejuizo
    ganho_batido = meta_ganho is not None and saldo >= meta_ganho
    if ganho_batido:
        registrar_conquista_dia(ref, "meta_ganho_semanal", valor_referencia=saldo)

    return {
        "inicio": str(inicio_semana), "fim": str(fim_semana),
        "n_trades": n, "saldo": saldo,
        "meta_prejuizo_semanal": meta_prejuizo, "meta_ganho_semanal": meta_ganho,
        "prejuizo_estourado": prejuizo_estourado, "ganho_batido": ganho_batido,
    }


def avaliar_contexto_operacao(estrategias, ativo=None, janela=None) -> list[dict]:
    """
    Avisos sobre a operação que está sendo montada AGORA — setup suspenso,
    ativo/janela fora do contexto que se provou. Devolve uma lista de
    `{'nivel': 'alerta'|'info'|'ok', 'texto': ...}`, vazia quando não há nada
    a dizer.

    Mesma natureza de `status_do_dia`: é o estudo de 2026-07-30 falando na
    hora da decisão, não uma regra que o sistema imponha.
    """
    tags = [str(t) for t in (estrategias or [])]
    avisos = []

    suspensas = [t for t in tags if t in cfg.DIARIO_ESTRATEGIAS_SUSPENSAS]
    if suspensas:
        nomes = _nomes_de_slugs(suspensas)
        avisos.append({
            "nivel": "alerta",
            "texto": f"{', '.join(nomes)} está na lista de setups suspensos "
                     f"(expectativa negativa medida). Confirme que vale a exceção.",
        })

    vencedoras = [t for t in tags if t in cfg.DIARIO_ESTRATEGIAS_VENCEDORAS]
    if vencedoras:
        avisos.append({
            "nivel": "ok",
            "texto": f"{', '.join(_nomes_de_slugs(vencedoras))} — setup com expectativa positiva medida.",
        })

    if janela and janela != cfg.DIARIO_JANELA_PREFERIDA:
        avisos.append({
            "nivel": "info",
            "texto": f"Fora da janela do {cfg.DIARIO_JANELA_PREFERIDA} — pós-abertura e tarde "
                     f"somaram -R$ 259 na amostra, inclusive nos melhores setups.",
        })
    if ativo and ativo != cfg.DIARIO_ATIVO_PREFERIDO and vencedoras:
        avisos.append({
            "nivel": "info",
            "texto": f"Os setups vencedores renderam muito mais em "
                     f"{cfg.DIARIO_ATIVO_PREFERIDO} do que em {ativo}.",
        })
    return avisos


def _nomes_de_slugs(slugs) -> list[str]:
    """Slug -> nome legível do cadastro, com fallback pro próprio slug."""
    try:
        mapa = {str(r["slug"]): str(r["nome"])
                for _, r in listar_estrategias(somente_ativas=False).iterrows()}
    except Exception:
        mapa = {}
    return [mapa.get(s, s.replace("_", " ").title()) for s in slugs]


def montar_resumo_para_mentor_ia(ate_data: date | None = None) -> str:
    """
    Resumo compacto do Diário pro Mentor de IA (item D, "upgrade
    diario.docx", 2026-07-30): "análise interpretativa do meu operacional,
    analisando curva de aprendizagem, evolução operacional/estratégica e
    próximos passos". Texto puro, pronto pra entrar no prompt — nenhuma
    chamada de API mora aqui, só a extração/formatação do dado.

    `ate_data` corta o recorte em "até ontem" por padrão — a análise é
    retrospectiva ("uma vez ao dia, analisando do dia anterior pra trás"),
    então as operações do dia CORRENTE (ainda em andamento) não devem
    entrar, senão o relatório de manhã incluiria um dia que mal começou.

    Devolve string vazia se não houver trades reais no recorte — quem
    chama (`ai_analyst.gerar_analise_evolucao_operacional`) decide o que
    fazer (não vale gastar uma chamada de API pra analisar nada).
    """
    if ate_data is None:
        ate_data = date.today() - timedelta(days=1)
    todos = listar_trades(is_simulated=False, data_fim=ate_data)
    if todos.empty:
        return ""

    stats = calcular_estatisticas(df=todos)
    analise = analise_estrategia(df=todos)
    nomes = {str(r["slug"]): r["nome"] for _, r in listar_estrategias(somente_ativas=False).iterrows()}

    # Curva de aprendizagem: 1ª metade das OPERAÇÕES x 2ª metade (por
    # contagem, não por tempo corrido — um mês com poucos trades não
    # distorce a comparação do jeito que "primeiro mês x resto" distorceria).
    ordenado = todos.sort_values("data_op")
    corte = len(ordenado) // 2
    primeira, segunda = ordenado.iloc[:corte], ordenado.iloc[corte:]

    def _resumo_fase(fase: pd.DataFrame) -> str:
        if fase.empty:
            return "sem dados"
        saldo = float(fase["saldo_operacao_reais"].sum())
        acerto = float((fase["saldo_operacao_reais"] > 0).mean() * 100)
        return f"{len(fase)} operações, R$ {saldo:+.2f}, {acerto:.0f}% de acerto"

    # Overtrading (mesmo critério do estudo de 2026-07-30 e do guarda-corpo
    # do dia): dias com 4+ operações reais.
    por_dia = ordenado.groupby("data_op").size()
    dias_overtrading = int((por_dia >= 4).sum())
    dias_normais = int((por_dia <= 2).sum())

    ranking = sorted(stats["por_estrategia"].items(), key=lambda kv: kv[1]["saldo"], reverse=True)
    top = ranking[:3]
    piores = ranking[-3:] if len(ranking) > 3 else []

    linhas = [
        f"PERÍODO: {todos['data_op'].min()} a {ate_data.isoformat()} ({len(todos)} operações reais)",
        f"SALDO TOTAL: R$ {stats['saldo_total']:+.2f} | Taxa de acerto: {stats['taxa_acerto'] * 100:.1f}% | "
        f"Payoff: {stats['payoff']:.2f}" if stats["payoff"] is not None
        else f"SALDO TOTAL: R$ {stats['saldo_total']:+.2f} | Taxa de acerto: {stats['taxa_acerto'] * 100:.1f}%",
        "",
        "CURVA DE APRENDIZAGEM (1ª metade das operações vs 2ª metade):",
        f"  1ª metade: {_resumo_fase(primeira)}",
        f"  2ª metade: {_resumo_fase(segunda)}",
        "",
        f"DISCIPLINA: {dias_overtrading} dia(s) com 4+ operações (overtrading) "
        f"de {por_dia.size} dias operados; {dias_normais} dia(s) com 1-2 operações.",
        "",
    ]
    if analise["vencedora"]:
        v = analise["vencedora"]
        linhas.append(f"ESTRATÉGIA VENCEDORA GERAL: {nomes.get(v['estrategia'], v['estrategia'])} "
                      f"— R$ {v['saldo']:+.2f} em {v['n']} operações")
    if analise["perdedora"]:
        p = analise["perdedora"]
        linhas.append(f"ESTRATÉGIA PERDEDORA GERAL: {nomes.get(p['estrategia'], p['estrategia'])} "
                      f"— R$ {p['saldo']:+.2f} em {p['n']} operações")
    if top:
        linhas.append("TOP 3 ESTRATÉGIAS POR SALDO: " + "; ".join(
            f"{nomes.get(tag, tag)} (R$ {v['saldo']:+.2f}, n={v['n']})" for tag, v in top))
    if piores:
        linhas.append("3 PIORES ESTRATÉGIAS POR SALDO: " + "; ".join(
            f"{nomes.get(tag, tag)} (R$ {v['saldo']:+.2f}, n={v['n']})" for tag, v in piores))

    return "\n".join(linhas)


def _filtrar_por_tipo_execucao(df_posicoes: pd.DataFrame, tipo_execucao: str) -> pd.DataFrame:
    """Gerenciamento de Contas e Carteiras (2026-08-14) — substitui o
    filtro hardcoded antigo (`df["conta"].fillna("MT5") == "MT5"`,
    espalhado em 3 lugares: `_parear_hedge_deals`, `detectar_pares_hedge`,
    `detectar_scale_in`) por um filtro genérico por `tipo_execucao`
    (hedging/netting), lido da Conta real via `contas_ativos.
    resolver_conta_legado`. Isso é o que de fato diferencia MT5 (hedging
    — stop/alvo abre posição OPOSTA em vez de fechar) de cTrader/
    NinjaTrader (netting) hoje; MT5 continua sendo a única corretora
    hedging, então o comportamento observável não muda — mas fica pronto
    pra qualquer corretora nova sem precisar editar este código de novo.

    A coluna `conta` guarda strings LEGADAS ("MT5"/"cTrader"/
    "NinjaTrader"/None), não o id da Conta — resolve cada valor distinto
    1x (poucos valores, nunca 1 por linha) via `resolver_conta_legado`."""
    if "conta" not in df_posicoes.columns:
        return df_posicoes
    valores_legado = df_posicoes["conta"].fillna("MT5").unique()
    mapa_tipo_execucao = {
        v: contas_ativos.tipo_execucao_da_conta(contas_ativos.resolver_conta_legado(v))
        for v in valores_legado
    }
    mascara = df_posicoes["conta"].fillna("MT5").map(mapa_tipo_execucao) == tipo_execucao
    return df_posicoes[mascara]


def _parear_hedge_deals(posicoes: pd.DataFrame, conta_alvo: str | None = None) -> pd.DataFrame:
    """
    Funde pares de posições opostas (long+short, mesmo `raiz_contrato` e
    mesmo `volume`) que vieram de `mt5_loader.agrupar_posicoes` SEM perna
    OUT própria (`preco_saida` nulo) num único round-trip líquido — mesma
    lógica de `detectar_pares_hedge` (conta é hedging, não netting: uma
    ordem OCO/SL-TP que dispara cria uma posição NOVA em vez de fechar a
    original), só que adaptada às colunas de `agrupar_posicoes` (deals
    brutos, `tipo` = 'compra'/'venda', sem coluna `status`).

    Achado real 2026-07-21: sem isso, `reconciliar_com_mt5` reportava CADA
    metade de um hedge como uma "posição sem correspondência no diário"
    separada, sempre com `profit_total=0.0` (nenhuma perna OUT = fallback
    zero de `agrupar_posicoes`) — Jesué viu isso como uma enxurrada de
    pendências no Histórico, TODAS com R$0,00, o que era o sintoma certo
    (64 pendências reais, 100% delas exatamente zero — estatisticamente
    impossível pra day trade real, confirmou o diagnóstico antes de mexer
    no código). Posições que JÁ têm perna OUT própria (`preco_saida`
    preenchido, profit_total real vindo do MT5) não são tocadas aqui.

    `conta_alvo` (2ª conta MT5 — "Conta 2", 2026-08-18) — quando
    informado, filtra `posicoes["conta"] == conta_alvo` diretamente,
    IGNORANDO o filtro por `tipo_execucao` abaixo. Quando `None` (todo
    call-site hoje, ~10 pontos espalhados por `diario_trade.py`/
    `diario_app_classico.py` que NUNCA escoparam por conta porque só
    existiu 1 conta hedging na vida do sistema), e mais de 1 conta hedging
    estiver presente no df (MT5 real + `CONTA_MT5_CONTA2`, por exemplo),
    esta função se auto-protege:
    resolve cada conta ISOLADAMENTE (recursão com `conta_alvo` explícito) e
    funde os resultados — nunca casa uma perna REAL com uma perna do
    SIMULADOR como se fossem o mesmo hedge, sem precisar tocar em nenhum
    call-site existente. Com exatamente 1 conta hedging presente (hoje),
    comportamento idêntico ao anterior a esta mudança.
    """
    if posicoes.empty:
        return posicoes
    # Mesma trava de `detectar_pares_hedge` (2026-08-04) — hoje `posicoes`
    # vem sempre de `mt5_loader.agrupar_posicoes`, ou seja, é sempre MT5 por
    # construção (a coluna `conta` nem existe nesse df ainda); a checagem
    # fica aqui só pra não formar par por engano se esta função um dia
    # passar a receber deals de outra conta.
    if "conta" in posicoes.columns:
        if conta_alvo is not None:
            posicoes = posicoes[posicoes["conta"].fillna("MT5") == conta_alvo]
        else:
            # Gerenciamento de Contas e Carteiras (2026-08-14) — antes
            # `.fillna("MT5") == "MT5"`, agora filtra por `tipo_execucao ==
            # "hedging"` de verdade (ver `_filtrar_por_tipo_execucao`).
            posicoes = _filtrar_por_tipo_execucao(posicoes, contas_ativos.TIPO_EXECUCAO_HEDGING)
            if not posicoes.empty:
                contas_presentes = posicoes["conta"].fillna("MT5").unique()
                if len(contas_presentes) > 1:
                    partes = [
                        _parear_hedge_deals(
                            posicoes[posicoes["conta"].fillna("MT5") == c], conta_alvo=c
                        )
                        for c in contas_presentes
                    ]
                    partes = [p for p in partes if not p.empty]
                    return pd.concat(partes, ignore_index=True) if partes else posicoes.iloc[0:0]
        if posicoes.empty:
            return posicoes
    orfas = posicoes[posicoes["preco_saida"].isna()].copy()
    fechadas = posicoes[posicoes["preco_saida"].notna()].copy()
    if orfas.empty:
        # Sem perna órfã não há nada pro pareamento antigo fazer — mas as
        # pernas JÁ CRUZADAS pela corretora ainda precisam ser fundidas
        # (bug real 2026-07-27; este `return` antecipado era o que pulava
        # `_fundir_pernas_fechadas_espelhadas` justamente no caso mais comum,
        # que é o dia inteiro já fechado).
        return _fundir_pernas_fechadas_espelhadas(fechadas)

    usados = set()
    fundidas = []
    # Agrupa por CONTRATO exato (WDOQ26), não pela raiz (WDO) — senão pernas
    # de vencimentos diferentes podiam virar um "par". E as 2 pernas precisam
    # ter aberto no MESMO DIA. Ambas as travas espelham
    # `detectar_pares_hedge` (bug real 2026-07-27: sem elas o pareamento
    # fabricou o trade #167 de −R$225 juntando uma posição de 22/07 com uma de
    # 23/07). Esta função é o gêmeo histórico daquela — as regras têm que ser
    # as mesmas, senão a aba Posição e o Histórico discordam sobre o que é um
    # par.
    for contrato, grupo in orfas.groupby("contrato"):
        raiz = grupo["raiz_contrato"].iloc[0]
        compras = grupo[grupo["tipo"] == "compra"].sort_values("datetime_entrada")
        vendas = grupo[grupo["tipo"] == "venda"].sort_values("datetime_entrada")
        for _, compra in compras.iterrows():
            if compra["position_id"] in usados:
                continue
            candidatas = vendas[
                (vendas["volume"] == compra["volume"]) & (~vendas["position_id"].isin(usados))
            ]
            if candidatas.empty:
                continue
            mesmo_dia = candidatas["datetime_entrada"].apply(
                lambda t: pd.notna(t) and pd.notna(compra["datetime_entrada"])
                and pd.Timestamp(t).date() == pd.Timestamp(compra["datetime_entrada"]).date()
            )
            candidatas = candidatas[mesmo_dia]
            if candidatas.empty:
                continue
            venda = candidatas.iloc[0]
            usados.add(compra["position_id"])
            usados.add(venda["position_id"])

            if compra["datetime_entrada"] <= venda["datetime_entrada"]:
                entrada, saida, tipo_operacao = compra, venda, "long"
            else:
                entrada, saida, tipo_operacao = venda, compra, "short"

            pnl_pts = _pnl_pontos(tipo_operacao, entrada["preco_entrada"], saida["preco_entrada"])
            # contas_ativos.valor_ponto (catalogo real) em vez de
            # cfg.VALOR_PONTO cru (2026-08-15) — mas ainda com fallback
            # 0.0 aqui, de propósito: `profit_total` desta função alimenta
            # aritmética SEM guarda de None mais abaixo em
            # `reconciliar_com_mt5` (linha ~3617,~3621) — None quebraria
            # essa ferramenta de auditoria com TypeError. Ativo sem
            # valor_ponto cadastrado ainda aparece como pendente_revisao
            # na origem (sincronizar_posicoes_abertas), este ponto é só
            # reconciliação histórica secundária.
            valor_ponto = contas_ativos.valor_ponto(raiz) or 0.0
            profit = pnl_pts * valor_ponto * entrada["volume"]

            fundidas.append({
                "position_id": entrada["position_id"], "raiz_contrato": raiz,
                "contrato": entrada["contrato"],
                "tipo": entrada["tipo"], "preco_entrada": entrada["preco_entrada"],
                "preco_saida": saida["preco_entrada"],
                "datetime_entrada": entrada["datetime_entrada"], "datetime_saida": saida["datetime_entrada"],
                "volume": entrada["volume"], "profit_total": profit,
                "tickets_entrada": entrada["tickets_entrada"], "tickets_saida": saida["tickets_entrada"],
            })

    restantes = orfas[~orfas["position_id"].isin(usados)]
    fechadas = _fundir_pernas_fechadas_espelhadas(fechadas)
    partes = [fechadas]
    if fundidas:
        partes.append(pd.DataFrame(fundidas, columns=posicoes.columns))
    partes.append(restantes)
    return pd.concat(partes, ignore_index=True)


def _fundir_pernas_fechadas_espelhadas(fechadas: pd.DataFrame) -> pd.DataFrame:
    """
    Funde as DUAS pernas de um hedge que a corretora já cruzou (DEAL_ENTRY_
    OUT_BY) — o caso que `_parear_hedge_deals` não cobria.

    BUG REAL 2026-07-27 (achado comparando o Diário com o relatório de
    performance do ProfitPro): `_parear_hedge_deals` só funde pernas SEM
    preço de saída. Quando o BTG cruza as duas pernas, AS DUAS ganham preço
    de saída e escapam do pareamento. Pior: o MT5 devolve `profit=0` nesse
    tipo de fechamento, então `mt5_loader.agrupar_posicoes` recalcula o
    resultado pelo movimento de preço — de cada perna SEPARADAMENTE, como se
    cada uma fosse um round-trip próprio. Uma operação real de −R$30 virava
    duas posições de −R$30, e a que não estava na lápide ficava para sempre
    como "operação sem registro no diário" no Histórico. Foi o que o Jesué
    viu como "ordens fantasmas de hedge".

    Assinatura usada pra identificar o par (bem apertada de propósito, pra
    nunca fundir dois round-trips independentes que por acaso caíram no mesmo
    dia com o mesmo volume): mesmo contrato, mesmo volume, MESMO DIA, direções
    opostas e preços ESPELHADOS — a entrada de uma é a saída da outra e
    vice-versa. Esse espelhamento exato é a marca do cruzamento OUT_BY; dois
    trades independentes não produzem isso.

    O resultado do par é o do trade REAL: entra pela perna que abriu primeiro
    e sai no preço da outra — exatamente o que o relatório da corretora mostra
    numa linha só.
    """
    if fechadas.empty:
        return fechadas

    def mesmo_preco(a, b):
        return a is not None and b is not None and abs(float(a) - float(b)) < 1e-9

    usados = set()
    fundidas = []
    for _, grupo in fechadas.groupby("contrato"):
        linhas = [linha for _, linha in grupo.sort_values("datetime_entrada").iterrows()]
        for i, a in enumerate(linhas):
            if a["position_id"] in usados:
                continue
            for b in linhas[i + 1:]:
                if b["position_id"] in usados:
                    continue
                if a["tipo"] == b["tipo"] or a["volume"] != b["volume"]:
                    continue
                if pd.isna(a["datetime_entrada"]) or pd.isna(b["datetime_entrada"]):
                    continue
                if pd.Timestamp(a["datetime_entrada"]).date() != pd.Timestamp(b["datetime_entrada"]).date():
                    continue
                # Espelhamento exato: entrada de A == saída de B e vice-versa.
                if not (mesmo_preco(a["preco_entrada"], b["preco_saida"])
                        and mesmo_preco(a["preco_saida"], b["preco_entrada"])):
                    continue

                usados.add(a["position_id"])
                usados.add(b["position_id"])
                entrada, saida = (a, b) if a["datetime_entrada"] <= b["datetime_entrada"] else (b, a)
                tipo_operacao = "long" if entrada["tipo"] == "compra" else "short"
                raiz = entrada["raiz_contrato"]
                pnl_pts = _pnl_pontos(tipo_operacao, entrada["preco_entrada"], entrada["preco_saida"])
                # contas_ativos.valor_ponto (catalogo real), fallback 0.0
                # de propósito — mesma razão de _parear_hedge_deals acima
                # (profit_total sem guarda de None em reconciliar_com_mt5).
                profit = pnl_pts * (contas_ativos.valor_ponto(raiz) or 0.0) * entrada["volume"]
                fundidas.append({
                    "position_id": entrada["position_id"], "raiz_contrato": raiz,
                    "contrato": entrada["contrato"], "tipo": entrada["tipo"],
                    "preco_entrada": entrada["preco_entrada"],
                    "preco_saida": entrada["preco_saida"],
                    "datetime_entrada": entrada["datetime_entrada"],
                    "datetime_saida": saida["datetime_saida"],
                    "volume": entrada["volume"], "profit_total": profit,
                    "tickets_entrada": entrada["tickets_entrada"],
                    "tickets_saida": saida["tickets_saida"],
                })
                break

    if not fundidas:
        return fechadas
    sobraram = fechadas[~fechadas["position_id"].isin(usados)]
    return pd.concat([sobraram, pd.DataFrame(fundidas, columns=fechadas.columns)],
                     ignore_index=True)


def reconciliar_com_mt5(dias_atras: int = 30) -> pd.DataFrame:
    """
    Casa trades logados (reais, não simulados) dos últimos `dias_atras`
    dias contra execuções reais da conta MT5 (mesma conexão de
    `mt5_loader.py`), por `(ativo == raiz do contrato, mesma data)` —
    não exige horário/contrato exato (a maioria dos trades ainda não tem
    esses campos preenchidos), então a confiança do casamento fica marcada
    como `'aproximado'` sempre nesta v1 (ver riscos do plano — precisão
    maior só quando `contrato`/`datetime_entrada` existirem de verdade).
    Salva o resultado via `persistencia.salvar_reconciliacao` e retorna.
    """
    fim = datetime.now()
    inicio = fim - timedelta(days=dias_atras)

    df_deals = mt5_loader.buscar_execucoes_periodo(inicio, fim)
    if df_deals is None:
        # Achado real 2026-07-21: MT5 cai e volta sozinho o tempo todo
        # (IPC instável, ver mt5_loader.py) — NUNCA sobrescreve o cache
        # com um resultado vazio quando essa rodada específica não
        # conseguiu falar com o MT5. Antes disso, um ciclo de background
        # rodando bem na hora de uma queda apagava TODAS as pendências
        # reais já detectadas (cache virava 0 linhas), fazendo o botão
        # "Editar" de uma linha PENDENTE ainda visível na tela virar
        # no-op silencioso (`materializar_pendencia_como_rascunho` não
        # achava mais o ticket em `listar_pendencias_diario()`). Mantém o
        # último resultado bom — só o próximo ciclo com MT5 de verdade
        # acessível é que atualiza o cache.
        anterior = persistencia.carregar_reconciliacao()
        return anterior if anterior is not None else pd.DataFrame(columns=COLUNAS_RECONCILIACAO)

    posicoes = mt5_loader.agrupar_posicoes(df_deals)
    posicoes = _parear_hedge_deals(posicoes)
    posicoes["data"] = posicoes["datetime_entrada"].apply(lambda t: t.date() if t is not None else None)
    posicoes["usado"] = False

    trades = listar_trades(data_ini=inicio.date(), data_fim=fim.date(), is_simulated=False)

    linhas = []

    # PASSO 0 — casamento IDENTITÁRIO pela lápide, antes de qualquer heurística.
    #
    # BUG REAL 2026-07-27 (achado comparando o Diário com o relatório de
    # performance do ProfitPro: 46 operações contra 42): o casamento abaixo é
    # por `(ativo, data)` e consome UMA posição por trade. Só que um par de
    # hedge são DUAS posições do MT5 que viram UM trade — a segunda perna
    # sobrava e virava "sem_correspondencia_diario" PARA SEMPRE, enchendo a
    # lista PENDENTE do Histórico de operações que já estavam registradas.
    # Confirmado: os tickets 307609756/307636545/308768994 apareciam como
    # pendentes mesmo com os trades #147/#149/#173 já gravados. Foi isso que
    # levou 2 dessas "pendências" a serem finalizadas de novo, criando trades
    # duplicados em 03/07.
    #
    # `tickets_finalizados.parquet` guarda o vínculo exato ticket→trade, então
    # aqui ele resolve o que a heurística não tem como resolver: marca as N
    # posições que compõem um trade como já reconciliadas, de uma vez.
    mapa_lapide = _mapa_tickets_finalizados()
    if mapa_lapide and not posicoes.empty:
        ja_ligadas = posicoes["position_id"].isin(mapa_lapide.keys())
        posicoes.loc[ja_ligadas, "usado"] = True
        for _, pos in posicoes[ja_ligadas].iterrows():
            id_trade_ligado = mapa_lapide[int(pos["position_id"])]
            linhas.append({
                "id_trade": id_trade_ligado, "mt5_position_id": pos["position_id"],
                "mt5_ticket_entrada": pos["tickets_entrada"][0] if pos["tickets_entrada"] else None,
                "mt5_ticket_saida": pos["tickets_saida"][-1] if pos["tickets_saida"] else None,
                "mt5_divergencia_reais": None,
                "confianca": "exato",  # veio da lápide, não de heurística
                "mt5_match_status": "ok",
            })

    # Trades já reconciliados no passo 0 não entram na heurística — senão
    # consumiriam uma posição de OUTRO trade e recriariam o mesmo furo.
    trades_ja_ligados = set(mapa_lapide.values())

    for _, trade in trades.iterrows():
        if trade["id_trade"] in trades_ja_ligados:
            continue
        candidatas = posicoes[
            (posicoes["raiz_contrato"] == trade["ativo"])
            & (posicoes["data"] == trade["data_op"])
            & (~posicoes["usado"])
        ]
        if candidatas.empty:
            linhas.append({
                "id_trade": trade["id_trade"], "mt5_position_id": None,
                "mt5_ticket_entrada": None, "mt5_ticket_saida": None,
                "mt5_divergencia_reais": None, "confianca": None,
                "mt5_match_status": "sem_correspondencia_mt5",
            })
            continue

        # Sem horário exato pra desempatar entre candidatas do mesmo dia —
        # escolhe a de menor divergência absoluta contra o saldo logado
        # (melhor heurística disponível com os dados de hoje).
        saldo_logado = float(trade["saldo_operacao_reais"]) if pd.notna(trade["saldo_operacao_reais"]) else 0.0
        candidatas = candidatas.copy()
        candidatas["divergencia"] = (candidatas["profit_total"] - saldo_logado).abs()
        escolhida = candidatas.sort_values("divergencia").iloc[0]
        posicoes.loc[posicoes["position_id"] == escolhida["position_id"], "usado"] = True

        divergencia = float(escolhida["profit_total"]) - saldo_logado
        linhas.append({
            "id_trade": trade["id_trade"], "mt5_position_id": escolhida["position_id"],
            "mt5_ticket_entrada": escolhida["tickets_entrada"][0] if escolhida["tickets_entrada"] else None,
            "mt5_ticket_saida": escolhida["tickets_saida"][-1] if escolhida["tickets_saida"] else None,
            "mt5_divergencia_reais": divergencia,
            "confianca": "aproximado",
            "mt5_match_status": "ok" if abs(divergencia) < 1.0 else "divergente",
        })

    # Posições reais da conta sem nenhum trade logado correspondente —
    # execuções que aconteceram mas não foram registradas no diário. Ganha
    # ativo/data/saldo_estimado (2026-07-21) pra virar uma linha PENDENTE
    # de verdade no Histórico (ver listar_pendencias_diario), não só um
    # número agregado no badge da aba Estatísticas.
    for _, pos in posicoes[~posicoes["usado"]].iterrows():
        linhas.append({
            "id_trade": None, "mt5_position_id": pos["position_id"],
            "mt5_ticket_entrada": pos["tickets_entrada"][0] if pos["tickets_entrada"] else None,
            "mt5_ticket_saida": pos["tickets_saida"][-1] if pos["tickets_saida"] else None,
            "mt5_divergencia_reais": None, "confianca": None,
            "mt5_match_status": "sem_correspondencia_diario",
            "ativo": pos.get("raiz_contrato"), "data": pos.get("data"),
            "saldo_estimado": float(pos["profit_total"]) if pd.notna(pos.get("profit_total")) else None,
            "contrato": pos.get("contrato"),
            "tipo_operacao": "long" if pos.get("tipo") == "compra" else ("short" if pos.get("tipo") == "venda" else None),
            "volume": float(pos["volume"]) if pd.notna(pos.get("volume")) else None,
            "preco_entrada": float(pos["preco_entrada"]) if pd.notna(pos.get("preco_entrada")) else None,
            "preco_saida": float(pos["preco_saida"]) if pd.notna(pos.get("preco_saida")) else None,
            "datetime_entrada": pos.get("datetime_entrada"), "datetime_saida": pos.get("datetime_saida"),
        })

    resultado = pd.DataFrame(linhas, columns=COLUNAS_RECONCILIACAO)
    persistencia.salvar_reconciliacao(resultado)
    return resultado


def resumo_reconciliacao() -> dict:
    """Resumo de 1 linha da última reconciliação rodada em background (ver
    `_reconciliar_background` nos dois dashboards) — usado pelo badge
    discreto da aba Estatísticas, não mais uma tabela navegável própria
    (feedback diário.txt, 2026-07-11). `None` se nenhuma reconciliação
    rodou ainda (processo recém-iniciado, primeiro ciclo do Interval de
    5min ainda não disparou)."""
    df = persistencia.carregar_reconciliacao()
    if df is None:
        return None
    contagens = df["mt5_match_status"].value_counts().to_dict()
    return {
        "total": len(df),
        "ok": int(contagens.get("ok", 0)),
        "divergente": int(contagens.get("divergente", 0)),
        "sem_correspondencia_mt5": int(contagens.get("sem_correspondencia_mt5", 0)),
        "sem_correspondencia_diario": int(contagens.get("sem_correspondencia_diario", 0)),
    }


def listar_pendencias_diario() -> pd.DataFrame:
    """
    Execuções REAIS na conta MT5 que não têm nenhum trade correspondente
    logado no Diário (`mt5_match_status == 'sem_correspondencia_diario'`,
    calculado por `reconciliar_com_mt5`, cache lido daqui — não dispara
    reconciliação nova). 2026-07-21: pedido direto do Jesué depois de notar
    que operações reais do dia não apareciam em lugar nenhum do Diário —
    iam parar só num contador agregado no badge da aba Estatísticas
    ("N sem registro no diário"), fácil de não notar. Agora o Histórico
    (`_construir_diario_historico`/`_98`) funde essas linhas junto das
    reais, com uma badge "PENDENTE" e um botão "Editar".

    2026-07-21 (revisão): o botão "Editar" antes só trocava pra aba Novo
    Trade sem carregar nada (Jesué reportou: "vai para a tela de novo trade
    sem carregar as informações já capturadas do trade") — agora abre um
    pop-up reaproveitando o MESMO formulário da aba Posição (`_bloco_
    posicao_live`/`_bloco_posicao_form`), via `materializar_pendencia_como_
    rascunho` — por isso esta função agora devolve os campos completos
    (contrato/tipo_operacao/volume/preços/datas) capturados pelo MT5, não
    só o resumo pro badge.

    Retorna vazio se nenhuma reconciliação rodou ainda (mesmo caso de
    `resumo_reconciliacao`) ou se não há pendência nenhuma.
    """
    colunas = ["mt5_position_id", "ativo", "data", "saldo_estimado",
               "contrato", "tipo_operacao", "volume",
               "preco_entrada", "preco_saida", "datetime_entrada", "datetime_saida"]
    df = persistencia.carregar_reconciliacao()
    if df is None or df.empty:
        return pd.DataFrame(columns=colunas)
    pendentes = df[df["mt5_match_status"] == "sem_correspondencia_diario"]
    return pendentes[colunas].reset_index(drop=True)


def listar_pendencias_historico() -> pd.DataFrame:
    """
    União de TODAS as posições/execuções reais que ainda precisam virar um
    trade classificado no Diário — 2026-07-21, pedido direto do Jesué
    ("Posição fechada deve ir para o histórico automaticamente, com edição
    pendente"). Antes, um fechamento capturado AO VIVO pela sincronização
    (`sincronizar_posicoes_abertas`) só aparecia na aba Posição ("Pronta
    pra Finalizar"); esta função traz ELE TAMBÉM pro Histórico, no mesmo
    formato de pendência editável já usado pelas descobertas históricas da
    reconciliação de 30 dias (ver `listar_pendencias_diario`).

    Combina 2 fontes, sem duplicar:
    1. `posicoes_abertas.parquet` com `status='fechada_pendente'` — pares
       de hedge já mesclados (`detectar_pares_hedge`/`montar_posicao_
       sintetica_par`) + avulsas fechadas sem par. Já são rascunhos reais,
       "Editar" abre o pop-up direto, sem materializar nada.
    2. `listar_pendencias_diario()` (reconciliação) — só as que NÃO
       aparecem em (1) (a sincronização ao vivo ainda não as viu — coisas
       de antes do processo estar rodando, ou fora da janela de 3s do
       sync). "Editar" precisa materializar primeiro (ver
       `materializar_pendencia_como_rascunho`).

    `id_editar` é o valor usado como `index` do botão "Editar" — composto
    `"ticket_a-ticket_b"` pra par de hedge (mesma convenção de
    `finalizar_par_hedge`/`_parse_index_par`), ticket avulso (int) nos
    outros 2 casos.
    """
    colunas = ["id_editar", "ativo", "data", "saldo_estimado"]
    linhas = []
    # BUG REAL 2026-07-27 (reincidência dos duplicados #154-158, agora #169-182):
    # a lápide `tickets_finalizados.parquet` — que existe exatamente pra impedir
    # finalizar o MESMO ticket duas vezes — era lida SÓ por
    # `sincronizar_posicoes_abertas`, nunca aqui. Como `finalizar_posicao`
    # REMOVE a linha de `posicoes_abertas.parquet` como último passo, e este
    # `ids_ja_cobertos` era montado 100% a partir desse arquivo, finalizar
    # DESPROTEGIA o ticket: a linha do cache de reconciliação (atualizado só a
    # cada 5min, pelo processo PAI) voltava a aparecer como PENDENTE, e cada
    # clique novo em "✓"/"Finalizar" gravava outro trade idêntico. O ticket
    # 308536027 foi finalizado 14x assim. Começar o conjunto pela lápide
    # resolve na raiz — e também some com pendências que já viraram trade há
    # dias mas seguiam listadas (307609756 → #147, 307636545 → #149, ambos de
    # 2026-07-16, ainda na tela em 2026-07-27).
    # Além da lápide (ticket que já virou trade), o conjunto começa também com
    # os tickets que o usuário marcou explicitamente como "não entra no
    # Diário" (`ignorar_pendencia`, 2026-07-27) — senão uma operação real que
    # ele conscientemente recusou voltaria como PENDENTE a cada ciclo.
    ids_ja_cobertos = set(_tickets_ja_finalizados()) | set(_tickets_ignorados())

    posicoes = listar_posicoes_abertas()
    if posicoes is not None and not posicoes.empty:
        # Qualquer ticket que a sincronização ao vivo já rastreia — mesmo
        # ainda `aberta` (não fechada), sem par — nunca deve vir TAMBÉM da
        # reconciliação histórica com um valor calculado por uma fórmula
        # independente (`_parear_hedge_deals`/`agrupar_posicoes`, sobre
        # deal history bruto, ciclo próprio de 5min). Reforço de robustez
        # 2026-07-21 (varredura de bugs): antes só os tickets já pareados/
        # fechados entravam aqui — um ticket simplesmente `aberta` e sem
        # par ainda não era protegido, deixando margem pra um bug futuro
        # em `agrupar_posicoes` classificar errado um ticket genuinamente
        # ainda aberto como "pendente de classificação".
        ids_ja_cobertos |= set(posicoes["id_posicao"])
        fechadas = posicoes[posicoes["status"] == STATUS_POSICAO_FECHADA_PENDENTE]
        pares = detectar_pares_hedge(posicoes)
        tickets_pareados = {p["ticket_a"] for p in pares} | {p["ticket_b"] for p in pares}
        # A data da pendência vem da ENTRADA, não da saída.
        #
        # BUG REAL 2026-07-28: usava `datetime_saida`, mas quando o fechamento
        # real não é achado no MT5 o sync grava uma saída ESTIMADA com
        # `datetime_saida = agora` (ver `sincronizar_posicoes_abertas`). Ou
        # seja: uma operação de 27/07 aparecia na lista como 28/07, e ia
        # "andando" de dia em dia enquanto não fosse registrada — justamente
        # quando o usuário está conferindo o Diário contra o relatório da
        # corretora POR DATA. Pior, era inconsistente com o que acontece ao
        # finalizar: `finalizar_posicao`/`finalizar_par_hedge` gravam
        # `data_op` a partir da ENTRADA. Agora a lista mostra a mesma data que
        # o trade vai receber.
        for par in pares:
            data_entrada = par.get("datetime_entrada")
            linhas.append({
                "id_editar": f"{par['ticket_a']}-{par['ticket_b']}",
                "ativo": par["ativo"],
                "data": pd.Timestamp(data_entrada).date() if data_entrada is not None else None,
                "saldo_estimado": par["pnl_reais"],
            })
            ids_ja_cobertos.add(par["ticket_a"])
            ids_ja_cobertos.add(par["ticket_b"])
        avulsas_fechadas = fechadas[~fechadas["id_posicao"].isin(tickets_pareados)]
        for _, p in avulsas_fechadas.iterrows():
            data_entrada = p.get("datetime_entrada")
            linhas.append({
                "id_editar": p["id_posicao"], "ativo": p["ativo"],
                "data": pd.Timestamp(data_entrada).date() if pd.notna(data_entrada) else None,
                "saldo_estimado": p.get("pnl_reais_final"),
            })
            ids_ja_cobertos.add(p["id_posicao"])

    # `ids_ja_cobertos` mistura int puro (lápide), numpy.int64
    # (`posicoes_abertas.parquet`) e a coluna `mt5_position_id` chega como
    # float64 do parquet de reconciliação — normalizar os dois lados pra int
    # de propósito, em vez de confiar na igualdade de hash entre tipos
    # numéricos diferentes (funciona no CPython, mas é acidental demais pra
    # sustentar uma trava contra gravação duplicada de dado real).
    ids_ja_cobertos = {int(t) for t in ids_ja_cobertos if pd.notna(t)}
    pend_reconciliacao = listar_pendencias_diario()
    for _, p in pend_reconciliacao.iterrows():
        if pd.isna(p["mt5_position_id"]):
            continue
        mt5_position_id = int(p["mt5_position_id"])
        if mt5_position_id in ids_ja_cobertos:
            continue  # sync ao vivo OU lápide já cobre esse ticket, não duplica
        linhas.append({
            "id_editar": mt5_position_id, "ativo": p["ativo"],
            "data": p["data"], "saldo_estimado": p["saldo_estimado"],
        })

    resultado = pd.DataFrame(linhas, columns=colunas)
    if not resultado.empty:
        resultado = resultado.sort_values("data", ascending=False, na_position="last").reset_index(drop=True)
    return resultado


def materializar_pendencia_como_rascunho(id_editar) -> str | int | None:
    """
    Resolve um `id_editar` (ver `listar_pendencias_historico`) pro pop-up
    de edição de pendência do Histórico — idempotente pros 3 casos
    possíveis:

    1. Composto `"ticket_a-ticket_b"` (par de hedge já capturado AO VIVO
       pela sincronização) — os 2 tickets já existem de verdade em
       `posicoes_abertas.parquet`, nada pra materializar; só confirma que
       o par ainda existe (`detectar_pares_hedge`) e devolve o id como
       veio.
    2. Ticket avulso já em `posicoes_abertas.parquet` (sync ao vivo já
       capturou, ou clique anterior já materializou) — devolve direto,
       sem duplicar.
    3. Ticket avulso só descoberto pela reconciliação histórica de 30 dias
       (execução MT5 real sem trade logado, ver `listar_pendencias_
       diario`) — materializa como um rascunho novo em `posicoes_abertas.
       parquet` (`status='fechada_pendente'`), pra reaproveitar 100% do
       formulário de classificação já construído pra aba Posição
       (`_bloco_posicao_live`/`_bloco_posicao_form`/`finalizar_posicao`)
       no pop-up, em vez de duplicar campos/callbacks inteiros só pra
       esse caso. `saida_estimada=False` sempre aqui — ao contrário do
       card "AGUARDANDO CONFIRMAÇÃO" da sincronização ao vivo (que pode
       ter um preço de saída ainda não confirmado pela corretora), o
       preço/data de saída já vêm de um deal HISTÓRICO real do MT5
       (`mt5_loader.agrupar_posicoes`/`_parear_hedge_deals`), nunca uma
       estimativa.

    Retorna `None` se não conseguir resolver de nenhuma forma (ticket já
    finalizado antes — ver a trava da lápide logo abaixo, par não existe
    mais, ticket não existe em lugar nenhum, ou a trava do rascunho está
    ocupada) — nesses casos o chamador simplesmente não abre o pop-up
    (sem side-effect nenhum).
    """
    # BUG REAL 2026-07-27: sem esta trava, um clique numa linha PENDENTE que
    # JÁ virou trade (tela stale, ou o cache de reconciliação de 5min ainda
    # não tinha atualizado) recriava o rascunho do zero a partir do cache e
    # deixava `finalizar_posicao` gravar o MESMO trade de novo — foi assim que
    # o ticket 308536027 virou 14 trades. A checagem de idempotência que já
    # existia aqui (linha do `df_existente` abaixo) só olhava
    # `posicoes_abertas.parquet`, de onde `finalizar_posicao` justamente ACABA
    # de remover a linha. A lápide é a única fonte que sobrevive ao finalizar.
    # Ignorado explicitamente pelo usuário conta igual a já finalizado aqui:
    # nos dois casos aquele ticket não pode virar rascunho de novo.
    ja_finalizados = _tickets_ja_finalizados() | _tickets_ignorados()

    texto = str(id_editar)
    partes = texto.split("-") if "-" in texto else []
    if len(partes) == 2:
        try:
            ticket_a, ticket_b = int(partes[0]), int(partes[1])
        except ValueError:
            return None
        # Par: basta UMA perna já finalizada pra recusar — o trade líquido
        # das duas já foi gravado (`finalizar_par_hedge` marca as 2 juntas).
        if ticket_a in ja_finalizados or ticket_b in ja_finalizados:
            return None
        posicoes = listar_posicoes_abertas()
        if posicoes is None or posicoes.empty:
            return None
        pares = detectar_pares_hedge(posicoes)
        existe = any(p["ticket_a"] == ticket_a and p["ticket_b"] == ticket_b for p in pares)
        return id_editar if existe else None

    try:
        mt5_position_id = int(id_editar)
    except (TypeError, ValueError):
        return None

    if mt5_position_id in ja_finalizados:
        return None

    df_existente = persistencia.carregar_posicoes_abertas()
    if df_existente is not None and not df_existente.empty and mt5_position_id in set(df_existente["id_posicao"]):
        return mt5_position_id  # já é um rascunho real (sync ao vivo ou clique anterior) — reaproveita

    df_pend = listar_pendencias_diario()
    linha = df_pend[df_pend["mt5_position_id"] == mt5_position_id]
    if linha.empty:
        return None
    p = linha.iloc[0]

    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_posicoes_abertas()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)
        if not df.empty and mt5_position_id in set(df["id_posicao"]):
            return mt5_position_id  # corrida com outro clique — já materializado nesse meio tempo

        tipo_operacao = p.get("tipo_operacao")
        preco_entrada = p.get("preco_entrada")
        preco_saida = p.get("preco_saida")
        pnl_pontos_final = None
        if tipo_operacao and pd.notna(preco_entrada) and pd.notna(preco_saida):
            pnl_pontos_final = _pnl_pontos(tipo_operacao, preco_entrada, preco_saida)

        agora = datetime.now()
        nova = {coluna: None for coluna in COLUNAS_POSICOES_ABERTAS}
        nova.update({
            "id_posicao": mt5_position_id, "ativo": p["ativo"], "contrato": p.get("contrato"),
            "tipo_operacao": tipo_operacao, "volume": p.get("volume"),
            "preco_entrada": preco_entrada, "datetime_entrada": p.get("datetime_entrada"),
            "preco_atual": preco_saida,
            "status": STATUS_POSICAO_FECHADA_PENDENTE,
            "preco_saida": preco_saida, "datetime_saida": p.get("datetime_saida"),
            "pnl_pontos_final": pnl_pontos_final,
            "pnl_reais_final": float(p["saldo_estimado"]) if pd.notna(p.get("saldo_estimado")) else None,
            "saida_estimada": False,
            "criado_em": agora, "atualizado_em": agora,
        })
        df = pd.concat([df, pd.DataFrame([nova], columns=COLUNAS_POSICOES_ABERTAS)], ignore_index=True)
        persistencia.salvar_posicoes_abertas(df)
    return mt5_position_id


_CAMPOS_CLASSIFICACAO_LISTA = (
    "notas_cronologicas", "imagens_em_andamento",
    "estrategia_tags_preliminar", "tags_emocionais_preliminar",
)
_CAMPOS_CLASSIFICACAO_ESCALAR = (
    "sala_analise_preliminar", "alvo_pontos_preliminar", "stop_pontos_preliminar",
    "nivel_sr_referencia_preliminar", "resumo_operacional_preliminar",
    "emo_confianca_preliminar", "emo_humor_preliminar", "emo_energia_preliminar",
    "emo_atencao_preliminar", "emo_presenca_preliminar", "sentimento_mercado_preliminar",
)


def descartar_rascunho_pendencia(id_posicao: int) -> bool:
    """
    Remove um rascunho `fechada_pendente` de `posicoes_abertas.parquet` sem
    gravar nada no Diário — usado quando o usuário abre "Editar" numa
    pendência do Histórico (ver `materializar_pendencia_como_rascunho`) e
    confirma que aquele registro NÃO é uma operação real. Bug real
    2026-07-21: sem isso, um rascunho aberto no pop-up e nunca finalizado
    ficava órfão pra sempre em "AGUARDANDO CONFIRMAÇÃO" — indistinguível de
    uma posição real (achado na varredura: ticket 306272514, 176925→176775,
    congelado desde 2026-07-21 16:44).

    Guarda-corpos deliberados (nunca some com dado do usuário em silêncio):
    - Só remove linhas `status == STATUS_POSICAO_FECHADA_PENDENTE` — uma
      posição `aberta` de verdade NUNCA é removida por esta função.
    - Só remove se o rascunho ainda não tem NENHUMA classificação
      preenchida (notas, tags, sala/análise, resumo, emocional etc.) — se o
      usuário já começou a documentar a operação, esta função recusa e o
      chamador deve orientar a passar por `finalizar_posicao`/
      `finalizar_par_hedge` em vez de descartar.

    Retorna True se removeu, False se não achou o ticket, se não está
    elegível (aberta, ou já tem classificação), ou se a trava está ocupada.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty or id_posicao not in set(df["id_posicao"]):
            return False
        linha = df[df["id_posicao"] == id_posicao].iloc[0]
        if linha["status"] != STATUS_POSICAO_FECHADA_PENDENTE:
            return False
        if any(len(_para_lista(linha.get(campo))) > 0 for campo in _CAMPOS_CLASSIFICACAO_LISTA):
            return False
        for campo in _CAMPOS_CLASSIFICACAO_ESCALAR:
            valor = linha.get(campo)
            if valor is not None and pd.notna(valor) and valor != '':
                return False
        df_restante = df[df["id_posicao"] != id_posicao]
        persistencia.salvar_posicoes_abertas(df_restante)
    return True


# Thresholds de classificação de `avaliar_aderencia_tracados` — movidos
# pra config_backtest.py (2026-07-21, Fase 3.3) junto das outras
# constantes candidatas a ajuste fino automático do Modo Aprendizagem —
# ver cfg.ADERENCIA_SR_ATR_PRECISO/_PROXIMO e cfg.AJUSTE_FINO_ALLOWLIST.
ADERENCIA_SR_ATR_PRECISO = cfg.ADERENCIA_SR_ATR_PRECISO
ADERENCIA_SR_ATR_PROXIMO = cfg.ADERENCIA_SR_ATR_PROXIMO


def avaliar_aderencia_tracados(dias_atras: int | None = None) -> pd.DataFrame:
    """
    Compara, para cada trade com `nivel_sr_referencia` preenchido, o nível
    marcado à mão por Jesué contra os TRAÇADOS que estavam ativos no
    instante do save (`snapshot_mercado_json['tracados']`, capturado por
    `metricas.montar_snapshot_diario` em `registrar_trade`). Responde "o
    motor leu direito a força do traçado perto desse nível?" — relatório
    de REVISÃO MANUAL, nunca ajuste automático de peso/lógica (volume de
    dados baixo demais pra isso ser seguro, mesma decisão já tomada pra
    reconciliação MT5).

    Substitui `avaliar_aderencia_sr` (2026-07-21, Fase 3.2 do Modo
    Aprendizagem) — o motor automático de S/R foi desativado
    (`cfg.AUTO_DETECCAO_SR_ATIVA=False`), então a pergunta antiga ("o motor
    via esse nível SOZINHO?", contra `niveis_sr_acima/abaixo`) deixou de
    fazer sentido; a nova compara contra os traçados que o próprio Jesué
    desenhou.

    Só considera trades com `nivel_sr_referencia` E `snapshot_mercado_json`
    preenchidos E o snapshot contendo pelo menos 1 traçado — trades
    migrados/antigos (sem a chave `tracados`, ou salvos num instante sem
    nenhum traçado ativo) ficam de fora automaticamente, mesmo raciocínio
    de sempre pra dado que não dá pra comparar. `dias_atras`, se
    informado, restringe por `data_op` (mesmo parâmetro de
    `reconciliar_com_mt5`).
    """
    df = listar_trades()
    if dias_atras is not None:
        limite = (datetime.now() - timedelta(days=dias_atras)).date()
        df = df[df["data_op"].apply(lambda d: d is not None and pd.Timestamp(d).date() >= limite)]

    elegiveis = df[df["nivel_sr_referencia"].notna() & df["snapshot_mercado_json"].notna()]

    linhas = []
    for _, trade in elegiveis.iterrows():
        nivel_ref = float(trade["nivel_sr_referencia"])
        try:
            snapshot = json.loads(trade["snapshot_mercado_json"])
        except (TypeError, ValueError):
            continue

        preco_snapshot = snapshot.get("preco")
        atr = snapshot.get("atr")
        tracados_snap = snapshot.get("tracados")
        if preco_snapshot is None or not tracados_snap:
            continue

        lado = "abaixo" if nivel_ref < preco_snapshot else "acima"
        tipo_esperado = "suporte" if lado == "abaixo" else "resistencia"
        candidatos = [t for t in tracados_snap if t.get("tipo") == tipo_esperado and t.get("preco") is not None]

        casado = None
        diferenca_atr = None
        if candidatos:
            casado = min(candidatos, key=lambda t: abs(t["preco"] - nivel_ref))
            diferenca_pts = abs(casado["preco"] - nivel_ref)
            diferenca_atr = (diferenca_pts / atr) if atr else None

        if diferenca_atr is None:
            classificacao = "nao_visto"
        elif diferenca_atr <= ADERENCIA_SR_ATR_PRECISO:
            classificacao = "visto_preciso"
        elif diferenca_atr <= ADERENCIA_SR_ATR_PROXIMO:
            classificacao = "visto_proximo"
        else:
            classificacao = "nao_visto"

        linhas.append({
            "id_trade": trade["id_trade"], "data_op": trade["data_op"], "ativo": trade["ativo"],
            "nivel_sr_referencia": nivel_ref, "nivel_sr_tipo_informado": trade.get("nivel_sr_tipo"),
            "lado_geometrico": lado,
            "tracado_preco": casado.get("preco") if casado else None,
            "tracado_id": casado.get("id_tracado") if casado else None,
            "diferenca_atr": diferenca_atr,
            "forte": casado.get("forte") if casado else None,
            "toques": casado.get("toques") if casado else None,
            "prob_bounce": casado.get("prob_bounce") if casado else None,
            "postura": casado.get("postura") if casado else None,
            "magnitude_esperada": casado.get("magnitude_esperada") if casado else None,
            "combustivel_score": casado.get("combustivel_score") if casado else None,
            "aproximacao_score": casado.get("aproximacao_score") if casado else None,
            "rejeicao_score": casado.get("rejeicao_score") if casado else None,
            "classificacao": classificacao,
        })

    resultado = pd.DataFrame(linhas, columns=COLUNAS_ADERENCIA_TRACADOS)
    persistencia.salvar_aderencia_tracados(resultado)
    return resultado


# Idem — recomputável via `detectar_padroes_comportamentais`, não é
# histórico do trade.
COLUNAS_PADROES_COMPORTAMENTAIS = [
    "tipo", "id_trade", "id_trade_anterior", "data_op", "ativo", "precisao", "detalhe",
]

# Janelas de `detectar_padroes_comportamentais` — primeiro palpite, não
# calibrado, mesmo espírito de `ADERENCIA_SR_ATR_*`/`SCORE_*`: ajustar
# depois que Jesué conferir os casos reais.
REVENGE_JANELA_MINUTOS = 30
TILT_MIN_TRADES = 3
TILT_JANELA_MINUTOS = 60


def _num_ou_zero(v) -> float:
    return 0.0 if v is None or (isinstance(v, float) and pd.isna(v)) else float(v)


def _avaliar_janela_temporal(anterior: dict, atual: dict, janela_minutos: int) -> tuple[str, str] | None:
    """
    Decide se `atual` está "logo depois" de `anterior` (mesmo ativo, já em
    ordem cronológica) — usa `datetime_entrada` real se ambos tiverem
    (precisão 'minuto', dentro de `janela_minutos`), senão cai pro proxy de
    dia (precisão 'dia', só `data_op` igual — a granularidade disponível
    hoje, já que nenhum trade real tem horário preciso ainda). Retorna
    `(precisao, descrição)` ou `None` se não estiver dentro da janela.
    """
    dt_ant, dt_atual = anterior.get("datetime_entrada"), atual.get("datetime_entrada")
    if pd.notna(dt_ant) and pd.notna(dt_atual):
        delta_min = (pd.Timestamp(dt_atual) - pd.Timestamp(dt_ant)).total_seconds() / 60
        if 0 <= delta_min <= janela_minutos:
            return "minuto", f"{delta_min:.0f} min depois"
        return None
    if anterior.get("data_op") == atual.get("data_op"):
        return "dia", "no mesmo dia"
    return None


def detectar_padroes_comportamentais(df: pd.DataFrame | None = None) -> pd.DataFrame:
    """
    Detecta revenge trading e tilt cascade nos trades reais, por ativo, em
    ordem cronológica (`data_op` + `id_trade` como desempate — assume que a
    ordem de `id_trade` reflete a ordem real dentro do dia, o que vale para
    a migração do xlsm por ter processado as linhas em ordem; não é
    garantia absoluta, só a melhor aproximação disponível sem horário real).

    Relatório de REVISÃO MANUAL, mesmo espírito de `avaliar_aderencia_tracados`/
    `reconciliar_com_mt5` — Jesué julga, nada se ajusta sozinho.

    Cada comparação decide sozinha a precisão via `_avaliar_janela_
    temporal`: usa minutos reais quando ambos os trades comparados têm
    `datetime_entrada` (hoje, nenhum tem — só a aba "Posição", sincronizada
    com o MT5, vai gerar isso daqui pra frente), senão cai pro proxy de dia
    (a granularidade real disponível agora). Não são dois sistemas
    separados — o mesmo código já funciona nos dois casos.

    FOMO entries NÃO é detectado aqui (ver plano da Fase 4): exige cruzar
    horário exato de entrada com movimento de preço, sem proxy de dia que
    faça sentido, e hoje não há nenhum trade com horário real pra validar.
    """
    if df is None:
        df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)].copy()

    linhas = []
    for ativo, grupo in reais.groupby("ativo", sort=False):
        trades = grupo.sort_values(["data_op", "id_trade"]).to_dict("records")

        # --- Revenge trading: trade M vs. o trade IMEDIATAMENTE anterior N
        # do mesmo ativo — reage à perda mais recente, não a uma perda
        # antiga qualquer.
        for i in range(1, len(trades)):
            n_trade, m_trade = trades[i - 1], trades[i]
            saldo_n = n_trade["saldo_operacao_reais"]
            if pd.isna(saldo_n) or saldo_n >= 0:
                continue
            lote_n, lote_m = _num_ou_zero(n_trade.get("lote")), _num_ou_zero(m_trade.get("lote"))
            if not (lote_m > lote_n):
                continue
            janela = _avaliar_janela_temporal(n_trade, m_trade, REVENGE_JANELA_MINUTOS)
            if janela is None:
                continue
            precisao, quando = janela
            linhas.append({
                "tipo": "revenge_trading", "id_trade": m_trade["id_trade"],
                "id_trade_anterior": n_trade["id_trade"], "data_op": m_trade["data_op"],
                "ativo": ativo, "precisao": precisao,
                "detalhe": (f"lote subiu de {lote_n:g} para {lote_m:g} {quando} após perda "
                            f"de R$ {saldo_n:+.2f} (trade #{n_trade['id_trade']})"),
            })

        # --- Tilt cascade: sequências de TILT_MIN_TRADES+ trades
        # consecutivos, começando numa perda, com lote NUNCA decrescendo E
        # crescendo de verdade em algum ponto (`houve_escalada`) — só
        # "não-decrescente" não basta: com lote=1 constante em TODO o
        # histórico real (nenhum trade jamais variou tamanho), essa
        # condição sozinha marcava qualquer dia de 3+ trades começando em
        # perda como "tilt", sem nenhuma escalada de verdade. "Tamanho
        # crescente" é a assinatura que o benchmark descreve — exigir isso
        # de verdade é o que distingue tilt de um dia comum com várias
        # entradas.
        i = 0
        while i < len(trades):
            if pd.isna(trades[i]["saldo_operacao_reais"]) or trades[i]["saldo_operacao_reais"] >= 0:
                i += 1
                continue
            sequencia = [trades[i]]
            precisoes_seq = []
            houve_escalada = False
            j = i + 1
            while j < len(trades):
                anterior, atual = sequencia[-1], trades[j]
                lote_ant = _num_ou_zero(anterior.get("lote"))
                lote_atual = _num_ou_zero(atual.get("lote"))
                if lote_atual < lote_ant:
                    break
                if lote_atual > lote_ant:
                    houve_escalada = True
                janela = _avaliar_janela_temporal(anterior, atual, TILT_JANELA_MINUTOS)
                if janela is None:
                    break
                precisoes_seq.append(janela[0])
                sequencia.append(atual)
                j += 1
            if len(sequencia) >= TILT_MIN_TRADES and houve_escalada:
                precisao = "minuto" if all(p == "minuto" for p in precisoes_seq) else "dia"
                ids_str = ", ".join(f"#{t['id_trade']}" for t in sequencia)
                lotes_str = "→".join(f"{_num_ou_zero(t.get('lote')):g}" for t in sequencia)
                linhas.append({
                    "tipo": "tilt_cascade", "id_trade": sequencia[-1]["id_trade"],
                    "id_trade_anterior": sequencia[0]["id_trade"], "data_op": sequencia[-1]["data_op"],
                    "ativo": ativo, "precisao": precisao,
                    "detalhe": (f"{len(sequencia)} trades em sequência ({ids_str}), lote {lotes_str}, "
                                f"iniciada em perda de R$ {sequencia[0]['saldo_operacao_reais']:+.2f}"),
                })
                i = j
            else:
                i += 1

    resultado = pd.DataFrame(linhas, columns=COLUNAS_PADROES_COMPORTAMENTAIS)
    persistencia.salvar_padroes_comportamentais(resultado)
    return resultado


def resumo_recente_para_ia(ativo: str, n: int = 5) -> str:
    """
    Bloco terso com as últimas `n` operações REAIS (não simuladas) do
    ativo, no mesmo estilo "linha objetiva" já usado por
    `ai_analyst.montar_contexto` — dá ao Mentor IA consciência de como
    Jesué tem operado ultimamente. Sem nenhuma lógica de correlação com o
    motor de S/R (isso é Fase 2/F do plano, deliberadamente fora de
    escopo aqui). Retorna string vazia se não houver trades ainda (diário
    recém-criado, ou nenhuma operação real deste ativo) — o chamador
    (`ai_analyst._montar_prompt`) simplesmente omite o bloco nesse caso.
    """
    df = listar_trades(ativo=ativo, is_simulated=False)
    if df.empty:
        return ""

    recentes = df.sort_values("data_op", ascending=False).head(n)
    linhas = []
    for _, trade in recentes.iterrows():
        tags = trade["estrategia_tags"]
        tags_str = ", ".join(tags) if hasattr(tags, "__iter__") and len(tags) else "—"
        saldo = trade["saldo_operacao_reais"]
        saldo_str = f"R$ {float(saldo):+.2f}" if pd.notna(saldo) else "—"
        linhas.append(
            f"- {trade['data_op']} | {trade.get('tipo_operacao') or '—'} | "
            f"{tags_str} | saída: {trade.get('tipo_saida') or '—'} | {saldo_str}"
        )
    return "ÚLTIMAS OPERAÇÕES REGISTRADAS NO DIÁRIO:\n" + "\n".join(linhas)


# =============================================================================
# POSIÇÕES ABERTAS — rascunho ao vivo do Diário (ver plano em
# C:\Users\jesue\.claude\plans\analise-o-bloco-de-glimmering-marble.md)
# =============================================================================
# Tabela SEPARADA de `diario_trades.parquet` (`posicoes_abertas.parquet`,
# ver persistencia.py) — uma linha por posição MT5 atualmente aberta ou
# recém-fechada aguardando confirmação. Ao contrário do diário principal,
# ESTA tabela é deliberadamente mutável: o dashboard principal escreve os
# campos vindos do MT5 a cada ciclo de sincronização, e o próprio usuário
# (via UI do Diário) vai escrevendo notas/tags/imagens enquanto acompanha
# a operação — inclusive depois que ela fecha, até decidir "Finalizar".
# Nada aqui grava em `diario_trades.parquet` diretamente; só
# `finalizar_posicao` faz a ponte, chamando `registrar_trade()` já
# existente, sem alterá-lo.

STATUS_POSICAO_ABERTA = "aberta"
STATUS_POSICAO_FECHADA_PENDENTE = "fechada_pendente"

COLUNAS_POSICOES_ABERTAS = [
    "id_posicao", "conta", "ativo", "contrato", "tipo_operacao", "volume",
    "preco_entrada", "datetime_entrada",
    "preco_atual", "pnl_pontos", "pnl_reais", "sl", "tp",
    "status",
    "preco_saida", "datetime_saida", "pnl_pontos_final", "pnl_reais_final",
    # PnL líquido em USD do fechamento (Fase 3 cTrader, 2026-08-11) — só
    # populado pra conta="cTrader" (ativo nativo USD); None sempre pra MT5.
    # `pnl_reais_final` já é o resultado da conversão via `taxa_wdo_proxima`
    # a partir deste valor — guardado à parte pra `finalizar_posicao`
    # também gravar `saldo_operacao_usd` no trade definitivo, igual o
    # import de extrato já faz.
    "pnl_usd_final",
    # Mesma flag/mesma semântica de COLUNAS_DIARIO acima, mas na linha de
    # rascunho — setada assim que a posição é criada (sincronizar_posicoes_
    # abertas/sincronizar_posicoes_ctrader), carregada por finalizar_posicao
    # pra decidir se zera saldo_operacao_reais/usd na hora de fechar.
    "ativo_pendente_revisao",
    "saida_estimada",
    "notas_cronologicas", "imagens_em_andamento",
    "estrategia_tags_preliminar", "sala_analise_preliminar",
    "alvo_pontos_preliminar", "stop_pontos_preliminar",
    "nivel_sr_referencia_preliminar", "resumo_operacional_preliminar",
    "emo_confianca_preliminar", "emo_humor_preliminar", "emo_energia_preliminar",
    "emo_atencao_preliminar", "emo_presenca_preliminar",
    # Autoavaliação (2026-08-03) — "Atenção" saiu da UI (mantido aqui só
    # pra trades antigos continuarem lendo o valor histórico, nunca mais
    # preenchido por trade novo); "Equilíbrio"/"Disciplina" são os 2 novos.
    "emo_equilibrio_preliminar", "emo_disciplina_preliminar",
    "tags_emocionais_preliminar", "sentimento_mercado_preliminar",
    # Checklist da Estratégia em Posição (2026-08-11, bug real: marcar os
    # itens e trocar de tela perdia tudo — a UI só guardava o estado num
    # dcc.Store em memória do browser, nunca gravava no rascunho). Mesmo
    # trio de campos que o trade finalizado já tem
    # (checklist_estrategia_slug/marcados/total, ver `_snapshot_playbook_
    # trade`), só que "_preliminar" — auto-salvo por
    # `auto_salvar_campos_em_andamento` igual todo campo `ea-*` de Posição.
    "checklist_estrategia_slug_preliminar", "checklist_estrategia_marcados_preliminar",
    "checklist_estrategia_total_preliminar",
    # RECONCILIAÇÃO DE POSIÇÃO ÓRFÃ (2026-08-24) — timestamp do 1º ciclo em
    # que a CORRETORA confirmou que não há mais posição neste instrumento,
    # enquanto esta linha ainda está `aberta`. Persistido no parquet DE
    # PROPÓSITO (não em memória): é justamente a perda de estado em memória
    # que causou 4 incidentes de "posição travada aberta pra sempre" — ver
    # `RECONCILIACAO_FLAT_SEGUNDOS` e a docstring de
    # `sincronizar_posicoes_ninjatrader`. `None` = corretora não confirmou
    # achatado (posição aberta de verdade, OU leitura falhou/desconhecida —
    # nunca confundir os dois).
    "flat_confirmado_desde",
    "criado_em", "atualizado_em",
]


def _pnl_pontos(tipo_operacao: str, preco_entrada: float, preco_ref: float) -> float:
    """Pontos ganhos/perdidos com o sinal certo conforme a direção — long:
    preço subiu = positivo; short: preço caiu = positivo."""
    bruto = preco_ref - preco_entrada
    return bruto if tipo_operacao == "long" else -bruto


def _pnl_pips(tipo_operacao: str, preco_entrada: float, preco_ref: float, ativo: str) -> float:
    """Mesmo sinal de `_pnl_pontos`, mas em pips (Fase 3 cTrader,
    2026-08-11) — `resultado_pontos` pra XAUUSD/EURUSD é medido em pips
    (`config_backtest.TAMANHO_PIP`), não em delta de preço bruto, pra ficar
    na MESMA escala do trade importado por extrato do mesmo ativo (decisão
    do Jesué). Ativo sem entrada em `TAMANHO_PIP` cai pro delta bruto
    (nunca deveria acontecer pra XAUUSD/EURUSD — defensivo)."""
    bruto = _pnl_pontos(tipo_operacao, preco_entrada, preco_ref)
    tamanho = cfg.TAMANHO_PIP.get(ativo)
    # round(): a divisão por um TAMANHO_PIP fracionário (0.01/0.0001) carrega
    # ruído de ponto flutuante (ex: -311.9999999999891 em vez de -312) — pips
    # são sempre um número inteiro por convenção (mesma fonte que a
    # importação de extrato usa), reportado cru na tela do Diário até
    # 2026-08-11 (bug real, print do Jesué).
    return round(bruto / tamanho, 5) if tamanho else bruto


# Tolerância pra considerar que o preço de saída "bateu" no stop/alvo/entrada
# — expressa como fração da distância entrada→alvo (ou entrada→stop, se não
# houver alvo), não um valor fixo em pontos, porque WIN e WDO têm escalas de
# preço bem diferentes. Primeiro palpite, não calibrado contra dado real
# ainda (poucas posições fechadas via MT5 até agora) — fácil de ajustar aqui.
TOLERANCIA_SAIDA_FRACAO = 0.1


def derivar_tipo_saida(tipo_operacao: str, preco_entrada, preco_saida, sl, tp) -> str:
    """Deriva `tipo_saida` comparando o preço de saída real com stop/alvo/
    entrada do MT5, em vez de depender de escolha manual do usuário — pedido
    do Jesué ("isso será feito na plataforma de operação"). Ordem de
    checagem: bateu o alvo -> 'gain'; bateu o stop -> 'stop'; saiu perto da
    entrada -> 'breakeven'; nenhum dos três -> 'manual' (fechou por conta
    própria, sem bater nível nenhum)."""
    if preco_saida is None or pd.isna(preco_saida) or preco_entrada is None or pd.isna(preco_entrada):
        return "manual"

    tem_tp = tp is not None and not pd.isna(tp)
    tem_sl = sl is not None and not pd.isna(sl)
    dist_referencia = abs(tp - preco_entrada) if tem_tp else (abs(sl - preco_entrada) if tem_sl else 0.0)
    tolerancia = dist_referencia * TOLERANCIA_SAIDA_FRACAO

    if tem_tp and abs(preco_saida - tp) <= tolerancia:
        return "gain"
    if tem_sl and abs(preco_saida - sl) <= tolerancia:
        return "stop"
    if tolerancia and abs(preco_saida - preco_entrada) <= tolerancia:
        return "breakeven"
    return "manual"


def _salvar_imagem_rascunho(conteudo_bytes: bytes, id_posicao: int, sequencia: int) -> str:
    """
    Salva um print da galeria de uma posição AINDA em rascunho — ao
    contrário de `salvar_imagem` (que assume 1 trade = 1 imagem, nome fixo
    por `id_trade`), aqui pode haver VÁRIOS prints pra mesma posição ao
    longo da operação, então `sequencia` entra no nome pra nunca um
    sobrescrever o outro. Mesmo redimensionamento de `salvar_imagem`,
    função separada de propósito (regra de nomeação diferente, e evita
    qualquer risco de colisão com mudanças em `salvar_imagem` feitas em
    paralelo por outra sessão).
    """
    cfg.PASTA_DIARIO_IMAGENS.mkdir(parents=True, exist_ok=True)
    imagem = Image.open(io.BytesIO(conteudo_bytes)).convert("RGB")
    if imagem.width > cfg.DIARIO_IMAGEM_LARGURA_MAX:
        nova_altura = int(imagem.height * cfg.DIARIO_IMAGEM_LARGURA_MAX / imagem.width)
        imagem = imagem.resize((cfg.DIARIO_IMAGEM_LARGURA_MAX, nova_altura), Image.LANCZOS)
    nome_arquivo = f"rascunho_{id_posicao}_{sequencia:02d}.png"
    imagem.save(cfg.PASTA_DIARIO_IMAGENS / nome_arquivo, format="PNG")
    return nome_arquivo


def _para_lista(valor) -> list:
    """`notas_cronologicas`/`imagens_em_andamento` voltam do parquet como
    numpy array (mesma pegadinha já documentada em `listar_trades` sobre
    `estrategia_tags`), ou `None` se a coluna nunca foi tocada — normaliza
    pra list Python de verdade antes de fazer `.append`."""
    if valor is None or isinstance(valor, str):
        return []
    return list(valor) if hasattr(valor, "__iter__") else []


COLUNAS_TICKETS_FINALIZADOS = ["id_posicao", "conta", "id_trade", "finalizado_em"]


def _marcar_tickets_finalizados(tickets: list[int], id_trade: int, conta: str = "MT5") -> None:
    """Registra que estes tickets MT5 já viraram um trade definitivo
    (`id_trade`) — chamado por `finalizar_posicao`/`finalizar_par_hedge`
    logo após `registrar_trade` ter sucesso. Usado por
    `sincronizar_posicoes_abertas` pra NUNCA MAIS ressuscitar esses tickets
    em `posicoes_abertas.parquet`, mesmo que o MT5 continue mostrando eles
    como abertos (achado real 2026-07-16: o BTG demora 1-2h pra cruzar as
    2 pernas de um par hedge via `DEAL_ENTRY_OUT_BY` — até lá, o ticket
    segue "aberto" pro MT5 mesmo já finalizado no Diário; sem essa marca,
    o próximo ciclo de sync redescobria o ticket como posição "nova" e
    reabria a pendência, permitindo finalizar o MESMO trade em duplicidade
    se clicado de novo — bug real, gerou os trades duplicados #154-158).

    `conta` (default "MT5", Fase 3 cTrader 2026-08-11) rotula de qual
    corretora é o `id_posicao` — necessário pra `_tickets_ja_finalizados_
    por_conta` nunca confundir um ticket MT5 com um id de posição cTrader
    que colida numericamente."""
    df = persistencia.carregar_tickets_finalizados()
    if df is None:
        df = pd.DataFrame(columns=COLUNAS_TICKETS_FINALIZADOS)
    agora = datetime.now()
    novas = pd.DataFrame(
        [{"id_posicao": t, "conta": conta, "id_trade": id_trade, "finalizado_em": agora} for t in tickets],
        columns=COLUNAS_TICKETS_FINALIZADOS,
    )
    df = pd.concat([df, novas], ignore_index=True)
    persistencia.salvar_tickets_finalizados(df)


def _tickets_ja_finalizados() -> set[int]:
    df = persistencia.carregar_tickets_finalizados()
    if df is None or df.empty:
        return set()
    return set(int(t) for t in df["id_posicao"])


def _tickets_ja_finalizados_por_conta() -> set[tuple[str, int]]:
    """Mesma fonte de `_tickets_ja_finalizados`, mas escopada por conta
    (Fase 3 cTrader, 2026-08-11) — usada por `finalizar_posicao` pra não
    confundir um `id_posicao` cTrader com um ticket MT5 que colida
    numericamente. Aditiva: `_tickets_ja_finalizados` (bare `set[int]`)
    continua existindo sem mudança pros seus outros 4 chamadores
    MT5-only (`reconciliar_com_mt5`, `finalizar_par_hedge`)."""
    df = persistencia.carregar_tickets_finalizados()
    if df is None or df.empty:
        return set()
    return set(zip(df["conta"].fillna("MT5"), (int(t) for t in df["id_posicao"])))


COLUNAS_TICKETS_IGNORADOS = ["id_posicao", "motivo", "ignorado_em"]


def ignorar_pendencia(id_editar, motivo: str = "") -> bool:
    """Marca uma operação REAL do MT5 como "não entra no Diário", em
    definitivo — some da lista PENDENTE e nunca mais volta.

    Necessário desde 2026-07-27: a reconciliação reporta como pendente toda
    operação real sem trade correspondente, então uma que o usuário
    conscientemente NÃO quer registrar reaparecia a cada ciclo, pra sempre. A
    única forma de calar era registrá-la — ou seja, aceitar justamente o que
    se queria recusar.

    Caso real que motivou: o relatório de performance da corretora é filtrado
    por CARTEIRA, então operações da conta que estão fora da carteira
    acompanhada não constam nele. O Jesué decidiu que o relatório é o guia até
    27/07 — essas operações existem no MT5, mas não fazem parte do Diário.

    `id_editar` aceita as duas formas da lista de pendências: ticket avulso ou
    par de hedge `"a-b"` (aí os 2 tickets são marcados). Reversível apagando a
    linha de `tickets_ignorados.parquet`.
    """
    texto = str(id_editar)
    partes = texto.split("-") if "-" in texto else []
    try:
        tickets = ([int(partes[0]), int(partes[1])] if len(partes) == 2
                   else [int(id_editar)])
    except (TypeError, ValueError):
        return False

    df = persistencia.carregar_tickets_ignorados()
    if df is None:
        df = pd.DataFrame(columns=COLUNAS_TICKETS_IGNORADOS)
    ja = set(df["id_posicao"]) if not df.empty else set()
    novas = [{"id_posicao": t, "motivo": motivo or None, "ignorado_em": datetime.now()}
             for t in tickets if t not in ja]
    if not novas:
        return True  # já estava ignorado — idempotente
    df = pd.concat([df, pd.DataFrame(novas, columns=COLUNAS_TICKETS_IGNORADOS)],
                   ignore_index=True)
    persistencia.salvar_tickets_ignorados(df)
    return True


def _tickets_ignorados() -> set[int]:
    df = persistencia.carregar_tickets_ignorados()
    if df is None or df.empty:
        return set()
    return set(int(t) for t in df["id_posicao"])


def _mapa_tickets_finalizados() -> dict[int, int]:
    """`{id_posicao_mt5: id_trade}` — o vínculo IDENTITÁRIO entre um ticket do
    MT5 e o trade que ele virou, gravado por `_marcar_tickets_finalizados`.

    Usado por `reconciliar_com_mt5`: é infinitamente mais confiável que o
    casamento heurístico por `(ativo, data)` de lá, e é a única forma de saber
    que as DUAS pernas de um par de hedge pertencem ao MESMO trade."""
    df = persistencia.carregar_tickets_finalizados()
    if df is None or df.empty:
        return {}
    return {int(t): int(i) for t, i in zip(df["id_posicao"], df["id_trade"])}


def sincronizar_posicoes_abertas(df_posicoes_mt5: pd.DataFrame | None) -> pd.DataFrame | None:
    """
    Diff entre as posições REALMENTE abertas agora no MT5
    (`mt5_loader.buscar_posicoes_abertas()`) e a tabela de rascunhos salva:
    ticket novo -> cria linha (`status='aberta'`); ticket que já era
    rastreado e continua aberto -> atualiza só os campos vindos do MT5
    (preço atual, pnl, sl/tp), nunca mexe nas notas/tags/imagens do
    usuário; ticket que sumiu -> resolve o fechamento real via
    `mt5_loader.buscar_execucoes_periodo`/`agrupar_posicoes` (últimas 24h)
    e marca `status='fechada_pendente'`.

    Não bloqueante (`persistencia.lock_posicoes_abertas()`): se outro
    processo está escrevendo, pula este ciclo em silêncio — isso roda num
    timer automático, não por ação do usuário, mesma filosofia do lock de
    atualização de candle. Retorna a tabela atualizada, ou None se pulou o
    ciclo por trava ocupada.
    """
    with persistencia.lock_posicoes_abertas() as adquirida:
        if not adquirida:
            return None

        df_atual = persistencia.carregar_posicoes_abertas()
        if df_atual is None:
            df_atual = pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)

        # Rescopo por conta (Fase 3 cTrader, 2026-08-11) — esta função só
        # gerencia posições da conta MT5; linhas de qualquer outra conta
        # (ex: cTrader, escritas por `sincronizar_posicoes_ctrader`) são
        # preservadas intactas e devolvidas ao arquivo sem serem tocadas.
        # `_com_conta_padrao` (persistencia.py) já garante que a coluna
        # sempre existe na leitura, com "MT5" pra linhas antigas/sem tag.
        mascara_mt5 = df_atual["conta"].fillna("MT5") == "MT5"
        df_outras_contas = df_atual[~mascara_mt5]
        df_atual = df_atual[mascara_mt5]

        linhas_por_id = {
            int(linha["id_posicao"]): linha.to_dict() for _, linha in df_atual.iterrows()
        }
        tickets_mt5 = set(int(t) for t in df_posicoes_mt5["ticket"]) if df_posicoes_mt5 is not None and not df_posicoes_mt5.empty else set()
        tickets_ja_finalizados = _tickets_ja_finalizados()

        # Purga qualquer ticket já finalizado que ainda esteja na tabela de
        # rascunhos por engano (ex: um ciclo de sync de um processo ainda
        # rodando com código antigo, entre finalizar e reiniciar — bug real
        # 2026-07-16: o guard abaixo, sozinho, só impedia CRIAR uma linha
        # nova pra um ticket tombstoned, mas não limpava uma que já tivesse
        # voltado por outro caminho). O tombstone é sempre a fonte de
        # verdade final — nunca deixa um ticket já finalizado "grudado" na
        # tabela de rascunhos pra sempre, autocura no ciclo seguinte.
        for ticket_zumbi in (set(linhas_por_id.keys()) & tickets_ja_finalizados):
            del linhas_por_id[ticket_zumbi]
        tickets_rastreados = set(linhas_por_id.keys())

        agora = datetime.now()

        if df_posicoes_mt5 is not None:
            for _, pos in df_posicoes_mt5.iterrows():
                ticket = int(pos["ticket"])
                pnl_pts = _pnl_pontos(pos["tipo_operacao"], pos["preco_entrada"], pos["preco_atual"])
                # None (nao 0.0) sem valor_ponto cadastrado — mesmo
                # tratamento que cTrader ja da a posicao aberta (pnl_reais
                # so None, nunca estimado errado). So entra nesse fallback
                # quando o MT5 nao mandou profit (raro; normalmente ja vem
                # pronto em pos["profit"]).
                valor_ponto = contas_ativos.valor_ponto(pos["ativo"])
                if pd.notna(pos["profit"]):
                    pnl_reais = float(pos["profit"])
                elif valor_ponto is None:
                    pnl_reais = None
                else:
                    pnl_reais = pnl_pts * valor_ponto * pos["volume"]

                if ticket in linhas_por_id:
                    linha = linhas_por_id[ticket]
                    # Auto-recuperação (2026-07-15): o MT5 é a fonte de
                    # verdade sobre o que está aberto AGORA — se este ticket
                    # aparece aqui mas a última sincronização o classificou
                    # como fechado, isso prova que aquela classificação
                    # estava errada (falha transitória de 1 ciclo do MT5,
                    # já documentada neste projeto como recorrente — ver
                    # buscar_posicoes_abertas). Reabre e limpa os campos de
                    # fechamento, nunca deixa um "fechamento fantasma"
                    # travado pra sempre esperando correção manual.
                    #
                    # BUG REAL (2026-07-17): esta condição não distinguia um
                    # fechamento genuinamente ESTIMADO/não confirmado
                    # (`saida_estimada=True` — aí sim pode ser um "fechamento
                    # fantasma" de 1 ciclo) de um fechamento REAL já
                    # confirmado via `buscar_execucoes_periodo`
                    # (`saida_estimada=False`, `preco_saida`/`datetime_saida`
                    # vieram de negócios de verdade). Como este ciclo roda a
                    # cada 3s (`interval-posicao-sync`) e o MT5 pode levar
                    # 1-2h pra parar de listar o ticket como aberto (mesmo
                    # atraso do BTG já documentado acima), QUALQUER posição
                    # `fechada_pendente` confirmada era revertida pra
                    # `aberta` (apagando `preco_saida`/`datetime_saida`
                    # reais) enquanto o usuário ainda estava preenchendo/
                    # revisando o formulário de classificação — clicar em
                    # "Finalizar e gravar no Diário" então lia dados já
                    # apagados e nunca gravava o trade (achado real: Jesué
                    # preencheu a correção de saída, clicou em finalizar, e
                    # nada foi salvo em `diario_trades.parquet`). Só
                    # auto-recuperar o que nunca foi confirmado.
                    if linha["status"] != STATUS_POSICAO_ABERTA and linha.get("saida_estimada"):
                        linha.update({
                            "status": STATUS_POSICAO_ABERTA,
                            "preco_saida": None, "datetime_saida": None,
                            "pnl_pontos_final": None, "pnl_reais_final": None,
                            "saida_estimada": False,
                        })
                    linha.update({
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pts,
                        "pnl_reais": pnl_reais, "sl": pos["sl"], "tp": pos["tp"],
                        "atualizado_em": agora,
                    })
                elif ticket in tickets_ja_finalizados:
                    # Já virou trade definitivo antes (ver
                    # _marcar_tickets_finalizados) — o MT5 ainda mostra
                    # aberto (BTG demora 1-2h pra cruzar as pernas), mas
                    # NUNCA mais rastreia como posição "nova"/pendente de
                    # novo. Sem isso, o mesmo trade podia ser finalizado
                    # em duplicidade (bug real 2026-07-16, gerou #154-158).
                    continue
                else:
                    # Auto-cadastro de ativo (2026-08-15) — ver
                    # contas_ativos.garantir_ativo_conhecido. Roda no
                    # callback Dash (thread normal), nunca dentro de uma
                    # thread de reactor — lock de arquivo é seguro aqui.
                    contas_ativos.garantir_ativo_conhecido(pos["ativo"], "MT5")
                    novo = {coluna: None for coluna in COLUNAS_POSICOES_ABERTAS}
                    novo.update({
                        "id_posicao": ticket, "conta": "MT5", "ativo": pos["ativo"], "contrato": pos["contrato"],
                        "tipo_operacao": pos["tipo_operacao"], "volume": pos["volume"],
                        "preco_entrada": pos["preco_entrada"], "datetime_entrada": pos["datetime_entrada"],
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pts, "pnl_reais": pnl_reais,
                        "sl": pos["sl"], "tp": pos["tp"],
                        "status": STATUS_POSICAO_ABERTA, "saida_estimada": False,
                        "ativo_pendente_revisao": contas_ativos.ativo_pendente_revisao(pos["ativo"]),
                        "notas_cronologicas": [], "imagens_em_andamento": [],
                        "criado_em": agora, "atualizado_em": agora,
                    })
                    linhas_por_id[ticket] = novo

        # BUG REAL (2026-07-17): quando `buscar_posicoes_abertas()` falha de
        # verdade (retorna `None` — não "zero posições", mas "não sabemos"),
        # `tickets_mt5` virava um `set()` vazio (linha acima) e TODO ticket
        # rastreado como `aberta` era lido como "sumiu do MT5 agora" — uma
        # falha transitória de conexão virava um fechamento fantasma em
        # massa (achado real: 6 tickets WDO marcados `fechada_pendente`/
        # `saida_estimada=True` no mesmo microssegundo, todos genuinamente
        # ainda abertos no MT5). Detecção de fechamento só pode rodar
        # quando `df_posicoes_mt5` é um resultado de verdade (mesmo que
        # vazio) — `None` significa "não sabemos", não "zero posições", e
        # deve pular este passo em silêncio, igual ao resto da função já
        # faz pra falha do MT5.
        tickets_fechados_agora = [
            tid for tid in tickets_rastreados
            if tid not in tickets_mt5 and (
                linhas_por_id[tid]["status"] == STATUS_POSICAO_ABERTA
                or (linhas_por_id[tid]["status"] == STATUS_POSICAO_FECHADA_PENDENTE
                    and linhas_por_id[tid]["saida_estimada"])
            )
        ] if df_posicoes_mt5 is not None else []
        if tickets_fechados_agora:
            # A janela precisa cobrir desde a perna IN mais antiga entre os
            # tickets a resolver — não um fixo "últimas 24h" — porque um
            # ticket pode ficar `saida_estimada=True` por mais de 1 dia
            # esperando o BTG rodar o cruzamento OUT_BY (achado real
            # 2026-07-16: uma janela fixa de 24h perdia a perna IN de um
            # ticket aberto há mais de 1 dia, e o retry nunca encontrava o
            # fechamento real por faltar a perna de entrada no resultado).
            entrada_mais_antiga = min(
                pd.Timestamp(linhas_por_id[tid]["datetime_entrada"]) for tid in tickets_fechados_agora
            )
            inicio = min(entrada_mais_antiga, agora - timedelta(hours=24)) - timedelta(minutes=5)
            try:
                df_deals = mt5_loader.buscar_execucoes_periodo(inicio, agora)
            except Exception:
                # Mesmo espírito do resto da função pra falha de MT5: uma
                # falha SÓ nesta etapa (detecção de fechamento) não pode
                # abortar a função inteira e impedir que posições novas/
                # ainda abertas (já lidas com sucesso acima) sejam
                # persistidas — bug real 2026-07-21, ver
                # dashboard.py::_sincronizar_posicoes_background.
                _log_sync.exception('Falha em buscar_execucoes_periodo (detecção de fechamento)')
                df_deals = None
            posicoes_fechadas = (
                mt5_loader.agrupar_posicoes(df_deals) if df_deals is not None
                else pd.DataFrame(columns=["position_id"])
            )
            for tid in tickets_fechados_agora:
                linha = linhas_por_id[tid]
                status_original = linha["status"]
                fechamento = posicoes_fechadas[posicoes_fechadas["position_id"] == tid] if not posicoes_fechadas.empty else posicoes_fechadas
                # `agrupar_posicoes` pode achar a perna IN do position_id mas
                # nenhuma perna OUT ainda (preco_saida=None) — isso NÃO é um
                # fechamento real, é o mesmo "não achei nada" do caso vazio
                # (achado real 2026-07-15, ao lado do bug de fuso horário).
                if not fechamento.empty and pd.notna(fechamento.iloc[0]["preco_saida"]):
                    f = fechamento.iloc[0]
                    pnl_pts_final = _pnl_pontos(linha["tipo_operacao"], linha["preco_entrada"], f["preco_saida"])
                    linha.update({
                        "preco_saida": f["preco_saida"], "datetime_saida": f["datetime_saida"],
                        "pnl_pontos_final": pnl_pts_final, "pnl_reais_final": float(f["profit_total"]),
                        "saida_estimada": False,
                    })
                elif status_original == STATUS_POSICAO_ABERTA:
                    # Não achou o fechamento real (raro — falha da API do MT5
                    # nesse ciclo, ou o negócio de fechamento nunca aparece no
                    # histórico da corretora pra esse ticket, caso confirmado
                    # em 2026-07-12 com 8 posições reais). Usa o último preço
                    # "ao vivo" como estimativa (melhor que nada pra exibição),
                    # mas `saida_estimada=True` marca explicitamente que este
                    # valor NÃO é confirmado — a UI deve avisar e travar a
                    # finalização até o usuário confirmar/corrigir manualmente
                    # (`corrigir_saida_rascunho`), nunca gravar isso no Diário
                    # como se fosse dado real.
                    linha.update({
                        "preco_saida": linha["preco_atual"], "datetime_saida": agora,
                        "pnl_pontos_final": linha["pnl_pontos"], "pnl_reais_final": linha["pnl_reais"],
                        "saida_estimada": True,
                    })
                # else: já estava fechada_pendente/estimada e ainda não achou
                # o fechamento real desta vez (achado 2026-07-16: o BTG pode
                # levar 1-2h pra rodar o cruzamento OUT_BY) — deixa como está
                # e tenta de novo no próximo ciclo, sem "chacoalhar" os campos
                # estimados à toa a cada 3s.
                linha["status"] = STATUS_POSICAO_FECHADA_PENDENTE
                linha["atualizado_em"] = agora

        df_final = pd.DataFrame(list(linhas_por_id.values()), columns=COLUNAS_POSICOES_ABERTAS)
        if not df_outras_contas.empty:
            df_final = pd.concat(
                [df_final, df_outras_contas[COLUNAS_POSICOES_ABERTAS]], ignore_index=True
            )
        persistencia.salvar_posicoes_abertas(df_final)
        return df_final


CONTA_MT5_CONTA2 = "MT5-Conta2"


def sincronizar_posicoes_abertas_mt5_conta2(df_posicoes_mt5: pd.DataFrame | None) -> pd.DataFrame | None:
    """
    Equivalente `sincronizar_posicoes_abertas` (acima) pra uma 2ª conta MT5
    hedging simultânea — "Conta 2", uma instalação MT5 separada da conta
    real que este projeto já opera. Uso ATUAL (2026-08-18): a conta
    simuladora da Copa BTG 2026 (competição de 30 dias). O identificador
    `CONTA_MT5_CONTA2` é deliberadamente genérico, não amarrado ao nome da
    competição — essa 2ª instalação MT5 sobrevive à Copa e pode servir
    outro propósito depois; "Copa BTG 2026" é só o nome da CARTEIRA
    (front-end) que aponta pra ela hoje, nunca o identificador técnico da
    conta/corretora. Rodada por um processo Python SEPARADO
    (`mt5_sync_conta2.py`) com sua própria conexão IPC a um 2º terminal
    MT5 instalado à parte — o pacote `MetaTrader5` só mantém 1 conexão por
    processo, então não dá pra reaproveitar a thread de sync da conta real
    dentro do mesmo processo do `dashboard.py`.

    Idêntica em espírito à função real, com 2 diferenças deliberadas:
    (1) tag `conta=CONTA_MT5_CONTA2` em vez de `"MT5"` — mantém as 2 contas
    hedging sempre separáveis no `posicoes_abertas.parquet` compartilhado
    (mesmo arquivo, mesmos locks de `persistencia.py`, cross-processo, já
    usado por 3 processos hoje); (2) dedup de ticket via
    `_tickets_ja_finalizados_por_conta()` (já existia, criada pra este tipo
    de colisão entre corretoras) em vez da `_tickets_ja_finalizados()`
    global — um ticket numericamente IGUAL na conta real e na Conta 2
    (contas diferentes do mesmo broker, sequências independentes) nunca se
    confundem.
    """
    with persistencia.lock_posicoes_abertas() as adquirida:
        if not adquirida:
            return None

        df_atual = persistencia.carregar_posicoes_abertas()
        if df_atual is None:
            df_atual = pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)

        mascara_conta2 = df_atual["conta"].fillna("MT5") == CONTA_MT5_CONTA2
        df_outras_contas = df_atual[~mascara_conta2]
        df_atual = df_atual[mascara_conta2]

        linhas_por_id = {
            int(linha["id_posicao"]): linha.to_dict() for _, linha in df_atual.iterrows()
        }
        tickets_mt5 = set(int(t) for t in df_posicoes_mt5["ticket"]) if df_posicoes_mt5 is not None and not df_posicoes_mt5.empty else set()
        tickets_ja_finalizados = {
            tid for (c, tid) in _tickets_ja_finalizados_por_conta() if c == CONTA_MT5_CONTA2
        }

        for ticket_zumbi in (set(linhas_por_id.keys()) & tickets_ja_finalizados):
            del linhas_por_id[ticket_zumbi]
        tickets_rastreados = set(linhas_por_id.keys())

        agora = datetime.now()

        if df_posicoes_mt5 is not None:
            for _, pos in df_posicoes_mt5.iterrows():
                ticket = int(pos["ticket"])
                pnl_pts = _pnl_pontos(pos["tipo_operacao"], pos["preco_entrada"], pos["preco_atual"])
                valor_ponto = contas_ativos.valor_ponto(pos["ativo"])
                if pd.notna(pos["profit"]):
                    pnl_reais = float(pos["profit"])
                elif valor_ponto is None:
                    pnl_reais = None
                else:
                    pnl_reais = pnl_pts * valor_ponto * pos["volume"]

                if ticket in linhas_por_id:
                    linha = linhas_por_id[ticket]
                    if linha["status"] != STATUS_POSICAO_ABERTA and linha.get("saida_estimada"):
                        linha.update({
                            "status": STATUS_POSICAO_ABERTA,
                            "preco_saida": None, "datetime_saida": None,
                            "pnl_pontos_final": None, "pnl_reais_final": None,
                            "saida_estimada": False,
                        })
                    linha.update({
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pts,
                        "pnl_reais": pnl_reais, "sl": pos["sl"], "tp": pos["tp"],
                        "atualizado_em": agora,
                    })
                elif ticket in tickets_ja_finalizados:
                    continue
                else:
                    # `garantir_ativo_conhecido(..., "MT5")` de propósito, não
                    # `CONTA_MT5_CONTA2` — é o MESMO instrumento (WIN/WDO) já
                    # catalogado sob a corretora "MT5", não um ativo novo;
                    # a função é no-op pra ativo já conhecido de qualquer forma.
                    contas_ativos.garantir_ativo_conhecido(pos["ativo"], "MT5")
                    novo = {coluna: None for coluna in COLUNAS_POSICOES_ABERTAS}
                    novo.update({
                        "id_posicao": ticket, "conta": CONTA_MT5_CONTA2, "ativo": pos["ativo"],
                        "contrato": pos["contrato"],
                        "tipo_operacao": pos["tipo_operacao"], "volume": pos["volume"],
                        "preco_entrada": pos["preco_entrada"], "datetime_entrada": pos["datetime_entrada"],
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pts, "pnl_reais": pnl_reais,
                        "sl": pos["sl"], "tp": pos["tp"],
                        "status": STATUS_POSICAO_ABERTA, "saida_estimada": False,
                        "ativo_pendente_revisao": contas_ativos.ativo_pendente_revisao(pos["ativo"]),
                        "notas_cronologicas": [], "imagens_em_andamento": [],
                        "criado_em": agora, "atualizado_em": agora,
                    })
                    linhas_por_id[ticket] = novo

        tickets_fechados_agora = [
            tid for tid in tickets_rastreados
            if tid not in tickets_mt5 and (
                linhas_por_id[tid]["status"] == STATUS_POSICAO_ABERTA
                or (linhas_por_id[tid]["status"] == STATUS_POSICAO_FECHADA_PENDENTE
                    and linhas_por_id[tid]["saida_estimada"])
            )
        ] if df_posicoes_mt5 is not None else []
        if tickets_fechados_agora:
            entrada_mais_antiga = min(
                pd.Timestamp(linhas_por_id[tid]["datetime_entrada"]) for tid in tickets_fechados_agora
            )
            inicio = min(entrada_mais_antiga, agora - timedelta(hours=24)) - timedelta(minutes=5)
            try:
                df_deals = mt5_loader.buscar_execucoes_periodo(inicio, agora)
            except Exception:
                _log_sync.exception('Falha em buscar_execucoes_periodo (MT5 Conta 2, detecção de fechamento)')
                df_deals = None
            posicoes_fechadas = (
                mt5_loader.agrupar_posicoes(df_deals) if df_deals is not None
                else pd.DataFrame(columns=["position_id"])
            )
            for tid in tickets_fechados_agora:
                linha = linhas_por_id[tid]
                status_original = linha["status"]
                fechamento = posicoes_fechadas[posicoes_fechadas["position_id"] == tid] if not posicoes_fechadas.empty else posicoes_fechadas
                if not fechamento.empty and pd.notna(fechamento.iloc[0]["preco_saida"]):
                    f = fechamento.iloc[0]
                    pnl_pts_final = _pnl_pontos(linha["tipo_operacao"], linha["preco_entrada"], f["preco_saida"])
                    linha.update({
                        "preco_saida": f["preco_saida"], "datetime_saida": f["datetime_saida"],
                        "pnl_pontos_final": pnl_pts_final, "pnl_reais_final": float(f["profit_total"]),
                        "saida_estimada": False,
                    })
                elif status_original == STATUS_POSICAO_ABERTA:
                    linha.update({
                        "preco_saida": linha["preco_atual"], "datetime_saida": agora,
                        "pnl_pontos_final": linha["pnl_pontos"], "pnl_reais_final": linha["pnl_reais"],
                        "saida_estimada": True,
                    })
                linha["status"] = STATUS_POSICAO_FECHADA_PENDENTE
                linha["atualizado_em"] = agora

        df_final = pd.DataFrame(list(linhas_por_id.values()), columns=COLUNAS_POSICOES_ABERTAS)
        if not df_outras_contas.empty:
            df_final = pd.concat(
                [df_final, df_outras_contas[COLUNAS_POSICOES_ABERTAS]], ignore_index=True
            )
        persistencia.salvar_posicoes_abertas(df_final)
        return df_final


def sincronizar_posicoes_ctrader(
    df_posicoes_ctrader: pd.DataFrame | None,
    deals_novos: pd.DataFrame | None,
) -> pd.DataFrame | None:
    """
    Equivalente cTrader (Fase 3, 2026-08-11) de `sincronizar_posicoes_
    abertas` — MAIS SIMPLES por construção: conta netting, sem pareamento
    de hedge, sem OUT_BY, no máximo 1 posição aberta por símbolo.
    `df_posicoes_ctrader` (`ctrader_openapi_loader.buscar_posicoes_
    abertas()`, formato `COLUNAS_POSICOES_ABERTAS_CTRADER`) só serve pra
    abrir posição nova (`status='aberta'`) e atualizar preço/pnl flutuante
    de quem já está rastreado. O FECHAMENTO é decidido só por
    `deals_novos` (`ctrader_openapi_loader.buscar_deals_periodo()`/deal ao
    vivo, mesmo formato `COLUNAS_DEALS_CTRADER`) — qualquer deal
    `eh_fechamento=True` cujo `position_id` ainda esteja `aberta` fecha a
    posição na hora, SEM esperar o reconcile confirmar o sumiço (BUG REAL
    2026-08-11, ver comentário mais abaixo: o reconcile só chega a cada
    30s e a fila de deals é drenada a cada 3s — gatear o fechamento em
    "os dois concordarem no mesmo ciclo" descartava o deal antes do
    reconcile alcançar, travando a posição em `aberta` pra sempre). Usa
    `pnl_liquido_usd`/`preco_entrada_fechamento` já calculados pela
    própria corretora (`ProtoOADeal.closePositionDetail`), nunca
    reconstrói PnL a partir de preço×volume por conta própria.

    Rescopada por `conta` (mesmo padrão de `sincronizar_posicoes_abertas`,
    ver comentário lá) — só toca linhas `conta=="cTrader"`, preserva
    qualquer outra conta intacta no arquivo compartilhado.

    Não bloqueante (`persistencia.lock_posicoes_abertas()`): se outro
    processo está escrevendo, pula este ciclo em silêncio. Retorna a
    tabela atualizada, ou None se pulou o ciclo por trava ocupada.
    """
    with persistencia.lock_posicoes_abertas() as adquirida:
        if not adquirida:
            return None

        df_atual = persistencia.carregar_posicoes_abertas()
        if df_atual is None:
            df_atual = pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)

        mascara_ctrader = df_atual["conta"].fillna("MT5") == "cTrader"
        df_outras_contas = df_atual[~mascara_ctrader]
        df_atual = df_atual[mascara_ctrader]

        linhas_por_id = {
            int(linha["id_posicao"]): linha.to_dict() for _, linha in df_atual.iterrows()
        }
        tickets_ja_finalizados = {
            id_ for (conta, id_) in _tickets_ja_finalizados_por_conta() if conta == "cTrader"
        }

        # Mesma auto-cura de `sincronizar_posicoes_abertas` — nunca deixa
        # um id já finalizado grudado no rascunho.
        for id_zumbi in (set(linhas_por_id.keys()) & tickets_ja_finalizados):
            del linhas_por_id[id_zumbi]

        agora = datetime.now()

        if df_posicoes_ctrader is not None:
            for _, pos in df_posicoes_ctrader.iterrows():
                ticket = int(pos["ticket"])
                pnl_pips = _pnl_pips(pos["tipo_operacao"], pos["preco_entrada"], pos["preco_atual"], pos["ativo"])
                if ticket in linhas_por_id:
                    linhas_por_id[ticket].update({
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pips,
                        # Sem feed de PnL flutuante em reais pra posição
                        # AINDA aberta (a corretora só informa grossProfit
                        # no fechamento, via closePositionDetail — ver
                        # docstring) — fica None até fechar, nunca estimado.
                        "pnl_reais": None,
                        "sl": pos["sl"], "tp": pos["tp"], "atualizado_em": agora,
                    })
                elif ticket in tickets_ja_finalizados:
                    continue
                else:
                    # Auto-cadastro de ativo (2026-08-15) — ver
                    # contas_ativos.garantir_ativo_conhecido. Só chega
                    # aqui pra um símbolo genuinamente novo desde que
                    # _apos_symbols (ctrader_openapi_loader.py) parou de
                    # descartar símbolo desconhecido.
                    contas_ativos.garantir_ativo_conhecido(pos["ativo"], "cTrader")
                    novo = {coluna: None for coluna in COLUNAS_POSICOES_ABERTAS}
                    novo.update({
                        "id_posicao": ticket, "conta": "cTrader", "ativo": pos["ativo"],
                        "contrato": pos["contrato"], "tipo_operacao": pos["tipo_operacao"],
                        "volume": pos["volume"], "preco_entrada": pos["preco_entrada"],
                        "datetime_entrada": pos["datetime_entrada"],
                        "preco_atual": pos["preco_atual"], "pnl_pontos": pnl_pips, "pnl_reais": None,
                        "sl": pos["sl"], "tp": pos["tp"],
                        "status": STATUS_POSICAO_ABERTA, "saida_estimada": False,
                        "ativo_pendente_revisao": contas_ativos.ativo_pendente_revisao(pos["ativo"]),
                        "notas_cronologicas": [], "imagens_em_andamento": [],
                        "criado_em": agora, "atualizado_em": agora,
                    })
                    linhas_por_id[ticket] = novo

        # BUG REAL 2026-08-11 (posição 291630420 ficou presa em "aberta"
        # ~3min depois de fechar de verdade, mesmo com a corretora já sem
        # ela no reconcile e o deal de fechamento já existindo no histórico
        # — achado ao investigar reclamação do Jesué): a versão anterior só
        # processava um fechamento quando `tickets_fechados_agora` (deriva
        # do snapshot de `ProtoOAReconcileReq`, que só chega a cada 30s)
        # E `deals_novos` (drenado da fila a cada 3s por
        # `_sincronizar_ctrader_background`, SEMPRE consumido inteiro no
        # ciclo, usado ou não) concordavam NO MESMO CICLO. Como os dois têm
        # cadências diferentes, o caminho normal é o deal chegar (via push
        # ao vivo, quase instantâneo) VÁRIOS ciclos de 3s antes do reconcile
        # de 30s seguinte confirmar o sumiço — nesse meio tempo o deal era
        # descartado (fila já drenada) sem nunca ser reaproveitado, e depois
        # que o reconcile finalmente atualizava, `deals_pos` vinha vazio
        # pra sempre (o dado já tinha sido jogado fora). Fix: o deal de
        # fechamento agora é o sinal AUTORITATIVO por si só — processa
        # direto pra qualquer ticket ainda rastreado como `aberta`, sem
        # depender do reconcile ter "concordado" no mesmo ciclo.
        if deals_novos is not None and not deals_novos.empty:
            # dedupe por deal_id (Fase 3, 2026-08-11) — o push ao vivo e o
            # backfill periódico (rede de segurança pro push, ver
            # ctrader_openapi_loader._ClientePersistente) alimentam o MESMO
            # acumulador; sem isso, o mesmo deal de fechamento entrando
            # duas vezes dobraria o pnl_liquido_usd somado abaixo.
            deals_novos = deals_novos.drop_duplicates(subset="deal_id")
            fechamentos = deals_novos[deals_novos["eh_fechamento"]]
            for tid in {int(t) for t in fechamentos["position_id"].unique()}:
                if tid not in linhas_por_id or linhas_por_id[tid]["status"] != STATUS_POSICAO_ABERTA:
                    continue
                linha = linhas_por_id[tid]
                deals_pos = fechamentos[fechamentos["position_id"] == tid]
                deals_pos = deals_pos.sort_values("datetime_execucao")
                ultimo = deals_pos.iloc[-1]
                pnl_usd_liquido = float(deals_pos["pnl_liquido_usd"].sum())
                pnl_pips_final = _pnl_pips(
                    linha["tipo_operacao"], float(ultimo["preco_entrada_fechamento"]),
                    float(ultimo["preco"]), linha["ativo"],
                )
                saldo_reais = converter_usd_para_reais(pnl_usd_liquido, ultimo["datetime_execucao"])
                linha.update({
                    "preco_saida": ultimo["preco"], "datetime_saida": ultimo["datetime_execucao"],
                    "pnl_pontos_final": pnl_pips_final,
                    "pnl_usd_final": pnl_usd_liquido, "pnl_reais_final": saldo_reais,
                    "saida_estimada": False,
                    "status": STATUS_POSICAO_FECHADA_PENDENTE, "atualizado_em": agora,
                })

        df_final = pd.DataFrame(list(linhas_por_id.values()), columns=COLUNAS_POSICOES_ABERTAS)
        if not df_outras_contas.empty:
            df_final = pd.concat(
                [df_final, df_outras_contas[COLUNAS_POSICOES_ABERTAS]], ignore_index=True
            )
        persistencia.salvar_posicoes_abertas(df_final)
        return df_final


def sincronizar_posicoes_ninjatrader(
    conta: str,
    posicoes_atuais: dict,
    fechamentos_novos: list,
    flat_confirmado: set | None = None,
    fallback_saida: dict | None = None,
) -> pd.DataFrame | None:
    """
    Integração NinjaTrader (treino pra aprovação de conta Apex, 2026-08-12)
    — via ATI, mesma disciplina de escopo por `conta` de
    `sincronizar_posicoes_ctrader` (só toca linhas `conta==conta`, concatena
    o resto de volta intocado).

    Diferente de MT5 (`positions_get()`) e cTrader (`ProtoOAReconcileReq`),
    a ATI não tem uma chamada de "lista todas as posições abertas" — o
    chamador (a thread de sync em `dashboard.py`) consulta uma watchlist
    fixa de instrumentos (`config_backtest.ATIVOS_NINJATRADER`) e monta:

    - `posicoes_atuais`: `{ativo: {'direcao': int, 'preco_entrada': float}}`
      — SEM entrada pra um ativo = sem posição aberta agora (equivalente a
      `MarketPosition() == 0`). `direcao` é quantidade líquida COM SINAL
      (confirmado empiricamente 2026-08-12 contra fechamento parcial real:
      2 contratos abertos, 1 coberto por alvo, `MarketPosition` caiu de -2
      pra -1 — não é só direção -1/0/1).
    - `fechamentos_novos`: lista de `{'ativo', 'preco_saida', 'pnl_usd',
      'datetime_execucao'}` já resolvidos pelo chamador (delta de
      `RealizedPnL(conta)` entre ciclos + `AvgFillPrice`/`Filled` da ordem
      que virou "Filled" desde o último ciclo — mecanismo validado ao vivo
      nesta sessão contra um fechamento parcial real).

    ACHADO REAL 2026-08-12 (bracket order com alvo parcial): o `id_posicao`
    da ATI não existe no nível de "posição líquida" (só no nível de ORDEM
    individual, que não é o que rastreamos aqui) — por isso `id_posicao`
    pra esta conta é um pseudo-ticket sintético (epoch em segundos no
    momento em que a posição foi detectada pela primeira vez), NUNCA
    reaproveitado entre corretoras (mesma proteção de `(conta, id_posicao)`
    já usada pra MT5/cTrader colidirem sem se confundir).

    ACHADO REAL 2026-08-12 (fechamento PARCIAL, não só total): a mesma
    posição pode reduzir de tamanho aos poucos (cada perna de um bracket
    fechando em momentos diferentes) sem nunca "sumir" de `posicoes_
    atuais` até a última perna. Por isso `pnl_usd_final`/`pnl_reais_final`
    aqui são ACUMULADORES, não "grava uma vez só" (diferente de MT5/
    cTrader, que não têm fechamento parcial nos fluxos já construídos) —
    cada fechamento parcial SOMA em cima do que já estava acumulado, e uma
    nota automática em `notas_cronologicas` deixa cada perna visível pro
    Jesué, nunca silenciosa. Só na perna que FECHA de vez (`ativo` some de
    `posicoes_atuais`) o `status` vira `fechada_pendente`.

    ================================================================
    REDE DE SEGURANÇA — RECONCILIAÇÃO DE POSIÇÃO ÓRFÃ (2026-08-24)
    ================================================================
    `flat_confirmado`: conjunto de ativos que a CORRETORA confirmou sem
    posição neste ciclo (`ninjatrader_loader.estado_posicao` devolveu
    `'achatado'`, não `'desconhecido'`) — o chamador só deve incluir um
    ativo aqui se a conectividade estiver comprovada por outra via.
    `fallback_saida`: `{ativo: {'preco_saida': float}}` — melhor preço de
    saída conhecido SEM depender de estado perecível (via
    `ninjatrader_loader.ultimo_fill`).

    POR QUE ISTO EXISTE (4 incidentes, 4 gatilhos diferentes, 1 doença só —
    2026-08-13, 08-14, 08-23, 08-24): a detecção NORMAL de fechamento
    depende de um delta de `RealizedPnL` entre 2 ciclos CONSECUTIVOS, com
    a baseline (`estado['ninjatrader_pnl_realizado_anterior']`) e os ids de
    ordem já vistos (`estado['ninjatrader_pedidos_conhecidos']`) vivendo
    APENAS em memória do `dashboard.py`. É um mecanismo de tiro único: se
    o ciclo exato em que o delta aparece for perdido por QUALQUER motivo
    (restart do processo — a 1ª rodada absorve tudo na baseline sem
    resolver nada —, contenção de trava do parquet, exceção na ATI, troca
    de slug da conta), o fechamento se torna irrecuperável e esta função
    caía no ramo "sem confirmação nesta rodada, tenta de novo no próximo
    ciclo" — que NUNCA mais podia dar certo, porque o delta que ele espera
    já foi consumido. Resultado: linha travada em `aberta` pra sempre, com
    o sync rodando normalmente e ZERO erro no log.

    Cada um dos 4 incidentes foi corrigido no gatilho específico e voltou
    por outro gatilho. A correção real é parar de tratar "a corretora diz
    que não há posição" como informação descartável: esse sinal é
    autoritativo e NÃO é perecível. Se ele se sustentar por
    `cfg.RECONCILIACAO_FLAT_SEGUNDOS`, a posição é fechada à força com o
    preço do último fill real, `saida_estimada=True` e uma nota automática
    explicando — nunca em silêncio, e nunca "aberta pra sempre".
    """
    flat_confirmado = set(flat_confirmado or ())
    fallback_saida = fallback_saida or {}
    with persistencia.lock_posicoes_abertas() as adquirida:
        if not adquirida:
            return None

        df_atual = persistencia.carregar_posicoes_abertas()
        if df_atual is None:
            df_atual = pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)

        mascara_nt = df_atual["conta"].fillna("MT5") == conta
        df_outras_contas = df_atual[~mascara_nt]
        df_nt = df_atual[mascara_nt]

        # Sem ticket nativo — indexa por ativo direto (só faz sentido
        # enquanto no máximo 1 posição por instrumento estiver aberta ao
        # mesmo tempo, que é a garantia da própria ATI/NinjaTrader:
        # `MarketPosition` é sempre a quantidade LÍQUIDA de um instrumento).
        linhas_abertas_por_ativo = {
            linha["ativo"]: linha.to_dict() for _, linha in df_nt.iterrows()
            if linha["status"] == STATUS_POSICAO_ABERTA
        }
        linhas_finais = list(df_nt[df_nt["status"] != STATUS_POSICAO_ABERTA].to_dict("records"))
        agora = datetime.now()
        fechamentos_por_ativo = {f["ativo"]: f for f in (fechamentos_novos or [])}

        for ativo, pos in (posicoes_atuais or {}).items():
            fechamento = fechamentos_por_ativo.get(ativo)
            if ativo in linhas_abertas_por_ativo:
                linha = linhas_abertas_por_ativo.pop(ativo)
                if fechamento is not None:
                    # Fechamento PARCIAL — a posição continua aberta (ainda
                    # apareceu em `posicoes_atuais`), mas uma perna já
                    # realizou PnL de verdade. Acumula, nunca sobrescreve.
                    acumulado = (linha.get("pnl_usd_final") or 0.0) + fechamento["pnl_usd"]
                    linha["pnl_usd_final"] = acumulado
                    linha["pnl_reais_final"] = converter_usd_para_reais(acumulado, fechamento["datetime_execucao"])
                    notas = _para_lista(linha.get("notas_cronologicas"))
                    notas.append({
                        "hora": fechamento["datetime_execucao"].isoformat() if hasattr(fechamento["datetime_execucao"], "isoformat") else str(fechamento["datetime_execucao"]),
                        "texto": f"Fechamento parcial (sync automático): preço {fechamento['preco_saida']:.2f}, "
                                 f"PnL US$ {fechamento['pnl_usd']:+.2f}.",
                    })
                    linha["notas_cronologicas"] = notas
                linha.update({
                    "preco_atual": pos["preco_entrada"],
                    "volume": abs(pos["direcao"]),
                    "tipo_operacao": "long" if pos["direcao"] > 0 else "short",
                    # A corretora está reportando a posição VIVA agora —
                    # zera qualquer relógio de reconciliação em andamento
                    # (ex: leitura achatada transitória num ciclo isolado).
                    "flat_confirmado_desde": None,
                    "atualizado_em": agora,
                })
                linhas_finais.append(linha)
            else:
                # Auto-cadastro de ativo (2026-08-15) — paridade com MT5/
                # cTrader (ver linhas equivalentes em sincronizar_posicoes_
                # abertas/sincronizar_posicoes_ctrader). Gap real: faltava
                # aqui até 2026-08-20 — a ATI não tem "lista todas as
                # posições" (só consulta por instrumento JÁ conhecido na
                # watchlist da Carteira, ver `contas_ativos.ativos_da_conta`),
                # então isto só pega um instrumento que o Jesué já
                # ADICIONOU na Carteira mas ainda não completou o cadastro
                # do Ativo — não é auto-descoberta de verdade (a ATI não
                # expõe isso), é o mesmo "marca pendente até revisar" que
                # MT5/cTrader já têm.
                contas_ativos.garantir_ativo_conhecido(ativo, "NinjaTrader")
                novo_id = int(agora.timestamp())
                nova = {coluna: None for coluna in COLUNAS_POSICOES_ABERTAS}
                nova.update({
                    "id_posicao": novo_id, "conta": conta, "ativo": ativo, "contrato": ativo,
                    "tipo_operacao": "long" if pos["direcao"] > 0 else "short",
                    "volume": abs(pos["direcao"]), "preco_entrada": pos["preco_entrada"],
                    "datetime_entrada": agora, "preco_atual": pos["preco_entrada"],
                    "pnl_usd_final": 0.0,
                    "status": STATUS_POSICAO_ABERTA, "saida_estimada": False,
                    "notas_cronologicas": [], "imagens_em_andamento": [],
                    "ativo_pendente_revisao": contas_ativos.ativo_pendente_revisao(ativo),
                    "criado_em": agora, "atualizado_em": agora,
                })
                linhas_finais.append(nova)

        # O que sobrou em `linhas_abertas_por_ativo` estava aberto e não
        # apareceu mais em `posicoes_atuais` — fechou de vez (última perna
        # ou fechamento total direto).
        for ativo, linha in linhas_abertas_por_ativo.items():
            fechamento = fechamentos_por_ativo.get(ativo)
            if fechamento is None:
                # Sumiu de `posicoes_atuais` mas ainda sem confirmação do
                # preço/PnL final nesta rodada. ANTES (até 2026-08-24) isto
                # simplesmente re-anexava a linha "pra tentar de novo no
                # próximo ciclo" — e era exatamente aqui que a posição
                # ficava travada em `aberta` PRA SEMPRE, porque o próximo
                # ciclo nunca mais teria o delta perecível que ele espera.
                # Ver "REDE DE SEGURANÇA" na docstring.
                if ativo not in flat_confirmado:
                    # A corretora NÃO confirmou achatado (leitura falhou/
                    # desconhecida) — não conta tempo, não fecha nada.
                    linhas_finais.append(linha)
                    continue

                desde = linha.get("flat_confirmado_desde")
                if desde is None or pd.isna(desde):
                    # 1ª confirmação: só carimba o relógio (persistido no
                    # parquet, sobrevive a restart de propósito).
                    linha["flat_confirmado_desde"] = agora
                    linhas_finais.append(linha)
                    continue

                desde = pd.to_datetime(desde)
                if (agora - desde).total_seconds() < cfg.RECONCILIACAO_FLAT_SEGUNDOS:
                    # Ainda dentro da carência — dá tempo do caminho normal
                    # resolver com o preço EXATO antes de inferir.
                    linhas_finais.append(linha)
                    continue

                alvo = fallback_saida.get(ativo) or {}
                # Aceita as 2 formas: `preco_saida` (mesmo formato de
                # `fechamentos_novos`) e `preco_medio` (formato cru devolvido
                # por `ninjatrader_loader.ultimo_fill`, o produtor canônico).
                preco_saida = alvo.get("preco_saida")
                if preco_saida is None:
                    preco_saida = alvo.get("preco_medio")
                if preco_saida is None:
                    # Confirmado achatado, carência vencida, mas sem
                    # NENHUM preço real pra usar — não inventa número.
                    # Fica aberta e o log/UI mostram a pendência.
                    linhas_finais.append(linha)
                    continue

                pnl_pontos_final = _pnl_pontos(linha["tipo_operacao"], linha["preco_entrada"], preco_saida)
                valor_ponto = contas_ativos.valor_ponto(ativo)
                volume = abs(linha.get("volume") or 0) or 1
                pnl_usd_reconciliado = (
                    None if valor_ponto is None else pnl_pontos_final * valor_ponto * volume
                )
                pnl_usd_total = (linha.get("pnl_usd_final") or 0.0) + (pnl_usd_reconciliado or 0.0)
                notas = _para_lista(linha.get("notas_cronologicas"))
                notas.append({
                    "hora": agora.isoformat(),
                    "texto": (
                        f"Fechamento RECONCILIADO automaticamente: a corretora confirmou "
                        f"que não havia mais posição em {ativo} por mais de "
                        f"{cfg.RECONCILIACAO_FLAT_SEGUNDOS}s, mas o ciclo de sync não capturou "
                        f"o fechamento em tempo real. Preço de saída {preco_saida:.2f} veio do "
                        f"último preenchimento real da conta na ATI"
                        + (f" (ordem {alvo['order_id']})" if alvo.get("order_id") else "")
                        + ". Confira o preço e o resultado antes de finalizar."
                    ),
                })
                linha.update({
                    "preco_saida": preco_saida, "datetime_saida": agora,
                    "pnl_pontos_final": pnl_pontos_final,
                    "pnl_usd_final": pnl_usd_total,
                    "pnl_reais_final": converter_usd_para_reais(pnl_usd_total, agora),
                    # `True` de propósito: o PREÇO é um fill real, mas a
                    # ATRIBUIÇÃO dele a esta posição é inferida — o Jesué
                    # tem que ver isso marcado, não engolir como confirmado.
                    "saida_estimada": True,
                    "notas_cronologicas": notas,
                    "status": STATUS_POSICAO_FECHADA_PENDENTE, "atualizado_em": agora,
                })
                linhas_finais.append(linha)
                continue
            pnl_usd_total = (linha.get("pnl_usd_final") or 0.0) + fechamento["pnl_usd"]
            pnl_pontos_final = _pnl_pontos(linha["tipo_operacao"], linha["preco_entrada"], fechamento["preco_saida"])
            linha.update({
                "preco_saida": fechamento["preco_saida"], "datetime_saida": fechamento["datetime_execucao"],
                "pnl_pontos_final": pnl_pontos_final,
                "pnl_usd_final": pnl_usd_total,
                "pnl_reais_final": converter_usd_para_reais(pnl_usd_total, fechamento["datetime_execucao"]),
                "saida_estimada": False,
                "status": STATUS_POSICAO_FECHADA_PENDENTE, "atualizado_em": agora,
            })
            linhas_finais.append(linha)

        df_final = pd.DataFrame(linhas_finais, columns=COLUNAS_POSICOES_ABERTAS)
        if not df_outras_contas.empty:
            df_final = pd.concat(
                [df_final, df_outras_contas[COLUNAS_POSICOES_ABERTAS]], ignore_index=True
            )
        persistencia.salvar_posicoes_abertas(df_final)
        return df_final


def detectar_pares_hedge(df_posicoes: pd.DataFrame, conta_alvo: str | None = None) -> list[dict]:
    """
    Agrupa posições opostas (long+short) do MESMO contrato exato (ex:
    WDOQ26, não só WDO — evita casar meses de vencimento diferentes) e
    MESMO volume como 1 trade líquido — achado real 2026-07-15: a conta é
    hedging (não netting), então uma ordem OCO (SL/TP) que dispara vira uma
    posição NOVA e independente no MT5 em vez de fechar a original (2
    posições opostas coexistindo, nunca 1 só). Pura, sem I/O — mesmo padrão
    de `avaliar_aderencia_tracados`/`detectar_padroes_comportamentais` (computada
    fresca a cada render, nunca persistida à parte).

    Considera elegíveis posições com status `aberta` OU
    `fechada_pendente` — um par pode existir mesmo que a perna de ENTRADA
    ainda não tenha sido corrigida pelo ciclo de sync seguinte (ver
    auto-recuperação em `sincronizar_posicoes_abertas`).

    A perna aberta PRIMEIRO (menor `datetime_entrada`) é a "entrada" do
    trade líquido (direção dela vira a direção do trade); a perna mais
    NOVA é a "saída" (economicamente equivale a fechar a primeira no preço
    da segunda). Volume diferente = sem par nesta v1 (hedge parcial fica
    documentado como fora de escopo, não silenciosamente errado).

    Achado real 2026-07-22 (dia em que todas as posições fecharam): quando
    a perna de SAÍDA (a que nasceu do SL/TP de A) TAMBÉM fecha por conta
    própria, ela passa a ter um resultado econômico PRÓPRIO (da entrada
    dela até o fechamento real/estimado dela) — diferente de simplesmente
    usar o preço de ENTRADA dela como "saída confirmada" de A (o que é só
    uma aproximação válida enquanto ela ainda está aberta). As duas coisas
    continuam representando 1 ÚNICA operação do ponto de vista do usuário
    (pedido dele: "não quero sujeira do MT5 no diário, quero 1 linha por
    operação"), então o par continua sendo formado nos dois casos — só o
    CÁLCULO muda:
    - Se a perna de saída ainda está `aberta`: usa o preço de ENTRADA dela
      como fechamento de A (matemática exata pra um hedge travado — o P&L
      combinado das 2 pernas é invariante ao preço de mercado atual).
    - Se a perna de saída TAMBÉM já fechou (`fechada_pendente`, e a perna
      de entrada também): soma o resultado JÁ REAL/estimado de cada perna
      (`pnl_reais_final` de cada uma) — nunca descarta o que a perna de
      saída rendeu depois de "nascer". `saida_estimada` do par vira True
      se qualquer uma das pernas ainda depende de estimativa (preço real
      de fechamento ainda não confirmado pelo cruzamento do MT5).

    Considera elegíveis posições com status `aberta` OU
    `fechada_pendente` — um par pode existir mesmo que a perna de ENTRADA
    ainda não tenha sido corrigida pelo ciclo de sync seguinte (ver
    auto-recuperação em `sincronizar_posicoes_abertas`).

    A perna aberta PRIMEIRO (menor `datetime_entrada`) é a "entrada" do
    trade líquido (direção dela vira a direção do trade); a perna mais
    NOVA é a "saída" (economicamente equivale a fechar a primeira no preço
    da segunda). Volume diferente = sem par nesta v1 (hedge parcial fica
    documentado como fora de escopo, não silenciosamente errado).

    As 2 pernas também precisam ter aberto no MESMO DIA de pregão (bug real
    2026-07-27, ver comentário no loop de candidatos) — um par de hedge nasce
    sempre no mesmo pregão, e sem essa trava o pareamento fabricava trades
    misturando entrada de um dia com saída de outro.

    Retorna uma lista de dicts, um por par encontrado — cada posição só
    entra em NO MÁXIMO 1 par (a primeira correspondência de mesmo volume
    disponível).
    """
    if df_posicoes is None or df_posicoes.empty:
        return []

    # Pareamento de hedge só faz sentido pra conta HEDGING — uma conta
    # netting (cTrader/NinjaTrader) nunca produz o artefato de posições
    # opostas coexistindo que esta função resolve (2026-08-04). Gerenciamento
    # de Contas e Carteiras (2026-08-14): filtro agora é por `tipo_execucao`
    # de verdade (ver `_filtrar_por_tipo_execucao`), não mais hardcoded
    # `conta=="MT5"` — mesmo comportamento hoje (MT5 é a única hedging),
    # mas pronto pra qualquer corretora nova sem editar este código.
    # `conta_alvo` (2ª conta MT5, "Conta 2") — quando informado, escopa direto por
    # `conta` em vez de `tipo_execucao`, pra nunca cruzar pares de contas
    # hedging DIFERENTES (real x simulador) — ver `_parear_hedge_deals`.
    if "conta" in df_posicoes.columns:
        if conta_alvo is not None:
            df_posicoes = df_posicoes[df_posicoes["conta"].fillna("MT5") == conta_alvo]
        else:
            df_posicoes = _filtrar_por_tipo_execucao(df_posicoes, contas_ativos.TIPO_EXECUCAO_HEDGING)
            if not df_posicoes.empty:
                contas_presentes = df_posicoes["conta"].fillna("MT5").unique()
                if len(contas_presentes) > 1:
                    # Mais de 1 conta hedging simultânea (MT5 Conta 2) —
                    # auto-protege qualquer call-site existente (nenhum
                    # escopava por conta até agora, só existia 1 hedging)
                    # resolvendo cada conta isoladamente e fundindo os
                    # resultados, nunca cruzando pares entre contas.
                    resultado = []
                    for c in contas_presentes:
                        resultado.extend(detectar_pares_hedge(
                            df_posicoes[df_posicoes["conta"].fillna("MT5") == c], conta_alvo=c))
                    return resultado
        if df_posicoes.empty:
            return []

    elegiveis = df_posicoes[df_posicoes["status"].isin(
        [STATUS_POSICAO_ABERTA, STATUS_POSICAO_FECHADA_PENDENTE]
    )]
    if elegiveis.empty:
        return []

    pares = []
    usados = set()
    for contrato, grupo in elegiveis.groupby("contrato"):
        longs = grupo[grupo["tipo_operacao"] == "long"]
        shorts = grupo[grupo["tipo_operacao"] == "short"]
        for _, long_pos in longs.iterrows():
            if long_pos["id_posicao"] in usados:
                continue
            candidatos = shorts[
                (shorts["volume"] == long_pos["volume"]) & (~shorts["id_posicao"].isin(usados))
            ]
            if candidatos.empty:
                continue

            # Tenta cada candidato até achar um em que a perna de ENTRADA
            # esteja pronta (aberta, ou já fechada — ver docstring): se a
            # de SAÍDA ainda está aberta, forma o par direto; se ela
            # também já fechou, só forma o par se a de ENTRADA também já
            # tiver um resultado próprio resolvido (senão a entrada ainda
            # está genuinamente em aberto, não dá pra combinar um número
            # final ainda).
            short_pos = None
            perna_entrada = perna_saida = None
            for _, candidato in candidatos.iterrows():
                if long_pos["datetime_entrada"] <= candidato["datetime_entrada"]:
                    entrada_cand, saida_cand = long_pos, candidato
                else:
                    entrada_cand, saida_cand = candidato, long_pos
                # BUG REAL 2026-07-27 (trade #167, R$ -225 fabricado): sem
                # nenhuma restrição de tempo, este pareamento casou um WDO
                # short aberto em 22/07 11:55 com uma posição de 23/07 —
                # entrada de um dia, saída de outro, gerando um prejuízo que
                # nunca existiu. Um par de hedge SEMPRE nasce no mesmo pregão
                # (é a ordem OCO/SL-TP da própria posição disparando, minutos
                # ou horas depois), então exigir o mesmo dia elimina a classe
                # inteira de par falso sem perder nenhum par legítimo. Sem
                # par, cada perna segue pelo caminho avulso normal — que
                # mostra o número real do MT5, nunca um valor inventado.
                mesmo_dia = (
                    pd.Timestamp(entrada_cand["datetime_entrada"]).date()
                    == pd.Timestamp(saida_cand["datetime_entrada"]).date()
                )
                if not mesmo_dia:
                    continue
                saida_aberta = saida_cand["status"] == STATUS_POSICAO_ABERTA
                ambas_resolvidas = (
                    saida_cand["status"] == STATUS_POSICAO_FECHADA_PENDENTE
                    and entrada_cand["status"] == STATUS_POSICAO_FECHADA_PENDENTE
                )
                if saida_aberta or ambas_resolvidas:
                    short_pos = candidato
                    perna_entrada, perna_saida = entrada_cand, saida_cand
                    break
            if short_pos is None:
                continue

            usados.add(long_pos["id_posicao"])
            usados.add(short_pos["id_posicao"])

            # None (nao 0.0) sem valor_ponto cadastrado (2026-08-15) — ver
            # contas_ativos.ativo_pendente_revisao. Em MT5 (unica conta
            # hedging), o ativo ja teria sido auto-cadastrado antes de
            # chegar aqui (sincronizar_posicoes_abertas roda primeiro);
            # este guard e so defesa em profundidade.
            valor_ponto = contas_ativos.valor_ponto(perna_entrada["ativo"])
            if perna_saida["status"] == STATUS_POSICAO_ABERTA:
                # Perna de saída ainda aberta: preço de ENTRADA dela é um
                # fato confirmado, serve de "fechamento" de A.
                pnl_pontos = _pnl_pontos(perna_entrada["tipo_operacao"],
                                          perna_entrada["preco_entrada"], perna_saida["preco_entrada"])
                pnl_reais = None if valor_ponto is None else pnl_pontos * valor_ponto * perna_entrada["volume"]
                preco_saida, datetime_saida = perna_saida["preco_entrada"], perna_saida["datetime_entrada"]
                saida_estimada = False
            else:
                # As duas já fecharam por conta própria: soma o resultado
                # JÁ REAL/estimado de cada uma (nunca descarta o que a
                # perna de saída rendeu depois de "nascer" do hedge).
                pnl_reais_entrada = perna_entrada.get("pnl_reais_final")
                if pnl_reais_entrada is None or pd.isna(pnl_reais_entrada):
                    pnl_reais_entrada = perna_entrada.get("pnl_reais") or 0.0
                pnl_reais_saida = perna_saida.get("pnl_reais_final")
                if pnl_reais_saida is None or pd.isna(pnl_reais_saida):
                    pnl_reais_saida = perna_saida.get("pnl_reais") or 0.0
                pnl_reais = float(pnl_reais_entrada) + float(pnl_reais_saida)
                pnl_pontos = pnl_reais / (valor_ponto * perna_entrada["volume"]) if valor_ponto else None
                preco_saida, datetime_saida = perna_saida.get("preco_saida"), perna_saida.get("datetime_saida")
                saida_estimada = bool(perna_entrada.get("saida_estimada")) or bool(perna_saida.get("saida_estimada"))

            pares.append({
                "ticket_a": int(perna_entrada["id_posicao"]), "ticket_b": int(perna_saida["id_posicao"]),
                "contrato": contrato, "ativo": perna_entrada["ativo"], "volume": perna_entrada["volume"],
                "tipo_operacao": perna_entrada["tipo_operacao"],
                "preco_entrada": perna_entrada["preco_entrada"], "datetime_entrada": perna_entrada["datetime_entrada"],
                "preco_saida": preco_saida, "datetime_saida": datetime_saida,
                "pnl_pontos": pnl_pontos, "pnl_reais": pnl_reais, "saida_estimada": saida_estimada,
            })
    return pares


def detectar_scale_in(df_posicoes: pd.DataFrame, conta_alvo: str | None = None) -> list[dict]:
    """
    Agrupa 2 posições do MESMO contrato e MESMA direção (long+long ou
    short+short) como 1 trade líquido de "scale-in" — achado real
    2026-08-06 (trades #251/#252, WIN): a conta é hedging (não netting),
    então adicionar um contrato a uma posição já aberta NÃO aumenta o
    volume dela — cria uma posição MT5 nova e independente, mesma
    direção, coexistindo com a original ("adicionei mais um contrato no
    meio da operação"). O diário mostrava 2 linhas pro que o usuário via
    como 1 única operação. Mesmo espírito de `detectar_pares_hedge`,
    critério de segurança diferente: oposto+mesmo-volume é inequívoco por
    si só (só a mecânica de OCO produz esse padrão); mesma direção pode
    legitimamente ser 2 trades intencionais e separados no mesmo dia, então
    precisa de um sinal mais forte que "mesmo contrato, mesmo dia".

    Critério adotado: a perna B só é scale-in da perna A (mais antiga) se
    `datetime_entrada` de B cair DENTRO da janela em que A ainda estava
    genuinamente aberta — ou A continua `aberta` agora (qualquer adição
    posterior é scale-in por definição, é literalmente "no meio da
    operação"), ou A já fechou e B nasceu ANTES desse fechamento
    (`datetime_entrada` de B <= `datetime_saida` de A). Uma perna B que
    nasce DEPOIS de A já ter fechado é, por definição, uma decisão nova e
    independente — não entra no grupo. Mesma trava de "mesmo dia de
    pregão" de `detectar_pares_hedge` (razão idêntica: um scale-in de
    verdade nasce no mesmo pregão da operação original).

    Limitação deliberada: só forma PARES (2 pernas), nunca cadeias de 3+
    — o id composto reaproveita o mesmo formato "ticket_a-ticket_b" de
    `detectar_pares_hedge` (`_parse_index_par` no app não entende 3
    partes). Um 3º contrato adicionado à mesma operação fica de fora do
    par e aparece avulso — limitação documentada, não um bug silencioso.

    Cada posição só entra em NO MÁXIMO 1 par. Diferente de
    `detectar_pares_hedge`, o dict retornado carrega `status` — um grupo
    de scale-in NÃO é sempre um trade fechado: se qualquer perna ainda
    está `aberta`, o grupo inteiro continua `aberta` (é uma posição ao
    vivo maior, não um trade pronto pra classificar), diferente de um par
    de hedge que, por construção, SEMPRE representa um fechamento real do
    ponto de vista econômico.
    """
    if df_posicoes is None or df_posicoes.empty:
        return []

    # Mesmo raciocínio de `detectar_pares_hedge`: scale-in só existe no
    # artefato de posições independentes por ordem, exclusivo de conta
    # HEDGING — uma conta netting nunca produz isso. Gerenciamento de
    # Contas e Carteiras (2026-08-14): filtro por `tipo_execucao` de
    # verdade agora, ver `_filtrar_por_tipo_execucao`. `conta_alvo` (Copa
    # BTG 2026) segue o mesmo raciocínio de `detectar_pares_hedge`: escopa
    # direto por `conta` pra nunca cruzar 2 contas hedging diferentes.
    if "conta" in df_posicoes.columns:
        if conta_alvo is not None:
            df_posicoes = df_posicoes[df_posicoes["conta"].fillna("MT5") == conta_alvo]
        else:
            df_posicoes = _filtrar_por_tipo_execucao(df_posicoes, contas_ativos.TIPO_EXECUCAO_HEDGING)
            if not df_posicoes.empty:
                contas_presentes = df_posicoes["conta"].fillna("MT5").unique()
                if len(contas_presentes) > 1:
                    # Mais de 1 conta hedging simultânea (MT5 Conta 2) —
                    # mesma auto-proteção de `detectar_pares_hedge`.
                    resultado = []
                    for c in contas_presentes:
                        resultado.extend(detectar_scale_in(
                            df_posicoes[df_posicoes["conta"].fillna("MT5") == c], conta_alvo=c))
                    return resultado
        if df_posicoes.empty:
            return []

    elegiveis = df_posicoes[df_posicoes["status"].isin(
        [STATUS_POSICAO_ABERTA, STATUS_POSICAO_FECHADA_PENDENTE]
    )]
    if elegiveis.empty:
        return []

    grupos = []
    usados = set()
    for (contrato, _direcao), grupo in elegiveis.groupby(["contrato", "tipo_operacao"]):
        registros = [p for _, p in grupo.sort_values("datetime_entrada").iterrows()]
        for idx_a in range(len(registros)):
            perna_a = registros[idx_a]
            if perna_a["id_posicao"] in usados:
                continue
            perna_b = None
            for idx_b in range(idx_a + 1, len(registros)):
                candidata = registros[idx_b]
                if candidata["id_posicao"] in usados:
                    continue
                mesmo_dia = (pd.Timestamp(perna_a["datetime_entrada"]).date()
                             == pd.Timestamp(candidata["datetime_entrada"]).date())
                if not mesmo_dia:
                    continue
                if perna_a["status"] == STATUS_POSICAO_ABERTA:
                    elegivel = True
                else:
                    saida_a = perna_a.get("datetime_saida")
                    elegivel = saida_a is not None and candidata["datetime_entrada"] <= saida_a
                if not elegivel:
                    continue
                perna_b = candidata
                break
            if perna_b is None:
                continue

            usados.add(perna_a["id_posicao"])
            usados.add(perna_b["id_posicao"])

            volume_total = perna_a["volume"] + perna_b["volume"]
            preco_entrada = (perna_a["preco_entrada"] * perna_a["volume"]
                              + perna_b["preco_entrada"] * perna_b["volume"]) / volume_total
            # contas_ativos.valor_ponto (catalogo real, None se ausente —
            # 2026-08-15) — só usado abaixo pra derivar pnl_pontos por
            # divisão (`if valor_ponto else None`, já None-safe); pnl_reais
            # aqui vem sempre da SOMA de pnl_reais/pnl_reais_final já
            # calculados por perna, nunca de valor_ponto×preço.
            valor_ponto = contas_ativos.valor_ponto(perna_a["ativo"])

            ambas_fechadas = (perna_a["status"] != STATUS_POSICAO_ABERTA
                               and perna_b["status"] != STATUS_POSICAO_ABERTA)
            if ambas_fechadas:
                # As 2 já fecharam por conta própria — soma o resultado
                # JÁ REAL/estimado de cada perna (mesmo princípio de
                # `detectar_pares_hedge` quando as duas pernas resolvem
                # sozinhas: nunca descarta o que cada uma rendeu).
                pnl_a = perna_a.get("pnl_reais_final")
                if pnl_a is None or pd.isna(pnl_a):
                    pnl_a = perna_a.get("pnl_reais") or 0.0
                pnl_b = perna_b.get("pnl_reais_final")
                if pnl_b is None or pd.isna(pnl_b):
                    pnl_b = perna_b.get("pnl_reais") or 0.0
                pnl_reais = float(pnl_a) + float(pnl_b)
                pnl_pontos = pnl_reais / (valor_ponto * volume_total) if valor_ponto else None
                saidas = [t for t in (perna_a.get("datetime_saida"), perna_b.get("datetime_saida")) if t is not None]
                datetime_saida = max(saidas) if saidas else None
                preco_saida_a, preco_saida_b = perna_a.get("preco_saida"), perna_b.get("preco_saida")
                if preco_saida_a is not None and preco_saida_b is not None:
                    preco_saida = (preco_saida_a * perna_a["volume"] + preco_saida_b * perna_b["volume"]) / volume_total
                else:
                    preco_saida = preco_saida_a if preco_saida_a is not None else preco_saida_b
                saida_estimada = bool(perna_a.get("saida_estimada")) or bool(perna_b.get("saida_estimada"))
                status = STATUS_POSICAO_FECHADA_PENDENTE
            else:
                # Pelo menos 1 perna ainda genuinamente aberta: as 2
                # compartilham o MESMO preço de mercado atual (mesmo
                # contrato) — soma direta do pnl_reais JÁ AO VIVO de cada
                # perna (recalculado a cada ciclo de sync p/ posição
                # aberta, ver `sincronizar_posicoes_abertas`) é exata, sem
                # precisar de nenhuma aproximação (diferente do par de
                # hedge, onde a perna de saída aberta só serve de PROXY
                # pro fechamento da outra, direções opostas não
                # compartilham preço).
                pnl_a = perna_a.get("pnl_reais") or 0.0
                pnl_b = perna_b.get("pnl_reais") or 0.0
                pnl_reais = float(pnl_a) + float(pnl_b)
                pnl_pontos = pnl_reais / (valor_ponto * volume_total) if valor_ponto else None
                preco_saida = (perna_a.get("preco_atual") if perna_a["status"] == STATUS_POSICAO_ABERTA
                               else perna_b.get("preco_atual"))
                datetime_saida = None
                saida_estimada = False
                status = STATUS_POSICAO_ABERTA

            grupos.append({
                "ticket_a": int(perna_a["id_posicao"]), "ticket_b": int(perna_b["id_posicao"]),
                "contrato": contrato, "ativo": perna_a["ativo"], "volume": volume_total,
                "tipo_operacao": perna_a["tipo_operacao"],
                "preco_entrada": preco_entrada, "datetime_entrada": perna_a["datetime_entrada"],
                "preco_saida": preco_saida, "datetime_saida": datetime_saida,
                "pnl_pontos": pnl_pontos, "pnl_reais": pnl_reais, "saida_estimada": saida_estimada,
                "status": status,
            })
    return grupos


def calcular_exposicao_residual(df_posicoes: pd.DataFrame) -> dict[str, float]:
    """
    Soma líquida de volume por `contrato`, considerando só posições
    genuinamente abertas agora (`status == aberta` — não `fechada_pendente`,
    que já são posições que sumiram do MT5 e estão só aguardando o
    fechamento oficial). Long soma positivo, short soma negativo.

    Zero = hedge completo pra aquele contrato (par balanceado, sem risco
    real de mercado). Diferente de zero = sobra real de exposição — única
    situação que de fato merece alerta (Requisito 4 da especificação de
    pareamento hedge, 2026-07-16). Pura, sem I/O — mesmo padrão de
    `detectar_pares_hedge`, recomputada a cada render.
    """
    if df_posicoes is None or df_posicoes.empty:
        return {}
    abertas = df_posicoes[df_posicoes["status"] == STATUS_POSICAO_ABERTA]
    if abertas.empty:
        return {}
    sinal = abertas["tipo_operacao"].map({"long": 1, "short": -1}).fillna(0)
    liquido = (abertas["volume"] * sinal).groupby(abertas["contrato"]).sum()
    return {contrato: float(valor) for contrato, valor in liquido.items()}


def montar_posicao_sintetica_par(par: dict, df_posicoes: pd.DataFrame) -> dict:
    """
    Monta um dict no mesmo formato de uma linha de `posicoes_abertas.parquet`
    (mesmas chaves de `COLUNAS_POSICOES_ABERTAS`) a partir de um par de
    hedge (ver `detectar_pares_hedge`) — pra reaproveitar as MESMAS funções
    de render de card/formulário que já existem pra 1 ticket (UI), sem
    duplicar HTML/callback nenhum. `id_posicao` vira uma string composta
    `"{ticket_a}-{ticket_b}"` (`ticket_a` sempre a perna de ENTRADA, por
    construção de `detectar_pares_hedge`) — funciona como índice de
    `dash.MATCH` normalmente, Dash não exige que seja `int`.

    Herda notas/imagens/tags preliminares da perna de ENTRADA (é "o trade"
    do ponto de vista do usuário — mesma decisão de `finalizar_par_hedge`).
    `status` sempre `fechada_pendente` (o par É um fechamento real, pronto
    pra finalizar). `saida_estimada` vem do PRÓPRIO par (ver
    `detectar_pares_hedge` — bug real 2026-07-22: antes vinha sempre
    `False`, mesmo quando a perna de saída já tinha fechado sozinha usando
    uma estimativa, o que mostrava "✓ confirmado" pra um valor que ainda
    dependia de confirmação real do MT5) — `par_hedge=True` marca
    explicitamente a origem sintética, pra UI distinguir do card antigo de
    "saída não confirmada" (são situações diferentes: aqui a saída pode
    ser confirmada OU estimada, só que vem de uma posição oposta, não de
    uma perna OUT no mesmo ticket).
    """
    linha_entrada = df_posicoes[df_posicoes["id_posicao"] == par["ticket_a"]].iloc[0].to_dict()
    sintetica = dict(linha_entrada)
    sintetica.update({
        "id_posicao": f"{par['ticket_a']}-{par['ticket_b']}",
        "contrato": par["contrato"], "ativo": par["ativo"], "volume": par["volume"],
        "tipo_operacao": par["tipo_operacao"],
        "preco_entrada": par["preco_entrada"], "datetime_entrada": par["datetime_entrada"],
        "preco_atual": par["preco_saida"],
        "pnl_pontos": par["pnl_pontos"], "pnl_reais": par["pnl_reais"],
        "status": STATUS_POSICAO_FECHADA_PENDENTE,
        "preco_saida": par["preco_saida"], "datetime_saida": par["datetime_saida"],
        "pnl_pontos_final": par["pnl_pontos"], "pnl_reais_final": par["pnl_reais"],
        "saida_estimada": par.get("saida_estimada", False),
        "par_hedge": True,
    })
    return sintetica


def montar_posicao_sintetica_scale_in(grupo: dict, df_posicoes: pd.DataFrame) -> dict:
    """
    Mesma ideia de `montar_posicao_sintetica_par`, mas pra um grupo de
    scale-in (ver `detectar_scale_in`) — herda notas/imagens/tags
    preliminares da perna MAIS ANTIGA (é "o trade" original; a 2ª perna só
    contribui volume/preço extra). `status` reflete o estado REAL do
    grupo (`aberta` se qualquer perna ainda está rodando, `fechada_pendente`
    só quando as 2 já fecharam) — diferente do par de hedge, que é SEMPRE
    `fechada_pendente` por construção (ver docstring de lá pro porquê da
    diferença: um par de hedge nasce de um fechamento real de SL/TP; um
    scale-in aberto é só uma posição maior ainda rodando).
    `scale_in=True` marca a origem sintética, análogo a `par_hedge=True`.
    """
    linha_entrada = df_posicoes[df_posicoes["id_posicao"] == grupo["ticket_a"]].iloc[0].to_dict()
    sintetica = dict(linha_entrada)
    fechado = grupo["status"] != STATUS_POSICAO_ABERTA
    sintetica.update({
        "id_posicao": f"{grupo['ticket_a']}-{grupo['ticket_b']}",
        "contrato": grupo["contrato"], "ativo": grupo["ativo"], "volume": grupo["volume"],
        "tipo_operacao": grupo["tipo_operacao"],
        "preco_entrada": grupo["preco_entrada"], "datetime_entrada": grupo["datetime_entrada"],
        "preco_atual": grupo["preco_saida"],
        "pnl_pontos": grupo["pnl_pontos"], "pnl_reais": grupo["pnl_reais"],
        "status": grupo["status"],
        "preco_saida": grupo["preco_saida"] if fechado else None,
        "datetime_saida": grupo["datetime_saida"] if fechado else None,
        "pnl_pontos_final": grupo["pnl_pontos"] if fechado else None,
        "pnl_reais_final": grupo["pnl_reais"] if fechado else None,
        "saida_estimada": grupo.get("saida_estimada", False),
        "scale_in": True,
    })
    return sintetica


def listar_posicoes_abertas() -> pd.DataFrame:
    """Carrega a tabela de posições abertas/rascunhos. DataFrame vazio
    (colunas garantidas) se nada foi sincronizado ainda."""
    df = persistencia.carregar_posicoes_abertas()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_POSICOES_ABERTAS)
    return df


def atualizar_rascunho(
    id_posicao: int,
    nota_texto: str | None = None,
    campos: dict | None = None,
    imagem_bytes: bytes | None = None,
) -> bool:
    """
    Único ponto de edição "em andamento" — só mexe em
    `posicoes_abertas.parquet`, nunca em `diario_trades.parquet`. Funciona
    igual com a posição ainda `status='aberta'` ou já `'fechada_pendente'`
    (só `finalizar_posicao` encerra o rascunho de vez) — é assim que a
    análise que o Jesué faz DURANTE e DEPOIS do trade (antes de finalizar)
    fica coberta.

    - `nota_texto`: SEMPRE um `append` em `notas_cronologicas` (nunca
      sobrescreve as notas anteriores) — o "diário de bordo" da própria
      operação.
    - `campos`: atualiza in-place os campos preliminares (chaves aceitas:
      `estrategia_tags`, `sala_analise`, `alvo_pontos`, `stop_pontos`,
      `nivel_sr_referencia`, `resumo_operacional`, `emo_confianca`,
      `emo_humor`, `emo_energia`, `emo_atencao`, `emo_presenca`,
      `tags_emocionais`, `sentimento_mercado` — vira `<chave>_preliminar`
      automaticamente).
    - `imagem_bytes`: salva via `_salvar_imagem_rascunho` e ANEXA o nome do
      arquivo em `imagens_em_andamento` (galeria, não substitui).

    Retorna False se a trava estava ocupada (chamador — botão de salvar na
    UI do Diário — deve mostrar erro/retry visível) ou se `id_posicao` não
    existe na tabela.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty or id_posicao not in set(df["id_posicao"]):
            return False

        idx = df.index[df["id_posicao"] == id_posicao][0]
        agora = datetime.now()

        if nota_texto:
            notas = _para_lista(df.at[idx, "notas_cronologicas"])
            notas.append({"hora": agora.isoformat(), "texto": nota_texto})
            df.at[idx, "notas_cronologicas"] = notas

        if campos:
            for chave, valor in campos.items():
                coluna = chave if chave.endswith("_preliminar") else f"{chave}_preliminar"
                if coluna in COLUNAS_POSICOES_ABERTAS:
                    df.at[idx, coluna] = valor

        if imagem_bytes is not None:
            imagens = _para_lista(df.at[idx, "imagens_em_andamento"])
            nome_arquivo = _salvar_imagem_rascunho(imagem_bytes, id_posicao, len(imagens) + 1)
            imagens.append(nome_arquivo)
            df.at[idx, "imagens_em_andamento"] = imagens

        df.at[idx, "atualizado_em"] = agora
        persistencia.salvar_posicoes_abertas(df)
        return True


def remover_imagem_rascunho(id_posicao: int, nome_arquivo: str) -> bool:
    """
    Tira UM print da galeria de um rascunho (`imagens_em_andamento`) —
    pedido do Jesué em 2026-07-27: "a thumb do print deve ter um X que
    aparece ao passar o mouse, caso eu queira remover um print do trade".
    Antes só dava pra anexar; um print colado por engano ficava lá até o
    trade ser finalizado.

    O arquivo em disco só é apagado se NENHUM outro registro citar aquele
    nome — nem outro rascunho (`imagens_em_andamento`), nem um trade já
    gravado (`imagem_arquivo`/`imagens_adicionais`). É barato conferir e
    evita o pior caso possível aqui: sumir com a capa de um trade antigo
    por causa de um clique numa tela de rascunho. Se estiver em uso, só a
    referência deste rascunho sai e o arquivo continua onde está.

    Retorna False se a trava estiver ocupada, se `id_posicao` não existir
    ou se aquele nome não estiver na galeria dele.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty or id_posicao not in set(df["id_posicao"]):
            return False
        idx = df.index[df["id_posicao"] == id_posicao][0]
        imagens = _para_lista(df.at[idx, "imagens_em_andamento"])
        if nome_arquivo not in imagens:
            return False
        df.at[idx, "imagens_em_andamento"] = [i for i in imagens if i != nome_arquivo]
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_posicoes_abertas(df)
        df_restante = df

    if not _imagem_em_uso(nome_arquivo, df_restante):
        caminho = cfg.PASTA_DIARIO_IMAGENS / nome_arquivo
        try:
            caminho.unlink()
        except (FileNotFoundError, OSError):
            pass  # arquivo já sumiu ou está travado — a referência já saiu, que é o que importa
    return True


def _imagem_em_uso(nome_arquivo: str, df_posicoes: pd.DataFrame | None) -> bool:
    """`nome_arquivo` ainda é citado por algum rascunho ou trade gravado?
    Usado por `remover_imagem_rascunho` antes de apagar o arquivo do disco."""
    if df_posicoes is not None and not df_posicoes.empty:
        for valor in df_posicoes["imagens_em_andamento"]:
            if nome_arquivo in _para_lista(valor):
                return True
    df_trades = persistencia.carregar_diario()
    if df_trades is None or df_trades.empty:
        return False
    if (df_trades["imagem_arquivo"] == nome_arquivo).any():
        return True
    for valor in df_trades["imagens_adicionais"]:
        if nome_arquivo in _para_lista(valor):
            return True
    return False


def corrigir_saida_rascunho(id_posicao: int, preco_saida: float, datetime_saida) -> bool:
    """
    Corrige `preco_saida`/`datetime_saida` de um rascunho cuja saída veio do
    fallback de `sincronizar_posicoes_abertas` (`saida_estimada=True` — o
    fechamento real não foi encontrado no MT5, então o valor exibido era só
    o último preço "ao vivo" antes do ticket sumir, não o preço real de
    saída). Recalcula `pnl_pontos_final`/`pnl_reais_final` a partir do preço
    corrigido e marca `saida_estimada=False` (correção manual confirmada
    pelo usuário) — nunca deixa `finalizar_posicao` gravar o valor fabricado
    no Diário oficial sem essa confirmação.

    Retorna False se a trava estiver ocupada ou `id_posicao` não existir.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty or id_posicao not in set(df["id_posicao"]):
            return False

        idx = df.index[df["id_posicao"] == id_posicao][0]
        tipo_operacao = df.at[idx, "tipo_operacao"]
        preco_entrada = df.at[idx, "preco_entrada"]
        volume = df.at[idx, "volume"]
        ativo = df.at[idx, "ativo"]

        pnl_pts = _pnl_pontos(tipo_operacao, preco_entrada, preco_saida)
        # None (nao 0.0) sem valor_ponto cadastrado — mesmo motivo dos
        # outros pontos acima (2026-08-15).
        valor_ponto = contas_ativos.valor_ponto(ativo)

        df.at[idx, "preco_saida"] = preco_saida
        df.at[idx, "datetime_saida"] = datetime_saida
        df.at[idx, "pnl_pontos_final"] = pnl_pts
        df.at[idx, "pnl_reais_final"] = None if valor_ponto is None else pnl_pts * valor_ponto * volume
        df.at[idx, "saida_estimada"] = False
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_posicoes_abertas(df)
        return True


def finalizar_posicao(
    id_posicao: int,
    campos_classificacao: dict,
    imagem_principal: str | None = None,
) -> int | None:
    """
    Encerra um rascunho de posição e grava o trade definitivo em
    `diario_trades.parquet` via `registrar_trade()` (reaproveitado, SEM
    nenhuma alteração) — o rascunho nunca é escrito lá diretamente, só
    serve de origem dos dados pra montar `campos`.

    `campos_classificacao` é o mesmo dict que o formulário "Novo Trade" já
    monta hoje (`estrategia_tags`, `sala_analise`, `tipo_saida`,
    `tags_setup_erro`, etc.) — os valores `*_preliminar` do rascunho
    servem só de DEFAULT (pré-preenchimento do lado da UI); esta função
    recebe o que o usuário confirmou, não decide sozinha. Os campos vindos
    do MT5 (ativo/contrato/tipo_operacao/lote/preços/datas/resultado) são
    injetados aqui a partir do rascunho — o chamador não precisa repassá-los.

    `imagem_principal`, se informado, deve ser um dos nomes já presentes em
    `imagens_em_andamento` — vira a `imagem_arquivo` oficial do trade
    (coluna existente, inalterada). As demais imagens da galeria ficam em
    `imagens_adicionais` (coluna nova, aditiva) e o log cronológico de
    notas é concatenado em `obs`.

    Retorna o `id_trade` criado, ou None se a trava do rascunho estiver
    ocupada, se `id_posicao` não existir, se o ticket JÁ tiver sido
    finalizado antes (ver a trava de idempotência abaixo), ou se
    `registrar_trade` falhar (trava do diário ocupada) — nesses casos o
    rascunho é preservado intacto, nunca perdido.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty or id_posicao not in set(df["id_posicao"]):
            return None
        linha = df[df["id_posicao"] == id_posicao].iloc[0].to_dict()

        # TRAVA DE IDEMPOTÊNCIA (bug real 2026-07-27) — dentro da trava, antes
        # de qualquer escrita. As guardas de UI (botão que some, lista que
        # filtra) são defesa secundária e sempre furam: clique duplo rápido,
        # aba stale, e os DOIS processos do Diário (8052/8053) rodando ao mesmo
        # tempo contra os mesmos parquets. Só uma checagem aqui, no caminho de
        # escrita, garante de fato "1 ticket = no máximo 1 trade". Sem ela o
        # ticket 308536027 virou 14 trades (#169-182) em 90 segundos.
        #
        # Escopada por conta (Fase 3 cTrader, 2026-08-11) — a linha já foi
        # carregada acima (precisa da sua própria `conta` real pra checar),
        # nunca confunde um ticket MT5 já finalizado com um id de posição
        # cTrader que colida numericamente, nem vice-versa.
        conta_linha = linha.get("conta") or "MT5"
        if (conta_linha, int(id_posicao)) in _tickets_ja_finalizados_por_conta():
            return None

        notas = _para_lista(linha.get("notas_cronologicas"))
        narrativa = "\n".join(f"[{n['hora']}] {n['texto']}" for n in notas) or None

        imagens_galeria = _para_lista(linha.get("imagens_em_andamento"))
        imagens_restantes = [img for img in imagens_galeria if img != imagem_principal]

        # Defaults vindos do rascunho (`*_preliminar`, preenchidos ao longo da
        # operação) — `campos_classificacao` sobrescreve por cima com o que o
        # usuário confirmou/ajustou nesse último passo, mas se ele não
        # mencionar de novo uma chave (ex: só ajustou `tipo_saida`), o valor
        # preliminar já escrito durante a operação não se perde.
        campos = {
            "estrategia_tags": _para_lista(linha.get("estrategia_tags_preliminar")),
            "sala_analise": linha.get("sala_analise_preliminar"),
            "alvo_pontos": linha.get("alvo_pontos_preliminar"),
            "stop_pontos": linha.get("stop_pontos_preliminar"),
            "nivel_sr_referencia": linha.get("nivel_sr_referencia_preliminar"),
            "resumo_operacional": linha.get("resumo_operacional_preliminar"),
            "emo_confianca": linha.get("emo_confianca_preliminar"),
            "emo_humor": linha.get("emo_humor_preliminar"),
            "emo_energia": linha.get("emo_energia_preliminar"),
            "emo_atencao": linha.get("emo_atencao_preliminar"),
            "emo_presenca": linha.get("emo_presenca_preliminar"),
            "tags_emocionais": _para_lista(linha.get("tags_emocionais_preliminar")),
            "sentimento_mercado": linha.get("sentimento_mercado_preliminar"),
            "ativo": linha["ativo"], "contrato": linha["contrato"],
            "tipo_operacao": linha["tipo_operacao"], "lote": linha["volume"],
            "preco_entrada": linha["preco_entrada"], "datetime_entrada": linha["datetime_entrada"],
            "preco_saida": linha["preco_saida"], "datetime_saida": linha["datetime_saida"],
            "resultado_pontos": linha["pnl_pontos_final"], "saldo_operacao_reais": linha["pnl_reais_final"],
            # Auto-cadastro de ativo (2026-08-15) — propaga a flag já
            # decidida na criação do rascunho (sincronizar_posicoes_*),
            # pra novo_trade() não recalcular (e pra excluir este trade
            # das somas financeiras até aprovação, ver calcular_estatisticas).
            "ativo_pendente_revisao": bool(linha.get("ativo_pendente_revisao")),
            "data_op": pd.Timestamp(linha["datetime_entrada"]).date(),
            # saldo_operacao_usd (Fase 3 cTrader; NinjaTrader 2026-08-12
            # segue o mesmo padrão — ambos populam `pnl_usd_final`); MT5
            # fica None aqui, igual sempre foi (campo só existe pra ativo
            # nativo USD). BUG REAL corrigido 2026-08-21: comparar
            # `conta_linha in (..., "NinjaTrader")` direto nunca batia
            # pra conta NinjaTrader real desde que a coluna `conta` passou
            # a gravar o LOGIN da conta (Fase 5, multi-conta), não mais o
            # nome da corretora — usa `corretora_da_conta_legado` pra
            # resolver corretamente os dois formatos (ver docstring dela).
            **({"saldo_operacao_usd": linha.get("pnl_usd_final")}
               if contas_ativos.corretora_da_conta_legado(conta_linha) in ("cTrader", "NinjaTrader") else {}),
            # Derivado do MT5 (sl/tp/preço de saída), não mais escolhido à
            # mão — ver `derivar_tipo_saida`. `campos_classificacao` ainda
            # pode sobrescrever numa exceção pontual, mas a UI não oferece
            # mais esse seletor (feedback diário.txt).
            "tipo_saida": derivar_tipo_saida(
                linha["tipo_operacao"], linha["preco_entrada"], linha["preco_saida"],
                linha.get("sl"), linha.get("tp"),
            ),
            "obs": narrativa,
            "imagens_adicionais": imagens_restantes,
        }
        if campos["ativo_pendente_revisao"]:
            # Defesa em profundidade (2026-08-15) — mesmo que algum
            # caminho upstream tenha calculado um valor monetário pro
            # rascunho, um ativo ainda pendente de revisão NUNCA entra
            # nas somas financeiras do Diário (ver calcular_estatisticas)
            # até o Jesué aprovar e o recálculo explícito rodar.
            campos["saldo_operacao_reais"] = None
            campos["saldo_operacao_usd"] = None
        # BUG REAL corrigido 2026-08-21: comparar `conta_linha` direto
        # contra os literais de corretora nunca bate pra conta NinjaTrader
        # real desde a Fase 5 (coluna `conta` virou o LOGIN da conta, não
        # o nome da corretora) — todo trade NinjaTrader sincronizado desde
        # 2026-08-14 ficou com `fonte_registro='manual'` (default de
        # `novo_trade`) em vez de `FONTE_SYNC_NINJATRADER`, silenciosamente
        # (não quebrava nada visível — só a etiqueta de origem ficava
        # errada). `corretora_da_conta_legado` resolve os dois formatos.
        corretora_linha = contas_ativos.corretora_da_conta_legado(conta_linha)
        if corretora_linha == "cTrader":
            # Distingue do import em lote de extrato (`FONTE_IMPORTADO_CTRADER`)
            # — este trade veio do sync ao vivo. Comportamento MT5 inalterado
            # (nunca seta a chave aqui, cai no default de `novo_trade`, como
            # sempre foi).
            campos["fonte_registro"] = FONTE_SYNC_CTRADER
        elif corretora_linha == "NinjaTrader":
            campos["fonte_registro"] = FONTE_SYNC_NINJATRADER
        # BUG REAL corrigido 2026-08-23 — ver docstring de
        # `contas_ativos.id_conta_por_login`: sem isto, filtrar o
        # calendário do Dashboard pela Carteira "Tradeify" misturava
        # trades do Sim101 (mesmo ativo, "MNQ 09-26", conta diferente).
        campos["id_conta_origem"] = contas_ativos.id_conta_por_login(conta_linha)
        # Gerenciamento de Contas e Carteiras (2026-08-14) — substitui o
        # hardcode antigo (`elif conta_linha == "NinjaTrader":
        # is_simulated=True`, pedido do Jesué 2026-08-13) por um lookup de
        # verdade na Conta: `is_simulated` vem do `tipo_conta` real da
        # Conta resolvida via `resolver_conta_legado`, não mais assumindo
        # "NinjaTrader == sempre simulado pra sempre". No dia em que a
        # Apex aprovar (ou o Jesué operar cTrader Demo), basta a Conta
        # certa no catálogo ter `tipo_conta="real"`/`"simulador"` — nada
        # aqui precisa mudar de novo. `is_simulated=True` continua sendo
        # o mecanismo NATIVO deste módulo (não é campo novo):
        # `calcular_estatisticas`/`evolucao_metricas_expandida` já
        # excluem por padrão, e Histórico/Grid/Galeria já filtram
        # `is_simulated=False`. Se a Conta não resolver (dado legado
        # ambíguo), não mexe em `is_simulated` — cai no default de
        # `novo_trade` (False), mesmo comportamento de sempre pra MT5.
        id_conta_resolvida = contas_ativos.resolver_conta_legado(conta_linha)
        tipo_conta_resolvido = contas_ativos.tipo_conta_da_conta(id_conta_resolvida)
        if tipo_conta_resolvido is not None:
            campos["is_simulated"] = (tipo_conta_resolvido == contas_ativos.TIPO_CONTA_SIMULADOR)
        campos.update(campos_classificacao)  # estrategia_tags/sala_analise/tags_setup_erro/etc. — decisão do usuário

        imagem_bytes = None
        if imagem_principal:
            caminho_img = cfg.PASTA_DIARIO_IMAGENS / imagem_principal
            if caminho_img.exists():
                imagem_bytes = caminho_img.read_bytes()

    # `registrar_trade` abre sua PRÓPRIA trava (`lock_diario`, arquivo
    # diferente de `lock_posicoes_abertas`) — chamado fora do `with` acima
    # de propósito, pra nunca segurar as duas travas ao mesmo tempo (risco
    # de deadlock cruzado se outro processo pedir na ordem inversa).
    id_trade = registrar_trade(campos, imagem_bytes=imagem_bytes)
    if id_trade is None:
        return None  # trava do diário ocupada — rascunho preservado, usuário tenta de novo
    _marcar_tickets_finalizados([id_posicao], id_trade, conta=conta_linha)

    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return id_trade  # trade já gravado; remoção do rascunho fica pro próximo ciclo/tentativa
        df = persistencia.carregar_posicoes_abertas()
        if df is not None and not df.empty:
            df_restante = df[df["id_posicao"] != id_posicao]
            persistencia.salvar_posicoes_abertas(df_restante)
    return id_trade


def finalizar_par_hedge(
    ticket_a: int,
    ticket_b: int,
    campos_classificacao: dict,
    imagem_principal: str | None = None,
) -> int | None:
    """
    Equivalente a `finalizar_posicao`, mas pra um PAR de hedge (ver
    `detectar_pares_hedge`) — grava 1 único trade líquido em
    `diario_trades.parquet`, não 2 linhas separadas. Mesma doutrina: nunca
    escreve direto no diário, só monta `campos` e reaproveita
    `registrar_trade()` sem alteração.

    A classificação (tags/sala/notas/imagens) vem da perna que abriu
    PRIMEIRO (é "o trade" do ponto de vista do usuário — a perna mais nova
    só contribui o preço/hora de saída, mesmo critério de
    `detectar_pares_hedge`). O ticket da perna de saída entra no `obs` só
    pra rastreabilidade (qual ordem MT5 gerou o fechamento).

    Retorna o `id_trade` criado, ou None se a trava estava ocupada, se
    algum dos 2 tickets não existir mais, se qualquer uma das 2 pernas JÁ
    tiver sido finalizada antes (ver a trava de idempotência abaixo), ou se
    `registrar_trade` falhar (mesmas condições de `finalizar_posicao`) —
    nesses casos as 2 linhas do rascunho são preservadas intactas.

    Bug real 2026-07-22: esta função recalculava pnl/preço de saída do
    zero (entrada-vs-entrada), duplicando — e divergindo de — a lógica já
    corrigida em `detectar_pares_hedge` (que soma o resultado REAL de cada
    perna quando ambas já fecharam, em vez de descartar o que a perna de
    saída rendeu depois). Agora reaproveita o par já calculado por
    `detectar_pares_hedge` como ÚNICA fonte de verdade — nunca recalcula
    por conta própria.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return None
        # TRAVA DE IDEMPOTÊNCIA — ver `finalizar_posicao` pro raciocínio
        # completo (bug real 2026-07-27). Basta UMA perna já marcada pra
        # recusar: as 2 são marcadas juntas quando o par é finalizado, então
        # uma perna na lápide já significa "este trade líquido já foi gravado".
        ja_finalizados = _tickets_ja_finalizados()
        if int(ticket_a) in ja_finalizados or int(ticket_b) in ja_finalizados:
            return None
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty:
            return None
        ids_presentes = set(df["id_posicao"])
        if ticket_a not in ids_presentes or ticket_b not in ids_presentes:
            return None

        par = next((p for p in detectar_pares_hedge(df)
                    if {p["ticket_a"], p["ticket_b"]} == {ticket_a, ticket_b}), None)
        if par is None:
            return None  # não são mais um par elegível (ex: mudou de eligibilidade entre a leitura e o clique)

        linha_a = df[df["id_posicao"] == ticket_a].iloc[0].to_dict()
        linha_b = df[df["id_posicao"] == ticket_b].iloc[0].to_dict()
        if linha_a["datetime_entrada"] <= linha_b["datetime_entrada"]:
            perna_entrada, perna_saida = linha_a, linha_b
        else:
            perna_entrada, perna_saida = linha_b, linha_a

        pnl_pontos, pnl_reais = par["pnl_pontos"], par["pnl_reais"]
        preco_saida_par, datetime_saida_par = par["preco_saida"], par["datetime_saida"]

        notas = _para_lista(perna_entrada.get("notas_cronologicas"))
        narrativa = "\n".join(f"[{n['hora']}] {n['texto']}" for n in notas) or None
        narrativa_par = (
            f"[par hedge — tickets MT5 {int(perna_entrada['id_posicao'])} (entrada) "
            f"→ {int(perna_saida['id_posicao'])} (saída)]"
            + (f"\n{narrativa}" if narrativa else "")
        )

        imagens_galeria = _para_lista(perna_entrada.get("imagens_em_andamento"))
        imagens_restantes = [img for img in imagens_galeria if img != imagem_principal]

        campos = {
            "estrategia_tags": _para_lista(perna_entrada.get("estrategia_tags_preliminar")),
            "sala_analise": perna_entrada.get("sala_analise_preliminar"),
            "alvo_pontos": perna_entrada.get("alvo_pontos_preliminar"),
            "stop_pontos": perna_entrada.get("stop_pontos_preliminar"),
            "nivel_sr_referencia": perna_entrada.get("nivel_sr_referencia_preliminar"),
            "resumo_operacional": perna_entrada.get("resumo_operacional_preliminar"),
            "emo_confianca": perna_entrada.get("emo_confianca_preliminar"),
            "emo_humor": perna_entrada.get("emo_humor_preliminar"),
            "emo_energia": perna_entrada.get("emo_energia_preliminar"),
            "emo_atencao": perna_entrada.get("emo_atencao_preliminar"),
            "emo_presenca": perna_entrada.get("emo_presenca_preliminar"),
            "tags_emocionais": _para_lista(perna_entrada.get("tags_emocionais_preliminar")),
            "sentimento_mercado": perna_entrada.get("sentimento_mercado_preliminar"),
            "ativo": perna_entrada["ativo"], "contrato": perna_entrada["contrato"],
            "tipo_operacao": perna_entrada["tipo_operacao"], "lote": perna_entrada["volume"],
            "preco_entrada": perna_entrada["preco_entrada"], "datetime_entrada": perna_entrada["datetime_entrada"],
            # `preco_saida`/`datetime_saida` exibidos vêm do PAR (real/
            # estimado combinado, ver detectar_pares_hedge) — nunca mais
            # só o preço de entrada da perna de saída, que ficou
            # desatualizado assim que ela também fecha por conta própria.
            "preco_saida": preco_saida_par, "datetime_saida": datetime_saida_par,
            "resultado_pontos": pnl_pontos, "saldo_operacao_reais": pnl_reais,
            "data_op": pd.Timestamp(perna_entrada["datetime_entrada"]).date(),
            # `tipo_saida` (stop/alvo/manual) continua comparando contra o
            # preço de ENTRADA da perna de saída de propósito — é o que
            # realmente fechou A (o SL/TP de A disparando é o que criou a
            # perna B), independente do que aconteceu com B depois.
            "tipo_saida": derivar_tipo_saida(
                perna_entrada["tipo_operacao"], perna_entrada["preco_entrada"], perna_saida["preco_entrada"],
                perna_entrada.get("sl"), perna_entrada.get("tp"),
            ),
            "obs": narrativa_par,
            "imagens_adicionais": imagens_restantes,
        }
        campos.update(campos_classificacao)

        imagem_bytes = None
        if imagem_principal:
            caminho_img = cfg.PASTA_DIARIO_IMAGENS / imagem_principal
            if caminho_img.exists():
                imagem_bytes = caminho_img.read_bytes()

    id_trade = registrar_trade(campos, imagem_bytes=imagem_bytes)
    if id_trade is None:
        return None
    _marcar_tickets_finalizados([ticket_a, ticket_b], id_trade)

    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return id_trade
        df = persistencia.carregar_posicoes_abertas()
        if df is not None and not df.empty:
            df_restante = df[~df["id_posicao"].isin([ticket_a, ticket_b])]
            persistencia.salvar_posicoes_abertas(df_restante)
    return id_trade


def finalizar_scale_in(
    ticket_a: int,
    ticket_b: int,
    campos_classificacao: dict,
    imagem_principal: str | None = None,
) -> int | None:
    """
    Equivalente a `finalizar_par_hedge`, mas pra um grupo de scale-in (ver
    `detectar_scale_in`) — grava 1 único trade líquido em
    `diario_trades.parquet` somando as 2 pernas de MESMA direção, em vez
    de 2 linhas separadas. Classificação (tags/sala/notas/imagens) vem da
    perna mais ANTIGA — mesmo critério de `finalizar_par_hedge`.

    Só finaliza um grupo já genuinamente FECHADO nas 2 pernas — ver a
    trava logo abaixo (`grupo["status"] == STATUS_POSICAO_ABERTA`): a UI
    nunca deveria oferecer "Finalizar" pra um scale-in ainda rodando (ele
    aparece na aba Posição normal, não em "Pendente de Classificação", ver
    `_preparar_registros_posicao`), mas o backend recusa mesmo assim, pra
    nunca gravar um trade com saída inventada.
    """
    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return None
        ja_finalizados = _tickets_ja_finalizados()
        if int(ticket_a) in ja_finalizados or int(ticket_b) in ja_finalizados:
            return None
        df = persistencia.carregar_posicoes_abertas()
        if df is None or df.empty:
            return None
        ids_presentes = set(df["id_posicao"])
        if ticket_a not in ids_presentes or ticket_b not in ids_presentes:
            return None

        grupo = next((g for g in detectar_scale_in(df)
                      if {g["ticket_a"], g["ticket_b"]} == {ticket_a, ticket_b}), None)
        if grupo is None:
            return None
        if grupo["status"] == STATUS_POSICAO_ABERTA:
            return None

        linha_a = df[df["id_posicao"] == ticket_a].iloc[0].to_dict()
        linha_b = df[df["id_posicao"] == ticket_b].iloc[0].to_dict()
        if linha_a["datetime_entrada"] <= linha_b["datetime_entrada"]:
            perna_entrada, perna_saida = linha_a, linha_b
        else:
            perna_entrada, perna_saida = linha_b, linha_a

        pnl_pontos, pnl_reais = grupo["pnl_pontos"], grupo["pnl_reais"]
        preco_saida_grupo, datetime_saida_grupo = grupo["preco_saida"], grupo["datetime_saida"]

        notas = _para_lista(perna_entrada.get("notas_cronologicas"))
        narrativa = "\n".join(f"[{n['hora']}] {n['texto']}" for n in notas) or None
        narrativa_grupo = (
            f"[scale-in — tickets MT5 {int(perna_entrada['id_posicao'])} (1ª entrada) "
            f"+ {int(perna_saida['id_posicao'])} (contrato adicionado)]"
            + (f"\n{narrativa}" if narrativa else "")
        )

        imagens_galeria = _para_lista(perna_entrada.get("imagens_em_andamento"))
        imagens_restantes = [img for img in imagens_galeria if img != imagem_principal]

        campos = {
            "estrategia_tags": _para_lista(perna_entrada.get("estrategia_tags_preliminar")),
            "sala_analise": perna_entrada.get("sala_analise_preliminar"),
            "alvo_pontos": perna_entrada.get("alvo_pontos_preliminar"),
            "stop_pontos": perna_entrada.get("stop_pontos_preliminar"),
            "nivel_sr_referencia": perna_entrada.get("nivel_sr_referencia_preliminar"),
            "resumo_operacional": perna_entrada.get("resumo_operacional_preliminar"),
            "emo_confianca": perna_entrada.get("emo_confianca_preliminar"),
            "emo_humor": perna_entrada.get("emo_humor_preliminar"),
            "emo_energia": perna_entrada.get("emo_energia_preliminar"),
            "emo_atencao": perna_entrada.get("emo_atencao_preliminar"),
            "emo_presenca": perna_entrada.get("emo_presenca_preliminar"),
            "tags_emocionais": _para_lista(perna_entrada.get("tags_emocionais_preliminar")),
            "sentimento_mercado": perna_entrada.get("sentimento_mercado_preliminar"),
            "ativo": grupo["ativo"], "contrato": grupo["contrato"],
            "tipo_operacao": grupo["tipo_operacao"], "lote": grupo["volume"],
            "preco_entrada": grupo["preco_entrada"], "datetime_entrada": grupo["datetime_entrada"],
            "preco_saida": preco_saida_grupo, "datetime_saida": datetime_saida_grupo,
            "resultado_pontos": pnl_pontos, "saldo_operacao_reais": pnl_reais,
            "data_op": pd.Timestamp(grupo["datetime_entrada"]).date(),
            "tipo_saida": derivar_tipo_saida(
                perna_entrada["tipo_operacao"], perna_entrada["preco_entrada"], preco_saida_grupo,
                perna_entrada.get("sl"), perna_entrada.get("tp"),
            ),
            "obs": narrativa_grupo,
            "imagens_adicionais": imagens_restantes,
        }
        campos.update(campos_classificacao)

        imagem_bytes = None
        if imagem_principal:
            caminho_img = cfg.PASTA_DIARIO_IMAGENS / imagem_principal
            if caminho_img.exists():
                imagem_bytes = caminho_img.read_bytes()

    id_trade = registrar_trade(campos, imagem_bytes=imagem_bytes)
    if id_trade is None:
        return None
    _marcar_tickets_finalizados([ticket_a, ticket_b], id_trade)

    with persistencia.lock_posicoes_abertas(
            tentativas=cfg.DIARIO_LOCK_USUARIO_TENTATIVAS,
            espera_segundos=cfg.DIARIO_LOCK_USUARIO_ESPERA_S) as adquirida:
        if not adquirida:
            return id_trade
        df = persistencia.carregar_posicoes_abertas()
        if df is not None and not df.empty:
            df_restante = df[~df["id_posicao"].isin([ticket_a, ticket_b])]
            persistencia.salvar_posicoes_abertas(df_restante)
    return id_trade


# =============================================================================
# ORDENS PENDENTES (ainda não executadas) — mesma seção "Posição" do Diário
# =============================================================================
# Ao contrário de `posicoes_abertas`, aqui não há nada pra o usuário editar
# (nota/tags/imagem) — é puramente informativo até a ordem executar (vira
# posição, capturada por `sincronizar_posicoes_abertas`) ou ser cancelada.
# Por isso o sync é um simples "substitui tudo" a cada ciclo, sem diff
# nem preservar campo nenhum entre chamadas.

COLUNAS_ORDENS_PENDENTES = [
    "ticket", "ativo", "contrato", "tipo_ordem", "volume",
    "preco_pedido", "sl", "tp", "datetime_criacao", "comment",
]

# Eventos de ordens pendentes (2026-08-02, pedido do Jesué: "eu quero que
# comece a registrar tudo a partir de agora puxando do MT5" — timing de
# ajuste de stop/breakeven). Achado real que motivou o desenho abaixo: a
# conta do Jesué é hedging e NÃO usa SL/TP nativo do MT5 — confirmado
# empiricamente, `sl`/`tp` vêm `None` tanto em `positions_get()` quanto em
# `orders_get()`/`history_orders_get()` pra toda posição/ordem real
# testada. O único sinal objetivo de "ele ajustou o risco" que o MT5
# realmente expõe é a ORDEM PENDENTE (limitada/stop) que faz o papel de
# alvo/stop nesta conta — quando ela muda de preço, é o ajuste; quando
# aparece, é uma nova proteção armada; quando some, foi disparada ou
# cancelada (não dá pra distinguir só com o snapshot de ordens pendentes —
# cruzar com `listar_posicoes_abertas`/histórico de trade na hora da
# análise, não aqui). Log só daqui pra frente, nunca retroativo.
COLUNAS_EVENTOS_ORDENS_PENDENTES = [
    "datetime_detectado", "tipo_evento", "ticket", "ativo", "contrato",
    "tipo_ordem", "preco_anterior", "preco_novo", "volume",
]


def detectar_eventos_ordens_pendentes(df_anterior: pd.DataFrame | None, df_atual: pd.DataFrame) -> pd.DataFrame:
    """Compara o snapshot de ordens pendentes do ciclo anterior com o atual
    e retorna as diferenças como eventos ('criada'/'modificada'/'removida').
    Função PURA (sem I/O) — fácil de testar isolada. `df_anterior=None`
    (nenhum snapshot persistido ainda — só acontece na primeiríssima vez que
    este recurso roda) não gera eventos, já que não há base de comparação
    nenhuma. Um `df_anterior` vazio de verdade (0 ordens no ciclo passado,
    confirmado) É uma base válida — uma ordem aparecendo a partir daí GERA
    evento 'criada' normalmente (bug real pego em teste: um `return` cedo
    demais aqui tratava "vazio" igual a "não sei", perdendo a primeira ordem
    de cada posição nova)."""
    if df_anterior is None:
        return pd.DataFrame(columns=COLUNAS_EVENTOS_ORDENS_PENDENTES)
    agora = datetime.now()
    anterior_por_ticket = df_anterior.set_index("ticket").to_dict("index") if not df_anterior.empty else {}
    atual_por_ticket = df_atual.set_index("ticket").to_dict("index") if not df_atual.empty else {}

    eventos = []
    for ticket, linha in atual_por_ticket.items():
        if ticket not in anterior_por_ticket:
            eventos.append({
                "datetime_detectado": agora, "tipo_evento": "criada", "ticket": ticket,
                "ativo": linha["ativo"], "contrato": linha["contrato"], "tipo_ordem": linha["tipo_ordem"],
                "preco_anterior": None, "preco_novo": linha["preco_pedido"], "volume": linha["volume"],
            })
        else:
            preco_antigo = anterior_por_ticket[ticket]["preco_pedido"]
            if preco_antigo != linha["preco_pedido"]:
                eventos.append({
                    "datetime_detectado": agora, "tipo_evento": "modificada", "ticket": ticket,
                    "ativo": linha["ativo"], "contrato": linha["contrato"], "tipo_ordem": linha["tipo_ordem"],
                    "preco_anterior": preco_antigo, "preco_novo": linha["preco_pedido"], "volume": linha["volume"],
                })
    for ticket, linha in anterior_por_ticket.items():
        if ticket not in atual_por_ticket:
            eventos.append({
                "datetime_detectado": agora, "tipo_evento": "removida", "ticket": ticket,
                "ativo": linha["ativo"], "contrato": linha["contrato"], "tipo_ordem": linha["tipo_ordem"],
                "preco_anterior": linha["preco_pedido"], "preco_novo": None, "volume": linha["volume"],
            })
    return pd.DataFrame(eventos, columns=COLUNAS_EVENTOS_ORDENS_PENDENTES)


def sincronizar_ordens_pendentes(df_ordens_mt5: pd.DataFrame | None) -> None:
    """Substitui `ordens_pendentes.parquet` pelo snapshot atual de
    `mt5_loader.buscar_ordens_pendentes()`. `None` (falha de MT5) não apaga
    o que já existe — só um DataFrame vazio de verdade (sem ordens agora)
    zera a tabela. Antes de substituir, compara com o snapshot anterior
    (`detectar_eventos_ordens_pendentes`) e acrescenta qualquer diferença
    ao log append-only de eventos — nunca reescreve o log, só adiciona."""
    if df_ordens_mt5 is None:
        return
    novo_snapshot = (df_ordens_mt5[COLUNAS_ORDENS_PENDENTES] if not df_ordens_mt5.empty
                      else pd.DataFrame(columns=COLUNAS_ORDENS_PENDENTES))
    anterior = persistencia.carregar_ordens_pendentes()
    eventos = detectar_eventos_ordens_pendentes(anterior, novo_snapshot)
    persistencia.salvar_eventos_ordens_append(eventos)
    persistencia.salvar_ordens_pendentes(novo_snapshot)


def listar_ordens_pendentes() -> pd.DataFrame:
    """Carrega a tabela de ordens pendentes. DataFrame vazio (colunas
    garantidas) se nada foi sincronizado ainda."""
    df = persistencia.carregar_ordens_pendentes()
    if df is None:
        return pd.DataFrame(columns=COLUNAS_ORDENS_PENDENTES)
    return df


def listar_eventos_ordens_pendentes() -> pd.DataFrame:
    """Log de eventos de ordens pendentes (criada/modificada/removida),
    mais recente primeiro. DataFrame vazio (colunas garantidas) se o
    recurso ainda não gerou nenhum evento."""
    df = persistencia.carregar_eventos_ordens()
    if df is None or df.empty:
        return pd.DataFrame(columns=COLUNAS_EVENTOS_ORDENS_PENDENTES)
    return df.sort_values("datetime_detectado", ascending=False).reset_index(drop=True)


# -----------------------------------------------------------------------------
# QUALIDADE DE EXECUÇÃO (2026-08-04) — quantos pontos o preço de entrada/
# saída ficou do melhor preço disponível nos 30s ao redor do fill, calculado
# a partir do tick real do MT5. Mesmo cálculo usado no relatório avulso de
# backtesting tick a tick, agora registrado PRA TODO TRADE REAL a partir de
# agora (pedido do Jesué: "deve ser registrado a partir de agora e também
# usado no backtesting como parâmetro de análise") — não é um backfill
# histórico obrigatório, mas como o tick de trades recentes (~4 meses,
# ver spec_prototipo_backtesting_tick.md) ainda está disponível, o scan
# abaixo acaba pegando de graça o que ainda for possível calcular.
# -----------------------------------------------------------------------------

COLUNAS_QUALIDADE_EXECUCAO = [
    "id_trade", "ativo", "qualidade_entrada_pts", "amplitude_entrada_pts",
    "qualidade_saida_pts", "amplitude_saida_pts", "calculado_em",
]

_JANELA_QUALIDADE_EXECUCAO = timedelta(seconds=30)


def calcular_qualidade_execucao_trade(trade: dict) -> dict | None:
    """Busca tick real ao redor da entrada e da saída de UM trade e calcula
    a distância (em pontos) entre o preço do fill e o melhor preço que
    passou na janela de 30s antes/depois. Retorna `None` só se a chamada ao
    MT5 falhar de verdade (IPC instável) — tick indisponível (contrato
    antigo, fora da janela de retenção) retorna um dict com os campos de
    qualidade em `None`, pra marcar a tentativa e não ficar re-checando o
    mesmo trade morto a cada ciclo (ver `atualizar_qualidade_execucao_pendentes`).
    """
    contrato = trade.get("contrato")
    entrada_dt = trade.get("datetime_entrada")
    saida_dt = trade.get("datetime_saida")
    if not contrato or pd.isna(entrada_dt) or pd.isna(saida_dt):
        return None
    entrada_dt = pd.Timestamp(entrada_dt).to_pydatetime()
    saida_dt = pd.Timestamp(saida_dt).to_pydatetime()
    tipo = trade.get("tipo_operacao")
    preco_entrada = trade.get("preco_entrada")
    preco_saida = trade.get("preco_saida")

    def _qualidade_janela(instante, preco_fill, melhor_lado):
        try:
            ticks = mt5_loader.buscar_ticks_periodo(
                contrato, instante - _JANELA_QUALIDADE_EXECUCAO, instante + _JANELA_QUALIDADE_EXECUCAO)
        except Exception:
            _log_sync.exception("Falha em buscar_ticks_periodo (qualidade de execução, trade %s)", trade.get("id_trade"))
            return None, None, False  # falha de MT5 de verdade — não marca tentativa
        if ticks is None or ticks.empty:
            return None, None, True  # tick indisponível — marca tentativa, não é erro
        preco_melhor = ticks["price"].min() if melhor_lado == "min" else ticks["price"].max()
        amplitude = float(ticks["price"].max() - ticks["price"].min())
        qualidade = float(preco_fill - preco_melhor) if melhor_lado == "min" else float(preco_melhor - preco_fill)
        return round(qualidade, 1), round(amplitude, 1), True

    # long: melhor entrada = menor preço da janela; melhor saída = maior.
    # short: invertido.
    lado_entrada = "min" if tipo == "long" else "max"
    lado_saida = "max" if tipo == "long" else "min"

    qual_entrada, amp_entrada, ok_entrada = _qualidade_janela(entrada_dt, preco_entrada, lado_entrada)
    qual_saida, amp_saida, ok_saida = _qualidade_janela(saida_dt, preco_saida, lado_saida)
    if not ok_entrada or not ok_saida:
        return None  # falha real de MT5 em pelo menos uma janela — não marca tentativa, tenta de novo no próximo ciclo

    return {
        "id_trade": trade["id_trade"], "ativo": trade.get("ativo"),
        "qualidade_entrada_pts": qual_entrada, "amplitude_entrada_pts": amp_entrada,
        "qualidade_saida_pts": qual_saida, "amplitude_saida_pts": amp_saida,
        "calculado_em": datetime.now(),
    }


def atualizar_qualidade_execucao_pendentes(limite: int = 20) -> int:
    """Varre os trades reais com timestamps completos que ainda não têm
    linha em `qualidade_execucao.parquet` e calcula pros `limite` mais
    recentes (prioriza trades novos — o resto do backlog é pego nos
    próximos ciclos, sem custo de MT5 concentrado num ciclo só). Retorna
    quantos trades foram processados (calculados OU marcados como
    indisponíveis) nesta chamada."""
    df = listar_trades()
    reais = df[~df["is_simulated"].astype(bool)]
    reais = reais[reais["datetime_entrada"].notna() & reais["datetime_saida"].notna() & reais["contrato"].notna()]
    if reais.empty:
        return 0

    existente = persistencia.carregar_qualidade_execucao()
    ja_calculados = set(existente["id_trade"]) if existente is not None and not existente.empty else set()
    pendentes = reais[~reais["id_trade"].isin(ja_calculados)].sort_values("data_op", ascending=False)
    if pendentes.empty:
        return 0
    pendentes = pendentes.head(limite)

    linhas = []
    for _, trade in pendentes.iterrows():
        resultado = calcular_qualidade_execucao_trade(trade.to_dict())
        if resultado is not None:
            linhas.append(resultado)
    if linhas:
        persistencia.salvar_qualidade_execucao_upsert(pd.DataFrame(linhas, columns=COLUNAS_QUALIDADE_EXECUCAO))
    return len(linhas)


def mesclar_qualidade_execucao(df_trades: pd.DataFrame) -> pd.DataFrame:
    """Left-join de `df_trades` (ex.: saída de `listar_trades()`) com a
    qualidade de execução calculada, por `id_trade` — pra usar como
    parâmetro de análise no backtesting sem acoplar os dois arquivos.
    Trades sem qualidade calculada (ainda não processados, ou tick
    indisponível) vêm com as colunas de qualidade em `None`."""
    qualidade = persistencia.carregar_qualidade_execucao()
    colunas_extra = [c for c in COLUNAS_QUALIDADE_EXECUCAO if c not in ("id_trade", "ativo")]
    if qualidade is None or qualidade.empty:
        for col in colunas_extra:
            df_trades[col] = None
        return df_trades
    return df_trades.merge(qualidade[["id_trade"] + colunas_extra], on="id_trade", how="left")
