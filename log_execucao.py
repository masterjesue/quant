# =============================================================================
# log_execucao.py — o log de execução dos processos longos
# =============================================================================
# Achado 05 da varredura de performance de 2026-09-06. Os processos deste
# sistema rodam por dias seguidos e escrevem log em arquivo que NUNCA era
# truncado nem rotacionado. Estado encontrado, todos dentro da pasta
# sincronizada pelo OneDrive:
#
#     logs_execucao/dashboard_stderr.log   129,9 MB  (1.040.098 linhas)
#     logs_execucao/dashboard_stdout.log    58,2 MB  (  702.354 linhas)
#     log_sync_posicoes.log                244,4 MB
#     ------------------------------------------------------------
#     total                                432,5 MB
#
# Dois problemas distintos, e este módulo resolve os dois separadamente:
#
# (1) TAMANHO — nada rotacionava. `EscritorRotativo` (pros `sys.stdout`/
#     `sys.stderr` do launcher, que são arquivos crus, não `logging`) e
#     `handler_rotativo` (pros loggers nomeados) põem teto no passivo.
#
# (2) VOLUME — o log era 99% repetição. Classificando as 1.040.098 linhas do
#     stderr por família: **629.378** eram log de acesso do Werkzeug
#     ("POST /_dash-update-component 200") e **347.454** eram o MESMO
#     `FutureWarning` de `pd.concat`, repetido de 2 lugares. No stdout,
#     41.115 eram uma linha só do supervisor do `ctrader_sync_worker`,
#     impressa a cada 15 s, e ~101 mil eram "N candles carregados" do ciclo
#     de 30 s. Rotacionar sem atacar isso só faria o log girar mais rápido e
#     JOGAR FORA o que interessa — que era exatamente o que estava
#     acontecendo: as duas ocorrências reais do arquivo (o contrato vencido
#     WINQ26 e um `IndexError` de callback) estavam soterradas em 1 : 300.
#
# A régua usada pra decidir o que calar: **repetição não informa**. Nenhuma
# das funções aqui apaga um evento novo — `imprimir_periodico` só espaça a
# repetição da MESMA mensagem, `deduplicar_avisos` mostra cada aviso uma vez
# por local, e o filtro do Werkzeug derruba só requisição BEM-SUCEDIDA
# (4xx/5xx continuam aparecendo inteiros).
# =============================================================================

import io
import logging
import os
import sys
import threading
import time
import warnings
from pathlib import Path

import config_backtest as cfg


# -----------------------------------------------------------------------------
# ROTAÇÃO — stdout/stderr crus (launcher)
# -----------------------------------------------------------------------------

class EscritorRotativo(io.TextIOBase):
    """Arquivo de texto que se rotaciona sozinho ao passar de um tamanho.

    Existe porque `iniciar_headless.pyw` precisa de um `sys.stdout`/
    `sys.stderr` DE VERDADE (`pythonw.exe` não tem nenhum dos dois, e
    qualquer `print()` do sistema derrubaria o processo sem isso) — ou seja,
    o alvo aqui é um objeto file-like, não um handler do `logging`, então
    `RotatingFileHandler` não serve.

    Duas garantias que valem mais que a rotação em si nesta base de código:

    - **Nunca levanta exceção pro chamador.** Um `print()` é chamado de
      dezenas de threads de fundo; falha de escrita ou de rename (OneDrive
      segurando o arquivo, antivírus) tem que ser engolida. O precedente é
      real e está no `CLAUDE.md`: `UnicodeEncodeError` num `print()` já matou
      thread de fundo em silêncio neste projeto.
    - **`errors='replace'`** pelo mesmo motivo: caractere fora do cp1252
      vira '?', nunca uma exceção.

    Se o rename falhar (o arquivo está aberto por outro processo, caso
    clássico no Windows), NÃO fica tentando a cada linha — espera
    `_ESPERA_APOS_FALHA_S` antes de tentar de novo, senão cada escrita
    pagaria uma tentativa de rotação num arquivo que já passou do teto.
    """

    _ESPERA_APOS_FALHA_S = 60.0

    def __init__(self, caminho: str | Path, tamanho_max_bytes: int | None = None,
                 backups: int | None = None):
        self._caminho = Path(caminho)
        self._max = int(tamanho_max_bytes if tamanho_max_bytes is not None
                        else cfg.LOG_TAMANHO_MAX_MB * 1024 * 1024)
        self._backups = int(backups if backups is not None else cfg.LOG_BACKUPS)
        self._lock = threading.Lock()
        self._proxima_tentativa = 0.0
        self._caminho.parent.mkdir(parents=True, exist_ok=True)
        self._f = self._abrir()
        try:
            self._tamanho = self._caminho.stat().st_size
        except OSError:
            self._tamanho = 0

    def _abrir(self):
        return open(self._caminho, 'a', buffering=1, encoding='utf-8', errors='replace')

    def _com_sufixo(self, i: int) -> Path:
        return self._caminho if i == 0 else self._caminho.with_name(f'{self._caminho.name}.{i}')

    def _rotacionar(self) -> None:
        """Chamar SEMPRE com `self._lock` já tomado."""
        try:
            self._f.close()
        except Exception:
            pass
        ok = True
        try:
            # De trás pra frente: .2 -> .3 (descarta o .3 antigo), .1 -> .2,
            # base -> .1. `os.replace` sobrescreve o destino atomicamente.
            for i in range(self._backups, 0, -1):
                origem = self._com_sufixo(i - 1)
                if origem.exists():
                    os.replace(origem, self._com_sufixo(i))
        except Exception:
            ok = False
        try:
            self._f = self._abrir()
            self._tamanho = self._caminho.stat().st_size
        except Exception:
            # Sem arquivo não há o que fazer a não ser não quebrar quem chamou.
            self._f = None
            self._tamanho = 0
        self._proxima_tentativa = 0.0 if ok else time.time() + self._ESPERA_APOS_FALHA_S

    def write(self, texto: str) -> int:  # type: ignore[override]
        if not texto:
            return 0
        with self._lock:
            if self._f is None:
                try:
                    self._f = self._abrir()
                except Exception:
                    return 0
            try:
                self._f.write(texto)
            except Exception:
                return 0
            self._tamanho += len(texto.encode('utf-8', 'replace'))
            if self._tamanho >= self._max and time.time() >= self._proxima_tentativa:
                self._rotacionar()
        return len(texto)

    def flush(self) -> None:  # type: ignore[override]
        with self._lock:
            try:
                if self._f is not None:
                    self._f.flush()
            except Exception:
                pass

    def fileno(self) -> int:  # type: ignore[override]
        # Delegado de propósito (em vez do `UnsupportedOperation` que o
        # `io.TextIOBase` daria): há biblioteca que consulta
        # `sys.stderr.fileno()` e o objeto que estava aqui antes — um `open()`
        # cru — respondia. O fd muda a cada rotação, então isto serve pra
        # consulta pontual, não pra guardar.
        if self._f is None:
            raise io.UnsupportedOperation('arquivo de log fechado')
        return self._f.fileno()

    def isatty(self) -> bool:  # type: ignore[override]
        return False

    def writable(self) -> bool:  # type: ignore[override]
        return True

    def close(self) -> None:  # type: ignore[override]
        with self._lock:
            try:
                if self._f is not None:
                    self._f.close()
            except Exception:
                pass
            self._f = None


