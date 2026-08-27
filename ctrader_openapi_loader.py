# =============================================================================
# ctrader_openapi_loader.py — Histórico via cTrader Open API (Camada 1)
# =============================================================================
# Responsabilidade: candle histórico M5 (ProtoOAGetTrendbarsReq) pra
# ATIVOS_CTRADER (XAUUSD, EURUSD) — a sessão FIX (`ctrader_loader.py`) não
# tem chamada de histórico, só cotação/execução ao vivo, por isso essa é
# uma integração separada, com protocolo (protobuf sobre Twisted) e
# autenticação (OAuth2) diferentes da FIX.
#
# ATENÇÃO Twisted: o reactor global só roda uma vez por processo — depois
# de `reactor.stop()` uma nova chamada a `reactor.run()` no MESMO processo
# levanta `ReactorNotRestartable`. Por isso `buscar_historico()` abaixo
# processa TODOS os pares (ativo, symbol_name) pedidos numa única sessão/
# `reactor.run()`, nunca uma por ativo. Isso é seguro pro uso via
# `run_backtest.py` (processo novo a cada invocação); NÃO reusar essa
# função dentro do processo de dashboard.py de vida longa sem revisar esse
# ponto primeiro (precisaria rodar em processo/thread separada com seu
# próprio reactor, ex: via `crochet` ou subprocess).

import datetime as dt
import json
import os

import pandas as pd
from twisted.internet import reactor, task

from ctrader_open_api import Client, TcpProtocol, EndPoints, Auth, Protobuf
from ctrader_open_api.messages.OpenApiMessages_pb2 import (
    ProtoOAApplicationAuthReq,
    ProtoOAAccountAuthReq,
    ProtoOAGetAccountListByAccessTokenReq,
    ProtoOASymbolsListReq,
    ProtoOAGetTrendbarsReq,
    ProtoOAReconcileReq,
    ProtoOADealListReq,
    ProtoOAExecutionEvent,
    ProtoOASubscribeSpotsReq,
    ProtoOASpotEvent,
    ProtoOATraderReq,
    ProtoOAGetTickDataReq,
)
from ctrader_open_api.messages.OpenApiModelMessages_pb2 import (
    ProtoOATrendbarPeriod,
    ProtoOATradeSide,
    ProtoOAPositionStatus,
    ProtoOAQuoteType,
)

import config_backtest as cfg
import contas_ativos
import credenciais_ctrader as cred

# cTrader Open API representa volume em "centésimos de unidade" (1000 no
# protocolo = 10.00 lotes/unidades) — confirmado na doc oficial
# (help.ctrader.com/open-api/model-messages). Preços (executionPrice,
# ProtoOAPosition.price) já vêm como double decimal, sem escala — só o
# volume precisa dessa conversão. Distinto do encoding de ponto fixo do
# Trendbar histórico (÷100_000, ver `_montar_dataframe` acima), que é
# específico daquela mensagem.
_ESCALA_VOLUME = 100.0

# Preço de ProtoOASpotEvent.bid/ask (Fase 4, 2026-08-11) — mesmo encoding
# de ponto fixo do Trendbar histórico (`_montar_dataframe`, ÷100_000),
# confirmado empiricamente contra a conta real 6112712 (bid batendo com o
# preço real de XAUUSD/EURUSD só com essa escala).
_ESCALA_PRECO = 100_000

def _extrair(msg):
    """`client.send()` resolve com o envelope genérico `ProtoMessage`
    (`payloadType`/`payload` crus) — NUNCA o tipo específico já decodificado.
    Acessar um campo tipado (`.symbol`, `.trendbar`, `.position`, `.deal`,
    `.ctidTraderAccount`, ...) sem passar por `Protobuf.extract()` primeiro
    dá `AttributeError` — e como isso acontece DENTRO de um callback de
    Deferred, o erro não propaga, não reconecta, não loga nada: a conexão
    fica presa pra sempre, sem timeout, sem exceção visível (bug real
    2026-08-11, achado só depois de `--setup-ctrader` "rodar" por mais de
    2h sem produzir nada — instrumentação com log cru de mensagem
    confirmou que a resposta chegava certinha em ~1-4s, só nunca virava o
    tipo certo). Usar SEMPRE em qualquer `addCallbacks(sucesso, ...)` cujo
    `sucesso` acesse um campo tipado da resposta."""
    return Protobuf.extract(msg)


def _como_epoch_ms_utc(momento: dt.datetime) -> int:
    """`datetime.timestamp()` interpreta um `datetime` NAIVE (sem tzinfo)
    como horário LOCAL do sistema, não UTC — bug real 2026-08-11: todo
    ponto deste módulo que monta `fromTimestamp`/`toTimestamp` recebia
    `datetime.utcnow()` (naive, mas com VALOR de relógio já em UTC) e
    chamava `.timestamp()` direto nele, desalinhando a janela consultada
    em exatamente o fuso do sistema (3h no Brasil) — silenciosamente,
    sem erro (achado ao investigar por que `buscar_deals_periodo` com
    janela de 2-3h vinha vazio mesmo com deals reais no período: a janela
    pedida ao servidor não era a janela real). Se `momento` já tem tzinfo,
    usa como está; se for naive, assume que o VALOR já representa UTC
    (mesma convenção que `datetime.utcnow()` sempre teve neste módulo) e
    marca explicitamente como tal antes de converter."""
    if momento.tzinfo is None:
        momento = momento.replace(tzinfo=dt.timezone.utc)
    return int(momento.timestamp() * 1000)


PERIODO_M5 = ProtoOATrendbarPeriod.M5

# Limite documentado da Open API pra período M1-M5: 302400000 ms (5 semanas)
# entre fromTimestamp/toTimestamp — requisições maiores precisam ser
# fatiadas em múltiplas chamadas.
JANELA_MAX_M5 = dt.timedelta(milliseconds=302_400_000)


def resolver_credenciais_ativas() -> dict | None:
    """Troca de conta Real/Demo via UI (2026-08-18) — resolve as
    credenciais Open API da conta cTrader ATUALMENTE ativa em
    `contas_ativos` (não mais sempre a mesma conta fixa). `None` se não
    houver conta cTrader ativa, ou se o `ctid_trader_account_id` dela
    ainda não tiver entrada em `cred.CTRADER_OPENAPI_CONTAS` (ex: Demo
    cadastrada na UI mas sem credenciais Sandbox geradas ainda — nesse
    caso o chamador deve manter o que já estava resolvido, nunca travar).

    Chamado 1x no startup de `dashboard.py` e de `ctrader_sync_worker.py`
    — NUNCA dentro do reactor Twisted (é I/O de Parquet via
    `contas_ativos`, mesma disciplina de zero I/O bloqueante dentro de
    callback do reactor já documentada nos `_ao_receber_*`)."""
    df = contas_ativos.listar_contas(corretora="cTrader", somente_ativas=True)
    if df.empty:
        return None
    ctid_bruto = df.iloc[0].get("ctid_trader_account_id")
    if ctid_bruto is None or pd.isna(ctid_bruto):
        return None
    return cred.CTRADER_OPENAPI_CONTAS.get(int(ctid_bruto))


def _caminho_cotacao_live():
    return cfg.PASTA_BASE_PROCESSADA / "ctrader_cotacao_live.json"


def salvar_cotacao_live(precos: dict[str, dict]) -> None:
    """Relay de cotação ao vivo ENTRE PROCESSOS (Troca de conta via UI,
    2026-08-18) — necessário desde que a conexão persistente (Fase 19)
    passou a viver em `ctrader_sync_worker.py`, um processo separado de
    `dashboard.py` (que é quem precisa mostrar o preço no Quant Lab).
    JSON pequeno, mesmo espírito de `config_operacional.py` (dado
    escalar/pequeno, não tabular — não é `persistencia.py`). SEM lock de
    propósito: escritor ÚNICO (o worker, chamado no máximo ~1x/s — ver
    docstring de onde isto é chamado, nunca por tick individual de
    cotação), e `os.replace()` já é atômico no mesmo volume — um leitor
    concorrente vê a versão antiga OU a nova inteira, nunca truncada."""
    caminho = _caminho_cotacao_live()
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho_tmp = caminho.with_name(f"{caminho.stem}.tmp{os.getpid()}{caminho.suffix}")
    serializavel = {
        ativo: {**dados, "atualizado_em": dados["atualizado_em"].isoformat()}
        for ativo, dados in precos.items()
    }
    with open(caminho_tmp, "w", encoding="utf-8") as f:
        json.dump(serializavel, f)
    os.replace(caminho_tmp, caminho)


