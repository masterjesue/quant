"""Launcher headless do Super Quant -- chamado via pythonw.exe (sem
console). Existe por dois motivos: (1) pythonw nao tem stdout/stderr
validos, entao qualquer print() dentro de dashboard.py (tem varios --
sincronizacao, mt5_loader, etc.) quebraria o processo sem isso; (2) rodar
dashboard.py no MESMO processo (runpy, nao subprocess) mantem sys.executable
= este pythonw.exe, entao quando dashboard.py lanca o filho
diario_app_classico.py via gerenciador_processos.garantir_processo_filho,
o filho nasce com o interpretador certo automaticamente.
"""
import os
import runpy
import socket
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
PASTA_LOGS = BASE / "logs_execucao"
PASTA_LOGS.mkdir(exist_ok=True)

# `sys.path` ANTES da troca de stdio -- `log_execucao` mora em BASE e
# precisa estar importavel aqui em cima, nao so na hora do runpy la embaixo.
sys.path.insert(0, str(BASE))

# Antes eram dois `open(..., "a")` crus, sem teto nenhum: juntos passaram
# de 188 MB (achado 05 da varredura de 2026-09-06). `EscritorRotativo`
# corta no limite do `config_backtest` e, de quebra, NUNCA levanta excecao
# pro `print()` do chamador -- o que importa aqui porque este stdout e o de
# dezenas de threads de fundo, e `UnicodeEncodeError` num print ja matou
# thread em silencio neste projeto.
import log_execucao  # noqa: E402  -- depende do sys.path acima

log_execucao.instalar_rotacao_stdio(PASTA_LOGS, prefixo="dashboard")
print(f"\n=== iniciado em {datetime.now()} ===", flush=True)

sys.argv = [str(BASE / "dashboard.py")]


def _porta_ocupada(porta: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1)
        return s.connect_ex((host, porta)) == 0


# NinjaTrader (2026-08-14) -- diferente do MT5 (cujo `mt5.initialize()` já
# abre o terminal sozinho se não estiver rodando, sem precisar de nada
# aqui), a ATI do NinjaTrader (`ninjatrader_loader.SetUp()`) só CONECTA a
# uma instância já aberta -- nunca lança o app. Sem isso, o primeiro ciclo
# de sync (e qualquer um seguinte, até o Jesué abrir o NinjaTrader na mão)
# estoura o erro nativo "Unable to connect to NinjaTrader ... make sure
# NinjaTrader is running". Dispara em background (`Popen`, nunca espera o
# NinjaTrader terminar de carregar -- pode levar dezenas de segundos) e
# segue pro dashboard.py imediatamente; o próprio ciclo de sync (3s) já
# tolera "ainda não conectou" sem quebrar nada, então não há necessidade
# de aguardar aqui.
CAMINHO_NINJATRADER = Path(r"C:\Program Files\NinjaTrader 8\bin\NinjaTrader.exe")


def _ninjatrader_rodando() -> bool:
    try:
        resultado = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq NinjaTrader.exe", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5,
        )
        return "NinjaTrader.exe" in resultado.stdout
    except Exception:
        print("[iniciar_headless] falha ao checar se o NinjaTrader já está rodando:", flush=True)
        import traceback
        traceback.print_exc()
        return True  # assume rodando -- evita abrir uma 2ª instância por engano


if not CAMINHO_NINJATRADER.exists():
    print("[iniciar_headless] NinjaTrader.exe não encontrado em "
          f"{CAMINHO_NINJATRADER} -- pulando (não bloqueia o resto).", flush=True)
elif _ninjatrader_rodando():
    print("[iniciar_headless] NinjaTrader já está rodando, não abro de novo.", flush=True)
else:
    try:
        subprocess.Popen([str(CAMINHO_NINJATRADER)], cwd=str(CAMINHO_NINJATRADER.parent))
        print("[iniciar_headless] NinjaTrader lançado em background.", flush=True)
    except Exception:
        print("[iniciar_headless] falha ao lançar o NinjaTrader:", flush=True)
        import traceback
        traceback.print_exc()


