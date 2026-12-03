# Roteiro — estudos para o indicador mostrar onde o preço está barato/caro

> Escrito em 2026-09-01, depois que `estudos/price_regions.py` fechou as duas
> perguntas de entrada. Ordena o que fazer a seguir, com o porquê de cada um.
> Cada estudo aqui é **decidível**: tem uma pergunta com resposta possível, um
> alvo mensurável, e um critério de "deu certo / não deu".

---

## De onde a gente está partindo

`price_regions.py` (6 ativos, 2 mercados) estabeleceu três coisas:

1. **Existe vantagem de reversão real.** Excesso sobre o nulo de permutação de
   **+0,11 a +0,19 ATR em 5 dos 6 ativos** (XAUUSD o fraco, +0,05).
2. **Nenhum % redondo é especial.** Redondo empata com deslocado nos 6.
3. **A distância sozinha não discrimina.** Em ADR a curva é plana (~0,10–0,18).

A conclusão que orienta tudo abaixo: **o filtro não é ONDE o nível está — é EM
QUE SITUAÇÃO o preço chega nele.** Todo estudo daqui pra frente é uma busca por
condicionantes, não por porcentagens.

E uma mudança de enquadramento que o Jesué trouxe e vale adotar: o objeto não é
uma *linha*, é um **mapa de barato/caro**. Isso abre uma estatística melhor —
dá pra atribuir a cada região uma **probabilidade calibrada**, que é exatamente
o "embasamento" que o indicador precisa mostrar.

---

## O que já temos de matéria-prima

| Fonte | Cobertura |
|---|---|
| WIN / WDO | M5 ~520 pregões · M1 ~180/128 pregões · tick ~30 dias (fronte, MT5) |
| XAUUSD / US100 / USDJPY | M5 ~920 pregões (Dukascopy, set/2023→) — **extensível a 2003/2011** |
| EURUSD | 1 ano (cTrader) — **pendente** re-baixar via Dukascopy |
| Motor de features (já calculado nos parquets) | `pivo_imediato_*` (S/R), `tipo_candle`, `corpo_pct`, `sombra_*`, `fase_tendencia`, `topo/fundo_forte`, `atr`, `amplitude_rel_atr`, `janela_pregao`, `sessao`, `delta`/`vol_comprador`/`vol_vendedor` (só B3) |
| Journal real | 287 trades, ~145 com hora + preço de entrada |

---

## Estudo 1 — Mapa de extremo do dia (**o principal**)

**A pergunta, em português:** *"O preço está aqui, nesta hora, com o dia já tendo
andado tanto. Qual a chance de este ser o ponto mais barato que vou ver hoje?"*

É a tradução literal e honesta de "está barato". E vira um número que o
indicador pode escrever na tela.

**Alvo (binário, por barra):** o preço não vai mais que `0,10×ADR` **abaixo**
daqui até o fechamento. (Versão de venda: não vai mais que 0,10×ADR acima.)
Repare que é sobre o **resto do dia**, não o dia inteiro — é a pergunta que o
operador tem de fato às 11h.

**Condicionantes (os eixos do mapa):**
- distância da baseline, em ADR (não em %)
- hora do pregão
- quanto do ADR o dia já consumiu até ali
- direção do dia até ali (acima/abaixo da baseline)

**Saída:** uma tabela de probabilidade por célula + **curva de calibração**
(previsto × realizado) fora da amostra. Se a calibração fechar, o indicador
passa a poder dizer: *"aqui, historicamente, 31% das vezes foi o piso do resto
do dia — base de 1.240 observações"*. Isso é embasamento de verdade, não um
score inventado.

**Critério de sucesso:** a probabilidade tem que (a) variar de forma
substancial entre células — se for 25% em todo lugar, não informa nada — e
(b) bater a calibração fora da amostra. As duas, não uma.

**Cuidado que não pode faltar:** barras do mesmo dia são altamente
correlacionadas. O número de observações é enganoso — o IC tem que sair de
**bootstrap em blocos por dia**, e a validação tem que ser **por ano**, não
aleatória.

---

## Estudo 2 — Decomposição de borda incremental

**A pergunta:** *quanto cada ingrediente adiciona, isolado dos outros?*

Uma tabela, e só. Cada linha acrescenta uma condição:

| Condição acumulada | vantagem | n |
|---|---|---|
| entrada em barra aleatória | ~0 | — |
| + tocou uma região (qualquer) | ? | |
| + o dia já consumiu ≥ 0,8×ADR | ? | |
| + é o 1º toque do dia naquela região | ? | |
| + a chegada foi rápida (≤ 5 barras) | ? | |
| + tem pivô imediato do motor a ≤ 0,15×ADR | ? | |
| + o candle do toque é pin/engolfo | ? | |

**Por que importa:** diz o que manter e o que é decoração. Se "1º toque" não
adiciona nada, para de filtrar por isso. É o estudo de melhor razão
valor/esforço da lista, porque reaproveita o motor de `price_regions.py` quase
inteiro.

---

## Estudo 3 — Gap e regime de volatilidade