def carregar_cotacao_live() -> dict[str, dict]:
    """Lado leitor do relay acima — chamado por `dashboard.py` (poll
    periódico, ver `atualizar_cotacao_ctrader_relay`). `{}` se o arquivo
    ainda não existir (worker nunca rodou) ou estiver sendo escrito
    exatamente agora (leitura tolerante, próximo poll pega a versão
    completa)."""
    caminho = _caminho_cotacao_live()
    if not caminho.exists():
        return {}
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _montar_auth() -> Auth:
    cfg = cred.CTRADER_OPENAPI
    return Auth(cfg["client_id"], cfg["client_secret"], cfg["redirect_uri"])


def gerar_url_autorizacao(scope: str = "trading") -> str:
    """URL que Jesué precisa abrir no navegador DELE (login/consentimento
    manual — nunca automatizável por aqui) pra conceder acesso ao app."""
    return _montar_auth().getAuthUri(scope=scope)


def trocar_code_por_token(code: str) -> dict:
    """Troca o `code` (colado por Jesué depois do consentimento) pelos
    tokens. Não persiste sozinho — ver `ctrader_openapi_autorizar.py`."""
    return _montar_auth().getToken(code)


def renovar_token(refresh_token: str) -> dict:
    return _montar_auth().refreshToken(refresh_token)


def _host() -> str:
    return (EndPoints.PROTOBUF_LIVE_HOST if cred.CTRADER_OPENAPI["ambiente"] == "live"
            else EndPoints.PROTOBUF_DEMO_HOST)


class _SessaoHistorico:
    """Uma sessão = uma conexão Open API = um `reactor.run()`. Processa uma
    lista de (ativo, symbol_name) em sequência, sempre M5, sempre o mesmo
    período `desde`/`ate` pra todos."""

    def __init__(self, pares: list[tuple[str, str]], desde: dt.datetime, ate: dt.datetime):
        self.pares = list(pares)
        self.desde = desde
        self.ate = ate
        self.resultado: dict[str, pd.DataFrame] = {}
        self.erro: str | None = None
        self.client = None
        self._symbol_ids: dict[str, int] = {}
        self._fila: list[tuple[str, str]] = []
        self._ativo_atual: str | None = None
        self._candles_atual: list = []
        self._janelas: list[tuple[dt.datetime, dt.datetime]] = []

    def executar(self) -> dict[str, pd.DataFrame]:
        cfg = cred.CTRADER_OPENAPI
        if not cfg.get("access_token") or not cfg.get("ctid_trader_account_id"):
            raise RuntimeError(
                "credenciais_ctrader.py: CTRADER_OPENAPI ainda sem access_token/"
                "ctid_trader_account_id — rode ctrader_openapi_autorizar.py primeiro."
            )
        self.client = Client(_host(), EndPoints.PROTOBUF_PORT, TcpProtocol)
        self.client.setConnectedCallback(self._ao_conectar)
        self.client.startService()
        reactor.run()
        if self.erro:
            raise RuntimeError(f"ctrader_openapi_loader: {self.erro}")
        return self.resultado

    # -- cadeia de callbacks (Twisted Deferred) --------------------------

    def _ao_conectar(self, client):
        req = ProtoOAApplicationAuthReq()
        req.clientId = cred.CTRADER_OPENAPI["client_id"]
        req.clientSecret = cred.CTRADER_OPENAPI["client_secret"]
        client.send(req).addCallbacks(self._apos_app_auth, self._falhou)

    def _apos_app_auth(self, msg):
        req = ProtoOAAccountAuthReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.accessToken = cred.CTRADER_OPENAPI["access_token"]
        self.client.send(req).addCallbacks(self._apos_account_auth, self._falhou)

    def _apos_account_auth(self, msg):
        req = ProtoOASymbolsListReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        self.client.send(req).addCallbacks(self._apos_symbols, self._falhou)

    def _apos_symbols(self, msg):
        msg = _extrair(msg)
        nomes_procurados = {nome for _, nome in self.pares}
        for s in msg.symbol:
            if s.symbolName in nomes_procurados:
                self._symbol_ids[s.symbolName] = s.symbolId
        faltando = nomes_procurados - set(self._symbol_ids)
        if faltando:
            self.erro = f"Simbolo(s) nao encontrado(s) na conta cTrader: {faltando}"
            self._finalizar()
            return
        self._fila = list(self.pares)
        self._proximo_par()

    def _proximo_par(self):
        if not self._fila:
            self._finalizar()
            return
        self._ativo_atual, symbol_name = self._fila.pop(0)
        self._candles_atual = []
        self._janelas = self._gerar_janelas(self.desde, self.ate)
        self._proxima_janela(symbol_name)

    @staticmethod
    def _gerar_janelas(desde, ate):
        janelas = []
        cursor = desde
        while cursor < ate:
            fim = min(cursor + JANELA_MAX_M5, ate)
            janelas.append((cursor, fim))
            cursor = fim
        return janelas

    def _proxima_janela(self, symbol_name):
        if not self._janelas:
            self.resultado[self._ativo_atual] = self._montar_dataframe(self._candles_atual)
            self._proximo_par()
            return
        ini, fim = self._janelas.pop(0)
        req = ProtoOAGetTrendbarsReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.period = PERIODO_M5
        req.fromTimestamp = _como_epoch_ms_utc(ini)
        req.toTimestamp = _como_epoch_ms_utc(fim)
        req.symbolId = self._symbol_ids[symbol_name]
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(lambda msg: self._apos_trendbars(msg, symbol_name), self._falhou))

    def _apos_trendbars(self, msg, symbol_name):
        msg = _extrair(msg)
        self._candles_atual.extend(msg.trendbar)
        self._proxima_janela(symbol_name)

    @staticmethod
    def _montar_dataframe(trendbars) -> pd.DataFrame:
        linhas = []
        for tb in trendbars:
            low = tb.low / 100_000
            linhas.append({
                "datetime": pd.Timestamp(tb.utcTimestampInMinutes * 60, unit="s", tz="UTC").tz_localize(None),
                "open": low + tb.deltaOpen / 100_000,
                "high": low + tb.deltaHigh / 100_000,
                "low": low,
                "close": low + tb.deltaClose / 100_000,
                "fonte": "ctrader_openapi",
            })
        if not linhas:
            return pd.DataFrame(columns=["datetime", "open", "high", "low", "close", "fonte"])
        return (pd.DataFrame(linhas)
                .drop_duplicates(subset="datetime")
                .sort_values("datetime")
                .reset_index(drop=True))

    def _falhou(self, failure):
        self.erro = str(failure)
        self._finalizar()

    def _finalizar(self):
        if reactor.running:
            reactor.stop()


def buscar_historico(pares: list[tuple[str, str]], desde: dt.datetime, ate: dt.datetime) -> dict[str, pd.DataFrame]:
    """
    `pares`: lista de (ativo, symbol_name) — normalmente iguais
    (`[("XAUUSD","XAUUSD"), ("EURUSD","EURUSD")]`), separados só porque o
    nome do símbolo na cTrader pode um dia divergir do nome interno do SQ.
    Candle M5, mesmo formato usado por `merge_fontes.py`
    (`datetime, open, high, low, close, fonte`).
    """
    return _SessaoHistorico(pares, desde, ate).executar()


# =============================================================================
# Fase 3 (2026-08-11) — snapshot de posições/deals via Open API (Camada 2)
# =============================================================================
# `buscar_posicoes_abertas`/`buscar_deals_periodo` são os equivalentes Open
# API de `mt5_loader.buscar_posicoes_abertas`/`buscar_execucoes_periodo` —
# usados pelo sync ao vivo (`diario_trade.sincronizar_posicoes_ctrader`,
# Estágio C) tanto no snapshot inicial quanto pra tapar o buraco se
# `dashboard.py` reiniciar enquanto uma posição estava aberta. Mesmo padrão
# de sessão "uma conexão = um `reactor.run()`" de `_SessaoHistorico` acima —
# nunca reusar essas classes dentro de uma conexão de longa duração
# (`escutar_execucoes`, mais abaixo).

