# =============================================================================
# persistencia.py — Salvar e carregar a base processada em Parquet
# =============================================================================
# Responsabilidade: única fonte de leitura/escrita em disco. Tanto o merge
# pesado (setup inicial) quanto a atualização leve (dia a dia) passam por
# aqui — nunca se toca em arquivo Parquet fora deste módulo.
# =============================================================================

import os
import json
import re
import threading
import time
import pandas as pd
from pathlib import Path
from datetime import datetime
from contextlib import contextmanager

import config_backtest as cfg
import log_execucao


def _caminho_candles(ativo: str) -> Path:
    return cfg.PASTA_BASE_PROCESSADA / f"{ativo}_candles.parquet"


# -----------------------------------------------------------------------------
# TRAVA DE ATUALIZAÇÃO ENTRE PROCESSOS
# -----------------------------------------------------------------------------
# Desde 2026-07-08 existem DOIS dashboards (dashboard.py e dashboard_98.py),
# cada um seu próprio processo do SO, cada um com sua própria thread de
# atualização incremental (na carga inicial e a cada 30s). O `threading.Lock`
# de cada dashboard.py só protege threads DENTRO do mesmo processo — não
# impede os dois processos de fazer update ao mesmo tempo. Isso corrompeu
# `WIN_candles.parquet` de verdade (2026-07-08: "Couldn't deserialize
# thrift", clássico de escrita concorrente truncada) — mesma classe de
# incidente já visto em 2026-07-02 (WDO), mas agora estrutural, não um
# acidente de script avulso. Trava de arquivo (criação atômica via O_EXCL,
# funciona em Windows e POSIX) garante só um processo atualizando por vez;
# o outro pula o ciclo em silêncio e continua servindo os dados já
# carregados em memória — só fica levemente desatualizado por até 30s, o
# que é um trade-off muito melhor que corromper o arquivo.

_LOCK_STALE_SEGUNDOS = 120  # bem acima do tempo normal de um update — proteção contra lock órfão de processo morto

def _caminho_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.atualizacao.lock'


@contextmanager
def lock_atualizacao():
    """
    Uso: `with persistencia.lock_atualizacao() as adquirida: if adquirida: ...`
    Não bloqueia — se outro processo já segura a trava, retorna False na
    hora (o chamador decide pular o update deste ciclo).
    """
    caminho = _caminho_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            # provável processo morto sem limpar a trava — remove e segue
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def _caminho_metadata(ativo: str) -> Path:
    return cfg.PASTA_BASE_PROCESSADA / f"{ativo}_metadata.parquet"


_IO_RETRY_TENTATIVAS = 6
_IO_RETRY_ESPERA_BASE_S = 0.35


def _salvar_parquet_atomico(caminho: Path, df: pd.DataFrame):
    """
    Escreve em Parquet SEM NUNCA expor um arquivo truncado a um leitor
    concorrente. Descoberto em 2026-07-08: `df.to_parquet(caminho)` escreve
    DIRETO no destino final — um leitor (o próprio dashboard no próximo
    ciclo, ou qualquer script externo) que ler bem nesse instante vê um
    arquivo parcial ("Parquet magic bytes not found in footer"). Isso é
    DIFERENTE da corrupção de 2026-07-08 anterior (dois PROCESSOS
    escrevendo ao mesmo tempo, resolvida por `lock_atualizacao()`) — aqui
    o problema é escritor-vs-LEITOR, que a trava entre dashboards não
    cobre (ela só serializa os dois escritores entre si).

    Corrigido com o padrão clássico: grava num arquivo temporário e troca
    com `os.replace()`, que é atômico tanto no Windows quanto no POSIX —
    qualquer leitor concorrente sempre vê OU o arquivo antigo completo OU
    o novo completo, nunca um estado parcial. Nome do temporário inclui o
    PID pra nunca colidir mesmo se dois processos escreverem ao mesmo
    tempo fora da trava (ex.: `run_backtest.py --features` rodando enquanto
    um dashboard também escreve) — cada um troca o seu, "última escrita
    vence" continua sendo o comportamento, só que sem nunca expor um
    arquivo quebrado no meio do caminho.

    RETRY adicionado 2026-08-23 — incidente real: posição real do
    NinjaTrader (Tradeify) ficou travada "aberta" porque `os.replace()`
    (atômico no SO, mas o Diário inteiro fica dentro de uma pasta
    sincronizada pelo OneDrive) tomou `PermissionError [WinError 5]` de
    forma praticamente CONTÍNUA por 30+ minutos seguidos — não foi 1
    falha transitória isolada como nos incidentes anteriores, foi uma
    disputa sustentada entre múltiplos processos (MT5/cTrader worker/
    NinjaTrader, todos escrevendo o MESMO `posicoes_abertas.parquet`) E o
    próprio filtro de sincronização do OneDrive (`cldflt.sys`), que abre/
    lê o arquivo por fora da trava (`lock_posicoes_abertas`) — essa trava
    só serializa os ESCRITORES desta aplicação entre si, nunca cobre o
    OneDrive. Sem retry, cada ciclo de sync simplesmente desistia e o
    fechamento detectado no ciclo anterior nunca chegava a ser persistido.
    Retry curto com backoff crescente (~0.35s, 0.7s, 1.05s...) absorve a
    janela de contenção sem mascarar uma falha genuína (se `caminho_tmp`
    já não existir por outro motivo, ainda levanta — só `PermissionError`
    no `os.replace()` em si é retentado)."""
    _limpar_temporarios_orfaos(caminho.parent)
    caminho_tmp = caminho.with_name(f"{caminho.stem}.tmp{os.getpid()}{caminho.suffix}")
    df.to_parquet(caminho_tmp, index=False)
    for tentativa in range(_IO_RETRY_TENTATIVAS):
        try:
            os.replace(caminho_tmp, caminho)
            return
        except PermissionError:
            if tentativa == _IO_RETRY_TENTATIVAS - 1:
                raise
            time.sleep(_IO_RETRY_ESPERA_BASE_S * (tentativa + 1))


def _ler_parquet_resiliente(caminho: Path) -> pd.DataFrame:
    """Contraparte de leitura do retry acima (2026-08-23) — mesmo
    incidente real: um LEITOR (não só o escritor) pode pegar o mesmo
    arquivo num instante em que o filtro de sincronização do OneDrive
    está interferindo (visto ao vivo no log: `pyarrow.lib.ArrowInvalid:
    Parquet file size is 0 bytes` E `magic bytes not found in footer`,
    minutos depois o MESMO arquivo lido de novo estava perfeito). Usa só
    nos arquivos sob disputa real de múltiplos processos concorrentes
    (posições abertas, contas) — não é o `pd.read_parquet` padrão do
    resto do módulo, que lê arquivos mais estáveis/menos concorridos."""
    for tentativa in range(_IO_RETRY_TENTATIVAS):
        try:
            return pd.read_parquet(caminho)
        except Exception:  # ArrowInvalid, PermissionError, OSError — todos transitórios aqui
            if tentativa == _IO_RETRY_TENTATIVAS - 1:
                raise
            time.sleep(_IO_RETRY_ESPERA_BASE_S * (tentativa + 1))


_TEMPORARIOS_JA_LIMPOS = False


def _limpar_temporarios_orfaos(pasta: Path):
    """Remove `*.tmp<pid>.parquet` deixados para trás por um processo que
    morreu ENTRE o `to_parquet` e o `os.replace` — nesse intervalo o
    temporário existe e nada o apaga.

    Achado real 2026-07-28: 7 órfãos somando 17 MB acumulados em
    `data/base_processada/`, a maioria de dashboards encerrados à força
    durante a sessão de correções. Não quebram nada, mas crescem para sempre.

    Só apaga o que comprovadamente NÃO tem dono: o PID embutido no nome não
    corresponde a nenhum processo vivo. Idade não serve de critério sozinha —
    uma gravação concorrente legítima e demorada (`run_backtest --features`
    sobre a base inteira) teria seu temporário apagado no meio do caminho,
    trocando um desperdício de disco por corrupção de dado.

    Roda uma vez por processo (a primeira gravação) — é varredura de
    diretório, não faz sentido repetir a cada save.
    """
    global _TEMPORARIOS_JA_LIMPOS
    if _TEMPORARIOS_JA_LIMPOS:
        return
    _TEMPORARIOS_JA_LIMPOS = True
    try:
        for tmp in pasta.glob("*.tmp*.parquet"):
            achado = re.search(r"\.tmp(\d+)\.parquet$", tmp.name)
            if not achado:
                continue
            pid = int(achado.group(1))
            if pid == os.getpid() or _processo_vivo(pid):
                continue
            try:
                tmp.unlink()
            except OSError:
                pass  # em uso por outro processo — deixa pro próximo ciclo
    except OSError:
        pass  # pasta inacessível: limpeza é oportunista, nunca impede a escrita