def instalar_rotacao_stdio(pasta: str | Path, prefixo: str = 'dashboard') -> tuple:
    """Troca `sys.stdout`/`sys.stderr` por dois `EscritorRotativo`.

    Para o launcher (`iniciar_headless.pyw`), no lugar dos dois `open(...,
    'a')` que ele fazia na mão. Devolve o par instalado.
    """
    pasta = Path(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    saida = EscritorRotativo(pasta / f'{prefixo}_stdout.log')
    erro = EscritorRotativo(pasta / f'{prefixo}_stderr.log')
    sys.stdout = saida
    sys.stderr = erro
    return saida, erro


# -----------------------------------------------------------------------------
# ROTAÇÃO — loggers nomeados
# -----------------------------------------------------------------------------

def handler_rotativo(caminho: str | Path,
                     formato: str = '%(asctime)s %(levelname)s %(message)s'):
    """`RotatingFileHandler` já configurado pelos limites do `config_backtest`.

    Substitui os `logging.FileHandler` sem teto que este projeto usava.

    **Um arquivo por PROCESSO, nunca compartilhado.** Antes desta mudança,
    `dashboard.py` e `ctrader_sync_worker.py` — processos separados —
    apontavam os dois pro MESMO `log_sync_posicoes.log`. Além do risco de
    linha entrelaçada, rotação de arquivo compartilhado simplesmente não
    funciona no Windows: o rename falha enquanto o outro processo mantém o
    arquivo aberto. Cada um passou a ter o seu.
    """
    from logging.handlers import RotatingFileHandler
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        str(caminho),
        maxBytes=cfg.LOG_TAMANHO_MAX_MB * 1024 * 1024,
        backupCount=cfg.LOG_BACKUPS,
        encoding='utf-8',
        delay=True,  # não cria o arquivo enquanto ninguém logar nada
    )
    handler.setFormatter(logging.Formatter(formato))
    return handler


# -----------------------------------------------------------------------------
# VOLUME — impressão periódica
# -----------------------------------------------------------------------------

_ultimo_print: dict[str, float] = {}
_lock_print = threading.Lock()


def imprimir_periodico(chave: str, mensagem: str, intervalo_s: float | None = None) -> bool:
    """`print` que só repete a MESMA `chave` a cada `intervalo_s`.

    Para as linhas de estado de loop de fundo — "porta já ocupada", "N
    candles carregados", "contrato vigente é X". Todas são verdadeiras e
    todas são úteis **uma vez**; repetidas a cada ciclo viram as dezenas de
    milhares de linhas que soterravam os erros de verdade.

    A `chave` é o que define "a mesma mensagem" — inclua nela o que
    distingue uma ocorrência da outra (ativo, ticker, porta), senão dois
    eventos diferentes se calam um ao outro. Devolve `True` se imprimiu.
    """
    intervalo = cfg.LOG_INTERVALO_REPETICAO_SEGUNDOS if intervalo_s is None else intervalo_s
    agora = time.time()
    with _lock_print:
        anterior = _ultimo_print.get(chave)
        if anterior is not None and (agora - anterior) < intervalo:
            return False
        _ultimo_print[chave] = agora
    print(mensagem, flush=True)
    return True


