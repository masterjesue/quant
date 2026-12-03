# =============================================================================
# contas_ativos.py — Catálogo de Ativos, Contas e Carteiras
# =============================================================================
# Gerenciamento de Contas e Carteiras (2026-08-14, pedido explícito do
# Jesué) — generaliza o que hoje é hardcoded em `config_backtest.py`
# (`ATIVOS_DIARIO`, `ATIVOS_QUANT_LAB`, `ATIVOS_CTRADER`,
# `ATIVOS_NINJATRADER`, `VALOR_PONTO`, `MOEDA_ATIVO`,
# `UNIDADE_PONTUACAO_ATIVO`, `TAMANHO_PIP`, `CONTA_NINJATRADER`) em 3
# catálogos Parquet editáveis: Ativos, Contas, Carteiras. As constantes
# antigas em `config_backtest.py` NÃO são apagadas — ficam como "seed
# default" pro primeiro uso (mesmo destino que `cfg.JANELAS_PREGAO` já
# teve quando virou `diario_janelas.parquet`).
#
# ATENÇÃO posição no grafo de import — este módulo importa SÓ
# `config_backtest`/`config_operacional`/`persistencia`, NUNCA
# `diario_trade`. Motivo: `diario_trade.py` já `import mt5_loader`
# (ciclo pré-existente na direção diario_trade -> mt5_loader); e
# `mt5_loader.py`/`ctrader_openapi_loader.py` precisam LER o catálogo de
# Ativos (hoje leem `cfg.ATIVOS`/`cfg.VALOR_PONTO` direto). Se este
# catálogo morasse dentro de `diario_trade.py` (a escolha óbvia,
# espelhando o cadastro de Sessão/Janela literalmente), os loaders
# precisariam `import diario_trade`, fechando o ciclo
# `diario_trade -> mt5_loader -> contas_ativos -> diario_trade`. Por
# isso: `contas_ativos.py` fica no mesmo nível de `persistencia.py`,
# importado POR `diario_trade`/`mt5_loader`/`ctrader_openapi_loader`/
# `dashboard.py`/`diario_app_classico.py`, nunca o contrário.
#
# Duplica de propósito `_slugificar`/`_proximo_id` (já existem em
# `diario_trade.py`) em vez de importá-las de lá — são helpers
# genéricos de poucas linhas, duplicar é mais barato e mais seguro do
# que criar mais um módulo só pra 2 funções, e evita reabrir o mesmo
# risco de ciclo de import pelo caminho de trás.
# =============================================================================

import re
import time
import unicodedata
from datetime import datetime

import pandas as pd

import config_backtest as cfg
import config_operacional
import persistencia

# Troca de conta Real/Demo cTrader via UI (2026-08-18) — `ctid_trader_
# account_id` (COLUNAS_CONTAS abaixo) precisa ler o valor ATUAL do
# arquivo gitignored no momento do seed. Import protegido — mesmo
# espírito de `dashboard.py` (`CTRADER_OK`): `credenciais_ctrader.py`
# pode não existir noutra máquina, e este módulo é importado por código
# bem mais fundamental (testes, loaders) que não pode falhar por causa
# de um arquivo de segredo ausente.
try:
    import credenciais_ctrader
except ImportError:
    credenciais_ctrader = None

# Cache curto (TTL, não invalidação por escrita entre processos) — motivo
# real: `dashboard.py` lê os derivados deste módulo (`ativos_por_
# corretora`/`ativos_motor`/etc.) de HOT PATHS — `atualizar_candle_atual`/
# `atualizar_dashboard`, disparados a cada 1s pelo `interval-live` — que
# antes eram lookup O(1) numa constante Python (`cfg.ATIVOS_CTRADER`).
# Reler o Parquet do disco a cada tick seria uma regressão real de
# performance (I/O de disco por segundo, todo processo, pra um dado que
# muda raríssimas vezes). TTL curto mantém o catálogo fresco o bastante
# pra edições feitas pela UI aparecerem quase na hora, sem pagar esse
# custo — mesma tolerância de atraso já aceita em outros pontos do
# sistema (ex: sync de posição documentado como "até 30s de atraso").
# Escritores (`criar_ativo`/`editar_ativo`/etc.) invalidam o cache do
# PRÓPRIO processo imediatamente após salvar, então quem acabou de editar
# vê o resultado na hora; outros processos convergem dentro do TTL.
_CACHE_TTL_S = 5.0
_cache_ativos: tuple[float, pd.DataFrame] | None = None
_cache_contas: tuple[float, pd.DataFrame] | None = None
_cache_carteiras: tuple[float, pd.DataFrame] | None = None
# Cache derivado de `listar_ativos()` por combinação de filtro — bug real
# 2026-08-15 (hard test): `_carregar_ativos_com_cache()` já era cacheado
# (TTL acima), mas o filtro+`sort_values`/`reset_index` de `listar_ativos`
# era refeito em TODA chamada mesmo dentro da janela de cache — e
# `moeda_ativo`/`valor_ponto`/`unidade_pontuacao` chamam `listar_ativos`
# uma vez POR LINHA em loops de grid (ex: `_linhas_grid_historico`,
# diario_app_classico.py), então uma grade de 252 trades repetia esse
# sort 252 vezes. Medido via cProfile: ~70% do custo da troca pra aba
# Histórico. Mesma disciplina de invalidação do cache bruto acima —
# `_invalidar_cache_ativos()` limpa os dois juntos, nunca serve visão
# obsoleta além do TTL.
_cache_listar_ativos: dict[tuple, tuple[float, pd.DataFrame]] = {}

COLUNAS_ATIVOS = [
    "id", "slug", "nome_exibicao", "nome_broker", "corretora", "moeda",
    "valor_ponto", "unidade_pontuacao", "tamanho_pip",
    "tem_pipeline_motor", "tem_pipeline_quant_lab", "tem_tick_persistencia",
    "status", "origem_descoberta", "ativo", "criado_em", "atualizado_em",
]

COLUNAS_CONTAS = [
    "id", "slug", "nome_exibicao", "corretora", "tipo_conta", "tipo_execucao",
    "credenciais_ref", "identificador_login", "ativa", "status_conexao_slug",
    # Troca de conta Real/Demo cTrader via UI (2026-08-18) — só relevante
    # pra `corretora=="cTrader"`, nullable nas demais. NÃO-secreto (é só
    # o número de conta da Open API, não um token) — a credencial de
    # verdade continua só em `credenciais_ctrader.CTRADER_OPENAPI_CONTAS`,
    # gitignored, indexado por este mesmo id.
    "ctid_trader_account_id",
    # Contas de avaliação/financiadas por mesa proprietária (2026-08-20,
    # ex: Tradeify, Apex) — dict opcional (mesmo princípio do campo
    # `ativos` de Carteira: nullable, sem colunas fixas por regra) em vez
    # de 1 coluna por regra, porque cada mesa tem um conjunto diferente
    # (algumas têm "consistência", outras não; drawdown pode ser
    # "trailing" ou estático) — evita migração de schema toda vez que uma
    # mesa nova aparece. Chaves usadas até agora: prop_firm, programa,
    # saldo_inicial, tipo_drawdown ("trailing"/"estatico"),
    # valor_drawdown_maximo, meta_lucro, percentual_consistencia,
    # dias_minimos_operados, limite_perda_diaria, percentual_taxa_mesa,
    # fase ("avaliacao"/"financiada"). Só dado cadastrado — nenhum motor
    # de alerta/monitoramento consome isto ainda.
    "regras_prop_firm",
    "criado_em", "atualizado_em",
]