def _processo_vivo(pid: int) -> bool:
    """Existe um processo com este PID?

    Em caso de dúvida devolve True: o custo de manter um órfão é disco, o de
    apagar um temporário vivo é dado corrompido.

    `os.kill(pid, 0)` — o truque POSIX de sempre — NÃO serve no Windows: pra
    PID inexistente ele levanta `OSError [WinError 87] Parâmetro incorreto`, e
    não `ProcessLookupError`. Tratar isso como "não sei" faria a limpeza nunca
    apagar nada aqui (este projeto roda em Windows). Daí o caminho via
    `OpenProcess` da API do Windows.
    """
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERRO_ACESSO_NEGADO = 5      # existe, mas sem permissão de consultar
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            k32.CloseHandle(handle)
            return True
        return k32.GetLastError() == ERRO_ACESSO_NEGADO
    try:
        os.kill(pid, 0)          # sinal 0 = só testa a existência
    except ProcessLookupError:
        return False
    except PermissionError:
        return True              # existe, mas é de outro usuário
    except OSError:
        return True
    return True


def salvar_candles(ativo: str, df: pd.DataFrame):
    """Salva a série de candles consolidada (CSV+MT5+features) em Parquet."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    caminho = _caminho_candles(ativo)
    if df.attrs:
        # df.attrs guarda plumbing interno do pipeline de features (catálogo de
        # clusters/zonas de S/R, arrays numpy) — nunca deve ser persistido, e
        # to_parquet tenta serializar attrs como JSON, o que quebra com ndarray.
        df = df.copy()
        df.attrs = {}
    # Compacta ANTES de gravar (2026-09-06, achado 04) por dois motivos:
    # (1) o Parquet sai menor, guardando as 8 colunas de rótulo como dicionário
    #     — o mesmo que `tamanho_candle`/`dp_qualidade` já faziam;
    # (2) **de propósito, o DataFrame de quem chamou também fica compacto.**
    #     Sem isso o ganho evaporava em 30 s: `run_backtest.
    #     atualizar_incremental_silencioso` recalcula as features (e
    #     `features.py` reescreve essas colunas como `object`) e devolve esse
    #     mesmo df pro `estado['bases']` do `dashboard.py`, que segura a base
    #     em memória pra sempre. Converter só na leitura cobria o boot e mais
    #     nada. Efeito colateral benigno e verificado: o conteúdo é idêntico
    #     (0 de 51 colunas divergentes rodando o pipeline inteiro nos dois).
    df = _compactar_categoricas(df)
    _salvar_parquet_atomico(caminho, df)
    print(f"[persistencia] {ativo}: {len(df)} candles salvos em {caminho}")


# Colunas de texto do candle que são, na prática, um punhado de rótulos
# repetidos milhões de vezes (2026-09-06, achado 04 da varredura de
# performance). Medido nas 6 bases reais: `estado['bases']` do `dashboard.py`
# ocupava **541 MB**, e estas 8 colunas respondiam por ~69% disso — todas com
# no MÁXIMO 7 valores distintos, e três delas (`fonte`, `janela_pregao`,
# `sessao`) com UM valor só em algumas bases. Como `category`: 541 -> 181 MB.
#
# SINCERIDADE SOBRE O QUE ISSO RESOLVE: medi o antes/depois ao vivo e a
# LATÊNCIA não mudou — a lentidão era o achado 01 (MT5 congelando o processo).
# Isto vale por footprint, num PC com 15,4 GB e ~2 GB livres, não como
# aceleração. Não espere ganho de tempo daqui.
#
# Por que é seguro (auditado antes de aplicar): as 8 colunas só recebem
# atribuição de COLUNA INTEIRA (`df['col'] = ...` em `features.py`,
# `csv_loader`, `mt5_loader`, `dukascopy_loader`, `merge_fontes`), que
# substitui a coluna e o dtype junto. Não há nenhum `df.loc[mask,'col'] = x`
# parcial, que é o que estouraria com um valor fora do conjunto de
# categorias; nem `groupby` nessas colunas (que mudaria semântica com
# `observed=False`); nem uso de `.str`.
_COLUNAS_CATEGORICAS_CANDLE = (
    'sessao', 'janela_pregao', 'tipo_candle', 'fonte',
    'fase_tendencia', 'dia_semana', 'saude_tendencia', 'estado_tendencia',
)

# Teto de segurança: se uma coluna vier com MUITO valor distinto, `category`
# deixa de compensar (guarda os rótulos + os códigos) e provavelmente não é
# mais um rótulo, e sim texto livre — nesse caso deixa como está.
_MAX_CATEGORIAS = 64


def _compactar_categoricas(df: pd.DataFrame) -> pd.DataFrame:
    """Converte as colunas de rótulo do candle pra `category`. Best-effort:
    qualquer coluna que não exista, não seja `object` ou estoure o teto fica
    exatamente como estava — isto NUNCA pode ser motivo de uma base não
    carregar."""
    for col in _COLUNAS_CATEGORICAS_CANDLE:
        try:
            if col not in df.columns or df[col].dtype != object:
                continue
            if df[col].nunique(dropna=True) <= _MAX_CATEGORIAS:
                df[col] = df[col].astype('category')
        except Exception:
            continue
    return df


def carregar_candles(ativo: str) -> pd.DataFrame | None:
    """Carrega a série de candles salva. Retorna None se ainda não existir.

    O aviso é PERIÓDICO desde 2026-09-06 (achado 05 da varredura): esta
    função é chamada por ativo a cada ciclo de 30 s de
    `dashboard.carregar_bases`, e as 4 linhas somavam **101.276** no
    `dashboard_stdout.log` (WDO 30.434, WIN 30.280, EURUSD e XAUUSD 20.281
    cada). Note que salvar continua imprimindo sempre: escrita é evento,
    leitura de rotina não é.
    """
    caminho = _caminho_candles(ativo)
    if not caminho.exists():
        return None
    df = pd.read_parquet(caminho)
    df = _compactar_categoricas(df)
    log_execucao.imprimir_periodico(
        f'persistencia.carregar_candles.{ativo}',
        f"[persistencia] {ativo}: {len(df)} candles carregados de {caminho}")
    return df


def salvar_metadata(ativo: str, metadata: dict):
    """
    Salva metadados da última atualização: data/hora do merge, última
    data coberta, contrato usado, etc. Usado pela atualização incremental
    para saber de onde continuar.
    """
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    caminho = _caminho_metadata(ativo)
    df_meta = pd.DataFrame([metadata])
    _salvar_parquet_atomico(caminho, df_meta)
    print(f"[persistencia] {ativo}: metadata salva em {caminho}")


def carregar_metadata(ativo: str) -> dict | None:
    """Carrega os metadados salvos. Retorna None se não existir."""
    caminho = _caminho_metadata(ativo)
    if not caminho.exists():
        return None
    df_meta = pd.read_parquet(caminho)
    return df_meta.iloc[0].to_dict()


def salvar_checkpoint(ativo: str, df_parcial: pd.DataFrame):
    """
    Salva um checkpoint PARCIAL durante processamento pesado (ex: cálculo
    de delta sobre 2 anos de candles). Usado para nunca perder trabalho se
    o processo travar ou for interrompido no meio — não é a base final,
    é um ponto de recuperação intermediário.
    """
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    caminho = cfg.PASTA_BASE_PROCESSADA / f"{ativo}_checkpoint.parquet"
    _salvar_parquet_atomico(caminho, df_parcial)


def carregar_checkpoint(ativo: str) -> pd.DataFrame | None:
    """Carrega um checkpoint parcial salvo, se existir."""
    caminho = cfg.PASTA_BASE_PROCESSADA / f"{ativo}_checkpoint.parquet"
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def limpar_checkpoint(ativo: str):
    """Remove o checkpoint após o processamento ter sido concluído com sucesso."""
    caminho = cfg.PASTA_BASE_PROCESSADA / f"{ativo}_checkpoint.parquet"
    if caminho.exists():
        caminho.unlink()


def base_existe(ativo: str) -> bool:
    """Checa se já existe base processada salva para o ativo."""
    return _caminho_candles(ativo).exists()


# -----------------------------------------------------------------------------
# DIÁRIO DE TRADE
# -----------------------------------------------------------------------------
# Mesmo padrão de gateway único usado para candles acima, mas com um arquivo
# de lock PRÓPRIO — escrita do diário (disparada por clique do usuário) nunca
# deve esperar/ser bloqueada pela trava de atualização de candle, e vice-versa.

def _caminho_diario() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_trades.parquet"


def _caminho_diario_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.diario.lock'


@contextmanager
def lock_diario(tentativas: int = 1, espera_segundos: float = 0.15):
    """
    Mesmo mecanismo de `lock_atualizacao()` (criação atômica via O_EXCL),
    trava separada. Uso: `with persistencia.lock_diario() as adquirida: if
    adquirida: ...` — se ocupada, quem chama decide como reagir (aqui, ao
    contrário do update de candle, a escrita foi disparada por um clique do
    usuário, então o chamador deve mostrar um erro/retry visível, não pular
    em silêncio).

    `tentativas`/`espera_segundos`: mesma adição que `lock_posicoes_abertas`
    ganhou em 2026-07-20 (ver lá o achado). Escritas disparadas por clique
    (`atualizar_trade`, pela edição no Histórico) pedem algumas tentativas
    com espera curta antes de desistir; o default segue `tentativas=1` pra
    não mudar o comportamento de nenhum chamador existente.
    """
    caminho = _caminho_diario_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    fd = None
    for tentativa in range(max(1, tentativas)):
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):
            if tentativa + 1 >= max(1, tentativas):
                yield False
                return
            time.sleep(espera_segundos)
    os.close(fd)

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


# Cache por mtime (não TTL cego) — bug real 2026-08-15 (hard test de
# performance, DEPOIS corrigido no mesmo dia por um teste real que
# pegou): `carregar_diario()` é chamado por `diario_trade.listar_trades()`,
# que tem 16 call-sites internos — um único render de "Estratégias"/
# "Histórico" relê o parquet do disco 2-6x. A 1ª versão disto usava TTL
# cego (2s) invalidado só por `salvar_diario` — quebrou de verdade
# `testes/teste_duplicacao.py`: o padrão sancionado de teste deste projeto
# (`reset()`, ver CLAUDE.md "Testing conventions") apaga o parquet de
# scratch DIRETO (`f.unlink()`), contornando `salvar_diario` por completo,
# e o cache continuava servindo o df antigo por até 2s depois do arquivo
# já não existir mais — vazando trade de um cenário de teste pro
# seguinte. Corrigido comparando `stat().st_mtime` do arquivo a cada
# chamada (um `stat()` é muito mais barato que reler+reparsear o parquet,
# mas sempre reflete a verdade do disco na hora — nunca fica cego a uma
# escrita/remoção feita por fora de `salvar_diario`, seja em teste ou em
# produção).
_cache_diario: tuple[float, pd.DataFrame] | None = None  # (mtime, df)


def salvar_diario(df: pd.DataFrame):
    """Salva a tabela completa do diário de trades (uma operação = uma linha)."""
    global _cache_diario
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_diario(), df)
    _cache_diario = None
    print(f"[persistencia] diário: {len(df)} trades salvos em {_caminho_diario()}")


def carregar_diario() -> pd.DataFrame | None:
    """Carrega a tabela do diário. Retorna None se ainda não existir (antes da 1ª migração/trade).

    IMPORTANTE: vários chamadores fazem `df = carregar_diario()` e depois
    mutam esse `df` IN-PLACE (`df.at[idx, 'campo'] = valor`, ex:
    `atualizar_trade`/correção de ativo pendente) antes de salvar de
    volta. Sem o `.copy()` abaixo, todo chamador dentro da mesma janela de
    cache receberia o MESMO objeto DataFrame — uma mutação in-place de um
    chamador vazaria pros demais (inclusive leitores concorrentes fora da
    trava de escrita) e podia corromper leitura/gravação real do diário.
    Sempre devolve uma cópia independente; o cache guarda só o original
    intocado."""
    global _cache_diario
    caminho = _caminho_diario()
    if not caminho.exists():
        _cache_diario = None
        return None
    mtime = caminho.stat().st_mtime
    if _cache_diario is not None and _cache_diario[0] == mtime:
        return _cache_diario[1].copy()
    df = _ler_parquet_resiliente(caminho)
    print(f"[persistencia] diário: {len(df)} trades carregados de {caminho}")
    _cache_diario = (mtime, df)
    return df.copy()


def _caminho_reconciliacao() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_reconciliacao.parquet"


def salvar_reconciliacao(df: pd.DataFrame):
    """
    Salva a tabela de reconciliação MT5×diário — tabela separada da
    principal (não colunas extras em `diario_trades.parquet`) pra manter o
    log de trades append-only/imutável; reconciliação é recomputável a
    qualquer momento, não histórico do próprio trade.
    """
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_reconciliacao(), df)
    print(f"[persistencia] reconciliação: {len(df)} linhas salvas em {_caminho_reconciliacao()}")


def carregar_reconciliacao() -> pd.DataFrame | None:
    """Carrega a tabela de reconciliação salva. Retorna None se ainda não existir."""
    caminho = _caminho_reconciliacao()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_aderencia_tracados() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_aderencia_tracados.parquet"


def salvar_aderencia_tracados(df: pd.DataFrame):
    """
    Salva a tabela de aderência aos traçados (nível marcado à mão × traçados
    ativos no snapshot do motor) — tabela separada da principal, mesmo
    motivo de `salvar_reconciliacao`: recomputável a qualquer momento, não
    histórico imutável do próprio trade. Substitui `salvar_aderencia_sr`
    (2026-07-21, Fase 3.2 — motor automático de S/R desativado)."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_aderencia_tracados(), df)
    print(f"[persistencia] aderência aos traçados: {len(df)} linhas salvas em {_caminho_aderencia_tracados()}")