# MT5 "Conta 2" (2ª instalação, 2026-08-18 — usada hoje pela Copa BTG
# 2026, ver `mt5_sync_conta2.py`) -- ao contrário da conta MT5 real (cujo
# `mt5.initialize()` sem `path=` já abre/acha o terminal padrão sozinho),
# esta é uma instalação em pasta separada que precisa ser aberta
# explicitamente para o Jesué poder logar nela; o processo de sync
# (`mt5_sync_conta2.py`) só CONECTA nela quando já está aberta, nunca a
# lança sozinho. Detecção por `ExecutablePath` (não por nome do processo
# -- os dois terminais MT5, real e Conta 2, têm o MESMO nome de imagem
# "terminal64.exe" no Windows, `tasklist`/nome sozinho não distingue).
CAMINHO_MT5_CONTA2 = Path(r"C:\Program Files\MetaTrader 5 - Conta 2\terminal64.exe")


def _mt5_conta2_rodando() -> bool:
    try:
        resultado = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\" "
             "| Select-Object -ExpandProperty ExecutablePath"],
            capture_output=True, text=True, timeout=10,
        )
        caminhos = (resultado.stdout or "").lower()
        return str(CAMINHO_MT5_CONTA2).lower() in caminhos
    except Exception:
        print("[iniciar_headless] falha ao checar se o MT5 Conta 2 já está rodando:", flush=True)
        import traceback
        traceback.print_exc()
        return True  # assume rodando -- evita abrir uma 2ª instância por engano


if not CAMINHO_MT5_CONTA2.exists():
    print("[iniciar_headless] MT5 Conta 2 não encontrado em "
          f"{CAMINHO_MT5_CONTA2} -- pulando (não bloqueia o resto).", flush=True)
elif _mt5_conta2_rodando():
    print("[iniciar_headless] MT5 Conta 2 já está rodando, não abro de novo.", flush=True)
else:
    try:
        subprocess.Popen([str(CAMINHO_MT5_CONTA2)], cwd=str(CAMINHO_MT5_CONTA2.parent))
        print("[iniciar_headless] MT5 Conta 2 lançado em background.", flush=True)
    except Exception:
        print("[iniciar_headless] falha ao lançar o MT5 Conta 2:", flush=True)
        import traceback
        traceback.print_exc()


# cTrader (desktop nativo, 2026-08-20) -- só a conexão de dados/sync
# (`ctrader_sync_worker.py`, Open API) já é lançada sozinha por
# `dashboard.py` (`_supervisionar_ctrader_worker`); este passo aqui é só
# pro APP DE VERDADE que o Jesué usa pra operar manualmente (mesmo papel
# do NinjaTrader/MT5 acima -- abrir o terminal pra ele poder colocar
# ordem, o sync só lê o que foi feito lá). O executável fica num caminho
# versionado por hash que muda a cada auto-update do cTrader
# (`...\Spotware\cTrader\<hash>\cTrader.exe`) -- em vez de hardcodar esse
# caminho instável, abre pelo ATALHO do Menu Iniciar (`os.startfile`,
# equivalente a um duplo-clique nele), que o próprio instalador/updater do
# cTrader já mantém apontando pra versão certa.
CAMINHO_ATALHO_CTRADER = Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / \
    "Start Menu" / "Programs" / "cTrader.lnk"


def _ctrader_rodando() -> bool:
    try:
        resultado = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cTrader.exe", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5,
        )
        return "cTrader.exe" in resultado.stdout
    except Exception:
        print("[iniciar_headless] falha ao checar se o cTrader já está rodando:", flush=True)
        import traceback
        traceback.print_exc()
        return True  # assume rodando -- evita abrir uma 2ª instância por engano


if not CAMINHO_ATALHO_CTRADER.exists():
    print("[iniciar_headless] atalho do cTrader não encontrado em "
          f"{CAMINHO_ATALHO_CTRADER} -- pulando (não bloqueia o resto).", flush=True)
elif _ctrader_rodando():
    print("[iniciar_headless] cTrader já está rodando, não abro de novo.", flush=True)
else:
    try:
        os.startfile(str(CAMINHO_ATALHO_CTRADER))
        print("[iniciar_headless] cTrader lançado em background.", flush=True)
    except Exception:
        print("[iniciar_headless] falha ao lançar o cTrader:", flush=True)
        import traceback
        traceback.print_exc()


if _porta_ocupada(8050):
    print("[iniciar_headless] porta 8050 já ocupada -- Super Quant já está "
          "rodando, não inicio de novo.", flush=True)
else:
    try:
        runpy.run_path(str(BASE / "dashboard.py"), run_name="__main__")
    except Exception:
        import traceback
        traceback.print_exc()
        raise
