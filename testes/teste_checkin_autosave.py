"""
Testa a Fase 4.6 (2026-08-29) no ponto onde ela pode falhar EM SILENCIO:
o Check-in do Dia perdeu o botao "Salvar" e passou a gravar campo a campo.

Dois modos de falha reais que este teste existe pra impedir:

  A) **Laco de gravacao na montagem.** O Dash dispara callback pra
     componente recem-inserido na arvore. Se os valores com que o
     formulario e montado NAO forem identicos aos que o "eco" guarda, a
     abertura da aba Bem-Estar gravaria sozinha um check-in que o usuario
     nunca tocou — e ainda dispararia toast a cada visita. Por isso a
     montagem e o eco saem da MESMA funcao, e por isso o round-trip
     disco->tela abaixo tem que devolver exatamente o que foi salvo.

  B) **Gravar no dia errado.** O formulario sempre foi montado com os
     valores de HOJE e nada reagia a troca de data; salvar num dia passado
     sobrescrevia aquele dia com os valores de hoje (`salvar_checkin_dia`
     sobrescreve toda chave presente em `campos`, que sao as 10). Com botao
     isso exigia um clique distraido; com auto-save aconteceria sozinho.
     Aqui isso vira contrato: a lista canonica de campos tem que bater com
     as colunas do schema, e as callbacks tem que DERIVAR seus Input/Output
     dessa lista em vez de repetir a ordem na mao.

Roda direto: `python testes/teste_checkin_autosave.py`. Sai != 0 se falhar.
"""
import io
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import persistencia  # noqa: E402
import diario_trade as dt  # noqa: E402

falhas = []


def checar(cond, msg):
    print(('  OK   ' if cond else '  FALHA') + f'  {msg}')
    if not cond:
        falhas.append(msg)


# ---------------------------------------------------------------------------
# `_valores_checkin_do_registro` mora em diario_app_classico.py, que constroi
# um app Dash inteiro no import (e sobe supervisor de processo filho). Mesmo
# padrao de `teste_personalizar_dashboard.py`: extrai o trecho por `exec`, sem
# importar o modulo.
# ---------------------------------------------------------------------------
FONTE = io.open(Path(__file__).resolve().parent.parent / 'diario_app_classico.py',
                encoding='utf-8').read()


def _fatiar(inicio: str, fim: str) -> str:
    a = FONTE.index(inicio)
    b = FONTE.index(fim, a)
    return FONTE[a:b]


escopo = {'pd': pd}
exec(_fatiar('def _num_estrela_ou_padrao', 'def _estrela_rating'), escopo)
exec(_fatiar('CAMPOS_CHECKIN_DIA = [', 'def _construir_diario_bem_estar'), escopo)

CAMPOS_CHECKIN_DIA = escopo['CAMPOS_CHECKIN_DIA']
valores_de = escopo['_valores_checkin_do_registro']

print('\n[1] Defaults de um dia ainda sem registro')
vazio = valores_de({})
chaves = [c for _, c in CAMPOS_CHECKIN_DIA]
mapa = dict(zip(chaves, vazio))
checar(len(vazio) == len(CAMPOS_CHECKIN_DIA), 'devolve um valor por campo canonico')
checar(all(mapa[c] == 3 for c in chaves if c.endswith('_qualidade')),
       'ratings comecam em 3 (mesmo default do widget de icone)')
checar(mapa['sono_hora_dormir'] == '' and mapa['observacoes'] == '',
       'campos de texto comecam vazios (string, nao None — e o que o widget usa)')
checar(mapa['autocuidado_minutos'] is None and mapa['meditacao_minutos'] is None,
       'minutos comecam None (NumberInput vazio)')

print('\n[2] NaN do parquet conta como ausente, nao como valor')
com_nan = valores_de({'sono_qualidade': np.nan, 'observacoes': np.nan})
mapa_nan = dict(zip(chaves, com_nan))
checar(mapa_nan['sono_qualidade'] == 3, 'NaN num rating cai no default, nao vira int(nan)')
checar(mapa_nan['observacoes'] == '', 'NaN num texto vira string vazia')