def carregar_aderencia_tracados() -> pd.DataFrame | None:
    """Carrega a tabela de aderência aos traçados salva. Retorna None se
    ainda não existir."""
    caminho = _caminho_aderencia_tracados()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_log_recalibracao() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "aprendizagem_log_recalibracao.parquet"


def salvar_log_recalibracao(entrada: dict):
    """Acrescenta 1 registro ao log de recalibração do Modo Aprendizagem
    (`aprendizagem.rodar_recalibracao`) — APPEND-ONLY, nunca sobrescreve:
    diferente de `salvar_aderencia_tracados`/`salvar_reconciliacao`
    (caches recomputáveis, sempre a versão mais recente vence), este é uma
    trilha de AUDITORIA — cada rodada precisa continuar visível depois,
    mesmo que a próxima rodada mude de opinião."""
    caminho = _caminho_log_recalibracao()
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    linha = pd.DataFrame([{
        'timestamp': entrada.get('timestamp'),
        'modo_aprendizagem_ativo': entrada.get('modo_aprendizagem_ativo'),
        'status': entrada.get('status'),
        'n_amostras': entrada.get('n_amostras'),
        'por_postura_json': json.dumps(entrada.get('por_postura', {}), ensure_ascii=False),
        'sugestoes_json': json.dumps(entrada.get('sugestoes', []), ensure_ascii=False),
    }])
    if caminho.exists():
        existente = pd.read_parquet(caminho)
        linha = pd.concat([existente, linha], ignore_index=True)
    _salvar_parquet_atomico(caminho, linha)
    print(f"[persistencia] log de recalibração: +1 linha ({len(linha)} total) em {caminho}")


def carregar_log_recalibracao() -> pd.DataFrame | None:
    """Carrega o log de recalibração (histórico completo, todas as
    rodadas). Retorna None se `rodar_recalibracao` nunca rodou ainda."""
    caminho = _caminho_log_recalibracao()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# SUGESTÕES ESTRUTURAIS (Modo Aprendizagem, Fase 3.4, 2026-07-21) — qualquer