COLUNAS_CARTEIRAS = [
    "id", "slug", "nome_exibicao", "conta_id", "ativos", "ativa",
    "criado_em", "atualizado_em",
    # Item C do pacote de vitórias rápidas vs. KTrader (2026-08-21) — R:R
    # mínimo/alvo desta carteira (ex: "só entro com pelo menos 1:3"),
    # constante pra todos os trades dela. Comparado contra `r_multiple_
    # trade` (R EXECUTADO real, já calculado por trade a partir de
    # `resultado_pontos`/`stop_pontos` — não duplicado aqui). Nullable —
    # carteira sem meta de R:R definida simplesmente não mostra comparação.
    "risco_retorno_minimo",
    # Item H da Fase 2 vs. KTrader (2026-08-24) — Carteira como pote de
    # capital com identidade própria: moeda ("BRL"/"USD", `None` cai no
    # mesmo fallback BRL de `moeda_ativo()`), saldo inicial e meta de lucro
    # NA MOEDA DA CARTEIRA (não convertidos). Escopo deliberadamente restrito
    # a estes 3 campos — não migra o resto do sistema pra multi-moeda: as
    # agregações globais (calendário, Mentor de IA, etc.) continuam
    # consolidando em BRL de propósito, só o card de status desta carteira
    # específica usa `calcular_estatisticas(ativos=carteira.ativos, ...)`,
    # que já resolve moeda sozinha pelos ativos filtrados.
    "moeda", "saldo_inicial", "meta_lucro",
]

# Status possíveis de um Ativo — "pendente_revisao" é o estado de um ativo
# auto-descoberto por uma thread de sync (ex: um símbolo cTrader novo, ou
# um contrato NinjaTrader não catalogado) até o Jesué confirmar/completar
# os metadados dele pela UI (ver `aprovar_ativo_pendente`).
STATUS_ATIVO_ATIVO = "ativo"
STATUS_ATIVO_PENDENTE = "pendente_revisao"
STATUS_ATIVO_INATIVO = "inativo"

TIPO_CONTA_REAL = "real"
TIPO_CONTA_SIMULADOR = "simulador"

TIPO_EXECUCAO_HEDGING = "hedging"
TIPO_EXECUCAO_NETTING = "netting"


def _slugificar(nome: str) -> str:
    """Mesma convenção de `diario_trade._slugificar` (snake_case sem
    acento) — duplicada aqui de propósito, ver docstring do módulo."""
    sem_acento = unicodedata.normalize("NFKD", nome.strip().lower())
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    s = re.sub(r"[\s\-]+", "_", sem_acento)
    s = re.sub(r"[^a-z0-9_]", "", s)
    return s or "sem_nome"


def _proximo_id(df: pd.DataFrame | None) -> int:
    if df is None or df.empty:
        return 1
    return int(df["id"].max()) + 1


# -----------------------------------------------------------------------------
# ATIVOS
# -----------------------------------------------------------------------------

def _seed_ativos() -> pd.DataFrame:
    """Seed automático a partir das constantes hardcoded de
    `config_backtest.py` — preserva o comportamento atual byte a byte,
    mesmo espírito de `diario_trade.listar_janelas` semeando de
    `cfg.JANELAS_PREGAO`. Roda 1x só, na 1ª chamada de `listar_ativos`
    (ou qualquer outra função deste módulo) quando o Parquet ainda não
    existe em disco."""
    agora = datetime.now()
    ativos_tick = set(cfg.ATIVOS_COM_TICK_PERSISTENCIA) | set(cfg.ATIVOS_CTRADER)
    ativos_quant_lab = set(cfg.ATIVOS_QUANT_LAB)
    # `cfg.ATIVOS` (motor de candle/feature completo, só WIN/WDO) e
    # `cfg.ATIVOS_QUANT_LAB` (= ATIVOS + ATIVOS_CTRADER, seletor da tela
    # Quant Lab) são conjuntos DIFERENTES hoje — XAUUSD/EURUSD aparecem no
    # seletor do Quant Lab mas nunca passam pelo motor de feature completo
    # (Big Players/correlação DI ficam escondidos pra eles, ver
    # dashboard.py). Por isso 2 flags separadas, não 1 só.
    ativos_motor_set = set(cfg.ATIVOS)

    def _linha(nome_broker: str, corretora: str, **extra) -> dict:
        base = {
            "id": None,  # preenchido abaixo, depois de montar a lista inteira
            "slug": _slugificar(nome_broker),
            "nome_exibicao": nome_broker,
            "nome_broker": nome_broker,
            "corretora": corretora,
            "moeda": cfg.MOEDA_ATIVO.get(nome_broker, "BRL"),
            "valor_ponto": cfg.VALOR_PONTO.get(nome_broker),
            "unidade_pontuacao": cfg.UNIDADE_PONTUACAO_ATIVO.get(nome_broker, "pts"),
            "tamanho_pip": cfg.TAMANHO_PIP.get(nome_broker),
            "tem_pipeline_motor": nome_broker in ativos_motor_set,
            "tem_pipeline_quant_lab": nome_broker in ativos_quant_lab,
            "tem_tick_persistencia": nome_broker in ativos_tick,
            "status": STATUS_ATIVO_ATIVO,
            "origem_descoberta": "seed",
            "ativo": True,
            "criado_em": agora,
            "atualizado_em": agora,
        }
        base.update(extra)
        return base

    linhas = [
        _linha("WIN", "MT5"),
        _linha("WDO", "MT5"),
        _linha("BIT", "MT5"),
        _linha("XAUUSD", "cTrader"),
        _linha("EURUSD", "cTrader"),
    ]
    for nome_nt in cfg.ATIVOS_NINJATRADER:
        linhas.append(_linha(nome_nt, "NinjaTrader"))
    # Forex Dukascopy (2026-09-01) — candle histórico fundo pro Quant Lab.
    # XAUUSD/EURUSD já entraram acima via cTrader (o histórico re-source pra
    # Dukascopy é só troca de fonte, não muda o cadastro). Aqui só os NOVOS.
    for nome_duka in cfg.ATIVOS_DUKASCOPY:
        if nome_duka not in {l["nome_broker"] for l in linhas}:
            linhas.append(_linha(nome_duka, "Dukascopy"))

    for i, linha in enumerate(linhas):
        linha["id"] = i + 1
    return pd.DataFrame(linhas, columns=COLUNAS_ATIVOS)


