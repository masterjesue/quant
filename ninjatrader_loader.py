# =============================================================================
# ninjatrader_loader.py — Leitura ao vivo via ATI (Automated Trading Interface)
# =============================================================================
# Responsabilidade: ler saldo/posição/ordens do NinjaTrader 8 rodando local
# na mesma máquina (Fase de treino pra aprovação de conta Apex Trader
# Funding, 2026-08-12). A ATI é SÍNCRONA — chamada bloqueante, sem push de
# evento ao vivo — arquitetura muito mais parecida com `mt5_loader.py`
# (chama e volta, sem conexão persistente) do que com
# `ctrader_openapi_loader.py` (conexão assíncrona via Twisted, reconecta e
# empurra evento sozinha). Nunca envia ordem — só lê.
#
# ATENÇÃO pythonnet: `pythonnet.load()` carrega o runtime CLR pro processo
# INTEIRO, uma única vez — mesmo espírito do `ReactorNotRestartable` já
# documentado na integração cTrader (`ctrader_openapi_loader.py`). O objeto
# `Client()` conectado vira singleton de módulo (`_cliente`), reaproveitado
# em todo ciclo de sync — NUNCA recriado/reconectado a cada tick, ao
# contrário de `mt5_loader.conectar()` (que é barato de rechamar porque
# `mt5.initialize()` é idempotente quando já conectado; `SetUp()`/`Client()`
# da ATI não têm essa garantia documentada, então tratamos como "conecta 1x
# só" por precaução).
#
# ATENÇÃO instalação: `pip install pythonnet` cru pode instalar numa versão
# de Python DIFERENTE da que `python`/o Super Quant usam de verdade, se a
# máquina tiver mais de uma instalação (era o caso aqui — `pip` resolvia
# pro Python 3.11, `python -m pip` pro 3.14 real). Sempre `python -m pip
# install pythonnet`, nunca `pip install` cru.
# =============================================================================

import threading
from pathlib import Path

# Caminho fixo da instalação padrão do NinjaTrader 8 (64-bit) — não existe
# chamada de API pra descobrir isso, é assim que o instalador posiciona por
# padrão. `NTDirect.dll` (variante não-gerenciada, citada em parte da
# documentação pública da ATI) NÃO existe nesta instalação — só a
# gerenciada `NinjaTrader.Client.dll`, por isso a ponte é via `pythonnet`
# (`clr`), não `ctypes` puro.
DLL_PATH = r"C:\Program Files\NinjaTrader 8\bin\NinjaTrader.Client.dll"
HOST = "127.0.0.1"
PORT = 36973  # ver Tools > Options > Automated Trading Interface > Server port

_cliente = None
_lock_conexao = threading.Lock()

TIMEOUT_SETUP_S = 10


def dll_disponivel() -> bool:
    """Checagem barata (só `Path.exists()`, sem conectar) pro gate
    `NINJATRADER_OK` de `dashboard.py` — nunca deve derrubar o processo se
    o NinjaTrader não estiver instalado nesta máquina."""
    return Path(DLL_PATH).exists()


def _chamar_com_timeout(func, *args, timeout=TIMEOUT_SETUP_S) -> bool:
    """`SetUp()` (e possivelmente outras chamadas .NET desta DLL) podem
    travar indefinidamente sem lançar exceção — ver BUG REAL 2026-08-13 na
    docstring de `conectar()`. Roda a chamada numa thread separada e
    desiste depois de `timeout`s; a thread travada fica órfã (daemon),
    nunca trava o processo, mas o CHAMADOR sabe que falhou e pode agir
    (aqui: levantar `ConnectionError` em vez de silenciosamente nunca
    voltar). Devolve `sucesso: bool` — não o valor de retorno de `func`,
    já que `SetUp()` é a única chamada que precisa dessa proteção hoje."""
    resultado = {}

    def alvo():
        try:
            resultado["valor"] = func(*args)
        except Exception as e:
            resultado["erro"] = e

    t = threading.Thread(target=alvo, daemon=True)
    t.start()
    t.join(timeout)
    return not t.is_alive()