# achado que NÃO seja "mover um número dentro de um limite" (ver
# cfg.AJUSTE_FINO_ALLOWLIST) vira uma entrada aqui, pra eu (Claude Code)
# implementar manualmente numa sessão futura — nunca virou código sozinho.
# Mesma trava+escrita atômica de `tracados` (tabela pequena, CRUD real —
# criar/listar/mudar status —, não um cache recomputável nem um log
# append-only puro).
# -----------------------------------------------------------------------------

def _caminho_sugestoes_estruturais() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "aprendizagem_sugestoes_estruturais.parquet"


def _caminho_sugestoes_estruturais_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.sugestoes_estruturais.lock'


@contextmanager
def lock_sugestoes_estruturais():
    """Mesmo mecanismo de `lock_tracados()` — colisão real é rara (uma
    sugestão nova por vez, criada por mim durante uma sessão, ou o status
    mudado manualmente por Jesué)."""
    caminho = _caminho_sugestoes_estruturais_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_sugestoes_estruturais(df: pd.DataFrame):
    """Salva a tabela de sugestões estruturais inteira — escrita atômica
    (mesmo motivo de `salvar_tracados`: nunca expor um arquivo parcial a
    um leitor concorrente, ex. o painel de Configurações lendo enquanto
    uma sugestão nova é adicionada)."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_sugestoes_estruturais(), df)


def carregar_sugestoes_estruturais() -> pd.DataFrame | None:
    """Carrega a tabela de sugestões estruturais. Retorna None se nenhuma
    foi registrada ainda."""
    caminho = _caminho_sugestoes_estruturais()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_padroes_comportamentais() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_padroes_comportamentais.parquet"


def salvar_padroes_comportamentais(df: pd.DataFrame):
    """
    Salva a tabela de padrões comportamentais detectados (revenge trading/
    tilt cascade) — tabela separada da principal, mesmo motivo de
    `salvar_reconciliacao`/`salvar_aderencia_sr`: recomputável a qualquer
    momento, não histórico imutável do próprio trade.
    """
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_padroes_comportamentais(), df)
    print(f"[persistencia] padrões comportamentais: {len(df)} linhas salvas em {_caminho_padroes_comportamentais()}")


def carregar_padroes_comportamentais() -> pd.DataFrame | None:
    """Carrega a tabela de padrões comportamentais salva. Retorna None se ainda não existir."""
    caminho = _caminho_padroes_comportamentais()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# ESTRATÉGIAS / CHECKLIST PRÉ-TRADE / GERENCIAMENTO DE RISCO / TAGS
# SETUP-ERRO / TAGS EMOCIONAIS / SESSÕES / JANELAS (cadastro editável, aba
# "Estratégias" — feedback diário.txt, 2026-07-11) — ao contrário das
# tabelas acima (recomputáveis a qualquer momento), estas são editadas
# diretamente pelo usuário (CRUD), então levam trava própria (mesmo padrão
# de `lock_diario`) — escrita disparada por clique, não por um ciclo
# automático, então quem chama deve mostrar erro/retry visível se ocupada.
# Uma trava só cobre todas as tabelas desta seção (mesma tela
# "Estratégias", nunca editadas concorrentemente por dois escritores). Os
# antigos "Presets R:R" (`diario_rr_presets.parquet`) foram substituídos
# pelo cadastro de Gerenciamento de Risco abaixo — o arquivo antigo fica
# intocado em disco, dado superado. Sessões/Janelas adicionadas em
# 2026-08-04 — substituem `cfg.JANELAS_PREGAO` (constante fixa) por
# catálogo editável, ver `diario_trade.listar_janelas`/`listar_sessoes`.

def _caminho_estrategias() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_estrategias.parquet"


def _caminho_checklist_pretrade() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_checklist_pretrade.parquet"


def _caminho_gerenciamento_risco() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_gerenciamento_risco.parquet"


def _caminho_tags_setup_erro() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_tags_setup_erro.parquet"


def _caminho_tags_emocionais() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_tags_emocionais.parquet"


def _caminho_estrategias_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.estrategias.lock'


@contextmanager
def lock_estrategias():
    """Mesmo mecanismo de `lock_diario()` (criação atômica via O_EXCL) —
    cobre as 3 tabelas de cadastro (estratégias, presets R:R, tags de
    setup/erro), editadas na mesma tela."""
    caminho = _caminho_estrategias_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_estrategias(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_estrategias(), df)


def carregar_estrategias() -> pd.DataFrame | None:
    caminho = _caminho_estrategias()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_checklist_pretrade(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_checklist_pretrade(), df)


def carregar_checklist_pretrade() -> pd.DataFrame | None:
    caminho = _caminho_checklist_pretrade()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_gerenciamento_risco(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_gerenciamento_risco(), df)


def carregar_gerenciamento_risco() -> pd.DataFrame | None:
    caminho = _caminho_gerenciamento_risco()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_tags_setup_erro(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_tags_setup_erro(), df)


def carregar_tags_setup_erro() -> pd.DataFrame | None:
    caminho = _caminho_tags_setup_erro()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_tags_emocionais(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_tags_emocionais(), df)


def carregar_tags_emocionais() -> pd.DataFrame | None:
    caminho = _caminho_tags_emocionais()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_sessoes() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_sessoes.parquet"


def _caminho_janelas() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_janelas.parquet"


def salvar_sessoes(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_sessoes(), df)


def carregar_sessoes() -> pd.DataFrame | None:
    caminho = _caminho_sessoes()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_janelas(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_janelas(), df)


def carregar_janelas() -> pd.DataFrame | None:
    caminho = _caminho_janelas()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# ATIVOS / CONTAS / CARTEIRAS (Gerenciamento de Contas e Carteiras,
# 2026-08-14) — substitui o cadastro hardcoded de `config_backtest.py`
# (`ATIVOS_DIARIO`, `VALOR_PONTO`, `CONTA_NINJATRADER` etc., que viram só
# "seed default" pro primeiro uso, nunca apagados — ver `contas_ativos.py`)
# por 3 catálogos editáveis. Duas travas, não uma só:
# - `lock_ativos()` é PRÓPRIA (não reaproveita `lock_estrategias()`) porque
#   Ativos é escrito tanto por humano (CRUD na tela nova) quanto por
#   thread de sync em background (auto-descoberta ao vivo) — dividir a
#   trava com a tela de Estratégias criaria contenção sem necessidade
#   (um clique em Estratégias esperando uma thread de sync terminar).
# - `lock_contas()` também é própria, e Carteiras COMPARTILHA essa trava
#   com Contas (mesma tela, mesmo humano editando os dois juntos — mesmo
#   espírito de Sessão/Janela dividindo `lock_estrategias()`).
# -----------------------------------------------------------------------------

def _caminho_ativos() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_ativos.parquet"


def _caminho_ativos_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.ativos.lock'


@contextmanager
def lock_ativos():
    """Mesmo mecanismo de `lock_estrategias()` (criação atômica via
    O_EXCL) — trava PRÓPRIA, não compartilhada, porque o catálogo de
    Ativos tem 2 escritores (humano via CRUD + thread de sync em
    background via auto-descoberta), diferente de Estratégias/Sessões/
    Janelas (só humano, mesma tela)."""
    caminho = _caminho_ativos_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_ativos(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_ativos(), df)


def carregar_ativos() -> pd.DataFrame | None:
    caminho = _caminho_ativos()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_contas() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_contas.parquet"


def _caminho_carteiras() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_carteiras.parquet"


def _caminho_contas_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.contas.lock'


@contextmanager
def lock_contas():
    """Mesmo mecanismo de `lock_estrategias()` — cobre Contas E Carteiras
    (mesma tela nova "Contas & Carteiras", editadas pelo mesmo humano,
    mesmo espírito de Sessão/Janela dividindo uma trava só)."""
    caminho = _caminho_contas_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_contas(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_contas(), df)


def carregar_contas() -> pd.DataFrame | None:
    caminho = _caminho_contas()
    if not caminho.exists():
        return None
    return _ler_parquet_resiliente(caminho)


def salvar_carteiras(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_carteiras(), df)


def carregar_carteiras() -> pd.DataFrame | None:
    caminho = _caminho_carteiras()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# POSIÇÕES ABERTAS (rascunho ao vivo do Diário) — ver plano em
# C:\Users\jesue\.claude\plans\analise-o-bloco-de-glimmering-marble.md
# -----------------------------------------------------------------------------
# Tabela SEPARADA de `diario_trades.parquet` (que continua append-only/
# imutável) — aqui uma linha = 1 posição atualmente aberta ou recém-fechada
# aguardando confirmação, escrita tanto pelo dashboard principal (campos
# vindos do MT5, a cada ciclo de sincronização) quanto pelo processo do
# Diário (notas/tags/imagens do usuário, enquanto ele acompanha a operação)
# — dois escritores diferentes, por isso a trava própria e a escrita
# atômica (`_salvar_parquet_atomico`) desde o primeiro dia, diferente de
# `salvar_diario` (que hoje tem um único escritor por vez).

def _caminho_posicoes_abertas() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "posicoes_abertas.parquet"


def _caminho_posicoes_abertas_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.posicoes_abertas.lock'


@contextmanager
def lock_posicoes_abertas(tentativas: int = 1, espera_segundos: float = 0.15):
    """
    Mesmo mecanismo de `lock_atualizacao()`/`lock_diario()` (criação atômica
    via O_EXCL). Uso: `with persistencia.lock_posicoes_abertas() as adquirida:
    if adquirida: ...`. O sync automático (dashboard principal, a cada poucos
    segundos) deve pular o ciclo em silêncio se ocupado — usa o default
    (`tentativas=1`, sem espera), igual de sempre.

    `tentativas`/`espera_segundos`: ações do usuário (salvar campo, colar
    print, finalizar) devem pedir algumas tentativas com espera curta antes
    de desistir. Achado real 2026-07-20: o auto-save contínuo (cada campo
    salva sozinho, ver `atualizar_rascunho`) aumentou muito a frequência de
    disputa por esta trava contra o ciclo de sync (que roda a cada poucos
    segundos) — sem nenhuma espera, isso virava "⚠ Ocupado — tente de novo"
    com frequência real, inclusive no clique de "Finalizar e gravar no
    Diário" (que parecia "não fazer nada" — na verdade estava sendo
    recusado na hora por essa disputa)."""
    caminho = _caminho_posicoes_abertas_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    fd = None
    for tentativa in range(max(1, tentativas)):
        try:
            fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):
            if tentativa + 1 >= max(1, tentativas):
                yield False
                return
            time.sleep(espera_segundos)
    os.close(fd)

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def _com_conta_padrao(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """Shim de migração (2026-08-04, integração cTrader) — todo parquet de
    posição/trade salvo antes da coluna `conta` existir (só havia MT5)
    não tem essa coluna. Preenche com `"MT5"` na LEITURA, sem reescrever o
    arquivo sozinho (o próximo save natural já grava a coluna de verdade).
    Usado por `carregar_posicoes_abertas`/`carregar_tickets_finalizados`/
    `carregar_tickets_ignorados`/`carregar_ordens_pendentes` — as 4 tabelas
    onde `id_posicao`/ticket passa a ser escopado por `(conta, id)` em vez
    de globalmente único (ver diario_trade.py)."""
    if df is None or 'conta' in df.columns:
        return df
    df = df.copy()
    df['conta'] = 'MT5'
    return df


def salvar_posicoes_abertas(df: pd.DataFrame):
    """Salva a tabela de posições abertas/rascunhos — escrita atômica
    (dois escritores possíveis, ver comentário da seção)."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_posicoes_abertas(), _com_conta_padrao(df))