def _invalidar_cache_ativos():
    global _cache_ativos
    _cache_ativos = None
    _cache_listar_ativos.clear()


def _carregar_ativos_com_cache() -> pd.DataFrame:
    # `.copy()` no retorno cacheado (mesmo cuidado aplicado em
    # persistencia.carregar_diario, achado real 2026-08-15) — nenhum
    # chamador atual muta o df em memória, mas devolver o objeto cru
    # deixaria qualquer mutação futura vazar pros outros chamadores que
    # compartilham este cache dentro da mesma janela de TTL.
    global _cache_ativos
    agora = time.monotonic()
    if _cache_ativos is not None and (agora - _cache_ativos[0]) < _CACHE_TTL_S:
        return _cache_ativos[1].copy()
    df = persistencia.carregar_ativos()
    if df is None:
        df = _seed_ativos()
        persistencia.salvar_ativos(df)
    df = df.reindex(columns=COLUNAS_ATIVOS)
    _cache_ativos = (agora, df)
    return df.copy()


def listar_ativos(somente_ativos: bool = True, corretora: str | None = None,
                   status: str | None = None) -> pd.DataFrame:
    chave = (somente_ativos, corretora, status)
    agora = time.monotonic()
    cache = _cache_listar_ativos.get(chave)
    if cache is not None and (agora - cache[0]) < _CACHE_TTL_S:
        return cache[1].copy()
    df = _carregar_ativos_com_cache()
    if somente_ativos:
        df = df[df["ativo"].astype(bool)]
    if corretora is not None:
        df = df[df["corretora"] == corretora]
    if status is not None:
        df = df[df["status"] == status]
    resultado = df.sort_values("nome_exibicao").reset_index(drop=True)
    _cache_listar_ativos[chave] = (agora, resultado)
    return resultado.copy()


def criar_ativo(nome_broker: str, nome_exibicao: str, corretora: str, moeda: str,
                 unidade_pontuacao: str, valor_ponto: float | None = None,
                 tamanho_pip: float | None = None, tem_pipeline_quant_lab: bool = False,
                 tem_tick_persistencia: bool = False, status: str = STATUS_ATIVO_ATIVO,
                 origem_descoberta: str = "manual") -> int | None:
    with persistencia.lock_ativos() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_ativos()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_ATIVOS)
        agora = datetime.now()
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome_broker),
            "nome_exibicao": nome_exibicao.strip(), "nome_broker": nome_broker,
            "corretora": corretora, "moeda": moeda, "valor_ponto": valor_ponto,
            "unidade_pontuacao": unidade_pontuacao, "tamanho_pip": tamanho_pip,
            "tem_pipeline_quant_lab": tem_pipeline_quant_lab,
            "tem_tick_persistencia": tem_tick_persistencia, "status": status,
            "origem_descoberta": origem_descoberta, "ativo": True,
            "criado_em": agora, "atualizado_em": agora,
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_ativos(df.reindex(columns=COLUNAS_ATIVOS))
        _invalidar_cache_ativos()
        return nova["id"]


def editar_ativo(id_ativo: int, **campos) -> bool:
    with persistencia.lock_ativos() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_ativos()
        if df is None or id_ativo not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_ativo][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_ATIVOS:
                df.at[idx, chave] = valor
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_ativos(df)
        _invalidar_cache_ativos()
        return True


def desativar_ativo(id_ativo: int) -> bool:
    """Soft-delete só — mesmo tratamento de Estratégias (catálogo mais
    referenciado/fundamental não ganha hard-delete)."""
    return editar_ativo(id_ativo, ativo=False, status=STATUS_ATIVO_INATIVO)


def garantir_ativos_dukascopy() -> list[str]:
    """Idempotente. Cria no catálogo os ativos forex novos de
    `cfg.ATIVOS_DUKASCOPY` que ainda não existem (US100/GBPUSD/USDJPY num
    catálogo criado antes de 2026-09-01; XAUUSD/EURUSD já existem via
    cTrader). O `_seed_ativos` já cobre instalação nova — esta função é o
    caminho de MIGRAÇÃO pra quem já tem o Parquet. Chamada no topo de
    `run_backtest.rodar_setup_dukascopy`. Devolve os nomes criados agora."""
    existentes = set(listar_ativos(somente_ativos=False)["nome_broker"])
    criados = []
    for nome in cfg.ATIVOS_DUKASCOPY:
        if nome in existentes:
            continue
        criar_ativo(
            nome_broker=nome, nome_exibicao=nome, corretora="Dukascopy",
            moeda=cfg.MOEDA_ATIVO.get(nome, "USD"),
            unidade_pontuacao=cfg.UNIDADE_PONTUACAO_ATIVO.get(nome, "pts"),
            tamanho_pip=cfg.TAMANHO_PIP.get(nome),
            tem_pipeline_quant_lab=True, tem_tick_persistencia=False,
            origem_descoberta="seed_dukascopy",
        )
        criados.append(nome)
    return criados


def registrar_ativo_auto_descoberto(nome_broker: str, corretora: str) -> int:
    """Upsert idempotente chamado por uma thread de sync ao encontrar um
    símbolo/contrato que não está no catálogo ainda (ex: novo par cTrader,
    novo contrato NinjaTrader pós-rollover). Nunca ativa o ativo sozinho —
    entra como `status=pendente_revisao`, com metadados vazios, só pra
    ficar VISÍVEL pro Jesué completar pela UI (ver `aprovar_ativo_pendente`).
    Idempotente: se já existe uma linha com esse `nome_broker`+`corretora`
    (em qualquer status), devolve o `id` dela sem duplicar."""
    with persistencia.lock_ativos() as adquirida:
        if not adquirida:
            # Trava ocupada — não é crítico bloquear o chamador (thread de
            # sync); quem chamou segue sem tratar o ativo neste ciclo, tenta
            # de novo no próximo (mesma disciplina dos syncs de posição).
            return -1
        df = persistencia.carregar_ativos()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_ATIVOS)
        existente = df[(df["nome_broker"] == nome_broker) & (df["corretora"] == corretora)]
        if not existente.empty:
            return int(existente.iloc[0]["id"])
        agora = datetime.now()
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome_broker),
            "nome_exibicao": nome_broker, "nome_broker": nome_broker,
            "corretora": corretora, "moeda": None, "valor_ponto": None,
            "unidade_pontuacao": "pts", "tamanho_pip": None,
            "tem_pipeline_quant_lab": False, "tem_tick_persistencia": False,
            "status": STATUS_ATIVO_PENDENTE,
            "origem_descoberta": f"auto_{corretora.lower()}",
            "ativo": False, "criado_em": agora, "atualizado_em": agora,
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_ativos(df.reindex(columns=COLUNAS_ATIVOS))
        _invalidar_cache_ativos()
        return nova["id"]


