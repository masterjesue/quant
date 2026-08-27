"""REDE DE SEGURANÇA contra posição órfã (2026-08-24) — o mesmo bug
"posição fechou na corretora mas ficou travada em `aberta` pra sempre no
SQ" aconteceu 4 VEZES (2026-08-13, 08-14, 08-23, 08-24), cada vez com um
gatilho diferente, cada vez corrigido só no gatilho.

Doença estrutural comum: a detecção NORMAL de fechamento do NinjaTrader
depende de um delta de `RealizedPnL` entre 2 ciclos CONSECUTIVOS, com a
baseline e os ids de ordem já vistos vivendo APENAS em memória do
`dashboard.py`. É um mecanismo de tiro único — perdido o ciclo exato do
fechamento (restart do processo, contenção de trava, exceção na ATI), o
fechamento vira irrecuperável e a linha ficava re-anexada como `aberta`
indefinidamente, com o sync rodando normal e ZERO erro no log.

Correção: "a corretora diz que não há posição" é sinal AUTORITATIVO e NÃO
perecível. Sustentado por `cfg.RECONCILIACAO_FLAT_SEGUNDOS`, fecha à força
com o preço do último fill real, `saida_estimada=True` e nota automática.

Roda direto: `python testes/teste_posicao_orfa_reconciliacao.py`.
Sai != 0 se falhar.
"""
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import persistencia  # noqa: E402

SCRATCH = Path(__file__).parent / "_scratch_posicao_orfa"
if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
SCRATCH.mkdir(parents=True)

# TODOS os caminhos de escrita, nunca só o óbvio (regra do CLAUDE.md,
# reforçada pelo incidente real de 2026-07-27).
persistencia._caminho_diario = lambda: SCRATCH / "diario_trades.parquet"
persistencia._caminho_diario_lock = lambda: SCRATCH / ".diario.lock"
persistencia._caminho_posicoes_abertas = lambda: SCRATCH / "posicoes_abertas.parquet"
persistencia._caminho_posicoes_abertas_lock = lambda: SCRATCH / ".posicoes.lock"
persistencia._caminho_tickets_finalizados = lambda: SCRATCH / "tickets_finalizados.parquet"
persistencia._caminho_tickets_ignorados = lambda: SCRATCH / "tickets_ignorados.parquet"
persistencia._caminho_ordens_pendentes = lambda: SCRATCH / "ordens_pendentes.parquet"
persistencia._caminho_reconciliacao = lambda: SCRATCH / "diario_reconciliacao.parquet"
persistencia._caminho_ativos = lambda: SCRATCH / "diario_ativos.parquet"
persistencia._caminho_ativos_lock = lambda: SCRATCH / ".ativos.lock"
persistencia._caminho_contas = lambda: SCRATCH / "diario_contas.parquet"
persistencia._caminho_contas_lock = lambda: SCRATCH / ".contas.lock"
persistencia._caminho_carteiras = lambda: SCRATCH / "diario_carteiras.parquet"

import pandas as pd  # noqa: E402
import config_backtest as cfg  # noqa: E402
import diario_trade as dt  # noqa: E402

CONTA = "TDFYSL_TESTE"
ATIVO = "MNQ 09-26"
falhas = []


def checar(nome, condicao, detalhe=""):
    if condicao:
        print(f"  PASS  {nome}")
    else:
        print(f"  FAIL  {nome}  {detalhe}")
        falhas.append(nome)