def carregar_posicoes_abertas() -> pd.DataFrame | None:
    """Carrega a tabela de posições abertas/rascunhos. Retorna None se
    ainda não existir (nenhuma posição foi sincronizada ainda)."""
    caminho = _caminho_posicoes_abertas()
    if not caminho.exists():
        return None
    return _com_colunas_novas_posicao(_com_conta_padrao(_ler_parquet_resiliente(caminho)))


# Colunas acrescentadas a `COLUNAS_POSICOES_ABERTAS` DEPOIS que já existia
# parquet de produção — precisam nascer na LEITURA, senão todo consumidor
# que faz `df[COLUNAS_POSICOES_ABERTAS]` quebra com KeyError até o arquivo
# ser reescrito (o que nunca acontece, porque o próprio save quebra antes).
# Mesmo espírito de `_com_conta_padrao`, mas genérico. Bug real 2026-08-24:
# adicionei `flat_confirmado_desde` e os 3 syncs (MT5/cTrader/NinjaTrader)
# passaram a levantar KeyError a cada ciclo contra o parquet real — não
# apareceu em teste porque todo teste semeia DataFrame novo já com a coluna.
_COLUNAS_POSICAO_MIGRADAS = ('flat_confirmado_desde',)


def _com_colunas_novas_posicao(df: pd.DataFrame | None) -> pd.DataFrame | None:
    if df is None:
        return df
    faltando = [c for c in _COLUNAS_POSICAO_MIGRADAS if c not in df.columns]
    if not faltando:
        return df
    df = df.copy()
    for coluna in faltando:
        df[coluna] = None
    return df


# -----------------------------------------------------------------------------
# STATUS DE CONEXÃO — DEPRECIADO (2026-08-14, Fase 7 do Gerenciamento de
# Contas e Carteiras). Os 3 arquivos por-corretora abaixo (MT5/cTrader/
# NinjaTrader) foram substituídos por `diario_status_conexao.parquet`
# (1 linha por `conta_id`, ver `salvar_status_conexao_conta`/
# `carregar_status_conexao_conta` mais abaixo) — generaliza pra N contas
# em vez de 3 corretoras hardcoded. Estas 3 funções ficam no código SEM
# USO (nenhum call site em `dashboard.py`/`diario_app_classico.py` a
# partir desta fase), nunca apagadas de cara — mesmo tratamento que
# `JANELAS_PREGAO` recebeu quando virou catálogo editável.
#
# STATUS DE CONEXÃO MT5 — cabeçalho de conexão em Posição (Playbook,
# 2026-08-03). Quem fala com o MT5 ao vivo é SÓ a thread de fundo do
# dashboard.py (processo PAI, ver `carregar_bases`) — o processo FILHO
# (`diario_app_classico.py`, onde Posição realmente vive) nunca conecta no
# MT5 diretamente, mesmo padrão já usado por `posicoes_abertas.parquet`
# (pai escreve, filho só lê). 1 linha só, sem trava dedicada: um único
# escritor (a mesma thread que já escreve `contrato_win`/`contrato_wdo` em
# memória), leituras são só `pd.read_parquet` tolerante a arquivo ausente.
def _caminho_status_conexao() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "status_conexao_mt5.parquet"


def salvar_status_conexao(dados: dict):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame([dados])
    _salvar_parquet_atomico(_caminho_status_conexao(), df)


def carregar_status_conexao() -> dict | None:
    caminho = _caminho_status_conexao()
    if not caminho.exists():
        return None
    try:
        df = pd.read_parquet(caminho)
    except Exception:
        return None
    return df.iloc[0].to_dict() if not df.empty else None


# -----------------------------------------------------------------------------
# STATUS DE CONEXÃO cTrader — mesmo padrão exato da MT5 acima (Fase 3,
# 2026-08-11), só arquivo/escritor diferentes: quem escreve aqui é a thread
# do Twisted (`_ClientePersistente` em ctrader_openapi_loader.py, dentro de
# dashboard.py) via `ao_receber_status`, também único escritor.
def _caminho_status_conexao_ctrader() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "status_conexao_ctrader.parquet"


def salvar_status_conexao_ctrader(dados: dict):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame([dados])
    _salvar_parquet_atomico(_caminho_status_conexao_ctrader(), df)


def carregar_status_conexao_ctrader() -> dict | None:
    caminho = _caminho_status_conexao_ctrader()
    if not caminho.exists():
        return None
    try:
        df = pd.read_parquet(caminho)
    except Exception:
        return None
    return df.iloc[0].to_dict() if not df.empty else None


# -----------------------------------------------------------------------------
# STATUS DE CONEXÃO NinjaTrader — mesmo padrão exato de MT5/cTrader acima
# (integração NinjaTrader, treino Apex, 2026-08-12). Único escritor: a
# thread de sync ao vivo em dashboard.py.
def _caminho_status_conexao_ninjatrader() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "status_conexao_ninjatrader.parquet"


def salvar_status_conexao_ninjatrader(dados: dict):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame([dados])
    _salvar_parquet_atomico(_caminho_status_conexao_ninjatrader(), df)