def aprovar_ativo_pendente(id_ativo: int, **campos_completar) -> bool:
    """Confirma um ativo `pendente_revisao` — completa os metadados
    (moeda/valor_ponto/unidade_pontuacao/etc, via `campos_completar`) e
    vira `status=ativo`, `ativo=True`."""
    campos_completar.setdefault("status", STATUS_ATIVO_ATIVO)
    campos_completar.setdefault("ativo", True)
    return editar_ativo(id_ativo, **campos_completar)


def garantir_ativo_conhecido(nome_broker: str, corretora: str | None = None) -> None:
    """Gancho de auto-cadastro (pedido do Jesué 2026-08-14: "se eu fizer um
    trade em algum ativo diferente, esse ativo deve ir para o cadastro
    automaticamente"). Fast path via cache (`_carregar_ativos_com_cache`,
    TTL 5s): ativo já catalogado é no-op, zero lock — cobre a esmagadora
    maioria dos trades reais. Só no slow path (nome_broker desconhecido)
    chama `registrar_ativo_auto_descoberto`, que toma o lock de verdade.
    `corretora=None`/desconhecida vira `"Desconhecida"` — valor de catálogo
    válido, aparece em Ativos como qualquer outro pendente de revisão pro
    Jesué corrigir na aprovação (quem chama isso às vezes só tem um palpite
    de corretora, não um fato — ver `diario_trade._corretora_provavel`)."""
    df = _carregar_ativos_com_cache()
    if nome_broker in set(df["nome_broker"]):
        return
    registrar_ativo_auto_descoberto(nome_broker, corretora or "Desconhecida")


def ativo_pendente_revisao(nome_broker: str) -> bool:
    """True se o ativo está `pendente_revisao` OU nem existe no catálogo
    ainda — nunca confundir "não sei" com "sei que está aprovado", mesmo
    princípio defensivo de `valor_ponto`/`moeda_ativo` (que devolvem
    `None`/fallback seguro em vez de assumir)."""
    df = _carregar_ativos_com_cache()
    linha = df[df["nome_broker"] == nome_broker]
    if linha.empty:
        return True
    return bool(linha.iloc[0]["status"] == STATUS_ATIVO_PENDENTE)


# -----------------------------------------------------------------------------
# CONTAS
# -----------------------------------------------------------------------------

def _seed_contas() -> pd.DataFrame:
    """Seed automático preservando o estado implícito de hoje: 1 conta
    real MT5 (hedging, login implícito do terminal), 1 conta real cTrader
    (netting), 1 conta simuladora NinjaTrader (netting). `ativa` das
    contas cTrader/NinjaTrader lê o flag ATUAL de `config_operacional` no
    momento do seed (não hardcoda True/False) — preserva o estado de
    quem já ligou/desligou o sync antes deste catálogo existir."""
    agora = datetime.now()
    linhas = [
        {
            "id": 1, "slug": "mt5_btg_real", "nome_exibicao": "MT5 BTG Pactual (Real)",
            "corretora": "MT5", "tipo_conta": TIPO_CONTA_REAL,
            "tipo_execucao": TIPO_EXECUCAO_HEDGING, "credenciais_ref": None,
            "identificador_login": None, "ativa": True,
            "status_conexao_slug": "mt5_btg_real",
            "ctid_trader_account_id": None,
            "criado_em": agora, "atualizado_em": agora,
        },
        {
            "id": 2, "slug": "ctrader_real_6112712", "nome_exibicao": "cTrader Real 6112712 (IC Markets)",
            "corretora": "cTrader", "tipo_conta": TIPO_CONTA_REAL,
            "tipo_execucao": TIPO_EXECUCAO_NETTING, "credenciais_ref": "CTRADER_OPENAPI",
            "identificador_login": "6112712",
            "ativa": bool(config_operacional.ctrader_sync_ativo()),
            "status_conexao_slug": "ctrader_real_6112712",
            "ctid_trader_account_id": _ctid_ctrader_real_seed(),
            "criado_em": agora, "atualizado_em": agora,
        },
        {
            "id": 3, "slug": "ninjatrader_sim101", "nome_exibicao": "NinjaTrader Sim101 (Treino Apex)",
            "corretora": "NinjaTrader", "tipo_conta": TIPO_CONTA_SIMULADOR,
            "tipo_execucao": TIPO_EXECUCAO_NETTING, "credenciais_ref": None,
            "identificador_login": cfg.CONTA_NINJATRADER,
            "ativa": bool(config_operacional.ninjatrader_sync_ativo()),
            "status_conexao_slug": "ninjatrader_sim101",
            "ctid_trader_account_id": None,
            "criado_em": agora, "atualizado_em": agora,
        },
    ]
    return pd.DataFrame(linhas, columns=COLUNAS_CONTAS)


def _ctid_ctrader_real_seed() -> int | None:
    """Lê o `ctid_trader_account_id` ATUAL de `credenciais_ctrader.
    CTRADER_OPENAPI` no momento do seed (mesmo espírito de `ativa` acima
    — preserva o estado real de quem já configurou isso antes deste
    campo existir). `None` se o arquivo gitignored não existir nesta
    máquina."""
    if credenciais_ctrader is None:
        return None
    return credenciais_ctrader.CTRADER_OPENAPI.get("ctid_trader_account_id")


def _invalidar_cache_contas():
    global _cache_contas
    _cache_contas = None


def _carregar_contas_com_cache() -> pd.DataFrame:
    global _cache_contas
    agora = time.monotonic()
    if _cache_contas is not None and (agora - _cache_contas[0]) < _CACHE_TTL_S:
        return _cache_contas[1]
    df = persistencia.carregar_contas()
    if df is None:
        df = _seed_contas()
        persistencia.salvar_contas(df)
    df = df.reindex(columns=COLUNAS_CONTAS)
    _cache_contas = (agora, df)
    return df


def listar_contas(somente_ativas: bool = False, corretora: str | None = None) -> pd.DataFrame:
    """`somente_ativas` default É `False` aqui (diferente de Ativos/
    Carteiras) — a tela de Contas & Carteiras precisa listar contas
    desativadas pra reativar; quem quer só as ativas (ex: loops de sync)
    passa `somente_ativas=True` explicitamente."""
    df = _carregar_contas_com_cache()
    if somente_ativas:
        df = df[df["ativa"].astype(bool)]
    if corretora is not None:
        df = df[df["corretora"] == corretora]
    return df.sort_values("nome_exibicao").reset_index(drop=True)


