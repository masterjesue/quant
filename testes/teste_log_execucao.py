"""Testes de `log_execucao` — achado 05 da varredura de performance, 2026-09-06.

O risco desta mudanca nao e' "o log rotaciona?" — e' **calar coisa demais**.
O log tinha 432 MB porque repetia; o valor dele esta nas ocorrencias UNICAS
que estavam soterradas (foi assim que o contrato vencido WINQ26 passou 9.983
vezes sem ninguem ver). Entao a maior parte dos casos aqui e' negativa: prova
que um evento NOVO continua saindo na hora.

O outro risco e' o `EscritorRotativo` derrubar um processo. Ele substitui
`sys.stdout`/`sys.stderr` de um processo que roda por dias com dezenas de
threads de fundo — e o `CLAUDE.md` registra um incidente real de `print()`
matando thread de fundo em silencio. Por isso os casos de falha de escrita e
de rename bloqueado.
"""
import io
import logging
import shutil
import sys
import time
import warnings
from pathlib import Path

SCRATCH = Path(__file__).parent / "_scratch_log"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import log_execucao  # noqa: E402

falhas = []


def checar(nome, ok, detalhe=""):
    print(("  PASS  " if ok else "  FALHA ") + nome + ("" if ok else "  " + str(detalhe)))
    if not ok:
        falhas.append(nome)


# =============================================================================
print("\n== 1. EscritorRotativo: rotacao por tamanho ==")
# =============================================================================

alvo = SCRATCH / "rot.log"
esc = log_execucao.EscritorRotativo(alvo, tamanho_max_bytes=200, backups=2)

esc.write("a" * 150 + "\n")
checar("abaixo do teto nao rotaciona", not (SCRATCH / "rot.log.1").exists())

esc.write("b" * 100 + "\n")   # passa de 200 -> rotaciona
checar("passou do teto: criou o .1", (SCRATCH / "rot.log.1").exists())
checar("arquivo corrente reabriu vazio", alvo.stat().st_size == 0,
       alvo.stat().st_size)
checar("o .1 guarda o conteudo antigo",
       (SCRATCH / "rot.log.1").read_text(encoding="utf-8").startswith("a" * 150))

esc.write("c" * 250 + "\n")
esc.write("d" * 250 + "\n")
checar("segunda rotacao: existe .2", (SCRATCH / "rot.log.2").exists())
checar("teto de backups respeitado (nao cria .3)",
       not (SCRATCH / "rot.log.3").exists())
# O conteudo mais antigo (o 'a') foi empurrado ate o .2 e o proximo ciclo o descarta.
checar("o mais velho e' descartado, nao acumulado",
       len(list(SCRATCH.glob("rot.log*"))) == 3,
       sorted(p.name for p in SCRATCH.glob("rot.log*")))
esc.close()


# =============================================================================
print("\n== 2. EscritorRotativo: nunca levanta pro chamador ==")
# =============================================================================
# Este e' o caso que protege as threads de fundo. Um `print()` que estoura
# mata a thread em silencio (incidente real registrado no CLAUDE.md).

alvo2 = SCRATCH / "quebrado.log"
esc2 = log_execucao.EscritorRotativo(alvo2, tamanho_max_bytes=10_000, backups=1)


class _ArquivoQueQuebra:
    def write(self, _):
        raise OSError("disco cheio (simulado)")

    def flush(self):
        raise OSError("simulado")

    def close(self):
        raise OSError("simulado")


esc2._f = _ArquivoQueQuebra()
try:
    devolveu = esc2.write("qualquer coisa\n")
    esc2.flush()
    ok_escrita = True
except Exception as e:  # noqa: BLE001
    ok_escrita, devolveu = False, e
checar("falha de escrita nao propaga", ok_escrita, devolveu)
checar("write devolve 0 quando nao escreveu", devolveu == 0, devolveu)