def carregar_status_conexao_ninjatrader() -> dict | None:
    caminho = _caminho_status_conexao_ninjatrader()
    if not caminho.exists():
        return None
    try:
        df = pd.read_parquet(caminho)
    except Exception:
        return None
    return df.iloc[0].to_dict() if not df.empty else None


# -----------------------------------------------------------------------------
# STATUS DE CONEXÃO POR CONTA (2026-08-14, Fase 7) — substitui os 3
# arquivos por-corretora acima. 1 linha por `conta_id` (`contas_ativos.py`
# catálogo), não mais 1 arquivo por corretora — pronto pra N contas sem
# precisar de código novo quando uma 2ª conta da mesma corretora existir
# (ex: cTrader Demo além de Real).
#
# DIFERENÇA IMPORTANTE em relação ao padrão antigo: os 3 arquivos velhos
# tinham garantidamente 1 único escritor cada (era esse isolamento que
# dispensava trava dedicada). Aqui, MT5/cTrader/NinjaTrader escrevem no
# MESMO arquivo agora — sem lock, um ciclo de escrita concorrente
# (ex: MT5 e cTrader gravando quase ao mesmo tempo) poderia perder a
# atualização de um dos dois (read-modify-write sem serialização). Por
# isso ganha trava própria (`lock_status_conexao`, mesmo mecanismo O_EXCL
# de `lock_contas()`/`lock_estrategias()`) — diferente dos 3 arquivos
# antigos, que nunca precisaram de uma.
COLUNAS_STATUS_CONEXAO_CONTAS = [
    "conta_id", "conectado", "status", "latencia_ms", "login", "servidor",
    "saldo", "patrimonio", "margem_livre", "moeda", "atualizado_em",
]


def _caminho_status_conexao_contas() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_status_conexao.parquet"


def _caminho_status_conexao_contas_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.status_conexao.lock'


@contextmanager
def lock_status_conexao():
    """Mesmo mecanismo O_EXCL de `lock_contas()`/`lock_estrategias()` —
    necessário aqui porque, ao contrário dos 3 arquivos antigos (1
    escritor cada), N threads de sync diferentes (MT5/cTrader/
    NinjaTrader, cada uma na sua própria cadência) agora escrevem no
    MESMO arquivo."""
    caminho = _caminho_status_conexao_contas_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_status_conexao_conta(conta_id: int, dados: dict) -> bool:
    """Upsert por `conta_id` — substitui a linha existente dessa conta (se
    houver), preserva as de todas as outras. Retorna `False` se não
    conseguiu a trava (chamador decide se tenta de novo no próximo ciclo
    ou só ignora — mesmo espírito de tolerância a colisão já usado em
    `lock_posicoes_abertas`)."""
    with lock_status_conexao() as adquirida:
        if not adquirida:
            return False
        cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
        caminho = _caminho_status_conexao_contas()
        try:
            df = pd.read_parquet(caminho) if caminho.exists() else pd.DataFrame(columns=COLUNAS_STATUS_CONEXAO_CONTAS)
        except Exception:
            df = pd.DataFrame(columns=COLUNAS_STATUS_CONEXAO_CONTAS)
        df = df[df["conta_id"] != conta_id]
        linha = {**dados, "conta_id": conta_id}
        # `login` é numérico pra MT5/cTrader mas string pra NinjaTrader
        # (nome da conta, ex: "Sim101") — mesmo formato misto já
        # documentado no BUG REAL 2026-08-13 de `_pill_e_linhas_corretora`
        # (diario_app_classico.py). Ali era só um `int()` cru quebrando a
        # UI; aqui é pior: com N corretoras escrevendo no MESMO arquivo
        # agora (diferente dos 3 arquivos isolados de antes), o pyarrow
        # recusa a escrita inteira se uma coluna já gravada como int
        # (por uma conta MT5) receber depois um valor string (de uma
        # conta NinjaTrader) — `ArrowInvalid: Could not convert ... with
        # type str`. Normaliza pra string (ou None) sempre, na escrita,
        # pra a coluna nunca ficar com tipo inconsistente entre linhas.
        if linha.get("login") is not None:
            linha["login"] = str(linha["login"])
        df = pd.concat([df, pd.DataFrame([linha])], ignore_index=True)
        _salvar_parquet_atomico(caminho, df.reindex(columns=COLUNAS_STATUS_CONEXAO_CONTAS))
        return True


def carregar_status_conexao_conta(conta_id: int) -> dict | None:
    caminho = _caminho_status_conexao_contas()
    if not caminho.exists():
        return None
    try:
        df = pd.read_parquet(caminho)
    except Exception:
        return None
    linha = df[df["conta_id"] == conta_id]
    return linha.iloc[0].to_dict() if not linha.empty else None


# -----------------------------------------------------------------------------
# TICKETS FINALIZADOS — "tumbas" de tickets MT5 que já viraram trade
# definitivo no Diário (bug real 2026-07-16: um par de hedge pode ser
# finalizado no Diário mas continuar aparecendo como ABERTO no MT5 por 1-2h
# até o BTG cruzar as 2 pernas via DEAL_ENTRY_OUT_BY — sem essa lista,
# `sincronizar_posicoes_abertas` redescobria o ticket como posição "nova" e
# a mesma operação virava pendente de novo, podendo ser finalizada em
# DUPLICIDADE se o usuário clicasse Finalizar outra vez). Ver
# `diario_trade._marcar_tickets_finalizados`/`_tickets_ja_finalizados`.
# -----------------------------------------------------------------------------

def _caminho_tickets_finalizados() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "tickets_finalizados.parquet"


def salvar_tickets_finalizados(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_tickets_finalizados(), _com_conta_padrao(df))


def carregar_tickets_finalizados() -> pd.DataFrame | None:
    caminho = _caminho_tickets_finalizados()
    if not caminho.exists():
        return None
    return _com_conta_padrao(pd.read_parquet(caminho))


# -----------------------------------------------------------------------------
# TICKETS IGNORADOS — operações reais do MT5 que o usuário decidiu que NÃO
# entram no Diário (2026-07-27). Diferente de `tickets_finalizados`: lá o
# ticket virou um trade; aqui ele nunca vai virar, por decisão explícita.
#
# Por que precisa existir: a reconciliação lê o MT5 e reporta como pendente
# toda operação real sem trade correspondente. Se o usuário conscientemente
# não quer aquela operação no Diário (ex: o relatório de performance da
# corretora, filtrado por carteira, não a considera parte da estratégia), sem
# esta lista ela reaparece como PENDENTE a cada ciclo, pra sempre — e a única
# forma de calar era registrá-la, ou seja, aceitar o que se queria recusar.
# Ver `diario_trade.ignorar_pendencia`/`_tickets_ignorados`.
# -----------------------------------------------------------------------------

def _caminho_tickets_ignorados() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "tickets_ignorados.parquet"


def salvar_tickets_ignorados(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_tickets_ignorados(), _com_conta_padrao(df))


def carregar_tickets_ignorados() -> pd.DataFrame | None:
    caminho = _caminho_tickets_ignorados()
    if not caminho.exists():
        return None
    return _com_conta_padrao(pd.read_parquet(caminho))


# -----------------------------------------------------------------------------
# ORDENS PENDENTES (ainda não executadas) — mesma seção "Posição" do Diário.
# Escritor único (o sync do dashboard principal, mesmo ciclo de
# `sincronizar_posicoes_abertas`) — sem lock dedicado, mesmo tratamento de
# `salvar_reconciliacao`/`salvar_aderencia_sr` (recomputada do zero a cada
# ciclo, nunca editada por múltiplos escritores). Escrita atômica mesmo
# assim, pra nunca expor um arquivo parcial a quem só lê (Diário).
# -----------------------------------------------------------------------------

def _caminho_ordens_pendentes() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "ordens_pendentes.parquet"