def esquecer_periodico(chave: str) -> None:
    """Zera o silêncio de `chave` — a próxima `imprimir_periodico` com ela
    imprime na hora.

    É o que mantém MUDANÇA DE ESTADO sempre visível: quando o supervisor de
    fato relança um processo filho, ele esquece a chave do "porta já
    ocupada", então a próxima vez que a porta aparecer ocupada isso é
    registrado, em vez de cair na janela de silêncio da observação anterior.
    """
    with _lock_print:
        _ultimo_print.pop(chave, None)


# -----------------------------------------------------------------------------
# VOLUME — log de acesso do Werkzeug
# -----------------------------------------------------------------------------

class _FiltroAcessoWerkzeug(logging.Filter):
    """Derruba a linha de acesso das requisições BEM-SUCEDIDAS.

    629.378 das 1.040.098 linhas do `dashboard_stderr.log` eram
    `"POST /_dash-update-component HTTP/1.1" 200 -`, uma por callback do
    Dash. Isso é o servidor funcionando, não informação.

    O que NÃO é derrubado: 4xx e 5xx. Os dois motivos: uma callback que
    estoura vira 500 (foi assim que os 1.559 `IndexError` de callback
    apareceram no arquivo) e um `id` de asset errado vira 404 — os dois
    casos em que a linha de acesso é diagnóstico de verdade. Por isso é um
    `Filter` e não `setLevel(WARNING)`: o Werkzeug loga TUDO em INFO,
    inclusive o 500, então subir o nível calaria justamente o que interessa.

    Formato do record vem de `werkzeug.serving.WSGIRequestHandler.log_request`:
    `log('info', '"%s" %s %s', msg, code, size)` — daí `record.args` ser a
    tripla e o código estar em `args[1]`, como string.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 3:
            codigo = str(args[1])
            if codigo[:1] == '2' or codigo == '304':
                return False
        return True


def silenciar_acesso_werkzeug() -> None:
    logger = logging.getLogger('werkzeug')
    if not any(isinstance(f, _FiltroAcessoWerkzeug) for f in logger.filters):
        logger.addFilter(_FiltroAcessoWerkzeug())


# -----------------------------------------------------------------------------
# VOLUME — avisos repetidos
# -----------------------------------------------------------------------------

_avisos_vistos: set[tuple] = set()
_lock_avisos = threading.Lock()
_showwarning_original = None


def deduplicar_avisos() -> None:
    """Faz cada aviso aparecer UMA vez por local, pela vida do processo.

    O `FutureWarning` de `pd.concat` aparecia **347.454 vezes**, vindo de
    dois lugares só (`persistencia.py` e `diario_trade.py`). Em tese isso
    não deveria acontecer: o filtro padrão do Python já mostra cada aviso
    uma vez por (mensagem, categoria, módulo, linha). Só que esse controle
    vive no `__warningregistry__` de cada módulo e é **invalidado inteiro
    toda vez que alguém mexe em `warnings.filters`** — e bibliotecas de
    baixo nível (pandas/pyarrow) usam `catch_warnings()` internamente o
    tempo todo, inclusive em cada ida ao Parquet. Na prática o registro
    nascia zerado quase toda vez e o aviso reimprimia.

    Por isso a deduplicação é feita aqui, num `showwarning` nosso, com
    estado que nenhuma biblioteca alcança. Não é um filtro: `showwarning` só
    é chamado DEPOIS de os filtros decidirem mostrar, então isto reduz
    repetição e nunca esconde um local novo.

    O `FutureWarning` em si continua sendo dívida real — `pd.concat` com
    entrada vazia/toda-NA muda de comportamento no pandas 3, e são ~18
    call-sites, todos em código que grava dado real. Isso é migração com
    teste próprio, não um efeito colateral de arrumar log; está registrada
    em `PENDENCIAS.md`.
    """
    global _showwarning_original
    if _showwarning_original is not None:
        return
    _showwarning_original = warnings.showwarning

    def _mostrar(message, category, filename, lineno, file=None, line=None):
        chave = (getattr(category, '__name__', str(category)), filename, lineno)
        with _lock_avisos:
            if chave in _avisos_vistos:
                return
            _avisos_vistos.add(chave)
        try:
            _showwarning_original(message, category, filename, lineno, file, line)
        except Exception:
            pass

    warnings.showwarning = _mostrar


# -----------------------------------------------------------------------------
# CONVENIÊNCIA
# -----------------------------------------------------------------------------

def configurar_processo() -> None:
    """Tudo que todo processo Dash longo deve ligar no import.

    Só as duas medidas que não dependem de como o processo foi lançado — a
    rotação de `stdout`/`stderr` é do launcher, porque só ele sabe se a
    saída é arquivo ou console.
    """
    silenciar_acesso_werkzeug()
    deduplicar_avisos()
