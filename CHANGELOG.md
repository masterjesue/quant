# Changelog

Registro cronológico das mudanças relevantes no sistema. Objetivo: dar
contexto rápido do "porquê" de cada decisão, para consulta futura e para
alimentar a documentação completa quando ela for gerada. Não é um log de
commits — é um log de decisões e correções.

Formato de cada entrada: data, módulo(s) afetado(s), o que mudou e por quê.

---

## ⚠️ Cuidado operacional — `import dashboard` tem efeito colateral

`dashboard.py:127` chama `threading.Thread(target=carregar_bases,
daemon=True).start()` **no nível do módulo**, fora de
`if __name__=='__main__':` — é assim que o dashboard atualiza sozinho ao
abrir no browser, por design. Mas isso significa que **qualquer `import
dashboard`** (inclusive scripts de teste/diagnóstico ad-hoc, REPL, etc.)
já dispara uma atualização incremental via MT5 em background, escrevendo
no parquet. Se outro processo estiver lendo/escrevendo o mesmo parquet ao
mesmo tempo (outra sessão de teste, o próprio dashboard já aberto), corre
risco real de corromper o arquivo (aconteceu em 2026-07-02 — ver entrada
datada abaixo). **Nunca `import dashboard` de um script solto pra
inspecionar funções — chame só o necessário via subprocess isolado, ou
copie a lógica pontual sem importar o módulo inteiro.**

---

## Pendências conhecidas (deixadas para depois, de propósito)

Lista viva — mover pra uma entrada datada quando resolvida, apagar daqui.

- ~~**[Bug de design] Sinal intradiário só detectava 1 ciclo por dia**~~ —
  **corrigido em 2026-07-02** (ver entrada datada abaixo), validado contra
  o caso real WDO 5.231,50.

- ~~**[Ideia registrada] Calendário econômico**~~ — **implementado em
  2026-07-04** (`calendario_economico.py`, ver entrada datada abaixo).

- ~~**[Verificação pendente] Sinal intradiário novo vs. gráfico do
  diário**~~ — **conferido em 2026-07-04** candle a candle (ver entrada
  datada abaixo) — bate exatamente com `image76.png`.

- ~~**[Calibração pendente] Pesos do sinal intradiário nunca
  validados**~~ — **calibrados em 2026-07-04** via backtest empírico (ver
  entrada datada abaixo): `PESO_ROMPIMENTO_INTRADAY` 12→9,
  `PESO_ROMPIMENTO_INTRADAY_PULLBACK` 18→15.

- **[Arquitetural, parcialmente endereçado] Rompimento estrutural
  (`_status`) ainda ancorado no último toque de TODA a base histórica
  (`posmax`).** Continua só reconhecendo o rompimento *definitivo* de uma
  zona (quando ela nunca mais é tocada em todo o dataset) — mas isso
  agora é uma limitação aceita conscientemente, porque o sinal
  intradiário (`_rompimento_hoje`) cobre a pergunta "isso rompeu HOJE?"
  que é a que importa pro dia a dia. Não mexer no `posmax` sem motivo novo.

- ~~**[Calibração pendente] `IDADE_MINIMA_NIVEL_FORTE`/
  `TOQUES_MINIMOS_NIVEL_FORTE`**~~ — **revisado empiricamente em
  2026-07-04** (ver entrada datada abaixo): testado contra taxa de bounce
  real em várias combinações, nenhuma separa melhor que o valor atual —
  mantido sem mudança, com justificativa documentada em
  `config_backtest.py`.

- ~~**[TOP PRIORIDADE] Clustering em grade densa**~~ — **corrigido em
  2026-07-04** via `cfg.JANELA_CLUSTERING_CANDLES=2500` (ver entrada
  datada abaixo). Trade-off aceito: casos mais antigos que ~23 dias de
  pregão ficam fora do alcance de validação a partir de agora.

- **[Calibração pendente, amostra insuficiente] `JANELA_MAX_RETESTE=40` e
  `JANELA_INVALIDACAO_WICK_SWEEP=3`** (FSM estrutural). Revisado em
  2026-07-04: o FSM estrutural só transiciona de status em 2-51 candles
  de 56-57 mil — amostra baixa demais pra recalibrar com confiança agora.
  Único caso com números de candle exatos (WDO 5.231,50) teve reteste
  12-14 candles após o rompimento, dentro de 40 — mantido sem mudança até
  surgirem mais casos reais.

- ~~**[Conhecida desde a Fase 1] Zonas espelho não acumulam toques
  próprios**~~ — **corrigido em 2026-07-04** (ver entrada datada abaixo).

- ~~**[Performance] `calcular_buildup_e_double_pressure`**~~ —
  **corrigido em 2026-07-04**: de ~16-19s para ~0.04s (ver entrada datada
  abaixo, causa raiz era um bug de função duplicada, não só falta de
  vetorização).

- ~~**[UX, bug crítico] Trocar para WDO reverte sozinho para WIN**~~ —
  **corrigido em 2026-07-04** (ver entrada datada abaixo): causa raiz
  encontrada (não foi preciso reproduzir ao vivo).