def criar_conta(nome_exibicao: str, corretora: str, tipo_conta: str, tipo_execucao: str,
                 credenciais_ref: str | None = None, identificador_login: str | None = None,
                 ativa: bool = False) -> int | None:
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_contas()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CONTAS)
        agora = datetime.now()
        slug = _slugificar(nome_exibicao)
        nova = {
            "id": _proximo_id(df), "slug": slug, "nome_exibicao": nome_exibicao.strip(),
            "corretora": corretora, "tipo_conta": tipo_conta, "tipo_execucao": tipo_execucao,
            "credenciais_ref": credenciais_ref, "identificador_login": identificador_login,
            "ativa": ativa, "status_conexao_slug": slug,
            "criado_em": agora, "atualizado_em": agora,
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_contas(df.reindex(columns=COLUNAS_CONTAS))
        _invalidar_cache_contas()
        return nova["id"]


def editar_conta(id_conta: int, **campos) -> bool:
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_contas()
        if df is None or id_conta not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_conta][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_CONTAS:
                # `regras_prop_firm` é dict — mesmo problema já resolvido em
                # `atualizar_trade` (COLUNAS_LISTA_TRADE): coluna 100% vazia
                # vem como float64, atribuir dict/lista nela levanta
                # LossySetitemError; força dtype=object antes do `.at`.
                if isinstance(valor, (dict, list)) and df[chave].dtype != object:
                    df[chave] = df[chave].astype(object)
                df.at[idx, chave] = valor
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_contas(df)
        _invalidar_cache_contas()
        return True


def desativar_conta(id_conta: int) -> bool:
    return editar_conta(id_conta, ativa=False)


def excluir_conta(id_conta: int) -> bool:
    """Hard delete — recusa se alguma Carteira ainda referencia esta
    conta (checagem de integridade explícita, diferente do hard-delete
    genérico de Estratégias/Sessões/Janelas que não checa uso prévio —
    aqui o vínculo é estrutural: uma Carteira sem Conta válida não faz
    sentido, então bloqueamos em vez de deixar orfão)."""
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return False
        df_contas = persistencia.carregar_contas()
        if df_contas is None or id_conta not in set(df_contas["id"]):
            return False
        df_carteiras = persistencia.carregar_carteiras()
        if df_carteiras is not None and not df_carteiras.empty:
            if id_conta in set(df_carteiras["conta_id"]):
                return False
        df_contas = df_contas[df_contas["id"] != id_conta]
        persistencia.salvar_contas(df_contas.reindex(columns=COLUNAS_CONTAS))
        _invalidar_cache_contas()
        return True


def resolver_ou_registrar_conta_ativa(
    corretora: str, identificador_login: str, tipo_conta_detectado: str,
    tipo_execucao: str, nome_exibicao_sugerido: str | None = None,
    forcar_tipo_conta: bool = True, desativar_irmas: bool = True,
) -> int:
    """Detecção automática de conta real/simulador (2026-08-14) — chamada
    a cada ciclo de conectividade por cada loader (MT5/cTrader/
    NinjaTrader), nunca editada manualmente pelo humano pras 3 corretoras
    conhecidas. Substitui o modelo anterior ("humano marca N contas como
    `ativa` manualmente") depois de confirmado com o Jesué que ele nunca
    opera real e demo na mesma corretora simultaneamente — o sistema deve
    perguntar pra própria conexão qual conta está em uso agora, não
    confiar num toggle que pode ficar desatualizado.

    `forcar_tipo_conta` distingue sinal FATO de sinal HEURÍSTICA:
    - `True` (MT5 `trade_mode`, cTrader `isLive`) — a corretora está
      dizendo a verdade, sempre sincroniza `tipo_conta` da linha
      existente com o que foi detectado agora.
    - `False` (NinjaTrader, convenção de nome "SimNNN") — só é um
      palpite; se a linha já existe, NUNCA sobrescreve `tipo_conta` (uma
      correção manual futura do Jesué via UI fica permanente até ele
      mudar de novo). Só define `tipo_conta` na criação da linha.

    `desativar_irmas=True` (default, MT5/cTrader) desativa (`ativa=False`)
    qualquer OUTRA conta da MESMA corretora — é isso que torna estrutural
    a regra "no máximo 1 conta ativa por corretora" pras corretoras de
    conexão única (confirmado com o Jesué: nunca opera real+demo
    simultâneo no MT5/cTrader).

    BUG REAL corrigido 2026-08-20: NinjaTrader é DIFERENTE — a ATI
    consulta N contas simultâneas na MESMA conexão (Sim101 de treino +
    conta de mesa proprietária, por exemplo), por isso `_sincronizar_
    ninjatrader_background` (dashboard.py) já itera `contas_ativas_por_
    corretora("NinjaTrader")` em loop. Chamar esta função com o default
    `desativar_irmas=True` pra CADA conta NinjaTrader do loop fazia cada
    chamada desativar a outra — resultado observado ao vivo: cadastrar a
    2ª conta NinjaTrader (Tradeify) desativou silenciosamente a Sim101
    já existente no ciclo seguinte, e como `contas_ativas_por_corretora`
    só itera contas `ativa=True`, a desativada nunca mais entrava no
    loop pra se reativar sozinha (ficaria travada offline pra sempre).
    O call site de NinjaTrader em `dashboard.py` agora passa
    `desativar_irmas=False`."""
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_contas()
        if df is None:
            df = _seed_contas()
        agora = datetime.now()
        mascara_mesma = (df["corretora"] == corretora) & (df["identificador_login"] == identificador_login)
        if desativar_irmas:
            mascara_irmas = (df["corretora"] == corretora) & ~mascara_mesma
            df.loc[mascara_irmas, "ativa"] = False
        if mascara_mesma.any():
            idx = df.index[mascara_mesma][0]
            df.at[idx, "ativa"] = True
            if forcar_tipo_conta:
                df.at[idx, "tipo_conta"] = tipo_conta_detectado
            df.at[idx, "atualizado_em"] = agora
            id_resolvido = int(df.at[idx, "id"])
        else:
            nome = nome_exibicao_sugerido or f"{corretora} {identificador_login}"
            nova = {
                "id": _proximo_id(df), "slug": _slugificar(nome), "nome_exibicao": nome,
                "corretora": corretora, "tipo_conta": tipo_conta_detectado,
                "tipo_execucao": tipo_execucao, "credenciais_ref": None,
                "identificador_login": identificador_login, "ativa": True,
                "status_conexao_slug": _slugificar(nome),
                "criado_em": agora, "atualizado_em": agora,
            }
            df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
            id_resolvido = int(nova["id"])
        persistencia.salvar_contas(df.reindex(columns=COLUNAS_CONTAS))
        _invalidar_cache_contas()
        return id_resolvido


def ativar_conta(id_conta: int) -> bool:
    """Toggle "ativar" na tela de Contas & Carteiras (2026-08-18, virou
    switch de verdade em 2026-08-20) — ação EXPLÍCITA do usuário,
    distinta de `resolver_ou_registrar_conta_ativa` (detecção automática
    por fato/heurística da própria conexão). Desativa qualquer OUTRA
    conta da MESMA corretora — EXCETO NinjaTrader (mesmo motivo do
    `desativar_irmas=False` em `resolver_ou_registrar_conta_ativa`: a ATI
    suporta N contas simultâneas na MESMA conexão, ex: Sim101 de treino +
    conta de mesa proprietária coexistindo — bug real corrigido
    2026-08-20 quando isso ainda desativava a irmã incondicionalmente).
    Não mexe em nenhuma conexão/processo por si só — quem reage à mudança
    é o supervisor do worker (cTrader) ou o próximo ciclo de sync
    (NinjaTrader), ao ver que a conta ativa não bate mais com a que
    resolveu no próprio startup/ciclo anterior."""
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_contas()
        if df is None or id_conta not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_conta][0]
        corretora = df.at[idx, "corretora"]
        if corretora != "NinjaTrader":
            mascara_irmas = (df["corretora"] == corretora) & (df["id"] != id_conta)
            df.loc[mascara_irmas, "ativa"] = False
        df.at[idx, "ativa"] = True
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_contas(df)
        _invalidar_cache_contas()
        return True