def conectar():
    """
    Conecta (ou reaproveita a conexão já feita) — idempotente por
    construção. Ver aviso do cabeçalho do módulo: `pythonnet.load()` só
    pode rodar uma vez por processo, então o `Client()` conectado é um
    singleton de módulo, nunca recriado a cada ciclo de sync.

    ACHADO REAL 2026-08-12: `Connected(0)` (a função dedicada da própria
    ATI pra checar status) voltou `0` em TODOS os testes desta sessão,
    inclusive com a conexão genuinamente funcionando (confirmado chamando
    `CashValue`/`Orders` na sequência e recebendo dado real da conta
    Sim101). Não é um sinal de vida confiável — por isso esta função não
    valida `Connected()` depois do `SetUp()`; a prova real de conexão é
    uma chamada de dado ter sucesso sem lançar exceção (ver funções
    abaixo, todas com o mesmo padrão de `try/except` retornando `None`).

    BUG REAL 2026-08-13 (achado ao ligar o sync de verdade em dashboard.py
    pela primeira vez — nenhum erro no log, nenhuma escrita, o card de
    conexão ficava pra sempre em "Sem dado"): `c.SetUp(host, port)` pode
    TRAVAR PRA SEMPRE sem lançar exceção nem retornar (reproduzido no
    probe manual desta sessão antes deste módulo existir, ver `ati_probe.py`
    no scratchpad — sem guarda de timeout, uma tentativa de conexão travou
    indefinidamente antes de eu adicionar o wrapper de thread+timeout que
    finalmente conectou). Esta função tinha esquecido essa lição — chamava
    `SetUp()` direto, sem proteção. Como `conectar()` roda dentro da
    própria thread de sync de fundo (nunca a thread principal), travar
    aqui não congela o dashboard inteiro (diferente do bug histórico do
    `mt5.initialize()` sem timeout) — mas deixa a integração NinjaTrader
    permanentemente emperrada e SILENCIOSA (a flag `estado['sincronizando_
    ninjatrader']` nunca volta a `False`, então todo ciclo seguinte só
    verifica "ainda sincronizando" e desiste, pra sempre, sem nunca gerar
    um log de erro). Corrigido com o mesmo padrão de thread+timeout já
    validado no probe.
    """
    global _cliente
    if _cliente is not None:
        return _cliente
    with _lock_conexao:
        if _cliente is not None:  # outra thread pode ter conectado enquanto esperava a trava
            return _cliente
        import pythonnet
        pythonnet.load("netfx")  # NinjaTrader.Client.dll é .NET Framework clássico, não .NET Core
        import clr
        clr.AddReference(DLL_PATH)
        from NinjaTrader.Client import Client
        c = Client()
        if not _chamar_com_timeout(c.SetUp, HOST, PORT):
            raise ConnectionError(
                f"ninjatrader_loader: SetUp({HOST!r}, {PORT}) não respondeu em "
                f"{TIMEOUT_SETUP_S}s — NinjaTrader está aberto com a ATI habilitada "
                f"(Tools > Options > Automated Trading Interface)?"
            )
        _cliente = c
        return _cliente


# -----------------------------------------------------------------------------
# LEITURA — cada função devolve `None` em falha real (exceção .NET, conexão
# fora do ar), nunca confunde isso com "confirmado vazio/zero". Mesma
# disciplina de `mt5_loader._com_retry_permite_vazio` — quem chama decide
# se `None` vira "pula este ciclo" ou "trata como erro".
# -----------------------------------------------------------------------------

def saldo_conta(conta: str) -> float | None:
    try:
        return float(conectar().CashValue(conta))
    except Exception:
        return None


def pnl_realizado(conta: str) -> float | None:
    """`RealizedPnL` acumulado da conta — usado como um dos 2 mecanismos
    candidatos (ainda não confirmado, ver Estágio A do plano) pra detectar
    fechamento de posição via delta entre ciclos, já que a ATI não tem uma
    função de "pega o PnL do último fechamento" por instrumento."""
    try:
        return float(conectar().RealizedPnL(conta))
    except Exception:
        return None


ESTADO_POSICAO_ABERTA = 'aberta'
ESTADO_POSICAO_ACHATADA = 'achatado'
ESTADO_POSICAO_DESCONHECIDO = 'desconhecido'


def estado_posicao(instrumento: str, conta: str) -> tuple[str, dict | None]:
    """Versão de `posicao_aberta` que DISTINGUE "confirmado sem posição" de
    "não consegui ler" — a distinção que `posicao_aberta` explicitamente
    não fazia e que causou 4 incidentes de posição travada em `aberta` pra
    sempre (2026-08-13/14/23/24). Mesma disciplina que `mt5_loader.
    _com_retry_permite_vazio` já seguia e que o `CLAUDE.md` documenta:
    `None`/desconhecido NUNCA pode ser confundido com "confirmado vazio".

    Retorna `(estado, dados)`:
    - `('aberta', {'direcao': int, 'preco_entrada': float})` — posição viva.
      `direcao` é quantidade LÍQUIDA com sinal (confirmado empiricamente
      2026-08-12 contra fechamento parcial real: 2 contratos abertos, 1
      coberto por alvo, `MarketPosition` caiu de -2 pra -1).
    - `('achatado', None)` — a ATI respondeu 0 SEM erro: não há posição.
    - `('desconhecido', None)` — a chamada .NET levantou exceção.

    Ressalva verificada ao vivo (2026-08-24): `MarketPosition` devolve 0
    também pra instrumento/conta INEXISTENTE, sem erro — então `0` sozinho
    não prova que a consulta foi válida. Por isso quem consome isto só deve
    tratar `'achatado'` como verdade depois de confirmar conectividade por
    outra via (ex: `saldo_conta()` devolveu número) e com o instrumento
    vindo da watchlist cadastrada da própria conta.
    """
    try:
        c = conectar()
        direcao = c.MarketPosition(instrumento, conta)
    except Exception:
        return (ESTADO_POSICAO_DESCONHECIDO, None)
    if direcao == 0:
        return (ESTADO_POSICAO_ACHATADA, None)
    try:
        preco_entrada = c.AvgEntryPrice(instrumento, conta)
    except Exception:
        return (ESTADO_POSICAO_DESCONHECIDO, None)
    return (ESTADO_POSICAO_ABERTA,
            {'direcao': int(direcao), 'preco_entrada': float(preco_entrada)})