def semear_posicao_aberta(criado_ha_segundos=600):
    """Replica a linha REAL travada em 2026-08-24 (short MNQ 1 contrato @
    29154.5), incluindo os campos ricos que NÃO podem se perder."""
    nasceu = datetime.now() - timedelta(seconds=criado_ha_segundos)
    linha = {c: None for c in dt.COLUNAS_POSICOES_ABERTAS}
    linha.update({
        "id_posicao": 1787592456, "conta": CONTA, "ativo": ATIVO, "contrato": ATIVO,
        "tipo_operacao": "short", "volume": 1.0, "preco_entrada": 29154.5,
        "datetime_entrada": nasceu, "preco_atual": 29154.5,
        "pnl_usd_final": 0.0, "status": dt.STATUS_POSICAO_ABERTA,
        "saida_estimada": False, "ativo_pendente_revisao": False,
        "notas_cronologicas": [], "flat_confirmado_desde": None,
        "imagens_em_andamento": ["rascunho_1787592456_01.png", "rascunho_1787592456_02.png"],
        "resumo_operacional_preliminar": "Setup tecnicamente correto, quase deu certo.",
        "estrategia_tags_preliminar": ["oco"],
        "emo_confianca_preliminar": 3.0,
        "criado_em": nasceu, "atualizado_em": nasceu,
    })
    persistencia.salvar_posicoes_abertas(pd.DataFrame([linha], columns=dt.COLUNAS_POSICOES_ABERTAS))


def linha_atual():
    df = persistencia.carregar_posicoes_abertas()
    return df[df["id_posicao"] == 1787592456].iloc[0]


ULTIMO_FILL = {"order_id": "630334670305", "preco_medio": 29229.5, "preenchido": 1}


print("=== TESTE 1 — reproduz o bug: sem flat_confirmado, fica aberta pra sempre ===")
semear_posicao_aberta()
# Comportamento ANTIGO: corretora achatada, mas sem o sinal autoritativo,
# 50 ciclos seguidos não fecham nada.
for _ in range(50):
    dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [])
l = linha_atual()
checar("sem flat_confirmado, posicao permanece aberta (nao inventa fechamento)",
       l["status"] == dt.STATUS_POSICAO_ABERTA, f"(status={l['status']})")
checar("sem flat_confirmado, relogio NAO e carimbado",
       l["flat_confirmado_desde"] is None or pd.isna(l["flat_confirmado_desde"]))


print("\n=== TESTE 2 — flat confirmado, dentro da carencia: NAO fecha ainda ===")
semear_posicao_aberta()
dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                    fallback_saida={ATIVO: ULTIMO_FILL})
l = linha_atual()
checar("1a confirmacao carimba o relogio",
       l["flat_confirmado_desde"] is not None and not pd.isna(l["flat_confirmado_desde"]))
checar("dentro da carencia, ainda NAO fecha",
       l["status"] == dt.STATUS_POSICAO_ABERTA, f"(status={l['status']})")

# vários ciclos ainda dentro da carência
for _ in range(5):
    dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                        fallback_saida={ATIVO: ULTIMO_FILL})
checar("ciclos repetidos dentro da carencia continuam sem fechar",
       linha_atual()["status"] == dt.STATUS_POSICAO_ABERTA)


print("\n=== TESTE 3 — carencia vencida: FECHA com preco real do ultimo fill ===")
# Recua o relógio pra simular carência vencida (sem sleep real).
df = persistencia.carregar_posicoes_abertas()
df.loc[df["id_posicao"] == 1787592456, "flat_confirmado_desde"] = (
    datetime.now() - timedelta(seconds=cfg.RECONCILIACAO_FLAT_SEGUNDOS + 5)
)
persistencia.salvar_posicoes_abertas(df)

dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                    fallback_saida={ATIVO: ULTIMO_FILL})
l = linha_atual()
checar("carencia vencida -> status vira fechada_pendente",
       l["status"] == dt.STATUS_POSICAO_FECHADA_PENDENTE, f"(status={l['status']})")
checar("preco_saida = ultimo fill real (29229.5)", l["preco_saida"] == 29229.5,
       f"(deu {l['preco_saida']})")
# short 29154.5 -> 29229.5 = -75 pts
checar("pnl_pontos_final = -75.0 (short, preco subiu)", l["pnl_pontos_final"] == -75.0,
       f"(deu {l['pnl_pontos_final']})")
checar("saida_estimada=True (atribuicao inferida, Jesue precisa ver marcado)",
       bool(l["saida_estimada"]))