def salvar_ordens_pendentes(df: pd.DataFrame):
    """Salva a tabela de ordens pendentes (escrita atômica)."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_ordens_pendentes(), _com_conta_padrao(df))


def carregar_ordens_pendentes() -> pd.DataFrame | None:
    """Carrega a tabela de ordens pendentes. Retorna None se ainda não existir."""
    caminho = _caminho_ordens_pendentes()
    if not caminho.exists():
        return None
    return _com_conta_padrao(pd.read_parquet(caminho))


# -----------------------------------------------------------------------------
# EVENTOS DE ORDENS PENDENTES (2026-08-03, pedido do Jesué) — log APPEND-ONLY
# de criação/alteração de preço/remoção de ordens pendentes, detectado a cada
# ciclo de sincronização (comparando o snapshot novo com o anterior, ver
# `diario_trade.detectar_eventos_ordens_pendentes`/`sincronizar_ordens_
# pendentes`). Motivação: a conta do Jesué é hedging e não usa SL/TP nativo
# do MT5 (`sl`/`tp` sempre `None` em posições e ordens, confirmado
# empiricamente) — o único jeito de capturar "quando/como ele ajustou o
# stop/alvo" é observar as ordens pendentes (limitadas/stop) mudando de
# preço/sumindo/aparecendo ao longo do tempo. Nunca escreve retroativo — só
# alimenta a partir de agora, cada ciclo adiciona linhas novas, nunca reescreve
# as antigas. Mesmo escritor único do sync principal (sem lock dedicado,
# mesmo raciocínio de `salvar_ordens_pendentes` acima), escrita sempre
# atômica.
# -----------------------------------------------------------------------------

def _caminho_eventos_ordens() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "eventos_ordens_pendentes.parquet"


def salvar_eventos_ordens_append(df_novos_eventos: pd.DataFrame):
    """Acrescenta linhas ao log de eventos (nunca sobrescreve as antigas).
    Não faz nada se `df_novos_eventos` estiver vazio — evita reescrever o
    arquivo (e mexer no mtime) num ciclo sem nenhuma mudança real."""
    if df_novos_eventos is None or df_novos_eventos.empty:
        return
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    existente = carregar_eventos_ordens()
    combinado = (pd.concat([existente, df_novos_eventos], ignore_index=True)
                 if existente is not None and not existente.empty else df_novos_eventos)
    _salvar_parquet_atomico(_caminho_eventos_ordens(), combinado)


def carregar_eventos_ordens() -> pd.DataFrame | None:
    """Carrega o log de eventos de ordens pendentes. None se ainda não existir
    (nenhum evento registrado desde que este recurso foi ligado)."""
    caminho = _caminho_eventos_ordens()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# REAÇÃO DE PREÇO A EVENTO DO CALENDÁRIO (2026-08-07) — Indicador de
# Sentimento de Notícia, Bloco 1. Mesmo padrão exato de
# `salvar_eventos_ordens_append`/`carregar_eventos_ordens` acima (append-only,
# sem lock — single-writer, só `calendario_economico.py` escreve aqui).
# 1 linha por (data, tipo_evento, nome, ativo) com a reação de preço medida.
# -----------------------------------------------------------------------------

def _caminho_eventos_reacao() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "eventos_reacao.parquet"


def salvar_reacao_evento_append(df_novas_reacoes: pd.DataFrame):
    """Acrescenta linhas ao histórico de reação de preço a eventos (nunca
    sobrescreve as antigas — é a base de comparação histórica do
    Indicador de Sentimento). Não faz nada se vazio."""
    if df_novas_reacoes is None or df_novas_reacoes.empty:
        return
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    existente = carregar_eventos_reacao()
    combinado = (pd.concat([existente, df_novas_reacoes], ignore_index=True)
                 if existente is not None and not existente.empty else df_novas_reacoes)
    _salvar_parquet_atomico(_caminho_eventos_reacao(), combinado)


def carregar_eventos_reacao() -> pd.DataFrame | None:
    """Carrega o histórico de reação de preço a eventos. None se ainda não
    existir (nenhuma reação medida/backfillada ainda)."""
    caminho = _caminho_eventos_reacao()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# QUALIDADE DE EXECUÇÃO (2026-08-04) — companion table chaveada por
# `id_trade`, nunca escrita dentro de `diario_trades.parquet` diretamente
# (aditivo, sem risco pro arquivo principal do diário). Uma linha por trade
# real: quantos pontos o preço de entrada/saída ficou do melhor preço
# disponível nos 30s ao redor do fill, calculado a partir do tick real do
# MT5. `calculado_em` sempre presente mesmo quando o resultado é "não deu
# pra calcular" (tick indisponível pra aquele contrato/data) — marca a
# tentativa pra não ficar re-tentando pra sempre o mesmo trade antigo a
# cada ciclo de sync.
# -----------------------------------------------------------------------------

def _caminho_qualidade_execucao() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "qualidade_execucao.parquet"


def carregar_qualidade_execucao() -> pd.DataFrame | None:
    caminho = _caminho_qualidade_execucao()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_qualidade_execucao_upsert(df_novas: pd.DataFrame):
    """Upsert por `id_trade` — substitui a linha antiga do mesmo trade se
    houver (permite recalcular), soma as novas. Não faz nada se
    `df_novas` estiver vazio."""
    if df_novas is None or df_novas.empty:
        return
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    existente = carregar_qualidade_execucao()
    if existente is not None and not existente.empty:
        existente = existente[~existente["id_trade"].isin(df_novas["id_trade"])]
        combinado = pd.concat([existente, df_novas], ignore_index=True)
    else:
        combinado = df_novas
    _salvar_parquet_atomico(_caminho_qualidade_execucao(), combinado)


# -----------------------------------------------------------------------------
# CHECK-IN DIÁRIO / RODA DA VIDA (aba "Bem-Estar", Fase E — feedback
# diário.txt, 2026-07-11) — primeiras tabelas do projeto chaveadas por DATA
# em vez de `id_trade`/slug. Check-in é upsert (uma linha por dia, editável);
# Roda da Vida é append-only (cada registro é um retrato no tempo). As duas
# vivem na mesma tela, editadas por clique do usuário — uma trava só, mesmo
# padrão de `lock_estrategias` cobrindo várias tabelas da mesma aba.

def _caminho_checkin_diario() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_checkin.parquet"


def _caminho_roda_vida() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_roda_vida.parquet"


def _caminho_checkin_diario_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.checkin_diario.lock'


@contextmanager
def lock_checkin_diario():
    """Mesmo mecanismo de `lock_diario()`/`lock_estrategias()` (criação
    atômica via O_EXCL) — cobre check-in e Roda da Vida, editados na mesma
    aba "Bem-Estar"."""
    caminho = _caminho_checkin_diario_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_checkin_diario(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_checkin_diario(), df)


def carregar_checkin_diario() -> pd.DataFrame | None:
    caminho = _caminho_checkin_diario()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# CHECKLIST PRÉ-TRADE DIÁRIO (Playbook, 2026-08-02) — o "foi feito hoje?" do
# guarda-corpo de Posição. Mesmo formato de check-in: upsert por DATA, 1
# linha por dia. Trava própria (não reaproveita `lock_checkin_diario`) pra
# não gerar contenção entre saves de Bem-Estar e o guarda-corpo em Posição,
# que podem acontecer no mesmo instante em processos/abas diferentes.

def _caminho_checklist_pretrade_dia() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_checklist_pretrade_dia.parquet"


def _caminho_checklist_pretrade_dia_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.checklist_pretrade_dia.lock'


@contextmanager
def lock_checklist_pretrade_dia():
    """Mesmo mecanismo de `lock_checkin_diario()` (criação atômica via O_EXCL)."""
    caminho = _caminho_checklist_pretrade_dia_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_checklist_pretrade_dia(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_checklist_pretrade_dia(), df)


def carregar_checklist_pretrade_dia() -> pd.DataFrame | None:
    caminho = _caminho_checklist_pretrade_dia()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def _caminho_conquistas_dia() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "diario_conquistas_dia.parquet"


def _caminho_conquistas_dia_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.conquistas_dia.lock'


@contextmanager
def lock_conquistas_dia():
    """Mesmo mecanismo de `lock_checklist_pretrade_dia()` (criação atômica
    via O_EXCL) — log append-only de conquistas do plano (meta de ganho/
    prejuízo do dia, 2026-08-06), base pra gamificação futura."""
    caminho = _caminho_conquistas_dia_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_conquistas_dia(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_conquistas_dia(), df)


def carregar_conquistas_dia() -> pd.DataFrame | None:
    caminho = _caminho_conquistas_dia()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def salvar_roda_vida(df: pd.DataFrame):
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_roda_vida(), df)


def carregar_roda_vida() -> pd.DataFrame | None:
    caminho = _caminho_roda_vida()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# TRAÇADOS (níveis de S/R desenhados à mão no gráfico — aba/janela "Traçados",
# ver tracados.py) — dois escritores possíveis (o próprio dashboard, ação do
# usuário desenhando/arrastando/apagando; nunca simultâneo de fato, mas mesma
# cautela de `posicoes_abertas`) — trava própria + escrita atômica.
# -----------------------------------------------------------------------------

def _caminho_tracados() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / "tracados.parquet"


def _caminho_tracados_lock() -> Path:
    return cfg.PASTA_BASE_PROCESSADA / '.tracados.lock'


@contextmanager
def lock_tracados():
    """Mesmo mecanismo de `lock_posicoes_abertas()` (criação atômica via
    O_EXCL) — ação do usuário (criar/mover/apagar um traçado), deve
    mostrar erro/retry visível se ocupado, mas colisão real é rara (um
    usuário, uma aba por vez)."""
    caminho = _caminho_tracados_lock()
    caminho.parent.mkdir(parents=True, exist_ok=True)

    if caminho.exists():
        try:
            idade = time.time() - caminho.stat().st_mtime
        except FileNotFoundError:
            idade = 0
        if idade > _LOCK_STALE_SEGUNDOS:
            try:
                caminho.unlink()
            except FileNotFoundError:
                pass

    try:
        fd = os.open(caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except (FileExistsError, PermissionError):
        yield False
        return

    try:
        yield True
    finally:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass


def salvar_tracados(df: pd.DataFrame):
    """Salva a tabela de traçados — escrita atômica (mesmo motivo de
    `salvar_posicoes_abertas`: nunca expor um arquivo parcial a um leitor
    concorrente)."""
    cfg.PASTA_BASE_PROCESSADA.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(_caminho_tracados(), df)


def carregar_tracados() -> pd.DataFrame | None:
    """Carrega a tabela de traçados. Retorna None se ainda não existir
    (nenhum traçado foi criado ainda)."""
    caminho = _caminho_tracados()
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


# -----------------------------------------------------------------------------
# TICK HISTÓRICO — particionado por dia (protótipo de backtesting tick a tick)
# -----------------------------------------------------------------------------
# Diferente de `salvar_candles` (um arquivo monolítico regravado inteiro a
# cada update), tick é particionado UM ARQUIVO POR DIA DE PREGÃO — reescrever
# um monolito a cada atualização não escalaria no volume de tick (ver
# spec_prototipo_backtesting_tick.md, Parte 1). Um dia já FECHADO (qualquer
# dia antes de hoje) nunca muda, então `salvar_ticks_dia`/`ticks_dia_existe`
# continuam servindo o caso de bulk backfill sob demanda (`run_backtest.py
# --backfill-ticks`, ou o botão de Configurações que o substitui na UI).
#
# O dia de HOJE é diferente (Fase 2, 2026-08-11): `apensar_ticks_periodo`
# roda a cada ciclo de atualização incremental (MT5: dentro de
# `merge_fontes.atualizar_incremental`, a cada 30s; cTrader: drenando a fila
# de tick ao vivo em `dashboard._sincronizar_ctrader_background`) e MESCLA
# no arquivo do dia em vez de assumir imutabilidade — pra manter histórico
# de tick sempre fresco sozinho, do mesmo jeito que candle já faz, sem
# precisar de comando manual de terminal pro dia corrente. Como efeito
# colateral, isso também cobre catch-up automático depois do dashboard ficar
# dias fechado (mesma lógica de "desde a última atualização" que candle já
# usa) — só não alcança gaps fora da janela de retenção de tick de cada
# corretora.

def _caminho_ticks_dia(ativo: str, dia) -> Path:
    """`dia` aceita `datetime.date`, `datetime.datetime` ou string 'YYYY-MM-DD'."""
    if isinstance(dia, str):
        dia_str = dia
    else:
        dia_str = pd.Timestamp(dia).strftime('%Y-%m-%d')
    return cfg.PASTA_BASE_PROCESSADA / "ticks" / ativo / f"{dia_str}.parquet"


def salvar_ticks_dia(ativo: str, dia, df: pd.DataFrame):
    """Salva os ticks de UM dia de pregão. Escrita atômica — mesmo idioma de
    `_salvar_parquet_atomico` usado pelos candles."""
    caminho = _caminho_ticks_dia(ativo, dia)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    _salvar_parquet_atomico(caminho, df)
    print(f"[persistencia] {ativo} {caminho.stem}: {len(df)} ticks salvos em {caminho}")


def carregar_ticks_dia(ativo: str, dia) -> pd.DataFrame | None:
    """Carrega os ticks de um dia já salvo. Retorna None se aquele dia ainda
    não teve backfill (não é erro — só significa "ainda não buscado")."""
    caminho = _caminho_ticks_dia(ativo, dia)
    if not caminho.exists():
        return None
    return pd.read_parquet(caminho)


def ticks_dia_existe(ativo: str, dia) -> bool:
    """Checa se o dia já tem backfill de tick salvo, sem precisar carregar o arquivo."""
    return _caminho_ticks_dia(ativo, dia).exists()


# Guarda o read-modify-write de `apensar_ticks_periodo` contra corrida ENTRE
# THREADS do mesmo processo (ciclo MT5 de 30s e drenagem de tick cTrader
# rodam em threads diferentes, mas nunca deveriam bater no mesmo dia+ativo
# ao mesmo tempo na prática — trava aqui é barata e elimina a teoria).
# Não protege entre PROCESSOS (mesma limitação de sempre — só dashboard.py
# escreve tick, `diario_app_classico.py`/`dashboard_98.py` não).
_lock_apensar_ticks = threading.Lock()


def apensar_ticks_periodo(ativo: str, df_ticks: pd.DataFrame):
    """Mescla um lote de ticks (pode cobrir 1 ou vários dias, ex.: catch-up
    depois de dias fechado) nos arquivos por dia já existentes — usado pela
    captura ao vivo (Fase 2), NUNCA pelo bulk backfill sob demanda
    (`salvar_ticks_dia`, que segue assumindo escrita única). Sem efeito se
    `df_ticks` vier vazio/None. `df_ticks` precisa ter ao menos as colunas
    `datetime`/`price` (mesmo schema de `mt5_loader.buscar_ticks_periodo`);
    colunas extras (ex.: `bid`/`ask` da origem cTrader) são preservadas."""
    if df_ticks is None or df_ticks.empty:
        return
    with _lock_apensar_ticks:
        for dia, grupo in df_ticks.groupby(df_ticks['datetime'].dt.date):
            existente = carregar_ticks_dia(ativo, dia)
            if existente is not None and not existente.empty:
                combinado = pd.concat([existente, grupo], ignore_index=True)
            else:
                combinado = grupo.reset_index(drop=True)
            # dedup por (datetime, price), não só datetime — achado real
            # 2026-08-12: tick cTrader mescla bid+ask (2 streams
            # independentes, ver dashboard._drenar_ticks_ctrader/
            # ctrader_openapi_loader.backfill_tick_ctrader) e é comum os
            # 2 lados caírem no MESMO milissegundo com preços DIFERENTES
            # — dedup só por 'datetime' descartava um dos dois em
            # silêncio (~50% das linhas num teste real). 'price' diferente
            # é sinal de observação real diferente, não duplicata.
            combinado = (
                combinado.drop_duplicates(subset=['datetime', 'price'])
                .sort_values('datetime')
                .reset_index(drop=True)
            )
            caminho = _caminho_ticks_dia(ativo, dia)
            caminho.parent.mkdir(parents=True, exist_ok=True)
            _salvar_parquet_atomico(caminho, combinado)
            # Periódico (2026-09-06, achado 05): é o caminho do tick AO VIVO,
            # chamado a cada flush do `ctrader_sync_worker` (30 s desde o
            # achado 03) por ativo — o backfill histórico passa por aqui
            # também. Eram 7.711 linhas só de US100 no `dashboard_stdout.log`,
            # com o mesmo formato repetido pra cada símbolo da corretora.
            log_execucao.imprimir_periodico(
                f'persistencia.apensar_ticks.{ativo}',
                f"[persistencia] {ativo} {caminho.stem}: +{len(grupo)} ticks "
                f"(total agora: {len(combinado)})")