COLUNAS_POSICOES_ABERTAS_CTRADER = [
    "ticket", "ativo", "contrato", "tipo_operacao", "volume",
    "preco_entrada", "datetime_entrada", "preco_atual", "profit", "sl", "tp",
]
COLUNAS_DEALS_CTRADER = [
    "position_id", "deal_id", "ativo", "tipo_operacao", "volume",
    "preco", "datetime_execucao",
    # Só preenchidos quando o deal FECHA/reduz posição (closePositionDetail
    # do protobuf) — None num deal de abertura. `pnl_liquido_usd` já soma
    # swap e desconta comissão, mesma convenção "USD líquidos" que
    # `ctrader_importar_extrato.py` documenta pro extrato importado.
    "eh_fechamento", "preco_entrada_fechamento", "volume_fechado",
    "pnl_bruto_usd", "swap_usd", "comissao_usd", "pnl_liquido_usd",
]


def _deal_para_linha(d, ativo: str) -> dict:
    """Extrai uma linha de `COLUNAS_DEALS_CTRADER` de um `ProtoOADeal` cru
    — reaproveitado tanto por `_SessaoDeals` (backfill/gap-fill via
    `ProtoOADealListReq`) quanto pelo Estágio D (`dashboard.py`, deal
    único vindo de `ProtoOAExecutionEvent` ao vivo), pra nunca duplicar a
    lógica de escala (`moneyDigits`) entre os dois caminhos."""
    linha = {
        "position_id": int(d.positionId),
        "deal_id": int(d.dealId),
        "ativo": ativo,
        "tipo_operacao": "compra" if d.tradeSide == ProtoOATradeSide.BUY else "venda",
        "volume": d.volume / _ESCALA_VOLUME,
        "preco": d.executionPrice,
        "datetime_execucao": pd.Timestamp(d.executionTimestamp, unit="ms", tz="UTC").tz_localize(None),
        "eh_fechamento": False,
        "preco_entrada_fechamento": None, "volume_fechado": None,
        "pnl_bruto_usd": None, "swap_usd": None, "comissao_usd": None, "pnl_liquido_usd": None,
    }
    if d.HasField("closePositionDetail"):
        cpd = d.closePositionDetail
        escala = 10 ** cpd.moneyDigits
        bruto = cpd.grossProfit / escala
        swap = cpd.swap / escala
        comissao = cpd.commission / escala
        linha.update({
            "eh_fechamento": True,
            "preco_entrada_fechamento": cpd.entryPrice,
            "volume_fechado": cpd.closedVolume / _ESCALA_VOLUME,
            "pnl_bruto_usd": bruto, "swap_usd": swap, "comissao_usd": comissao,
            "pnl_liquido_usd": bruto + swap - comissao,
        })
    return linha


class _SessaoSimboloConhecido:
    """Base comum a `_SessaoPosicoesAbertas`/`_SessaoDeals` — conecta,
    autentica app+conta, resolve `symbolId -> ativo` (nome do ativo no SQ
    é sempre igual ao `symbolName` da cTrader), e então chama
    `_apos_symbols_prontos()` (implementado pela subclasse). Desde
    2026-08-15 (auto-cadastro de ativo), resolve TODO símbolo que a conta
    devolver, não só os já catalogados — uma posição num ativo novo
    precisa ser rastreada no ciclo atual, não só depois que o Jesué
    cadastrar manualmente (ver `contas_ativos.garantir_ativo_conhecido`,
    chamada do lado de fora do reactor, em `diario_trade.py`)."""

    def __init__(self):
        self.resultado: pd.DataFrame | None = None
        self.erro: str | None = None
        self.client = None
        self._ativo_por_symbol_id: dict[int, str] = {}

    def executar(self) -> pd.DataFrame:
        creds = cred.CTRADER_OPENAPI
        if not creds.get("access_token") or not creds.get("ctid_trader_account_id"):
            raise RuntimeError(
                "credenciais_ctrader.py: CTRADER_OPENAPI ainda sem access_token/"
                "ctid_trader_account_id — rode ctrader_openapi_autorizar.py primeiro."
            )
        self.client = Client(_host(), EndPoints.PROTOBUF_PORT, TcpProtocol)
        self.client.setConnectedCallback(self._ao_conectar)
        self.client.startService()
        reactor.run()
        if self.erro:
            raise RuntimeError(f"ctrader_openapi_loader: {self.erro}")
        return self.resultado

    def _ao_conectar(self, client):
        req = ProtoOAApplicationAuthReq()
        req.clientId = cred.CTRADER_OPENAPI["client_id"]
        req.clientSecret = cred.CTRADER_OPENAPI["client_secret"]
        client.send(req).addCallbacks(self._apos_app_auth, self._falhou)

    def _apos_app_auth(self, msg):
        req = ProtoOAAccountAuthReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.accessToken = cred.CTRADER_OPENAPI["access_token"]
        self.client.send(req).addCallbacks(self._apos_account_auth, self._falhou)

    def _apos_account_auth(self, msg):
        req = ProtoOASymbolsListReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        self.client.send(req).addCallbacks(self._apos_symbols, self._falhou)

    def _apos_symbols(self, msg):
        msg = _extrair(msg)
        # 2026-08-15: SEM filtro por catálogo (era `if s.symbolName in
        # contas_ativos.ativos_por_corretora("cTrader")` — descartava
        # símbolo desconhecido silenciosamente, então uma posição nova
        # nunca era detectada). Registrar o ativo no catálogo fica pra
        # fora do reactor (diario_trade.py chama garantir_ativo_conhecido
        # no callback Dash, nunca aqui — lock de arquivo bloquearia a
        # thread do reactor).
        self._ativo_por_symbol_id = {s.symbolId: s.symbolName for s in msg.symbol}
        self._apos_symbols_prontos()

    def _apos_symbols_prontos(self):
        raise NotImplementedError

    def _falhou(self, failure):
        self.erro = str(failure)
        self._finalizar()

    def _finalizar(self):
        if reactor.running:
            reactor.stop()


def _posicoes_para_dataframe(positions, ativo_por_symbol_id: dict[int, str]) -> pd.DataFrame:
    """Extrai `COLUNAS_POSICOES_ABERTAS_CTRADER` de um `repeated ProtoOAPosition`
    já decodificado (`ProtoOAReconcileRes.position`) — reaproveitado tanto
    por `_SessaoPosicoesAbertas` (snapshot avulso, `buscar_posicoes_
    abertas()`) quanto por `_ClientePersistente` (reconcile periódico
    dentro da conexão ao vivo, Estágio D), pra nunca duplicar essa lógica
    entre os dois caminhos."""
    linhas = []
    for p in positions:
        if p.positionStatus != ProtoOAPositionStatus.POSITION_STATUS_OPEN:
            continue
        ativo = ativo_por_symbol_id.get(p.tradeData.symbolId)
        if ativo is None:
            continue  # símbolo fora do escopo do SQ (outro instrumento na mesma conta)
        linhas.append({
            "ticket": int(p.positionId),
            "ativo": ativo,
            "contrato": ativo,
            "tipo_operacao": "long" if p.tradeData.tradeSide == ProtoOATradeSide.BUY else "short",
            "volume": p.tradeData.volume / _ESCALA_VOLUME,
            "preco_entrada": p.price,
            "datetime_entrada": pd.Timestamp(p.tradeData.openTimestamp, unit="ms", tz="UTC").tz_localize(None),
            # ReconcileRes não traz cotação "ao vivo" separada — o preço de
            # entrada (VWAP) é o melhor disponível aqui; o sync ao vivo
            # (Estágio C) atualiza isso com o próprio ExecutionEvent quando
            # chega, igual o MT5 faz com o tick.
            "preco_atual": p.price,
            "profit": None,
            "sl": p.stopLoss or None,
            "tp": p.takeProfit or None,
        })
    return pd.DataFrame(linhas, columns=COLUNAS_POSICOES_ABERTAS_CTRADER)


class _SessaoPosicoesAbertas(_SessaoSimboloConhecido):
    """`ProtoOAReconcileReq` — snapshot de posições abertas AGORA na conta,
    direto da corretora. Equivalente Open API de
    `mt5_loader.buscar_posicoes_abertas()`; usado pelo sync ao vivo pra
    saber o estado real ao iniciar/reconectar, sem depender de nenhum
    histórico de fill acumulado em memória (Fase 3, decisão do Jesué
    2026-08-11: Open API em vez de FIX, exatamente por causa disso)."""

    def _apos_symbols_prontos(self):
        req = ProtoOAReconcileReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(self._apos_reconcile, self._falhou))

    def _apos_reconcile(self, msg):
        msg = _extrair(msg)
        self.resultado = _posicoes_para_dataframe(msg.position, self._ativo_por_symbol_id)
        self._finalizar()