# -----------------------------------------------------------------------------
# CARTEIRAS
# -----------------------------------------------------------------------------

def _seed_carteiras(df_contas: pd.DataFrame) -> pd.DataFrame:
    """1 carteira padrão por conta semeada, agrupando os ativos que já
    estão hardcoded hoje em `config_backtest.py` — preserva o
    comportamento atual (nenhum filtro de carteira em uso ainda em
    lugar nenhum, então o conteúdo exato não importa pra byte-
    compatibilidade, só precisa existir pra a UI nova não nascer vazia)."""
    agora = datetime.now()
    slug_para_id = dict(zip(df_contas["slug"], df_contas["id"]))
    linhas = [
        {
            "id": 1, "slug": "win_wdo_real", "nome_exibicao": "WIN/WDO Real (BTG)",
            "conta_id": slug_para_id.get("mt5_btg_real"), "ativos": ["WIN", "WDO", "BIT"],
            "ativa": True, "criado_em": agora, "atualizado_em": agora,
        },
        {
            "id": 2, "slug": "forex_ic_markets", "nome_exibicao": "Forex IC Markets",
            "conta_id": slug_para_id.get("ctrader_real_6112712"), "ativos": ["XAUUSD", "EURUSD"],
            "ativa": True, "criado_em": agora, "atualizado_em": agora,
        },
        {
            "id": 3, "slug": "mnq_treino_apex", "nome_exibicao": "MNQ — Treino Apex",
            "conta_id": slug_para_id.get("ninjatrader_sim101"), "ativos": list(cfg.ATIVOS_NINJATRADER),
            "ativa": True, "criado_em": agora, "atualizado_em": agora,
        },
    ]
    return pd.DataFrame(linhas, columns=COLUNAS_CARTEIRAS)


def _invalidar_cache_carteiras():
    global _cache_carteiras
    _cache_carteiras = None


def _carregar_carteiras_com_cache() -> pd.DataFrame:
    global _cache_carteiras
    agora = time.monotonic()
    if _cache_carteiras is not None and (agora - _cache_carteiras[0]) < _CACHE_TTL_S:
        return _cache_carteiras[1]
    df = persistencia.carregar_carteiras()
    if df is None:
        df = _seed_carteiras(listar_contas())
        persistencia.salvar_carteiras(df)
    df = df.reindex(columns=COLUNAS_CARTEIRAS)
    _cache_carteiras = (agora, df)
    return df


def listar_carteiras(somente_ativas: bool = True, conta_id: int | None = None) -> pd.DataFrame:
    df = _carregar_carteiras_com_cache()
    if somente_ativas:
        df = df[df["ativa"].astype(bool)]
    if conta_id is not None:
        df = df[df["conta_id"] == conta_id]
    return df.sort_values("nome_exibicao").reset_index(drop=True)


def criar_carteira(nome_exibicao: str, conta_id: int, ativos: list[str] | None = None,
                    risco_retorno_minimo: float | None = None, moeda: str | None = None,
                    saldo_inicial: float | None = None, meta_lucro: float | None = None) -> int | None:
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return None
        df = persistencia.carregar_carteiras()
        if df is None:
            df = pd.DataFrame(columns=COLUNAS_CARTEIRAS)
        agora = datetime.now()
        nova = {
            "id": _proximo_id(df), "slug": _slugificar(nome_exibicao),
            "nome_exibicao": nome_exibicao.strip(), "conta_id": conta_id,
            "ativos": list(ativos or []), "ativa": True,
            "risco_retorno_minimo": risco_retorno_minimo,
            "moeda": moeda, "saldo_inicial": saldo_inicial, "meta_lucro": meta_lucro,
            "criado_em": agora, "atualizado_em": agora,
        }
        df = pd.concat([df, pd.DataFrame([nova])], ignore_index=True)
        persistencia.salvar_carteiras(df.reindex(columns=COLUNAS_CARTEIRAS))
        _invalidar_cache_carteiras()
        return nova["id"]


def editar_carteira(id_carteira: int, **campos) -> bool:
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_carteiras()
        if df is None or id_carteira not in set(df["id"]):
            return False
        idx = df.index[df["id"] == id_carteira][0]
        for chave, valor in campos.items():
            if chave in COLUNAS_CARTEIRAS:
                df.at[idx, chave] = valor
        df.at[idx, "atualizado_em"] = datetime.now()
        persistencia.salvar_carteiras(df)
        _invalidar_cache_carteiras()
        return True


def desativar_carteira(id_carteira: int) -> bool:
    return editar_carteira(id_carteira, ativa=False)


def excluir_carteira(id_carteira: int) -> bool:
    """Hard delete — sem checagem de integridade (nada mais referencia
    uma Carteira hoje, diferente de Conta), mesmo padrão genérico já
    usado pros 6 cadastros antigos de `diario_trade.py`."""
    with persistencia.lock_contas() as adquirida:
        if not adquirida:
            return False
        df = persistencia.carregar_carteiras()
        if df is None or id_carteira not in set(df["id"]):
            return False
        df = df[df["id"] != id_carteira]
        persistencia.salvar_carteiras(df.reindex(columns=COLUNAS_CARTEIRAS))
        _invalidar_cache_carteiras()
        return True


# -----------------------------------------------------------------------------
# FUNÇÕES DERIVADAS — substituem `cfg.ATIVOS_*`/`cfg.VALOR_PONTO`/etc em
# todo call site existente (Fases 2+ deste plano, ainda não aplicadas).
# -----------------------------------------------------------------------------