# Rename bloqueado: rotaciona, falha, e mesmo assim continua escrevendo.
alvo3 = SCRATCH / "travado.log"
esc3 = log_execucao.EscritorRotativo(alvo3, tamanho_max_bytes=50, backups=1)
_replace_real = log_execucao.os.replace
log_execucao.os.replace = lambda *a, **k: (_ for _ in ()).throw(
    PermissionError("WinError 32 (simulado)"))
try:
    esc3.write("x" * 100 + "\n")
    ok_rename = True
except Exception as e:  # noqa: BLE001
    ok_rename = False
finally:
    log_execucao.os.replace = _replace_real
checar("rename bloqueado nao propaga", ok_rename)
checar("segue escrevendo apos rename falho", esc3.write("depois\n") > 0)
checar("nao insiste em rotacionar a cada linha (backoff armado)",
       esc3._proxima_tentativa > time.time())
esc3.close()


# =============================================================================
print("\n== 3. imprimir_periodico: espaca repeticao, deixa passar o novo ==")
# =============================================================================

buffer = io.StringIO()
_stdout_real = sys.stdout
sys.stdout = buffer
try:
    p1 = log_execucao.imprimir_periodico("k", "mensagem", intervalo_s=60)
    p2 = log_execucao.imprimir_periodico("k", "mensagem", intervalo_s=60)
    p3 = log_execucao.imprimir_periodico("k", "mensagem", intervalo_s=60)
    p_outra = log_execucao.imprimir_periodico("k2", "outra", intervalo_s=60)
    log_execucao.esquecer_periodico("k")
    p_depois = log_execucao.esquecer_periodico("k") or \
        log_execucao.imprimir_periodico("k", "mensagem", intervalo_s=60)
finally:
    sys.stdout = _stdout_real

checar("1a vez imprime", p1 is True)
checar("2a e 3a sao caladas", p2 is False and p3 is False)
checar("CHAVE DIFERENTE nao herda o silencio", p_outra is True)
checar("esquecer_periodico reabre na hora", p_depois is True)
checar("saiu exatamente 3 linhas (1a + outra + a de depois)",
       buffer.getvalue().count("\n") == 3, repr(buffer.getvalue()))

# intervalo zero = sempre imprime (usado por quem quiser desligar o espacamento)
sys.stdout = io.StringIO()
try:
    sempre = [log_execucao.imprimir_periodico("z", "m", intervalo_s=0) for _ in range(3)]
finally:
    sys.stdout = _stdout_real
checar("intervalo 0 nunca cala", all(sempre), sempre)


# =============================================================================
print("\n== 4. Filtro do Werkzeug: derruba 2xx, PRESERVA 4xx/5xx ==")
# =============================================================================
# O jeito obvio de resolver isso seria `setLevel(WARNING)`, e seria ERRADO: o
# Werkzeug loga TUDO em INFO, inclusive o 500. Foi um 500 que revelou os 1.559
# `IndexError` de callback no log real — calar isso seria trocar ruido por
# cegueira. Por isso e' filtro por codigo, e por isso este bloco existe.

filtro = log_execucao._FiltroAcessoWerkzeug()


def _record(codigo):
    # Formato real de `werkzeug.serving.WSGIRequestHandler.log_request`:
    # log('info', '"%s" %s %s', msg, code, size)
    return logging.LogRecord(
        "werkzeug", logging.INFO, "serving.py", 476, '"%s" %s %s',
        ("POST /_dash-update-component HTTP/1.1", str(codigo), "-"), None)


checar("200 e' derrubado", filtro.filter(_record(200)) is False)
checar("304 e' derrubado", filtro.filter(_record(304)) is False)
checar("404 PASSA", filtro.filter(_record(404)) is True)
checar("500 PASSA", filtro.filter(_record(500)) is True)
checar("302 PASSA (redirect nao e' rotina aqui)", filtro.filter(_record(302)) is True)

# Record que nao e' linha de acesso (args em outro formato) nao pode sumir.
outro = logging.LogRecord("werkzeug", logging.WARNING, "serving.py", 1,
                          "servidor caiu: %s", ("motivo",), None)
checar("record que nao e' linha de acesso PASSA", filtro.filter(outro) is True)