class _SessaoDeals(_SessaoSimboloConhecido):
    """`ProtoOADealListReq` — histórico de deals (fills) num período,
    paginado por `hasMore`. Equivalente Open API de
    `mt5_loader.buscar_execucoes_periodo()`; usado pelo sync ao vivo pra
    tapar o buraco de deals que fecharam INTEIRAMENTE (abriu e fechou)
    durante uma janela em que o processo estava fora do ar."""

    def __init__(self, desde: dt.datetime, ate: dt.datetime):
        super().__init__()
        self.desde = desde
        self.ate = ate
        self._deals: list = []

    def _apos_symbols_prontos(self):
        self._proxima_pagina(self.desde)

    def _proxima_pagina(self, desde_cursor: dt.datetime):
        req = ProtoOADealListReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.fromTimestamp = _como_epoch_ms_utc(desde_cursor)
        req.toTimestamp = _como_epoch_ms_utc(self.ate)
        req.maxRows = 1000
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(self._apos_deals, self._falhou))

    def _apos_deals(self, msg):
        msg = _extrair(msg)
        self._deals.extend(msg.deal)
        # `hasMore` pagina por CONTAGEM de linhas, não por tempo — reusar o
        # mesmo `fromTimestamp` faria loop infinito se a página cheia toda
        # cair no mesmo milissegundo (raríssimo, mas possível). Avança o
        # cursor pro timestamp do último deal recebido + 1ms.
        if msg.hasMore and msg.deal:
            proximo_cursor = pd.Timestamp(
                max(d.executionTimestamp for d in msg.deal), unit="ms", tz="UTC"
            ).tz_localize(None) + dt.timedelta(milliseconds=1)
            self._proxima_pagina(proximo_cursor)
            return
        self.resultado = self._montar_dataframe(self._deals)
        self._finalizar()

    def _montar_dataframe(self, deals) -> pd.DataFrame:
        linhas = []
        for d in deals:
            ativo = self._ativo_por_symbol_id.get(d.symbolId)
            if ativo is None:
                continue
            linhas.append(_deal_para_linha(d, ativo))
        if not linhas:
            return pd.DataFrame(columns=COLUNAS_DEALS_CTRADER)
        return (pd.DataFrame(linhas, columns=COLUNAS_DEALS_CTRADER)
                .sort_values("datetime_execucao")
                .reset_index(drop=True))


def buscar_posicoes_abertas() -> pd.DataFrame:
    """Snapshot de posições abertas AGORA na conta cTrader (`ProtoOAReconcileReq`).
    Colunas espelham `mt5_loader.buscar_posicoes_abertas()`:
    `ticket, ativo, contrato, tipo_operacao, volume, preco_entrada,
    datetime_entrada, preco_atual, profit, sl, tp`."""
    return _SessaoPosicoesAbertas().executar()


def buscar_deals_periodo(desde: dt.datetime, ate: dt.datetime) -> pd.DataFrame:
    """Deals (fills) executados no período `[desde, ate)`, paginado
    automaticamente (`ProtoOADealListReq`/`hasMore`). Colunas:
    `position_id, deal_id, ativo, tipo_operacao, volume, preco,
    datetime_execucao` — formato de entrada esperado por
    `diario_trade.sincronizar_posicoes_ctrader` (Estágio C) pra resolver
    fechamentos ocorridos enquanto o sync estava fora do ar."""
    return _SessaoDeals(desde, ate).executar()


# =============================================================================
# Tick histórico (Fase 2 do Replay, 2026-08-11) — `ProtoOAGetTickDataReq`.
# Capacidade nunca usada antes neste repo (a investigação inicial da Fase 2
# achou zero referência a request de tick histórico no código já escrito) —
# confirmada existir e funcionar inspecionando o protobuf vendorizado
# (`ctrader_open_api.messages.OpenApiMessages_pb2`) e VALIDADA contra uma
# conexão real (conta 6112712, 2026-08-12): preço decodificado bateu no
# range plausível de XAUUSD e ficou consistente com o candle M5 mais
# recente já persistido pro mesmo ativo.
# =============================================================================

def _decodificar_tick_data(tick_data_repeated) -> list[tuple[int, float]]:
    """Desenrola o DELTA ENCODING de `ProtoOAGetTickDataRes.tickData` —
    achado empírico, não documentado na doc oficial da Spotware: o 1º item
    da lista vem ABSOLUTO (`timestamp` epoch-ms-UTC, `tick` preço ×
    100_000, mesma escala de Trendbar/SpotEvent), cada item SEGUINTE é um
    DELTA do anterior (`timestamp`/`tick`) — e a lista inteira vem em
    ordem DECRESCENTE de tempo (mais recente primeiro). Retorna na MESMA
    ordem decrescente — `_SessaoTickHistorico._montar_dataframe` inverte
    1x só, depois de concatenar todas as páginas."""
    linhas = []
    ts_acumulado = 0
    preco_acumulado = 0
    for i, t in enumerate(tick_data_repeated):
        if i == 0:
            ts_acumulado = t.timestamp
            preco_acumulado = t.tick
        else:
            ts_acumulado += t.timestamp
            preco_acumulado += t.tick
        linhas.append((ts_acumulado, preco_acumulado / _ESCALA_PRECO))
    return linhas