Dois cortes binários que provavelmente reorganizam o mapa todo:

- **Gap de abertura**: quando o dia abre além de uma região, a referência do dia
  anterior já nasce "usada". A hipótese é que o mapa inteiro se desloca — e a
  spec original (§10) já mandava reportar gap à parte.
- **Regime**: ADR do dia acima/abaixo da mediana dos últimos 60 pregões. Em
  regime alto o preço estica e não volta (é o que se viu no XAUUSD e no USDJPY
  além de 1,5×ADR, onde a vantagem **inverte de sinal**).

**Critério:** se a vantagem inverter de sinal entre os regimes, o indicador
precisa de um modo por regime — e isso é uma mudança de produto, não um ajuste.

---

## Estudo 4 — Confluência com o motor de features

O repositório já sabe que é aqui que mora a borda (`just_confluencia`:
*"só região = borda ZERO; o edge é o candle + confluência"*). Falta medir isso
dentro do arcabouço novo, com nulo:

- `pivo_imediato_acima/abaixo` + `_idade` → a região coincide com um topo/fundo
  estrutural ainda válido?
- `tipo_candle` no toque (pin, engolfo, exaustão)
- `fase_tendencia` (a favor × contra)
- `delta` / `vol_comprador` vs `vol_vendedor` — **só WIN/WDO**, e olho no bug
  de tick truncado já registrado em memória

**Critério:** cada confluência tem que passar no mesmo nulo de permutação. Uma
confluência que só aparece sem nulo não entra no indicador.

---

## Estudo 5 — O mapa contra o journal do Jesué

**A pergunta:** *onde você comprou e vendeu, em relação ao que o mapa diz?*

Cruza os ~145 trades com hora e preço contra a superfície do Estudo 1. Três
saídas, todas acionáveis:
- os ganhadores se concentram nas células "baratas"? (se sim, o mapa descreve
  algo que você já faz por intuição — e dá pra sistematizar)
- os perdedores se concentram em células neutras ou invertidas?
- existe célula boa que você **nunca** opera? (é a oportunidade mais barata de
  todas: melhorar sem mudar de método)

Amostra é pequena (~145) — vale como **descritivo**, não como prova. Reportar
com selo de amostra e sem transformar em regra.

---

## Estudo 6 — A camada de tick (15s)

O estudo de 3 etapas já achou que **o M5 superestima ~0,5R** contra tick. Isso é
um aviso sério: tudo medido em M5 aqui pode estar otimista pelo mesmo motivo
(a barra de 5 min esconde a ordem em que máxima e mínima aconteceram).

**Pergunta:** quanto da vantagem medida em M5 sobrevive quando a excursão é
reconstruída tick a tick?

**Dado:** B3 só tem ~30 dias do contrato-fronte; Dukascopy tem tick de FX desde
2022 (`dukascopy_loader.baixar_ticks` é stub, é a Fase 2 do motor). Então dá
pra responder bem em XAU/EUR/US100 e só indicativamente em WIN/WDO.

**Critério:** se a vantagem cair mais que a metade, todo número de M5 vira
"limite superior" e o relatório precisa dizer isso.

---

## Estudo 7 — O mapa muda com o tempo?

Com XAUUSD e US100 dá pra ir a 2018 (e 2011 no Nasdaq) via Dukascopy. A
pergunta é se o mapa de 2019 se parece com o de 2025. Se não se parecer, a
janela de calibração do indicador tem que ser móvel, não fixa — e isso é um
requisito de implementação, não um detalhe.

---

## O que o dado NÃO permite (registrar pra não tentar)

- **MNQ de verdade.** Só o proxy US100 (CFD, sem RTH e sem ajuste). MNQ real
  fundo exige FirstRate Data / Databento.
- **Baseline por preço de ajuste (Baseline B).** Não há série de settlement.
  Exigiria parser dos arquivos da B3.
- **Book / fluxo de ordens.** Não temos profundidade. `delta` de B3 é
  aproximação por agressor, e só para WIN/WDO.
- **15s com anos de histórico em B3.** A retenção de tick não existe.

---

## Ordem sugerida

1. **Estudo 1** (mapa de extremo) — é o que responde a pergunta do Jesué e o que
   o indicador precisa pra mostrar número com lastro.
2. **Estudo 2** (decomposição) — barato, reaproveita o motor, e diz o que jogar fora.
3. **Estudo 3** (gap/regime) — dois cortes, alto risco de inverter sinal.
4. **Estudo 4** (confluência) — onde a borda apareceu antes.
5. **Estudo 5** (journal) — fecha o laço com a operação real.
6. **Estudos 6 e 7** — validação e vida útil; depois que houver o que validar.

**Disciplina que vale para todos:** nulo de permutação em toda afirmação
positiva; bootstrap em blocos por dia (barras do mesmo dia não são
independentes); validação por ano, nunca aleatória; e separar a hipótese
primária do que é exploratório — com dezenas de cortes, achar um recorte
dramático é o resultado esperado do acaso, não uma descoberta.