notas = list(l["notas_cronologicas"])
checar("nota automatica explica a reconciliacao (nunca silencioso)",
       len(notas) == 1 and "RECONCILIADO" in notas[0]["texto"], f"(notas={notas})")
checar("nota cita a ordem real usada", "630334670305" in notas[0]["texto"])


print("\n=== TESTE 4 — CRITICO: nenhum dado rico do trade se perde ===")
checar("imagens_em_andamento preservadas (2 prints)",
       list(l["imagens_em_andamento"]) == ["rascunho_1787592456_01.png", "rascunho_1787592456_02.png"],
       f"(deu {l['imagens_em_andamento']})")
checar("resumo_operacional_preliminar preservado",
       l["resumo_operacional_preliminar"] == "Setup tecnicamente correto, quase deu certo.")
checar("estrategia_tags_preliminar preservada", list(l["estrategia_tags_preliminar"]) == ["oco"])
checar("emo_confianca_preliminar preservada", l["emo_confianca_preliminar"] == 3.0)
checar("preco_entrada intacto", l["preco_entrada"] == 29154.5)


print("\n=== TESTE 5 — posicao volta a aparecer aberta: relogio e ZERADO ===")
semear_posicao_aberta()
dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                    fallback_saida={ATIVO: ULTIMO_FILL})
checar("relogio carimbado apos leitura achatada transitoria",
       linha_atual()["flat_confirmado_desde"] is not None)
# corretora volta a reportar a posição viva (leitura achatada era transitória)
dt.sincronizar_posicoes_ninjatrader(
    CONTA, {ATIVO: {"direcao": -1, "preco_entrada": 29154.5}}, [])
l = linha_atual()
checar("posicao viva de novo -> relogio zerado",
       l["flat_confirmado_desde"] is None or pd.isna(l["flat_confirmado_desde"]),
       f"(deu {l['flat_confirmado_desde']})")
checar("posicao viva de novo -> continua aberta", l["status"] == dt.STATUS_POSICAO_ABERTA)


print("\n=== TESTE 6 — flat confirmado mas SEM preco: nunca inventa numero ===")
semear_posicao_aberta()
df = persistencia.carregar_posicoes_abertas()
df.loc[df["id_posicao"] == 1787592456, "flat_confirmado_desde"] = (
    datetime.now() - timedelta(seconds=cfg.RECONCILIACAO_FLAT_SEGUNDOS + 5)
)
persistencia.salvar_posicoes_abertas(df)
dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO}, fallback_saida={})
l = linha_atual()
checar("sem preco real disponivel, NAO fecha (nunca inventa)",
       l["status"] == dt.STATUS_POSICAO_ABERTA, f"(status={l['status']})")
checar("sem preco real disponivel, preco_saida continua vazio",
       l["preco_saida"] is None or pd.isna(l["preco_saida"]))


print("\n=== TESTE 7 — regressao: caminho NORMAL (delta) continua tendo prioridade ===")
semear_posicao_aberta()
fechamento = {"ativo": ATIVO, "preco_saida": 29229.5, "pnl_usd": -151.9,
              "datetime_execucao": datetime.now()}
dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [fechamento], flat_confirmado={ATIVO},
                                    fallback_saida={ATIVO: ULTIMO_FILL})
l = linha_atual()
checar("caminho normal fecha na hora (sem esperar carencia)",
       l["status"] == dt.STATUS_POSICAO_FECHADA_PENDENTE)
checar("caminho normal usa o PnL exato da corretora (-151.9)",
       abs(float(l["pnl_usd_final"]) - (-151.9)) < 1e-6, f"(deu {l['pnl_usd_final']})")
checar("caminho normal NAO marca saida_estimada", not bool(l["saida_estimada"]))
checar("caminho normal nao adiciona nota de reconciliacao",
       len(list(l["notas_cronologicas"])) == 0)