print('\n[3] A lista canonica bate com o schema persistido')
faltando = [c for c in chaves if c not in dt.COLUNAS_CHECKIN_DIARIO]
checar(not faltando, f'todo campo canonico e coluna real do check-in (fora: {faltando})')

print('\n[4] As callbacks DERIVAM a ordem da lista, nao repetem na mao')
# Se alguem acrescentar um campo ao formulario e listar os Input/Output a mao,
# a ordem dos valores deixa de bater com a das chaves e o auto-save grava
# cada valor na coluna errada — em silencio. Derivar por comprehension torna
# isso impossivel; este teste protege a propriedade.
bloco_auto = _fatiar('def auto_salvar_checkin', 'def salvar_roda_vida')
bloco_reload = _fatiar('def recarregar_checkin_da_data', 'def auto_salvar_checkin')
decorador_auto = FONTE[FONTE.index('@app.callback', FONTE.index('def recarregar_checkin_da_data')
                                    + len('def recarregar_checkin_da_data')):
                       FONTE.index('def auto_salvar_checkin')]
decorador_reload = FONTE[:FONTE.index('def recarregar_checkin_da_data')].rsplit('@app.callback', 1)[-1]
checar('for id_campo, _ in CAMPOS_CHECKIN_DIA' in decorador_auto,
       'auto_salvar_checkin deriva seus Input de CAMPOS_CHECKIN_DIA')
checar('zip(CAMPOS_CHECKIN_DIA, valores)' in bloco_auto,
       'auto_salvar_checkin monta `campos` por zip com a lista canonica')
checar('for id_campo, _ in CAMPOS_CHECKIN_DIA' in decorador_reload,
       'recarregar_checkin_da_data deriva seus Output de CAMPOS_CHECKIN_DIA')
checar("Input('diario-checkin-data', 'value')" in
       FONTE[FONTE.index('def recarregar_checkin_da_data') - 900:
             FONTE.index('def recarregar_checkin_da_data')],
       'recarregar_checkin_da_data e disparada pela troca de data')
checar('obter_checkin_dia(data_str)' in bloco_reload,
       'recarregar_checkin_da_data le o dia ESCOLHIDO, nao "hoje"')

print('\n[5] Round-trip disco -> tela (o guarda-corpo do eco)')
# Se o que volta do disco nao for identico ao que a tela mandou, o eco nunca
# casa e cada montagem/recarga vira uma gravacao nova. Testado contra parquet
# de SCRATCH — nunca producao (regra do CLAUDE.md).
tmp = Path(tempfile.mkdtemp(prefix='sq_checkin_'))
persistencia._caminho_checkin_diario = lambda: tmp / 'checkin.parquet'
persistencia._caminho_checkin_diario_lock = lambda: tmp / 'checkin.lock'

dia = date(2026, 8, 29)
enviado = {
    'sono_qualidade': 4, 'cafe_qualidade': 2, 'agua_qualidade': 5,
    'exercicio_qualidade': 1, 'alimentacao_qualidade': 3,
    'sono_hora_dormir': '23:30', 'sono_hora_acordar': '07:15',
    'autocuidado_minutos': 20, 'meditacao_minutos': 10,
    'observacoes': 'gratidao pelo dia',
}
checar(dt.salvar_checkin_dia(dia, enviado) is True, 'salvar_checkin_dia grava no scratch')

lido = dt.obter_checkin_dia(dia.isoformat()) or {}
de_volta = valores_de(lido)
esperado = [enviado[c] for c in chaves]
checar(de_volta == esperado,
       f'a tela recarregada e IGUAL ao que foi salvo (eco casa) — {de_volta} vs {esperado}')

print('\n[6] Gravar um campo num dia NAO contamina outro dia')
outro = date(2026, 8, 28)
dt.salvar_checkin_dia(outro, {**enviado, 'observacoes': 'outro dia'})
ainda = dt.obter_checkin_dia(dia.isoformat()) or {}
checar((ainda.get('observacoes') or '') == 'gratidao pelo dia',
       'o dia 29 continua com o texto dele depois de gravar o dia 28')

print()
if falhas:
    print(f'{len(falhas)} FALHA(S):')
    for f in falhas:
        print('  - ' + f)
    sys.exit(1)
print('TUDO OK')