def posicao_aberta(instrumento: str, conta: str) -> dict | None:
    """
    `{'direcao': int, 'preco_entrada': float}` pro par (instrumento,
    conta), ou `None` se não há posição aberta OU se a chamada falhou —
    esta função não distingue os dois casos. Mantida por compatibilidade
    com chamadores que só querem "tem posição?"; **todo caminho de sync
    deve usar `estado_posicao`**, que distingue.
    """
    _estado, dados = estado_posicao(instrumento, conta)
    return dados


def ultimo_fill(conta: str) -> dict | None:
    """Ordem preenchida MAIS RECENTE da conta — `{'order_id', 'preco_medio',
    'preenchido'}` — ou `None` se não há nenhuma/leitura falhou.

    Existe pra dar um caminho de resolução de preço de saída que NÃO
    depende de estado perecível em memória (o delta de `RealizedPnL` entre
    ciclos): a lista de ordens da ATI continua consultável muito depois do
    fechamento, então isto funciona mesmo se o ciclo exato do fechamento
    tiver sido perdido (restart do processo, contenção de trava, etc.).

    "Mais recente" = maior id de ordem. A ATI não expõe timestamp de ordem
    (`detalhe_pedido` só dá status/preenchido/preço), mas os ids são
    sequenciais crescentes — verificado contra 2 trades reais consecutivos
    da conta Tradeify em 2026-08-24 (entrada 630334670300 < saída
    630334670305, e o par do dia anterior inteiro abaixo desses).
    """
    ids = pedidos_conta(conta)
    if not ids:
        return None

    def _chave(oid: str):
        try:
            return (1, int(oid))
        except (TypeError, ValueError):
            return (0, oid)

    for oid in sorted(ids, key=_chave, reverse=True):
        detalhe = detalhe_pedido(oid)
        if detalhe and detalhe.get('status') == 'Filled' and detalhe.get('preenchido', 0) > 0:
            return {'order_id': oid, 'preco_medio': detalhe['preco_medio'],
                    'preenchido': detalhe['preenchido']}
    return None


def pedidos_conta(conta: str) -> list[str] | None:
    """Ids de TODAS as ordens da conta (não só as de hoje/abertas — a ATI
    não filtra), separados por `|` no retorno cru. `None` = falha real;
    lista vazia = confirmado sem nenhuma ordem."""
    try:
        bruto = conectar().Orders(conta)
    except Exception:
        return None
    if not bruto:
        return []
    return bruto.split('|')


def detalhe_pedido(order_id: str) -> dict | None:
    """`{'status': str, 'preenchido': int, 'preco_medio': float}` — usado
    tanto pro mecanismo candidato de detecção de fechamento via diff de
    `pedidos_conta` (ordem nova já `Filled` = candidata a fechamento)
    quanto pra resolver detalhe de qualquer ordem específica."""
    try:
        c = conectar()
        return {
            'status': c.OrderStatus(order_id),
            'preenchido': int(c.Filled(order_id)),
            'preco_medio': float(c.AvgFillPrice(order_id)),
        }
    except Exception:
        return None


def tipo_conta_por_nome(conta: str) -> str:
    """`"real"`/`"simulador"` a partir do NOME da conta (2026-08-14,
    Gerenciamento de Contas) — a ATI não expõe um campo de tipo de conta
    (confirmado nesta sessão, ao contrário do `trade_mode` do MT5 ou do
    `isLive` da cTrader Open API), então este é o único sinal disponível:
    contas de simulação do NinjaTrader são SEMPRE nomeadas `SimNNN` — é
    convenção da própria plataforma (o instalador cria "Sim101" por
    padrão, qualquer conta de simulação adicional segue o mesmo padrão),
    não uma escolha do usuário. Uma conta real/financiada (ex: futura
    conta Apex) nunca cai nesse padrão.

    É HEURÍSTICA, não fato consultado — por isso
    `contas_ativos.resolver_ou_registrar_conta_ativa` só usa este
    resultado com `forcar_tipo_conta=False` (nunca sobrescreve uma
    correção manual do usuário feita depois pela UI)."""
    return "simulador" if conta.strip().lower().startswith("sim") else "real"