- **[UX, pedido geral de revisão, parcialmente endereçado] Fluidez do
  dashboard.** Os dois pontos específicos que Jesué reportou (2026-07-02)
  — botão sem feedback visual e falta de indicação de carregamento ao
  trocar de ativo — foram endereçados em 2026-07-04 (ver entrada datada
  abaixo: hover/pressed nos botões + pulso visual imediato no clique).
  Mas o pedido original era mais amplo ("revisar toda a UX... fazer uma
  revisão mais ampla quando for atacar isso") — essa revisão mais ampla
  (além dos dois pontos específicos) ainda não foi feita.

- **[Registrado, não iniciado por pedido explícito] Módulo "Estudos"**
  (diário de trading + análises, inspirado no Tradezella). Jesué pediu
  explicitamente para deixar por último, com mais planejamento — ver
  plano em `C:\Users\jesue\.claude\plans\analise-o-bloco-de-glimmering-marble.md`
  e `MAPA_ESTRUTURA.md`, "Frentes futuras".

- ~~**[Registrado, não iniciado — depende de reforma maior] Reforma do
  Quant Lab (novo UX, rollout TradeZella)**~~ — **implementada em
  2026-08-07** (ver entrada datada abaixo): Hero/Market View/Rastreador/
  Traçados agora em DMC + ícones Tabler, mesmo padrão já usado no Diário.

- **[Registrado, não iniciado] Painel de calendário/notícias visual +
  relógio de sessões, DENTRO do Quant Lab já reformado.** Jesué quer: um
  quadro de calendário econômico no formato do investing.com (tabela
  hora/moeda/evento/importância/atual/projeção/anterior) e um quadro de
  manchetes do FinancialJuice (só os destaques em vermelho, traduzidos pro
  português). TradingView tem um widget de calendário econômico oficial e
  gratuito (iframe, `tradingview.com/widget-docs/widgets/calendars/
  economic-calendar/`) cotado como alternativa/complemento ao widget do
  FinancialJuice — ainda não decidido qual usar. O relógio de sessões de
  mercado (inspirado em market24hclock.com, sem widget/API oficial pra
  embutir — a opção seria site terceiro via iframe ou componente nativo
  com as 4 sessões de horário fixo conhecido) é "perfumaria", cotado pra
  depois. Ver [[project_calendario_economico_fase2]]/
  [[project_reforma_quant_lab_tradezella]] na memória.

- ~~**[Bug] `parar_super_quant.py` não encontra o processo real do
  dashboard quando iniciado via `Iniciar Super Quant.vbs` →
  `iniciar_headless.pyw`**~~ — **corrigido em 2026-08-07** (ver entrada
  datada abaixo): `ALVOS` ganhou `"iniciar_headless.pyw"`, validado via
  dry-run contra o processo real em execução.

---

## 2026-09-11 — 361 MB a menos presos em memória: rótulo de candle vira `category` (achado 04)

`estado['bases']` do `dashboard.py` segura as 6 bases em memória enquanto o
processo vive, e isso custava **558 MB**. Oito colunas de TEXTO respondiam por
~65% do total — todas com no máximo **7 valores distintos**, e três delas
(`fonte`, `janela_pregao`, `sessao`) com **um valor só** em algumas bases.
Como `category`: **558 → 198 MB**.

| ativo | antes | depois | |
|---|---|---|---|
| WIN | 59 MB | 33 MB | −44% |
| WDO | 41 MB | 16 MB | −62% |
| EURUSD | 48 MB | 15 MB | −68% |
| XAUUSD | 135 MB | 44 MB | −67% |
| US100 | 131 MB | 43 MB | −68% |
| USDJPY | 144 MB | 47 MB | −68% |
| **total** | **558 MB** | **198 MB** | **−65%** |

**SINCERIDADE SOBRE O QUE ISSO RESOLVE:** medi antes/depois ao vivo e a
**latência não mudou**. A lentidão era o achado 01 (o MT5 congelando o
processo), já corrigido. Isto vale por footprint — a máquina tem 15,4 GB com
~2 GB livres — e não como aceleração. Quem ler isto depois: não espere ganho
de tempo daqui.

**A pegadinha que quase fez isso não valer nada:** converter só na LEITURA
cobria o boot e mais nada. `run_backtest.atualizar_incremental_silencioso`
recalcula as features a cada ciclo de 30 s, `features.py` reescreve essas
colunas como `object`, e esse mesmo DataFrame volta pro `estado['bases']` — o
ganho evaporava no primeiro ciclo. Por isso `salvar_candles` também compacta,
e **de propósito** o df de quem chamou fica compacto junto. Coberto por teste
que monta exatamente esse cenário.

**Por que é seguro (auditado ANTES de aplicar, não depois):** as 8 colunas só
recebem atribuição de COLUNA INTEIRA (`df['col'] = ...` em `features.py`,
`csv_loader`, `mt5_loader`, `dukascopy_loader`, `merge_fontes`), que substitui
coluna e dtype juntos. Não existe nenhum `df.loc[mask,'col'] = x` parcial — que
é o que estouraria com valor fora das categorias; nem `groupby` nessas colunas
(mudaria semântica com `observed=False`); nem `.str`. Verificado também em
execução: rodando `features.calcular_todos_features` sobre a base em `object` e
em `category`, as **51 colunas do resultado saem idênticas (0 divergentes)** e
`extrair_metricas` devolve as mesmas 33 chaves.

Confirmado ao vivo depois de um ciclo incremental real: o processo caiu de
**1.851 MB → 1.356 MB** privados, e os Parquet regravados passaram a guardar as
colunas como `dictionary<values=string, indices=int8>` — o mesmo que
`tamanho_candle`/`dp_qualidade` já faziam, ou seja o formato já era usado aqui.

Novo `testes/teste_compactar_categoricas.py` (6 cenários): converte só as 8 e
não o texto livre; conteúdo idêntico; round-trip salvar/carregar em scratch;
o cenário do caminho incremental; atribuir coluna inteira com valor NOVO
continua funcionando (é o padrão real do código); e nada disso pode ser motivo
de uma base não carregar. Regressão completa (22 suítes) passando.

---

## 2026-09-09 — `WINQ26`: a sonda de saúde do MT5 testava um contrato vencido (achado 05)

O último pedaço do achado 05 que não era log. `mt5_loader.checar_conectividade`
e `exigir_conexao_saudavel` tinham como default o **literal `"WINQ26"`** — um
contrato **já vencido**. Duas consequências reais no `dashboard_stdout.log`:

1. **9.983 linhas** de "Atualização incremental WIN/WDO falhou: Símbolo WINQ26
   não respondeu" — a atualização incremental de candle falhando contra um
   ticker morto, enquanto o próprio log mostrava `detectar_contrato_mais_recente`
   resolvendo **WINV26** corretamente na mesma execução.
2. Mais sutil: `merge_fontes.atualizar_incremental` chamava sem argumento **pra
   todo ativo**, então a checagem de saúde do **WDO** sondava um contrato de
   **WIN**.

**A correção não foi trocar o literal por outro** — seria o mesmo bug com data
de validade nova. `ticker_teste=None` virou o default e **não sonda símbolo
nenhum**: checa terminal + conexão com o servidor + latência, que é o que "a
conexão está saudável?" de fato significa. A latência passa a ser medida contra
`account_info()`, que é uma ida real ao terminal e não depende de nenhum
contrato estar vigente nem no Market Watch. Quem quer confirmar um símbolo passa
o ticker VIGENTE: `merge_fontes` agora chama duas vezes — a de conexão antes da
carga, e a de símbolo **depois** de `detectar_contrato_mais_recente(prefixo)`,
com o contrato certo daquele ativo.

**Também completa o commit `e83512b`** (achado 02), que ficou quebrado em
isolamento por erro meu de staging: eu commitei o CHAMADOR
(`dashboard.py` passando `conectar(respeitar_breaker=True)`) sem a DEFINIÇÃO do
parâmetro em `mt5_loader.conectar()`. Quem desse checkout naquele commit teria
`TypeError` no loop de 30 s. O working tree nunca esteve quebrado — só o
histórico; corrigido aqui com um commit a mais em vez de reescrever história
numa branch compartilhada.

---

## 2026-09-09 — Fecha o achado 05: o launcher passou a rotacionar (a peça que faltava)

A entrada de 2026-09-08 logo abaixo deixou **uma peça de fora**, e não por
decisão técnica: as ferramentas de escrita da sessão foram negadas para a
extensão `.pyw`, então `iniciar_headless.pyw` ficou sem a mudança. Ele vale
**188 dos 432 MB** do achado — é quem abre `dashboard_stdout.log` e
`dashboard_stderr.log`. Causa da negação, diagnosticada agora: a lista `allow`
do `.claude/settings.json` cobre `Edit(*.py)`, `*.md`, `*.json`, `*.yaml`,
`*.yml` — **`.pyw` nunca entrou**; combinado com `defaultMode: "dontAsk"` no
`settings.local.json`, toda edição naquele arquivo é recusada em silêncio, sem
nem chegar a perguntar. Não é regra de proteção (a lista `deny` trata de
`rm -rf`, `git push` e credenciais), é lacuna.

**A mudança.** Os dois `open(..., "a")` crus deram lugar a
`log_execucao.instalar_rotacao_stdio(PASTA_LOGS, prefixo="dashboard")`, e o
`sys.path.insert(0, str(BASE))` **subiu para antes do import** — `log_execucao`
mora na raiz do projeto e, sob `pythonw.exe`, o diretório do script não entra
no path sozinho. Essa ordem não é cosmética: invertida, o launcher morre no
boot **sem deixar rastro nenhum**, porque ainda não existe `stderr` para
registrar o `ImportError`. É o modo de falha mais caro possível neste arquivo,
então virou asserção de teste em vez de comentário.

**Verificação.** `testes/teste_log_execucao.py` ganhou a seção 8 (10 casos
novos, 54 no total): as duas asserções de ordem, a ausência dos `open()` crus,
e uma execução de verdade do prefixo do launcher — o arquivo real é lido,
cortado antes do bloco que lança NinjaTrader/MT5/cTrader e executado com
`PASTA_LOGS` desviada pra scratch, conferindo que `sys.stdout`/`sys.stderr`
saem como `EscritorRotativo` e que o banner de início e as duas linhas de
teste chegam nos arquivos certos. As asserções de ordem foram **testadas por
mutação** (inverter `sys.path`/`import` no arquivo derruba a suíte, exit 1) —
sem isso seriam duas comparações que passam por acidente. Regressão das 41
suítes: as mesmas 4 falhas já registradas em `PENDENCIAS.md`, nenhuma nova.

**Ainda aberto (é decisão do Jesué, não código):** o passivo de log já gravado
não foi apagado — rotação só põe teto daqui pra frente, não trunca o que já
está lá. Ver `PENDENCIAS.md`.

---

## 2026-09-08 — Log de execução: 432 MB sem rotação, e o que estava soterrado neles (achado 05)

Quinto achado da varredura de performance de 2026-09-06. Novo módulo
`log_execucao.py`.

**O estado encontrado.** Três arquivos de log, nenhum com rotação, todos
dentro da pasta sincronizada pelo OneDrive:

| arquivo | tamanho | linhas |
|---|---|---|
| `log_sync_posicoes.log` | 244,4 MB | — |
| `logs_execucao/dashboard_stderr.log` | 129,9 MB | 1.040.098 |
| `logs_execucao/dashboard_stdout.log` | 58,2 MB | 702.354 |
| **total** | **432,5 MB** | |

**O erro que quase cometi: tratar isso como problema de tamanho.** Rotacionar
sozinho teria feito o log GIRAR MAIS RÁPIDO e jogar fora justamente o que
interessa — porque o arquivo era 95% repetição. Classificando as 1.040.098
linhas do stderr por família, **637.245 eram log de acesso do Werkzeug**
(`"POST /_dash-update-component" 200`, uma por callback do Dash) e **348.838
eram o mesmo `FutureWarning` de `pd.concat`**. Sobravam 54.015 linhas de
conteúdo real, numa proporção de 1 : 18. As duas ocorrências que a varredura
tinha listado como achados reais — o contrato vencido WINQ26 e 1.559
`IndexError` de callback — estavam nessa minoria. **Por isso a régua aqui foi
"repetição não informa", e não "arquivo grande é ruim".** Nenhuma das medidas
abaixo apaga um evento novo.

**(1) Poda do log de acesso — `_FiltroAcessoWerkzeug`.** Derruba só requisição
**bem-sucedida** (2xx e 304). O caminho óbvio seria
`getLogger('werkzeug').setLevel(WARNING)` e seria **errado**: o Werkzeug loga
TUDO em INFO, inclusive o 500 (ver `werkzeug/serving.py:log_request`, que
termina em `self.log("info", ...)` para qualquer código). Subir o nível
calaria exatamente o diagnóstico. Medido passando o arquivo real pelo filtro
real: **637.245 → 1.689 linhas, e as 1.689 sobreviventes são todas 500** — ou
seja, o filtro isolou sozinho o conjunto exato dos erros de callback.

**(2) Deduplicação de aviso — `deduplicar_avisos`.** Um `FutureWarning` não
deveria repetir: o filtro padrão do Python já mostra cada aviso uma vez por
(mensagem, categoria, módulo, linha). Só que esse controle vive no
`__warningregistry__` de cada módulo e é **invalidado inteiro toda vez que
alguém mexe em `warnings.filters`** — e pandas/pyarrow usam `catch_warnings()`
internamente, inclusive em cada ida ao Parquet. Na prática o registro nascia
zerado quase toda vez. A deduplicação passou a ser feita num `showwarning`
nosso, com estado que biblioteca nenhuma alcança. Como `showwarning` só é
chamado DEPOIS de os filtros decidirem mostrar, isso reduz repetição e nunca
esconde um local novo. Medido: **348.838 → 94 linhas (47 locais distintos)**.
**Correção de inventário**: a varredura falava em "18 call-sites" de
`pd.concat`; os locais que de fato avisam são **47**.

**(3) Espaçamento das linhas de estado — `imprimir_periodico`.** As linhas que
loop de fundo repete a cada ciclo passaram a sair no máximo 1x por 5 min por
chave (`LOG_INTERVALO_REPETICAO_SEGUNDOS`). O que isso corta no stdout:

| linha | ciclo | ocorrências | depois |
|---|---|---|---|
| `[gerenciador_processos] porta 8090 já ocupada` | 15 s | 41.115 | 20x menos |
| `[persistencia] {ativo}: N candles carregados` | 30 s | 101.276 | 10x menos |
| `[mt5_loader] {ticker}: negociação ativa confirmada` | 30 s | 79.876 | 10x menos |
| `[mt5_loader] Contrato vigente para {prefixo}` | 30 s | 19.972 | 10x menos |
| **total das 4 famílias** | | **242.239** | **~22.200** |

O detalhe que faz isso ser seguro é a **chave**: ela inclui o que distingue
uma ocorrência da outra (ativo, ticker, porta). O "contrato vigente" tem o
ticker na chave, então no dia da **rolagem de contrato** — o único dia em que
essa linha é notícia — ela sai na hora, sem herdar o silêncio do contrato
anterior. E `esquecer_periodico` reabre a janela em mudança de estado: quando
o supervisor de fato RELANÇA o worker, o próximo "porta ocupada" é impresso
imediatamente, registrando a transição. Escrita continua imprimindo sempre —
só a LEITURA de rotina foi espaçada.

**(4) Rotação, aí sim.** `EscritorRotativo` (para os `sys.stdout`/`sys.stderr`
crus do `iniciar_headless.pyw`, que são objetos file-like e não handlers do
`logging`) e `handler_rotativo` (para os 4 loggers nomeados). Teto de 20 MB x
3 backups por arquivo. Com o ruído removido, 20 MB deixaram de ser ~2 h de
execução e passaram a cobrir semanas.

Duas garantias do `EscritorRotativo` que valem mais que a rotação: ele
**nunca levanta exceção pro chamador** (é o `sys.stdout` de um processo com
dezenas de threads de fundo, e o `CLAUDE.md` já registra um `UnicodeEncodeError`
num `print()` matando thread de fundo em silêncio) e, se o rename falhar —
OneDrive/antivírus segurando o arquivo, caso clássico no Windows —, ele
**espera 60 s antes de tentar de novo**, senão cada linha escrita pagaria uma
tentativa de rotação num arquivo que já passou do teto.

**Bug estrutural achado no caminho: dois processos escrevendo no mesmo
arquivo.** `dashboard.py` e `ctrader_sync_worker.py` — processos separados —
abriam os dois o MESMO `log_sync_posicoes.log` em append. Era de propósito
(ter um lugar só pra diagnosticar), mas além do risco de linha entrelaçada,
**arquivo compartilhado é impossível de rotacionar no Windows**: o rename
falha enquanto o outro processo mantém o handle aberto. O worker passou a
escrever em `log_sync_ctrader_worker.log`. Efeito colateral bom: agora dá pra
saber de QUAL processo veio a linha, o que antes não dava.

**O `IndexError` de callback NÃO é bug vivo — investigado e arquivado.** As
1.559 ocorrências dentro do `_prepare_grouping` do Dash se concentram assim:
**1.625 dos 1.689 erros (96%) caem todos em 19/08**, em blocos de exatamente
17 erros a cada 2-3 minutos por horas seguidas. Isso é uma **aba de navegador
esquecida aberta** disparando seus `dcc.Interval` contra um servidor que
reiniciou com assinatura de callback diferente — o cliente manda menos
entradas do que o servidor espera e o `flat_data[ind]` estoura. Os
`KeyError: "Callback function not found for output ..."` (109 no total) são a
mesma classe. Última ocorrência isolada em 26/08; **zero na execução de
06/09**. Não há correção de código a fazer.

**Verificação.** Novo `testes/teste_log_execucao.py` (47 casos) — a maioria
NEGATIVA de propósito, provando o que continua saindo: 404/500 passam, linha
que não é de acesso passa, chave diferente não herda silêncio, local novo de
aviso sempre sai, falha de escrita e rename bloqueado não derrubam nada.
Prova adicional de ponta a ponta contra um servidor Werkzeug real (3x 200 +
1x 404 + 1x 500): os três 200 sumiram, o 404 e o 500 ficaram, e o traceback
completo do 500 continuou indo pro stderr pelo logger do Flask.

**Não mexido de propósito**: o `FutureWarning` do `pd.concat` em si. São 47
locais, todos em código que grava dado real (`persistencia.py`,
`diario_trade.py`, `contas_ativos.py`), e a mudança de comportamento do
pandas 3 é de determinação de **dtype** — migração com teste próprio, não
efeito colateral de arrumar log. Registrado em `PENDENCIAS.md`.

---

## 2026-09-06 — Tick: para de gravar 1.071 símbolos que o sistema não usa (achado 03)

Terceiro achado da varredura. `ctrader_openapi_loader._assinar_cotacoes` assina
spot de **todos** os símbolos da corretora — isso é de propósito e continua
assim: a COTAÇÃO é um dict em memória, barata, e serve pra qualquer instrumento
que apareça numa posição. O problema é que o tick de todos eles também ia pro
**disco**, porque `ctrader_sync_worker._drenar_ticks` persistia tudo que chegava
na fila, sem filtro nenhum.

Estado real encontrado em `data/base_processada/ticks/`: **1.071 pastas de
símbolo**, das quais 1.067 fora de uso, ocupando **1.177 MB** contra 64,7 MB dos
4 ativos reais (EURUSD/WDO/WIN/XAUUSD). ZECUSD, HYPEUSD, TAOUSD, GBPTRY,
XAUJPY, GBPNOK, USDNOK, GBPSEK...

A função que resolve isso **já existia e nunca era chamada**:
`contas_ativos.ativos_com_tick_persistencia()`.

**Duas correções:**

1. **Allowlist na entrada da fila** (`_ao_receber_tick`), não só no dreno — pra
   não acumular na memória o tick de ~1.000 símbolos que seriam descartados 3 s
   depois. Guarda de contrato repetida em `_drenar_ticks` pra quem um dia
   escrever direto na fila. A allowlist tem **TTL de 60 s** porque ela lê um
   Parquet (~0,3 ms quente, ~46 ms frio) e o filtro roda no caminho de CADA
   tick, na thread do reactor, onde a disciplina do arquivo é "zero I/O".
   Numa falha de leitura mantém a lista anterior e **não** atualiza o carimbo
   (tenta de novo na hora); sem lista anterior persiste nada — perder alguns
   ticks é melhor que voltar a gravar 1.071 símbolos.

2. **Cadência de gravação desacoplada do ciclo de 3 s.**
   `persistencia.apensar_ticks_periodo` LÊ o arquivo do dia inteiro, concatena,
   deduplica, ordena e REESCREVE tudo a cada lote — o custo depende do tamanho
   do ARQUIVO, não do lote. Medido contra um dia real de XAUUSD (418.071 ticks,
   3,6 MB): **303 ms pra acrescentar 20 ticks**, ou seja ~10% do tempo do worker
   reescrevendo UM arquivo, numa pasta sincronizada pelo OneDrive — o gatilho já
   documentado dos incidentes de `ArrowInvalid` (parquet truncado) e
   `PermissionError`. Agora posição/deal seguem a cada 3 s (dado de trade real,
   não pode atrasar) e o tick acumula, indo pro disco a cada 30 s
   (`cfg.TICK_FLUSH_INTERVALO_SEGUNDOS`): **10x menos reescrita**, com lote 10x
   maior pelo mesmo preço. Trava de memória em 20.000 na fila força a gravação.
   **Ressalva assumida:** num encerramento sujo do worker (ele sai por
   `os._exit` no heartbeat do pai, sem hook de shutdown) perde-se até 30 s de
   tick. Tick alimenta o Replay, não o registro de trade.

**Novo `limpar_ticks_fora_allowlist.py`** pro passivo de 1,15 GB que ficou pra
trás. **Dry-run por padrão** (só apaga com `--apagar`), e com duas redes de
segurança: nunca remove ativo da allowlist de tick, nem ativo que apenas conste
do cadastro de Ativos (a flag pode ser ligada depois e o histórico não voltaria).
Dry-run real: 1.065 pastas, 1.163 MB. **Não executado** — apagar dado é decisão
do Jesué.

Novo `testes/teste_tick_allowlist.py` (9 cenários): só a allowlist entra na
fila; o dreno filtra mesmo com a fila furada; 500 ticks fazem 1 leitura de
allowlist; o TTL expira e um ativo recém-cadastrado passa a ser gravado sem
reiniciar o worker; falha de leitura nunca degrada pra "grava tudo" e não fica
cacheada; a cadência de 30 s não perde tick (a fila acumula); fila cheia força
gravação; e um teste de integração com o `persistencia` REAL em pasta scratch
provando que de 12 símbolos recebidos só 3 viram pasta no disco. Regressão
completa (20 suítes) passando.

**Não mexido de propósito:** a assinatura de spot continua cobrindo todos os
símbolos. Restringi-la economizaria rede/CPU, mas a cotação em memória é o que
permite mostrar preço de um instrumento inesperado que apareça numa posição —
risco maior que o ganho, e o custo caro (disco) já foi eliminado aqui.

---

## 2026-09-06 — Quant Lab: cache por candle + o último buraco do breaker (achado 02)

Segundo achado da varredura de performance. Com o achado 01 corrigido a fila já
drenava; o que sobrava era **desperdício**: o `interval-live` roda a cada 1 s e
move 4 callbacks que recalculavam o histórico INTEIRO — só que o insumo delas é
o candle **M5**. Entre um fechamento e o próximo, ~300 chamadas devolviam
rigorosamente o mesmo número.

**O agravante que ninguém veria de fora:** `analisar_alinhamento_medias` e
`detectar_pivo_oculto` chamam `series_alinhamento_medias` POR DENTRO
(`metricas.py` ~961 e ~1115). Por isso as três mediam quase o mesmo tempo
(38,5 / 33,6 / 33,1 ms) — era a mesma conta de 5 séries longas refeita 3x por
tique, por callback.

**Novo `metricas.cache_por_candle`** — memoização com chave no último candle,
aplicada em `extrair_metricas`, `analisar_rastreador_tendencia`,
`series_alinhamento_medias`, `analisar_alinhamento_medias`,
`detectar_pivo_oculto` e `indice_medo_ganancia.calcular_indice_medo_ganancia`.
Nada expira por tempo: se nenhum candle fechou, o valor cacheado continua
correto por definição.

Custo por tique do `interval-live`, medido: **91,3 ms → 0,136 ms** (671x).

**Dois cuidados que o desenho exigiu (e viraram teste):**
1. **Envenenamento do cache.** `dashboard.py:8618` faz `m['preco'] = ...` no
   dict devolvido por `extrair_metricas` (injeta o preço vivo do tique de 1 s).
   Devolver o objeto cacheado direto faria essa escrita vazar o preço vivo pra
   todas as outras leituras. Todo retorno `dict` sai como **cópia rasa**.
2. **Colisão entre ativos.** `id()` sozinho não serve (o CPython reusa id de
   objeto coletado) e `(len, último datetime)` sozinho também não — WIN e WDO
   fecham o MESMO candle M5 no MESMO instante e podem ter o mesmo tamanho. A
   chave usa os dois mais o último fechamento.

**O último buraco do breaker do achado 01.** Depois do cache, os picos de
~5,7 s continuavam. Causa: `dashboard.carregar_bases` chama
`mt5_loader.conectar()` **direto**, fora de `_com_retry`, a cada ciclo de 30 s —
o breaker não cobria esse caminho e cada ciclo congelava o processo inteiro por
até 5 s no `initialize()`. Novo parâmetro `conectar(respeitar_breaker=True)`,
usado só pelos loops de fundo: em pausa levanta `ConnectionError` (que o
`except` existente já trata) e o ciclo é pulado. **Não** é o default — startup e
ação explícita do usuário (ex.: Replay de trade no Diário) devem tentar de
verdade mesmo em pausa.

**`IPC_PAUSA_MAX_SEGUNDOS` 300 → 120 s.** Vendo na tela "IPC em pausa por mais
272s" ficou claro que o teto era ruim pro caso real: o MT5 pede token do Google
Authenticator a cada início, e esperar 5 min pro dado voltar depois de
autenticar é demais. O custo de encurtar é ~1,5 s de processo parado a cada
2 min **enquanto o MT5 está caído**; com o MT5 no ar o breaker nunca abre e esse
custo é zero.

**Medido ao vivo, mesma máquina, MT5 fechado, 60 s parado no Quant Lab:**

| | baseline | após achado 01 | após achado 02 |
|---|---|---|---|
| `mv-qm-*` média | 6.013 ms | 321 ms | **39,0 ms** |
| `mv-qm-*` máximo | 17.060 ms | 854 ms | **398,7 ms** |
| `gauge-forca` média | 3.602 ms | 189 ms | **30,2 ms** |
| `atualizar_badges_menu` | 2.122 ms | 141 ms | **32,5 ms** |
| pico de requisições simultâneas | 97 | 32 | **13** |
| threads no processo | 41 → 49 | 41 → 42 | **41 → 41** |
| falhas de página DURAS (disco) | 212/s | ~98/s | **53/s** |

`mv-qm` acumula **154x** desde o início, e o pior caso caiu 43x. Os picos de
5,7 s sumiram.

Novo `testes/teste_cache_por_candle.py` (8 cenários): valor igual, mutação
externa não envenena, candle novo invalida, WIN×WDO não colidem, kwargs entram
na chave, chave impossível cai fora sem quebrar, as 6 funções reais estão
decoradas e batem com o valor recalculado do zero, e 24 threads veem o mesmo
valor. Regressão completa (19 suítes) passando, console do dashboard sem erros,
Quant Lab conferido na tela.

**Não mexido de propósito:** a cadência de 1 s do `interval-live` (com o cache,
o custo por tique virou 0,1 ms — não há motivo pra piorar a sensação de "ao
vivo") e a fusão das 4 callbacks do Lab numa só (o cache já eliminou a
duplicação de `extrair_metricas` entre elas, com risco de regressão muito menor
do que reescrever callbacks que gravam na tela).

---

## 2026-09-06 — `mt5_loader`: circuit breaker de verdade no IPC — **a causa raiz da lentidão do sistema inteiro**

Varredura de performance (relatório em `VARREDURA_PERFORMANCE_2026-09-06.html`)
achou e este commit corrige a causa dominante: **quando o IPC do MT5 falha, o
processo inteiro do dashboard congela**.

**O mecanismo.** O que existia em `_com_retry`/`_com_retry_permite_vazio` era
chamado de "Circuit Breaker" mas nunca ABRIA: a cada tentativa falha repetia
`mt5.shutdown()` + `conectar()` + `sleep(1)`, para sempre. Como `conectar()` faz
`mt5.initialize(timeout=5_000)` e `MetaTrader5` é uma extensão C que **não libera
o GIL** (fato já documentado no comentário da própria `conectar()`, desde o fix
de 2026-08-02), cada chamada falha custava ~5,45 s de processo Python inteiro
parado — não só a thread que chamou. As ~12 falhas/min das threads de sync
mantinham o app travado o tempo todo.

**A prova de que não era código pesado.** `calcular_market_view_valores` só monta
dict e string — zero I/O, zero pandas — e media **1.133 ms**. Com o MT5 falhando
rápido, **80 ms**. A CPU do processo no pico era 18% de UM núcleo entre 16: não
faltava CPU, estava tudo bloqueado. Grupo de controle: o processo do Diário, que
não importa MT5, respondia em 0,11–1,39 s na mesma máquina, no mesmo instante.
Isso reconcilia a observação já registrada em `PENDENCIAS.md` em 2026-08-26 (a
navegação caiu de 5,4–6,5 s pra 245–793 ms depois que o Jesué autenticou o MT5)
— mesmos números, agora com o mecanismo identificado.

**O que mudou (`mt5_loader.py`):**
1. **O breaker abre.** Após `cfg.IPC_FALHAS_PARA_PAUSAR` falhas seguidas, as
   chamadas voltam `None` na hora, sem tocar no MT5 e sem dormir. A pausa dobra
   a cada falha (15s → 30 → 60 … teto de 5 min).
2. **Volta sozinho (half-open).** Passada a pausa, a próxima chamada passa como
   sonda; sucesso zera tudo, falha dobra a pausa. As threads de sync (3s) fazem
   essas sondas naturalmente — ninguém precisa reiniciar nada.
3. **Reconexão serializada e com intervalo mínimo.** `shutdown()`/`initialize()`
   mexem no estado GLOBAL da extensão C; várias threads fazendo isso ao mesmo
   tempo derrubavam a conexão uma da outra — é o que impedia o IPC de voltar
   sozinho (log real: 35.526 "Conectado" contra 39.634 falhas). Agora no máximo
   1 reconexão por chamada e 1 a cada `IPC_INTERVALO_RECONEXAO_SEGUNDOS` no
   processo todo.
4. **`-10005` conta como IPC.** Bug real: o código só reconhecia `-10004`, mas o
   erro que DOMINAVA o log é o `-10005` ("IPC timeout") — ele caía no `else`,
   sem breaker e com `print` **sem rate-limit** (39.634 linhas idênticas no
   stderr). Confirmado ao vivo: a UI mostra `(-10005, 'IPC timeout')`.
5. **`conectar(timeout_ms=...)`.** O timeout de `initialize()` é, na prática,
   quanto tempo o processo pode congelar. 5 s continua no startup; a RE-conexão
   de recuperação usa 1,5 s — desistir rápido e deixar a próxima sonda tentar.
   Foi o que eliminou os picos residuais.
6. **Log rate-limitado por código de erro** (não um limite global), pra um erro
   novo/diferente ainda aparecer na hora em vez de ficar escondido atrás do
   rate-limit de outro. E `conectar()` só imprime 1x/min (era 35.526 linhas).

**Medido ao vivo, mesma máquina, MT5 fechado, 60 s parado no Quant Lab:**

| | antes | depois |
|---|---|---|
| callback `mv-qm-*` (média) | 6.013 ms | **321 ms** (18,7×) |
| callback `mv-qm-*` (máx) | 17.060 ms | **854 ms** (20×) |
| `gauge-forca` (média) | 3.602 ms | **189 ms** (19×) |
| `atualizar_badges_menu` (média) | 2.122 ms | **141 ms** (15×) |
| execuções de `mv-qm` em 60 s | 19 | **59** (a fila drena) |
| requisições ainda em voo no fim | 81 | **3** |
| pico de requisições simultâneas | 97 | **32** |
| threads no processo | 41 → 49 | 41 → **42** |

A CPU subiu de 18% pra 42% de um núcleo — sinal certo: o processo voltou a
trabalhar em vez de ficar bloqueado. Os picos quantizados de 5,5 / 11,1 / 17,0 s
(1×, 2×, 3× a penalidade) **sumiram**.

**Não mudou:** o retry para falha TRANSITÓRIA, que foi validado como necessário
em 30/06/2026 (`copy_ticks_from` falhando com dado real disponível) — ele
continua igual; o que passou a ser tratado diferente é a falha PERSISTENTE.
Tupla vazia em `_com_retry_permite_vazio` segue sendo sucesso imediato.

Novo `testes/teste_mt5_circuit_breaker.py` (8 cenários, dublê da extensão C,
não toca em MT5 real nem em disco): breaker abre e para de custar tempo; no
máximo 1 reconexão por chamada; `-10005` reconhecido; falha transitória ainda
funciona; sucesso fecha o breaker; pausa exponencial com teto; 12 threads
simultâneas não multiplicam reconexão; e o mesmo comportamento no
`_com_retry_permite_vazio`. Regressão completa (18 suítes) passando, console do
dashboard sem erros, Quant Lab conferido na tela.

**Achado colateral registrado, não corrigido:** `TIMEFRAME_MT5`,
`RETRY_TENTATIVAS` e `RETRY_DELAY_SEGUNDOS` estão declarados **duas vezes** em
`config_backtest.py` (valores iguais hoje, mas vale o bloco de baixo — editar o
de cima não tem efeito). Deixei um aviso no arquivo em vez de remover a
duplicata junto com esta correção.

---

## 2026-09-02 — Indicador Price Levels **v2** (as 3 plataformas), fundamentado nos estudos

Implementado em `indicadores/Price Levels/`, ao lado da v1 (que continua
funcionando — a v2 não substitui, roda em paralelo pra comparação no gráfico):
`PriceLevels_Anticovardia_v2_TradingView.pine`, `_v2_cTrader.cs`,
`_v2_ProfitPro.src`, `README_v2.md`.

**Três mudanças, cada uma vindo de um achado:**
1. **Régua = ADR (14 pregões), não % fixo.** Normalizado por ADR o perfil é o
   mesmo nos 6 ativos (corr. média +0,953). O modo `% fixo (legado v1)` ficou
   disponível pra comparar lado a lado.
2. **Faixas padrão 0,45 / 0,65 / 0,95 / 1,25 ×ADR** (6 slots em vez de 9 — não
   vale gastar precisão, a curva é lisa e nenhum % redondo é especial).
3. **Rótulo = frequência de toque** (`−0,65 ADR · 29%`), interpolada de uma curva
   medida embutida nos três arquivos. Erro da interpolação contra a medição real:
   **0,0 a 0,4 ponto**. Mais **caixa de valor justo** (~50% do tempo), com
   meia-largura por ativo (B3 ~0,36; FX ~0,22; US100 ~0,17).

**Confirmação que vale registrar:** no WIN de hoje (ADR 3.205 pts = 1,78% do
preço), `0,65×ADR = 1,16%` e `1,25×ADR = 2,22%` — praticamente os níveis de
1,20% e 2,00% que o Jesué já usava na v1. Na volatilidade *média* do WIN
(1,51%), `0,65×ADR ≈ 0,98%` — o `±1,00%` dele. **Os níveis que ele achou
empiricamente estavam certos; o que faltava era deixá-los escalar com a
volatilidade em vez de travar em % fixo.**

O `README_v2.md` documenta também o que foi testado e **rejeitado** (vantagem
operacional da região, direção por posição, projeção de extensão do dia), pra
não ser pedido de volta como se fosse omissão.

---

## 2026-09-01 — `estudos/perfil_regioes.py` — o estudo certo: barato/caro é DESCRIÇÃO, não previsão

**Correção de rumo, pedida pelo Jesué.** Os três estudos anteriores erraram o alvo:
`price_regions` e `confluencia` perguntavam "se eu entrar aqui, dá lucro?";
`mapa_extremo` perguntava "isto vai ser o fundo?". As duas são perguntas de
PREVISÃO — e por isso tudo colapsava em "não tem borda". Mas a tarefa nunca foi
indicador de sinal: é **marcar no gráfico onde o preço está barato e caro**, que é
uma afirmação sobre onde o preço está na DISTRIBUIÇÃO. Mesma natureza de Value Area,
VWAP ± desvio, banda de Bollinger — descrevem contexto, não preveem retorno.

**O que se mede (tudo descritivo, por faixa de 0,1×ADR de distância do fechamento
de D-1):** % do tempo do pregão gasto na faixa (ACEITAÇÃO — preço que o mercado
aceita é preço onde ele fica; caro/barato é atravessado depressa), % dos pregões que
visitam, % dos pregões em que o MÍNIMO do dia cai ali, idem MÁXIMO, percentil
empírico, e % que fecha do outro lado da referência.

**Validação certa pra mapa descritivo — ESTABILIDADE, não walk-forward de lucro:**
- entre anos: correlação média **+0,96 a +0,98** em todos os 6 ativos
- **entre ativos, normalizado por ADR: +0,953** (WIN×WDO +0,989; XAU×JPY +0,997)

Ou seja: **o mesmo perfil em 6 ativos de 2 mercados.** É regularidade de estrutura
de mercado, não peculiaridade do WIN. É o achado mais forte da sessão.

**O mapa (média dos 6 ativos, em múltiplos de ADR a partir do fechamento anterior):**

| faixa | % do tempo | % dos dias que visita | % dos fundos do dia | % dos topos |
|---|---|---|---|---|
| −1,05 | 0,8 | 12 | 2,8 | 0,0 |
| −0,45 | 3,7 | 42 | 8,5 | 0,2 |
| −0,05 | 12,1 | 81 | 12,6 | 2,8 |
| +0,05 | 12,7 | 82 | 3,1 | 11,1 |
| +0,45 | 3,8 | 44 | 0,4 | 8,1 |
| +1,05 | 0,9 | 13 | 0,1 | 3,0 |

Percentis de tempo: 10% em −0,64 · 25% em −0,29 · 75% em +0,22 · 90% em +0,58 ADR.
Extremos do dia: 50% dos fundos acima de −0,43; 75% acima de −0,78; 90% acima de
−1,19 (espelhado nos topos).

**As 4 zonas que saem disso, e que é o que vai pro gráfico:**
1. **Valor justo** (−0,3 a +0,25 ADR) — ~50% do tempo. Nem caro nem barato.
2. **Desconto/prêmio moderado** (até ∓0,8) — visitado em 25–45% dos dias, ~30% dos
   extremos se formam aqui.
3. **Desconto/prêmio forte** (até ∓1,2) — visitado em 12–25% dos dias.
4. **Extremo** (além de ∓1,2) — menos de 10% dos pregões chegam.

O lastro que o indicador passa a poder mostrar é o **percentil de tempo**:
"este preço está no percentil 10 — historicamente o mercado passou só 10% do pregão
abaixo daqui". É verificável, estável, e não é promessa de retorno.

---

## 2026-09-01 — Estudo 4 (`estudos/confluencia.py`) + **CORREÇÃO do `price_regions`: a vantagem era da referência de entrada**

**O achado que corrige o relatório anterior.** `confluencia.py` mede a mesma
grandeza de `price_regions.py` (`excursão de volta − excursão de continuação`, em
ATR) mas a partir do **fechamento da barra que chega na região**, e não do **centro
da região**. Diagnóstico isolando só essa variável, tudo o mais igual:

| ativo | do centro da região | do fechamento da barra |
|---|---|---|
| WIN | +0,112 | −0,048 |
| WDO | +0,146 | −0,020 |
| XAUUSD | +0,097 | −0,093 |
| US100 | +0,151 | −0,020 |
| USDJPY | +0,111 | −0,057 |

**A referência de entrada inverte o sinal.** (Contar toda chegada em vez de só o 1º
toque do dia reduz a magnitude pela metade, mas não inverte — o que inverte é de que
preço se mede.)

**Por quê.** O centro da região é um preço que, na barra do toque, o mercado acabou
de alcançar — está no extremo daquela barra na direção da chegada. Medir o caminho de
volta a partir de um extremo local é mecanicamente favorável. E não é um preço que se
consegue: quando você sabe que a barra tocou, ela já fechou.

**Por que o nulo de permutação não pegou** (a lição de método, e é a mais cara desta
sessão): o nulo embaralhava a *baseline* — onde as regiões ficam — mas a mecânica de
entrada no centro estava presente igual no real e no sorteado. **O nulo controlava
"onde", não "como se entra".** Nulo bom tem que embaralhar a coisa cuja contribuição
você quer medir; se a mecânica de medição sobrevive intacta nos dois braços, ela
passa direto.

**O que continua de pé do relatório anterior:** que nenhum % redondo é especial e que
a distância não discrimina. Essas comparam regiões entre si sob a MESMA mecânica, e o
viés se cancela. Cai a afirmação de que a região sozinha tem borda operável.
Relatório publicado atualizado com a correção no topo.

**Estudo 4 propriamente — confluência.** Cinco condições pré-registradas (S/R do
`pivo_imediato_*`, gatilho de pin, exaustão, dia esticado, 1º toque), medidas por
ganho marginal sobre o complemento, IC por bootstrap em blocos por dia, e o teste
principal sendo **consistência de sinal entre os 6 ativos** (foi o que denunciou o
Estudo 1). Resultado:

- **base negativa em todos** (−0,005 a −0,091): comprar/vender a região no escuro
  perde, medido de forma realista.
- **gatilho de pin — a única com acordo entre ativos**: 5/6 positivos, ganho médio
  **+0,026 ATR** (US100 +0,082, WDO +0,048, USDJPY +0,030, EUR +0,021, XAU +0,014;
  WIN é a exceção, −0,039 com n=158). Bate com o `just_confluencia`, que já dizia que
  o edge era o candle, não a região. Mas é pequeno e a amostra por ativo é fina
  (99–309 toques).
- **S/R junto da região**: 3/6 — inconsistente.
- **dia esticado**: 3/6 — inconsistente.
- **exaustão** e **1º toque**: 1/6, e a média é negativa.

`delta`/`vol_comprador` ficaram fora: 93% nulos (só há tick recente).

---

## 2026-09-01 — Estudo 1 do roteiro: Mapa de extremo do dia (`estudos/mapa_extremo.py`) — **negativo na pergunta principal**

**A pergunta.** "O preço está aqui, nesta hora, com o dia já tendo andado tanto —
qual a chance de este ser o ponto mais barato que vou ver hoje?" Alvo binário por
barra: o preço não vai mais que 0,10×ADR abaixo do fechamento desta barra dentro do
horizonte (60 min, e resto do dia). Eixos: distância da baseline em ADR × posição
dentro do range do dia × ADR já consumido × hora.

**Rigor aplicado** (o que faltava antes): IC por **bootstrap em blocos por dia** —
barras do mesmo dia não são independentes, então 56 mil barras do WIN valem ~530
observações de verdade; validação **por ano** com curva de calibração (previsto ×
realizado) fora da amostra; e o viés direcional medido com bootstrap **pareado**
(as duas taxas nos mesmos dias reamostrados), porque a diferença é o que informa —
`piso` e `teto` altos ao mesmo tempo só querem dizer "preço parado", não "barato".

**Resultado — separar duas coisas que o mapa mistura:**

1. **O quanto o preço vai se mexer: PREVISÍVEL.** A taxa-base varia muito e de forma
   estável por ativo (B3 ~50%, XAU/EUR ~60%, USDJPY ~63%, US100 ~64%) e calibra bem
   fora da amostra nos ativos com base grande — US100 previu amplitude 0,308 e
   realizou 0,286; USDJPY previu 0,157 e realizou 0,176. Isso é agrupamento de
   volatilidade, e é real.
2. **PARA QUE LADO — barato ou caro: NÃO previsível pela geometria.** Só
   **23 de 178 células** (12,9%) têm viés direcional com IC fora do zero — contra
   ~5% que o acaso daria a 95%, e sem correção pra 178 comparações. Pior: as células
   significativas **se contradizem entre ativos**. `−1,0 a −0,6 ADR | fundo do dia`
   sai "caro" no WIN e "barato" no EURUSD; `+0,3 a +0,6 | 40–60%` sai "barato" no
   XAU e no JPY e "caro" no EUR. Efeitos de ±0,03 a ±0,12, os maiores nas menores
   amostras. É ruído com cara de mapa.

**Conclusão que redireciona o trabalho:** onde o preço está — em relação ao
fechamento de ontem e ao range de hoje — **não diz se ele está barato ou caro**.
Geometria sozinha não responde. O indicador pode honestamente mostrar "expectativa
de movimento"; não pode afirmar barato/caro a partir de posição.

Isso sobe a prioridade do **Estudo 4 (confluência com o motor de features)** — S/R
(`pivo_imediato_*`), gatilho de candle, fase de tendência, delta — que é onde o
`just_confluencia` já tinha achado borda de verdade (+0,198R no WIN). E do
**Estudo 3 (gap/regime)**, porque o único eixo que se mostrou previsível aqui foi o
de volatilidade.

---

## 2026-09-01 — Regiões de preço (`estudos/price_regions.py`) — o estudo que o anterior deveria ter sido

**Por que refazer.** O Jesué leu o relatório de `price_levels.py` e disse, com razão,
que não concluía nada. Três erros meus: (a) medi TAXONOMIA (rejeição/impulsão/…) em
vez de vantagem econômica — saber que 41% dos toques são "impulsão" não muda decisão
nenhuma, e o rótulo dependia mais da janela `Z` que do mercado; (b) medi o nível
ISOLADO e INCONDICIONAL, promediando todos os contextos, o que garante achar nada — e
esse achado já estava no repo (`just_confluencia_3etapas`: *"só região = borda ZERO;
o edge é o candle + confluência"*); (c) o score normalizado dentro do ativo SEMPRE
produz um "melhor nível", inclusive em ruído puro, porque nunca teve hipótese nula.

**O que mudou.** Grandeza nova, econômica e com sinal:
`vantagem = E[excursão de volta − excursão de continuação]`, em unidades de ATR do dia.
Região (banda de 0,10×ADR), não linha. Sem stop/alvo — MFE×MAE já ranqueia sem ter
onde curve-fittar. IC por bootstrap. E os dois nulos que faltavam: **permutação**
(cada dia recebe a baseline de outro dia sorteado, 30×) e **deslocamento** (redondo vs
deslocado em 0,05%, banda estreita). Grid duplo: % fixo × múltiplos de ADR.

**Resultado (6 ativos, 2 mercados).**
1. **Existe vantagem de reversão e ela sobrevive ao acaso** — excesso sobre o nulo
   +0,110 (WIN) · +0,160 (WDO) · +0,138 (US100) · +0,127 (USDJPY) · +0,186 (EURUSD,
   amostra fina) · +0,053 (XAUUSD, o fraco). 42/43 regiões do WIN com excesso positivo.
   O nulo de fato produz +0,00 a +0,06 sozinho — viés geométrico conhecido (do extremo
   do caminho, a volta é mecanicamente maior). O que vale é o excesso.
2. **Não existe número redondo mágico** — redondo × deslocado empatam nos 6 ativos
   (WIN 0,033 vs 0,035; US100 0,054 vs 0,054). A curva também é lisa, sem degrau em
   0,50/1,00/1,50%.
3. **A distância não discrimina** — em % fixo a curva sobe (+0,03 → +0,27), mas isso é
   SELEÇÃO: só dia de amplitude grande chega a 2,3%. Medindo a distância em ADR, a
   vantagem fica plana entre 0,10 e 0,18 em toda a faixa.

**Consequência pro indicador:** marcar por múltiplos de ADR (auto-escala por ativo) em
vez de % fixo; não gastar precisão em passo de 0,10%; e a próxima busca é por
**contexto** (quanto o dia já andou, 1º toque, hora, velocidade da chegada, confluência
S/R), não por qual %.

**Ressalva registrada no relatório:** vantagem é MFE−MAE = POTENCIAL, não lucro.
Virar dinheiro exige a etapa de stop/alvo com custo e validação fora da amostra.

Relatório: https://claude.ai/code/artifact/07d8f7d2-91c4-4575-8c7b-6659cf256bba

---

## 2026-09-01 — Backtest "Price Levels Anticovardia" (`estudos/price_levels.py`) + suporte a CSV de 1 min

**Motor.** Implementa `BACKTEST_Price_Levels_Anticovardia.md`: mede em quais
variações % fixas de uma baseline (fechamento do pregão anterior) o preço
mais reage — sem simular trade. Grid de 58 níveis (± 0,20% a 3,00%, passo
0,10%), classificação do 1º toque de cada nível/dia em rejeição / impulsão /
reteste / rompimento falso / consolidação / neutro (janela Z=60min, prioridade
da spec §5.2), score 0–100 (spec §8, com `relevancia` virando GATE de amostra
em vez de componente aditivo — senão ±3% tocado em 2% dos dias, n=10,
encabeçava o ranking), robustez X/Y/Z/C, walk-forward anual, confundidor de
tendência maior (H1). Baseline B (preço de ajuste) fora de escopo — não há
série de settlement (ver `FONTES_DADOS_BACKTEST_PriceLevels.md`). `--tf 5`
(parquet) / `--tf 1` (CSV do Profit). Segue as invariantes de `estudos/`
(READ-ONLY, sem exclusão silenciosa, anti-lookahead por assert de `comum.py`).

**Resultado WIN/WDO M5 (~2 anos): premissa NÃO sustentada.** O preço IMPULSA
através dos níveis % fixos ~2× mais do que os respeita (impulsão ~40% vs
reação útil ~20%); nenhum % se destaca (scores dos níveis confiáveis todos
parecidos); walk-forward instável. Consistente com o backtest mecânico do
JUST (2026-08-30): "% como gatilho isolado perde".

**`csv_loader.py`.** Passou a entender o export de **1 minuto** do ProfitChart,
que difere do de 5 min: (a) SEM linha de cabeçalho, (b) vírgula decimal com
pontos cheios (`182355,00`) em vez de ponto-decimal comprimido (`174.620` ->
174.62). O `FATOR_ESCALA_CSV` do WIN (×1000) agora só se aplica quando o
pandas leu o preço como float por causa do ponto — no formato de 1 min ele
estragaria (bug de 1000×). Detecção por `_serie_veio_com_virgula` +
`_ler_profit_bruto`. Os CSVs de 1 min vivem em `data/`, não `data/csv/`.

---

## 2026-09-01 — Motor forex Dukascopy (`dukascopy_loader.py`) — candle M5 histórico fundo pro Quant Lab

**Contexto.** Levantamento de dados pro backtest "Price Levels Anticovardia"
(`BACKTEST_Price_Levels_Anticovardia.md`) mostrou que as fontes atuais são
rasas: cTrader/IC Markets só tem XAU/EUR desde 2020; MT5/BTG só cobre B3 e
ainda por cima raso (5m ~6 meses/contrato, M1 ~30 dias); MNQ não tem fonte
programática nenhuma (NinjaTrader ATI não expõe candle histórico). Pesquisa
(ver `FONTES_DADOS_BACKTEST_PriceLevels.md`) fechou no **arquivo público bi5
da Dukascopy** — sem login, XAU/EUR desde 2003, índice Nasdaq
(`USATECHIDXUSD`) desde 2011, confirmado ao vivo.

**O que mudou.**
- **`dukascopy_loader.py`** (novo) — baixa `datafeed.dukascopy.com/.../BID_candles_min_1.bi5`
  (diário, 1440 registros/dia, mês 0-indexado), decodifica (LZMA; registro
  24 B `>iiiii f` = offset_seg, **O, C, L, H**, vol; preço inteiro ÷ escala
  do ativo), agrega **M1→M5** (o `_candles_min_5` não existe no servidor).
  Contrato de saída idêntico a `ctrader_openapi_loader.buscar_historico`.
  Backoff exponencial + teto de 4 workers — o servidor dá 429/503 sob rajada.
  `baixar_ticks()` é stub documentado (Fase 2).
- **`config_backtest.py`** — bloco `DUKASCOPY_*` (base URL, `ATIVOS_DUKASCOPY`
  = XAUUSD/EURUSD/US100/GBPUSD/USDJPY, mapa símbolo, tabela de escala validada
  no "Passo 0", lookback). `ATIVOS_QUANT_LAB` ganha os 3 novos; `MOEDA_ATIVO`/
  `UNIDADE_PONTUACAO_ATIVO`/`TAMANHO_PIP` ganham entradas dos forex.
- **`run_backtest.py`** — `--setup-dukascopy [--anos N]` e `--atualizar-dukascopy`
  (espelham o par `--setup-ctrader`/`--atualizar-ctrader`).
- **`contas_ativos.py`** — `_seed_ativos` semeia os 3 novos (fresh install);
  `garantir_ativos_dukascopy()` migra catálogo já existente (idempotente,
  chamado no topo de `rodar_setup_dukascopy`).

**Decisões (Jesué, 2026-09-01).** XAUUSD/EURUSD são **re-source**: o histórico
passa a vir da Dukascopy (muito mais fundo); cTrader fica só pra cotação ao
vivo. US100 entra como **proxy do MNQ** (é o CFD `USATECHIDXUSD` — 23h/dia,
sem RTH, sem settlement; recortar RTH na análise). GBPUSD/USDJPY entram
porque é barato (mesma lib). v1 é **só M5** — painel Forex dedicado e o motor
multi-timeframe (5m/1m/15s, via `baixar_ticks`) ficaram anotados como **P1**
em `PENDENCIAS.md`.

---

## 2026-08-29 — Fase 4.6: um modelo de salvamento só, decidido pela natureza do registro

Último item aberto do plano de UX/Design. Auto-save por campo e botão
"Salvar" conviviam no mesmo app desde sempre, escolhidos tela a tela sem
critério. A pergunta que ficou pendente pro Jesué era "auto-save em tudo ou
botão em tudo?" — e a resposta é que a pergunta estava mal posta: os dois
estão certos, para coisas diferentes.

**A regra** (agora em CLAUDE.md, seção "Save model"): decide a natureza do
registro, não o gosto de quem escreveu a tela.

- Registro que **já existe**, ou que é identificado por algo que não seja o
  formulário estar completo — trade editado, posição, nota, o check-in de
  uma data, o checklist do dia → **auto-save por campo**. Um estado
  meio-preenchido aqui é significativo, e o campo é a unidade de intenção.
- Formulário que **cria** uma entidade que não existe até estar completa —
  Novo Trade, novo registro da Roda da Vida, "Adicionar X" dos cadastros →
  **botão explícito**. Auto-save ali fabricaria registro-lixo a partir de
  campo meio digitado, e não há estado intermediário válido pra persistir.

**Check-in do Dia perdeu o botão.** É o caso canônico do primeiro grupo: a
data identifica o registro, ele não precisa estar completo pra valer, e o
campo de gratidão/observações é texto longo — a mesma classe de dado que já
se perdeu aqui (nota apagada no Alt+Tab, 2026-08-03).

**35 call-sites de salvamento passaram a emitir toast**, não só o span de
11px ao lado do botão. Os 9 cadastros, Novo Trade, Roda da Vida e o
Check-in. `_status_ok`/`_status_alerta` devolvem exatamente o que
`_texto_com_icone` devolvia, então **nenhum callback ganhou Output** — o
toast sai por `set_props`, que não muda assinatura e não entra na auditoria
de acoplamento. O span fica: é a memória do que aconteceu depois do toast
sumir.

### Dois bugs reais achados no caminho

**1. O Check-in do Dia gravava no dia errado.** O formulário sempre foi
montado com os valores de HOJE e nada reagia à troca de data. Escolher um
dia passado e salvar gravava os valores de hoje por cima daquele dia — as
10 chaves vão sempre em `campos`, e `salvar_checkin_dia` sobrescreve toda
chave presente. Com botão isso exigia um clique distraído; com auto-save
passaria a acontecer sozinho. Ou seja: a callback de recarga não é um
extra, é **pré-requisito** do auto-save.

**2. O "Salvar" do popup de traçado era mudo.** Devolvia `no_update` sem
dizer nada quando o preço era ilegível. O comentário no próprio código
registrava que o Jesué relatou "não salva" em 2026-07-14 — a correção da
época tirou o `ValueError` que derrubava a callback, mas deixou o botão sem
resposta, que para quem usa é a mesma coisa. Agora a recusa é visível.

### O guarda-corpo do auto-save: o "eco"

Auto-save que também **carrega** nos próprios inputs tem uma armadilha: o
Dash dispara callback para componente recém-inserido na árvore, e a recarga
por data escreve justamente nos campos que são Input do save. Sem proteção,
**abrir** a aba Bem-Estar gravaria um check-in que ninguém tocou, e ainda
com toast a cada visita.

Um `dcc.Store` guarda o retrato do que acabou de sair do disco; o save é
pulado quando os valores da tela são idênticos a ele. É o mesmo
signature-diffing já usado no trio de 6 s do Histórico. Para o eco nunca
divergir da montagem, os dois saem da MESMA função
(`_valores_checkin_do_registro`) — se cada um calculasse o seu, um default
diferente faria a abertura da tela parecer uma edição.

`testes/teste_checkin_autosave.py` cobre os dois modos de falha: round-trip
disco→tela (se o que volta não for idêntico ao que foi salvo, o eco nunca
casa e cada montagem vira gravação) e um teste estrutural de que as duas
callbacks **derivam** sua ordem de `CAMPOS_CHECKIN_DIA` em vez de repetir a
lista na mão — o que gravaria cada valor na coluna errada, em silêncio.

Ajuste de base: o id do toast virou contador em vez de hash do conteúdo.
Com hash, dois saves seguidos do mesmo campo produziam a mesma mensagem,
logo o mesmo id — e o Mantine trata id repetido como atualização, não como
nova notificação. O 2º "Salvo" dentro de 4 s não aparecia, que é silêncio
exatamente onde o auto-save mais precisa confirmar.

**Fora de escopo de propósito**: `gerenciar_estrategias` não recebeu os
toasts — outra sessão está reescrevendo essa função agora (migração pro
drawer/cards) e aplicar ali seria colidir com trabalho em voo. É o único
cadastro sem toast; quem fechar aquela reforma usa `_status_ok`/
`_status_alerta` como os outros 9 já usam.

---

## 2026-08-28 — Cadastro de Estratégias vira cards + campos modelados no ebook "5 Estratégias" + mídia (imagem/anexo)

Jesué trouxe `referencia/5-estrategias-mercado-internacional.pdf` (ebook de
1 minuto XAUUSD/US100/BTCUSD) e pediu pra implementar os 5 setups como
novos itens do sistema, com upgrade geral no Cadastro de Estratégias:
campos modelados na estrutura do ebook, exibição em cards, e a
possibilidade de anexar imagem (ilustração do setup) e arquivo (PDF/doc de
consulta) por estratégia.

**Escopo — catálogo/base de conhecimento, não motor de sinal.** Fora de
propósito: detecção automática/ao vivo desses 5 setups (candle patterns,
overlay no gráfico) — projeto à parte, do tamanho do S/R Engine, se um dia
for pedido.

- `COLUNAS_ESTRATEGIAS` (`diario_trade.py`) ganhou 10 campos novos
  (`ativo_ideal`, `janela_ideal`, `regra_stop`, `regra_alvo`,
  `passo_a_passo`, `quando_nao_operar`, `erro_mais_comum`, `imagem_capa`,
  `imagens_ilustracao`, `anexos`) — todos opcionais/retrocompatíveis,
  `reindex` defensivo em `criar_estrategia`/`editar_estrategia` (mesmo
  cuidado do bug de Gerenciamento de Risco, 2026-08-05).
- Mecanismo de mídia NOVO — pasta própria `PASTA_ESTRATEGIA_MIDIAS`
  (`config_backtest.py`), separada de `PASTA_DIARIO_IMAGENS` (presa ao
  naming de trade/posição): `salvar_imagem_ilustracao_estrategia`/
  `remover_imagem_ilustracao_estrategia` (galeria de diagramas, mesmo
  resize de `salvar_imagem`) e `salvar_anexo_estrategia`/
  `remover_anexo_estrategia` (PDF/doc/txt — **não existia mecanismo de
  anexo genérico em lugar nenhum do sistema antes disto**; extensão e
  tamanho validados antes de gravar qualquer byte). Duas rotas Flask novas
  (`/estrategia-imagens/`, `/estrategia-anexos/`), cada uma com regex de
  whitelist própria.
- UI (`diario_app_classico.py`): `_tabela_estrategias` (linha de tabela)
  virou `_grid_cards_estrategias`/`_card_estrategia` (grid de cards, capa +
  categoria colorida + contadores de passo/anexo), e o form único inline
  migrou pro `_drawer_editor` compartilhado (mesma casca de Novo Trade/
  Editar Trade) — `_bloco_editar_estrategia`. Criar mantém o drawer
  ABERTO trocando pro id recém-criado (em vez de fechar), já que
  ilustração/anexo só ficam habilitados depois que a estratégia tem um
  `slug` salvo.
- Seed idempotente dos 5 setups (`_seed_estrategias_ebook_se_necessario`,
  checagem por slug) — textos são paráfrase própria da lógica de cada
  setup, nunca transcrição do PDF; títulos já são termos genéricos de
  mercado (Rompimento da Abertura, Pullback na Estrutura, Rejeição na
  VWAP, Sweep de Topo e Fundo/Caça de Liquidez, Operando o Range), mesmo
  cuidado de direitos autorais do caso "Método Prime" (2026-08-19) — zero
  atribuição a curso/professor.
- Verificado: suite de smoke test em scratch (paths monkeypatched) cobrindo
  criar/editar/desativar + salvar/remover imagem + salvar/remover anexo +
  rejeição de extensão não permitida — todos passaram. Restart do
  `diario_app_classico.py` confirmou a seed rodando contra o parquet REAL
  (49 estratégias, 5 novas presentes, as 44 antigas com os campos novos em
  `None`, nenhum dado antigo corrompido).

### Pós-implementação: 3 bugs reais de navegação (2 corrigidos, 1 em aberto)

O Jesué reportou "clico em Estratégia e abre o histórico" ao testar. Achados,
em ordem:

1. **`ReferenceError` derrubando o roteamento inteiro** — `btn-diario-add-
   estrategia` (o botão Salvar do Drawer) era `Input` de id FIXO, só
   existindo depois que o Drawer abre. Misturado no mesmo callback
   (`gerenciar_estrategias`) com `Input` em padrão (`{'type':'diario-
   estrategia-desativar','index':ALL}`), essa combinação faz o dash-
   renderer revalidar TODOS os Inputs/Outputs do callback a cada troca de
   seção, e o id ausente derrubava tudo em silêncio. Mesma classe de bug já
   documentada no CLAUDE.md, e o mesmo padrão já resolvido uma vez neste
   arquivo pros overlays de imagem/pendência (2026-07-27, ver comentário
   perto de `diario-sub-aba-conteudo`). Corrigido: `btn-diario-add-
   estrategia`, `estrategia-upload-ilustracao`/`estrategia-upload-anexo`
   viraram ids em padrão; `diario-estrategia-status`/`estrategia-galeria-
   ilustracoes`/`estrategia-lista-anexos` viraram SEMPRE montados (`_bloco_
   editar_estrategia(None)` vira `conteudo_inicial` do Drawer, `_drawer_
   editor` ganhou esse parâmetro novo); `gerenciar_estrategias` não escreve
   mais direto em `diario-tabela-estrategias` (Output lazy) — só incrementa
   `store-diario-estrategias-refresh` (Store global), e uma callback nova
   (`atualizar_grid_estrategias`, Input de id fixo) reconstrói o grid.
2. **Corrida entre 2 callbacks reagindo ao mesmo Input** — `montar_sub_aba_
   diario` (reconstrói o shell) e o antigo `atualizar_estrategias`
   (preenchia o conteúdo) reagiam ao MESMO `store-diario-sub-aba`, sem
   garantia de ordem entre as 2 respostas HTTP independentes — se o shell
   chegasse DEPOIS do preenchimento, sobrescrevia com um placeholder vazio
   de novo. Corrigido fundindo os dois numa callback só, síncrona (`'estra
   tegias': _construir_diario_estrategias` direto no dict, mesmo padrão já
   usado por `historico`/`posicao`/`padroes` — nunca tiveram esse
   problema por isso); `atualizar_estrategias` removida.
3. **Mesmo depois de (1) e (2), a seção às vezes ainda voltava pro
   Histórico.** Confirmado ao vivo (log server-side com stack trace +
   monkey-patch de `fetch` no browser, isolando cada hipótese) que o
   PRÓPRIO dash-renderer emitia um 2º dispatch sozinho pra `store-diario-
   sub-aba`, ~1,4-1,6s depois de qualquer troca pra 'estrategias'
   especificamente (nunca pra posicao/padroes/historico), revertendo pro
   valor default 'historico'. Descartado, cada um com teste isolado
   dedicado: Store duplicado no layout, outro Output Python pra esse id,
   `set_props` chamado 2x, hot-reload (`debug=False`), `dcc.Interval`
   órfão, timing de hidratação. Uma mitigação de JS (reforçar o valor 3x)
   foi tentada nesta rodada e descartada por dar resultado inconsistente —
   ver a entrada seguinte (2026-08-29) pra causa raiz real e correção
   definitiva.

---

## 2026-08-29 — Causa raiz real do bug de navegação da seção Estratégias, achada e corrigida

Continuação da entrada anterior. O Jesué apontou, com razão, que a sessão
tinha gasto mais de 1h sem resolver — o gargalo real era estar testando por
tentativa-e-erro no navegador (cada rodada custa um ciclo completo de
restart+abrir aba+esperar) em vez de investigar a fonte. Mudança de método:
**ler o código-fonte do próprio Dash**, que já vem instalado localmente,
sem minificação — `site-packages/dash/dash-renderer/build/dash_renderer.
dev.js` (existe ao lado do `.min.js` que o navegador carrega). Isso troca
"adivinhar e testar no navegador" por "ler a lógica real", muito mais
barato por tentativa.

**Causa raiz**: o cliente do Dash (`src/index.js`, função `observer`) limita
a **12 callbacks/observers em execução simultânea** — o excedente vira fila
(`prioritized`/`blocked`, reordenada por profundidade da cadeia, não por
ordem de chegada). Cada card de estratégia usa **2 ids em padrão** (capa
clicável = editar, botão = desativar). Com o catálogo real (49 estratégias,
36 ativas na tela), isso é até ~72-98 ids em padrão montados de uma vez —
muito acima do limite. A fila sobrecarregada é o que faz o cliente
"esquecer" o valor certo de `store-diario-sub-aba` e cair de volta no
default pouco depois — não é um bug de lógica deste app, é o cliente do
Dash engasgando com volume.

Confirmado por calibração ao vivo (3 rodadas rápidas, cada uma restart +
1 verificação, não mais tentativa-cega): 5 cards (10 ids) funciona, 12
cards (24 ids) funciona, 20 cards (40 ids) quebra. AG-Grid do mini-
dashboard testado à parte e descartado como causa (funciona igual com ou
sem ele, contanto que o número de cards esteja baixo).

**Correção real**: paginar o grid de Estratégias em `_ESTRATEGIAS_PAGINA_
TAMANHO = 12` cards por página (mesma ordem de grandeza de `_GALERIA_
PAGINA_TAMANHO`, que já paginava a Galeria do Histórico por motivo de
performance, sem saber que também evitaria este bug). `_grid_cards_
estrategias(df, pagina)` agora fatia e mostra navegação "‹ Página X de Y
(N estratégias) ›"; `gerenciar_estrategias`/`navegar_pagina_estrategias`
escrevem em `store-diario-estrategias-pagina`, e `atualizar_grid_
estrategias` (Input de id fixo, sem padrão nenhum) reconstrói só o grid —
resolve pra qualquer quantidade de estratégias cadastradas no futuro, não
só as de hoje. A mitigação de JS da entrada anterior (reforçar o valor 3x)
foi revertida — não fazia mais sentido com a causa raiz corrigida, e só
adicionava complexidade.

**Verificado**: 3 idas-e-voltas consecutivas reais (posição↔estratégias)
via `dashboard.py`, no fluxo real de clique — 100% de acerto, grid com
paginação visível e funcional, dados reais (36 estratégias ativas)
corretos.

**Mídia real anexada nas 5 estratégias do ebook** (pedido do Jesué em
seguida): PDF (`pymupdf`, instalado ad hoc só no interpretador do projeto
— `pip install` direto no `.exe` de `pythoncore-3.14-64`, não no Python
default do PATH) usado pra (1) recortar o diagrama de cada estratégia
direto da página certa do PDF (`page.get_drawings()` achou a caixa exata
do diagrama — sem precisar chutar coordenadas) e (2) anexar o PDF inteiro
como arquivo de estudo. Os 5 recortes + os 5 anexos foram salvos via
`salvar_imagem_ilustracao_estrategia`/`salvar_anexo_estrategia` direto no
catálogo real (não é dado de teste). Confirmado: rotas Flask servindo 200,
`imagem_capa`/`imagens_ilustracao`/`anexos` corretos no parquet, `<img>`
aparecendo no HTML renderizado do grid (páginas 2 e 3, onde essas 5 caem
alfabeticamente).

## 2026-08-29 (2) — O bug de navegação REABRIU; a causa raiz de cima estava errada

O Jesué reportou de novo: paginar o grid de Estratégias fazia a tela
alternar entre Estratégias e Diário. A causa raiz da entrada anterior
("limite de 12 callbacks simultâneos do cliente") foi **refutada por
teste direto**: tirar TODOS os ids em padrão da paginação/cards (cards e
botões de navegação 100% client-side, via novo `assets/estrategia_cards.js`
+ `dash_clientside.set_props`, mesmo padrão de `assets/hero_gauges.js`) não
resolveu — o bug persistiu igual, mesmo com zero ids rastreados pelo Dash
envolvidos na interação.

Investigação mais funda, lendo a resposta de rede real (`fetch`
monkey-patchado + um parser recursivo validando a estrutura `{props, type,
namespace}` de toda árvore de componente de cada resposta): **o JSON que o
servidor devolve está sempre estruturalmente correto** — zero anomalias em
dezenas de respostas capturadas. O problema é 100% no cliente: ao aplicar
certas respostas, o React lança `Minified React error #31: object with
keys {props, type, namespace}` e a página inteira reverte pro layout
estático (dá pra confirmar isso lendo o texto renderizado — some, aparece
"HISTÓRICO" de novo, e vários componentes em padrão do Histórico dão
"re-disparo fantasma" de `n_clicks=0`, exatamente o efeito colateral já
documentado no `CLAUDE.md` pra esse padrão).

**3 achados que descartam Estratégias/paginação como causa**:
1. O erro acontece na PRIMEIRA troca de sub-aba (Histórico → Estratégias),
   sem nenhum clique de paginação envolvido.
2. Troca de sub-aba pra "Posição" (não relacionada a Estratégias) quebra
   do mesmo jeito.
3. **Rodando o `diario_app_classico.py` do `git HEAD` (sem NENHUMA
   mudança desta sessão) numa porta separada (8059), isolado, o MESMO bug
   reproduz.** Ou seja, isto não é uma regressão introduzida agora — é um
   bug que já existia no código anterior a este trabalho todo.

Suspeita mais forte, ainda NÃO implementada (fica pra uma tarefa própria):
Histórico é a única sub-aba pré-renderizada de forma estática no
`app.layout` (todas as outras nascem vazias e são montadas sob demanda por
`montar_sub_aba_diario`) — suas 2 callbacks de analytics
(`atualizar_historico`, `atualizar_evolucao_periodo`) **não têm
`prevent_initial_call`**, então disparam sozinhas em TODO carregamento de
página. Se o usuário troca de sub-aba antes delas resolverem, a resposta
atrasada pode ser exatamente o gatilho que corrompe a árvore do cliente —
mesma classe de corrida já documentada e corrigida uma vez para
`montar_sub_aba_diario` (ver entrada de 2026-08-28), só que desta vez a
fonte da corrida são as callbacks do PRÓPRIO Histórico, não a de troca de
seção. Fix ainda não tentado: pré-preencher o conteúdo inicial de
Histórico direto no `app.layout` (mesmo padrão já usado em
`diario-tabela-estrategias`) + `prevent_initial_call=True` nas duas —
elimina o disparo automático por completo sem deixar Histórico em branco
no primeiro load.

**O que ficou desta rodada, mesmo sem resolver o sintoma**: a paginação de
Estratégias virou genuinamente mais robusta — `_grid_cards_estrategias`
pré-renderiza todas as páginas (escondidas via CSS `display:none`) e
`assets/estrategia_cards.js` só alterna visibilidade + atualiza o rótulo,
zero Output do Dash disparado pela paginação em si. Isso é uma melhoria
real (elimina de vez a classe de bug "Output aninhado dentro de Output"),
mas não era a causa do sintoma relatado.

---

## 2026-08-27 — Fase 4.5: cadastros legados viram Mantine, e 2 bugs reais aparecem no caminho

Última dívida do plano de upgrade de UX/Design. 51 controles de formulário
saíram de `dcc.*` para os componentes Mantine que o resto do sistema já
usava — Estratégias (31), Contas & Carteiras (20), Bem-Estar e o formulário
de classificação da Posição. Mesmo `id`, mesma prop `value`: nenhuma
callback de salvamento mudou de forma.

**O contrato que quase passou batido**: `dmc.Select` só trabalha com
STRING, enquanto `dcc.Dropdown` aceitava number. Dois campos guardavam id
INTEIRO no `value` (conta da carteira, gerenciamento de risco) — e id é
chave de join no parquet. Sem coerção, a gravação sairia em texto e não
quebraria na hora: quebraria depois, em silêncio, quando o join deixasse de
casar. Novo `_id_int` converte na leitura, `str(int(...))` na renderização.

**Bug real 1 — a tela Novo Trade não renderizava.** Na reforma visual do
mesmo dia, os `icone=`/`tom=` foram adicionados a 37 chamadas de
`_bloco_diario` por casamento de parênteses; uma errou o alvo e caiu no
`html.Div` mais EXTERNO de `_construir_diario_novo_trade`. `html.Div` não
aceita `icone`, então a função levantava TypeError e a tela não montava.
Isso também explica, retroativamente, por que o diagnóstico do drawer dizia
"não montado" — foi lido como "o drawer não abriu".

Os ícones que faltavam entraram pela forma que não tem essa falha:
`_bloco_diario(titulo, icone=..., tom=..., children=...)`, tocando só a
linha de ABERTURA. E ficou a checagem que faltava desde o bulk edit: uma
varredura com `ast` que lista todo `Call` com kwarg `icone`/`tom` cuja
função não seja um dos construtores de card. Roda em segundos nos dois apps.

**Bug real 2 — o Gerenciamento de Risco nunca populava no Novo Trade.**
`diario-gerenciamento-risco` virou `dmc.Select` em algum momento, mas
`aplicar_risco_ativo` continuou escrevendo em `options` — prop que o Select
do Mantine não tem, ele usa `data` — e devolvendo o id como int. Dash não
valida nome de prop no servidor: a callback respondia HTTP 200 com cara de
sucesso e o React descartava o payload. Escolher o Ativo nunca populava o
seletor, e Alvo/Stop nunca auto-preenchiam a partir do gerenciamento padrão.
Duas quebras independentes, as duas silenciosas.

Mesma requisição nos dois códigos:

```
antes:  {"options": [{"label":"WIN300","value":3}],   "value": 3}
depois: {"data":    [{"label":"WIN300","value":"3"}], "value": "3"}
```

**Fora de escopo, de propósito**: os `dcc.Input` restantes são os campos
escondidos por trás dos widgets de estrela/ícone clicáveis e o slider de
Sentimento com marcas Hawkins — widgets sob medida, não campos legados.
Início/Fim de Sessão/Janela seguem `TextInput` e não `TimeInput` (o backend
parseia "HH:MM"; o input nativo devolve "HH:MM:SS" em parte dos
navegadores). O Resumo Operacional segue sem `debounce`, igual ao
`dcc.Textarea` que substituiu — ligar debounce muda o modelo de salvamento,
e auto-save preso a blur cru já custou uma nota perdida em 2026-08-03. Isso
é decisão de 4.6.

**Aposentados**: `_estilo_input_diario` e os blocos CSS `.classico-dropdown*`
e `.no-spinner`, todos mortos depois da migração. Removidos em vez de
mantidos por via das dúvidas — CSS `!important` órfão é exatamente a regra
que volta a morder quando alguém reintroduz a classe sem saber o que fazia.

**Como foi verificado sem reiniciar a produção**: uma instância isolada do
Diário na porta 8060 (o módulo não tem thread de sync no nível do módulo,
então subir uma segunda é seguro para leitura), enquanto o processo do Jesué
na 8053 seguia intacto com o código antigo em memória. Isso permitiu inclusive
medir o antes/depois do bug 2 lado a lado, nos dois servidores ao mesmo tempo.

---

## 2026-08-27 — BUG REAL: a faixa direita de 400px morta ao clique nos DOIS apps (container de toasts)

**Sintoma reportado pelo Jesué**, em duas rodadas separadas: primeiro
"Personalizar abre mas não funciona (clico e não acontece nada)", depois
"veja o botão personalizar no dashboard que não funciona; veja o botão editar
do trade pendente no diário, também não funciona".

**Causa raiz** — uma só, para os dois sintomas, introduzida na Fase 4.1 do
upgrade de UX (toasts, 2026-08-26). O Mantine ancora
`.mantine-Notifications-root` com `top` **e** `bottom`. A regra de
posicionamento que eu escrevi em `assets/style.css` trocou só o `bottom`
(`bottom: 16px`), deixando o `top` original de pé. Com os dois presentes, o
container parou de abraçar o conteúdo e virou uma **coluna de 400px por
altura inteira da tela**, `z-index: 2000`, invisível, vazia — e sólida ao
mouse. Todo controle alinhado à direita ficou debaixo dela nos dois
processos.

Medido no DOM, com Chrome headless via CDP (o hit-test é o que fecha o
diagnóstico, não a inspeção visual):

```
container de toasts: rect [1858, 12, 400x1076]  pointer-events: auto  z-index: 2000
botão Personalizar:  rect [2007,  84, 115x30]
document.elementFromPoint(2065, 99) -> DIV.mantine-Notifications-root
```

O clique nunca chegava ao botão. Vale para o botão "Personalizar", para as
setas subir/descer de cada linha do painel, e para o "Editar" de cada
pendência no Histórico do Diário (medido em x=2185, bem dentro da faixa).

**Por que demorou pra achar**: o servidor estava 100% correto o tempo todo.
Um POST direto em `/_dash-update-component` exercitando `alterar_layout_
dashboard` devolvia HTTP 200 com o store certo e o toast certo — e eu tratei
isso como prova de que a feature funcionava, concluindo que o problema era
feedback visual fraco (e "consertei" com chip/riscado/toast, que não era o
problema). **Callback verde não prova que o clique chega nela.** Quando o
sintoma é "cliquei e nada aconteceu", o teste que decide é
`elementFromPoint` no centro do controle, não o wire do callback.

**Correção**, em `assets/style.css`, deliberadamente em duas camadas:

- `top: auto` conserta a **geometria** — o container volta a ter altura de
  conteúdo (zero quando não há toast).
- `pointer-events: none` no root + `pointer-events: auto` em cada
  notificação conserta a **classe** do bug. Geometria de overlay é frágil:
  a regra `.diario-embutido` *precisa* forçar `height` (é o único jeito de
  ancorar contra a fatia visível do iframe), então lá o container continua
  sendo uma coluna de altura inteira — e agora é inofensiva por construção.

Verificado com clique real hit-testado nos dois apps: Personalizar abre,
o olho risca a linha e escreve "Alterado — falta salvar.", a seta descer
troca a `order` de 0 para 1, esconder "Análise de Estratégia" remove o
bloco (e seus 12 cards aninhados) do dashboard; no Diário, "Editar" de
pendência abre o Drawer "Editar Pendência". Nenhum restart necessário —
`style.css` é asset estático. Auditoria de acoplamento segue em 0.

---

## 2026-08-12 — Quant Lab: grade de 2 colunas de verdade na seção Notícias (alinhamento + Manchetes fechando o vão vazio)

Jesué mandou print anotado com setas/X vermelho: os cards de "Impacto do
Dia"/"Reação Real de Preço" (coluna esquerda) e "Próximo Evento"/
"Manchetes em Destaque" (coluna direita) não alinhavam entre si, e sobrava
um vão vazio grande embaixo do card de Manchetes.

**Causa raiz**: a seção usava DUAS linhas `flex` empilhadas independentes
— linha 1 (`Impacto do Dia` flex:2 / `Próximo Evento` flex:1) e linha 2
(coluna de Reação+Surpresa+Mentor flex:1 minWidth:380 / Manchetes
maxWidth:540). Cada linha calculava a largura das colunas do seu jeito, e
como os valores de `flex`/`minWidth`/`maxWidth` entre as duas linhas não
eram os MESMOS, as bordas dos cards nunca alinhavam — coincidência, não
garantia estrutural.

**Fix**: virou uma grade CSS Grid única (`gridTemplateColumns: 'minmax(0,
1fr) 420px'`) com 2 `html.Div` filhos (cada um um `flex-column` empilhando
seus cards) — coluna esquerda (Impacto do Dia, Reação, Surpresa, Mentor) e
coluna direita (Próximo Evento, Manchetes) usam a MESMA largura de coluna
em toda a seção, alinhado por construção. `alignItems: 'stretch'` (padrão
do Grid) faz a coluna direita esticar até a altura da esquerda; dentro
dela, o card de Manchetes ganhou `flex: '1'` pra consumir todo esse espaço
extra. `assets/widgets_mercado.js` também mudou: em vez do width/height
fixos em px (480×550, herança de quando o card não esticava), agora mede
o container real (`getBoundingClientRect()`) DEPOIS do grid já ter
esticado ele, e manda a largura/altura reais pro `FJWidgets.createWidget`
— o widget nasce do tamanho certo em vez de deixar vão vazio dentro do
próprio card.

Verificado ao vivo (restart + browser real): cards da coluna esquerda
(`x: 28→801`, 773px) e da coluna direita (`x: 817→1237`, 420px) idênticos
em TODAS as linhas — zero desalinhamento. Card de Manchetes esticou até
`bottom: 2018px` contra `2002px` da coluna esquerda (era ~676px de vão
vazio antes, virou ~16px, arredondamento normal de grid/gap).

**Módulos tocados:** `dashboard.py`, `assets/widgets_mercado.js`.

---

## 2026-08-08 — Quant Lab: espaços vazios e formatação da linha Hero/Notícias

Follow-up pedido pelo Jesué depois de ver a reorganização (entrada
anterior): "resolva os espaços vazios e revise as fontes e formatações".
3 problemas reais achados e corrigidos, todos confirmados por medição via
`getBoundingClientRect()`/`getComputedStyle()` no navegador real, não só
inspeção de código:

1. **Vão vazio na linha do Hero**: calendário (TradingView) ficou mais
   alto que a caixa-gradiente do Hero por natureza (tabela de eventos vs.
   5 gauges) — com `alignItems: 'flex-start'` a caixa do Hero parava aos
   404px enquanto o calendário ia a 642px, sobrando ~238px de página
   "nua" (fora de qualquer caixa) embaixo do Hero, ao lado do calendário
   ainda visível. Corrigido: `alignItems: 'stretch'` (as duas colunas
   dividem a mesma altura, 642px) + `justifyContent: 'center'` dentro da
   caixa-gradiente (o conteúdo do Hero fica centralizado verticalmente em
   vez de grudado no topo com vão vazio embaixo) — confirmado que o
   espaçamento ficou simétrico (~144px em cima e embaixo do conteúdo).
2. **Card do FinancialJuice esticado até a largura total**: o widget deles
   tem largura FIXA em px (480px, a lib não aceita '100%' como a do
   TradingView aceita) — o card ocupava a largura inteira da seção
   (~1156px), sobrando ~676px de vão vazio à direita do widget. Corrigido
   com `maxWidth: 540px` no card — agora ele abraça o conteúdo real.
3. **News Impact / Próximo Evento fora do padrão dos demais cards da
   seção**: usavam `radius='md'`/`p='md'` (os outros 5 cards da seção
   usam `'lg'`) e um rótulo solto ("PRÓXIMO EVENTO" maiúsculo) em vez do
   padrão ícone+título (`ThemeIcon` + `dmc.Text fw=600`) usado em todo o
   resto do Quant Lab — ficava visualmente destoante bem no topo da
   seção, logo abaixo do Hero. Corrigido pros dois: `radius='lg'`,
   `p='lg'`, cabeçalho ícone+título (Impacto do Dia/tabler:gauge/vermelho,
   Próximo Evento/tabler:clock/teal — cores escolhidas pra não repetir
   nenhuma das já usadas na seção). Mesmos ids de sempre nos elementos de
   dado (`news-impact-nivel-badge` etc.) — só a casca ao redor mudou,
   nenhuma callback tocada.

**Fontes**: revisão confirmou que `dmc.Text` já renderiza em Inter
(`getComputedStyle` real: `"Inter, system-ui, sans-serif"`), igual ao
resto do app (`FONTS['body']` = Inter) — não havia divergência de família
de fonte entre componentes DMC e o texto bruto (`html.Span`/`html.Div`
com `FONTS[...]` inline). O que destoava era mesmo formatação de card
(item 3 acima), não a fonte em si.

**Módulos tocados:** `dashboard.py` (só estilo/formatação — nenhuma
lógica de dado nova, nenhum id renomeado).

---

## 2026-08-07 — Quant Lab: calendário pro Hero, blocos de notícia pra cima do Market View, cards de widget alinhados ao padrão TradeZella

Reorganização pedida pelo Jesué depois de ver a tela real: a seção
"CALENDÁRIO & NOTÍCIAS" (calendário + reação de preço + FRED + Mentor de
IA + manchetes) ficava no FIM do Quant Lab, abaixo até de Price Action —
enterrando justamente o alerta de risco que motivou o módulo inteiro (o
stop real no payroll que abriu a sessão). Também apontou que a UX não
seguia o padrão TradeZella do resto do app.

**Achado revisando o UX**: os containers do widget do TradingView
(calendário) e do FinancialJuice (manchetes) eram `html.Div` soltos, sem
`tz-card`, sem borda, sem título — os únicos blocos do Quant Lab fora do
padrão visual usado em todo o resto (`dmc.Card` com `className='tz-card'`,
ícone+título no cabeçalho, borda/sombra/radius consistentes). Corrigido:
novos `_bloco_calendario_tradingview()`/`_bloco_manchetes_financialjuice()`
envolvem os mesmos containers vazios (ainda 100% preenchidos client-side
por `assets/widgets_mercado.js`, nenhuma mudança de JS) no card padrão.

**Reorganização**:
- Calendário econômico (TradingView) saiu da seção de notícias e foi pro
  HERO, ao lado dos gauges/indicadores principais (pedido: "junto com os
  primeiros indicadores") — hero virou uma linha flex de 2 colunas
  (caixa-gradiente do Hero + card do calendário), `alignItems: 'flex-
  start'` (testado primeiro com `'stretch'`, esticava a caixa-gradiente
  pra 641px com bastante espaço vazio — corrigido pro tamanho natural de
  cada coluna).
- O restante da seção (News Impact/Próximo Evento, Reação Real de Preço,
  Surpresa Econômica/FRED, Mentor de IA — Notícias, manchetes do
  FinancialJuice) virou uma seção "NOTÍCIAS" própria, movida pra logo
  abaixo do Hero — ANTES do Market View (pedido: "acima do marketview").
  Ordem final: Hero+Calendário → Notícias → Market View → Rastreador de
  Tendência → Price Action.

Verificado ao vivo (restart real + browser real, 1 aba só): ordem no DOM
confirmada (`card-calendario-tradingview` → `NOTÍCIAS` → `card-
financialjuice-noticias` → `MARKET VIEW` → `RASTREADOR DE TENDÊNCIA` →
`PRICE ACTION`), os dois cards de widget mostraram borda/sombra/título
reais via `getComputedStyle` (mesma classe `tz-card` dos outros
componentes DMC), e ambos os widgets seguiram carregando normalmente
(`dataset.wired='1'`, filhos montados). Achado à parte durante a
verificação (não-bug): checar `getBoundingClientRect()` menos de ~2s
depois de clicar num item do menu lateral pega o painel ainda em
transição (React Router client-side + callback do servidor) — não é
sinal de navegação quebrada, só checar cedo demais.

**Módulos tocados:** `dashboard.py` (só reorganização/wrapping — nenhuma
lógica de dado nova).

---

## 2026-08-07 — Discursos de autoridade (Fed/governo) tratados como categoria própria

Quarta leva do mesmo dia. Jesué pediu explicitamente pra "implementar os
discursos do Fed" depois de eu ter registrado isso como pendência na
entrada anterior — o Forex Factory classifica "FOMC Member X Speaks"/
"President X Speaks" como impacto Low (não é dado agendado, é fala), o
que SUBESTIMA o risco real: é justamente o tipo de evento imprevisível
(comentário fora do script move mercado sem aviso).

`_eh_discurso(nome)` (`calendario_economico.py`) — heurística confirmada
contra o feed real: título sempre termina em "Speaks". A partir disso:
- **Pontuação própria** no News Impact (`PONTOS_POR_DISCURSO = 1`, não
  mais 0 como Low genérico).
- **Dia especial `discursos_fed`** quando há 2+ discursos no mesmo dia
  (1 isolado não vira badge — quase todo dia tem 1, viraria ruído).
- **`obter_proximo_evento_relevante`** agora inclui discursos mesmo sendo
  Low — testado ao vivo: "FOMC Member Bowman Speaks" (antes ficava
  escondido) agora aparece como Próximo Evento, com badge **"DISCURSO"**
  em amarelo (não "BAIXO" — rebaixar pra baixo destruiria o propósito
  de trazer isso à tona).
- **Resumo pro Mentor de IA** marca esses eventos com
  `[DISCURSO — imprevisível, sem horário de reação previsível]`, e o
  prompt (`ai_analyst._montar_prompt_analise_noticias`) ganhou instrução
  específica: cautela pelo PERÍODO da fala inteira, não um horário exato
  como nos dados agendados.

**Módulos tocados:** `calendario_economico.py`, `ai_analyst.py`,
`dashboard.py`.

---

## 2026-08-07 — Indicador de Sentimento de Notícia, Bloco 1: Reação Real de Preço

Jesué pediu um indicador de sentimento (medo/ganância) comparando com
cenários anteriores — expectativa frustrada, picos de pânico/empolgação.
Limite duro confirmado antes de implementar: nenhuma fonte acessível
(Forex Factory, TradingView, FinancialJuice) traz o valor "Atual" — sem
isso não dá pra calcular "SE surpreendeu" contra a previsão. Decisão
(AskUserQuestion): 3 blocos SEPARADOS, pra comparar/achar incongruência:
(1) Reação Real de Preço — implementado agora; (2) FRED (surpresa oficial
EUA) — próximo, chave já registrada; (3) RSS + Mentor de IA — pendente.

**Bloco 1** (`calendario_economico.py`): `medir_reacao_evento()` mede via
tick REAL do MT5 (`mt5_loader.buscar_ticks_periodo`) quanto o WIN/WDO se
moveu nos minutos seguintes a um evento — nunca depende de saber o valor
Atual, só o efeito real no book. `comparar_reacao_historica()` compara
contra o histórico do MESMO tipo de evento (percentil 90 = pico de
pânico/empolgação, convenção documentada: WIN alta=empolgação/baixa=
pânico, WDO invertido — fuga pro dólar). Nova tabela
`data/base_processada/eventos_reacao.parquet` (`persistencia.
salvar_reacao_evento_append`, mesmo padrão de `salvar_eventos_ordens_
append`). `backfill_reacoes_estaticas()` popula 1x pros tipos estáticos
recorrentes (NFP/FOMC/Copom/IPCA/PIB) usando datas já conhecidas + tick
histórico real — botão manual na UI (nunca automático, é fetch real de
tick, pode demorar).

**3 bugs reais corridos durante a implementação** (todos achados testando
ao vivo, não em teoria):
1. Cache em memória (`_cache_reacoes_hoje`) guardava `None` permanentemente
   se a 1ª medição falhasse por qualquer instabilidade transitória do
   MT5 — nunca tentava de novo. Corrigido pra só cachear SUCESSO.
2. Chave de cache `(datetime, tipo, ativo)` colidia quando múltiplos
   eventos do feed dinâmico caem no mesmo minuto com o mesmo tipo
   genérico `ff_high` (ex: NFP change/Unemployment Rate/Average Hourly
   Earnings, todos no payroll das 09:30) — mostrava 1 evento duplicado e
   escondia os outros. Corrigido incluindo o NOME do evento na chave.
3. Um teste manual meu (reconstruindo a requisição HTTP à mão pra
   depurar) bateu num erro real do Dash ("wildcard multi-output") que
   achei que fosse bug do meu código — investigação (comparando contra
   outros callbacks de saída única já funcionando no arquivo, e testando
   com o formato de wire correto) confirmou que era só o MEU teste
   malformado, não um bug real. Fica registrado como lição: nunca confiar
   em requisição HTTP reconstruída à mão sem comparar contra o formato
   real (mesmo aviso já existia no CLAUDE.md, reforçado aqui na prática).

**Ajustes de UI do mesmo dia** (feedback do Jesué vendo a tela real):
"Próximo Evento" ganhou uma linha com o grau de importância cru (país +
Alto/Médio/Baixo), sempre visível mesmo quando o badge principal é
"DISCURSO" — antes a importância original ficava escondida atrás do
destaque. Mentor de IA — Notícias do Dia ganhou orçamento maior (~200
tokens em vez de ~120 palavras) e um 5º ponto de análise: comenta se a
reação real de preço (Bloco 1) parece proporcional ao evento ou destoou,
citando o percentil histórico quando disponível — conecta os blocos 1 e
3 de propósito, sem inventar comparação quando não há histórico
suficiente ainda (testado ao vivo: resposta real do Gemini admitiu
"não é possível afirmar" corretamente, em vez de forçar uma conclusão).

**Módulos tocados:** `calendario_economico.py`, `persistencia.py`,
`ai_analyst.py`, `dashboard.py`.

---

## 2026-08-07 — Indicador de Sentimento de Notícia, Bloco 2: Surpresa Econômica (FRED)

Segundo dos 3 blocos separados (ver entrada do Bloco 1 acima). Jesué
registrou uma chave grátis no FRED (Federal Reserve Bank of St. Louis) e
colou no chat; salva em `config_backtest.FRED_API_KEY` seguindo o mesmo
padrão hardcoded de `GEMINI_API_KEY`/`OPENROUTER_API_KEY` já usado no
projeto.

**Novo módulo `fred_dados.py`**: compara o valor ATUAL oficial dos EUA
(FRED) contra a Previsão que já vem do Forex Factory (`evento['forecast']`)
— nenhuma fonte de calendário acessível traz o Atual, por isso o FRED.
Mapeamento pequeno e explícito, só 3 tipos confirmados (`UNRATE`,
`PAYEMS` com `units=chg`, `CPIAUCSL` com `units=pch`/`pc1` pra m/m e y/y)
— nunca "adivinha" série pra um título não conferido. `calcular_surpresa()`
classifica acima/dentro/abaixo do esperado; `obter_surpresas_recentes()`
alimenta a UI. Cache em disco por série (TTL 3h, mesmo padrão do feed do
Forex Factory). Limitação documentada no próprio módulo: FRED reflete a
revisão mais recente da série, não o "1º print" que o mercado viu no
instante do release (endpoint ALFRED resolveria, não implementado).

**Bug real achado e corrigido durante a implementação**: `_eventos_
dinamicos_todos_niveis()` (Bloco Fase 2 do calendário) nunca propagava
`forecast`/`previous` do feed bruto do FF pros eventos normalizados —
toda surpresa calculava como `'sem_previsao'` mesmo com o FRED
retornando o valor Atual certo. Corrigido incluindo os dois campos na
normalização.

**UI** (`dashboard.py`): novo card "Surpresa Econômica (FRED)" no Quant
Lab, logo abaixo de "Reação Real de Preço" — mesmo padrão casca/valor,
mas sem botão manual (ao contrário do Bloco 1): a consulta FRED já é
cacheada em disco e o filtro de "evento de hoje com mapeamento" é barato,
atualiza sozinho no tick de 30s (`interval-slow`).

Verificado ao vivo (restart real + browser real, protocolo de cautela em
vigor desde o incidente do FinancialJuice — 1 aba só, sem retry
repetido): card renderizou o payroll de hoje corretamente — "Non-Farm
Employment Change: ABAIXO DO ESPERADO, Atual: -23 · Previsão: 85" e
"Unemployment Rate: ABAIXO DO ESPERADO, Atual: 4.1 · Previsão: 4.2" —
batendo com o valor real do FRED checado manualmente antes.

**Módulos tocados:** `fred_dados.py` (novo), `calendario_economico.py`,
`config_backtest.py`, `dashboard.py`.

---

## 2026-08-07 — Indicador de Sentimento de Notícia, Bloco 3: RSS real + Mentor de IA com score estruturado

Terceiro e último bloco (ver entradas dos Blocos 1/2 acima). Fecha o
objetivo original do Jesué: "quero a reação real do preço e a informação
que é transmitida, até para comparar, avaliar incongruências" — Bloco 1
dá a reação, Bloco 3 dá a informação (notícia real, legível por código).

**Novo módulo `noticias_rss.py`**: `obter_manchetes_investinglive()` lê o
RSS oficial do InvestingLive (ex-ForexLive, `investinglive.com/feed/`,
mesmo domínio redirecionado 301 — pesquisado e confirmado como feed de
primeira parte, não scraping de terceiro). Parse com `xml.etree.
ElementTree` (stdlib, sem dependência nova). Mesmo padrão de cache
disco(15min)+memória(60s) do feed do Forex Factory — nunca martela a
rede, nunca inventa manchete se a rede/cache falhar. Confirmado ao vivo
com dado real do dia: a manchete mais recente do feed já era sobre o
próprio payroll do incidente que motivou a sessão inteira ("...Non-farm
payrolls turn negative, dollar drops").

**`ai_analyst._montar_prompt_analise_noticias`** ganhou as manchetes reais
(traduzidas/interpretadas pelo próprio Mentor, pedido original: "as
notícias estão em inglês, vamos facilitar a interpretação") + um 5º ponto
que cruza a manchete com a reação real de preço (Bloco 1) atrás de
incongruência — e um **score estruturado** no fim da resposta, numa
última linha separada (`SENTIMENTO_JSON: {"nivel": "medo|neutro|
ganancia", "intensidade": 0-100, "justificativa": "..."}`).
`_extrair_sentimento()` separa essa linha do texto exibível e VALIDA o
JSON antes de confiar nele (nível fora do vocabulário esperado ou JSON
malformado vira `None`, nunca quebra a UI nem inventa um nível). Testado
isoladamente com 4 casos (formato correto, sem a linha, nível inválido,
intensidade fora de [0,100] — clampa) antes de testar ao vivo.

**UI**: badge de sentimento (`MEDO`/`NEUTRO`/`GANÂNCIA` + intensidade) no
cabeçalho do card "Mentor de IA — Notícias do Dia" já existente — só
aparece quando há análise gerada hoje com o campo `sentimento` presente
(análises geradas ANTES desse bloco, no formato antigo, mostram o card
sem badge, nunca um valor inventado).

Verificado ao vivo com chamada REAL ao Gemini (restart + browser real, 1
aba só): clicou "Gerar nova leitura", resposta real classificou o dia
como payroll de alto impacto, badge renderizou **"MEDO 70"**, e o texto
citou de verdade a manchete real ("Non-farm payrolls ficaram negativos e
o dólar caiu") cruzando com a reação real do WIN (+685 a +695 pts em
15min) — "parece congruente... sugerindo um impacto positivo para o
índice brasileiro". Conferido no arquivo de cache em disco
(`mentor_analise_noticias.json`) que o `texto` salvo NÃO contém a linha
`SENTIMENTO_JSON` (extraída corretamente antes de persistir).

**Módulos tocados:** `noticias_rss.py` (novo), `ai_analyst.py`,
`dashboard.py`.

Com isso, os 3 blocos do Indicador de Sentimento de Notícia (pedido
original: "gerar um indicador de sentimento de notícia... comparar com
cenários anteriores se houve expectativa frustrada, se houve picos de
pânico ou de empolgação") estão implementados e verificados ao vivo.

---

## 2026-08-07 — News Impact do dia, Próximo Evento e Mentor de IA (Notícias)

Terceira leva do mesmo dia, ainda no painel "Calendário & Notícias"
(entrada abaixo). Pedido do Jesué: analisar quantidade+importância das
notícias do dia num único indicador, com recomendação e sinalização de
dias especiais; e um bloco de Mentor de IA lendo o calendário.

**News Impact do dia** (`calendario_economico.calcular_news_impact_dia`):
soma de pontos por evento do dia — High=3/Medium=1/Low=0 (base estática
Copom/FOMC/NFP/IPCA/PIB + feed dinâmico do Forex Factory, agora em TODOS
os níveis de impacto, não só High) — com PISO garantido pros dias
especiais (Payroll/Super Quarta nunca caem abaixo de ALTO; FOMC ou Copom
isolado nunca caem abaixo de MÉDIO), daí 3 faixas por threshold. Fórmula
e lista de dias especiais (Payroll/Super Quarta/FOMC isolado/Copom
isolado/CPI/IPCA) confirmadas com Jesué via AskUserQuestion. Escopo de
moeda mantido só USD por decisão dele (EUR/GBP/JPY ficam de fora por
enquanto, mesmo afetando DXY→WDO indiretamente).

**Achado real ao verificar os dados**: os calendários de Copom e FOMC
2026 batem na mesma data 6 das 8 vezes (28/jan, 18/mar, 29/abr, 17/jun,
16/set, 9/dez) — parecia suspeito (bug de copy-paste?), mas conferido
contra fontes primárias (federalreserve.gov + CNN Brasil) e confirmado
como dado real: o BCB historicamente agenda o Copom pra reagir à decisão
do Fed no mesmo dia. Não é bug — é exatamente a definição de "Super
Quarta".

**Próximo Evento** (`obter_proximo_evento_relevante`): o próximo evento
Médio/Alto a partir de agora (Low fica de fora, é ruído — "Loan Officer
Survey" não merece virar destaque). Achado real do próprio teste: às
15:23 de hoje, o "próximo evento relevante" já é o PIB Trimestral do
Brasil em 24 dias — porque o feed `thisweek` do FF já não tem mais nada
Médio/Alto pra frente e o `nextweek` ainda não foi publicado pelo CDN
deles. Comportamento correto, não bug (mesmo raciocínio do fix de 404 já
registrado abaixo).

**Achado de pesquisa (a pedido do Jesué)**: o feed do FF traz "FOMC
Member X Speaks" (discursos de membros do Fed) e até "President Trump
Speaks" — hoje contam como Low impact (não entram no Próximo Evento nem
pesam no score), mas são exatamente o tipo de evento que move mercado de
forma imprevisível. Fica registrado como possível refinamento futuro, não
implementado agora.

**Mentor de IA — Notícias do Dia** (`ai_analyst.gerar_analise_noticias_dia`
+ `calendario_economico.montar_resumo_para_mentor_ia`): mesmo padrão já
existente do Mentor de IA operacional (cache diário em JSON, lock por
arquivo, botão nunca recriado pela própria callback) — só que lendo o
calendário econômico estruturado do dia, não o histórico de trades.
**Limitação real, não implementada por decisão do Jesué**: não lê o
FinancialJuice — o widget de manchetes é um iframe de outra origem, sem
como acessar o texto de dentro dele (mesma restrição que já impediu
traduzir o widget). Confirmado com Jesué via AskUserQuestion: escopo só
calendário estruturado por enquanto (buscar notícia real de outra fonte
citada como possível segunda fase, não feita agora).

Testado ao vivo com chamada real ao Gemini no dia do próprio payroll: a
leitura gerada identificou corretamente o dia como Payroll, apontou
09:30 como o horário de cautela, e recomendou esperar a volatilidade
baixar — o mesmo cenário exato do incidente que motivou toda a sessão.

**Módulos tocados:** `calendario_economico.py`, `ai_analyst.py`,
`dashboard.py`.

---

## 2026-08-07 — Painel "Calendário & Notícias" no Quant Lab (TradingView + FinancialJuice)

Passo seguinte da reforma do Quant Lab (entrada abaixo): o painel visual
que motivou tudo desde o início — calendário econômico formato
investing.com + manchetes em destaque. Decisões confirmadas com Jesué:

- **Tabela de calendário**: widget oficial gratuito do **TradingView**
  (`embed-widget-events.js`), não o motor Forex Factory já construído —
  o feed do FF não traz o valor "Atual" (só previsão/anterior), e o
  TradingView mostra tudo igual ao investing.com, sem risco de ToS.
- **Manchetes**: widget oficial do **FinancialJuice** (`widgets.js`,
  `widgetType: NEWS`), em inglês mesmo — tradução exigiria ler conteúdo
  de dentro de um script/iframe de outra origem, o que não dá.

Implementado em `_construir_secao_mercado_externo()` (`dashboard.py`,
nova seção estática no fim do Quant Lab, depois de ESTUDOS) +
`assets/widgets_mercado.js` (novo) — os dois containers ficam vazios no
Python, preenchidos 100% client-side (mesmo padrão de `lw-chart-tracados`:
nenhum Output/callback aponta pra esses ids, então nunca são recriados
pelo tick de 1s). Tema (claro/escuro) lido 1x de `data-theme` no
carregamento, script tags criados via `document.createElement` (script
via `innerHTML` não executa em React).

**Bug real corrigido de brinde**: `calendario_economico.py::
_buscar_feed_ff_da_rede()` tratava QUALQUER erro como falha total —
inclusive um 404 normal do endpoint `nextweek.json` (o CDN do Forex
Factory só publica o arquivo da próxima semana perto da virada; 404 é
"ainda não publicado", não "quebrado"). Sem esse tratamento, o motor de
aviso de notícia podia ficar sem dado dinâmico boa parte do tempo,
silenciosamente. Corrigido pra tratar 404 como "pular esse arquivo,
continuar com o resto" — testado com mock (sem abusar do rate-limit real
deles de novo).

**Incidente de ambiente durante a pesquisa (fica registrado, não é bug de
código)**: ao investigar o embed code do widget do FinancialJuice, o
navegador automatizado ficou instável e precisou ser reaberto várias
vezes seguidas — isso coincidiu com o app do Claude travando (3
reinstalações). Investigação (sem reabrir o site) achou 8+ processos
`chrome.exe` acumulados sem limpeza e um pico real de `LiveKernelEvent`
(`VIDEO_TDR_TIMEOUT_DETECTED`) no log de eventos do Windows, concentrado
exatamente na janela do problema — GPU integrada (AMD Radeon) provavelmente
saturada por várias instâncias simultâneas de Chrome compondo uma página
pesada em tempo real. Ver `INVESTIGACAO_CRASH_FINANCIALJUICE_2026-08-07.md`.
Implementação final feita com verificação cautelosa (1 aba só, monitorando
memória de processo antes/depois de cada widget) — TradingView e
FinancialJuice confirmados renderizando corretamente, sem pico de
recursos (2382→2407→2328→2208 MB ao longo do teste, estável).

**Módulos tocados:** `dashboard.py`, `assets/widgets_mercado.js` (novo),
`calendario_economico.py`.

**Ajuste do mesmo dia (feedback do Jesué vendo a tela real)**:
`countryFilter: 'us,br'` no widget do TradingView — o padrão era "top 20
economias" (ar/au/br/ca/cn/fr/de/in/id/it/jp/kr/mx/ru/sa/za/tr/gb/us/eu),
ruído demais pro que interessa aqui. Pedido de posicionar a lista já
rolada pro próximo evento ("Coming in") não é possível — é um iframe de
outra origem, sem parâmetro documentado pra isso e sem como controlar
scroll interno de iframe cross-origin pela nossa página (limitação real
do browser, não falta de tentativa). Jesué confirmou seguir só com o
filtro de país.

**Observação registrada (mesmo dia)**: o destaque em vermelho de notícia
importante que existe no site principal do FinancialJuice ("ÚLTIMA HORA")
NÃO aparece no widget "Headlines" gratuito embutido aqui — as opções de
config desse widget (Mode, Height, Width) não incluem nada de destaque/
highlight. Provável recurso exclusivo do site principal ou do tier pago
("GO ELITE"). Jesué confirmou manter o widget como está, sem tentar
recriar esse destaque do nosso lado.

---

## 2026-08-07 — Reforma do Quant Lab: padrão TradeZella (DMC + AG Grid + Tabler)

**O pedido.** Depois de fechar a Fase 2 do calendário econômico, Jesué
apontou que o painel visual de calendário/notícias que ele queria só faz
sentido dentro de um Quant Lab já modernizado — "precisamos abrir a caixa
do quant lab e fazer uma reestruturação completa... ainda não fizemos o
rollout do novo UX lá, começamos por aí" ("puxa o fio"). O Quant Lab
(Hero/gauges, Market View, Rastreador de Tendência, Price Action +
Traçados) era a última seção do app ainda 100% no estilo pré-TradeZella
(`html.Div`/estilo inline/Plotly Indicator estático/glifos Unicode como
ícone) — a decisão de escopo original do redesenho (`spec_redesenho_
tradezella.md`) já previa isso como a etapa final ("app inteiro").
Planejado via EnterPlanMode/ExitPlanMode, plano em
`C:\Users\jesue\.claude\plans\frolicking-jumping-pascal.md`.

**A decisão arquitetural central.** `atualizar_dashboard` (callback único,
dispara a cada 1s via `interval-live`) reconstruía `hero-conteudo`/
`market-view-conteudo`/`rastreador-conteudo` do zero a cada tick. Se os
gauges/cards virassem componentes DMC animados sem mudar isso, a transição
visual (preenchimento do anel, fade-in) reiniciaria ou quebraria a cada
segundo — regressão real, não hipotética. Solução: separar "casca" de
"valor" — a árvore de componentes (com ids estáveis) é montada 1x no
layout estático; um callback de VALOR (ainda em `interval-live`) só troca
leaf props (`sections`/`children`/`style` de nós específicos), nunca o
`children` do wrapper Card/RingProgress em si. Confirmado ao vivo via
marcador de teste (`data-marca-teste` injetado via JS, sobrevivendo a
múltiplos ticks) que os nós DOM nunca são recriados.

**Por bloco:**
- **Toolbar de Traçados** (feito primeiro — estático, zero acoplamento
  com o tick): `_botao_reset_zoom` (glifo `⟲`) → `DashIconify(tabler:
  refresh)`; "— Nível S/R" ganhou `tabler:minus`; "+ Criar linha" virou
  `dmc.Button`. Zero mudança nos seletores/dataset que `assets/lwchart.js`
  usa — testado ao vivo (toggle de ferramenta, reset zoom).
- **Market View + Rastreador de Tendência**: 5 cards de Market View + 5
  tiers do Rastreador + card único da MME21 viraram `dmc.Card` com ids
  estáveis (`mv-{slug}-*`/`tier-{nivel}-corpo`). MME21 tem variação
  estrutural real (sem-dado/lateral/normal) — fica numa casca
  (`dmc.Card`) estática com um `html.Div` interno que troca `children` a
  cada tick sem recriar o Card externo. Setas `▲`/`▼`/`—`
  (`_LABEL_TENDENCIA_TIER`) → `DashIconify`. Novo callback
  `atualizar_market_view_rastreador_valores` duplica a leitura de
  `extrair_metricas`/`analisar_rastreador_tendencia` já feita em
  `atualizar_dashboard` (DataFrame já em memória, barato) em vez de
  acoplar via Store extra.
- **Hero (5 gauges)**: `gauge_cockpit()` (arco Plotly customizado, sem
  transição nativa nenhuma — SVG não anima path sozinho) → `dmc.
  RingProgress` (decisão confirmada com Jesué via AskUserQuestion — perde
  a identidade visual de "agulha+arco cockpit", ganha transição de
  preenchimento real). Cores passaram de hex literal (`PALETA_GAUGE`,
  exigido pelo Plotly SVG) pra `C['x']` (`var(--x)`, reativo a tema de
  graça — `dmc.RingProgress` aceita CSS var normalmente).
  `_gauge_clicavel`/`assets/hero_gauges.js` (clique delegado, NUNCA
  `n_clicks` — mesma causa raiz do bug histórico "WIN/WDO reverte
  sozinho") preservado sem NENHUMA mudança de JS — testado ao vivo
  clicando 2 gauges (estático "Força" e dinâmico "Correlação"), balão
  explicativo abriu certo nos dois. Painel CORRELACIONADOS extraído de
  `construir_hero` pra ficar na mesma linha flex estática dos gauges
  (`hero-correlacionados-conteudo`, ainda reconstruído a cada tick — é
  texto puro, sem animação, então é inofensivo). `_POSICAO_TAIL_GAUGE`
  (posição da seta do balão) recalculada pro novo tamanho de gauge
  (200px→150px) e conferida via `getBoundingClientRect` — bateu exato
  (75/233/391/549/707).
- **Limpeza (ESTUDOS)**: badges FORTE/VIOLADO/REVERSÃO DE PAPEL
  (`_card_estudo_tracado`) → `dmc.Badge`; toggle `▾`/`▸` de "Ver histórico
  de toques" → `DashIconify(tabler:chevron-down/chevron-right)`, id de
  pattern-matching preservado — testado ao vivo (clique real expandiu o
  histórico e trocou o ícone).

**Achado de ambiente (de brinde, mesmo dia):** `parar_super_quant.py` não
encontrava o processo real do dashboard quando iniciado via `Iniciar Super
Quant.vbs` (roda `dashboard.py` via `runpy` DENTRO do próprio processo
`pythonw.exe` de `iniciar_headless.pyw` — nunca aparece "dashboard.py" na
`CommandLine`) — corrigido no mesmo dia, `ALVOS` ganhou
`"iniciar_headless.pyw"`.

**Verificação:** `testes/auditoria_ids_callbacks.py` em 0 acoplamentos
depois de cada uma das 4 fases; navegador real (Browser pane) a cada
restart — console sem erro novo, `/_dash-update-component` em 200 OK,
dado real da base de produção em todos os blocos (não simulado). Restart
necessário a cada mudança (processo não recarrega sozinho, achado de
ambiente já documentado).

**Pendente:** widget visual de calendário/notícias (investing.com-style +
FinancialJuice em destaque) e relógio de sessões — próximo passo natural
agora que o Quant Lab está no padrão novo. `gauge_cockpit()` removida
(órfã depois da troca pra RingProgress); `_seta()` (helper não usado,
`▲`/`▼` em texto puro) permanece — dead code pré-existente, fora do
escopo desta reforma.

**Módulos tocados:** `dashboard.py` (único arquivo — a reforma inteira
ficou contida nele, sem mudança em `assets/*.js`/`assets/*.css`).

---

## 2026-08-07 — Calendário econômico Fase 2: motor dinâmico + aviso no sino de notificações

**O gatilho.** Jesué deixou uma ordem pendurada e foi estopado em
segundos quando o payroll (NFP) de 07/08/2026 saiu — ele não sabia que
havia divulgação de alto impacto naquele horário. `calendario_economico.py`
já existia desde a Fase 1 (2026-07-02/04), mas só cobria Copom/FOMC/NFP via
listas fixas, **sem nenhuma chamada de rede** (restrição de design
original). Esse incidente motivou revisitar essa restrição.

**Fontes avaliadas e descartadas.** investing.com e financialjuice.com não
têm API oficial — só scraping de terceiros (a lib `investpy` é conhecida
por quebrar contra o Cloudflare deles; revendedores tipo Apify/Parse.bot
cobram e carregam o mesmo risco de quebrar sem aviso). Inaceitável como
fonte pra algo que precisa ser confiável justamente no momento em que mais
importa.

**Fonte escolhida.** Feed público do Forex Factory
(`nfs.faireconomy.media/ff_calendar_thisweek.json` + `nextweek.json`) —
sem chave, é o que EAs de MT4/MT5 usam oficialmente pra isso. Filtra
eventos `country=USD` + `impact=High` (CPI, PPI, Retail Sales, ISM,
Jobless Claims, GDP, discursos do Fed, e o próprio NFP). Confirmado ao
vivo que o feed trazia exatamente o payroll do incidente (Non-Farm
Employment Change / Unemployment Rate / Average Hourly Earnings, 08:30
ET). Não cobre BRL — lado Brasil (IPCA, PIB Trimestral) virou lista
estática nova a partir do calendário oficial do IBGE, mesmo padrão já
usado pro Copom/BCB.

**Robustez.** Cache em disco (TTL 3h, `data/calendario_ff_cache.json`,
throttle real do FF é 2 downloads/5min — confirmado batendo nisso durante
o próprio teste) com fallback pra cache vencido se a rede cair, e cache em
memória (TTL 60s) — necessário porque `dashboard.py` chama
`janela_de_noticia_ativa()`/`proximos_eventos()` a cada 1s via
`interval-live`; sem o cache em memória seria 1 leitura de disco por
segundo pra sempre. Nunca crasha, nunca inventa data — sem rede e sem
cache, retorna vazio.

**Sino de notificações.** O badge original (Fase 1) ficava só dentro do
painel Quant Lab (`status-calendario`) — mas Jesué opera na aba Posição,
não no Quant Lab, então nunca veria o aviso. Adicionado um 5º tipo de
notificação (`aviso_noticia`) ao sistema de toggles já existente em
`config_operacional.py` (upgrade 2026-08-04, item 1D) — o sino global no
rodapé do menu lateral é visível em qualquer aba, incluindo Posição.
Aproveitado pra também preencher de verdade o conteúdo do popover do sino
(antes um placeholder fixo "Nenhuma notificação do Quant Lab ainda.",
mesmo com pendência real) — um sino aceso sem dizer o quê não evita
ninguém ser pego de surpresa de novo.

**Módulos tocados:** `calendario_economico.py` (motor dinâmico + IPCA/PIB),
`config_operacional.py` (`aviso_noticia` em `_NOTIFICACOES_PADRAO`),
`dashboard.py` (`atualizar_badges_menu` liga `janela_de_noticia_ativa`, novo
Switch em Configurações, conteúdo real do popover de notificações).

**Pendente:** widget visual de calendário/notícias (investing.com-style +
FinancialJuice em destaque) e relógio de sessões — deixados por pedido do
Jesué pra depois da reforma do Quant Lab (ver Pendências conhecidas acima).

**Addendum, mesmo dia — bug de brinde corrigido.** Ao reiniciar o dashboard
pra aplicar essa Fase 2, `parar_super_quant.py` só matou o filho
`diario_app_classico.py` e deixou o processo real do dashboard vivo
(porta 8050 continuou respondendo) — precisei achar e matar o PID à mão.
Causa: `iniciar_headless.pyw` roda `dashboard.py` via `runpy.run_path`
DENTRO do próprio processo `pythonw.exe`, nunca como subprocess, então a
`CommandLine` nunca contém "dashboard.py". Corrigido adicionando
`"iniciar_headless.pyw"` a `ALVOS` — validado via dry-run (sem matar o
processo de verdade) contra a execução real.

---

## 2026-07-30 — Classificação retroativa das estratégias, Editar no Histórico e fusão do bloco de Confiabilidade

**O problema.** O Diário tinha **dois vocabulários de estratégia que nunca
foram reconciliados**: 11 slugs herdados da importação do XLSM
(`suporte_resistencia`, `inversao_polaridade`, `pullback_mme21`,
`medias_moveis`…) marcando 140 dos 225 trades, e um cadastro editável de 16
estratégias com checklist, das quais 6 nunca tinham sido usadas uma única vez.
67 trades não tinham estratégia nenhuma. Os painéis "Score de Confiabilidade"
e "Por Estratégia" se contradiziam porque liam listas diferentes.

**Causa raiz do desencontro dos painéis:**
`calcular_score_confiabilidade` varria `ESTRATEGIA_TAGS_CANONICAS` — a lista
de **bootstrap**, congelada no código, usada só pra semear a tabela na
primeira execução. Como o cadastro virou editável depois disso, as duas listas
divergiram. Agora varre o cadastro ativo (`dt._tags_para_pontuar`), mais
qualquer slug que apareça nos trades — nunca esconder resultado real de um
setup desativado depois de usado.

**Reclassificação.** `migracao_classificacao_estrategias.py` (mapa auditável
trade a trade, cada linha com o motivo). 206 trades reclassificados, 19
preservados, 0 slugs legados restantes, 0 trades sem estratégia. A fonte de
cada classificação é o `resumo_operacional` escrito pelo Jesué na época, o
`estrategia_raw` (que **não** é tocado, então a rotulagem original continua
auditável) e a leitura dos prints para os trades cujo resumo é só "Veja o
print".

Decisão do Jesué que guiou o desenho: *"Inversão de Polaridade e Reteste são
características de uma estratégia... identifique se foi Suporte/Resistência,
bounce/rompimento, pivô"*. O eixo virou **(nível) × (interação)** —
`bounce_em_X` quando o nível segurou, `rompimento_de_X` quando rompeu e a
entrada foi no reteste. Isso explicou por que `rompimento_de_suporte`/
`_de_resistencia` tinham checklist de 7 itens e zero uso: os trades delas
estavam todos rotulados `inversao_polaridade`. Categorias novas: `oco`,
`alinhamento_de_medias`, `espadada` (as duas últimas explicitamente distintas
de `bounce_mme21`, que é a MME21 isolada) e `outros`.

**Editar no Histórico (botão ✎).** `dt.atualizar_trade` — a contraparte de
`atualizar_rascunho`, que só alcança `posicoes_abertas.parquet`. Allowlist de
campos (`CAMPOS_EDITAVEIS_TRADE`): edita-se a LEITURA do trade (estratégia,
texto, contexto emocional); preço, resultado, saldo e data vêm do MT5 e são
fato — reescrevê-los pela UI reabriria a divergência contra o relatório de
performance que a auditoria de 2026-07-28 levou uma sessão inteira pra fechar.

> **Armadilha destrutiva encontrada e travada em teste.** Um `dcc.Dropdown`
> cujo `value` não consta das `options` **não desenha o chip**. O usuário
> abriria o pop-up, veria o campo vazio, salvaria — e o `State` devolvido pelo
> Dash APAGARIA a classificação existente. Com 140 trades carregando slugs
> fora do cadastro, isso teria comido a classificação de dois terços do
> Diário. Corrigido por `_opcoes_com_valores_atuais` (acrescenta o valor
> gravado às options, marcado "(fora do cadastro)"), com
> `testes/teste_opcoes_fora_cadastro.py` conferindo contra o dado real.

**Fusão dos blocos.** "Score de Confiabilidade" + "Por Estratégia" viraram um
bloco só, **"Confiabilidade por Estratégia"**, ordenado por saldo, com seta ▶
por linha abrindo o detalhe (direção, janela, ativo, zero a zero, drawdown,
sequências, melhor/pior trade). A conta mora em `dt.detalhe_estrategia`,
compartilhada pelos 2 skins. A seta segue a regra recorrente do projeto: botão
estático, callback só escreve numa linha irmã.

**Estudo resultante:** `PLANO_DE_TRADE_AGOSTO_2026.md`. O achado central é que
4 estratégias somam +R$ 776 (50% de acerto) e 4 outras somam −R$ 740 (16%) —
quase simetria perfeita, e é por isso que o ano fecha em −R$ 436. Mais: 12 dias
com 5+ operações custaram −R$ 627, e 31% de todas as operações morrem
exatamente em R$ 0,00 no breakeven.

---

## 2026-07-27 a 2026-07-28 — Motor MT5→Diário: duplicidade, pernas de hedge e alinhamento anual

Detalhe cru (causa raiz de cada bug, com arquivo:linha) em
`LOG_VARREDURA_BUGS.md`. Aqui só o porquê.

**1. Um ticket virava vários trades.** `tickets_finalizados.parquet` existe pra
impedir isso e registrou o ticket `308536027` sendo finalizado **14 vezes** —
a marca era gravada certo e nunca lida. `finalizar_posicao` remove a linha de
`posicoes_abertas.parquet` como último passo, e era só dali que
`listar_pendencias_historico` se protegia: finalizar *desprotegia* o ticket.
A lápide virou autoridade em 3 pontos, e a garantia real é uma trava de
idempotência **dentro do lock** de `finalizar_posicao`/`finalizar_par_hedge` —
guarda de UI sempre fura (clique duplo, aba stale, os 2 processos do Diário).

**2. "O botão não faz nada" — duas causas.** (a) `prevent_initial_call` NÃO
cobre inserção dinâmica: os botões do pop-up são criados com `n_clicks=0` e
essa inserção dispara a callback. Sem guarda, *abrir* o pop-up já apagava o
rascunho (`descartar_pendencia_editar`) e zerava a store que o "Finalizar"
usaria pra fechar a janela. (b) Callbacks acopladas a ids de outra aba: o Dash
rejeita a callback INTEIRA, em silêncio. Resolvido com um store global de
invalidação (`store-diario-refresh`) — ação nenhuma escreve direto na tabela.
Regra que fica: **callback que grava ou apaga dado nunca age com `n_clicks`
falsy.**

**3. Pernas de hedge viravam operações fantasma.** Conta hedging: 1 operação =
2 posições no MT5. `_parear_hedge_deals` só fundia pernas SEM preço de saída —
quando a corretora cruza as duas (OUT_BY), ambas ganham saída e escapavam. E
como o MT5 devolve `profit=0` nesse cruzamento, cada perna tinha o resultado
recalculado **separadamente**: uma operação de −R$30 virava duas de −R$30.
Nova `_fundir_pernas_fechadas_espelhadas`, com assinatura apertada (mesmo
contrato, volume, dia, direções opostas e **preços espelhados**).
`agrupar_posicoes` também passou a somar volume e usar média ponderada — antes
lia só o primeiro fill, então uma entrada parcial 1+1 saía **pela metade**.

**4. Alinhamento do ano contra o ProfitPro.** De 162 operações/+R$33 para
206/−R$351, batendo dia a dia. Faltavam fevereiro e março inteiros. Ferramenta
nova `testes/auditar_vs_profit.py` compara Diário × export da corretora.

**Erro meu, registrado de propósito:** apaguei 3 operações reais baseado num
export de julho que estava **incompleto**, tratando ausência no relatório como
prova de inexistência — mesmo com o MT5 dizendo que existiam. O export anual
provou o contrário e elas foram restauradas. Lição: conferir a janela e o
total de linhas do relatório antes de tratar uma falta como definitiva.

**5. Recusar uma operação.** Faltava dizer "isto não entra no Diário": a
reconciliação reportava a operação a cada ciclo e a única forma de calar era
registrá-la. Novo `tickets_ignorados.parquet` + `ignorar_pendencia`, ligado ao
botão "Descartar".

**6. Groundwork de BIT.** 2 operações de BITG26 expuseram que `cfg.ATIVOS`
misturava "ativo que o motor processa" com "ativo que o Diário registra".
Separado em `ATIVOS_DIARIO`; `VALOR_PONTO["BIT"]=0.01` (validado contra o MT5:
`tick_value 0.2 / tick_size 20`). Implementação completa planejada em
`spec_implementacao_bit.md`.

**7. Suíte de testes.** Nasceu `testes/` — 60+ asserts, com forte peso em
casos NEGATIVOS (o que não pode ser fundido, apagado ou engolido), mais uma
auditoria estática que reprova acoplamento de callback entre abas.

---

## 2026-07-04

### Correção — clustering limitado a uma janela recente (fim da "grade densa")
**Módulos:** `features.py`, `config_backtest.py`

Implementado o diagnóstico de 2026-07-02: `_clusterizar_pivos_sr` agora
limita o pool de pivôs a `cfg.JANELA_CLUSTERING_CANDLES` candles mais
recentes (filtro aplicado em `t_idx`/`f_idx` logo após serem calculados),
em vez de agrupar toques de toda a base histórica (2+ anos).

**Duas rodadas de teste empírico:**

1. **10.000 candles (~90 dias de pregão)**: resolveu a lentidão do WDO
   (91s → 24s) e deixou a contagem de toques mais realista (17-57 em vez
   de até 137). Mas **não resolveu o espaçamento denso dos clusters** —
   conferi o range de preço do WIN só nos últimos 90 dias e ainda é
   168.505-203.315 (~35 mil pontos!). O WIN tendenciou forte mesmo dentro
   da janela recente, não só nos últimos 2 anos — o diagnóstico original
   (histórico antigo demais) estava certo mas incompleto.

2. **2.500 candles (~23 dias de pregão) — valor mantido**: resultado bem
   melhor. No caso WIN 173.570, a zona mais próxima passou de `173.462
   [173.370-173.535]` (linha do Jesué **fora** da zona) para `173.610
   [173.550-173.675]` (linha **dentro** da zona). Mesma melhora em
   173.180 → zona `173.125 [173.045-173.190]`, também contendo a linha.
   Apareceu inclusive um vão real no ranking (174.022 → 175.150, nada no
   meio) em vez da telha uniforme de antes.

**Trade-off aceito conscientemente**: os casos WIN 171.540 (03/06) e WDO
~5.026 (18/05) — mais antigos que ~23 dias de pregão contados a partir de
hoje — ficam fora do alcance da janela e não têm mais contexto de
clustering válido pra reconferir. Jesué confirmou que vale o trade-off
(o uso real é o dashboard ao vivo, não backtest histórico distante) e
pediu pra manter 2.500 e fechar por aqui, sem buscar um meio-termo.

`run_backtest.py --atualizar` e depois `--features` rodados para WIN/WDO
(a atualização também trouxe ~2 dias de candles novos desde a última
sessão). Integridade dos parquets conferida antes e depois de cada rodada.

### Verificação — sinal intradiário conferido candle a candle contra `image76.png`
**Módulos:** nenhum código mudou; validação empírica

Pendência que ficou aberta em 2026-07-02: o sinal `_rompimento_hoje` nunca
tinha sido conferido contra o gráfico do diário, só a narrativa estrutural
geral. Conferi as duas zonas próximas das linhas do Jesué (173.570 e
173.180) candle a candle no dia 17/06: às 09:00 (fechamento 172.595, gap de
abertura) vários níveis simultâneos disparam `rompeu_hoje`; às 09:10
(máxima local, bate com a elipse do gráfico em 173.180) o rank mais
próximo confirma `pullback_confirmado_hoje`; às 09:15 o nível 173.570 (rank
1) dispara `rompeu_hoje` pela primeira vez, oscila (`pullback_confirmado_
hoje` 09:25-09:45), e às 09:50 (fechamento 173.805, exatamente onde a
elipse do gráfico marca o rompimento decisivo) dispara `rompeu_hoje` de
novo — bate quase exatamente com a leitura visual. Pendência fechada.

### Calibração — pesos e constantes do sinal intradiário e do `nivel_forte`, via backtest empírico
**Módulos:** `config_backtest.py`

Com o motor rodando bem mais rápido (ver correção de performance abaixo),
foi possível rodar um backtest real sobre os ~113 mil candles de WIN+WDO
em vez de só validar caso a caso:

1. **`PESO_ROMPIMENTO_INTRADAY` e `PESO_ROMPIMENTO_INTRADAY_PULLBACK`**:
   medi a taxa de continuação real após cada evento `rompeu_hoje`/
   `pullback_confirmado_hoje` (fechamento N candles depois ainda do lado
   esperado). Resultado: `pullback_confirmado_hoje` acerta ~63% em 30min
   caindo a ~58% em 2h (n=407); `rompeu_hoje` sozinho acerta ~60% caindo a
   ~52% (coinflip) em 2h (n=461) — confirma a doutrina (reteste confirmado
   > rompimento cru) mas com edge mais modesto do que os pesos antigos
   (12/18) sugeriam. Reduzidos para `PESO_ROMPIMENTO_INTRADAY=9` e
   `PESO_ROMPIMENTO_INTRADAY_PULLBACK=15`, preservando a ordem relativa.
2. **`IDADE_MINIMA_NIVEL_FORTE=100` e `TOQUES_MINIMOS_NIVEL_FORTE=3`**:
   testei várias combinações (idade 100-500, toques 3-10) contra a taxa de
   bounce real em candles próximos da zona (±0.3 ATR). Em todas as
   combinações a diferença entre `forte=True` (~60%) e `forte=False`
   (~59%) ficou dentro do ruído — subir a régua não separa melhor.
   Mantidos sem mudança; o achado em si (idade+toques sozinhos discriminam
   pouco) fica registrado como aprendizado, não como pendência.
3. **`JANELA_MAX_RETESTE=40` e `JANELA_INVALIDACAO_WICK_SWEEP=3`** (FSM
   estrutural, não o sinal intradiário): o FSM estrutural só transiciona
   de status em 2-51 candles de 56-57 mil no dataset atual — amostra baixa
   demais pra recalibrar com confiança. Mantidos sem mudança.

Metodologia completa (contagens, taxas por horizonte) documentada nos
comentários de `config_backtest.py`, ao lado de cada constante.

### Correção — zonas espelho agora acumulam toques próprios
**Módulos:** `features.py`

Limitação conhecida desde a Fase 1 (ver `calcular_zonas_sr`): uma zona
espelho (criada quando um rompimento é retestado e confirmado, papel
invertido) nascia com `toques=0` para sempre — só a `forca_herdada`
(decaída) da zona-mãe entrava no score, e toques reais que ela recebesse
depois de criada eram ignorados. Corrigido: depois de criar a zona
espelho, o código agora procura pivôs confirmados (topo/fundo) que caem
dentro da mesma faixa de preço e ocorrem depois da criação, do tipo
compatível com o papel invertido (resistência rompida vira suporte →
procura fundos; e vice-versa), aplicando o mesmo peso/decaimento
(`_peso_toque`) e as mesmas métricas (rejeição/agressão/impulso) do bloco
original — sem reabrir o clustering, só estendendo o mesmo cálculo.

Validado via debug pontual: nas zonas espelho existentes hoje no WIN
(4 no total), nenhuma teve toque novo ainda — conferido que é porque o
preço genuinamente não voltou a fechar dentro dessas faixas estreitas
(0-6 candles em centenas/milhares) desde a criação, não um bug do código.
O mecanismo está correto e pago a partir de agora conforme mais zonas
espelho acumularem histórico.

### Correção de performance — `calcular_buildup_e_double_pressure` (bug de função duplicada)
**Módulos:** `features.py`

Investigando a pendência de performance (~16.5s do pipeline), encontrei a
causa raiz: **havia DUAS definições da mesma função no arquivo**
(`calcular_buildup_e_double_pressure`, uma logo depois da outra) — um bug
de duplicação, provavelmente um rewrite vetorizado antigo que nunca foi
removido quando uma segunda versão foi escrita por cima. Python usa
silenciosamente a ÚLTIMA definição, então a versão vetorizada (rápida)
nunca rodava de verdade — a que rodava era a segunda, que usava
`df.loc[i, col] = valor` dentro de um loop Python por candle (mais um
loop interno de até 30 iterações por candle, para `buildup_duracao`).
`.loc` escalar em loop é uma das operações mais caras do pandas: medido
isoladamente, essa função sozinha levava ~18-19s sobre ~57 mil candles do
WDO.

Reescrevi como uma única função vetorizada (rolling+shift para a média de
buildup, técnica de streak via `groupby().cumsum()` para `buildup_duracao`
e `dp_streak`) — **preservando exatamente a semântica da versão que
estava de fato rodando** (não a da versão morta, que tinha uma semântica
sutilmente diferente: média incluindo o candle atual em vez de só os
anteriores). Validado byte a byte: rodei a implementação antiga (recriada
à parte) e a nova sobre uma fatia de 5.000 candles do WDO e todas as 6
colunas de saída (`buildup_ativo`, `buildup_duracao`, `buildup_pct_atr`,
`double_pressure`, `dp_streak`, `dp_qualidade`) bateram 100% idênticas.

**Resultado**: a função caiu de ~16-19s para ~0.04s (⁓450x mais rápido).
O pipeline completo (`calcular_todos_features`) caiu de ~27-30s (WIN) e
~91s (WDO, após o fix de re-arm do sinal intradiário) para **~3.4s (WIN)
e ~3.7s (WDO)**. `run_backtest.py --features` reexecutado para os dois
ativos.

### Correção — bug WDO→WIN (root cause encontrada e corrigida)
**Módulos:** `dashboard.py`

Bug crítico reportado em 2026-07-02: trocar pra WDO e o dashboard volta
sozinho pra WIN na atualização seguinte. Investigação anterior (leitura
estática do código) não achou a causa; desta vez, encontrei: os botões
`btn-win`/`btn-wdo`/`btn-correlacao` eram recriados do zero (com
`n_clicks=0` fixo no código) dentro de `construir_hero()`, chamada pelo
callback `atualizar_dashboard` — que dispara A CADA SEGUNDO via
`interval-live`. Cada vez que o hero era reconstruído, os 3 botões
"nasciam de novo" com `n_clicks=0`, resetando o contador de cliques no
browser. Quando o Dash detecta que `btn-win.n_clicks` (por exemplo) mudou
de valor (de 1 para 0, por causa do reset), ele dispara `selecionar_ativo`
de novo como se o usuário tivesse clicado em WIN — revertendo a escolha
de WDO, silenciosamente, no próximo tick de 1s.

**Fix:** os 3 botões saíram de `construir_hero()` (que agora só retorna os
velocímetros) e viraram estáticos em `app.layout` — nunca mais recriados
a cada tick. Um callback novo e dedicado (`atualizar_estilo_ativo_
selecionado`) só troca o `style` (cor) dos botões, disparando apenas
quando `store-ativo` muda de verdade (clique real), nunca no tick de 1s —
preservando `n_clicks` intacto no browser. Nova função `_estilo_botao_
ativo(nome, ativo_atual)` centraliza o cálculo do estilo, reusada tanto no
layout estático inicial quanto no callback. Validado via smoke-test
(import + inspeção do layout/callbacks, sem erro); **não testado num
browser real** (sem ferramenta de automação de browser disponível nesta
sessão) — recomendo confirmar visualmente na próxima vez que abrir o
dashboard.

### UX — feedback visual nos botões + pulso ao trocar de ativo
**Módulos:** `dashboard.py`, `assets/style.css` (novo)

Endereça os dois pontos específicos que Jesué reportou em 2026-07-02
(clique "seco" nos botões, sem indicação de carregamento ao trocar de
ativo) — não a revisão ampla de UX que também foi pedida (essa continua
em aberto, ver "Pendências conhecidas"):

- `assets/style.css` (novo — pasta `assets/` é servida automaticamente
  pelo Dash): `.btn-ativo:hover` (brilho) e `:active` (leve encolhimento,
  simulando o botão "afundando" no clique).
- Novo clientside callback disparado só em `store-ativo` (nunca no tick de
  1s): aplica um pulso de opacidade rápido (`trocando-ativo`, 0.35s) no
  container `conteudo-principal` assim que o clique registra — dá
  confirmação visual imediata de que o clique "pegou", sem esperar o
  round-trip do callback principal.

Não testado num browser real por falta de ferramenta de automação nesta
sessão — só validado que o app importa e registra os callbacks sem erro.

### Novo — calendário econômico (Copom/FOMC/NFP)
**Módulos:** `calendario_economico.py` (novo), `dashboard.py`

Implementa a ideia registrada em 2026-07-02 (não opera notícia, mas
horários de alto impacto distorcem a leitura de S/R — foi um payroll que
"gastou" o sinal intradiário no caso WDO 5.231,50). Pesquisei fontes reais
antes de escrever qualquer data (Jesué pediu explicitamente pra não
confiar só na Finnhub free — que só cobre EUA — e pesquisar outras
fontes):

- **Copom**: calendário oficial 2026 divulgado pelo BCB em 24/06/2025
  (8 reuniões, decisão sempre às 18:30 BRT no 2º dia), confirmado via CNN
  Brasil/InfoMoney/B3/Poder360.
- **FOMC**: as 8 reuniões de 2026 direto de
  `federalreserve.gov/monetarypolicy/fomccalendars.htm`, decisão às 14:00
  ET (convertido pra BRT considerando o DST americano via `zoneinfo` —
  o Brasil não tem mais horário de verão desde 2019, então o offset
  ET→BRT varia ao longo do ano).
- **NFP/payroll**: calculado por fórmula (1ª sexta do mês, 08:30 ET) — com
  uma exceção CONFIRMADA: o relatório de junho/2026 saiu em 02/07/2026
  (quinta), não na "1ª sexta" (03/07), porque 04/07/2026 (Independence
  Day) cai numa sexta — confirmado em
  `bls.gov/news.release/archives/empsit_07022026.htm`. **Essa é
  exatamente a mesma data do payroll que aparece no caso real WDO
  5.231,50** documentado pelo Jesué (susto de notícia 09:30-09:50 BRT em
  02/07/2026) — a exceção pesquisada bate com o caso real, não é
  coincidência, é a mesma notícia.

Nenhuma chamada de rede nova no dashboard — as datas são estáticas,
citadas com fonte em cada bloco de `calendario_economico.py`, e o módulo
retorna vazio (nunca inventa) se um ano não tiver calendário carregado.
`dashboard.py` ganhou um badge no cabeçalho (`status-calendario`): mostra
"⚠ JANELA DE NOTÍCIA: [evento]" em vermelho quando `agora` está a até 30min
de um evento, ou o próximo evento dentro de 48h caso contrário.

**Pendência implícita**: as datas de 2026 precisam ser conferidas/
atualizadas quando o calendário de 2027 for divulgado (Copom normalmente
em meados de 2026, FOMC também) — o módulo já foi desenhado pra isso
(dicionário por ano, retorna vazio se faltar).

---

## 2026-07-02

### Correção — sinal intradiário agora rearma, permitindo múltiplos ciclos por dia
**Módulos:** `features.py`

Corrigido o bug de design encontrado mais cedo hoje (ver análise abaixo):
o sinal intradiário (`_rompimento_hoje`) travava no primeiro ciclo
rompimento→pullback do dia e nunca mais reagia, mesmo que o preço
invalidasse esse rompimento e fizesse outro completamente diferente na
sequência. Reescrevi a máquina de estados em `calcular_zonas_sr` (bloco do
sinal intradiário) pra ter 3 transições em vez de 2:

- `nenhum` → `rompeu_hoje`: fechamento além da zona + corpo mínimo (igual
  antes).
- `rompeu_hoje` → `nenhum` (**novo**): se o preço fecha de volta pra
  dentro/além da zona no sentido contrário ANTES de confirmar o reteste —
  invalida o rompimento (rompimento falso) e libera nova detecção.
- `rompeu_hoje` → `pullback_confirmado_hoje`: toque na zona com rejeição
  acima do limiar (igual antes).
- `pullback_confirmado_hoje` → `nenhum` (**novo**): se o preço reverte de
  vez depois do reteste confirmado (fecha do lado oposto ao papel atual da
  zona), libera nova detecção — é isso que faltava pra pegar uma segunda
  sequência genuína no mesmo dia.

**Validado contra o caso WDO 5.231,50 (01-02/07) que expôs o bug**: rastreei
a timeline do cluster mais próximo (zona 5.228,0-5.232,5) e o resultado bate
quase candle a candle com a narrativa do Jesué:

| Timestamp real | Status calculado | Evento do Jesué |
|---|---|---|
| 02/07 09:00 | `rompeu_hoje` (alta) | abertura acima da zona |
| 02/07 09:30 | `nenhum` (invalidado) | — |
| 02/07 09:35 | `rompeu_hoje` (baixa) | susto do payroll |
| 02/07 10:00 | `pullback_confirmado_hoje` | mercado se acalma |
| 02/07 10:25 | `nenhum` (revertido) | **barra 18 — rompimento falso** |
| 02/07 10:35 | `rompeu_hoje` (baixa) | **barra 20 — "volta com a mesma força"** |
| 02/07 10:55 | `pullback_confirmado_hoje` | próximo da barra 29 (teste) |
| 02/07 11:35 | `nenhum` (revertido) | **barra 31/32 — rompimento real** |
| 02/07 11:40 | `rompeu_hoje` (alta) | continuação |
| 02/07 11:55 | `pullback_confirmado_hoje` | fase da entrada vencedora (barras 43-45) |

Pequeno desvio (~1-2 candles) explicado pela zona calculada (5.228-5.232,5)
não coincidir exatamente com o número redondo que o Jesué usa (5.231,5) —
esperado, não é um problema.

`run_backtest.py --features` reexecutado para WIN/WDO (WDO ficou mais
lento, ~91s vs ~35s antes — mais transições de estado por cluster/dia
agora que o sinal pode ciclar várias vezes; não bloqueante, mas vale
observar se isso escalar mal com mais histórico).

### Verificação — os 3 casos restantes do diário, com a lógica já corrigida
**Módulos:** nenhum código mudou; validação empírica

Rodei o sinal intradiário já corrigido contra os 3 casos limpos do diário
que ainda faltavam conferir. Todos coerentes com a descrição original, mas
nenhum tinha números de barra exatos o bastante pra validação candle a
candle (diferente do caso WDO 5.231,50 acima):

- **WDO 5.180-5.185 (retângulo, 25-26/06)**: sinal cicla ativamente
  (`rompeu_hoje`/`pullback_confirmado_hoje` alternando) bem na abertura de
  26/06 — bate direcionalmente com "rompimento de retângulo na abertura +
  segunda entrada no pullback", mas o resumo desse caso é só texto, sem
  candle numerado.
- **WIN 171.540 (03/06)**: cascata limpa de suportes sendo rompidos e
  reconfirmados conforme o preço cai ao longo do pregão
  (171.802→171.638→171.484→171.330→171.203) — bate bem com "suporte
  rompido no fundo → pullback → continuação".
- **WDO ~5.026 (18/05)**: `rompeu_hoje` às 09:40, `pullback_confirmado_hoje`
  sustentado a partir de ~10:10 — bate bem com "mudança de polaridade".

**Achado que se repete em TODOS os casos reais conferidos até agora**: o
clustering nunca converge numa zona única — sempre aparece como uma grade
densa de clusters próximos (WIN: 173.464/173.619/173.775...; WDO:
5.225,3/5.230,1/5.235,7 e 5.028,4/5.031,6/5.036,6/5.041,5...), nunca uma
linha limpa batendo com o número redondo que o trader desenha. Como já
apareceu em praticamente todo caso, esse é agora o candidato mais forte
pro próximo item de calibração (ver "Pendências conhecidas").

### Cross-check visual — WIN 173.570 (17/06) contra `image76.png`
**Módulos:** nenhum código mudou; validação empírica

Última verificação pendente da rodada de hoje. A imagem mostra duas linhas
de S/R desenhadas à mão pelo Jesué: **173.570** (tocada 2x na tarde de
16/06, ~13:35-14:35) e **173.180** (tocada 1x na noite de 16/06). O preço
cai até uma mínima de sessão ~172.500 no fim de 16/06, e na manhã de 17/06
abre em ~172,8k e sobe ao longo do pregão, retocando 173.180 no candle de
abertura (pico às 09:10) e finalmente rompendo 173.570 de forma decisiva
por volta de 09:50-10:00 (exatamente onde o cursor de tempo do gráfico
está), continuando até a faixa de 173.900+ nos últimos candles mostrados.

Isso bate quase exatamente com a sequência que o sistema calculou (mínima
de abertura, reconquista em cascata de 172.674→172.809→172.962→173.149→
173.295→173.464 subindo, rompimento decisivo por volta de 09:50-10:00,
continuação até 173.975/174.545) — **confirma que a leitura mecânica
estava certa**, não era bug, foi mesmo uma reconquista de múltiplos níveis
durante o rali.

Mas a mesma imagem também reconfirma pela 4ª vez o problema da "grade
densa" de clustering: os clusters do sistema (173.464/173.619/173.775)
nunca caem exatamente nas linhas que o Jesué desenhou (173.570/173.180) —
ficam 50-150 pontos de distância. Ver "Pendências conhecidas" — esse
achado repetido virou a prioridade máxima de calibração.

### Análise — caso real WDO 5.231,50 (01-02/07/2026), bipolaridade confirmada
**Módulos:** nenhum código mudou; validação empírica

Jesué trouxe um estudo próprio (print anotado "BIPOLARIDADE") documentando
o exato caso que eu vinha pedindo desde a validação do WDO 5.056: uma zona
formada no fundo do candle 58 do pregão de 01/07 (13:45, WDO 5m), retestada
no dia seguinte (02/07) com uma sequência completa — susto de payroll
(candles 7-11, 09:30-09:50, derruba o preço até ~5.196 e volta), mercado
acalma (candle 13, 10:00, máxima exata em 5.231), **rompimento falso**
(candle 18, 10:25, fecha em 5.235) rejeitado por um martelo invertido
vendedor (candle 19) e reversão de volta abaixo da zona com a mesma força
(candle 20, fecha 5.224,5), novo teste exato da zona (candle 29, 11:20,
máxima 5.231,5), **rompimento real** (candle 31, 11:30), nova bipolaridade
(candle 36), tríplice teste sem romper (candles 43-45) com entrada
comprada vencedora no toque exato do candle 44 (5.231,5).

Conferi cada número de candle citado contra o parquet real — bateu quase
perfeito (erro de no máximo 1 candle em alguns pontos). A leitura manual
do Jesué é extremamente precisa; tratar narrativas futuras com números de
candle dele como referência de alta confiança.

**Rodando nosso motor contra esse caso, dois achados:**
1. O clustering ainda não converge numa zona única em 5.231,50 — mostra 3
   clusters bem próximos (5.225,3 / 5.230,1 / 5.235,7, ~5pts de distância
   entre si), o mesmo padrão de "grade densa" já visto no WIN. Não
   investigado mais a fundo agora, só reconfirmado como questão em aberto.
2. **Achado novo: o sinal intradiário (`_rompimento_hoje`, implementado
   hoje mesmo) só detecta 1 ciclo de rompimento+pullback por zona por
   dia.** O susto do payroll disparou o ciclo primeiro (rompeu_hoje →
   pullback_confirmado_hoje por volta de 10:00-10:10), e o sinal ficou
   "travado" nesse status pelo resto do pregão — nunca detectou a
   sequência real que o Jesué documentou (rompimento falso candle 18,
   rompimento real candle 31). Jesué pediu pra registrar e adiar o fix
   (ver "Pendências conhecidas" acima).

**Ideia nova registrada** (não iniciada): incorporar calendário econômico
(investing.com ou similar) pra marcar horários de notícia de alto impacto
— foi exatamente o payroll que causou o achado #2 acima. Ver
"Pendências conhecidas" e `MAPA_ESTRUTURA.md`.

### Incidente — `WDO_candles.parquet` corrompido por teste de smoke, recuperado
**Módulos:** nenhum código mudou; incidente operacional

Depois de implementar o sinal intradiário (ver entrada abaixo), rodei um
teste de smoke fazendo `import dashboard` + `carregar_bases()` +
`construir_price_action()` pra validar que o dashboard renderizava sem
erro. Não sabia (até então) que `import dashboard` sozinho já dispara uma
thread de atualização incremental via MT5 em background (ver aviso no
topo deste arquivo) — ela colidiu com a chamada que eu fiz manualmente na
mesma hora, e a escrita concorrente no `WDO_candles.parquet` corrompeu o
arquivo (`ArrowInvalid: Parquet magic bytes not found in footer`). O
`WIN_candles.parquet` não foi afetado.

**Recuperação:** confirmei que não havia processo travado (arquivo com
tamanho estável, sem lock). Reconstruí o WDO do zero via
`merge_fontes.setup_inicial('WDO', buscar_tick_historico=True)` (CSV
completo + MT5 complementar + recálculo de delta a partir de 244k ticks) +
`calcular_todos_features` + `persistencia.salvar_candles` — escopado só ao
WDO, sem tocar no WIN (que estava íntegro). Concluído em ~37s, base
reconstruída com 56.916 candles (2024-07-01 a 2026-07-02 11:00), 142
features incluindo o sinal intradiário novo. Integridade confirmada lendo
os dois parquets de volta com sucesso.

Nenhum dado real foi perdido — o parquet nunca é a única cópia (CSV +
histórico MT5 são a fonte de verdade), mas fica registrado como lição: ver
aviso "Cuidado operacional" no topo deste arquivo.

### Novo — sinal de rompimento intradiário no motor de S/R
**Módulos:** `features.py`, `config_backtest.py`, `dashboard.py`

Depois de corrigir o gate de agressão (ver entrada abaixo) e ainda assim
ver o caso WIN 173.570 (17/06) não disparar o status estrutural
(`aguardando_throwback`/`rompida`), investiguei a fundo e achei que **não
era mais um bug de calibração** — era duas perguntas diferentes sendo
tratadas como uma só. O FSM estrutural (`_status`, ancorado em `posmax` =
último toque de TODA a base) responde "essa zona já foi abandonada pra
sempre?" — pergunta de dias/semanas. O que o Jesué precisa ao vivo é outra:
"rompeu com força HOJE, dentro do pregão de hoje?" — pergunta de minutos/
horas. Confirmei isso reconferindo os 4 casos limpos do diário: todos os 4
mostravam o mesmo atraso de dias/semanas entre o rompimento real e o
reconhecimento do sistema (WIN 173.570: 14 dias; WDO 5.180: 3-4 dias; WIN
171.540: 20 dias; WDO 5.026: 8-10 dias) — sistemático, não exceção. E ao
rastrear o WIN 173.570 candle a candle, vi que o preço realmente fechou de
volta abaixo da zona inteira horas depois, no mesmo pregão — ou seja, o
FSM estrutural não estava "errado", só respondendo a pergunta errada pro
uso ao vivo.

**Decisão (com o Jesué):** em vez de reformar o FSM estrutural (que
funciona bem pra sua pergunta), criar um **segundo sinal, escopado à
sessão do dia**, convivendo com o primeiro.

**Implementado:** novas colunas `sr_{lado}_{r}_rompimento_hoje` ∈
{`nenhum`, `rompeu_hoje`, `pullback_confirmado_hoje`}, calculadas em
`calcular_zonas_sr` — um passe único por cluster sobre todos os candles,
resetando a cada troca de dia de pregão (`datetime.date`), marcando
`rompeu_hoje` quando fecha além da zona com corpo mínimo (`_corpo_ok`) no
próprio dia, e `pullback_confirmado_hoje` quando, no mesmo dia, o preço
retesta a zona com rejeição acima de `LIMIAR_REJEICAO_RETESTE`. Entra no
score de probabilidade (`calcular_prob_niveis_sr`) via dois pesos novos
(`PESO_ROMPIMENTO_INTRADAY=12`, `PESO_ROMPIMENTO_INTRADAY_PULLBACK=18`,
ambos ainda não calibrados). No dashboard, dois badges novos nos cards de
S/R: "ROMPEU HOJE" (amarelo) e "PULLBACK CONFIRMADO HOJE" (verde).

**Bug encontrado e corrigido durante a implementação:** o reset de dia só
gravava um evento `'nenhum'` na timeline do cluster quando o dia que
estava terminando tinha alguma flag ativa — um dia "limpo" (sem
rompimento) não gerava evento nenhum, então a busca por `searchsorted`
podia herdar um status `pullback_confirmado_hoje` de semanas atrás.
Corrigido: o reset agora é incondicional a cada troca de dia.

`run_backtest.py --features` reexecutado para WIN/WDO. Verificado
mecanicamente contra o caso WIN 173.570 (17/06): WIN abriu com gap forte
pra baixo (~172,8k), reclamando vários suportes historicamente próximos de
uma vez (`rompeu_hoje` simultâneo em vários níveis às 09:00), cada um
virando `pullback_confirmado_hoje` conforme o preço subiu recuperando
terreno até 10:20 — narrativa coerente, mas **ainda não comparada
visualmente** com a anotação do Jesué no gráfico (`image76.png`) — ver
"Pendências conhecidas" acima.

### Correção — gate de agressão bloqueava rompimentos reais no motor de S/R
**Módulos:** `features.py`, `config_backtest.py`

Validando o motor de S/R (Fase 1, ver seção 2026-07-01) contra um caso real
do diário de trade (WIN, resistência 173.570, 17/06/2026 — rompimento com
corpo grande + pullback confirmado), descobri que `calcular_zonas_sr`
exigia `_agressao_ok` (delta/volume > `LIMIAR_AGRESSAO_ROMPIMENTO=0.15`)
como gate **obrigatório** (E) junto com `_corpo_ok`, ao lado do rompimento
— isso contradizia o próprio plano original, que definia agressão como
critério **opcional** (reforço, não bloqueio). No caso real, o candle de
rompimento tinha corpo grande (`corpo_atr` até 1.19) mas delta fraco
(~0.03–0.11 num único candle de 5 min, medida ruidosa nesse timeframe) —
o gate descartava um rompimento legítimo.

**Fix:** removido `_agressao_ok` do gate de rompimento em
`calcular_zonas_sr` — agora só `_corpo_ok` (corpo mínimo em múltiplos de
ATR) decide se um fechamento além da zona conta como rompimento. Agressão
continua entrando como reforço no score de probabilidade
(`agressao_media_zona` × `PESO_FLUXO_DELTA` em `calcular_prob_niveis_sr`).
Removida a constante órfã `LIMIAR_AGRESSAO_ROMPIMENTO` de
`config_backtest.py`. `run_backtest.py --features` reexecutado para WIN e
WDO após o fix.

**Achado arquitetural relacionado (não corrigido, decisão consciente de
adiar):** mesmo após o fix acima, o mesmo caso real (WIN 173.570) ainda não
disparava o status `aguardando_throwback`/`rompida` na data certa. Causa:
a busca de rompimento em `calcular_zonas_sr` ancora em `posmax` (o ÚLTIMO
toque do cluster em TODA a base histórica) — um valor que só é conhecido
olhando o futuro inteiro do dataset. Nesse caso, a zona (~172.370–173.845)
continuou sendo tocada/respeitada até 2026-07-01, então o sistema só
reconhece o rompimento nessa data, não em 17/06 como um trader ao vivo
percebeu na hora. É uma limitação estrutural do desenho atual (catálogo de
zonas calculado uma vez sobre o histórico inteiro, não incremental) — não
um parâmetro de calibração. Registrado para revisão futura antes de
declarar a Fase 1 "pronta". Detalhes completos na memória do projeto
(`project_sr_engine_fase1`).

### Análise — extração e mapeamento das 122 imagens do `diario.xlsm`
**Ferramentas:** agentes em background, sem mudança de código

O `diario.xlsm` (109 operações reais, 14/04 a 01/07/2026) embute um print
por linha usando o recurso moderno do Excel "imagem na célula" (rich
value), não desenho clássico. Cadeia de mapeamento reversa:
`xl/richData/richValueRel.xml` (lista ordenada de rIds) →
`xl/richData/_rels/richValueRel.xml.rels` (rId → `xl/media/imageN.png`) —
mapeamento direto confirmado. O atributo `vm=` nas células de
`xl/worksheets/sheet2.xml` (aba "Diario") aponta pro índice da imagem;
coluna M guarda o nível de preço da zona discutida, coluna P a narrativa
completa.

Todas as 122 imagens foram inspecionadas visualmente (1 a 1, sem pular
nenhuma). 120 relevantes (gráficos anotados de candlestick M5 WIN/WDO com
zonas de S/R, MME21, Fibonacci, canais/triângulos); 2 irrelevantes
(`image10.png` = tabela de resumo da corretora, `image122.jpeg` = sticker
decorativo). 7 casos de rompimento+reteste confirmado documentados
explicitamente pelo próprio Jesué nas anotações — só 4 deles são S/R
horizontal puro (dentro do escopo da Fase 1 atual); os outros envolvem
triângulos/trendlines/Fibonacci (fora de escopo, relevantes para uma
futura Fase 2 de confluência).

Essa técnica de extração fica registrada na memória do projeto para não
precisar ser redescoberta em sessões futuras.

---

## 2026-07-01

### Reconstrução do motor de S/R (Fase 1) — multi-nível, zonas, bipolaridade, score
**Módulos:** `features.py`, `config_backtest.py`, `dashboard.py`, `persistencia.py`

O bloco "Price Action" do dashboard só mostrava 1 resistência e 1 suporte
(o mais próximo de cada lado), sem checagem de violação — podia apontar
como "suporte" um nível já rompido há dezenas de candles. Pedido: 3
resistências + 3 suportes mais próximos, critério objetivo de "região
forte" (mais antiga + nunca violada por fechamento (não pavio) + 3+
toques), e uma % numérica de probabilidade de bounce vs. rompimento
combinando os sinais quantitativos já existentes (fluxo/delta, tendência,
Big Players Footprints).

Jesué trouxe depois `spec_suporte_resistencia_forte.md`, doutrina de price
action puro mais rica, que expandiu o escopo: toques não são "quanto mais
melhor" (pico de força ~3 toques, depois decai — consumo de liquidez);
violação distingue wick-sweep de rompimento real; bipolaridade
(pullback/throwback — nível rompido e retestado vira o oposto).

**Decisão de escopo:** faseado. Fase 1 (implementada) = motor operacional
central. Fase 2 (confluência: MME21/MME9/MMA200/Fibonacci/números
redondos) e Fase 3 (multi-timeframe) ficaram como roadmap, não iniciadas.

**Decisão de estrutura de dados:** híbrida — colunas escalares por rank no
DataFrame principal (`sr_{lado}_{rank}_*`, parquet-friendly, consumidas
pelo dashboard e `ai_analyst.py`) + catálogo de zonas em memória (não
persistido, reconstruído a cada `calcular_todos_features`, guarda o
bookkeeping mais rico da máquina de estados de bipolaridade).

**Implementado:**
- `config_backtest.py`: novo bloco de parâmetros (clustering, decaimento de
  toques, janelas de rompimento/reteste/wick-sweep, pesos do score).
- `features.py`: `_clusterizar_pivos_sr` (clustering compartilhado),
  `calcular_sr` (reescrito — zona + preço de referência ponderado +
  ranking), `calcular_zonas_sr` (novo — rejeição/decaimento/impulso/
  agressão por toque, máquina de estados de bipolaridade, zonas espelho,
  re-ranking), `calcular_prob_niveis_sr` (novo — score 0-100%).
- `dashboard.py`: `extrair_metricas` monta listas `niveis_sr_acima/abaixo`;
  `construir_price_action` redesenhado com 3 cards por lado, badges (REGIÃO
  FORTE, VIOLADO, AGUARDANDO PULLBACK/THROWBACK, ZONA ESPELHO).
- `persistencia.py`: fix — `df.attrs` (usado como "correio" entre
  `calcular_sr` e `calcular_zonas_sr`) quebrava `to_parquet` (tenta
  serializar attrs em JSON, falha com arrays numpy). Fix: limpa attrs antes
  de salvar.

**Dois bugs de lookahead encontrados e corrigidos** validando contra um
caso real do Jesué (WDO ~5.056, resistência que segurou o pregão inteiro
de 02/06/2026, rompida em 03/06):
1. Gate de validade usava `posmax` (último toque de TODA a base) — um
   nível retestado meses depois parecia "ainda não válido" logo após seus
   primeiros toques. Fix: novo `validade_idx` = 2º toque cronológico (ou
   1º, se só houver um).
2. Busca de violação/rompimento ancorada no PRIMEIRO toque do cluster —
   uma oscilação normal no meio da vida do nível (reclamada por toques
   posteriores) era marcada como "o" rompimento. Fix: ancorar no ÚLTIMO
   toque conhecido (`posmax`) em vez do primeiro.

### Fix — loop de erros no dashboard (`UnboundLocalError`)
**Módulo:** `dashboard.py`

Após mudanças no módulo "Big Players Footprints" (Tape/Book), o callback
principal falhava a cada segundo (`_safe_int`/`_safe_bool` usadas antes da
própria definição dentro de `extrair_metricas` — hoisting de função
aninhada não existe em Python), deixando a página presa em "Carregando".
Fix: mover as definições das duas funções para logo após `m = {}`, antes
do primeiro uso.

---

## 2026-06-30 (e anteriores)

Trabalho de infraestrutura de dados anterior a este changelog — reconstruído
por inspeção de código/comentários, não por observação direta:
- `csv_loader.py`: parsing dos CSVs do ProfitChart, corrigindo dtype
  (`string` vs `object` no pandas moderno) e escala do WIN (CSV vem em
  milhares de pontos com 3 casas decimais). Validado contra dados reais do
  MT5.
- `mt5_loader.py`: carga complementar via MetaTrader5 — candles do período
  mais recente que o CSV não cobre (sempre o contrato vigente) e ticks com
  flag de agressor via `copy_ticks_from()` com retry (`copy_ticks_range()`
  falhou de forma consistente em teste real).
- `merge_fontes.py`: fusão CSV+MT5 numa série rastreável única, com dois
  modos — `setup_inicial` (pesado, uma vez, 2 anos de tick) e
  `atualizar_incremental` (leve, diário, só o que é novo).
- `features.py` v2: reescrita de gargalos O(n²) — `calcular_sr` (clustering
  do zero a cada candle → clusters calculados uma vez + lookup vetorizado)
  e `calcular_tendencia` (filtro de DataFrame a cada candle → busca binária
  via `searchsorted`).

Vários scripts de diagnóstico/investigação pontuais na raiz do projeto
(`investiga_*.py`, `diagnostico_*.py`, `teste_*.py`, `mapeamento_*.py`) e
em `old/` documentam essa fase de depuração de dados (timezone, paginação
MT5, limites de `copy_ticks_from`, deslocamento de 3h) — não listados
individualmente aqui; ver `MAPA_ESTRUTURA.md` para o inventário completo.