class _SessaoTickHistorico(_SessaoSimboloConhecido):
    """`ProtoOAGetTickDataReq` — tick histórico de UM lado por item (bid OU
    ask; a API não tem um "last trade" único como o MT5). Processa uma
    LISTA de itens `(ativo, tipo, desde, ate)` sequencialmente dentro de
    UMA ÚNICA sessão/`reactor.run()` — mesma restrição de `_SessaoHistorico`
    (reactor do Twisted não reinicia no mesmo processo,
    `ReactorNotRestartable`): nunca instanciar esta classe mais de 1x por
    processo pra pedir vários dias/lados/ATIVOS — sempre passar a lista
    inteira de uma vez (ver `backfill_tick_ctrader`). `ativo` por item
    (não fixo pra sessão inteira) de propósito: permite backfillar
    XAUUSD+EURUSD juntos numa chamada só, essencial porque
    `run_backtest.py --backfill-ticks-ctrader` roda num processo curto,
    de vida única — nunca chamar isso dentro de `dashboard.py` (que já
    tem SEU PRÓPRIO reactor rodando pra conexão persistente do sync ao
    vivo, ver aviso no topo do arquivo).

    Paginação (`hasMore`) por item é DIFERENTE de `_SessaoDeals`: como a
    resposta vem mais-recente-primeiro (ver `_decodificar_tick_data`),
    cada página nova pede um `toTimestamp` mais ANTIGO (não `fromTimestamp`
    mais novo) — o cursor anda pra trás a partir do timestamp mais antigo
    recebido na página anterior, até esgotar `hasMore` ou alcançar o
    `desde` daquele item.

    `resultado` é um dict `{(ativo, tipo, desde, ate): DataFrame}` — 1
    entrada por item da lista de entrada, na mesma ordem."""

    def __init__(self, itens: list[tuple[str, object, dt.datetime, dt.datetime]]):
        super().__init__()
        # Normaliza pra NAIVE aqui, tratando como já-UTC se vier aware
        # (mesma convenção de `_como_epoch_ms_utc`) — bug real encontrado
        # 2026-08-12 na validação empírica: comparar um cursor NAIVE
        # (resultado de `.tz_localize(None)` em `_apos_pagina`) contra um
        # `desde` ainda AWARE levanta TypeError DENTRO do callback do
        # Deferred — Twisted engole o erro (mesma classe de falha já
        # documentada em `_extrair()`), a paginação trava pra sempre sem
        # exceção visível nenhuma (reproduzido: janela de 2h, que precisa
        # de 2 páginas, travou; janela de 1h, 1 página só, nunca comparava
        # nada, "funcionava"). Normalizar TUDO pra naive uma vez, aqui,
        # elimina a classe inteira do bug.
        self._fila = [
            (ativo, tipo,
             desde.replace(tzinfo=None) if desde.tzinfo else desde,
             ate.replace(tzinfo=None) if ate.tzinfo else ate)
            for ativo, tipo, desde, ate in itens
        ]
        self.resultado: dict[tuple, pd.DataFrame] = {}
        self._item_atual: tuple | None = None
        self._linhas_desc: list[tuple[int, float]] = []

    def _apos_symbols_prontos(self):
        self._proximo_item()

    def _proximo_item(self):
        if not self._fila:
            self._finalizar()
            return
        self._item_atual = self._fila.pop(0)
        ativo, _tipo, _desde, ate = self._item_atual
        if ativo not in self._ativo_por_symbol_id.values():
            self.resultado[self._item_atual] = pd.DataFrame(columns=["datetime", "price"])
            self._proximo_item()
            return
        self._linhas_desc = []
        self._proxima_pagina(ate)

    def _symbol_id_atual(self) -> int:
        ativo, _tipo, _desde, _ate = self._item_atual
        for sid, nome in self._ativo_por_symbol_id.items():
            if nome == ativo:
                return sid
        raise RuntimeError(f"Simbolo {ativo} nao encontrado na conta cTrader")

    def _proxima_pagina(self, ate_cursor: dt.datetime):
        _ativo, tipo, desde, _ate = self._item_atual
        req = ProtoOAGetTickDataReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.symbolId = self._symbol_id_atual()
        req.type = tipo
        req.fromTimestamp = _como_epoch_ms_utc(desde)
        req.toTimestamp = _como_epoch_ms_utc(ate_cursor)
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(self._apos_pagina, self._falhou))

    def _apos_pagina(self, msg):
        _ativo, _tipo, desde, _ate = self._item_atual
        msg = _extrair(msg)
        pagina = _decodificar_tick_data(msg.tickData)
        self._linhas_desc.extend(pagina)
        if msg.hasMore and pagina:
            proximo_cursor_ms = pagina[-1][0] - 1  # mais antigo desta página, -1ms
            proximo_cursor = pd.Timestamp(proximo_cursor_ms, unit="ms", tz="UTC").tz_localize(None)
            if proximo_cursor > desde:
                self._proxima_pagina(proximo_cursor)
                return
        try:
            self.resultado[self._item_atual] = self._montar_dataframe(self._linhas_desc)
        except Exception as e:
            self.erro = str(e)
            self._finalizar()
            return
        self._proximo_item()

    @staticmethod
    def _montar_dataframe(linhas_desc: list[tuple[int, float]]) -> pd.DataFrame:
        if not linhas_desc:
            return pd.DataFrame(columns=["datetime", "price"])
        linhas_asc = list(reversed(linhas_desc))
        # NAIVE LOCAL (não UTC-aware) — mesma conversão/motivo de
        # `_processar_spot_event`: mantém tick cTrader no mesmo fuso que
        # tick MT5 já usa (`datetime.fromtimestamp` interpreta epoch como
        # fuso do SISTEMA, servidor e navegador rodam na mesma máquina).
        datetimes = [dt.datetime.fromtimestamp(ts_ms / 1000.0) for ts_ms, _ in linhas_asc]
        precos = [p for _, p in linhas_asc]
        df = pd.DataFrame({"datetime": datetimes, "price": precos})
        # Autoverificação — o decode acima foi confirmado empiricamente
        # (single page, 2 páginas, 5 páginas — ver cabeçalho da seção),
        # mas se o encoding mudar ou a paginação quebrar de novo, prefere
        # abortar com erro claro a persistir tick decodificado errado.
        if not df["datetime"].is_monotonic_increasing:
            raise RuntimeError(
                "Decode de tick histórico cTrader produziu timestamps fora de ordem "
                "— não persistido, o encoding pode ter mudado."
            )
        if df["price"].isna().any() or not (df["price"] > 0).all():
            raise RuntimeError(
                "Decode de tick histórico cTrader produziu preço inválido "
                "— não persistido."
            )
        return df


def buscar_tick_historico(ativo: str, tipo: str, desde: dt.datetime, ate: dt.datetime) -> pd.DataFrame:
    """Tick histórico via Open API — equivalente cTrader de
    `mt5_loader.buscar_ticks_periodo`, mas só 1 lado por chamada (`tipo`:
    `'bid'` ou `'ask'` — a API não tem um "last trade" único como o MT5).
    Colunas do retorno: `datetime` (naive local), `price`. Levanta
    `RuntimeError` se a autoverificação de decode falhar (ver
    `_SessaoTickHistorico._montar_dataframe`) — chamador não deve
    persistir nada nesse caso.

    USO ÚNICO por processo (ver docstring de `_SessaoTickHistorico` —
    `reactor.run()` não reinicia no mesmo processo). Pra várias janelas
    (vários dias/lados/ativos) na mesma chamada, usar
    `backfill_tick_ctrader` abaixo, que processa tudo numa sessão só."""
    tipo_proto = ProtoOAQuoteType.BID if tipo == "bid" else ProtoOAQuoteType.ASK
    desde_n = desde.replace(tzinfo=None) if desde.tzinfo else desde
    ate_n = ate.replace(tzinfo=None) if ate.tzinfo else ate
    resultado = _SessaoTickHistorico([(ativo, tipo_proto, desde_n, ate_n)]).executar()
    return resultado[(ativo, tipo_proto, desde_n, ate_n)]


def backfill_tick_ctrader(ativos_dias: dict) -> dict:
    """Backfill de tick histórico cTrader pra vários ativos/dias NUMA SÓ
    sessão (`reactor.run()` único) — usado pelo botão "Buscar tick
    histórico" da UI de Configurações (Fase 2 do Replay, 2026-08-11).
    Busca BID e ASK de cada (ativo, dia), junta os 2 lados num único
    DataFrame (`datetime, price, bid, ask` — cada linha só tem 1 dos 2
    lados preenchido, mesma convenção da captura ao vivo em
    `dashboard._drenar_ticks_ctrader`), pronto pra
    `persistencia.apensar_ticks_periodo`.

    `ativos_dias`: `{ativo: [datetime.date, ...]}`. Retorna
    `{(ativo, dia): DataFrame}` — combinação sem nenhum tick (fora do
    pregão, feriado, fora da retenção da corretora, símbolo não
    encontrado na conta) vem com DataFrame vazio, não é erro."""
    itens = []
    janelas = {}  # (ativo, dia) -> (desde, ate), pra montar de volta depois
    for ativo, dias in ativos_dias.items():
        for dia in dias:
            desde = dt.datetime.combine(dia, dt.time(0, 0, 0))
            ate = dt.datetime.combine(dia, dt.time(23, 59, 59))
            janelas[(ativo, dia)] = (desde, ate)
            itens.append((ativo, ProtoOAQuoteType.BID, desde, ate))
            itens.append((ativo, ProtoOAQuoteType.ASK, desde, ate))

    bruto = _SessaoTickHistorico(itens).executar()

    resultado = {}
    for (ativo, dia), (desde, ate) in janelas.items():
        df_bid = bruto.get((ativo, ProtoOAQuoteType.BID, desde, ate), pd.DataFrame(columns=["datetime", "price"]))
        df_ask = bruto.get((ativo, ProtoOAQuoteType.ASK, desde, ate), pd.DataFrame(columns=["datetime", "price"]))
        partes = []
        if not df_bid.empty:
            partes.append(df_bid.assign(bid=df_bid["price"], ask=pd.NA))
        if not df_ask.empty:
            partes.append(df_ask.assign(bid=pd.NA, ask=df_ask["price"]))
        if not partes:
            resultado[(ativo, dia)] = pd.DataFrame(
                columns=["datetime", "price", "volume_ticks", "agressor", "flags", "bid", "ask"])
            continue
        df_dia = pd.concat(partes, ignore_index=True).sort_values("datetime").reset_index(drop=True)
        df_dia["volume_ticks"] = pd.NA
        df_dia["agressor"] = "indefinido"
        df_dia["flags"] = pd.NA
        resultado[(ativo, dia)] = df_dia
    return resultado


