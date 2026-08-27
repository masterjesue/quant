"""
Testa a Fase 5 (Personalizar Dashboard, 2026-08-26): a regra de ordenação
dos blocos e a persistência da preferência.

O que precisa valer:
  1. sem preferência salva -> ordem natural do código, tudo visível
  2. ordem salva parcial -> os salvos primeiro, o resto atrás na ordem natural
  3. `ocultos` some da lista final
  4. slug que não existe mais no código é ignorado (config velha não quebra)
  5. **bloco NOVO nasce VISÍVEL e no fim** — o modo de falha mais perigoso
     desta feature: se um card criado depois de o Jesué salvar um layout
     nascesse invisível, ele nunca saberia que o card existe
  6. `definir_dashboard_layout`/`dashboard_layout` fazem round-trip
  7. config gravada por uma versão ANTIGA (sem a chave `dashboard_layout`,
     ou com ela pela metade) não quebra a leitura

Roda direto: `python testes/teste_personalizar_dashboard.py`. Sai != 0 se falhar.
"""
import io
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config_operacional as co  # noqa: E402

falhas = []


def checar(cond, msg):
    print(('  OK   ' if cond else '  FALHA') + f'  {msg}')
    if not cond:
        falhas.append(msg)


# `_ordenar_blocos` mora em dashboard.py, que NAO pode ser importado num teste
# (o import sobe thread de sync do MT5 e mexe em parquet de producao — ver
# CLAUDE.md). Extrai so a funcao, que e pura.
_fonte = io.open(Path(__file__).resolve().parent.parent / 'dashboard.py',
                 encoding='utf-8').read()
_ini = _fonte.index('def _ordenar_blocos')
_fim = _fonte.index('def _blocos_alltime')
_ns: dict = {}
exec(_fonte[_ini:_fim], _ns)
_ordenar_blocos = _ns['_ordenar_blocos']

TODOS = ['a', 'b', 'c', 'd']

print('\n=== ordem natural quando nao ha preferencia ===')
checar(_ordenar_blocos(TODOS, [], []) == ['a', 'b', 'c', 'd'],
       'sem config -> ordem do codigo')

print('\n=== ordem salva parcial ===')
checar(_ordenar_blocos(TODOS, ['c', 'a'], []) == ['c', 'a', 'b', 'd'],
       "salvos primeiro ('c','a'), resto atras na ordem natural")

print('\n=== ocultos ===')
checar(_ordenar_blocos(TODOS, ['c', 'a'], ['b']) == ['c', 'a', 'd'],
       "'b' oculto sai da lista final")
checar(_ordenar_blocos(TODOS, [], ['a', 'b', 'c', 'd']) == [],
       'esconder tudo -> lista vazia, sem erro')

print('\n=== config velha nao quebra ===')
checar(_ordenar_blocos(TODOS, ['zumbi', 'c'], []) == ['c', 'a', 'b', 'd'],
       'slug que nao existe mais e ignorado')
checar(_ordenar_blocos(TODOS, [], ['fantasma']) == ['a', 'b', 'c', 'd'],
       'oculto que nao existe mais nao afeta nada')

print('\n=== bloco NOVO nasce visivel e no fim (o caso mais perigoso) ===')
# Config salva quando so existiam a/b/c; depois o codigo ganhou 'd'.
resultado = _ordenar_blocos(TODOS, ['c', 'b', 'a'], [])
checar(resultado == ['c', 'b', 'a', 'd'], f"'d' entra no fim -> veio {resultado}")
checar('d' in resultado, "'d' NAO pode nascer invisivel so por nao estar na config")

print('\n=== persistencia (round-trip em scratch) ===')
scratch = Path(tempfile.mkdtemp(prefix='teste_personalizar_'))
co._caminho = lambda: scratch / 'config_operacional.json'
co._caminho_lock = lambda: scratch / '.config.lock'
try:
    checar(co.dashboard_layout() == {'ocultos': [], 'ordem': []},
           'arquivo inexistente -> padrao vazio, sem erro')

    co.definir_dashboard_layout(ocultos=['sessoes'], ordem=['erros', 'sessoes'])
    lido = co.dashboard_layout()
    checar(lido == {'ocultos': ['sessoes'], 'ordem': ['erros', 'sessoes']},
           f'round-trip completo -> veio {lido}')

    # so `ocultos`, sem tocar em `ordem`
    co.definir_dashboard_layout(ocultos=[])
    lido = co.dashboard_layout()
    checar(lido['ocultos'] == [] and lido['ordem'] == ['erros', 'sessoes'],
           'gravar so `ocultos` preserva `ordem`')

    print('\n=== arquivo de versao ANTIGA (sem a chave nova) ===')
    io.open(scratch / 'config_operacional.json', 'w', encoding='utf-8').write(
        json.dumps({'modo_aprendizagem': True}))
    lido = co.dashboard_layout()
    checar(lido == {'ocultos': [], 'ordem': []},
           f'config sem `dashboard_layout` -> padrao, sem KeyError -> veio {lido}')
    checar(co.carregar()['modo_aprendizagem'] is True,
           'as outras chaves da config antiga sobrevivem intactas')

    io.open(scratch / 'config_operacional.json', 'w', encoding='utf-8').write(
        json.dumps({'dashboard_layout': {'ocultos': ['x']}}))
    lido = co.dashboard_layout()
    checar(lido == {'ocultos': ['x'], 'ordem': []},
           f'`dashboard_layout` pela metade -> completa o que falta -> veio {lido}')
finally:
    shutil.rmtree(scratch, ignore_errors=True)

print('\n=== os slugs do registry batem com os construtores ===')
m = re.search(r'_BLOCOS_PERSONALIZAVEIS = \[(.*?)\]', _fonte, re.S)
slugs_registry = set(re.findall(r"\('([a-z_]+)',", m.group(1)))
corpo = _fonte[_fonte.index('construtores = {'):_fonte.index('cfg = _layout_efetivo(layout)')]
slugs_construtores = set(re.findall(r"^\s+'([a-z_]+)':", corpo, re.M))
checar(slugs_registry == slugs_construtores,
       f'registry x construtores batem — registry-only={slugs_registry - slugs_construtores}, '
       f'construtores-only={slugs_construtores - slugs_registry}')

print()
if falhas:
    print(f'### {len(falhas)} FALHA(S):')
    for f in falhas:
        print(f'  - {f}')
    sys.exit(1)
print('### tudo OK')