log_execucao.silenciar_acesso_werkzeug()
log_execucao.silenciar_acesso_werkzeug()
logger_wz = logging.getLogger("werkzeug")
checar("instalar 2x nao duplica o filtro",
       sum(isinstance(f, log_execucao._FiltroAcessoWerkzeug)
           for f in logger_wz.filters) == 1)
checar("nao mexeu no nivel do logger (500 continua sendo INFO)",
       logger_wz.level in (logging.NOTSET, logging.INFO), logger_wz.level)


# =============================================================================
print("\n== 5. deduplicar_avisos: 1 vez por local, local novo sempre sai ==")
# =============================================================================

log_execucao.deduplicar_avisos()
checar("instalar 2x nao encadeia o hook",
       log_execucao.deduplicar_avisos() is None)

vistos = []
log_execucao._showwarning_original = lambda *a, **k: vistos.append((a[1].__name__, a[2], a[3]))
log_execucao._avisos_vistos.clear()

warnings.showwarning(Warning("m"), FutureWarning, "persistencia.py", 262)
warnings.showwarning(Warning("m"), FutureWarning, "persistencia.py", 262)
warnings.showwarning(Warning("m"), FutureWarning, "persistencia.py", 262)
checar("mesmo local: sai 1 vez so", len(vistos) == 1, vistos)

warnings.showwarning(Warning("m"), FutureWarning, "persistencia.py", 999)
checar("LINHA diferente do mesmo arquivo sai", len(vistos) == 2, vistos)
warnings.showwarning(Warning("m"), FutureWarning, "diario_trade.py", 262)
checar("ARQUIVO diferente sai", len(vistos) == 3, vistos)
warnings.showwarning(Warning("m"), DeprecationWarning, "persistencia.py", 262)
checar("CATEGORIA diferente no mesmo local sai", len(vistos) == 4, vistos)


# =============================================================================
print("\n== 6. handler_rotativo: teto configurado e arquivo por processo ==")
# =============================================================================

h = log_execucao.handler_rotativo(SCRATCH / "nomeado.log")
checar("usa o teto do config_backtest",
       h.maxBytes == log_execucao.cfg.LOG_TAMANHO_MAX_MB * 1024 * 1024, h.maxBytes)
checar("usa o numero de backups do config_backtest",
       h.backupCount == log_execucao.cfg.LOG_BACKUPS, h.backupCount)
checar("delay=True: nao cria arquivo sem ter o que logar",
       not (SCRATCH / "nomeado.log").exists())
lg = logging.getLogger("_teste_log_execucao")
lg.propagate = False
lg.setLevel(logging.ERROR)
lg.addHandler(h)
lg.error("primeiro erro")
h.flush()
checar("cria o arquivo ao logar de verdade", (SCRATCH / "nomeado.log").exists())
checar("formato traz nivel e mensagem",
       "ERROR" in (SCRATCH / "nomeado.log").read_text(encoding="utf-8"))
h.close()
lg.removeHandler(h)

# Regressao do que motivou a separacao: os dois processos nao podem mais
# apontar pro mesmo arquivo (rename de arquivo compartilhado falha no Windows).
raiz = Path(__file__).resolve().parent.parent
alvo_dash = "log_sync_posicoes.log" in (raiz / "dashboard.py").read_text(encoding="utf-8")
alvo_worker = "log_sync_ctrader_worker.log" in \
    (raiz / "ctrader_sync_worker.py").read_text(encoding="utf-8")
compartilha = "log_sync_posicoes.log" in \
    (raiz / "ctrader_sync_worker.py").read_text(encoding="utf-8").split("import log_execucao")[1]
checar("dashboard.py mantem log_sync_posicoes.log", alvo_dash)
checar("worker tem arquivo proprio", alvo_worker)
checar("worker NAO escreve mais no arquivo do dashboard", not compartilha)


# =============================================================================
print("\n== 7. Nenhum FileHandler sem teto sobrou nos processos vivos ==")
# =============================================================================