# =============================================================================
# Conexão PERSISTENTE (Estágio D — só usar dentro da thread dedicada de
# `dashboard.py`, nunca em processo de vida curta)
# =============================================================================
# IMPORTANTE — diferente de tudo acima: `_SessaoHistorico`/
# `_SessaoPosicoesAbertas`/`_SessaoDeals` fazem cada uma seu próprio
# `reactor.run()`...`reactor.stop()` completo e terminam — isso é seguro de
# repetir em SEQUÊNCIA dentro do mesmo processo (ex: um script que chama
# `buscar_posicoes_abertas()` e depois `buscar_deals_periodo()`), porque
# cada chamada só roda o reactor depois que a anterior já o parou de
# verdade. Só que uma vez que o Twisted encerra um `reactor.run()` via
# `reactor.stop()`, ele NÃO pode ser reaberto no mesmo processo
# (`ReactorNotRestartable`) — então dentro da THREAD que chamar
# `escutar_execucoes` (que roda o reactor pela vida inteira da thread,
# nunca chamando `stop()` até o encerramento), nenhuma das três funções
# acima pode ser chamada DEPOIS que `escutar_execucoes` começou (nem antes,
# na mesma thread, se `escutar_execucoes` for chamado logo em seguida sem
# elas terem sido concluídas). O jeito seguro pro sync ao vivo (Estágio D)
# pegar o snapshot inicial (`ProtoOAReconcileReq`) e o backfill de deals
# (`ProtoOADealListReq`) é dentro da PRÓPRIA cadeia de autenticação de
# `_ClientePersistente`, reaproveitando a mesma conexão/reactor — não
# chamando `buscar_posicoes_abertas()`/`buscar_deals_periodo()` por fora.
#
# CONFIRMADO NA PRÁTICA (2026-08-11, teste isolado): `reactor.run()` NÃO é
# reiniciável no mesmo processo NEM SEQUENCIALMENTE após um `stop()` limpo
# — o reactor é único e global pro processo inteiro (não por thread). Ou
# seja, `dashboard.py` (Estágio D) NÃO pode chamar
# `buscar_posicoes_abertas()`/`buscar_deals_periodo()` (cada uma seu
# próprio `reactor.run()`) em NENHUM momento se `escutar_execucoes` também
# vai rodar naquele mesmo processo — nem antes, nem depois, nem de outra
# thread. O snapshot inicial e o backfill de gap do Estágio D têm que ser
# implementados como passos a mais na cadeia de callbacks de
# `_ClientePersistente` (mandar `ProtoOAReconcileReq`/`ProtoOADealListReq`
# logo após resolver os símbolos, antes de entrar no modo "só escuta"),
# ainda não feito — fica pro Estágio D de verdade. `buscar_posicoes_
# abertas()`/`buscar_deals_periodo()` continuam válidas e seguras pra uso
# em processo de vida curta (script avulso, `run_backtest.py`) — só nunca
# junto com `escutar_execucoes` no mesmo processo.


