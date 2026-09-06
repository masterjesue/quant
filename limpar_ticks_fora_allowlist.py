# -*- coding: utf-8 -*-
"""
limpar_ticks_fora_allowlist.py — remove o tick de símbolos que o SQ não usa

CONTEXTO (achado 03 da varredura de performance, 2026-09-06). Até
2026-09-06 o `ctrader_sync_worker` persistia o tick de TODOS os símbolos que a
corretora manda no stream de spot — 1.071 pastas em
`data/base_processada/ticks/`, 1,15 GB, com ZECUSD, HYPEUSD, TAOUSD, GBPTRY,
XAUJPY, GBPNOK... contra os 4 ativos que o sistema realmente usa. O vazamento
já está fechado no código (filtro por
`contas_ativos.ativos_com_tick_persistencia()`); este script só limpa o que
ficou para trás.

SEGURO POR PADRÃO: sem argumento nenhum ele é DRY-RUN — lista o que apagaria e
não toca em nada. Só apaga de verdade com `--apagar`.

    python limpar_ticks_fora_allowlist.py             # so mostra (dry-run)
    python limpar_ticks_fora_allowlist.py --apagar    # apaga de verdade

O que ele NUNCA apaga:
  - qualquer ativo em `contas_ativos.ativos_com_tick_persistencia()`
    (hoje EURUSD/WDO/WIN/XAUUSD);
  - qualquer ativo listado no cadastro de Ativos, mesmo sem flag de tick —
    a flag pode ser ligada depois e o histórico seria perdido à toa;
  - qualquer coisa que não seja uma pasta dentro de `ticks/`.
"""
import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import contas_ativos
import persistencia


def _tamanho_pasta(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apagar", action="store_true",
                    help="apaga de verdade (sem isso é só simulação)")
    args = ap.parse_args()

    raiz = persistencia._caminho_base() / "ticks" if hasattr(persistencia, "_caminho_base") \
        else Path("data/base_processada/ticks")
    if not raiz.exists():
        print(f"[limpeza] pasta de tick não encontrada: {raiz}")
        return 1

    manter = set(contas_ativos.ativos_com_tick_persistencia())
    # Rede de segurança: nunca apagar histórico de um ativo CADASTRADO, mesmo
    # que a flag de tick esteja desligada agora — ligar a flag depois não
    # traria o histórico de volta.
    try:
        manter |= set(contas_ativos.listar_ativos()["nome_broker"].dropna().tolist())
    except Exception:
        print("[limpeza] AVISO: não consegui ler o cadastro de Ativos; "
              "seguindo só com a allowlist de tick.")

    print(f"[limpeza] pasta: {raiz}")
    print(f"[limpeza] MANTER ({len(manter)}): {', '.join(sorted(manter))}")
    print()

    alvos = []
    for p in sorted(raiz.iterdir()):
        if not p.is_dir() or p.name in manter:
            continue
        alvos.append((p, _tamanho_pasta(p)))

    if not alvos:
        print("[limpeza] nada a remover — a pasta de tick já está limpa.")
        return 0

    total = sum(t for _, t in alvos)
    maiores = sorted(alvos, key=lambda x: -x[1])[:15]
    print(f"[limpeza] {len(alvos)} pasta(s) fora do cadastro, {total/1048576:.1f} MB")
    print("[limpeza] as maiores:")
    for p, t in maiores:
        print(f"            {t/1048576:8.1f} MB  {p.name}")
    if len(alvos) > len(maiores):
        print(f"            ... e mais {len(alvos)-len(maiores)} pasta(s)")
    print()

    if not args.apagar:
        print("[limpeza] DRY-RUN — nada foi apagado.")
        print("[limpeza] Para apagar de verdade: "
              "python limpar_ticks_fora_allowlist.py --apagar")
        return 0

    removidas = falhas = 0
    for p, _ in alvos:
        try:
            shutil.rmtree(p)
            removidas += 1
        except Exception as e:
            falhas += 1
            print(f"[limpeza] falhou em {p.name}: {type(e).__name__}: {e}")

    print(f"[limpeza] removidas {removidas} pasta(s), {total/1048576:.1f} MB liberados.")
    if falhas:
        print(f"[limpeza] {falhas} falha(s) — provavelmente arquivo em uso "
              f"(OneDrive/worker aberto). Rode de novo com o sistema parado.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
