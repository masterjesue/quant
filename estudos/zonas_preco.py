"""
Backtesting da tese de Zonas de Preço (região caro/barato por bissecção de range).

Implementa `roteiro_backtesting_zonas_preco.md`. É um estudo OFFLINE e
READ-ONLY: nada aqui escreve em produção, nada aqui é importado pelo sistema
vivo.

RESULTADO (2026-08-25): tese REFUTADA como filtro operacional. Ver
`estudos/README.md` e o laboratório gerado por este script.

O que é agnóstico à hipótese (journal, fuso, anti-lookahead, tendência,
métricas) vem de `estudos/comum.py`. O que é específico da tese de zonas
(grade binária, macro-regiões, alinhamento, cenários) está aqui.

O pipeline pesado roda em Python; as métricas e segmentações rodam no
laboratório, em JS, para que os filtros sejam livres em vez de pré-cozidos.

Uso:
    python estudos/zonas_preco.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comum  # noqa: E402

PASTA_SAIDA = comum.PASTA_SAIDA

# --- Seção 3 do roteiro: parâmetros padrão (todos configuráveis) -------------
LOOKBACKS_PREGOES = [10, 21, 30, 60]        # Cenário 4 (sensibilidade de janela)
SWING_FRACTAL_K = [2, 3]                    # Cenário 5 + controle de tendência
N_SWINGS_TENDENCIA = 4
TIMEFRAME_MINUTOS = 5                       # M5, único tempo gráfico da base


# ============================================================================
# Seção 4.2 — grade de bissecção BINÁRIA (não Fibonacci)
# ============================================================================

def grid_binario(range_low: float, range_high: float, n: int) -> list[float]:
    """nivel(k, n) = low + (k / 2^n) * (high - low), para k = 0..2^n."""
    passos = 2 ** n
    return [range_low + (k / passos) * (range_high - range_low) for k in range(passos + 1)]


def classificar_zona_fina(pos: float, n: int = 3) -> int:
    """Zona 1..2^n. `pos` é a posição relativa dentro do range."""
    passos = 2 ** n
    return int(min(max(np.floor(pos * passos) + 1, 1), passos))


def classificar_macro_regiao(pos: float) -> str:
    """Seção 4.4 — bandas FIXAS em fração do range (independem de grid_depth,
    que só muda a granularidade da zona fina testada no Cenário 6)."""
    if pos < 0.25:
        return "Discount Forte"
    if pos < 0.375:
        return "Discount"
    if pos <= 0.625:
        return "Neutra"
    if pos <= 0.75:
        return "Premium"
    return "Premium Forte"


def classificar_alinhamento(direcao: str, macro: str) -> str:
    """Seção 4.5 — alinhamento entre a direção do trade e a tese."""
    if macro == "Neutra":
        return "Neutro"
    premium = macro in ("Premium", "Premium Forte")
    discount = macro in ("Discount", "Discount Forte")
    venda = direcao == "short"
    if (venda and premium) or (not venda and discount):
        return "Alinhado"
    return "Contra-tese"


# ============================================================================
# Seção 4.1 / 6 — range, sempre sobre janela anti-lookahead
# ============================================================================

def range_calendario(candles: pd.DataFrame, t_entrada: pd.Timestamp,
                     lookback_pregoes: int) -> tuple[float, float, pd.Timestamp] | None:
    """Range = high/low das últimas N sessões de pregão."""
    janela = comum.janela_fechada_antes(candles, t_entrada, TIMEFRAME_MINUTOS)
    sub = comum.pregoes_ate(janela, lookback_pregoes)
    if sub.empty:
        return None
    return float(sub["low"].min()), float(sub["high"].max()), sub["datetime"].max()


def range_estrutural(candles: pd.DataFrame, t_entrada: pd.Timestamp, k: int,
                     lookback_max_pregoes: int = 60
                     ) -> tuple[float, float, pd.Timestamp] | None:
    """Cenário 5 — range da última perna de swing (último topo confirmado x
    último fundo confirmado), em vez de N pregões fixos. Evita o problema de
    "grid desatualizado" notado no Print 4."""
    janela = comum.janela_fechada_antes(candles, t_entrada, TIMEFRAME_MINUTOS)
    sub = comum.pregoes_ate(janela, lookback_max_pregoes)
    if sub.empty:
        return None
    swings = comum.detectar_swings(sub, k)
    topos = [s for s in swings if s["tipo"] == "topo"]
    fundos = [s for s in swings if s["tipo"] == "fundo"]
    if not topos or not fundos:
        return None
    hi, lo = topos[-1]["preco"], fundos[-1]["preco"]
    if hi <= lo:
        return None
    return lo, hi, sub["datetime"].max()


# ============================================================================
# Seção 7 — pipeline
# ============================================================================

def montar_dataset() -> dict:
    trades, diag = comum.carregar_trades_elegiveis()
    saida_trades = []
    fusos = {}
    fora_da_base = 0
    falhas_range = 0
    assert_ok = 0

    for ativo in sorted(trades["ativo"].unique()):
        candles = comum.carregar_candles(ativo)
        if candles is None:
            continue

        g = trades[trades["ativo"] == ativo].copy()
        dentro = g[g["datetime_entrada"] <= candles["datetime"].max()]
        if dentro.empty:
            # Nenhum trade deste ativo cai dentro da cobertura de candles —
            # não há como validar o fuso nem calcular range. Some do estudo,
            # mas registrado (Seção 10: nada é excluído em silêncio).
            fora_da_base += len(g)
            continue

        offset, taxa = comum.descobrir_offset_fuso(dentro, candles, TIMEFRAME_MINUTOS)
        fusos[ativo] = {"offset_horas": offset, "taxa_validacao": round(taxa, 4),
                        "n_validado": int(len(dentro))}
        # Seção 5.3: se o alinhamento de fuso não for evidente, o estudo
        # inteiro fica sem chão — falha alto em vez de seguir em silêncio.
        assert taxa >= 0.85, (
            f"{ativo}: melhor alinhamento de fuso só bateu {taxa:.1%} dos preços "
            f"dentro da candle (offset {offset:+d}h). Base inconsistente."
        )

        h1 = comum.resample_h1(candles)

        for _, tr in g.iterrows():
            t_local = tr["datetime_entrada"] + pd.Timedelta(hours=offset)
            if t_local > candles["datetime"].max():
                fora_da_base += 1
                continue

            posicoes = {}
            for lb in LOOKBACKS_PREGOES:
                r = range_calendario(candles, t_local, lb)
                if r is None:
                    continue
                lo, hi, t_max = r
                comum.afirmar_sem_lookahead(t_max, t_local, TIMEFRAME_MINUTOS,
                                            f"trade {tr['id_trade']}")
                assert_ok += 1
                if hi <= lo:
                    continue
                posicoes[f"cal_{lb}"] = round((tr["preco_entrada"] - lo) / (hi - lo), 6)
                posicoes[f"cal_{lb}_lo"] = round(lo, 2)
                posicoes[f"cal_{lb}_hi"] = round(hi, 2)

            for k in SWING_FRACTAL_K:
                r = range_estrutural(candles, t_local, k)
                if r is None:
                    continue
                lo, hi, t_max = r
                comum.afirmar_sem_lookahead(t_max, t_local, TIMEFRAME_MINUTOS,
                                            f"trade {tr['id_trade']}")
                assert_ok += 1
                posicoes[f"est_k{k}"] = round((tr["preco_entrada"] - lo) / (hi - lo), 6)
                posicoes[f"est_k{k}_lo"] = round(lo, 2)
                posicoes[f"est_k{k}_hi"] = round(hi, 2)

            if not any(key.startswith("cal_") and not key.endswith(("_lo", "_hi"))
                       for key in posicoes):
                falhas_range += 1
                continue

            tend = {}
            h1_antes = h1[h1["datetime"] + pd.Timedelta(hours=1) <= t_local]
            for k in SWING_FRACTAL_K:
                if len(h1_antes) < 4 * k + 4:
                    tend[f"k{k}"] = "indefinida"
                    continue
                tend[f"k{k}"] = comum.classificar_tendencia(
                    comum.detectar_swings(h1_antes.tail(400), k), N_SWINGS_TENDENCIA)

            tags = tr.get("estrategia_tags")
            if isinstance(tags, np.ndarray):
                tags = tags.tolist()
            elif tags is None or (isinstance(tags, float) and pd.isna(tags)):
                tags = []
            elif isinstance(tags, str):
                tags = [tags]

            stop = tr.get("stop_pontos")
            res_pts = tr.get("resultado_pontos")
            r_mult = (float(res_pts) / float(stop)
                      if stop and not pd.isna(stop) and stop != 0 and not pd.isna(res_pts)
                      else None)

            saida_trades.append({
                "id": int(tr["id_trade"]),
                "data": str(tr["data_op"]),
                "entrada": tr["datetime_entrada"].isoformat(),
                "ativo": ativo,
                "contrato": tr.get("contrato") or "",
                "direcao": tr["tipo_operacao"],
                "preco_entrada": float(tr["preco_entrada"]),
                "preco_saida": (float(tr["preco_saida"])
                                if pd.notna(tr.get("preco_saida")) else None),
                "resultado_pontos": float(res_pts) if pd.notna(res_pts) else 0.0,
                "saldo": float(tr["saldo_operacao_reais"]),
                "r_multiple": round(r_mult, 4) if r_mult is not None else None,
                "tipo_saida": tr.get("tipo_saida") or "",
                "simulado": bool(tr.get("is_simulated")),
                "fonte": tr.get("fonte_registro") or "",
                "tags": tags,
                "pos": posicoes,
                "tend": tend,
            })

    diag["exclusoes"]["fora_da_cobertura_de_candles"] = fora_da_base
    diag["exclusoes"]["range_nao_calculavel"] = falhas_range
    diag["n_analisado"] = len(saida_trades)
    diag["fusos_detectados"] = fusos
    diag["asserts_antilookahead_ok"] = assert_ok
    diag["cenario_7_sr_forte"] = (
        "NÃO EXECUTÁVEL — os campos nivel_sr_tipo e nivel_sr_forte estão 100% "
        "nulos no journal e nivel_sr_referencia só tem 7 registros. A "
        "confluência com S/R forte não pode ser testada com o dado atual."
    )
    return {"meta": diag, "trades": saida_trades}


# ============================================================================
# Testes do estudo (critério de aceite, Seção 12)
# ============================================================================

def teste_classificacao() -> list[dict]:
    """Teste de regressão da lógica de classificação contra as tabelas das
    Seções 4.3 / 4.4 / 4.5 — é isto que o critério de aceite realmente
    protege: que a grade e as bandas estejam implementadas como escritas."""
    casos = [
        (0.05, 1, "Discount Forte"), (0.20, 2, "Discount Forte"),
        (0.30, 3, "Discount"), (0.40, 4, "Neutra"),
        (0.55, 5, "Neutra"), (0.70, 6, "Premium"),
        (0.80, 7, "Premium Forte"), (0.95, 8, "Premium Forte"),
        (0.375, 4, "Neutra"), (0.625, 6, "Neutra"), (0.750, 7, "Premium"),
    ]
    out = []
    for pos, zona_esp, macro_esp in casos:
        zona, macro = classificar_zona_fina(pos, 3), classificar_macro_regiao(pos)
        out.append({"pos": pos, "zona": zona, "zona_esperada": zona_esp,
                    "macro": macro, "macro_esperada": macro_esp,
                    "passou": zona == zona_esp and macro == macro_esp})
    for direcao, macro, esperado in [
        ("short", "Premium Forte", "Alinhado"), ("long", "Discount Forte", "Alinhado"),
        ("short", "Discount Forte", "Contra-tese"), ("long", "Premium", "Contra-tese"),
        ("short", "Neutra", "Neutro"), ("long", "Neutra", "Neutro"),
    ]:
        obtido = classificar_alinhamento(direcao, macro)
        out.append({"pos": f"{direcao}/{macro}", "zona": obtido, "zona_esperada": esperado,
                    "macro": obtido, "macro_esperada": esperado, "passou": obtido == esperado})
    niveis = grid_binario(0.0, 1000.0, 3)
    esperados = [0, 125, 250, 375, 500, 625, 750, 875, 1000]
    out.append({"pos": "grid_binario(n=3)", "zona": niveis, "zona_esperada": esperados,
                "macro": "-", "macro_esperada": "-",
                "passou": [round(x) for x in niveis] == esperados})
    return out


def reconciliar_anexo_a() -> list[dict]:
    """Anexo A pede que os 2 casos-semente batam com a leitura manual dos
    prints. Eles NÃO batem — e a inconsistência é determinável sem conhecer
    o range, porque cada caso declara um nível de grade e o preço de entrada.

    Os dois níveis citados (0,75 = 29.561,75 e 0,625 = 29.172,00) são de
    pregões diferentes (21/08 e 24/08) e o próprio roteiro usa
    `atualizacao_grid = "a_cada_candle"`, então a grade se move entre eles:
    não dá para resolver low/high combinando os dois. O que dá para afirmar
    é a desigualdade."""
    return [
        {
            "caso": "Trade 1 — Topo Duplo M (vencedor)",
            "observado": "entrada ≈29.480 está ABAIXO do nível 0,75 (29.561,75)",
            "implica": "posicao_relativa < 0,750",
            "macro_possivel": "Premium (0,625–0,75) ou menor",
            "macro_esperada_no_anexo": "Premium Forte (> 0,75)",
            "consistente": False,
        },
        {
            "caso": "Trade 2 — OCO (perdedor)",
            "observado": "entrada ≈29.225 está ACIMA do nível 0,625 (29.172,00)",
            "implica": "posicao_relativa > 0,625",
            "macro_possivel": "Premium ou Premium Forte",
            "macro_esperada_no_anexo": "Neutra (0,375–0,625)",
            "consistente": False,
        },
    ]


if __name__ == "__main__":
    # Windows/cp1252 mata thread em print de caractere não-latino1 (ver CLAUDE.md)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    PASTA_SAIDA.mkdir(parents=True, exist_ok=True)

    print("=== Teste de classificacao (Secoes 4.2 / 4.3 / 4.4 / 4.5) ===")
    testes = teste_classificacao()
    falhas = [t for t in testes if not t["passou"]]
    for t in falhas:
        print(f"  [FALHOU] {t['pos']}: obteve {t['zona']}/{t['macro']}, "
              f"esperado {t['zona_esperada']}/{t['macro_esperada']}")
    print(f"  {len(testes) - len(falhas)}/{len(testes)} passaram")
    assert not falhas, "logica de classificacao diverge das tabelas do roteiro"
    print()

    print("=== Reconciliacao Anexo A ===")
    anexo = reconciliar_anexo_a()
    for r in anexo:
        print(f"  [{'ok' if r['consistente'] else 'INCONSISTENTE'}] {r['caso']}")
        print(f"      {r['observado']}  ->  {r['implica']}")
        print(f"      possivel: {r['macro_possivel']} | anexo diz: {r['macro_esperada_no_anexo']}")
    print()

    print("=== Pipeline ===")
    dados = montar_dataset()
    dados["meta"]["teste_classificacao"] = {"total": len(testes), "falhas": len(falhas)}
    dados["meta"]["reconciliacao_anexo_a"] = anexo

    destino = PASTA_SAIDA / "dataset_zonas_preco.json"
    destino.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")

    m = dados["meta"]
    print(f"  journal total ............ {m['total_journal']}")
    for chave, valor in m["exclusoes"].items():
        print(f"  excluido/{chave:32s} {valor}")
    print(f"  ANALISADO ................ {m['n_analisado']}")
    print(f"  asserts anti-lookahead ... {m['asserts_antilookahead_ok']} (todos passaram)")
    print(f"  fusos .................... {m['fusos_detectados']}")
    print(f"\n  -> {destino}")

    csv_destino = PASTA_SAIDA / "dataset_zonas_preco.csv"
    plano = []
    for t in dados["trades"]:
        linha = {k: v for k, v in t.items() if k not in ("pos", "tend", "tags")}
        linha["tags"] = "|".join(t["tags"])
        linha.update({f"pos_{k}": v for k, v in t["pos"].items()})
        linha.update({f"tend_{k}": v for k, v in t["tend"].items()})
        plano.append(linha)
    pd.DataFrame(plano).to_csv(csv_destino, index=False, encoding="utf-8-sig")
    print(f"  -> {csv_destino}")

    lab = comum.gerar_lab(Path(__file__).resolve().parent / "lab_template.html",
                          dados, PASTA_SAIDA / "lab_zonas_preco.html")
    print(f"  -> {lab}")