def ativos_diario() -> list[str]:
    """Substitui `cfg.ATIVOS_DIARIO` — todo ativo não-inativo, qualquer
    corretora (o `nome_broker`, string exata que os loaders comparam)."""
    df = listar_ativos(somente_ativos=False, status=None)
    df = df[df["status"] != STATUS_ATIVO_INATIVO]
    return df["nome_broker"].tolist()


def ativos_quant_lab() -> list[str]:
    """Substitui `cfg.ATIVOS_QUANT_LAB` — só ativos com pipeline de
    candle/feature."""
    df = listar_ativos()
    return df[df["tem_pipeline_quant_lab"].astype(bool)]["nome_broker"].tolist()


def ativos_com_tick_persistencia() -> list[str]:
    """Substitui `cfg.ATIVOS_COM_TICK_PERSISTENCIA + cfg.ATIVOS_CTRADER`
    (dashboard.py) — ativos com captura de tick ao vivo/backfill
    histórico (hoje WIN/WDO via MT5, XAUUSD/EURUSD via cTrader Open
    API)."""
    df = listar_ativos()
    return df[df["tem_tick_persistencia"].astype(bool)]["nome_broker"].tolist()


def ativos_motor() -> list[str]:
    """Substitui o `cfg.ATIVOS` bruto — conjunto MENOR que
    `ativos_quant_lab()` (hoje só WIN/WDO): ativos que passam pelo motor
    de candle/feature COMPLETO (CSV+MT5, `features.calcular_todos_features`),
    não só os selecionáveis na tela do Quant Lab (XAUUSD/EURUSD aparecem
    lá mas não têm esse pipeline — ver `tem_pipeline_motor` vs
    `tem_pipeline_quant_lab` no schema)."""
    df = listar_ativos()
    return df[df["tem_pipeline_motor"].astype(bool)]["nome_broker"].tolist()


def ativos_por_corretora(corretora: str) -> list[str]:
    """Substitui `cfg.ATIVOS_CTRADER`/`cfg.ATIVOS_NINJATRADER`."""
    df = listar_ativos(corretora=corretora)
    return df["nome_broker"].tolist()


def opcoes_carteira(conta_id: int | None = None) -> list[dict]:
    """Filtro por Carteira (2026-08-18) — formato `{'label','value'}` do
    Dash pronto pra popular um `dmc.Select`. `value` é o `carteira_id`
    como STRING — Mantine exige (`Option value must be a string`, erro
    real visto no console ao testar com `int` cru); todo consumidor já
    faz `int(carteira_id)` antes de comparar contra `df['id']`, então a
    conversão de volta é transparente. `listar_carteiras()` já devolve a
    coluna `ativos` por linha — nenhuma função nova necessária pra ler os
    ativos de uma carteira selecionada, só ler `linha['ativos']` direto
    onde for preciso."""
    df = listar_carteiras(conta_id=conta_id)
    return [
        {"label": linha["nome_exibicao"], "value": str(int(linha["id"]))}
        for _, linha in df.iterrows()
    ]


def valor_ponto(ativo_nome_broker: str) -> float | None:
    df = listar_ativos(somente_ativos=False, status=None)
    linha = df[df["nome_broker"] == ativo_nome_broker]
    if linha.empty:
        return None
    valor = linha.iloc[0]["valor_ponto"]
    return float(valor) if pd.notna(valor) else None


def moeda_ativo(ativo_nome_broker: str) -> str:
    df = listar_ativos(somente_ativos=False, status=None)
    linha = df[df["nome_broker"] == ativo_nome_broker]
    if linha.empty or pd.isna(linha.iloc[0]["moeda"]):
        return "BRL"
    return str(linha.iloc[0]["moeda"])


def unidade_pontuacao(ativo_nome_broker: str) -> str:
    df = listar_ativos(somente_ativos=False, status=None)
    linha = df[df["nome_broker"] == ativo_nome_broker]
    if linha.empty or pd.isna(linha.iloc[0]["unidade_pontuacao"]):
        return "pts"
    return str(linha.iloc[0]["unidade_pontuacao"])


def tamanho_pip(ativo_nome_broker: str) -> float | None:
    df = listar_ativos(somente_ativos=False, status=None)
    linha = df[df["nome_broker"] == ativo_nome_broker]
    if linha.empty:
        return None
    valor = linha.iloc[0]["tamanho_pip"]
    return float(valor) if pd.notna(valor) else None


def contas_ativas_por_corretora(corretora: str) -> pd.DataFrame:
    """Drives os loops de sync multi-conta (Fase 5 do plano) — hoje
    devolve sempre 0 ou 1 linha (MT5 fica de fora de propósito, é
    single-account por decisão confirmada com o Jesué — nunca itera
    N contas MT5)."""
    return listar_contas(somente_ativas=True, corretora=corretora)


def ativos_da_conta(id_conta: int) -> list[str]:
    """Watchlist de uma Conta específica — união (sem duplicar) dos
    `ativos` de toda Carteira ATIVA que aponta pra essa Conta. Usado
    pelos loops de sync por-conta (ex: NinjaTrader, que não tem uma
    chamada "lista todas as posições" e precisa saber de antemão quais
    instrumentos consultar — ver `ninjatrader_loader.posicao_aberta`) —
    substitui a watchlist global única `cfg.ATIVOS_NINJATRADER` por uma
    watchlist POR CONTA, condição pra sync multi-conta fazer sentido."""
    carteiras = listar_carteiras(somente_ativas=True, conta_id=id_conta)
    if carteiras.empty:
        return []
    vistos = []
    for lista in carteiras["ativos"]:
        if not hasattr(lista, "__iter__"):
            continue
        for a in lista:
            if a not in vistos:
                vistos.append(a)
    return vistos


def corretora_da_conta_legado(conta_str: str | None) -> str | None:
    """Resolve a CORRETORA (não o `id` da Conta, ver `resolver_conta_
    legado` logo abaixo) a partir de um valor da coluna `conta` de
    `posicoes_abertas`/`diario_trades`. Cobre os DOIS formatos que essa
    coluna já teve: o literal antigo ("MT5"/"cTrader"/"NinjaTrader" —
    1 conexão só por corretora, valor = nome dela) e o valor POR-CONTA
    usado desde que o NinjaTrader passou a suportar múltiplas contas
    simultâneas (`identificador_login`, ex: "Sim101"/
    "TDFYSL50471339264" — ver Fase 5 do plano de Gerenciamento de
    Contas). Tenta `identificador_login` primeiro, cai pro literal de
    corretora se não achar.

    BUG REAL corrigido 2026-08-21: `finalizar_posicao` comparava
    `conta_linha in (..., "NinjaTrader")` direto — bate pro literal
    antigo, mas NUNCA bate pra nenhuma conta NinjaTrader real desde a
    Fase 5 (o valor gravado ali é o login da conta, não o nome da
    corretora). Resultado: `saldo_operacao_usd` nunca foi preenchido
    pra NENHUM trade NinjaTrader finalizado desde 2026-08-14 — silencioso
    (Modo Simulador exclui esses trades das somas por padrão, então
    ninguém notou até um trade real de mesa proprietária pedir o valor
    em dólar de verdade)."""
    if conta_str is None or (isinstance(conta_str, float) and pd.isna(conta_str)):
        return "MT5"
    df = listar_contas(somente_ativas=False)
    por_login = df[df["identificador_login"] == conta_str]
    if not por_login.empty:
        return por_login.iloc[0]["corretora"]
    if (df["corretora"] == conta_str).any():
        return conta_str
    return None