for arquivo in ("dashboard.py", "diario_app_classico.py", "ctrader_sync_worker.py",
                "mt5_sync_conta2.py"):
    texto = (raiz / arquivo).read_text(encoding="utf-8")
    checar(f"{arquivo} nao usa logging.FileHandler cru",
           "logging.FileHandler(" not in texto)


# =============================================================================
print("\n== 8. iniciar_headless.pyw: stdio rotativo, na ordem certa ==")
# =============================================================================
# O launcher e o unico processo cujo stdout/stderr NAO passa por logging --
# `pythonw.exe` nao tem nenhum dos dois, entao ali o alvo e um objeto
# file-like (`EscritorRotativo`), nao um handler. Ficou de fora da limpeza
# original de 2026-09-08 por bloqueio de permissao e valia 188 dos 432 MB,
# entao vale um teste proprio pra nao voltar a ser `open(..., 'a')` cru.

launcher = (raiz / "iniciar_headless.pyw").read_text(encoding="utf-8")

checar("nao abre mais stdout com open() cru",
       'sys.stdout = open(' not in launcher)
checar("nao abre mais stderr com open() cru",
       'sys.stderr = open(' not in launcher)
checar("instala a rotacao de stdio",
       "log_execucao.instalar_rotacao_stdio(" in launcher)

# A ORDEM e o que faz o import funcionar: `log_execucao` mora na raiz do
# projeto, entao `sys.path` tem que ser ajustado ANTES do import -- sob
# pythonw o diretorio do script nao entra sozinho. Invertido, o launcher
# morre no boot sem deixar rastro (nao ha stderr ainda pra registrar o
# ImportError), que e exatamente o modo de falha mais caro possivel aqui.
checar("sys.path e ajustado ANTES de importar log_execucao",
       launcher.index("sys.path.insert(0, str(BASE))")
       < launcher.index("import log_execucao"))
checar("log_execucao e importado ANTES de ser usado",
       launcher.index("import log_execucao")
       < launcher.index("log_execucao.instalar_rotacao_stdio("))

# O prefixo do launcher tem que rodar de verdade, nao so parecer certo.
# Corta antes do bloco que lanca NinjaTrader/MT5/cTrader -- aqui interessa
# so a parte de stdio, e nao ha por que abrir terminal de corretora num teste.
prefixo = launcher[: launcher.index("def _porta_ocupada")].replace(
    'PASTA_LOGS = BASE / "logs_execucao"',
    f'PASTA_LOGS = Path(r"{SCRATCH / "launcher"}")')

_out, _err = sys.stdout, sys.stderr
try:
    exec(compile(prefixo, "iniciar_headless.pyw", "exec"),
         {"__file__": str(raiz / "iniciar_headless.pyw")})
    tipo_out, tipo_err = type(sys.stdout).__name__, type(sys.stderr).__name__
    print("stdout de teste", flush=True)
    print("stderr de teste", file=sys.stderr, flush=True)
finally:
    sys.stdout, sys.stderr = _out, _err

checar("stdout instalado e EscritorRotativo", tipo_out == "EscritorRotativo")
checar("stderr instalado e EscritorRotativo", tipo_err == "EscritorRotativo")

pasta_launcher = SCRATCH / "launcher"
checar("stdout do launcher recebe o que foi impresso",
       "stdout de teste" in (pasta_launcher / "dashboard_stdout.log").read_text(encoding="utf-8"))
checar("stderr do launcher recebe o que foi impresso",
       "stderr de teste" in (pasta_launcher / "dashboard_stderr.log").read_text(encoding="utf-8"))
checar("o banner de inicio continua saindo no stdout",
       "iniciado em" in (pasta_launcher / "dashboard_stdout.log").read_text(encoding="utf-8"))


# =============================================================================
shutil.rmtree(SCRATCH, ignore_errors=True)
print("\n" + "=" * 60)
if falhas:
    print(f"{len(falhas)} FALHA(S): " + ", ".join(falhas))
    sys.exit(1)
print("TODOS OS CASOS PASSARAM")
