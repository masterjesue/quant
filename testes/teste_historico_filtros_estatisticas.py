"""
Testa os 2 bugs reportados pelo Jesué em 2026-07-30 (arquivo "upgrade
diario.docx"):

1. "Nas estatísticas gerais do diário está faltando Ganho Total e Perda
   Total em R$." — `dt.calcular_estatisticas` só tinha `max_gain`/`max_loss`
   (melhor/pior trade ÚNICO), nunca a soma de todos os vencedores/
   perdedores.

2. "O histórico não está mostrando de forma completa, mesmo marcando o
   período no seletor de datas ele exibe apenas o mês atual... Quando eu
   marco algum filtro (Ativo, estratégia ou janela) eu vejo que consegue
   trazer trades de meses anteriores, mas na seleção do período sem
   filtros, não mostra o histórico completo." — `_montar_tabela_historico`
   (nos 2 skins, versão antiga do Histórico) cortava incondicionalmente
   pras 50 linhas mais recentes a menos que um clique no calendário
   estivesse ativo.

3. BUG REAL Nº2, achado pelo Jesué ao vivo na sequência: a primeira correção
   removeu o corte por completo pra qualquer filtro — só que sem limite
   algum, um período amplo sem outro filtro devolvia os 210 trades reais de
   uma vez (420 `<tr>`), e isso TRAVOU o navegador de verdade (a `html.Table`
   antiga materializava um `<tr>` real por linha, sem exceção).

ATUALIZAÇÃO 2026-08-21 — o mecanismo mudou de arquitetura, não voltou a
quebrar: `diario_app_classico.py` migrou o Histórico de `html.Table` pra
`dag.AgGrid` (Task #37, 2026-08-01/02) com `pagination: True,
paginationPageSize: 20`. Isso resolve a MESMA classe de problema (nunca
materializar centenas de `<tr>` de uma vez) de um jeito estruturalmente
melhor que o `head()`/corte manual antigo: AG-Grid só mantém no DOM as
linhas da PÁGINA atual (≤100 mesmo se o usuário escolher o maior tamanho
do seletor de página), não importa quantos milhares de trades existam em
`rowData` — o velho `_sem_filtro_nenhum`/`_LIMITE_SEM_FILTRO`/
`_LIMITE_COM_FILTRO` daquela função ANTIGA não existe mais em
`diario_app_classico.py` DE PROPÓSITO (função inteira foi substituída,
não é regressão). Achado ao investigar um alarme falso: este teste ainda
checava a STRING da condição antiga no código-fonte — quebrou quando a
função foi legitimamente removida, sem que nada de fato tivesse
regredido. Reescrito abaixo pra verificar a proteção ATUAL (paginação
configurada e finita) em vez do mecanismo antigo. `diario_app_98.py`
(descontinuado, nunca tocado) ainda tem a implementação antiga — fora do
escopo deste teste a partir de agora, não é mais comparado aqui.

Roda direto: `python testes/teste_historico_filtros_estatisticas.py`.
Sai != 0 se falhar.
"""
import shutil
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402
import diario_trade as dt  # noqa: E402
import diario_app_classico as dac  # noqa: E402

falhas = []


def checar(cond, msg):
    print(("  OK   " if cond else "  FALHA") + f"  {msg}")
    if not cond:
        falhas.append(msg)


# Teto de segurança contra o travamento real (BUG REAL Nº2 acima) — MESMO
# limiar de referência de sempre (o travamento aconteceu com 210 `<tr>`
# reais de uma vez; qualquer teto bem abaixo disso já resolve). O
# MECANISMO que impõe isso hoje é a paginação nativa do AG-Grid
# (`paginationPageSizeSelector`), não mais um `head()` manual — o maior
# valor que o usuário pode escolher no seletor de página é o teto real.
_TETO_MAXIMO_SEGURO = 210

scratch = Path(tempfile.mkdtemp(prefix="teste_hist_filtros_"))
persistencia._caminho_diario = lambda: scratch / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: scratch / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: scratch / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: scratch / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: scratch / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: scratch / "tickets_ignorados.parquet"
persistencia._caminho_reconciliacao = lambda: scratch / "reconciliacao.parquet"