def id_conta_por_login(conta_str: str | None) -> int | None:
    """Resolve o `id` EXATO da Conta a partir do valor da coluna `conta`
    de `posicoes_abertas` (login por-conta, ex: "Sim101"/
    "TDFYSL50471339264"). Diferente de `resolver_conta_legado` (que só
    entende o literal antigo de corretora e fica ambíguo com 2+ contas
    reais da mesma corretora), este resolve pelo `identificador_login`
    direto — funciona MESMO com múltiplas contas simultâneas da mesma
    corretora (o caso real do NinjaTrader: Sim101 + Tradeify), que é
    exatamente o cenário em que `resolver_conta_legado` desiste.

    BUG REAL corrigido 2026-08-23: `Carteira.ativos` é só uma lista de
    NOMES de ativo — quando 2 Contas da mesma corretora operam o MESMO
    instrumento (Sim101 e Tradeify, ambas "MNQ 09-26"), filtrar por
    Carteira (que resolve pra "ativos in [...]") misturava trades das
    duas contas sem distinção nenhuma (o filtro "Tradeify" no calendário
    do Dashboard mostrava trades de treino do Sim101 de dias antes da
    conta Tradeify sequer existir). `finalizar_posicao` passa a gravar
    este `id` em `diario_trades.parquet` (`id_conta_origem`) sempre que
    resolvível, permitindo o filtro de Carteira excluir corretamente
    trades de OUTRA conta que só por acaso compartilha o mesmo ativo."""
    if conta_str is None or (isinstance(conta_str, float) and pd.isna(conta_str)):
        return None
    df = listar_contas(somente_ativas=False)
    por_login = df[df["identificador_login"] == conta_str]
    if len(por_login) == 1:
        return int(por_login.iloc[0]["id"])
    return resolver_conta_legado(conta_str)


def resolver_conta_legado(conta_str: str | None) -> int | None:
    """Resolve um valor LEGADO da coluna `conta` (string solta:
    "MT5"/"cTrader"/"NinjaTrader"/None/NaN, como gravado em
    `diario_trades.parquet`/`posicoes_abertas.parquet` antes deste
    catálogo existir) pro `id` da Conta real correspondente.

    `None`/NaN SEMPRE resolve pra `mt5_btg_real` (nunca `None`) — não é
    "ambíguo", é o comportamento universal que os 9 pontos de
    `.fillna("MT5")` já espalhados em `diario_trade.py` sempre tiveram;
    preservar esse default aqui evita que a migração mude o resultado de
    dado histórico sem coluna `conta` nenhuma.

    Pra "MT5"/"cTrader"/"NinjaTrader": resolve pra ID da única conta
    REAL ativa daquela corretora — inequívoco enquanto existir só 1 conta
    real ativa por corretora (estado logo após o seed). Vira `None`
    (ambíguo) só quando existirem 2+ contas reais ativas da MESMA
    corretora — nesse momento uma migração de verdade da coluna `conta`
    (de string solta pra id) passa a ser necessária, e este resolver
    para de tentar adivinhar."""
    df = listar_contas(somente_ativas=True)
    if conta_str is None or (isinstance(conta_str, float) and pd.isna(conta_str)):
        linha = df[df["slug"] == "mt5_btg_real"]
        return int(linha.iloc[0]["id"]) if not linha.empty else None
    candidatas = df[(df["corretora"] == conta_str) & (df["tipo_conta"] == TIPO_CONTA_REAL)]
    if len(candidatas) == 1:
        return int(candidatas.iloc[0]["id"])
    if len(candidatas) == 0:
        # Nenhuma conta REAL ativa dessa corretora — tenta qualquer conta
        # ativa dela (ex: só existe uma conta simuladora ativa hoje, caso
        # do NinjaTrader antes da Apex aprovar).
        candidatas = df[df["corretora"] == conta_str]
        if len(candidatas) == 1:
            return int(candidatas.iloc[0]["id"])
    return None  # ambíguo (2+ contas da mesma corretora) — precisa migração real


def _campo_da_conta(id_conta: int | None, campo: str):
    """Helper interno — lê um campo escalar de uma linha de Conta pelo
    `id`, ou `None` se `id_conta` for `None`/não existir (nunca lança)."""
    if id_conta is None:
        return None
    df = listar_contas(somente_ativas=False)
    linha = df[df["id"] == id_conta]
    if linha.empty:
        return None
    return linha.iloc[0][campo]


def tipo_conta_da_conta(id_conta: int | None) -> str | None:
    """`real`/`simulador` da Conta com esse `id`, ou `None` se não
    resolvida — usado por `diario_trade.finalizar_posicao` no lugar do
    hardcode antigo `if conta_linha == "NinjaTrader": is_simulated=True`."""
    return _campo_da_conta(id_conta, "tipo_conta")


def tipo_execucao_da_conta(id_conta: int | None) -> str | None:
    """`hedging`/`netting` da Conta com esse `id`, ou `None` — usado por
    `diario_trade._parear_hedge_deals`/`detectar_pares_hedge`/
    `detectar_scale_in` no lugar do hardcode antigo `conta=="MT5"`."""
    return _campo_da_conta(id_conta, "tipo_execucao")


def tipo_conta_por_ativo(ativo_nome_broker: str) -> str | None:
    """Resolve `real`/`simulador` olhando quais Carteiras ATIVAS contêm
    este ativo -> qual(is) Conta(s) elas apontam -> se todas concordam no
    mesmo `tipo_conta`, devolve ele. Devolve `None` se nenhuma carteira
    contém o ativo, ou se carteiras conflitantes apontam pra contas de
    tipos diferentes (ambíguo — quem chama decide o fallback; usado por
    `diario_trade.novo_trade` pra um trade lançado manualmente, sem
    `conta` explícita, só o `ativo`)."""
    carteiras = listar_carteiras(somente_ativas=True)
    if carteiras.empty:
        return None
    carteiras_do_ativo = carteiras[carteiras["ativos"].apply(
        lambda lista: hasattr(lista, "__iter__") and ativo_nome_broker in lista
    )]
    if carteiras_do_ativo.empty:
        return None
    tipos = {tipo_conta_da_conta(int(cid)) for cid in carteiras_do_ativo["conta_id"] if pd.notna(cid)}
    tipos.discard(None)
    if len(tipos) == 1:
        return tipos.pop()
    return None