class _ClientePersistente:
    """Roda o reactor PELA VIDA INTEIRA DO PROCESSO (thread dedicada,
    `rodar()` chamado UMA ÚNICA VEZ) — o reactor do Twisted não pode ser
    reiniciado depois de um `reactor.stop()` (`ReactorNotRestartable`,
    confirmado na prática 2026-08-11, ver aviso da seção acima), então esta
    classe NUNCA para o reactor, só liga/desliga a CONEXÃO
    (`client.startService()`/`stopService()`) conforme `deve_estar_ativo()`
    — checado periodicamente por um `task.LoopingCall` rodando DENTRO do
    próprio reactor (thread-safe por construção, sem precisar de
    `reactor.callFromThread`). Isso permite ligar/desligar
    `config_operacional.ctrader_sync_ativo()` em tempo real sem reiniciar
    `dashboard.py`. Reautentica (app+conta) e re-resolve o catálogo
    `symbolId -> ativo` a cada `_connected` novo (inclusive depois de uma
    reconexão automática do `ClientService` — barato o bastante pra não
    valer a pena cachear entre reconexões), e repassa cada deal REAL de
    fill pro callback do chamador já no mesmo formato de
    `COLUNAS_DEALS_CTRADER` (`_deal_para_linha`), pra ficar idêntico ao que
    `buscar_deals_periodo` entrega no backfill/gap-fill.

    Também manda `ProtoOAReconcileReq` (mesma conexão/reactor, nunca um
    `reactor.run()` novo) logo após conectar/reconectar e depois a cada 30s
    — o `ProtoOAExecutionEvent` ao vivo cobre o normal, isso é a rede de
    segurança pro consumidor (`diario_trade.sincronizar_posicoes_ctrader`)
    sempre saber "o que está aberto AGORA de verdade", inclusive logo
    depois de `dashboard.py` (re)iniciar — resolve o mesmo problema que o
    MT5 resolve rodando `positions_get()` a cada 3s.

    BUG REAL 2026-08-11 (achado no primeiro teste ao vivo com o Jesué): o
    reconcile acima só diz O QUE está aberto agora — não diz COMO/QUANDO
    uma posição fechou (isso só vem via deal). Sem uma rede de segurança
    pro lado dos DEALS também, um `ProtoOAExecutionEvent` de fechamento
    perdido (ex: numa janela de reconexão, com `_ativo_por_symbol_id`
    ainda vazio — `_ao_receber_mensagem` descarta silenciosamente um deal
    de símbolo não reconhecido) deixa a posição travada pra sempre em
    `status='aberta'` no rascunho, mesmo já fechada de verdade na
    corretora — sem NENHUM erro logado (aconteceu de verdade: posição
    291470892 ficou 6+ minutos "aberta" depois de fechar, silenciosamente,
    até eu achar via `buscar_deals_periodo` manual e corrigir à mão). Por
    isso também manda `ProtoOADealListReq` periodicamente (mesmo
    `_reconciliador`, 30s), cobrindo desde o último backfill bem-sucedido
    — os deals novos vão pro MESMO `ao_receber_evento` do push ao vivo, o
    consumidor nunca sabe se um deal veio do push ou do backfill.

    Também assina `ProtoOASubscribeSpotsReq` pra todos os símbolos
    conhecidos logo após resolver o catálogo (Fase 4, 2026-08-11) — cotação
    ao vivo (bid/ask) pro Quant Lab exibir XAUUSD/EURUSD sem depender só do
    candle M5 fechado. Reassina a cada `_apos_symbols` (conexão nova ou
    reconexão) — a assinatura de spot NÃO sobrevive a uma queda de conexão
    (é por sessão, não por conta), diferente do reconcile/backfill que só
    precisam do `ctidTraderAccountId`.

    NUNCA envia ordem — só escuta."""

    def __init__(self, ao_receber_evento, ao_receber_snapshot, ao_receber_cotacao, deve_estar_ativo,
                 ao_receber_status=None, ao_receber_tick=None):
        self.ao_receber_evento = ao_receber_evento
        self.ao_receber_snapshot = ao_receber_snapshot
        self.ao_receber_cotacao = ao_receber_cotacao
        self.deve_estar_ativo = deve_estar_ativo
        # Status de conexão/conta pro card da Posição (Fase 3, item de UI,
        # 2026-08-11) — opcional (default None) pra não quebrar nenhum
        # chamador existente que ainda não passa esse callback.
        self.ao_receber_status = ao_receber_status
        # Captura de tick ao vivo (Fase 2 do Replay, 2026-08-11) — separado
        # de `ao_receber_cotacao` (que só guarda o ÚLTIMO preço em memória
        # pro Quant Lab) de propósito: este aqui é histórico append-only,
        # consumidor bem diferente. Opcional, mesmo motivo de
        # `ao_receber_status`.
        self.ao_receber_tick = ao_receber_tick
        self.client = None
        self._checador = None
        self._reconciliador = None
        self._backfill_deals_loop = None
        self._ativo_por_symbol_id: dict[int, str] = {}
        # Cursor do backfill de deals — começa 5min atrás da primeira
        # conexão bem-sucedida (cobre qualquer deal perdido entre o
        # processo subir e a conexão autenticar) e avança a cada ciclo.
        # Janela sempre curta (30-45s de cada vez) — nunca precisa paginar
        # por `hasMore` (1000 deals numa janela dessas é um volume
        # inimaginável pro uso real desta conta).
        self._ultimo_backfill_deals: dt.datetime | None = None

    def rodar(self) -> None:
        creds = cred.CTRADER_OPENAPI
        if not creds.get("access_token") or not creds.get("ctid_trader_account_id"):
            raise RuntimeError(
                "credenciais_ctrader.py: CTRADER_OPENAPI ainda sem access_token/"
                "ctid_trader_account_id — rode ctrader_openapi_autorizar.py primeiro."
            )
        self.client = Client(_host(), EndPoints.PROTOBUF_PORT, TcpProtocol)
        self.client.setConnectedCallback(self._ao_conectar)
        self.client.setDisconnectedCallback(self._ao_desconectar)
        self.client.setMessageReceivedCallback(self._ao_receber_mensagem)
        # Checagem periódica da flag — liga/desliga a CONEXÃO, nunca o
        # reactor. 5s é granularidade suficiente pra um toggle manual do
        # usuário, sem martelar o reactor; `now=True` conecta de cara se a
        # flag já estava ligada quando esta thread subiu.
        self._checador = task.LoopingCall(self._sincronizar_com_flag)
        self._checador.start(5.0, now=True)
        reactor.run(installSignalHandlers=False)

    def _sincronizar_com_flag(self):
        ativo = bool(self.deve_estar_ativo())
        if ativo and not self.client.running:
            self.client.startService()
        elif not ativo and self.client.running:
            self.client.stopService()

    def _ao_conectar(self, client):
        req = ProtoOAApplicationAuthReq()
        req.clientId = cred.CTRADER_OPENAPI["client_id"]
        req.clientSecret = cred.CTRADER_OPENAPI["client_secret"]
        client.send(req).addCallbacks(self._apos_app_auth, self._falha_auth)

    def _ao_desconectar(self, client, reason):
        # `ClientService` reconecta sozinho — só limpa o catálogo de
        # símbolos (recarregado em `_apos_symbols` na próxima conexão) e
        # para reconcile/backfill periódicos enquanto não há conexão pra
        # usar. NÃO reseta `_ultimo_backfill_deals` — na reconexão, o
        # backfill retoma do mesmo ponto (cobre exatamente a janela de
        # deals que podem ter sido perdidos durante a queda, ver docstring
        # da classe).
        self._ativo_por_symbol_id = {}
        if self._reconciliador and self._reconciliador.running:
            self._reconciliador.stop()
        if self._backfill_deals_loop and self._backfill_deals_loop.running:
            self._backfill_deals_loop.stop()
        if self.ao_receber_status:
            self.ao_receber_status({'conectado': False, 'atualizado_em': dt.datetime.now()})

    def _apos_app_auth(self, msg):
        req = ProtoOAAccountAuthReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.accessToken = cred.CTRADER_OPENAPI["access_token"]
        self.client.send(req).addCallbacks(self._apos_account_auth, self._falha_auth)
        # Detecção automática real/demo (Gerenciamento de Contas,
        # 2026-08-14) — pedido PARALELO ao AccountAuthReq acima (não
        # bloqueia o fluxo principal de trading), 1x por conexão/
        # reconexão. `ProtoOAGetAccountListByAccessTokenReq` devolve
        # TODAS as contas vinculadas a este token (real e demo), cada
        # uma com `isLive` — fato direto da corretora, não heurística.
        req_lista = ProtoOAGetAccountListByAccessTokenReq()
        req_lista.accessToken = cred.CTRADER_OPENAPI["access_token"]
        self.client.send(req_lista).addCallbacks(self._apos_lista_contas, self._falha_deteccao_conta)

    def _apos_lista_contas(self, msg):
        try:
            msg = _extrair(msg)
            ctid_configurado = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
            for conta in msg.ctidTraderAccount:
                if conta.ctidTraderAccountId == ctid_configurado:
                    contas_ativos.resolver_ou_registrar_conta_ativa(
                        corretora="cTrader",
                        identificador_login=str(conta.traderLogin),
                        tipo_conta_detectado="real" if conta.isLive else "simulador",
                        tipo_execucao=contas_ativos.TIPO_EXECUCAO_NETTING,
                        nome_exibicao_sugerido=f"cTrader {conta.traderLogin} "
                                                f"({'Real' if conta.isLive else 'Demo'})",
                        forcar_tipo_conta=True,
                    )
                    break
        except Exception:
            pass

    def _falha_deteccao_conta(self, failure):
        # Best-effort — não bloqueia trading nem gera retry próprio; a
        # próxima reconexão (`ClientService` já reconecta sozinho) tenta
        # de novo via `_apos_app_auth`. Mesmo espírito de `_falha_auth`.
        pass

    def _apos_account_auth(self, msg):
        req = ProtoOASymbolsListReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        self.client.send(req).addCallbacks(self._apos_symbols, self._falha_auth)

    def _apos_symbols(self, msg):
        msg = _extrair(msg)
        # 2026-08-15: SEM filtro por catálogo (mesma mudança da classe
        # base acima) — símbolo desconhecido na conta agora é rastreado
        # normalmente; o auto-cadastro em si acontece fora do reactor
        # (diario_trade.sincronizar_posicoes_ctrader chama
        # contas_ativos.garantir_ativo_conhecido no callback Dash).
        self._ativo_por_symbol_id = {s.symbolId: s.symbolName for s in msg.symbol}
        # Pronto pra escutar — o servidor empurra ProtoOAExecutionEvent
        # sozinho a partir daqui. Reconcile + backfill de deals: imediato
        # (estado real ao conectar/reconectar) + periódico daqui pra frente
        # (self-healing, mesma cadência de segurança que o MT5 tem via
        # polling de 3s — só mais espaçado porque aqui o normal já vem por
        # push, e o backfill é rede de segurança pro push, não o caminho
        # principal).
        if self._ultimo_backfill_deals is None:
            self._ultimo_backfill_deals = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=5)
        self._ciclo_reconcile()
        self._solicitar_backfill_deals()
        if self._reconciliador is None:
            self._reconciliador = task.LoopingCall(self._ciclo_reconcile)
        if not self._reconciliador.running:
            self._reconciliador.start(30.0, now=False)
        if self._backfill_deals_loop is None:
            self._backfill_deals_loop = task.LoopingCall(self._solicitar_backfill_deals)
        if not self._backfill_deals_loop.running:
            self._backfill_deals_loop.start(30.0, now=False)
        self._assinar_cotacoes()

    def _assinar_cotacoes(self):
        # Assinatura de spot (Fase 4, 2026-08-11) — por SESSÃO, não por
        # conta: precisa ser refeita a cada conexão nova (`_apos_symbols`
        # já roda de novo em toda reconexão, então basta chamar daqui).
        if not self._ativo_por_symbol_id:
            return
        req = ProtoOASubscribeSpotsReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.symbolId.extend(self._ativo_por_symbol_id.keys())
        self.client.send(req, responseTimeoutInSeconds=15).addCallbacks(lambda _msg: None, self._falha_auth)

    def _ciclo_reconcile(self):
        """Agrupa reconcile de posição + status de conta (saldo/login) no
        mesmo LoopingCall de 30s — não é o mesmo dado, mas é a mesma
        cadência de "confirmar direto na corretora", então evita duplicar
        LoopingCall/reconexão de estado por algo tão barato."""
        self._solicitar_reconcile()
        self._solicitar_status_conta()

    def _solicitar_reconcile(self):
        if not (self.client and self.client.isConnected):
            return
        req = ProtoOAReconcileReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(self._apos_reconcile, self._falha_auth))

    def _apos_reconcile(self, msg):
        msg = _extrair(msg)
        df = _posicoes_para_dataframe(msg.position, self._ativo_por_symbol_id)
        self.ao_receber_snapshot(df)

    def _solicitar_status_conta(self):
        """`ProtoOATraderReq` — saldo/login/corretora pro card de conexão
        do Diário (item de UI, 2026-08-11). Sem `ao_receber_status`
        (chamador não passou) é no-op — não vale gastar uma request extra
        pra ninguém consumir."""
        if not self.ao_receber_status or not (self.client and self.client.isConnected):
            return
        req = ProtoOATraderReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(self._apos_status_conta, self._falha_auth))

    def _apos_status_conta(self, msg):
        msg = _extrair(msg)
        trader = msg.trader
        # `balance` (e qualquer valor monetário do protobuf) vem em ponto
        # fixo escalado por `moneyDigits`, mesma convenção já documentada
        # em `_deal_para_linha` pro grossProfit/swap/commission do deal —
        # NUNCA um valor decimal pronto.
        escala = 10 ** trader.moneyDigits if trader.moneyDigits else 100
        self.ao_receber_status({
            'conectado': True,
            'login': trader.traderLogin or None,
            'servidor': trader.brokerName or 'cTrader',
            'saldo': trader.balance / escala,
            # Sem campo de equity/margem livre na Open API (só `balance` —
            # ver investigação 2026-08-11) — card do cTrader mostra menos
            # colunas que o do MT5, de propósito, não inventa número.
            'patrimonio': None,
            'margem_livre': None,
            'moeda': 'US$',
            'atualizado_em': dt.datetime.now(),
        })

    def _solicitar_backfill_deals(self):
        if not (self.client and self.client.isConnected):
            return
        desde = self._ultimo_backfill_deals
        ate = dt.datetime.now(dt.timezone.utc)
        req = ProtoOADealListReq()
        req.ctidTraderAccountId = cred.CTRADER_OPENAPI["ctid_trader_account_id"]
        req.fromTimestamp = _como_epoch_ms_utc(desde)
        req.toTimestamp = _como_epoch_ms_utc(ate)
        req.maxRows = 1000
        (self.client.send(req, responseTimeoutInSeconds=30)
         .addCallbacks(lambda msg: self._apos_backfill_deals(msg, ate), self._falha_auth))

    def _apos_backfill_deals(self, msg, ate: dt.datetime):
        msg = _extrair(msg)
        for d in msg.deal:
            ativo = self._ativo_por_symbol_id.get(d.symbolId)
            if ativo is None:
                continue
            self.ao_receber_evento(_deal_para_linha(d, ativo))
        # Só avança o cursor DEPOIS de processar a resposta com sucesso —
        # se a chamada falhar (`_falha_auth`), o próximo ciclo tenta de
        # novo desde o MESMO ponto, nunca perde uma janela.
        self._ultimo_backfill_deals = ate

    def _falha_auth(self, failure):
        # Nunca reraise dentro de um callback de Deferred (vira erro
        # silencioso do Twisted, não propaga pra fora) — o `ClientService`
        # já tenta reconectar sozinho no próximo ciclo (é exatamente esse
        # comportamento automático que motivou escolher Open API em vez de
        # FIX pra Fase 3, ver plano). Falha real e persistente de auth
        # (token revogado, por exemplo) só aparece pro chamador como "nunca
        # chega evento nenhum" — o log dedicado do Estágio D é quem precisa
        # notar isso, não esta função.
        pass

    def _ao_receber_mensagem(self, client, message):
        if message.payloadType == ProtoOAExecutionEvent().payloadType:
            self._processar_execution_event(message)
        elif message.payloadType == ProtoOASpotEvent().payloadType:
            self._processar_spot_event(message)

    def _processar_execution_event(self, message):
        evento = ProtoOAExecutionEvent()
        evento.ParseFromString(message.payload)
        # Só repassa deal REAL (fill) — outros ExecutionEvent (ex:
        # confirmação de ordem aceita, sem deal ainda) não interessam.
        if not (evento.HasField("deal") and evento.deal.dealId):
            return
        ativo = self._ativo_por_symbol_id.get(evento.deal.symbolId)
        if ativo is None:
            return  # símbolo fora do escopo do SQ (outro instrumento na mesma conta)
        self.ao_receber_evento(_deal_para_linha(evento.deal, ativo))

    def _processar_spot_event(self, message):
        evento = ProtoOASpotEvent()
        evento.ParseFromString(message.payload)
        ativo = self._ativo_por_symbol_id.get(evento.symbolId)
        if ativo is None:
            return
        # bid/ask só vêm preenchidos quando há mudança de fato (a spec da
        # Open API omite o campo, não manda zero, quando só o outro lado
        # mudou) — cada um tratado como opcional, nunca os dois juntos.
        bid = evento.bid / _ESCALA_PRECO if evento.bid else None
        ask = evento.ask / _ESCALA_PRECO if evento.ask else None
        if bid is None and ask is None:
            return
        self.ao_receber_cotacao(ativo, bid, ask)
        if self.ao_receber_tick:
            # `timestamp` (Fase 2 do Replay, 2026-08-11, nunca lido antes
            # neste arquivo — confirmado via introspecção do protobuf que o
            # campo existe) — vem em epoch-ms-UTC, mesma convenção que o
            # resto do módulo usa pra MONTAR request (`_como_epoch_ms_utc`).
            # Convertido aqui pra NAIVE LOCAL (não UTC-aware) de propósito:
            # é a mesma convenção que todo tick de origem MT5 já usa em
            # `persistencia`/`replay_tick` (servidor e navegador rodam na
            # mesma máquina, `.timestamp()` sobre naive assume fuso local —
            # ver metricas.candles_para_grafico) — manter os 2 arquivos de
            # tick (MT5 e cTrader) no mesmo fuso evita surpresa quando esse
            # dado for usado junto (Quant Lab/backtesting). Campo pode
            # legitimamente vir 0 (default do protobuf se o servidor não
            # populou) — nesse caso cai pro horário de recebimento em vez de
            # gravar um tick datado de 1970.
            momento = (dt.datetime.fromtimestamp(evento.timestamp / 1000.0)
                       if evento.timestamp else dt.datetime.now())
            self.ao_receber_tick(ativo, bid, ask, momento)


