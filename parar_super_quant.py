"""Encontra e encerra os processos do Super Quant (dashboard.py e
diario_app_classico.py, lançados via pythonw.exe/python.exe pelo
`Iniciar Super Quant.vbs`) -- não mexe em nenhum outro processo Python
rodando na máquina (ex.: o mt5mcp.exe do MCP server), só os que têm um dos
nomes de script alvo na linha de comando.

Bug real encontrado em 2026-08-07 (ver CHANGELOG.md): quando o sistema é
iniciado pelo `Iniciar Super Quant.vbs` -> `iniciar_headless.pyw`, o
dashboard.py NÃO roda como subprocess -- `iniciar_headless.pyw` usa
`runpy.run_path` pra rodar dashboard.py DENTRO do próprio processo
pythonw.exe. A CommandLine desse processo nunca contém "dashboard.py",
só "iniciar_headless.pyw" -- por isso esse nome também entra em ALVOS
abaixo (diario_app_classico.py continua um subprocess de verdade,
lançado via subprocess.Popen em gerenciador_processos.py, esse não
precisa desse tratamento).

"mt5_sync_conta2.py" (2026-08-21, achado real: lista tinha ficado
desatualizada) -- dashboard.py também lança esse filho sozinho no
arranque (gp.garantir_processo_filho(8054, ...), mesmo padrão do
Diário), mas não estava em ALVOS ainda -- rodar este script deixava
esse processo específico órfão, vivo depois de tudo mais encerrado.
Qualquer novo `garantir_processo_filho` que dashboard.py ganhar no
futuro precisa ser adicionado aqui também."""
import json
import subprocess

ALVOS = ("dashboard.py", "diario_app_classico.py", "iniciar_headless.pyw", "ctrader_sync_worker.py",
         "mt5_sync_conta2.py")


def listar_processos_python() -> list[dict]:
    resultado = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" "
         "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"],
        capture_output=True, text=True,
    )
    saida = (resultado.stdout or "").strip()
    if not saida:
        return []
    dados = json.loads(saida)
    return [dados] if isinstance(dados, dict) else dados


def main():
    processos = listar_processos_python()
    encontrados = [p for p in processos if p.get("CommandLine")
                   and any(alvo in p["CommandLine"] for alvo in ALVOS)]
    if not encontrados:
        print("Nenhum processo do Super Quant encontrado rodando.")
        return
    for p in encontrados:
        pid = p["ProcessId"]
        print(f"Encerrando PID {pid}: {p['CommandLine']}")
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    print(f"\n{len(encontrados)} processo(s) encerrado(s).")


if __name__ == "__main__":
    main()