print("\n=== TESTE 8 — isolamento por conta: outra conta nunca e tocada ===")
semear_posicao_aberta()
df = persistencia.carregar_posicoes_abertas()
outra = {c: None for c in dt.COLUNAS_POSICOES_ABERTAS}
outra.update({
    "id_posicao": 999001, "conta": "MT5", "ativo": "WIN", "contrato": "WINQ26",
    "tipo_operacao": "long", "volume": 1.0, "preco_entrada": 100.0,
    "datetime_entrada": datetime.now(), "status": dt.STATUS_POSICAO_ABERTA,
    "notas_cronologicas": [], "imagens_em_andamento": [],
    "criado_em": datetime.now(), "atualizado_em": datetime.now(),
})
persistencia.salvar_posicoes_abertas(
    pd.concat([df, pd.DataFrame([outra], columns=dt.COLUNAS_POSICOES_ABERTAS)], ignore_index=True))

df2 = persistencia.carregar_posicoes_abertas()
df2.loc[df2["id_posicao"] == 1787592456, "flat_confirmado_desde"] = (
    datetime.now() - timedelta(seconds=cfg.RECONCILIACAO_FLAT_SEGUNDOS + 5)
)
persistencia.salvar_posicoes_abertas(df2)
dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                    fallback_saida={ATIVO: ULTIMO_FILL})
final = persistencia.carregar_posicoes_abertas()
mt5_linha = final[final["id_posicao"] == 999001].iloc[0]
checar("linha MT5 de outra conta continua aberta e intocada",
       mt5_linha["status"] == dt.STATUS_POSICAO_ABERTA and mt5_linha["ativo"] == "WIN")
checar("linha NinjaTrader foi reconciliada",
       final[final["id_posicao"] == 1787592456].iloc[0]["status"] == dt.STATUS_POSICAO_FECHADA_PENDENTE)
checar("nenhuma linha perdida (2 no total)", len(final) == 2, f"(deu {len(final)})")


print("\n=== TESTE 9 — MIGRACAO: parquet LEGADO sem a coluna nova nao pode quebrar ===")
# BUG REAL 2026-08-24 (introduzido e pego ao vivo nesta mesma sessão): ao
# adicionar `flat_confirmado_desde` em COLUNAS_POSICOES_ABERTAS, o parquet
# de PRODUÇÃO (gravado antes da coluna existir) fez os 3 syncs levantarem
# `KeyError: ['flat_confirmado_desde'] not in index` a cada ciclo, em
# `df_outras_contas[COLUNAS_POSICOES_ABERTAS]`. Não apareceu nos testes 1-8
# porque todos semeiam DataFrame novo JÁ com a coluna. Corrigido com o shim
# `persistencia._com_colunas_novas_posicao` (aplicado na LEITURA).
semear_posicao_aberta()
# simula o parquet legado: grava SEM a coluna nova, direto no disco
legado = persistencia.carregar_posicoes_abertas().drop(columns=["flat_confirmado_desde"])
legado.to_parquet(persistencia._caminho_posicoes_abertas(), index=False)
cru = pd.read_parquet(persistencia._caminho_posicoes_abertas())
checar("pre-condicao: parquet no disco realmente NAO tem a coluna",
       "flat_confirmado_desde" not in cru.columns)

recarregado = persistencia.carregar_posicoes_abertas()
checar("carregar_posicoes_abertas injeta a coluna faltante (shim de migracao)",
       "flat_confirmado_desde" in recarregado.columns)

try:
    dt.sincronizar_posicoes_ninjatrader(CONTA, {}, [], flat_confirmado={ATIVO},
                                        fallback_saida={ATIVO: ULTIMO_FILL})
    checar("sync roda contra parquet legado sem KeyError", True)
except KeyError as e:
    checar("sync roda contra parquet legado sem KeyError", False, f"(KeyError {e})")

print("\n" + "=" * 60)
if falhas:
    print(f"  {len(falhas)} FALHA(S): {falhas}")
    sys.exit(1)
print("  TODOS OS TESTES PASSARAM")