def escutar_execucoes(ao_receber_evento, ao_receber_snapshot, ao_receber_cotacao, deve_estar_ativo,
                       ao_receber_status=None, ao_receber_tick=None) -> None:
    """Conexão Open API PERSISTENTE — chamar UMA ÚNICA VEZ POR PROCESSO,
    dentro da thread dedicada do sync ao vivo (Estágio D, `dashboard.py`),
    nunca a partir de `run_backtest.py` ou de qualquer script de vida curta
    (ver aviso da seção acima — o `reactor.run()` global não é reiniciável
    no mesmo processo). A função NUNCA RETORNA (bloqueia a thread chamadora
    pelo resto da vida do processo, mesmo com a conexão desligada) — o
    `reactor` continua rodando mesmo quando `deve_estar_ativo()` vira
    False, só a conexão TCP liga/desliga. Reautentica e re-resolve
    símbolos sozinha a cada reconexão (automática, herdada do Twisted
    `ClientService`, ou reativada manualmente pela flag).

    `ao_receber_evento(linha)`: chamado pra cada fill real recebido ao
    vivo, `linha` no MESMO formato de `COLUNAS_DEALS_CTRADER`/
    `buscar_deals_periodo` (via `_deal_para_linha`).
    `ao_receber_snapshot(df)`: chamado a cada reconcile (ao
    conectar/reconectar, e depois a cada 30s), `df` no MESMO formato de
    `COLUNAS_POSICOES_ABERTAS_CTRADER`/`buscar_posicoes_abertas()`.
    Juntos, cobrem exatamente o que `diario_trade.
    sincronizar_posicoes_ctrader(df_posicoes_ctrader, deals_novos)` espera.
    `ao_receber_cotacao(ativo, bid, ask)`: chamado a cada atualização de
    cotação ao vivo (Fase 4, 2026-08-11 — pro Quant Lab mostrar preço
    atual de XAUUSD/EURUSD) — `bid`/`ask` já em decimal, um dos dois pode
    vir `None` se só o outro lado mudou nesse tick.

    NOTA: a assinatura de cotação usa a MESMA conexão/flag do sync de
    posição — hoje não dá pra ver preço ao vivo de XAUUSD/EURUSD no Quant
    Lab sem `ctrader_sync_ativo()` estar ligado. Decisão deliberada pra
    não duplicar a complexidade de uma segunda conexão persistente nesta
    leva; separar os dois (permitir só cotação sem sync de posição) fica
    pra quando/se isso incomodar de verdade.

    `deve_estar_ativo`: callable sem argumento, checado a cada ~5s (ex:
    `config_operacional.ctrader_sync_ativo`) — liga/desliga a conexão em
    tempo real (não é um "pare e nunca mais volte": pode virar True de
    novo depois, sem reiniciar o processo). NUNCA envia ordem — só
    escuta.

    `ao_receber_status(dados)`: opcional (default None) — chamado com
    `{'conectado': True, 'login', 'servidor', 'saldo', 'patrimonio': None,
    'margem_livre': None, 'moeda': 'US$', 'atualizado_em'}` a cada
    `ProtoOATraderReq` bem-sucedido (ao conectar/reconectar + a cada 30s,
    mesma cadência do reconcile) e com `{'conectado': False,
    'atualizado_em'}` em toda queda de conexão — pro card de status da
    corretora no Diário (item de UI, 2026-08-11).

    `ao_receber_tick(ativo, bid, ask, momento)`: opcional (default None) —
    captura de tick histórico (Fase 2 do Replay, 2026-08-11), chamado
    DEPOIS de `ao_receber_cotacao` pra cada spot event, mesmos `bid`/`ask`
    (um pode ser `None`), mais `momento` (naive local, ver
    `_processar_spot_event`). Consumidor típico: só empilha numa fila
    thread-safe e persiste em batch alhures — nunca fazer I/O aqui dentro
    (roda na thread do reactor, mesma regra de `ao_receber_evento`)."""
    _ClientePersistente(ao_receber_evento, ao_receber_snapshot, ao_receber_cotacao, deve_estar_ativo,
                         ao_receber_status=ao_receber_status, ao_receber_tick=ao_receber_tick).rodar()