try:
    print("\n=== Proteção ATUAL contra o travamento (paginação do AG-Grid, não mais head() manual) ===")
    grid_vazio = dac._grid_historico([])
    opts = grid_vazio.dashGridOptions
    checar(opts.get('pagination') is True,
           "grid-historico tem paginação nativa ligada (dashGridOptions['pagination'])")
    tamanho_pagina = opts.get('paginationPageSize')
    checar(isinstance(tamanho_pagina, int) and 0 < tamanho_pagina <= 50,
           f"paginationPageSize é finito e razoável (<=50), veio {tamanho_pagina!r}")
    seletor = opts.get('paginationPageSizeSelector') or []
    maior_pagina_escolhivel = max(seletor) if seletor else tamanho_pagina
    checar(maior_pagina_escolhivel <= _TETO_MAXIMO_SEGURO,
           f"maior tamanho de página escolhível pelo usuário ({maior_pagina_escolhivel}) fica abaixo do "
           f"limiar que já travou o navegador de verdade ({_TETO_MAXIMO_SEGURO}) — nunca renderiza tudo de uma vez")

    print("\n=== Ganho Total / Perda Total ===")
    dt.registrar_trade({"data_op": "2026-01-05", "ativo": "WIN", "tipo_operacao": "long", "saldo_operacao_reais": 100.0})
    dt.registrar_trade({"data_op": "2026-01-06", "ativo": "WIN", "tipo_operacao": "long", "saldo_operacao_reais": 50.0})
    dt.registrar_trade({"data_op": "2026-01-07", "ativo": "WIN", "tipo_operacao": "short", "saldo_operacao_reais": -30.0})
    dt.registrar_trade({"data_op": "2026-01-08", "ativo": "WIN", "tipo_operacao": "short", "saldo_operacao_reais": -20.0})
    dt.registrar_trade({"data_op": "2026-01-09", "ativo": "WIN", "tipo_operacao": "short", "saldo_operacao_reais": 0.0})

    stats = dt.calcular_estatisticas()
    checar(abs(stats["ganho_total"] - 150.0) < 1e-9, f"ganho_total soma os 2 vencedores (150), veio {stats['ganho_total']}")
    checar(abs(stats["perda_total"] - (-50.0)) < 1e-9, f"perda_total soma os 2 perdedores (-50), veio {stats['perda_total']}")
    checar(abs(stats["max_gain"] - 100.0) < 1e-9, "max_gain continua sendo o MELHOR trade único (100), não a soma")
    checar(abs(stats["max_loss"] - (-30.0)) < 1e-9, "max_loss continua sendo o PIOR trade único (-30), não a soma")
    checar(abs(stats["saldo_total"] - 100.0) < 1e-9, "saldo_total (150-50) continua correto")

    vazio = dt.calcular_estatisticas(df=dt.listar_trades().iloc[0:0])
    checar(vazio["ganho_total"] == 0.0 and vazio["perda_total"] == 0.0,
           "dict vazio (sem trades) tem ganho_total/perda_total = 0")

    print("\n=== Contra dado real e grande: rowData recebe TUDO, quem limita o DOM é o grid ===")
    # 400 trades (bem acima do que já travou o navegador uma vez, 210) —
    # diferente do mecanismo antigo, `_linhas_grid_historico` NÃO deve mais
    # cortar nada em Python: a proteção real agora é 100% client-side
    # (paginação do AG-Grid, já verificada acima). Cortar em Python de novo
    # quebraria sort/filter/paginação nativos do grid pro resto dos dados.
    for i in range(400):
        dt.registrar_trade({
            "data_op": (date(2020, 1, 1) + timedelta(days=i)).isoformat(),
            "ativo": "WIN", "tipo_operacao": "long", "saldo_operacao_reais": 1.0,
        })
    todos2 = dt.listar_trades(is_simulated=False, data_ini="2016-01-01", data_fim="2026-12-31")
    total_real = len(todos2)
    checar(total_real > _TETO_MAXIMO_SEGURO,
           f"a base de teste tem {total_real} trades, mais que o limiar de referência ({_TETO_MAXIMO_SEGURO})")
    linhas = dac._linhas_grid_historico(todos2)
    checar(len(linhas) == total_real,
           f"_linhas_grid_historico devolve TODAS as {total_real} linhas pro rowData "
           f"(veio {len(linhas)}) — quem decide quanto aparece na tela é a paginação do grid, não o Python")
    grid_cheio = dac._grid_historico(linhas)
    checar(grid_cheio.dashGridOptions.get('pagination') is True and
           grid_cheio.dashGridOptions.get('paginationPageSize', 10**9) <= 50,
           f"mesmo com {total_real} linhas no rowData, o grid resultante continua paginado "
           f"(nunca renderiza as {total_real} de uma vez no DOM)")

finally:
    shutil.rmtree(scratch, ignore_errors=True)

print()
if falhas:
    print(f"### {len(falhas)} FALHA(S):")
    for f in falhas:
        print(f"  - {f}")
    sys.exit(1)
print("### tudo OK")
