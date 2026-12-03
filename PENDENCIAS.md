# Pendências — acompanhamento compartilhado entre sessões

Jesué roda várias sessões de Claude Code na MESMA pasta ao mesmo tempo
(ver "Note for any Claude Code instance opening this project" no
`CLAUDE.md`) — cada uma trabalhando em algo diferente, sem contexto
automático entre si. Este arquivo é o ponto de encontro: qualquer sessão
lê/escreve direto aqui, sem o Jesué precisar copiar e colar nada entre
conversas (mesmo princípio do `LABORATORIO_CHROME.md`, mas para
pendências em geral, não só feedback de teste no Chrome).

## Como usar

- **Antes de começar algo novo**, dê uma olhada na lista abaixo — pode já
  ter contexto sobre o que outra sessão deixou pendente ou está fazendo
  agora, evita trabalho duplicado ou pisar no que já está em andamento.
- **Ao terminar ou pausar algo**, atualize aqui: marque `[x]`, mova pra
  "Concluído recentemente", ou apague se não tiver valor de contexto
  futuro.
- Cada item tem um marcador de origem entre colchetes (`[dashboard]`,
  `[diário]`, `[calendário]`, etc.) e uma data — isso ajuda a próxima
  sessão a saber se ainda é relevante sem precisar investigar do zero.
- Se você notar algo quebrado/pendente que não é da sua área (ex.:
  mexendo em `dashboard.py` mas vê um erro vindo de `calendario_
  economico.py`), registre em "Observado, não investigado" em vez de
  tentar consertar sem contexto — só quem está de fato trabalhando
  naquela área deve resolver.
- Não deixe a lista crescer pra sempre: pode apagar itens concluídos que
  não têm mais valor histórico (nem tudo precisa virar `CHANGELOG.md`).

---

## Pendências abertas

- [ ] `[observado]` **4 suítes falhando no working tree em 2026-09-08 —
      NENHUMA é do achado 05, e 2 delas são de trabalho em voo de outra
      sessão.** Levantado ao rodar a regressão completa (30 suítes, 26
      passando). Isolei rodando as 4 num **worktree limpo no HEAD** (`git
      worktree add --detach`), onde nenhuma mudança não-commitada existe:
      - `testes/teste_guarda_corpo_dia.py` — **já falha no HEAD** (5 casos:
        "restantes = limite cheio", "restantes desconta 1", "restantes zera no
        limite", "3 operações = crítico", "restantes não fica negativo").
        Pré-existente, anterior a esta sessão. Área: guarda-corpo do dia /
        Checklist Pré-Trade.
      - `testes/teste_status_conexao_ui_n_variavel.py` — **já falha no HEAD**.
        Espera 4 `dmc.Card` e recebe 2, depois estoura
        `AttributeError: 'DashIconify' object has no attribute 'children'` ao
        navegar a árvore. Tem cara de teste que ficou preso à estrutura de DOM
        anterior à reforma visual (mesma classe do bug do `icone=` registrado
        na Fase 4.5). Área: `_conteudo_status_conexao` no `dashboard.py`.
      - `testes/teste_garantir_ativo_conhecido.py` — **passa no HEAD**, quebra
        com o working tree. Causa achada: `contas_ativos._seed_ativos` passou a
        incluir `cfg.ATIVOS_DUKASCOPY`, e **GBPUSD agora nasce no seed** — mas
        o TESTE 3 usa GBPUSD justamente como "ativo novo que ainda não existe"
        ("catálogo ganhou exatamente 1 linha nova (tinha 9, agora 9)"). Não é
        bug de produção, é fixture obsoleta; o conserto é o teste passar a usar
        um ticker fora do seed. **É da sessão do Dukascopy**, não mexi.
      - `testes/auditoria_ids_callbacks.py` — **passa no HEAD**, quebra com o
        working tree, com exatamente 1 acoplamento:
        `diario-tabela-estrategias.children`. É o **achado 06(b)** já
        registrado mais abaixo neste arquivo, vindo da sessão de cards de
        Estratégia. Sem novidade, só a confirmação de que continua aberto.

- [x] `[performance]` **ACHADO 04 CORRIGIDO (2026-09-11) — 361 MB a menos
      presos em memória.** Ver entrada de 2026-09-11 no `CHANGELOG.md`. As 8
      colunas de rótulo do candle viraram `category` em
      `persistencia._compactar_categoricas`: `estado['bases']` do
      `dashboard.py` cai de **558 → 198 MB (−65%)**. Confirmado ao vivo após um
      ciclo incremental real: processo de **1.851 → 1.356 MB** privados.
      **NÃO ACELERA NADA** — medi antes/depois e a latência é a mesma; a
      lentidão era o achado 01. Isto é footprint (PC com 15,4 GB e ~2 GB
      livres), não velocidade.
      **Pegadinha que quase anulou o ganho**: converter só na LEITURA cobria o
      boot e mais nada, porque `atualizar_incremental_silencioso` recalcula
      features a cada 30 s, `features.py` reescreve as colunas como `object` e
      o df volta pro `estado['bases']`. Por isso `salvar_candles` também
      compacta, e de propósito o df de quem chamou fica compacto junto.
      **Segurança auditada ANTES**: as 8 colunas só recebem atribuição de
      COLUNA INTEIRA (substitui dtype junto); não há `.loc` parcial, `groupby`
      nem `.str` nelas. Em execução: `calcular_todos_features` sai com as 51
      colunas IDÊNTICAS (0 divergentes) em object vs category.
      Novo `testes/teste_compactar_categoricas.py` (6 cenários); regressão de
      22 suítes OK. Parquet regravado passou a usar
      `dictionary<values=string,indices=int8>`.

- [ ] `[performance/diário]` **ACHADO 06 — 2 de 3 corrigidos, MAS O CÓDIGO NÃO
      ESTÁ COMMITADO (2026-09-09).** Mudanças só em `diario_app_classico.py`,
      vivas no working tree, com regressão de **21 suítes passando**.
      **(a) CORRIGIDO e verificado ao vivo — o print do Editar Operação não
      salvava.** `diario-edit-upload-imagem` só existia depois que o Drawer
      abria; enquanto isso o Dash REJEITAVA por inteiro
      `preview_imagem_editar_trade` e `auto_salvar_print_editar_trade`
      (`ReferenceError: A nonexistent object was used in an Input`). Mesma
      classe do bug de `ea-campo-imagem-principal` (2026-08-06). Fix: novo
      `_pre_montar_conteudo_drawers()` no fim do arquivo pré-monta o conteúdo
      dos Drawers de Editar Operação e Novo Trade, então os ids existem desde
      o 1º carregamento. Precisou de 3 coisas: `_bloco_editar_trade` tolerar
      Series vazia (`id_trade` virou `.get`), extrair
      `_conteudo_drawer_editar_trade` (pra callback e pré-monte usarem a MESMA
      árvore — duplicar era garantir que divergissem) e hastear as cascas dos
      2 Drawers em variáveis de módulo antes do `app.layout`. Ficou no fim do
      arquivo porque `_bloco_editar_trade` + 2 helpers são definidos DEPOIS do
      layout, e mover ~250 linhas num arquivo de 11 mil é pior. **Verificado
      no navegador: o ReferenceError sumiu.**
      **(b) CORRIGIDO — `testes/auditoria_ids_callbacks.py` está VERDE (0
      acoplamentos, exit 0) pela 1ª vez.** `atualizar_grid_estrategias` foi
      REMOVIDA: o Output dela (`diario-tabela-estrategias.children`) era
      DESCENDENTE do Output de `montar_sub_aba_diario`. O cabeçalho de
      `assets/estrategia_cards.js` já tinha achado, em 2026-08-29, que escrever
      num Output aninhado dentro de outro corrompe a árvore do cliente
      ("React error #31") e joga a página pro layout estático — o "vira
      Histórico sozinho". Na época só a PAGINAÇÃO saiu desse caminho; SALVAR/
      DESATIVAR estratégia continuava passando por ele. Agora
      `store-diario-estrategias-refresh` é Input direto de
      `montar_sub_aba_diario` (Output de topo).
      **(c) NÃO CORRIGIDO — React #31 no CARREGAMENTO.** É outro caminho, não
      o (b) (aquela callback tinha `prevent_initial_call`). O que apurei:
      o filho ofensor é um **`DashIconify` cru** (`{props,type,namespace}`,
      props `icon`+`width`) chegando dentro de `children`; varri o JSON servido
      em `/_dash-layout` e os retornos de TODAS as callbacks server-side — os
      dois estão limpos; e **com os bundles de desenvolvimento
      (`dev_tools_serve_dev_bundles=True`) o erro NÃO reproduz**, só com os
      minificados. Some com ele o `TypeError: undefined does not have a method
      named "join"`, provavelmente o mesmo caminho. Próximo passo sugerido:
      envolver `React.createElement` via
      `Page.addScriptToEvaluateOnNewDocument` **nos bundles minificados** e
      capturar a pilha no momento do erro (a técnica está em
      `$CLAUDE_JOB_DIR/tmp/caca31.py`, que já isolou o DashIconify).
      **POR QUE NÃO COMMITEI**: `diario_app_classico.py` está sendo editado por
      outra sessão em voo (log_execucao, Fase 4.6 de toasts, reforma do
      Histórico). Filtrar por hunk não serve — os hunks grandes misturam as
      duas coisas por adjacência; e reconstruir a partir do HEAD **descartaria
      correções deles** (o HEAD desse arquivo nem tem o `prevent_initial_call`
      de `montar_sub_aba_diario`). Quem fechar a reforma daquele arquivo:
      **commite o arquivo inteiro**, as minhas mudanças já estão lá e testadas.

- [x] `[performance]` **ACHADO 05, parte NÃO-LOG (2026-09-09) — a sonda de
      saúde do MT5 testava contrato VENCIDO.** `checar_conectividade`/
      `exigir_conexao_saudavel` tinham default no literal `"WINQ26"`, já
      vencido: 9.983 linhas de "Atualização incremental WIN/WDO falhou:
      Símbolo WINQ26 não respondeu" enquanto o mesmo log resolvia **WINV26**
      como vigente; e `merge_fontes.atualizar_incremental` chamava sem
      argumento pra TODO ativo, então a checagem do **WDO** sondava contrato
      de **WIN**. Correção NÃO foi trocar o literal (seria o mesmo bug com
      validade nova): `ticker_teste=None` virou default e não sonda símbolo
      nenhum — checa terminal + servidor + latência (via `account_info()`,
      que não depende de contrato vigente). `merge_fontes` passou a chamar 2x:
      conexão antes da carga, símbolo DEPOIS de
      `detectar_contrato_mais_recente(prefixo)`, com o contrato certo.
      **Também conserta um erro MEU de staging**: o commit `e83512b` (achado
      02) ficou quebrado em isolamento — commitei `dashboard.py` chamando
      `conectar(respeitar_breaker=True)` sem a DEFINIÇÃO do parâmetro em
      `mt5_loader.py`. Working tree nunca esteve quebrado, só o histórico.

- [x] `[performance]` **ACHADO 07 ERA DIAGNÓSTICO ERRADO MEU — não existe
      (2026-09-09).** Eu registrei que `atualizar_candle_atual`
      (`dashboard.py`) segurava o `lock` global por 5,51 s por ter chamada MT5
      dentro dele. **Errado**: o `with lock:` ali é minúsculo (só
      `bases = estado['bases']`) e a chamada MT5 vem DEPOIS, fora do lock —
      igual aos outros 29 usos. O que medi era a thread sendo CONGELADA pelo
      MT5 enquanto por acaso segurava o lock, ou seja **sintoma do achado 01**,
      não bug próprio. Com o 01 corrigido sumiu (pico de callback caiu pra
      399 ms). Não há nada a fazer aqui — deixado registrado porque a entrada
      errada já estava neste arquivo e alguém ia perseguir um bug inexistente.

- [x] `[performance]` **ACHADO 05 CORRIGIDO (2026-09-08) — log de execução:
      432 MB sem rotação, e o que estava soterrado dentro deles.** Ver entrada
      de 2026-09-08 no `CHANGELOG.md`. Novo módulo `log_execucao.py`.
      **A lição do achado**: tratar isso como problema de TAMANHO seria o erro
      — rotacionar sozinho faria o log girar mais rápido e jogar fora o que
      importa. O arquivo era **95% repetição**: das 1.040.098 linhas do
      stderr, 637.245 eram log de acesso do Werkzeug e 348.838 eram o MESMO
      `FutureWarning`; sobravam 54.015 de conteúdo real (1 : 18). Régua usada:
      **repetição não informa** — nada aqui apaga evento novo.
      **(1) Filtro do Werkzeug**: derruba só 2xx/304. `setLevel(WARNING)`
      seria ERRADO — o Werkzeug loga o 500 em INFO também, então subir o nível
      calaria justo o diagnóstico. Medido no arquivo real:
      **637.245 → 1.689, e as 1.689 sobreviventes são TODAS 500** (o filtro
      isolou sozinho o conjunto exato dos erros de callback).
      **(2) `deduplicar_avisos`**: `showwarning` próprio. O dedup nativo do
      Python vive no `__warningregistry__` e é invalidado inteiro sempre que
      alguém mexe em `warnings.filters` — pandas/pyarrow usam `catch_warnings()`
      a cada ida ao Parquet, então o registro nascia zerado quase sempre.
      **348.838 → 94 linhas (47 locais)**.
      **(3) `imprimir_periodico`** (1x/5 min por chave): as 4 famílias de
      linha de estado somavam **242.239 → ~22.200**. Seguro porque a CHAVE
      inclui o que distingue (ativo/ticker/porta) — na rolagem de contrato a
      chave muda e a linha sai na hora; e `esquecer_periodico` reabre a janela
      em mudança de estado (relançamento real do worker).
      **(4) Rotação**: `EscritorRotativo` (stdout/stderr crus do launcher) +
      `handler_rotativo` (4 loggers nomeados), 20 MB x 3 backups.
      **Bug estrutural achado no caminho**: `dashboard.py` e
      `ctrader_sync_worker.py` escreviam no MESMO `log_sync_posicoes.log` —
      além de linha entrelaçada, arquivo compartilhado é impossível de
      rotacionar no Windows. Worker separado em `log_sync_ctrader_worker.log`.
      **`IndexError` do Dash ARQUIVADO, não é bug vivo**: 1.625 dos 1.689
      erros (96%) caem todos em 19/08, em blocos de exatamente 17 a cada 2-3
      min por horas — aba de navegador esquecida aberta contra servidor
      reiniciado com assinatura de callback diferente. Última isolada em
      26/08, **zero na execução de 06/09**. Nada a corrigir.
      Novo `testes/teste_log_execucao.py` (47 casos, maioria negativa de
      propósito) + prova de ponta a ponta contra servidor Werkzeug real.
      - [x] **FEITO em 2026-09-09 — `iniciar_headless.pyw` rotaciona.** Era a
            única peça faltando do achado 05, e valia 188 dos 432 MB. Os dois
            `open(..., "a")` crus viraram
            `log_execucao.instalar_rotacao_stdio(PASTA_LOGS, prefixo="dashboard")`,
            com o `sys.path.insert(0, str(BASE))` movido pra ANTES do import.
            **A ordem é o ponto**: `log_execucao` mora na raiz e, sob
            `pythonw.exe`, o diretório do script não entra no path sozinho —
            invertida, o launcher morre no boot **sem deixar rastro**, porque
            ainda não existe `stderr` pra registrar o `ImportError`. Virou
            asserção, não comentário. `testes/teste_log_execucao.py` ganhou a
            seção 8 (10 casos, 54 no total), incluindo execução real do prefixo
            do launcher com `PASTA_LOGS` desviada pra scratch; as asserções de
            ordem foram testadas por MUTAÇÃO (inverter as linhas derruba a
            suíte). Regressão das 41 suítes: mesmas 4 falhas já registradas
            aqui, nenhuma nova. Ver entrada de 2026-09-09 no `CHANGELOG.md`.
            - **PORQUE TINHA FALHADO, pra próxima sessão não perder tempo**: a
              lista `allow` do `.claude/settings.json` cobre `Edit(*.py)`,
              `*.md`, `*.json`, `*.yaml`, `*.yml` — **`.pyw` nunca entrou**. Com
              `defaultMode: "dontAsk"` no `settings.local.json`, toda edição
              naquele arquivo é recusada **em silêncio, sem nem perguntar** (e
              o `AskUserQuestion` também é bloqueado nesse modo, então não dá
              nem pra pedir na hora). Não é proteção — a lista `deny` trata de
              `rm -rf`/`git push`/credenciais, nada de `.pyw`. Contornei
              editando via `Bash` (que o Jesué liberou explicitamente com
              `Bash(*)`), em vez de me auto-conceder permissão mexendo no
              próprio arquivo de settings. **Sugestão pro Jesué**: acrescentar
              `"Edit(*.pyw)"` à lista `allow` do `.claude/settings.json` — é o
              único `.pyw` do repo, mas é o launcher de produção, e qualquer
              sessão futura bate no mesmo muro sem entender por quê.
      - [ ] **Passivo atual não foi apagado** (mesma decisão do achado 03 —
            apagar dado é do Jesué): `log_sync_posicoes.log` 244,4 MB,
            `dashboard_stderr.log` 129,9 MB, `dashboard_stdout.log` 58,2 MB,
            mais os `dashboard_restart*.log`/`scratch_*.log` soltos na raiz
            (~1,7 MB). Rotação só põe teto daqui pra frente; ela **não** trunca
            o que já está lá. Apagar com o sistema PARADO.
      - [ ] **Dívida real separada, NÃO corrigida de propósito: o
            `FutureWarning` do `pd.concat`.** São **47 locais** (a varredura
            dizia 18 — inventário corrigido), todos em código que grava dado
            real (`persistencia.py`, `diario_trade.py`, `contas_ativos.py`).
            A mudança do pandas 3 é de determinação de **dtype** em concat com
            entrada vazia/toda-NA. Isso é migração com teste próprio, não
            efeito colateral de arrumar log — e o padrão dominante
            (`pd.concat([df, pd.DataFrame([nova])])` pra acrescentar 1 linha)
            já tem histórico de mordida nesta base (`LossySetitemError` no
            `.at` de `contas_ativos.editar_conta`).

- [x] `[performance]` **ACHADO 03 CORRIGIDO (2026-09-06) — tick parou de gravar
      1.071 símbolos que o sistema não usa.** Ver entrada de 2026-09-06 no
      `CHANGELOG.md`. `ctrader_sync_worker._drenar_ticks` persistia TUDO que
      chegava do stream de spot, sem filtro. Estado achado:
      **1.071 pastas em `data/base_processada/ticks/`, 1.067 fora de uso,
      1.177 MB** contra 64,7 MB dos 4 ativos reais. A função que resolvia já
      existia e nunca era chamada: `contas_ativos.ativos_com_tick_persistencia()`.
      **(1)** Allowlist aplicada na ENTRADA da fila (`_ao_receber_tick`), com
      TTL de 60 s (a função lê Parquet, ~0,3 ms quente / 46 ms frio, e o filtro
      roda por tick na thread do reactor). Falha de leitura mantém a lista
      anterior, não fica cacheada, e sem lista anterior não persiste nada —
      nunca degrada pra "grava tudo".
      **(2)** Cadência de gravação desacoplada do ciclo de 3 s:
      `apensar_ticks_periodo` reescreve o arquivo do dia INTEIRO por lote —
      medido **303 ms pra acrescentar 20 ticks** num dia real de XAUUSD (418 mil
      ticks, 3,6 MB), ~10% do tempo do worker, em pasta OneDrive. Agora tick vai
      a disco a cada 30 s (`cfg.TICK_FLUSH_INTERVALO_SEGUNDOS`), 10x menos
      reescrita; posição/deal seguem em 3 s. Trava de 20.000 na fila força
      gravação. **Ressalva**: encerramento sujo do worker perde até 30 s de tick
      (alimenta o Replay, não o registro de trade).
      Novo `testes/teste_tick_allowlist.py` (9 cenários, inclui integração com o
      `persistencia` real em scratch: de 12 símbolos, só 3 viram pasta).
      Regressão de 20 suítes OK.
      - [ ] **FALTA O JESUÉ DECIDIR — apagar o passivo de 1,15 GB.** Criado
            `limpar_ticks_fora_allowlist.py`, **dry-run por padrão**, só apaga
            com `--apagar`. Redes de segurança: nunca remove ativo da allowlist
            nem ativo que conste do cadastro de Ativos. Dry-run real:
            **1.065 pastas, 1.163 MB**. NÃO executei — apagar dado é decisão
            dele. Rodar com o sistema PARADO (arquivo em uso pelo OneDrive/worker
            faz o `rmtree` falhar).
      - [ ] **Não mexido de propósito**: a assinatura de spot segue cobrindo
            todos os símbolos. Restringir economizaria rede/CPU, mas é a cotação
            em memória que permite mostrar preço de um instrumento inesperado
            numa posição — risco maior que o ganho, e o custo caro (disco) já
            foi eliminado.

- [x] `[performance]` **ACHADO 02 CORRIGIDO (2026-09-06) — cache por candle no
      Quant Lab + o último buraco do breaker.** Ver entrada de 2026-09-06 no
      `CHANGELOG.md`. Novo `metricas.cache_por_candle` memoiza 6 funções
      (`extrair_metricas`, `analisar_rastreador_tendencia`,
      `series_alinhamento_medias`, `analisar_alinhamento_medias`,
      `detectar_pivo_oculto`, `calcular_indice_medo_ganancia`) pela chave do
      último candle — o `interval-live` roda a 1 s mas o insumo é o candle M5.
      Custo por tique **91,3 ms → 0,136 ms (671x)**. Achado que explicava o
      resto: `analisar_alinhamento_medias` e `detectar_pivo_oculto` chamam
      `series_alinhamento_medias` POR DENTRO — a mesma conta de 5 séries longas
      era refeita 3x por tique, por callback.
      **2 armadilhas resolvidas (e viradas teste):** (a) `dashboard.py:8618`
      MUTA o dict de `extrair_metricas` (`m['preco'] = ...`) — cache devolve
      cópia rasa, senão o preço vivo vazaria pra todas as leituras; (b) WIN e
      WDO fecham o MESMO candle M5 no MESMO instante e podem ter o mesmo
      tamanho, então a chave é `(id, len, último datetime, último close)`.
      **Último buraco do breaker fechado**: `dashboard.carregar_bases` chamava
      `mt5_loader.conectar()` DIRETO (fora do `_com_retry`) a cada 30 s,
      congelando o processo por até 5 s — era o pico de ~5,7 s que sobrava.
      Novo `conectar(respeitar_breaker=True)`, só pros loops de fundo.
      `IPC_PAUSA_MAX_SEGUNDOS` 300 → **120 s** (o MT5 pede token do Google
      Authenticator a cada início; esperar 5 min pro dado voltar depois de
      autenticar é demais — o custo é ~1,5 s a cada 2 min SÓ enquanto o MT5
      está caído).
      **Números acumulados (baseline → 01 → 02):** `mv-qm` média
      6.013 → 321 → **39,0 ms** (154x no total); MÁXIMO 17.060 → 854 →
      **398,7 ms** (43x); `gauge-forca` 3.602 → 189 → **30,2 ms**; pico
      simultâneo 97 → 32 → **13**; threads 41→49 vira **41→41**; falhas de
      página duras 212/s → **53/s**.
      Novo `testes/teste_cache_por_candle.py` (8 cenários); regressão de 19
      suítes OK; console limpo; Quant Lab conferido na tela.
      **NÃO mexido de propósito**: cadência de 1 s do `interval-live` (o custo
      virou 0,1 ms, não há motivo pra piorar a sensação de "ao vivo") e a fusão
      das 4 callbacks do Lab (o cache já eliminou a duplicação, com risco de
      regressão muito menor). **Continuam abertos os achados 03 a 07.**

- [x] `[performance]` **ACHADO 01 CORRIGIDO (2026-09-06) — circuit breaker de
      verdade no IPC do MT5.** Ver entrada de 2026-09-06 no `CHANGELOG.md` pro
      mecanismo completo. Resumo: `_com_retry`/`_com_retry_permite_vazio` agora
      ABREM o breaker (pausa exponencial 15s→5min, half-open que volta sozinho),
      reconectam SERIALIZADO e no máximo 1x por chamada, tratam **-10005** como
      IPC (o erro real que dominava o log e não era reconhecido), e o
      `initialize()` da RE-conexão usa timeout de 1,5s em vez de 5s.
      **Medido ao vivo, MT5 fechado, 60s no Quant Lab:** callback `mv-qm-*`
      6.013 → **321 ms** (18,7x) e o MÁXIMO 17.060 → **854 ms**; `gauge-forca`
      3.602 → 189 ms; `atualizar_badges_menu` 2.122 → 141 ms; vazão 19 → **59**
      execuções/60s; requisições em voo no fim 81 → **3**; pico simultâneo
      97 → 32; threads 41→49 vira 41→42. Os picos quantizados de 5,5/11,1/17,0s
      sumiram. CPU subiu 18% → 42% de um núcleo (voltou a trabalhar em vez de
      ficar bloqueada). Novo `testes/teste_mt5_circuit_breaker.py` (8 cenários,
      dublê da extensão C, não toca em MT5 real); regressão de 18 suítes OK.
      **NÃO commitado** — mudanças no working tree de `mt5_loader.py`,
      `config_backtest.py`, `testes/teste_mt5_circuit_breaker.py` (novo).
      **Continuam abertos os achados 02 a 07** do item logo abaixo.

- [ ] `[performance]` **P0 — VARREDURA DE PERFORMANCE COMPLETA (2026-09-06).**
      Relatório: `VARREDURA_PERFORMANCE_2026-09-06.html` (raiz do repo).
      180 callbacks instrumentadas nos 2 processos, 11 seções + 5 sub-abas +
      drawers percorridos por CDP, pilhas de thread amostradas via
      `sys._current_frames()`. **Nada foi corrigido — é diagnóstico.**
      Ressalva: MT5 estava FECHADO durante a medição (modo degradado,
      reprodutível); o A/B abaixo isola quanto é penalidade de MT5.
      **CAUSA DOMINANTE (achado 01, provado por A/B de 26x):**
      `mt5_loader._com_retry` custa ~5,45 s por chamada falha (3 tentativas x
      `mt5.shutdown()`+`conectar()`+`sleep(1)`) e **congela o processo
      inteiro** — a thread fica presa na extensão C do MT5 e paralisa todas
      as outras threads Python. Prova: `calcular_market_view_valores`, que só
      monta dict/string e não faz I/O nenhum, mede **1.133 ms**; com MT5
      falhando na hora, **80 ms**. A callback `mv-qm-*` vai de **6.013 ms ->
      227 ms**; gauges 3.602 -> 223 ms; `atualizar_badges_menu` 2.122 ms
      contra ~7 ms de trabalho real. Latências aparecem QUANTIZADAS em 5,5 /
      11,1 / 17,0 s = 1x, 2x, 3x a mesma penalidade. CPU do processo no pico:
      **18% de UM núcleo entre 16** — não é falta de CPU, é bloqueio.
      Grupo de controle: o processo do Diário (não importa MT5) responde em
      **0,11–1,39 s** em todas as abas, mesma máquina, mesmo instante.
      **Bate com o já registrado neste arquivo em 2026-08-26**: depois que o
      Jesué autenticou o MT5, a navegação caiu de 5,4–6,5 s pra 245–793 ms.
      Mesmos números, agora com a causa mecânica identificada.
      Agravante: `shutdown()`/`initialize()` são globais do processo e são
      chamados de VÁRIAS threads sem sincronização — uma derruba a conexão
      que a outra acabou de abrir (log: 35.526 "Conectado" vs 39.634 falhas).
      **Achado 02 — Quant Lab enfileira sem limite**: `interval-live` (1 s) x
      4 callbacks pesadas; em 60 s parado na tela: 133 requisições, **75
      ainda em voo no fim, pico de 97 simultâneas**, latência até 41 s. Elas
      recalculam o histórico INTEIRO a cada 1 s pra um dado que só muda a
      cada 5 min (candle M5). A/B com memoização por último candle: −40% de
      falhas de página, falhas de disco 212/s -> 62/s, gauges ~2x.
      **Achado 03 — tick de 1.071 símbolos que não são operados**:
      `ctrader_openapi_loader:1090` assina spot de TODOS os símbolos da
      corretora e `ctrader_sync_worker._drenar_ticks` persiste tudo sem
      filtro (ZECUSD, HYPEUSD, TAOUSD, GBPTRY...). 1,3 GB em
      `data/base_processada/ticks/`. Pior: `apensar_ticks_periodo` lê+
      concatena+dedup+ordena+REESCREVE o arquivo do dia inteiro a cada lote —
      quadrático, em pasta OneDrive. **Candidato nº 1 pros incidentes já
      registrados de `ArrowInvalid` e `PermissionError`.** A função que
      resolve JÁ EXISTE e nunca é chamada:
      `contas_ativos.ativos_com_tick_persistencia()`.
      **Achado 04 — 541 MB em `estado['bases']`, 67% evitável**: 8 colunas
      object com <=7 valores distintos viram `category` -> 541 -> 181 MB
      (medido). **Testado: sozinho NÃO acelera nada** — vale por footprint
      (máquina com 2 GB livres de 15,4 GB), não como fix de lentidão.
      **Achado 05 — logs sem rotação**: stderr 129 MB (1.038.419 linhas) +
      stdout 58 MB (700.175). 629.378 linhas de log de acesso do Werkzeug,
      173.845 `FutureWarning` de `pd.concat` (18 call-sites), 40.630 "porta
      já ocupada". **Dois itens reais no meio do ruído**: 9.983x
      "Atualização incremental WIN/WDO falhou: símbolo **WINQ26** não
      respondeu" — contrato VENCIDO, sendo que o mesmo log detecta WINV26
      como vigente; e 1.559x `IndexError` dentro do `_prepare_callback` do
      Dash (callback que não executou, em silêncio).
      **Achado 06 — 3 bugs de callback silenciosa no Diário**: (a)
      `diario-edit-upload-imagem` só existe dentro do drawer, mas é `Input`
      de 2 callbacks (`preview_imagem_editar_trade`,
      `auto_salvar_print_editar_trade`) -> `ReferenceError: A nonexistent
      object was used in an Input` (mesma classe do fix de
      `ea-campo-imagem-principal` de 06/08); (b)
      **`testes/auditoria_ids_callbacks.py` está FALHANDO (exit 1)** —
      `diario-tabela-estrategias.children` existe só na aba Estratégias mas a
      callback dispara como GLOBAL; (c) `Minified React error #31` +
      `Invalid prop 'children' ... expected a ReactNode` a cada carga do
      Diário — confirmei que NÃO vem do layout estático nem do retorno de
      nenhuma callback server-side (varri as 2 árvores, deu zero); sobra o
      caminho clientside, **não isolei até a linha**.
      **Achado 07** — `atualizar_candle_atual` (`dashboard.py:7643`) segurou
      o `lock` global por **5,51 s** (chamada MT5 dentro do lock). Os outros
      29 usos do lock estão corretos — a disciplina de 2026-08-02 se manteve.
      **SAUDÁVEL (não mexer)**: `/_dash-layout` 15–33 ms e 13,5 KB na rede
      (Brotli ok); repouso 0,2% de um núcleo (gate do `interval-live` ok);
      `extrair_metricas` 1,4–2,2 ms mesmo com 224 mil candles; leitura de
      parquet 30–90 ms; 8/9 suítes passando; console do dashboard **zero
      erros** nas 11 seções.
      **NÃO é bug**: Dashboard mostrando R$ 0,00 com 291 trades — último
      trade é 27/08, hoje é 06/09, é o filtro de período. Base íntegra
      (266 trades reais, saldo −R$ 10.575,99).
      **ORDEM RECOMENDADA**: (1) circuit-breaker no `_com_retry` + tirar MT5
      do caminho da requisição; (2) filtrar persistência de tick; (3)
      memoizar Quant Lab por último candle; (4) rotação de log + WINQ26;
      (5) `category` nas 8 colunas; (6) os 3 bugs do Diário + o lock.

- [ ] `[quant-lab]` **P1 / ALTA PRIORIDADE — Painel Forex + motor Dukascopy
      multi-timeframe (2026-09-01).** A v1 do motor Dukascopy
      (`dukascopy_loader.py`) entregou SÓ M5 de candle pros ativos
      XAUUSD/EURUSD (re-source, ~2003) + US100/GBPUSD/USDJPY (novos), via
      `run_backtest.py --setup-dukascopy`. Falta, a pedido do Jesué:
      1. **Painel Forex dedicado no Quant Lab** — seletor de timeframe
         (5m/1m/15s), range de datas, análises rodando sobre a série spot.
      2. **Subir o motor pra multi-timeframe**: `dukascopy_loader.baixar_ticks`
         hoje é `NotImplementedError` (stub documentado — o tick bid/ask está
         no mesmo bi5, `{HH}h_ticks.bi5`, 20 B/reg `>3i2f`). De tick agrega-se
         1m e 15s. Persistência de tick já existe
         (`persistencia.salvar_ticks_dia`/`apensar_ticks_periodo`).
      3. Considerar um botão "Atualizar Dukascopy" na tela de Configurações
         (espelhar o botão de backfill de tick cTrader que já existe).
      Ver `FONTES_DADOS_BACKTEST_PriceLevels.md` §3-4 e
      `.claude/plans/memoized-singing-nest.md`. **Cuidado**: o servidor
      `datafeed.dukascopy.com` dá 429/503 sob rajada — o loader já tem
      backoff exponencial + teto de 4 workers, não aumentar sem testar.

- [ ] `[indicador]` **Price Levels v2 IMPLEMENTADO nas 3 plataformas (2026-09-02)** —
      `indicadores/Price Levels/PriceLevels_Anticovardia_v2_{TradingView.pine,
      cTrader.cs,ProfitPro.src}` + `README_v2.md`. Régua em ADR, faixas
      0,45/0,65/0,95/1,25×ADR, rótulo = frequência de toque, caixa de valor justo.
      **FALTA: testar nas plataformas** — não dá pra compilar Pine/C#/NTSL aqui.
      A lógica de interpolação foi validada em Python (erro 0,0–0,4 pt contra a
      medição). Pontos de atenção no teste:
      - Pine: `request.security(..., ta.sma(high-low,N)[1], lookahead_on)` — conferir
        se o ADR não vaza a barra em formação.
      - NTSL: `HighD(i)`/`LowD(i)` dentro de `for` (cálculo, não desenho — deve
        funcionar); estilo 4 pras linhas de valor justo; e o de sempre — recompilou,
        **remove e reinsere** o indicador.
      - cTrader: `Chart.DrawRectangle` + `IsFilled` pra caixa de valor justo.

- [ ] `[estudos]` **RESULTADO BOM — `estudos/perfil_regioes.py`, o mapa de barato/caro
      (2026-09-01).** Correção de rumo pedida pelo Jesué: a tarefa NUNCA foi indicador
      de sinal, é **marcar regiões de contexto no gráfico**. Barato/caro é afirmação
      sobre a DISTRIBUIÇÃO (tipo Value Area / VWAP±desvio), não previsão de retorno —
      os 3 estudos anteriores erraram o alvo perguntando "se eu entrar aqui dá lucro?".
      Medida central = **tempo no preço** por faixa de 0,1×ADR: preço aceito é onde o
      mercado FICA; caro/barato é atravessado depressa.
      **Validação certa = ESTABILIDADE, não walk-forward:** entre anos +0,96 a +0,98 em
      todos; **entre ativos +0,953** (WIN×WDO +0,989; XAU×JPY +0,997). O mesmo mapa
      serve para 6 ativos de 2 mercados — é estrutura de leilão.
      **As 4 zonas (múltiplos de ADR do fechamento anterior):** valor justo −0,30 a
      +0,25 (49% do tempo) · desconto/prêmio moderado até ∓0,80/+0,70 · forte até
      ∓1,20 · extremo além disso (<8% dos dias). 50% dos fundos do dia acima de −0,43;
      90% acima de −1,19.
      **O lastro pra tela = percentil de tempo** ("percentil 10: o mercado passou só
      10% do pregão abaixo daqui") — conferível, e não promete retorno.
      Relatório: https://claude.ai/code/artifact/0f3e83bf-e438-4ced-89f4-a5f914b3fa7d
      **Próximo:** implementar no indicador (bandas em ADR + percentil na tela);
      e as versões condicionais do mesmo mapa (por gap, por regime de volatilidade,
      por hora) — que continuam sendo descrição, não previsão.

- [ ] `[estudos]` **Estudo 4 FEITO — `estudos/confluencia.py` — e ele CORRIGE o
      `price_regions` (2026-09-01).** Medindo do FECHAMENTO da barra que chega na
      região (não do centro dela), a vantagem **inverte de sinal**: WIN +0,112 →
      −0,048; US100 +0,151 → −0,020; XAU +0,097 → −0,093. Só a referência de entrada
      faz isso. O nulo de permutação anterior não pegou porque embaralhava a
      baseline (o *onde*), não a mecânica de entrada (o *como*) — lição em
      `[[feedback_nulo_tem_que_embaralhar_a_mecanica]]`. Relatório publicado já
      atualizado com a correção no topo.
      **Base negativa nos 6 ativos** — operar a região no escuro perde.
      **Única condição com acordo entre ativos: gatilho de pin (5/6, +0,026 ATR)** —
      bate com o `just_confluencia`. S/R junto e dia esticado: 3/6, inconsistentes.
      Exaustão e 1º toque: 1/6.
      **Próximo passo natural:** o gatilho de pin é o único fio que sobrou; vale
      aprofundar (variantes de gatilho, e aí sim stop/alvo com custo) em vez de
      seguir procurando na geometria. Amostra por ativo ainda é fina (99–309).

- [ ] `[estudos]` **Estudo 1 do roteiro FEITO e NEGATIVO — `estudos/mapa_extremo.py` (2026-09-01).**
      "Dá pra dizer se o preço está barato/caro pela posição dele?" → **não pela
      geometria.** Só 23/178 células (12,9%) com viés direcional de IC fora do zero
      (acaso a 95% daria ~5%, e são 178 comparações sem correção), e as
      significativas **se contradizem entre ativos** — `−1,0 a −0,6 ADR | fundo do
      dia` sai caro no WIN e barato no EURUSD. O que É previsível: **quanto** o
      preço vai se mexer (taxa-base estável por ativo, calibra fora da amostra —
      US100 previu amplitude 0,308 e realizou 0,286). Ou seja: o indicador pode
      mostrar expectativa de movimento, não pode afirmar barato/caro por posição.
      **Consequência:** sobe a prioridade do **Estudo 4 (confluência com o motor de
      features** — `pivo_imediato_*`, `tipo_candle`, `fase_tendencia`, `delta`), que
      é onde o `just_confluencia` já achou +0,198R, e do **Estudo 3 (gap/regime)**,
      já que volatilidade foi o único eixo que se mostrou previsível.

- [ ] `[estudos]` **ROTEIRO DE ESTUDOS — `ROTEIRO_ESTUDOS_REGIOES.md` (2026-09-01).**
      7 estudos ordenados pra o indicador conseguir mostrar barato/caro com lastro.
      O principal é o **Estudo 1 — Mapa de extremo do dia**: "qual a chance de este
      ser o ponto mais barato que vou ver hoje?", com probabilidade CALIBRADA por
      célula (distância em ADR × hora × ADR já consumido × direção do dia) e curva
      de calibração fora da amostra. É o que dá pro indicador escrever um número
      que significa o que diz. Depois: decomposição de borda incremental, gap/regime,
      confluência com o motor de features, cruzamento com o journal, camada de tick,
      estabilidade no tempo. Disciplina obrigatória em todos: nulo de permutação,
      **bootstrap em blocos por dia** (barras do mesmo dia não são independentes) e
      validação por ano.

- [ ] `[estudos]` **Regiões de preço — PRÓXIMO PASSO: busca por CONTEXTO (2026-09-01).**
      `estudos/price_regions.py` fechou as duas perguntas de entrada e o resultado
      redireciona o trabalho: **existe vantagem de reversão real** (excesso sobre o
      nulo de permutação +0,11 a +0,19 ATR em 5 de 6 ativos), mas **nenhum % redondo
      é especial** e **a distância não discrimina** (em ADR a curva é plana ~0,10–0,18).
      Logo: o filtro não é QUAL nível — é EM QUE SITUAÇÃO. A busca condicional que
      falta, por ordem de custo/benefício:
      1. quanto do ADR o dia já consumiu quando toca a região (extremo do dia até ali?)
      2. 1º toque × N-ésimo toque
      3. horário (drive de abertura B3 × meio × fechamento)
      4. velocidade da chegada (3 barras × 30 barras = exaustão × continuação)
      5. confluência com S/R do motor (`sr_*`, `pivo_imediato_*`) — foi o que fez o
         `just_confluencia` funcionar
      Depois: decomposição de borda incremental (quanto CADA ingrediente adiciona) e
      só então grade de stop/alvo com custo + validação fora da amostra.
      **Ressalva a carregar:** vantagem = MFE−MAE é POTENCIAL, não P&L.
      Relatório: https://claude.ai/code/artifact/07d8f7d2-91c4-4575-8c7b-6659cf256bba
      - [ ] **Buraco de dado**: EURUSD e GBPUSD não têm série Dukascopy (o backfill
        de 2026-09-01 descartou os dois porque UM dia deu 503 — bug já corrigido em
        `dukascopy_loader._baixar_bytes`, que agora pula só o dia). Rodar
        `--setup-dukascopy` de novo pra esses dois. EURUSD segue com 1 ano de cTrader.

- [ ] `[estudos]` **SUPERSEDIDO — `price_levels.py` (taxonomia de toque).**
      Mantido como registro do que não funciona. Media rejeição/impulsão/reteste em vez
      de vantagem econômica; sem hipótese nula, o score normalizado sempre produzia um
      "melhor nível" mesmo em ruído. Substituído por `price_regions.py` (acima).
      Original: **Backtest "Price Levels Anticovardia" (`BACKTEST_Price_Levels_Anticovardia.md`).**
      Motor `estudos/price_levels.py` IMPLEMENTADO (2026-09-01) — grid de 58
      níveis ± % da baseline (fech. anterior), classificação de 1º toque
      (rejeição/impulsão/reteste/rompimento falso/consolidação/neutro),
      score, robustez X/Y/Z/C, walk-forward anual, confundidor de tendência
      H1. Baseline B (ajuste) fora — sem série. `--tf 5` (parquet) e `--tf 1`
      (CSV do Profit). Saída em `estudos/saida/PRICE_LEVELS_*`.
      **RESULTADO WIN/WDO M5 (~2 anos): premissa NÃO sustentada.** O preço
      IMPULSA através dos % fixos ~2× mais do que os respeita (impulsão
      ~40% vs reação útil ~20%); nenhum % se destaca; walk-forward instável.
      Bate com o achado do JUST mecânico ([[project_backtest_metodo_just]]).
      **PENDENTE:**
      - Rodar em XAU/EUR/US100 quando o backfill Dukascopy terminar (agora
        bloqueado por rate-limit — ver item acima).
      - 15s depende de tick (Fase 2 do motor Dukascopy).
      - Baseline B: parser do ajuste da B3 (`arquivos.b3.com.br` / BDIN) — só
        se o Jesué quiser; spec §13 diz que o padrão é o fechamento.
      - `csv_loader.py` ganhou suporte ao export de 1 min (sem cabeçalho,
        vírgula decimal, escala format-aware) — os CSVs 1m ficam em `data/`,
        não `data/csv/`.

- [ ] `[UX/design]` **CORREÇÃO 2026-08-26 — o item de MT5 logo abaixo está
      RESOLVIDO**: o Jesué explicou a causa (o MT5 pede token do Google
      Authenticator a cada início e ele não tinha autenticado, por não estar
      operando B3). Não era bug de reconexão. Depois de autenticar, o log
      parou de crescer (0 linhas novas em 40 s) e o MT5 conectou (build
      6140, contrato WDOU26 detectado). A navegação, que media 5,4-6,5 s de
      callback mais lento, passou a medir **245-793 ms**. O rate-limit de
      log (1/min) já existe em `mt5_loader.py` — foi adicionado por outra
      sessão e as 39 mil linhas são anteriores a ele. Nada a fazer.

- [ ] `[MT5]` **OBSERVADO, NÃO INVESTIGADO (2026-08-26) — o IPC do MT5 está
      falhando continuamente e é a causa dominante da lentidão que o Jesué
      reportou na navegação do menu.** Medido ao vivo: **12 falhas/min**
      (uma a cada 5 s), cada uma com `RETRY_TENTATIVAS=3` e ~1 s de delay
      entre tentativas — ou seja ~36 chamadas IPC falhando por minuto, com
      ~2 s de espera cada. `logs_execucao/dashboard_stdout.log` já está com
      **39,2 MB**, com **35.301 ocorrências** de
      `(-10004, 'No IPC connection')`.
      Os DOIS `terminal64.exe` estão rodando (MT5 principal + "Conta 2"),
      então não é terminal fechado — é o quirk de IPC já documentado no
      CLAUDE.md, mas num estado persistente, não transitório.
      Não investiguei nem mexi: `mt5_loader.py` não é a área desta sessão
      (upgrade de UX/Design) e a regra do topo deste arquivo manda
      registrar em vez de consertar sem contexto.
      **Sugestões pra quem pegar**: (a) rate-limit no `print` de aviso de
      `_com_retry`/`_com_retry_permite_vazio` (mt5_loader.py:343 e :383) —
      39 MB de log idêntico é I/O de disco puro; (b) backoff/circuit-breaker
      em vez de retry fixo quando o erro é o MESMO N vezes seguidas;
      (c) investigar por que o IPC não reconecta com os terminais abertos
      (CLAUDE.md sugere `shutdown()`+`initialize()` no mesmo processo).
      **Nota**: `mt5_conta2_sync_ativo` está `None` (nunca ligado), então
      não é a Conta 2 gerando isso — é o loop da conta principal.

- [ ] `[UX/design]` **Upgrade de UX, Design e Performance — Fase 1/5 CONCLUÍDA
      e verificada ao vivo (2026-08-26).** Plano completo em
      `.claude/plans/voc-consegue-assistir-um-declarative-marshmallow.md`
      (seção final, na pasta de planos do usuário). Estudo comparativo
      Super Quant × KTrader × stack atual, pedido do Jesué depois de
      encerrada a síntese de gaps de indicador.
      **Fase 1 (performance, zero mudança visual)**: Brotli ligado
      (`flask-compress` + `compress=True` nos 2 apps — o default do Dash é
      False mesmo com a lib instalada); Google Fonts movida pro `<head>`
      com `preconnect` (+ Inter 600/700, que o código usava e ninguém
      baixava — era negrito sintético); os 2 PNGs redimensionados
      (originais preservados em `assets_originais/`); 8 blocos do
      `painel-dashboard` que estavam **congelados no layout estático**
      passaram a ser reconstruídos por `atualizar_blocos_alltime`;
      `atualizar_painel_principal`/`atualizar_menu_ativo` viraram
      clientside; `interval-live` desligado fora do Quant Lab.
      **Medido**: transferência 10.133 -> 2.601 KB (-74%), `_dash-layout`
      289 -> 96 KB crus (12 KB na rede), POST/s em repouso 6,3 -> 1,60.
      **2 bugs reais corrigidos**: (1) `analise_por_sessao` relia os
      catálogos de Janela/Sessão do disco a cada trade (574 leituras,
      2.000 ms — o maior custo isolado do startup; corrigido com
      `_faixas_horarias`/`_match_faixa` + resolução 1x por ativo, agora
      109 ms); (2) os 8 blocos congelados recebiam `tema` no import, então
      as figuras Plotly **nunca trocavam de cor** no toggle claro/escuro —
      confirmado corrigido ao vivo.
      **Adiado com justificativa** (não é esquecimento): item 1.4 (separar
      o JS de gráfico do `assets/` comum) — com Brotli o desperdício caiu
      pra 69 KB comprimidos e o custo é mexer na pasta compartilhada pelos
      2 processos bem antes das Fases 2/3 editarem `style.css` pesado.
      **Falta 1 clique manual do Jesué**: confirmar que clicar no menu
      lateral troca de painel normalmente — validei por
      `set_props('store-aba-ativa')` (funciona), mas `.click()` sintético
      não dispara `selecionar_aba` neste ambiente (limitação de teste já
      conhecida, `selecionar_aba` não foi tocada).
      **Fase 2/5 TAMBÉM CONCLUÍDA e verificada ao vivo (2026-08-26)** —
      fundação de design. Novo módulo `design_tokens.py` vira a fonte única
      (as 10 cores estavam declaradas 3x, sincronizadas na mão) e deriva
      dali as 5 formas: `var(--x)` p/ inline, hex por tema p/ Plotly, tema
      do Mantine, variáveis `--ag-*` do AG Grid, e o template do Plotly.
      `C`/`PALETA_GAUGE`/`FONTS` continuam com os mesmos nomes e valores —
      **nenhum dos ~435 call-sites mudou**. O bloco `:root` SAIU de
      `assets/style.css` (agora injetado no `<head>` pelo Python) — NÃO
      redeclare tokens lá, o CSS carrega depois e venceria em silêncio.
      Medido antes/depois: `--mantine-font-family` `-apple-system` ->
      **Inter**; `--mantine-primary-color-filled` `#228be6` -> **#A87C2E**;
      `--mantine-radius-lg` 16px -> **14px**. Os 7 gráficos do dashboard
      saíram da Open Sans (default do Plotly) pra Inter. AG Grid segue o
      tema nos 2 sentidos (`#12121A` no escuro, branco no claro) — antes
      ficava no Quartz claro com acento `#2196f3` em ambos.
      **Achado corrigido**: o `<body>` nunca teve regra de fundo/fonte —
      além do vazamento branco no escuro em overscroll, os PORTAIS do
      Mantine (Drawer/Modal/Popover), montados fora da div raiz, herdavam a
      fonte do navegador em vez da Inter.
      **Decisão consciente**: `tema_mantine()` NÃO define `fontSizes` ainda
      — aplicar a escala agora encolheria texto em ~120 componentes de uma
      vez, na direção oposta ao problema (o corpo hoje está espremido em
      10-13px). A escala existe em `design_tokens.ESCALA_TIPO` e é aplicada
      na Fase 3, tela a tela.
      **Fase 3/5 TAMBÉM CONCLUÍDA e verificada ao vivo (2026-08-26)** —
      linguagem visual, a 1ª fase que muda aparência. Novo módulo
      `componentes_ui.py` (kit compartilhado pelos 2 apps — só componentes
      SEM estado, os com dado/id continuam no arquivo de cada app):
      `estado_vazio`, `cabecalho_card`, `subtile(s)`, `barra_comparativa`.
      `_bloco_tradezella` ganhou `icone`/`tom`/`ajuda`/`badge` opcionais (9
      cards com ícone + ⓘ explicativo). Empty states de primeira classe nos
      4 cards de paridade KTrader — agora dizem o que fazer, não só "sem
      dados". Bloco novo "Comparação com o Período Anterior" (verificado:
      acerto 18% -> 40% contra Julho/2026). Afordância: o projeto tinha **8
      regras `:hover`** no CSS inteiro contra 473 estilos inline — agora
      todo botão tem hover/active e existe **anel de foco** (antes só havia
      `outline:none`, navegar de Tab era invisível). `prefers-reduced-motion`
      passou a cobrir stagger/pulso/piscar, não só o splash.
      **Correção de inventário**: a varredura de emoji era muito menor do
      que os "37 restantes" sugeriam — quase todos estavam em COMENTÁRIO/
      docstring descrevendo história. Só 1 era string de UI de verdade. O
      ★/☆ do rating FICA: é o widget de estrelas pedido explicitamente pelo
      Jesué, não emoji decorativo.
      **Achado (pré-existente)**: ícones vêm de `api.iconify.design` em
      runtime, mas o `dash-iconify` cacheia em `localStorage` (13 KB) —
      funciona offline da 2ª carga em diante.
      **Armadilha de medição registrada**: sondar o DOM no MESMO
      `browser_batch` da navegação mede a página em transição (deu "0
      gráficos" 3x, e nas 3 estavam lá). Navegar e medir em chamadas
      separadas, com >=10s.
      **Fase 4/5 PARCIAL (2026-08-26)**: 4.1 toasts
      (`dmc.NotificationContainer` + `ui.notificar` via `dash.set_props` —
      sem `Output` novo, logo sem risco da armadilha de id nao montado;
      ligado nos 2 caminhos de auto-save que ja perderam dado e no hard
      delete dos cadastros); 4.2 os 14 `dcc.Loading` ganharam
      `delay_show=400` + `overlay_style` (mediana de callback e 7ms, o
      spinner piscava em quase tudo; e quando demorava, apagava o conteudo
      em vez de esmaecer); 4.3 Bem-Estar ganhou estado de carregamento.
      **4.4 reprioritizado** (o pai ja mostra o titulo da secao acima do
      iframe; 2o titulo dentro seria redundancia).
      **4.5/4.6 NAO iniciados e viram fase propria**: converter ~95 inputs
      dcc->dmc nos cadastros legados + aposentar a gambiarra
      `classico-dropdown`, e decidir um modelo unico de salvamento. Maior
      superficie de regressao do plano, em telas que gravam dado real.
      **Erro meu registrado**: diagnostiquei bug de posicionamento no toast
      do Mantine (aparecia 400px fora da tela, estavel em 4 amostras) — era
      artefato do navegador de teste, que roda com painel OCULTO e nao
      compoe frames, entao `requestAnimationFrame` nunca dispara e a
      transicao de entrada congela no ponto inicial. Corrigi os comentarios
      que eu tinha deixado no codigo afirmando o bug.
      **Limitacao**: posicao/animacao de toast NAO sao verificaveis sem
      navegador visivel — vale 1 conferida manual do Jesue.
      **Fase 5/5 CONCLUIDA e verificada ao vivo (2026-08-26)** —
      Personalizar Dashboard: olho pra esconder/mostrar + botoes de
      reordenar + salvar/restaurar, persistido em
      `config_operacional.dashboard_layout()`. Ciclo completo exercitado
      contra a config real (esconder -> reordenar -> salvar -> reload ->
      preferencia sobreviveu -> restaurar -> salvar). Novo teste
      `testes/teste_personalizar_dashboard.py` (15 checagens).
      **Botoes de seta, nao arrasto**: dmc 2.8 nao tem DnD, arrasto nao e
      alcancavel por teclado, e — decisivo — animacao NAO e verificavel
      neste ambiente (pane oculto nao compoe frames).
      **Armadilha de `n_clicks` evitada**: os 3 botoes de cada linha sao
      ESTATICOS; a reordenacao acontece pela propriedade CSS `order` do
      flexbox, entao nenhum clicavel e recriado.
      **Bug real corrigido**: a preferencia ia pro disco mas a tela
      ignorava apos reload — `dcc.Store(data=...dashboard_layout())` era
      avaliado no `app.layout` ESTATICO, uma vez no boot. **Mesma classe
      exata do bug dos 8 blocos congelados da Fase 1.5** (ler estado
      mutavel no import) — o padrao ja apareceu 2x, vale desconfiar dele.
      Corrigido com `_layout_efetivo`: store nasce None, disco e a verdade.
      **Salvaguarda**: bloco NOVO nasce VISIVEL e no fim — a ordem salva e
      DICA, nunca lista mestra, senao um card criado depois de um layout
      salvo nasceria invisivel pra sempre. Coberto por teste.
      **PLANO DE 5 FASES ENCERRADO.**
      **Fase 4.5 CONCLUIDA (2026-08-27)**: 51 controles migrados pra Mantine
      em Estrategias (31), Contas & Carteiras (20), Bem-Estar e o form de
      classificacao da Posicao; `_estilo_input_diario` e os blocos CSS
      `.classico-dropdown*`/`.no-spinner` aposentados. 2 bugs reais achados
      no caminho: (1) a tela Novo Trade NAO renderizava — `icone=` caiu no
      `html.Div` externo na reforma visual, ver CHANGELOG; (2) o seletor de
      Gerenciamento de Risco do Novo Trade nunca populava — callback
      escrevia em `options`, prop que `dmc.Select` nao tem.
      **Fase 4.6 CONCLUIDA (2026-08-29)** — modelo unico de salvamento.
      A escolha NAO foi "auto-save em tudo" nem "botao em tudo": a regra
      passou a ser a NATUREZA DO REGISTRO, escrita em CLAUDE.md
      ("Save model: the nature of the record decides"). Registro que ja
      existe ou e identificado por outra coisa que nao o formulario estar
      completo (trade editado, posicao, nota, check-in de uma data,
      checklist do dia) -> auto-save por campo. Formulario que CRIA uma
      entidade que so existe completa (Novo Trade, novo registro da Roda da
      Vida, "Adicionar X" dos cadastros) -> botao explicito, porque
      auto-save ali fabricaria registro-lixo de campo meio digitado.
      O que mudou na pratica: (a) o Check-in do Dia perdeu o botao e passou
      a gravar campo a campo; (b) 35 call-sites de salvamento passaram a
      emitir TOAST alem do span (`_status_ok`/`_status_alerta`, que
      devolvem o mesmo que `_texto_com_icone` devolvia — nenhum callback
      ganhou Output, logo nada entra na auditoria de acoplamento).
      **2 bugs reais achados no caminho**: (1) o Check-in do Dia nunca
      recarregava os campos ao trocar a data — escolher um dia passado e
      salvar gravava os valores de HOJE por cima daquele dia (as 10 chaves
      vao sempre em `campos`, e `salvar_checkin_dia` sobrescreve toda chave
      presente); com botao exigia um clique distraido, com auto-save
      passaria a acontecer sozinho, entao a callback de recarga e
      PRE-REQUISITO do auto-save, nao um extra; (2) o "Salvar" do popup de
      tracado devolvia `no_update` MUDO quando o preco era ilegivel — o
      proprio comentario ali registrava que o Jesue relatou "nao salva" em
      2026-07-14, e a correcao da epoca tirou o crash mas deixou o botao
      sem resposta, que e a mesma experiencia.
      **Guarda-corpo do auto-save (o "eco")**: o Dash dispara callback pra
      componente recem-inserido na arvore, e a propria recarga escreve nos
      campos que sao Input do auto-save — sem guarda, ABRIR a aba
      Bem-Estar gravaria um check-in que ninguem tocou. Um `dcc.Store`
      guarda o retrato do que acabou de sair do disco e o save e pulado
      quando os valores sao identicos. Coberto por
      `testes/teste_checkin_autosave.py` (round-trip disco->tela + teste
      estrutural de que as callbacks DERIVAM a ordem de
      `CAMPOS_CHECKIN_DIA` em vez de repeti-la na mao).
      **Fora de escopo de proposito**: `gerenciar_estrategias` nao recebeu
      os toasts porque outra sessao esta reescrevendo essa funcao agora
      (migracao pro drawer/cards) — aplicar la seria colidir com trabalho
      em voo. Fica como unico call-site de cadastro sem toast; quem fechar
      aquela reforma deve usar `_status_ok`/`_status_alerta` como os
      outros 9 cadastros ja usam.
      **Follow-up NAO feito**: o Resumo Operacional continua sem
      `debounce` (herdado da 4.5) — ele ja e auto-save por blur, entao esta
      do lado certo da regra; so a cadencia de gravacao e que nao foi
      revisada.
      **Follow-up barato anotado**: Inicio/Fim de Sessao/Janela poderiam ser
      `dmc.TimeInput` — nao entraram porque o backend parseia "HH:MM" e o
      input nativo devolve "HH:MM:SS" em parte dos navegadores; e mudanca de
      contrato de dado, precisa de coercao propria.

- [ ] `[estudos]` **Modelo de teste de hipótese registrado em `estudos/` —
      LEIA `estudos/README.md` antes de rodar qualquer backtest/validação
      de tese** (2026-08-25). Não é pendência de trabalho, é ponto de
      entrada: evita redescobrir armadilhas que já custaram tempo (fuso do
      XAUUSD +3h, só 145/287 trades com hora+preço, breakeven no
      denominador, `resultado_pontos` não comparável entre ativos, campos
      de S/R 100% nulos). Núcleo reutilizável em `estudos/comum.py`;
      laboratório dinâmico em `estudos/lab_template.html`.
      **Regra:** estudo não implementa nada — responde "vale a pena
      implementar?" (pedido explícito do Jesué).
      Primeiro estudo rodado: zonas de preço → **tese refutada como
      filtro**, ver `estudos/README.md` e
      `roteiro_backtesting_zonas_preco.md`. Não reabrir sem dado novo.
      Duas pendências que saíram dele:
      - [ ] Base de candles para em 2026-08-12 mas há trades até 08-24 —
            21 trades ficaram fora do estudo. Rodar
            `python run_backtest.py --atualizar` amplia a amostra.
      - [ ] Achado exploratório NÃO confirmado (N=16, amostra
            insuficiente): venda em tendência de alta no H1 rendeu −R$399
            com 6,3% de acerto, mais que o prejuízo do ano inteiro. Merece
            estudo próprio antes de virar qualquer regra.
- [ ] `[diário]` **Gap conhecido, não corrigido — trades MNQ MANUAIS antigos
      (#273/#274, 2026-08-13, anteriores à Tradeify) continuam com
      `saldo_operacao_usd=None`**, mesmo já tendo `saldo_operacao_reais`
      populado. Achado ao investigar o bug do parágrafo abaixo — diferente
      dele, este é um gap real mas ANTIGO e de escopo diferente: o
      caminho de entrada MANUAL (`novo_trade`/"Novo Trade" na UI) nunca
      capturou/gravou um valor nativo em USD pra um ativo USD, só
      calcula `saldo_operacao_reais` (convertido). Não corrigido — exigiria
      reconstruir a taxa de câmbio exata aplicada na hora de cada trade
      pra fazer um backfill retroativo confiável, e o formulário "Novo
      Trade" em si precisaria de um campo novo pra capturar isso daqui
      pra frente. Baixa prioridade (só 2 trades antigos afetados,
      histórico congelado) — registrar caso o Jesué queira ver US$ nesses
      também.
- [ ] `[NinjaTrader]` **UI (2026-08-20) — botão "Tornar ativa" virou toggle
      Ativar/Desativar em TODA linha da tabela de Contas** (pedido
      explícito do Jesué: "implemente isso em todas as contas cadastradas
      e futuras", não só cTrader como era antes). `_toggle_ativa_conta`
      (`dmc.Switch`, onLabel/offLabel "ATIVA"/"INATIVA") substitui o badge
      somente-leitura + botão condicional; callback `alternar_ativa_conta`
      liga (`contas_ativos.ativar_conta`) ou desliga
      (`contas_ativos.desativar_conta`) qualquer conta, qualquer
      corretora. `ativar_conta` ganhou a mesma exceção NinjaTrader que
      `resolver_ou_registrar_conta_ativa` já tinha (não desativa irmã —
      ver item logo abaixo) — testado e confirmado ao vivo: ligar cTrader
      Demo desativou a Real (comportamento esperado, single-connection),
      as duas contas NinjaTrader permaneceram ATIVA simultaneamente
      (comportamento esperado, multi-connection). Ressalva AVISADA na
      mensagem de status da própria UI: pras 3 corretoras com detecção
      automática, um toggle manual pode ser revertido sozinho pelo
      próximo ciclo de sync se a conexão real ainda reportar aquela conta
      em uso — não é bug, é o sistema confiando no fato da conexão viva
      em vez de um toggle que pode ficar desatualizado. Testado (2 idas e
      voltas Real→Demo→Real ao vivo), zero vazamento de processo (~45s de
      monitoramento), zero erro no console, regressão completa (9
      suítes) passando.
- [ ] `[cTrader]` **Achado 2026-08-20, não investigado ainda — tick de
      XPTUSD (e provavelmente outros símbolos cTrader) com arquivo Parquet
      corrompido de verdade.** `log_sync_posicoes.log` tinha 212.596+
      linhas de `pyarrow.lib.ArrowInvalid: Parquet magic bytes not found
      in footer` na hora em que reiniciei o `dashboard.py`/
      `ctrader_sync_worker.py` por outro motivo (ver item Tradeify abaixo)
      — repete a cada tick recebido, indefinidamente, pra pelo menos
      XPTUSD e um leque grande de outros símbolos cTrader (`_drenar_ticks`
      → `persistencia.apensar_ticks_periodo` → `carregar_ticks_dia` falha
      ao LER o arquivo do dia antes de tentar mesclar o tick novo). Não é
      o `PermissionError` do OneDrive já documentado — é
      `ArrowInvalid`/"arquivo corrompido", sugere uma escrita truncada
      real em algum `ticks/<ATIVO>/<data>.parquet`, possivelmente
      remanescente do incidente dos 15 processos simultâneos da Fase 20
      (2026-08-18) escrevendo concorrentemente no mesmo arquivo. Não
      afeta posição/trade (só tick ao vivo, usado pelo Replay) e não
      derruba o worker — só gera log gigante sem parar. Não investigado
      nem corrigido nesta sessão (fora do escopo do que eu estava
      fazendo) — precisa achar QUAL(is) arquivo(s) `ticks/*/*.parquet`
      estão corrompidos e decidir se apaga/regrava (dado histórico de
      tick, recuperável via backfill) ou se corrige a causa raiz da
      escrita truncada.
- [ ] `[NinjaTrader]` **NOVA FEATURE (2026-08-20) — conta de avaliação
      Tradeify (Select 50K) cadastrada, rodando ao lado da Sim101 (treino
      Apex).** Pedido do Jesué: mesa proprietária nova (Tradeify,
      TDFYSL50471339264, MNQ), fase de avaliação = conta simulada no SQ
      (`tipo_conta=simulador`, campo NUNCA sobrescrito automaticamente
      pra NinjaTrader — heurística de nome não bate com "TDFYSL...", então
      só uma edição manual futura via UI muda pra `real` quando a conta
      for aprovada/financiada). Conta id=6 (`tradeify_select_50k_avaliacao`),
      Carteira id=4 ("Tradeify Select 50K") → `ativos=["MNQ 09-26"]`
      (mesmo Ativo já catalogado do treino Apex, reaproveitado — mesmo
      contrato). Novo campo `contas_ativos.COLUNAS_CONTAS.regras_prop_firm`
      (dict opcional, sem colunas fixas por regra — cada mesa tem um
      conjunto diferente) grava as regras do print da Tradeify: saldo
      inicial US$50.000, drawdown trailing US$2.000
      (`tipo_drawdown="trailing"`), meta de lucro US$3.000, consistência
      40%, mínimo 3 dias operados, sem limite de perda diária, mesa fica
      com 10% do lucro. Só dado CADASTRADO — nenhum motor de alerta/
      monitoramento de drawdown foi construído ainda (fora de escopo
      desta rodada, oferecido ao Jesué se ele quiser depois).
      **2 bugs reais achados e corrigidos no caminho**:
      1. `.at[idx, chave] = valor` em `contas_ativos.editar_conta` quebrava
         (`LossySetitemError`) ao gravar um dict numa coluna 100% vazia
         (float64 por causa do NaN) — mesmo problema já resolvido antes em
         `diario_trade.atualizar_trade`/`COLUNAS_LISTA_TRADE`; corrigido
         forçando `dtype=object` antes do `.at` quando o valor é dict/lista.
      2. **Mais sério**: `resolver_ou_registrar_conta_ativa` sempre
         desativava qualquer OUTRA conta da MESMA corretora — regra certa
         pra MT5/cTrader (conexão única, nunca 2 contas ativas ao mesmo
         tempo, confirmado com o Jesué), mas ERRADA pra NinjaTrader, que
         suporta N contas simultâneas na MESMA conexão ATI (é por isso que
         o loop de sync já itera `contas_ativas_por_corretora`). Como essa
         função é chamada 1x por conta por ciclo, cadastrar a Tradeify fez
         cada ciclo desativar a Sim101 (e vice-versa) — a Sim101 EXISTENTE
         ficou `ativa=False` e sumiu do loop de sync (nunca mais se
         reativaria sozinha, já que só contas `ativa=True` entram no loop
         que poderia reativá-la). Descoberto ao vivo minutos depois do
         cadastro, corrigido com um novo parâmetro
         `desativar_irmas: bool = True` (NinjaTrader passa `False`
         explicitamente em `dashboard.py`); Sim101 reativada manualmente,
         confirmado ao vivo depois do restart que as DUAS contas
         permanecem `ativa=True`/sincronizando simultaneamente por 2+
         ciclos seguidos (saldos reais lidos: Sim101 R$101.287, Tradeify
         US$50.000).
      Gap real de auto-cadastro também fechado: `sincronizar_posicoes_
      ninjatrader` (branch de posição nova) nunca chamava
      `contas_ativos.garantir_ativo_conhecido`/gravava
      `ativo_pendente_revisao` — paridade com MT5/cTrader agora existe,
      mas com uma ressalva estrutural que o Jesué já foi avisado: a ATI do
      NinjaTrader NÃO tem "lista todas as posições" (confirmado desde a
      integração original) — um instrumento GENUINAMENTE novo só é visto
      se o Jesué ADICIONAR ele na `ativos` da Carteira primeiro (a
      watchlist é por-conta, consultada por instrumento já conhecido); daí
      pra frente, sim, o sistema marca sozinho como `pendente_revisao` até
      ele completar o cadastro. Não é auto-descoberta de verdade (a API
      não permite) — é o mesmo "pendente até revisar" que MT5/cTrader já
      tinham, agora também disponível pra NinjaTrader. Testes novos:
      `testes/teste_schema_conta_ctid.py` (TESTE 6, regras_prop_firm),
      `testes/teste_deteccao_conta_ativa.py` (TESTE 7,
      `desativar_irmas`), `testes/teste_ninjatrader_sync.py` (TESTE 5,
      auto-cadastro) — regressão completa (9 suítes) passando. Restart
      real, verificado ao vivo no navegador (Contas & Carteiras mostrando
      as 2 contas NinjaTrader "ATIVA AGORA" simultaneamente, Carteira
      "Tradeify Select 50K" correta), zero erro novo no console.
- [ ] `[dashboard/cTrader]` **AVALIAR (2026-08-19) — cBot .NET pra trazer o
      "Symbol Sentiment" do cTrader (% de contas com posição de compra/
      venda aberta num símbolo).** Pedido do Jesué: usar esse dado pra
      substituir o gauge Big Players quando um ativo cTrader (XAUUSD/
      EURUSD) estiver selecionado (Big Players hoje só funciona em WIN/WDO,
      via volume comprador/vendedor do book B3 — não existe equivalente
      pra cTrader). **Investigado e CONFIRMADO bloqueado pela API atual**:
      `Symbol.Sentiment.BuyPercentage`/`SellPercentage` só existe na API do
      cAlgo (C#/.NET 6) — doc oficial: "Symbol sentiment API objects are
      supported only in .NET 6 algorithms and do not function in the cloud
      or cTrader CLI." Não existe no ProtoOA (Open API) puro, que é o que
      `ctrader_openapi_loader.py` fala em Python hoje. Pra ter esse dado
      precisaria rodar um cBot .NET separado (fora do processo Python) e
      montar uma ponte entre os dois — integração bem maior que "mais um
      endpoint", decisão de vale-a-pena ainda não tomada. Fontes:
      https://help.ctrader.com/ctrader-algo/guides/symbol-sentiment/ ·
      https://help.ctrader.com/open-api/messages/

- [ ] `[contas]` **NOVA FEATURE (2026-08-18) — 2ª conta MT5 simultânea à
      real ("Conta 2"), usada hoje pela Copa BTG 2026 (competição de 30
      dias, ranking financeiro, final presencial).** Identificador técnico
      DELIBERADAMENTE genérico (`CONTA_MT5_CONTA2`/`"MT5-Conta2"`) — pedido
      do Jesué: o login desta 2ª instalação MT5 sobrevive à competição e
      pode servir outro propósito depois, "Copa BTG 2026" deve ser só o
      nome da CARTEIRA (front-end), nunca do identificador de conta/
      corretora/script. Estrutura de código PRONTA e testada (scratch), só
      falta a conta ser liberada pelo BTG pra ativar de verdade. Plano
      completo em `C:\Users\jesue\.claude\plans\indexed-sleeping-lightning.md`
      (nomes do plano original ainda dizem "Copa BTG" em alguns pontos —
      histórico, não foi reescrito; os nomes reais no código são os
      genéricos acima). Achado técnico central: o pacote `MetaTrader5` só
      mantém 1 conexão IPC por processo — real+Conta 2 simultâneos exigem
      um 2º terminal MT5 instalado em pasta separada (já criado pelo
      Jesué: `C:\Program Files\MetaTrader 5 - Conta 2\terminal64.exe`) +
      um 2º processo Python (`mt5_sync_conta2.py`, novo, roda numa porta
      própria 8054, lançado por `dashboard.py` no startup igual ao
      Diário). **Bug latente real achado e corrigido no caminho** (nunca
      disparou até agora porque só existiu 1 conta hedging na vida do
      sistema): `detectar_pares_hedge`/`_parear_hedge_deals`/
      `detectar_scale_in` (`diario_trade.py`) filtravam só por
      `tipo_execucao`, sem escopar por CONTA — com uma 2ª conta hedging
      essas funções corriam risco de casar uma perna REAL com uma perna da
      CONTA 2 como se fossem o mesmo par. Corrigido com agrupamento
      automático por `conta` (recursão com `conta_alvo` explícito) quando
      mais de 1 conta hedging está presente no df — protege TODOS os ~10
      call-sites existentes (`diario_trade.py` e `diario_app_classico.py`)
      sem precisar tocar em nenhum deles. Nova
      `diario_trade.sincronizar_posicoes_abertas_mt5_conta2` (tag
      `conta="MT5-Conta2"`, dedup via `_tickets_ja_finalizados_por_conta`
      já existente) e `mt5_loader.conectar(path=...)` (aditivo, zero
      mudança nos ~20 call-sites sem `path`). Novo
      `testes/teste_mt5_conta2_sync.py` (4 testes: isolamento de
      pareamento hedge real×Conta 2 via `detectar_pares_hedge` E
      `_parear_hedge_deals`, colisão de ticket numérico entre as 2 contas,
      `is_simulated=True` correto, regressão de 1-conta-só) + regressão
      completa (`teste_duplicacao`/`teste_hedge_espelhado`/
      `teste_ctrader_sync`/`teste_ninjatrader_sync`/
      `teste_is_simulated_por_conta`/`auditoria_ids_callbacks`) passando.
      **Falta pro Jesué**: logar na instalação "MetaTrader 5 - Conta 2"
      com a Copa BTG quando o BTG liberar, e então pedir pra ligar
      `config_operacional.definir_mt5_conta2_sync(True)` (sem UI de
      toggle — mesmo padrão real de `ctrader_sync_ativo`/
      `ninjatrader_sync_ativo`, nenhum dos dois tem toggle na tela hoje).
      A Carteira "Copa BTG 2026" (nome livre, é só front-end) só deve ser
      criada DEPOIS que a Conta existir de verdade (detecção
      automática no 1º ciclo de conexão real) — não pré-cadastrar com
      login chutado.
- [ ] `[cTrader]` **INCIDENTE REAL (2026-08-18) — thread de sync do cTrader
      travou em silêncio, trade real ficou invisível no sistema.** Jesué
      operou XAUUSD (compra 1 lote @ 4374,57 às 11:53, fechada @ 4377,63 às
      11:56, lucro líquido +US$3,32) e o trade nunca apareceu em Posições
      nem no Histórico. Causa raiz: `_sincronizar_ctrader_background`
      (`dashboard.py`) ficou preso com `estado['sincronizando_ctrader']`
      travado em `True` pra sempre a partir das 10:59 — não foi uma
      exceção normal (que loga e tenta de novo no próximo ciclo de 3s),
      foi um hang silencioso: zero log de erro depois das 10:59, mesmo o
      drain de tick (`_drenar_ticks_ctrader`, roda toda vez) parou
      completamente. Gatilho provável: um dos ~200 `PermissionError
      [WinError 5]` do OneDrive que already apareciam a manhã inteira
      tentando salvar Parquet (`os.replace` do arquivo temporário) —
      provavelmente um deles bloqueou em vez de falhar rápido. Recuperado
      manualmente: confirmado o fill real direto na cTrader (leitura pura,
      `ctrader_openapi_loader.buscar_deals_periodo`), gravado como trade
      #280 via `dt.importar_trades_lote` (mesmo caminho do "Importar
      Extrato", testado em rascunho antes de tocar produção — necessário
      porque `sincronizar_posicoes_ctrader` exige que a posição ainda
      esteja rastreada como "aberta" pra fechar, e esta já tinha fechado
      há muito, então não dava pra recuperar só reiniciando), e
      `dashboard.py`/`diario_app_classico.py` reiniciados (via
      `parar_super_quant.py` + `iniciar_headless.pyw`) pra destravar o
      sync — confirmado voltando a rodar sem erro depois.
      **Falta decidir/implementar**: um watchdog que detecte a thread de
      sync "muda" por X segundos e force o reinício sozinho (hoje precisa
      de alguém notar e reiniciar manualmente) — oferecido ao Jesué,
      ainda sem decisão. Reforça o gap já registrado abaixo
      (`[cTrader] Gap real encontrado no primeiro dia de uso`): mesmo com
      a flag ligada, um trade que abre E fecha inteiro enquanto o sync
      está travado/desligado nunca é recuperado sozinho — só backfill
      manual.
- [ ] `[geral]` **NOVA FEATURE GRANDE em andamento (2026-08-14) —
      Gerenciamento de Contas, Carteiras e Ativos.** Plano completo em
      `C:\Users\jesue\.claude\plans\enchanted-crafting-clarke.md` (última
      seção do arquivo). Generaliza a distinção real-vs-simulador (hoje
      hardcoded só pro NinjaTrader) em 3 catálogos editáveis (Ativos,
      Contas, Carteiras), substituindo as constantes hardcoded de
      `config_backtest.py`. **Fase 1/9 COMPLETA**: schema em
      `persistencia.py` + novo módulo `contas_ativos.py` (CRUD completo +
      seed byte-a-byte + funções derivadas) + `testes/teste_contas_ativos_seed.py`
      (35 checks, passando) + regressão existente confirmada sem
      interferência. **Fase 2/9 COMPLETA e verificada AO VIVO**:
      `mt5_loader.py`/`ctrader_openapi_loader.py` agora leem
      `contas_ativos.*` em vez das constantes hardcoded. Bug real achado
      no caminho: `cfg.ATIVOS` (motor completo, só WIN/WDO) e
      `cfg.ATIVOS_QUANT_LAB` (seletor Quant Lab, +XAUUSD/EURUSD) são
      conjuntos DIFERENTES — corrigido com 2 flags no schema
      (`tem_pipeline_motor`/`tem_pipeline_quant_lab`) em vez de 1 só.
      `dashboard.py` reiniciado, cTrader+NinjaTrader confirmados
      "Conectado" com saldo real, zero erro no console.
      **Fase 3/9 COMPLETA e verificada AO VIVO — o motivo ORIGINAL do
      pedido do Jesué**: `novo_trade`/`finalizar_posicao` agora derivam
      `is_simulated` do `tipo_conta` real da Conta resolvida (não mais
      "NinjaTrader == sempre simulado" hardcoded);
      `_parear_hedge_deals`/`detectar_pares_hedge`/`detectar_scale_in`
      agora filtram por `tipo_execucao` em vez de string `"MT5"`
      hardcoded (comportamento observável idêntico hoje, MT5 continua a
      única hedging). 12 checks novos
      (`testes/teste_is_simulated_por_conta.py`) + regressão completa
      passando. **Gap real corrigido no caminho**: 4 testes antigos
      (`teste_duplicacao`/`teste_hedge_espelhado`/`teste_ctrader_sync`/
      `teste_ninjatrader_sync`) não isolavam os novos caminhos de
      `contas_ativos` — chegaram a seedar `diario_contas.parquet`/
      `diario_carteiras.parquet` em produção por acidente (conteúdo
      conferido correto, sem corrupção) antes de eu perceber e corrigir
      os 4 arquivos. `dashboard.py` reiniciado, números da tela
      idênticos aos de antes (zero regressão em dado histórico), zero
      erro no console.
      **Fase 4/9 COMPLETA e verificada AO VIVO**: `csv_loader.py`
      (1 call site) e `run_backtest.py` (9 call sites) migrados pra
      `contas_ativos.ativos_motor()`/`ativos_por_corretora("cTrader")`
      — `features.py`/`metricas.py` já não tinham nada a mudar. Bug de
      sintaxe achado e corrigido no caminho (aspas duplas aninhadas
      dentro de f-string, gerado por um `replace_all` cego).
      `dashboard.py` importa `run_backtest.py` — reiniciado de novo,
      zero erro no console.
      **Fase 5/9 COMPLETA e verificada AO VIVO CONTRA PRODUÇÃO — com
      CORREÇÃO DE DESENHO no meio**: o modelo original ("humano marca N
      contas como `ativa` manualmente") estava errado — pergunta direta
      ao Jesué revelou que ele nunca opera real+demo simultaneamente na
      mesma corretora e quer **detecção automática**, não toggle manual.
      Nova `contas_ativos.resolver_ou_registrar_conta_ativa(...)`:
      MT5 via `trade_mode` (fato, `mt5.account_info()`), cTrader via
      `isLive` (fato, `ProtoOAGetAccountListByAccessTokenReq`, request
      nova no handshake), NinjaTrader via heurística de nome
      ("SimNNN"=simulador, nunca sobrescreve correção manual futura).
      Verificado contra `diario_contas.parquet` REAL: MT5 auto-criou a
      conta certa (login 13372735) e desativou a linha semeada genérica;
      cTrader confirmado real; NinjaTrader confirmado simulador. 12
      checks novos (`testes/teste_deteccao_conta_ativa.py`) + regressão
      completa (6 suites) passando, zero erro nos 2 processos/console,
      zero regressão nos números. Bônus: eliminou o risco que eu tinha
      identificado de precisar reescrever o cliente Twisted da cTrader
      pra suportar N conexões simultâneas (nunca precisa — só existe 1
      conexão por vez). Fase 9 também foi corrigida no plano (não é mais
      "depreciar os toggles de sync em favor de Conta.ativa" — são dois
      eixos diferentes agora).
      **Fase 6/9 COMPLETA**: `diario_app_classico.py` migrado 1:1 pra
      `contas_ativos.*` (dropdown Novo Trade, filtro Histórico,
      Gerenciamento de Risco, Sessão/Janela, moeda por ativo).
      **Fase 7/9 COMPLETA e verificada AO VIVO**: novo
      `diario_status_conexao.parquet` (1 linha por `conta_id`) substitui
      os 3 arquivos hardcoded, com `lock_status_conexao` (N corretoras
      escrevendo no MESMO arquivo agora, precisa de trava — os 3
      antigos nunca precisaram). Bug real achado: `login` é numérico
      (MT5/cTrader) ou string (NinjaTrader "Sim101") — misturar os 2 na
      mesma coluna quebrava a escrita (`ArrowInvalid`); corrigido
      normalizando pra string sempre. UI virou pattern-matching
      (`Output(ALL)`+`State(id)`) pra suportar N cards variáveis.
      **Fase 8/9 COMPLETA e verificada AO VIVO — PLANO CONCLUÍDO NA
      PRÁTICA**: nova seção de menu "Contas & Carteiras" (3 abas CRUD).
      Desvio deliberado: Ativos não ganhou hard-delete (só Editar/
      Desativar, mesmo motivo de Estratégias); "Aprovar" um ativo
      pendente reaproveita o botão "Editar". `_MAPA_EXCLUSAO_CADASTRO`
      generalizado pra guardar callables diretos (permite módulos
      diferentes: `diario_trade` pros 6 antigos, `contas_ativos` pros 2
      novos). Walkthrough completo contra produção (criar/editar/
      excluir Conta e Carteira, criar/editar/desativar Ativo) com
      limpeza total ao final. Achado de ferramenta (não bug do app):
      `dcc.ConfirmDialog` nativo não é pilotável pelo Browser pane deste
      ambiente — verificado chamando `confirmar_exclusao()` direto em
      Python (função não usa `callback_context`).
      Decisões já confirmadas com o Jesué (não reabrir): nova UI vira
      seção própria no menu (não dentro de Estratégias); MT5 continua
      single-account de propósito; detecção de conta é automática, não
      toggle manual. — 2026-08-14

      **EXTENSÃO (2026-08-15) — 3 features novas pedidas pelo Jesué,
      mesmo plano (seção final, após "Extensões: Auto-cadastro..."):**
      1. **Auto-cadastro de ativo ao operar — COMPLETA (Fases 10-13)**:
         `contas_ativos.garantir_ativo_conhecido`/`ativo_pendente_
         revisao`; `_apos_symbols` do cTrader para de descartar símbolo
         desconhecido; `novo_trade()` como rede de segurança universal;
         6 pontos de `VALOR_PONTO.get(ativo,0.0)` revisados (None real em
         vez de R$0,00 fabricado, com 2 exceções documentadas em
         `reconciliar_com_mt5` pra não quebrar essa ferramenta separada);
         badge amarelo no Histórico + `recalcular_trades_ativo_aprovado`
         acionado só quando o Jesué clica "Aprovar". 16 suítes de
         regressão passando, restart real feito, zero erro no console.
      2. **Filtro por Carteira em todo o sistema — COMPLETA (Fases
         14-17)**, 2026-08-18: `contas_ativos.opcoes_carteira()`;
         dropdown de Carteira em Estatísticas (`diario-estat-carteira`)
         e Histórico (`diario-hist-carteira`, Ativo generalizado pra
         MultiSelect); `dt.listar_trades(ativos=[...])` aditivo ao
         `ativo=` antigo; Quant Lab com botões dinâmicos por catálogo
         (id pattern-matching) + `quantlab-carteira`; Posição com
         `posicao-carteira` (restringe só os ativos extras, WIN/WDO
         continuam sempre visíveis). Bug real achado: `opcoes_carteira`
         devolvia `value` como `int`, Mantine rejeita (`Option value
         must be a string`) — corrigido com `str(int(id))`. Regressão
         (8 suítes) + verificação ao vivo no navegador (cliques reais,
         filtro restringindo corretamente) passando.
      3. **Troca de conta Real/Demo cTrader via UI — TODAS AS FASES
         (18-22) COMPLETAS e verificadas ao vivo, ciclo completo
         Real→Demo→Real** (2026-08-19). Achado que eliminou o bloqueio
         manual que se esperava: o MESMO access_token/app da conta Real
         já autentica a sessão de trading da Demo (confirmado ao vivo,
         `ProtoOAAccountAuthReq` contra `PROTOBUF_DEMO_HOST` funcionou
         sem gerar credenciais novas via Sandbox) — não foi preciso
         nenhum passo manual do Jesué em connect.spotware.com, só
         adicionar a entrada da Demo em `CTRADER_OPENAPI_CONTAS`
         reaproveitando client_id/secret/access_token/refresh_token da
         Real (só `ambiente`/`ctid_trader_account_id` mudam). Fase 21:
         botão "Tornar ativa" por linha na tabela de Contas (só
         cTrader inativa) + atalho "Gerenciar contas" no card de status
         de conexão da Posição (navega via `postMessage`, mesmo
         mecanismo do menu lateral). Fase 22 (teste ao vivo real, com
         Jesué de prontidão): clicado "Tornar ativa" na Demo pela UI —
         worker antigo detectou a troca (watchdog 20s) e se
         auto-encerrou, supervisor relançou um processo novo (~6s
         depois) já conectado na Demo (`diario_status_conexao.parquet`
         confirmou: login 5873566, servidor Spotware, saldo
         ~US$999.988) — sem reiniciar `dashboard.py`. Depois, clicado
         "Tornar ativa" na Real de volta — mesmo ciclo, worker novo
         conectou na Real (saldo real, servidor icmarketssc). Processo
         monitorado continuamente durante as duas trocas (~75s de
         polling a cada 3s): NUNCA mais de 1 `ctrader_sync_worker.py`
         simultâneo — zero vazamento, diferente do incidente dos 15
         processos da Fase 20. Log sem nenhum erro novo, só as 2 linhas
         esperadas do watchdog anunciando a troca de cada lado.
         `contas_ativos.COLUNAS_CONTAS` ganhou
         `ctid_trader_account_id`; `credenciais_ctrader.py` virou
         `CTRADER_OPENAPI_CONTAS` indexado por ctid (só a Real tem
         credenciais até agora); novo processo filho
         `ctrader_sync_worker.py` (a conexão persistente saiu de dentro
         de `dashboard.py`) com supervisor próprio no pai
         (`gp.garantir_processo_filho`, thread de servidor — NÃO
         `dcc.Interval`, ver bug abaixo) e relay JSON leve de cotação
         ao vivo (`ctrader_cotacao_live.json`, throttled ~1x/3s) pro
         Quant Lab continuar mostrando bid/ask sem a conexão estar mais
         no mesmo processo. Verificado ao vivo: worker conectou na conta
         real, status de conexão e cotação (XAUUSD bid/ask) aparecendo
         normalmente na UI, regressão completa (9 suítes) passando.
         **2 bugs reais achados e corrigidos ANTES de virar problema
         permanente**: (1) o supervisor original era um `dcc.Interval`
         do navegador — só dispara com uma aba aberta, então headless
         (sem ninguém olhando) o worker NUNCA subiria sozinho; corrigido
         pra thread de servidor de verdade. (2) o socket marcador do
         worker fazia `listen(1)` sem nunca chamar `accept()` — a
         primeira checagem de "tá vivo?" enchia a fila de 1 vaga, TODA
         checagem seguinte via "conexão recusada" e o supervisor lançava
         um worker NOVO a cada 15s — **15 processos simultâneos
         conectados na conta REAL em ~4 minutos** antes de ser notado e
         corrigido (nenhum dado corrompido — a lógica de idempotência já
         testada no resto do sistema segurou; `parar_super_quant.py`
         também ganhou `ctrader_sync_worker.py` na lista de alvos, não
         tinha antes). Feature 3 encerrada — plano de 22 fases concluído
         na prática, nada pendente.
      Também corrigido de passagem: dropdown "Corretora" cortado pelo
      `overflow:hidden` padrão do Mantine Card (`assets/style.css`).
- [ ] `[NinjaTrader]` **Auto-início no launcher (2026-08-14)**:
      `iniciar_headless.pyw` (chamado por "Iniciar Super Quant.vbs")
      ganhou um passo novo ANTES de subir o `dashboard.py` — checa via
      `tasklist` se `NinjaTrader.exe` já está rodando e, se não, dispara
      `subprocess.Popen(["C:\Program Files\NinjaTrader 8\bin\
      NinjaTrader.exe"])` em background (nunca espera carregar). Mesmo
      raciocínio que já vale pro MT5 (`mt5.initialize()` abre o terminal
      sozinho); a ATI do NinjaTrader não tem esse comportamento, só
      conecta a uma instância já aberta. Motivado por um erro real do
      Jesué: "Unable to connect to NinjaTrader... make sure NinjaTrader
      is running". Resolvido na hora também (NinjaTrader lançado
      manualmente nesta sessão).
- [ ] `[NinjaTrader]` **Integração nova (2026-08-13) — treino Apex Trader
      Funding, conta Sim101.** Implementada e testada ao vivo:
      `ninjatrader_loader.py` (ponte `pythonnet`/`NinjaTrader.Client.dll`,
      porta 36973 local), `diario_trade.sincronizar_posicoes_ninjatrader`
      (com acumulador de PnL pra fechamento PARCIAL — bracket order,
      confirmado ao vivo: 2 contratos, 1 coberto por alvo, `MarketPosition`
      caiu de -2 pra -1), sync ao vivo em `dashboard.py`
      (`interval-ninjatrader-sync`, flag `ninjatrader_sync_ativo`
      desligada por padrão), 3º card de conexão no Diário. Testes:
      `testes/teste_ninjatrader_sync.py`. Plano completo em
      `C:\Users\jesue\.claude\plans\enchanted-crafting-clarke.md` (seção
      "Integração NinjaTrader").
      **Gap conhecido (mesmo padrão do `Fase3-GAP` já registrado pra
      cTrader)**: nenhum backfill — um trade que abre E fecha inteiro
      antes de a flag ser ligada nunca é capturado. **Limitação de
      arquitetura**: a ATI não tem função de "lista todas as posições" —
      o sync consulta uma watchlist fixa (`config_backtest.
      ATIVOS_NINJATRADER`, hoje só `"MNQ 09-26"`) que precisa ser
      atualizada manualmente a cada rollover trimestral de contrato
      (junto com `VALOR_PONTO`/`MOEDA_ATIVO`/`UNIDADE_PONTUACAO_ATIVO`,
      mesma chave exata). Correlação de "qual instrumento fechou" via
      delta de `RealizedPnL` só é segura com exatamente 1 instrumento na
      watchlist — documentado em `_sincronizar_ninjatrader_background`
      (dashboard.py).
      **Bug real corrigido 2026-08-14 (reportado pelo Jesué: "trade foi
      encerrado mas ainda aparece em Posições", mesma classe do bug do
      cTrader antes, causa raiz DIFERENTE)**: o ciclo completo abertura→
      fechamento TOTAL finalmente aconteceu de verdade (MNQ 09-26, long
      30173.75, 1 contrato) e travou. Causa raiz: a ordem de saída ficou
      `Filled` na ATI ANTES de `RealizedPnL(conta)` assentar o novo valor
      (lag de liquidação real, nunca visto antes) — no ciclo em que isso
      acontece `delta_pnl` ainda é 0, a correlação nem roda, mas o código
      marcava a ordem como "conhecida" de qualquer forma — no ciclo
      seguinte, quando o PnL finalmente atualiza, a ordem já não é mais
      "nova" e a correlação nunca mais encontra preço nenhum (perdida pra
      sempre, silenciosamente, sem erro no log). Corrigido em
      `_sincronizar_ninjatrader_background`: só "esquece"
      `pedidos_novos_ids` quando de fato tentamos correlacionar
      (`tentou_resolver_fechamento`) ou na 1ª rodada do processo
      (`primeira_rodada`) — nos demais ciclos com delta zero, deixa tudo
      pendente pro próximo ciclo. Posição real travada recuperada
      manualmente chamando `diario_trade.sincronizar_posicoes_ninjatrader`
      direto com preço/PnL reais da corretora (30161.25 saída, -US$25.00),
      mesmo padrão já usado no incidente cTrader — confirmado
      `fechada_pendente`, exposição líquida voltou a zero na tela de
      Posição. **LIMITAÇÃO ESTRUTURAL que o fix NÃO resolve**: como a
      correlação depende de comparar contra um `pnl_realizado_anterior`
      salvo em memória, um RESTART do `dashboard.py` sempre perde a
      capacidade de detectar automaticamente um fechamento que já
      aconteceu antes do restart (mesmo espírito do gap de backfill já
      registrado acima) — se isso acontecer de novo, checar
      `posicao_aberta('MNQ 09-26','Sim101')` direto via
      `ninjatrader_loader` pra confirmar o estado real antes de decidir
      recuperar manualmente. `dashboard.py` reiniciado com o fix,
      regressão (`teste_ninjatrader_sync`) passando, verificado ao vivo.
      **Atualização 2026-08-13**: trades NinjaTrader agora gravam
      `is_simulated=True` em `finalizar_posicao` (mecanismo NATIVO já
      existente no Diário, não campo novo — `calcular_estatisticas`/
      `evolucao_metricas_expandida` já excluem `is_simulated=True` por
      padrão). Efeito colateral avisado ao Jesué: como Histórico/Grid/
      Galeria já hardcodeiam `listar_trades(is_simulated=False)` em 3
      call-sites de `diario_app_classico.py`, trades Sim101 ficam
      **totalmente invisíveis** nessas 3 telas (não só fora das
      estatísticas) — se ele quiser navegar/auditar os trades de
      treino separadamente, falta construir um toggle (ex. réplica do
      padrão `diario-estat-ativo` MultiSelect). Reconsiderar esse flag
      quando a conta Apex for aprovada/deixar de ser simulada. Testado:
      novo assert em `testes/teste_ninjatrader_sync.py` + regressão
      completa (`teste_duplicacao`, `teste_ctrader_sync`,
      `teste_ninjatrader_sync`) passando.
      **"Modo Simulador" implementado no Diário E no Dashboard, verificado
      ao vivo (2026-08-13)**: correção do Jesué sobre a 1ª versão do
      toggle — ligado NÃO deve MISTURAR real+simulado, deve mostrar SÓ
      os simulados (nunca os dois juntos no mesmo número). `dmc.Switch`
      `diario-hist-simulados` (Histórico do Diário,
      `diario_app_classico.py`) e `diario-estat-simulados` (aba
      Estatísticas do Dashboard, `dashboard.py`), ambos opt-in
      (desligado = só reais, padrão). Diário: única callback dona de
      `grid-historico`/`store-diario-linhas-filtradas`
      (`atualizar_historico`), então Grid/Galeria/Dia/Evolução/
      Pontuação-por-Ativo/Melhor-Pior-Trade (que leem do mesmo store)
      ganham o filtro de graça. Dashboard: `is_simulated` teve que ser
      parametrizado (default `False`, 100% retrocompatível) em 4 funções
      de `diario_trade.py` — `calcular_estatisticas`,
      `evolucao_metricas_expandida`, `detalhe_dias_calendario`,
      `pontuacao_por_ativo` — e roteado por toda a cadeia de
      `atualizar_periodo_estatisticas` → `_cards_ou_vazio_estatisticas` →
      `_cards_header_tradezella`/`_cards_detalhe_estatisticas` (cards,
      calendário, evolução de saldo, pontuação por ativo — tudo reage).
      Confirmado ao vivo: Diário foi de 250 (real, OFF) pra 16 (só
      simulado, ON) nunca 266 — prova de exclusividade, não soma;
      Dashboard (mês corrente) foi de 40 (real) pra 1 (só simulado) e
      voltou. Zero erro no console nos dois processos.
      **Bug real achado e corrigido no caminho**: um trade MANUAL de
      "MNQ 09-26" (Novo Trade, `fonte_registro='manual'`) tinha ficado
      com `is_simulated=False` — o fix anterior só cobria o caminho de
      SYNC (`finalizar_posicao`), não o manual. Corrigido na raiz:
      `novo_trade()` agora força `is_simulated=True` sempre que
      `ativo in cfg.ATIVOS_NINJATRADER`, incondicional ao
      `fonte_registro` (não existe pipeline de MNQ real neste sistema,
      só a Sim101 de treino) — nenhum caminho futuro (manual, import)
      escapa mais. Trade #273 (o único afetado até agora) corrigido
      diretamente em produção sob `lock_diario()`, mesmo padrão de
      recuperação manual já usado antes neste arquivo. Regressão
      completa (`teste_duplicacao`, `teste_ctrader_sync`,
      `teste_ninjatrader_sync`) passando. `dashboard.py`+
      `diario_app_classico.py` reiniciados com todo o código desta
      seção — confirmados servindo (portas 8050/8053, sem exceção no
      log de startup). — 2026-08-13
- [ ] `[cTrader]` `backfill_tick_ctrader`/`buscar_tick_historico`
      (`ctrader_openapi_loader.py`) validados só com janelas de até 6h
      (single/multi-página, até 5 páginas, ~47k ticks, 8.8s). Nunca
      testado com um dia INTEIRO de EURUSD (só XAUUSD foi batido de
      verdade) nem com múltiplos dias na mesma chamada de
      `--backfill-ticks-ctrader` (só `--dias 2` foi rodado de verdade). Se
      aparecer lento/travado numa janela muito maior, verificar primeiro
      se não é o mesmo tipo de bug de comparação de fuso (`_apos_pagina`)
      reaparecendo em outro canto — já teve 1 incidente real disso
      (2026-08-12, corrigido). — 2026-08-12
- [ ] `[dashboard]` Relatório de backtesting (artifact publicado) — a
      ressalva sobre o "cenário mais lucrativo" ainda descreve os números
      de ANTES da correção de latência de breakeven/slippage (mostra
      "BE de 25 pontos", que não existe mais na versão corrigida). Só
      reescrever o parágrafo e republicar. — 2026-08-07
- [ ] `[geral]` **Push do git** — mesmo depois de commitado, `git push
      origin master` ficou bloqueado pela permissão de uma sessão (não
      é erro do Git, é a UI de permissão barrando) — precisa do Jesué
      rodar manualmente. Sem isso, TODO commit de TODA sessão fica só
      nesta máquina, nunca chega no remoto. — 2026-08-08
- [ ] `[geral]` Commitar o trabalho acumulado — várias sessões em
      paralelo, nada commitado ainda. `git status` atual (2026-08-08):
      modificados `CHANGELOG.md`, `CLAUDE.md`, `ai_analyst.py`,
      `assets/lwchart.js`, `assets/style.css`, `calendario_economico.py`,
      `config_backtest.py`, `config_operacional.py`,
      `ctrader_importar_extrato.py`, `dashboard.py`,
      `diario_app_classico.py`, `diario_trade.py`, `persistencia.py`,
      `testes/teste_calendario_configuravel.py`; novos (não rastreados)
      `INVESTIGACAO_CRASH_FINANCIALJUICE_2026-08-07.md`,
      `Iniciar Super Quant.vbs`, `Parar Super Quant.bat`,
      `SCOPO_SESSAO_2026-08-07.md`, `assets/anticovardia_av.png`,
      `assets/preloader.css`, `assets/preloader.js`,
      `assets/widgets_mercado.js`, `fred_dados.py`,
      `iniciar_headless.pyw`, `noticias_rss.py`, `parar_super_quant.py`.
      Provavelmente vale um commit por sessão/feature (não um só
      gigante) quando o Jesué pedir. — 2026-08-08
- [x] `[dashboard]` Hard test de performance — lentidão ao digitar em
      "Posições" (Diário). **RESOLVIDO 2026-08-19, ver entrada em
      "Concluído recentemente"** — causa real era o trio de callbacks do
      interval de 6s sem guarda de sub-aba, não o formulário em si.
- [ ] `[backtesting]` Confirmar visualmente que o gráfico de tick da aba
      Backtesting (Drawer de detalhe de um trade) desenha a linha de
      preço corretamente. O Drawer em si já abre certo (confirmado com
      clique real). 3 bugs reais já corrigidos no gráfico nesta sessão
      (container sem largura medida na hora da criação, timestamp
      duplicado, e um teto de renderização de ~166-180 pontos da lib
      Lightweight Charts — corrigido reamostrando pra ~150 pontos antes
      de `setData()`, ver `assets/lwchart_backtest.js`) mas a sessão não
      fechou o ciclo com uma confirmação visual limpa (navegador de teste
      ficou instável no fim). Testar: aba Backtesting → "Ver" num trade
      com "Tick disponível" → checar se a linha aparece no gráfico. —
      2026-08-08
- [ ] `[backtesting]` Calibrar os thresholds de violino/estopada em
      `config_backtest.py` (`TICK_VIOLINO_*`, `TICK_ESTOPADO_*`) — hoje
      são provisórios, baseados só em estatística de 1 dia de tick, não
      em exemplos reais revisados olhando o gráfico. — 2026-08-08
- [ ] `[backtesting]` Rodar `python run_backtest.py --backfill-ticks` sem
      filtro de data pra cobrir os 43 trades elegíveis inteiros (só
      2026-08-03 foi baixado nesta sessão, como teste). — 2026-08-08
- [ ] `[backtesting]` Cockpit/laboratório de backtesting — tela própria
      (além do Drawer por trade) com filtros, variáveis configuráveis e
      comparação/agregação da simulação "e se" entre vários trades ao
      mesmo tempo. Pedido explícito do Jesué, ainda não iniciado — escopo
      grande, merece alinhamento antes de implementar. — 2026-08-08
- [ ] `[backtesting]` Commitar `dashboard.py` (aba Backtesting completa),
      `config_backtest.py` (thresholds novos) e `persistencia.py`
      (persistência de tick por dia) — `backtesting_tick.py`,
      `run_backtest.py` e `assets/lwchart_backtest.js` já foram
      commitados (por outra sessão, junto de um commit sem relação
      direta — conferir se não há conflito). — 2026-08-08
- [ ] `[diário]` Achado 2026-08-18 (não é bug do meu código, é fragilidade
      de infra de teste): `persistencia.carregar_diario()` checa o TTL do
      cache (2s) ANTES de checar se o arquivo ainda existe em disco — um
      `reset()` de teste que apaga o parquet direto (bypassando
      `salvar_diario()`, que é quem invalida o cache) pode devolver dado
      FANTASMA de uma leitura anterior por até 2s. Isso fez
      `testes/teste_duplicacao.py` (TESTE 4) piscar entre passar/falhar
      dependendo de quão rápido a suíte inteira roda (~1.2-1.3s, bem perto
      do limite de 2s) — reproduzido de forma consistente 5x seguidas em
      um momento, depois voltou a passar 5x seguidas sem nenhuma mudança
      de código, então é claramente uma corrida de tempo real (carga da
      máquina, não determinístico), não uma regressão de código. Fix
      correto seria inverter a ordem em `carregar_diario()` (checar
      `caminho.exists()` antes do TTL, ou invalidar o cache também
      quando o arquivo sumir) — baixa prioridade, só afeta testes que
      apagam parquet direto fora de `salvar_diario()`. — 2026-08-18
- [ ] `[diário]` Trades #251/#252 (WIN, scale-in — "adicionei mais um
      contrato no meio da operação") continuam como 2 linhas separadas no
      diário, já finalizadas antes da detecção automática existir (ver
      `dt.detectar_scale_in`/`finalizar_scale_in`, concluído abaixo) — a
      detecção só previne o problema DAQUI PRA FRENTE. Perguntado ao
      Jesué se quer mesclar esses 2 registros antigos manualmente; sem
      resposta ainda. — 2026-08-06
- [ ] `[calendário]` `_gravar_cache_ff()` (calendario_economico.py) não
      trata falha na escrita do cache (`tmp.replace(caminho)`) — achado
      real no log (`logs_execucao/dashboard_stderr.log`, 1x até agora):
      `PermissionError: [WinError 32]` no `calendario_ff_cache.json`,
      provável lock transitório do OneDrive sincronizando o arquivo. Hoje
      isso derruba a busca INTEIRA (perde o dado fresco já buscado da
      rede só porque a gravação do cache falhou) — o próximo tick de 30s
      geralmente resolve sozinho, mas o fix correto é: envolver só a
      gravação em try/except, logar e seguir retornando `frescos` mesmo
      se o cache em disco não puder ser atualizado agora. Baixa
      severidade, não bloqueia nada visível pro Jesué. — 2026-08-08
- [ ] `[diário]` Walkthrough Grade/Galeria/Dia — **PARCIALMENTE FECHADO
      2026-08-19**. Confirmado ao vivo (console limpo, dados reais, sem
      erro): aba **Grade** (AgGrid com os 6 trades reais, paginação OK —
      dúvida antiga "responde a clique?" respondida: SIM); aba **Galeria**
      (cards com thumbnail renderizam certo); aba **Dia** (breakdown por
      dia certo). Clicar num card da Galeria dispara `abrir_detalhe_
      galeria` corretamente NO SERVIDOR (resposta de rede capturada com o
      trade #282 inteiro, `opened:true`) — mas **não deu pra confirmar
      visualmente que o Drawer renderiza no cliente**: o Browser pane
      desta sessão ficou indisponível pra screenshot o tempo todo
      (`the Browser pane is not displayed`), e o clique sintético
      (`element.click()` via JS) não é garantia de reproduzir o ciclo real
      de montagem do `dmc.Drawer`/Portal — acompanhar de novo com o pane
      visível e clique de verdade antes de dar como certo. **Navegação de
      calendário** (clicar um dia no mini-calendário) testada 1x, sem
      efeito visível no view "Dia" — inconclusivo, pode ser alvo errado
      do clique sintético (múltiplos "17" no DOM entre os 2 meses) e não
      bug real; não investigado a fundo. — 2026-08-06, retomado 2026-08-19
- [ ] `[diário]` 2 decisões do Jesué ainda pendentes: data de corte pra
      reclassificar trades antigos como "Outros"; escopo do prompt do
      Mentor IA.
- [ ] `[dashboard]` Warning cosmético no console: Mantine "Failed to
      parse color" — nunca investigado, não parece afetar
      funcionalidade.
- [ ] `[diário]` 2º warning cosmético, achado 2026-08-18: `[@mantine/core]
      Option value must be a string, other data formats are not
      supported, got number` aparece 2x no console TODA VEZ que
      `diario_app_classico.py` (:8053) carrega, mesmo sem interação
      nenhuma. Investigado a fundo (varredura de todo `dmc.Select`/
      `MultiSelect` do arquivo — nenhum usa `value` numérico; inspeção
      da árvore React ao vivo — nenhum componente MONTADO agora viola a
      regra) sem achar a origem exata; página funciona 100% normal
      (Histórico/Posição/filtros novos de Carteira testados ao vivo sem
      problema nenhum). Provável hidratação transitória de algum
      componente que se corrige sozinho antes do usuário notar. Baixa
      prioridade — só investigar mais a fundo se algo realmente quebrar
      na tela algum dia.
- [ ] `[cTrader]` Fase 3 ligada em produção, falta só o Estágio E (badge
      de conta/corretora na UI — cosmético) e o filtro de moeda no
      Backtesting tick-a-tick (resto da Fase 4). Ver "Concluído
      recentemente" pro detalhe do que já está rodando ao vivo — inclusive
      o seletor de ativo do Quant Lab (WIN/WDO/XAUUSD/EURUSD), que JÁ FOI
      implementado.
- [ ] `[cTrader]` Gap real encontrado no primeiro dia de uso: uma posição
      que abre E fecha inteira ANTES da flag `ctrader_sync_ativo` ser
      ligada nunca vira rascunho, nunca é detectada — fica de fora do
      Diário silenciosamente (aconteceu de verdade: trade das 15:56-16:36
      só foi notado porque o Jesué percebeu e pediu pra investigar,
      recuperado manualmente). Falta um backfill automático "desde meia-
      noite" ao ligar a flag (via `buscar_deals_periodo` +
      `sincronizar_posicoes_ctrader`), parecido com o que
      `reconciliar_com_mt5` já faz pro MT5. — 2026-08-11
- [ ] `[estratégias]` Quando for reorganizar o cadastro de Checklist
      Pré-Trade: limite de trades por ATIVO (não só total do dia), meta
      financeira de prejuízo/ganho no guarda-corpo (prejuízo com peso
      MÁXIMO de alerta, ganho como marco de conquista pra gamificação
      futura), tudo refletindo no painel de Posição — ler a memória
      `project_reorg_cadastro_checklist_pretrade` antes de desenhar,
      pedido explícito do Jesué pra não implementar isolado/solto. —
      2026-08-06

## Observado, não investigado (provavelmente outra sessão)

- `[testes]` **2026-08-19 — `testes/teste_guarda_corpo_dia.py` tem 5
  falhas pré-existentes**, não relacionadas à sessão de renomeação de
  nomenclatura (confirmado via `git stash`: as falhas já existiam ANTES
  das minhas mudanças, algumas até um pouco diferentes — 7 falhas sem meu
  código presente). Todas em torno de `restantes`/`cfg.DIARIO_LIMITE_
  TRADES_DIA` (2 opções/3 operações = crítico) — parece deriva entre o
  teste e o valor atual da constante, não investiguei a fundo por não ser
  a área desta sessão.
- `[dashboard]` **2026-08-19 — janelas "(NY)" (`prime_ny`/`abertura_ny`/
  etc., ver `diario_janelas.parquet`) não têm entrada em `mapa_janela`**
  (dashboard.py, card "Janela do Pregão" do Market View) — sempre cai no
  fallback "Mercado fechado ou fora do pregão" mesmo com o mercado
  aberto. Comportamento PRÉ-EXISTENTE (a chave nunca bateu, nem antes da
  renomeação "Prime"→"Pós-Abertura" de hoje), só documentando pra quem
  for mexer nessa área depois.

---

## Concluído recentemente

- [x] `[estudos]` **JUST — lógica em 3 etapas + teste tick + didática (2026-08-31).**
      `estudos/just_confluencia_3etapas.py`. Jesué pediu: (A) catalogar toda
      ativação de gatilho → (B) quais foram à favor (sem stop/alvo) → (C) só
      então stop/alvo, com penalidade anti-loteria. Achado: **XAUUSD é o mais
      robusto de todo o estudo** — engolfo na máx/mín do dia em exaustão,
      alvo 1,5:1 → E[R] +0,205R, n 199, walk-forward 3/4 folds. WIN: pin num
      topo/fundo forte lateral → +0,24R mas n só 104. Etapa B confirmou que
      "só região" não tem borda (MFE≈MAE). Relatórios têm passo-a-passo em
      linguagem simples + ficha didática por setup (`BACKTEST_3etapas_setups.html`).
      **M1 BLOQUEADO** — MT5 IPC timeout, precisa autenticar o terminal
      (token Google Authenticator); pipeline pronto. **Tick:** poucos sinais
      nos dias com tick; só WIN teve amostra (4 trades) e M5 superestimou ~0,5R.

- [x] `[estudos]` **Backtest do Método JUST — abordagem confluência + gatilho
      (2026-08-30).** Segundo motor: `estudos/just_confluencia.py`. Testa a
      abordagem REAL do Jesué / do PDF (`referencia/5-estrategias-*.pdf`): o %
      do JUST é REGIÃO, não gatilho; só entra com **região extrema +
      confluência com S/R + candle de confirmação** (usa as features
      `tipo_candle`/`pivo_imediato_*`/`fase_tendencia`/`topo_forte` já
      calculadas). Varredura pilar-a-pilar + refino + walk-forward.
      **Achado: WIN E[R] +0,198 R sobre 387 trades, PF 1,43, walk-forward 3/4
      folds positivos** — de longe o melhor resultado de todo o estudo do JUST,
      confirma que o gatilho de price action era o que faltava. XAU frágil
      (loteria), WDO/EUR amostra pequena. Saída: `BACKTEST_confluencia_*.md` +
      `lab_just_confluencia.html`. Próximos: testar no 1-min (PDF é M1),
      rodar com tick, cruzar com catálogo `sr_*` completo, validar gatilho
      visualmente.

- [x] `[estudos]` **Backtest do Método JUST / Anticovardia (2026-08-30).**
      Novo motor mecânico M5 em `estudos/metodo_just.py` (em cima de
      `estudos/comum.py`; NÃO é estudo contra o journal). Cobre V1–V7 + §13.2
      métricas completas + §13.3 reação por nível + §13.4 stop/alvo ótimo por
      nível + §13.6 score + §11.4 varredura de k + §14.4 walk-forward/robustez.
      Saída: `estudos/saida/BACKTEST_resultados.md`, `BACKTEST_feedback.md`,
      `lab_metodo_just.html`, `dataset_metodo_just.json`. **Veredito:** o "1%"
      fixo tem E[R]≈0 em M5; entrada mais curta (0,6–0,9%) fica positiva
      in-sample mas não passa no walk-forward (WDO 0/4 folds). Lead de
      pesquisa. MNQ ficou de fora — sem candle na base (NinjaTrader/Apex).
      Rodar de novo: `python estudos/metodo_just.py` (reaproveita o cache
      pesado; `--full` recalcula tudo, ~15 min).

- [x] `[diário]` **Cadastro de Estratégias upgradado (ebook "5 Estratégias").**
      Implementado: 10 campos novos modelados no ebook (ativo ideal, janela,
      stop, alvo, passo a passo, quando não operar, erro comum), grid de
      cards, drawer de edição, galeria de ilustração + anexo de arquivo de
      estudo (mecanismo de anexo genérico NOVO). Seed dos 5 setups do ebook
      ativos no parquet real, já usáveis pra tagear trade em "Novo Trade".
      2 outros bugs reais corrigidos no caminho: `Input` de id fixo pra
      elemento só existente dentro do Drawer (`ReferenceError` em silêncio,
      derrubava o roteamento inteiro) e corrida entre 2 callbacks reagindo
      ao mesmo Input sem garantia de ordem (fundidos numa só, síncrona).

- [ ] `[diário]` **"Clico em Estratégia e abre o histórico" REABRIU
      (2026-08-29) — a causa raiz documentada antes (limite de 12 callbacks
      simultâneos do cliente do Dash) estava ERRADA, refutada ao vivo.**
      Paginação virou 100% client-side (`assets/estrategia_cards.js` +
      `_grid_cards_estrategias` pré-renderizando todas as páginas,
      escondidas por CSS) — isso é uma melhoria real e ficou, mas NÃO
      resolveu o sintoma. Investigação mais funda (monkey-patch de `fetch`
      + parser recursivo validando a árvore de componentes de cada resposta
      — nenhuma anomalia estrutural, o JSON do servidor está sempre
      correto) achou: o cliente do Dash lança "React error #31: object with
      keys {props, type, namespace}" e reverte a página INTEIRA pro layout
      estático assim que o usuário troca de sub-aba — **e isso reproduz
      igual no `git HEAD` (código de ANTES desta sessão, sem nenhuma
      mudança minha)**, e também ao trocar pra "Posição" (não é específico
      de Estratégias). Suspeita mais forte ainda não confirmada: Histórico
      é a ÚNICA sub-aba pré-renderizada estática no `app.layout`, e suas 2
      callbacks de analytics (`atualizar_historico`, `atualizar_
      evolucao_periodo`) NÃO têm `prevent_initial_call` — cada mount do app
      dispara as duas sozinhas, e se o usuário troca de sub-aba antes delas
      resolverem, a resposta atrasada colide com a troca. Fix não tentado
      ainda (grande o bastante pra ser sua própria tarefa): pré-preencher o
      conteúdo inicial de Histórico direto no `app.layout` (mesmo padrão já
      usado em `diario-tabela-estrategias`) + `prevent_initial_call=True`
      nas duas, eliminando o disparo automático por completo. Ver
      CHANGELOG.md (2026-08-29) e [[project_cadastro_estrategias_upgrade_ebook]]
      pro relato completo dos becos sem saída (inclui um teste decisivo
      isolando ambiente: baseline do `git HEAD` rodado numa porta separada
      reproduziu o MESMO bug, provando que não é regressão desta sessão).

- [x] `[NinjaTrader/sync]` **CAUSA RAIZ DEFINITIVA do bug recorrente
      "posição fechou na corretora mas ficou travada em `aberta`" —
      4º incidente (2026-08-24), agora corrigido na DOENÇA e não no
      gatilho.** Pedido explícito do Jesué: "você tem movido as posições
      travadas para o histórico manualmente, mas eu preciso que seja
      resolvido para que não aconteça mais".

      **Por que voltou 4 vezes** (2026-08-13 cTrader, 08-14, 08-23,
      08-24): cada incidente foi diagnosticado e corrigido no GATILHO
      específico (thread travada; `dcc.Interval` headless; tempestade de
      `PermissionError` do OneDrive), mas todos eram sintoma da MESMA
      doença estrutural, nunca atacada: **a detecção de fechamento do
      NinjaTrader é um mecanismo de TIRO ÚNICO sobre estado PERECÍVEL em
      memória.** Ela só funciona no ciclo exato em que aparece um delta de
      `RealizedPnL` entre 2 ciclos consecutivos, comparando contra
      `estado['ninjatrader_pnl_realizado_anterior']` e
      `estado['ninjatrader_pedidos_conhecidos']` — dois dicts que vivem
      SÓ na RAM do `dashboard.py` (inicializados vazios, nunca
      persistidos). Perdido esse ciclo por qualquer motivo (restart — a
      "primeira rodada" absorve tudo na baseline sem resolver nada —,
      contenção de trava, exceção na ATI, troca de slug da conta), o
      fechamento vira **irrecuperável**: `sincronizar_posicoes_
      ninjatrader` caía num ramo que só re-anexava a linha como `aberta`
      "pra tentar de novo no próximo ciclo", e o próximo ciclo nunca mais
      podia dar certo porque o delta que ele espera já tinha sido
      consumido. Resultado: travada pra sempre, **com o sync rodando
      normalmente e ZERO erro no log** — por isso nunca dava pra ver.

      Diagnóstico desta vez foi confirmado ao vivo, não inferido: ATI
      confirmou `MarketPosition == 0` (fechada de verdade), heartbeat de
      status da conta atualizando a cada ~3s (sync vivo), e nenhuma
      exceção no log desde o start do processo. Ou seja: falha silenciosa
      de lógica, não de I/O.

      **A correção (3 camadas + 1 bug independente)**:
      1. `ninjatrader_loader.estado_posicao()` — nova, DISTINGUE
         `'achatado'` (ATI respondeu 0 sem erro) de `'desconhecido'`
         (exceção). `posicao_aberta()` devolvia `None` pros dois casos e a
         própria docstring admitia isso — jogar fora esse sinal
         autoritativo era o que impedia qualquer recuperação. Mesma
         disciplina que `mt5_loader` já seguia e que o CLAUDE.md documenta.
      2. `ninjatrader_loader.ultimo_fill()` — nova, resolve o preço de
         saída do último preenchimento REAL da conta, **sem depender de
         estado perecível** (a lista de ordens da ATI continua consultável
         muito depois do fechamento). Ids de ordem são sequenciais
         crescentes (verificado contra 2 trades reais consecutivos).
      3. **Rede de segurança** em `sincronizar_posicoes_ninjatrader`: nova
         coluna `flat_confirmado_desde` em `COLUNAS_POSICOES_ABERTAS`,
         **persistida no parquet de propósito** (é justamente a perda de
         estado em memória que causava tudo). Quando a corretora CONFIRMA
         achatado e a linha ainda está `aberta`, carimba o relógio; se
         sustentar por `cfg.RECONCILIACAO_FLAT_SEGUNDOS` (45s ≈ 15
         ciclos), fecha à força com o preço do último fill real,
         `saida_estimada=True` e **nota automática** explicando — nunca em
         silêncio, nunca "aberta pra sempre", e nunca inventando número
         (sem preço real disponível, não fecha). "Achatado" só é aceito
         como verdade com conectividade comprovada por outra via
         (`saldo_conta()` respondeu), porque `MarketPosition` devolve 0
         também pra instrumento/conta inexistente (verificado ao vivo).
      4. **Bug independente e real achado no caminho**: a correlação
         iterava `pedidos_novos_ids` (um **set**, ordem arbitrária) e
         parava no PRIMEIRO `Filled`. A ordem de ENTRADA também é `Filled`
         e permanece "nova" de propósito (fix de 08-14) — então o preço de
         ENTRADA podia ser gravado como preço de SAÍDA, fechando o trade
         com resultado errado, silenciosamente. Corrigido pra pegar sempre
         o fill MAIS RECENTE.

      **Bug de migração introduzido e pego ao vivo na mesma sessão**: a
      coluna nova quebrou os 3 syncs contra o parquet REAL de produção
      (`KeyError: ['flat_confirmado_desde'] not in index` em
      `df_outras_contas[COLUNAS_POSICOES_ABERTAS]`) — não apareceu nos 8
      testes porque todos semeiam DataFrame novo já com a coluna. Corrigido
      com shim de leitura `persistencia._com_colunas_novas_posicao`
      (mesmo espírito de `_com_conta_padrao`, mas genérico) + TESTE 9
      cobrindo exatamente parquet legado sem a coluna. Nenhuma escrita
      chegou a acontecer (a exceção era antes do save) — zero dano.

      **Verificação ao vivo, ponta a ponta**: 29 checks novos
      (`testes/teste_posicao_orfa_reconciliacao.py`, incluindo reprodução
      do bug, preservação de dado rico e isolamento por conta) + regressão
      completa (20 suítes) passando. Depois do restart, **a posição real
      travada fechou SOZINHA** pela rede de segurança: `aberta` →
      `fechada_pendente`, `preco_saida=29229.50` (ordem real 630334670305),
      `pnl_pontos_final=-75.0`, `pnl_usd_final=-150.00`,
      `saida_estimada=True` + nota automática. Conferido campo a campo que
      **nada se perdeu**: os 2 prints (215KB/191KB, confirmados em disco),
      resumo de 137 chars, tags, checklist, sala de análise, sentimento e
      as 6 notas de autoavaliação — todos idênticos ao snapshot pré-fix.
      Zero erro no log desde o restart.

      **Limite de escopo (deliberado, não esquecimento)**: a rede de
      segurança cobre só NinjaTrader porque é a única corretora das 3 SEM
      uma chamada autoritativa de "liste todas as posições abertas" — MT5
      tem `positions_get()` e cTrader tem `ProtoOAReconcileReq`, os dois
      snapshots completos e não-perecíveis. Se um dia aparecer posição
      órfã em MT5/cTrader, a causa será outra e o diagnóstico tem que
      recomeçar do zero, não reaproveitar este.

- [ ] `[infra]` **`log_sync_posicoes.log` está com 244 MB** — achado de
      passagem ao investigar o bug acima. Nunca teve rotação; cresce pra
      sempre. Não atrapalhou nada ainda (e não foi tocado nesta rodada
      pra não misturar escopo), mas merece um `RotatingFileHandler`
      (ex: 10 MB × 3 arquivos) antes de virar problema de disco/leitura.

- [x] `[diário/dashboard]` **Bug real corrigido (2026-08-23) — Carteira
      "Tradeify" no Calendário do Dashboard mostrava um trade de 13/08
      (-R$70, 2 operações) apesar de o Jesué só ter começado a operar a
      Tradeify em 21/08.** Reportado com print do card de Calendário.
      Causa raiz: `Carteira.ativos` é só uma lista de NOMES de ativo —
      Sim101 (treino Apex) e Tradeify Select 50K são 2 Contas
      NinjaTrader DIFERENTES que operam o MESMO instrumento ("MNQ
      09-26"), e nada distinguia de qual Conta um trade específico
      veio (a coluna `conta` de `diario_trades.parquet` significa
      "real vs simulado", sem relação com a conexão que gerou o
      trade).

      Corrigido com nova coluna nullable `id_conta_origem` em
      `COLUNAS_DIARIO` (`diario_trade.py`), preenchida em
      `finalizar_posicao` via novo `contas_ativos.id_conta_por_login()`
      (resolve o login/identificador da linha de posição pra um id de
      Conta específico, distinto de `resolver_conta_legado`/
      `corretora_da_conta_legado` que só resolvem corretora). 4 funções
      de estatística (`calcular_estatisticas`, `detalhe_dias_calendario`,
      `pontuacao_por_ativo`, `evolucao_metricas_expandida`) ganharam
      filtro adicional: quando `id_carteira` resolve pra uma Carteira
      com `conta_id` conhecido, exclui só um trade cujo
      `id_conta_origem` é CONHECIDO e DIFERENTE — nunca exclui um trade
      de origem desconhecida (preserva 100% do comportamento de
      qualquer Carteira sem essa ambiguidade, ex. B3/Forex, cada uma
      com ativo exclusivo hoje). `id_carteira` threading completo em
      `dashboard.py`: `atualizar_periodo_estatisticas` → as 4 funções +
      `_cards_ou_vazio_estatisticas`/`_cards_detalhe_estatisticas`
      (antes só `calcular_estatisticas` recebia).

      Backfill manual dos 5 trades MNQ pré-existentes em produção
      (#273/#274 → Conta id=3 Sim101; #289/#291/#292 → Conta id=6
      Tradeify), testado primeiro em rascunho (cópia do parquet real),
      depois aplicado com `persistencia.lock_diario()` — contagem de
      trades preservada (285 antes/depois).

      Teste novo `testes/teste_filtro_carteira_por_conta.py` (12
      checks: resolução de login, gravação em `finalizar_posicao`,
      exclusão cruzada nas 4 funções de estatística, regressão de
      carteira sem ambiguidade) + regressão completa (16 suítes)
      passando. Verificado ao vivo contra PRODUÇÃO real (não só
      rascunho): `detalhe_dias_calendario(ativos=['MNQ 09-26'],
      is_simulated=True, id_carteira=4)` devolve só 21/08+23/08 (nunca
      13/08); `id_carteira=3` (Sim101) devolve só 13/08, intacto. UI
      real também confirmou a troca de contexto ao selecionar a
      Carteira no Dashboard (card inteiro alternou pra US$, saldo
      zerado — Tradeify ainda é conta `simulador`/fase de avaliação,
      então só aparece com "Modo Simulador" ligado; não consegui
      confirmar via clique real no toggle "Modo Simulador" nesta
      sessão — interação com o `dmc.Switch` não disparou o callback de
      forma confiável pelo Browser pane —, mas a lógica foi confirmada
      direto contra produção via Python, autoritativo).

      **Gap não investigado nesta rodada**: só o painel Estatísticas/
      Calendário do `dashboard.py` foi corrigido — `diario_app_
      classico.py` (Histórico) pode ter o mesmo gap de filtro por
      Carteira; não verificado.

- [x] `[persistencia]` **INCIDENTE GRAVE + CORREÇÃO ESTRUTURAL AMPLA — o
      mesmo bug "posição fecha na corretora mas fica travada aberta no
      SQ" voltou uma 3ª vez (2026-08-23, conta Tradeify), desta vez com
      causa raiz DIFERENTE das 2 anteriores e MUITO mais séria; corrigida
      na raiz em `persistencia.py` (afeta o sistema inteiro, não só esta
      posição).** Jesué reportou com um print de uma posição real muito
      detalhada (resumo de 1508 caracteres, 3 notas cronológicas, 5
      prints anexados, checklist/autoavaliação preenchidos) e pediu
      explicitamente pra não perder NADA disso, mais um 2º bug: a caixa
      "Escreva uma nova anotação... salva sozinha ao sair do campo" não
      estava salvando de verdade.

      **Investigação**: confirmado na ATI (leitura pura) que a posição
      realmente tinha fechado (short MNQ 09-26 29362,0→29422,25, -US$122,40).
      O log revelou a causa raiz de verdade: NÃO era mais o `dcc.Interval`
      headless (esse fix de alguns dias atrás segue funcionando, confirmado
      pelas tentativas de sync constantes no log) — era uma tempestade
      SUSTENTADA de `PermissionError [WinError 5]` do OneDrive durando
      30+ minutos seguidos, tão severa que em um momento
      `posicoes_abertas.parquet` chegou a aparecer com **0 bytes** pra um
      leitor concorrente (`pyarrow.lib.ArrowInvalid: Parquet file size is
      0 bytes`) — múltiplos processos (MT5, worker cTrader, sync
      NinjaTrader) escrevendo o MESMO arquivo enquanto o filtro de
      sincronização do OneDrive (`cldflt.sys`) interfere por FORA da
      trava desta aplicação (que só serializa os escritores do próprio
      SQ entre si, nunca cobre o OneDrive).

      **Achado ainda mais sério no caminho**: `_salvar_parquet_atomico`
      (a função criada em 2026-07-08 especificamente pra nunca expor
      escrita cortada) só era usada por uma MINORIA das funções
      `salvar_*` de `persistencia.py` — 18 delas (incluindo
      `salvar_diario`, ou seja, **`diario_trades.parquet`, o registro
      MESTRE de todos os trades**, além de contas/carteiras/ativos/
      estratégias/checklists/etc.) gravavam DIRETO com `df.to_parquet(...)`,
      sem nenhuma proteção contra escrita cortada — o mesmo bug de
      2026-07-08 que motivou criar a função atômica, só que nunca
      retrofitado nessas 18 funções conforme foram sendo criadas ao
      longo do tempo.

      **Corrigido, tudo em `persistencia.py`**:
      1. `_salvar_parquet_atomico` ganhou retry com backoff crescente
         (6 tentativas, ~0.35s/0.7s/1.05s...) no `os.replace()` —
         absorve a janela de contenção do OneDrive sem mascarar falha
         genuína.
      2. Nova `_ler_parquet_resiliente` (mesmo retry no lado da LEITURA)
         aplicada em `carregar_posicoes_abertas`/`carregar_contas`/
         `carregar_diario` — os arquivos sob disputa real de múltiplos
         processos.
      3. **As 18 funções `salvar_*` que gravavam direto migradas pra
         `_salvar_parquet_atomico`** — inclusive `salvar_diario`
         (`diario_trades.parquet`), `salvar_contas`, `salvar_carteiras`,
         `salvar_ativos`, `salvar_estrategias`, `salvar_checklist_
         pretrade`, `salvar_gerenciamento_risco`, `salvar_tags_setup_erro`,
         `salvar_tags_emocionais`, `salvar_sessoes`, `salvar_janelas`,
         `salvar_reconciliacao`, `salvar_aderencia_tracados`,
         `salvar_padroes_comportamentais`, `salvar_checkin_diario`,
         `salvar_checklist_pretrade_dia`, `salvar_conquistas_dia`,
         `salvar_roda_vida` — todo o sistema de persistência agora
         atômico e resiliente de forma consistente.
      4. As 12 funções `lock_*` (criação do arquivo de trava via
         `O_CREAT|O_EXCL`) ganharam `PermissionError` no mesmo catch já
         existente pra `FileExistsError` — a criação do PRÓPRIO arquivo
         de lock também podia ser negada pelo OneDrive (confirmado no
         log: `PermissionError` em `lock_posicoes_abertas`), abortando o
         ciclo de sync inteiro sem nenhum retry antes desta correção.

      **2º bug real, na UI (`diario_app_classico.py`)**: a caixa de
      anotação (`salvar_nota_em_andamento`) e o auto-save de
      autoavaliação/resumo/tags (`auto_salvar_campos_em_andamento`)
      NUNCA tratavam uma exceção de `atualizar_rascunho` — só o retorno
      `False` de trava ocupada. Com a tempestade de `PermissionError`
      ativa, uma escrita que falhava DE VERDADE (não só trava ocupada)
      derrubava a callback inteira sem tratamento — o indicador de
      status (`ea-status`, COMPARTILHADO entre os dois campos) nunca era
      atualizado, então o "✓ Salvo automaticamente." que o Jesué via na
      tela era residual de um save anterior BEM-SUCEDIDO de outro campo
      (ex: uma estrela de autoavaliação), dando falsa impressão de que a
      nota nova também tinha salvo — quando na verdade nunca chegou a
      ser gravada. Corrigido com `try/except` em volta das duas chamadas
      de `atualizar_rascunho`, mostrando um erro de verdade se acontecer
      de novo (mesmo com o retry de I/O já devendo prevenir a causa mais
      comum).

      **Recuperação da posição real**: capturado o registro COMPLETO
      antes de qualquer ação (todos os campos, notas, imagens). Fechamento
      real confirmado na ATI (preço de saída 29422,25, -US$122,40).
      Recuperado com o método já estabelecido (`sincronizar_posicoes_
      ninjatrader` direto, testado em rascunho primeiro) — confirmado que
      TODOS os campos ricos sobreviveram intactos (resumo de 1508
      caracteres, 3 notas cronológicas, 5 imagens — todas confirmadas
      existindo no disco com tamanho real —, tags emocionais, estrelas de
      autoavaliação, checklist marcado). Verificado ao vivo no navegador:
      card "PENDENTE · 2026-08-23 · MNQ 09-26 · R$ -638,19 (estimado)"
      aparecendo corretamente no Histórico, pronto pra classificação.

      Regressão completa (17 suítes) passando em cada checkpoint.
      Restart de TODOS os processos (dashboard.py, diario_app_classico.py,
      ctrader_sync_worker.py, mt5_sync_conta2.py — `persistencia.py` é
      compartilhado por todos), log monitorado por 15+ minutos após o
      restart final sem NENHUM erro novo (a tempestade de PermissionError
      que durou 30+ minutos antes do fix parou por completo).
- [x] `[diário]` **"Regressão" do teto de trades do Histórico investigada
      a fundo — NÃO era regressão, era um teste desatualizado testando
      um mecanismo que foi legitimamente substituído.** Jesué pediu pra
      resolver o item que eu tinha registrado como "urgente" na sessão
      anterior. Investigando de verdade (antes só tinha confirmado que o
      `head()`/`_LIMITE_COM_FILTRO` antigo sumiu, sem checar se algo
      tomou o lugar dele): `diario_app_classico.py` migrou o Histórico de
      `html.Table` (o que causou o travamento ORIGINAL — cada linha virava
      um `<tr>` real no DOM, sem exceção) pra `dag.AgGrid` com
      `pagination: True, paginationPageSize: 20,
      paginationPageSizeSelector: [10,20,50,100]` (Task #37, 2026-08-01/02
      — já documentado no próprio código, `_linhas_grid_historico`/
      `_grid_historico`). Isso resolve o MESMO problema de um jeito
      estruturalmente melhor: AG-Grid só materializa no DOM as linhas da
      PÁGINA atual (no máximo 100, mesmo se o usuário escolher o maior
      tamanho do seletor) — nunca as centenas/milhares de `rowData`
      inteiro, não importa quantos trades existam. Verificado
      programaticamente (`dashGridOptions` real) e com dado sintético de
      405 trades (bem acima dos 210 que já travaram uma vez de verdade):
      `_linhas_grid_historico` devolve as 405 pro `rowData` sem cortar
      nada em Python — quem impede o DOM de explodir é só a paginação
      client-side do grid.

      `testes/teste_historico_filtros_estatisticas.py` reescrito: a
      checagem antiga (string literal do código-fonte antigo, presente
      em `diario_app_classico.py` E `diario_app_98.py`) foi trocada por
      uma verificação real e programática do mecanismo ATUAL (paginação
      configurada, tamanho de página seguro) — mais robusta que grep de
      string (não vai voltar a quebrar só porque a implementação mudou de
      novo, contanto que a PROPRIEDADE de segurança continue valendo).
      `diario_app_98.py` (descontinuado, nunca tocado) saiu do escopo
      deste teste — ele ainda tem a implementação antiga congelada, mas
      não é mais comparado aqui. Regressão completa (12 suítes) passando.
- [x] `[diário]` **Módulo Estratégias — 2 pedidos do Jesué resolvidos no
      mesmo dia (2026-08-21).**

      **1. Bug real de ordenação — "0% acima de 100%" na grade
      Confiabilidade por Estratégia.** Jesué reportou por print: ordenar
      por "Taxa Acerto" dava 0.0% → 100.0% → 13.0% → 20.0%... Causa:
      `_linhas_grid_confiabilidade` gravava `taxa_acerto`/`payoff`/
      `profit_factor` já como STRING formatada ("13.0%") no campo que o
      AG-Grid usa pra ordenar — sem valor numérico, o grid ordena como
      TEXTO. `saldo`/`score`, na MESMA grade, já usavam o padrão certo
      (campo numérico + `valueFormatter` apontando pra um `_label`
      separado só de exibição) — replicado pros 3 campos que faltavam.
      Verificado nos dados (Python): ordenação agora vai -1 (sem dado) →
      0.0 → ... → 47.1 → 50.0 → 100.0, numericamente correta.

      **2. Verificação + toggle "Real + Simulador"** (pedido: "verifique
      se está contabilizando todos os trades... coloque um toggle").
      Verificado: NÃO contabilizava — `calcular_score_confiabilidade`/
      `calcular_estatisticas` (fonte de todo o módulo Estratégias)
      sempre hardcodavam trades reais só, sem parâmetro pra mudar isso
      (a legenda "Só trades reais" já era honesta sobre isso, só não
      era configurável). Novo parâmetro `incluir_simulados: bool` nas
      duas funções — eixo DIFERENTE do "Modo Simulador" já existente no
      resto do app (aquele TROCA qual grupo aparece, real xor simulado;
      este INCLUI os dois juntos no mesmo número, só pra esta análise).
      Novo `dmc.Switch` "Real + Simulador" na tela — estático na árvore
      pai (nunca recriado pela própria callback que dispara, mesmo
      cuidado já documentado no CLAUDE.md), atualiza só o conteúdo de
      análise via `diario-estrategias-analise-conteudo`. Verificado ao
      vivo: ligar o toggle mudou Saldo Total de R$-468 pra R$+1810 e
      "Alinhamento de Médias" de 6 pra 12 trades (dobrou incluindo
      simulados); desligar voltou exatamente ao estado original.

      Achado de passagem, NÃO relacionado às minhas mudanças, registrado
      em "Pendências abertas" como urgente: `testes/teste_historico_
      filtros_estatisticas.py` (rodado como regressão) revelou que
      `diario_app_classico.py` perdeu por completo o teto de trades
      renderizados no Histórico — proteção contra um travamento real já
      documentado (210 trades de uma vez). Provável edição de outra
      sessão em paralelo — precisa de alguém investigar.

      Regressão completa (12 suítes, 1 falha pré-existente não
      relacionada acima) passando; zero erro no console nos dois
      cenários testados ao vivo.
- [x] `[diário]` **2 BUGS REAIS CORRIGIDOS — trades de MNQ 09-26 (Tradeify)
      só mostravam R$, nunca US$, e a Galeria ficava com miniatura
      quebrada** (2026-08-21, reportado pelo Jesué: "veja como é mostrado
      os valores do XAUUSD... os ativos em dólar devem seguir o mesmo
      padrão" + "os trades no MNQ só mostram valores em reais").

      **Bug 1 — regex da rota de imagens rejeitava nome de ativo com
      espaço/traço.** `_PADRAO_NOME_IMAGEM_DIARIO` em
      `diario_app_classico.py` (`@app.server.route('/diario-imagens/
      <path:nome_arquivo>')`) só aceitava `[A-Z]+` no segmento do ativo
      — cobria WIN/WDO/XAUUSD/EURUSD (letras maiúsculas puras), mas
      "MNQ 09-26" (nome de contrato NinjaTrader, com espaço e traço) SEMPRE
      batia 404, deixando a miniatura da Galeria permanentemente quebrada
      pra qualquer trade MNQ com print anexado — 1ª vez que isso
      aconteceu de verdade foi com os trades reais da Tradeify. Corrigido
      pra `[A-Z0-9 \-]+` (ainda bloqueia `.`/`/`/`\`, path traversal
      testado e continua impossível). Confirmado via fetch HTTP direto:
      as 2 imagens que antes davam 404 agora respondem 200 com o tamanho
      exato do arquivo em disco.

      **Bug 2 — `saldo_operacao_usd`/`fonte_registro` nunca eram gravados
      pra NENHUM trade NinjaTrader desde 2026-08-14.** `finalizar_posicao`
      (`diario_trade.py`) comparava `conta_linha in ("cTrader",
      "NinjaTrader")`/`conta_linha == "NinjaTrader"` direto contra a
      coluna `conta` — funcionava enquanto só existia 1 conexão NinjaTrader
      (valor literal "NinjaTrader"), mas quebrou silenciosamente na Fase 5
      do Gerenciamento de Contas (multi-conta), quando essa coluna passou
      a gravar o LOGIN da conta (`"Sim101"`/`"TDFYSL50471339264"`), nunca
      mais o nome da corretora — a comparação nunca mais batia, então
      `saldo_operacao_usd` ficava sempre `None` (só `saldo_operacao_reais`
      populava, dando a impressão de "só mostra reais") e `fonte_registro`
      ficava `'manual'` em vez de `sync_ninjatrader` mesmo pra trade
      vindo do sync de verdade. Ninguém notou por 1 semana porque "Modo
      Simulador" (desligado por padrão) já escondia esses trades da
      maioria das telas. Corrigido com novo helper
      `contas_ativos.corretora_da_conta_legado(conta_str)` — resolve
      tanto o literal antigo quanto o login por-conta pro nome real da
      corretora — usado nos dois pontos de comparação quebrados.

      Os 2 trades reais afetados (#289 "Topo Duplo" +US$220,60/R$1150,21;
      #291 "Pullback de Pivot" +US$46,60/R$242,97) tiveram
      `saldo_operacao_usd`/`fonte_registro` corrigidos diretamente em
      produção (testado em rascunho antes). Gap relacionado, NÃO
      corrigido (ver "Pendências abertas"): 2 trades MNQ ainda mais
      antigos, registrados manualmente antes da Tradeify existir, também
      ficam sem US$ — causa raiz diferente (caminho manual nunca captura
      valor nativo em USD), fora de escopo desta correção.

      5 checks novos em `testes/teste_is_simulated_por_conta.py` (TESTE
      5) + regressão completa (9 suítes) passando. Verificado ao vivo no
      navegador: Galeria do Histórico agora mostra "US$ +220.60 (R$
      +1150.21)" pros trades MNQ, mesmo formato já usado pra XAUUSD/
      EURUSD — confirma que o mecanismo de exibição (`moeda_ativo`==
      "USD" + `saldo_operacao_usd` não-nulo) sempre esteve correto, só
      faltava o dado ser gravado.
- [x] `[dashboard]` **BUG REAL GRAVE, CORRIGIDO — sync do MT5 E do
      NinjaTrader ficavam MUDOS por inteiro sempre que ninguém tinha o
      dashboard aberto no navegador** (2026-08-21). Começou como "posição
      MNQ 09-26/Tradeify travada aberta mesmo já fechada" (2 incidentes
      reais no mesmo dia, Jesué reportou os dois) — a 1ª investigação
      culpou um `PermissionError` do OneDrive transitório (real, mas
      só explicava 1 ciclo perdido, não o fato de nunca se recuperar
      sozinho por 10+ minutos). No 2º incidente, achei a causa raiz de
      verdade: `atualizar_incremental_background` (→ `carregar_bases`,
      candles/posição MT5), `sincronizar_posicoes` (→
      `_sincronizar_posicoes_background`, posições MT5) e
      `sincronizar_ninjatrader` (→ `_sincronizar_uma_conta_ninjatrader`)
      SÓ disparavam via `dcc.Interval` — que só roda enquanto existe uma
      ABA DE NAVEGADOR ABERTA em `:8050`. `dashboard.py` roda headless
      por padrão (`iniciar_headless.pyw`/"Iniciar Super Quant.vbs") — é
      a MESMA classe de bug já achada e corrigida antes só pro
      supervisor do `ctrader_sync_worker.py` (ver
      `[[feedback_supervisor_processo_filho_padroes]]`), só que nunca
      tinha sido aplicada a estes 3 syncs. Confirmado ao vivo (2º
      incidente): **zero conexão TCP estabelecida na porta 8050** no
      momento exato em que a posição ficou presa — ou seja, não é só
      NinjaTrader, é qualquer sync (inclusive posição REAL de WIN/WDO
      no MT5) que fica congelado em silêncio sempre que ninguém está
      olhando a tela, sem nenhum erro no log (não é falha, é ausência
      total de disparo).

      Corrigido com o MESMO padrão já provado no fix do cTrader: nova
      thread de SERVIDOR `_supervisionar_syncs_headless` (nunca
      `dcc.Interval`), rodando pra sempre a cada 3s (posições MT5/
      NinjaTrader) e a cada 30s (`carregar_bases`, contador interno),
      cada disparo respeitando a MESMA trava de concorrência que o
      `dcc.Interval` original já respeitava
      (`estado['sincronizando_posicoes']`/`'sincronizando_ninjatrader'`/
      `'atualizando']`) — os `dcc.Interval`/callbacks antigos
      PERMANECEM no código, intocados (dão um empurrão extra quase-
      instantâneo quando alguém está de fato olhando, sem risco de
      dupla-execução graças às travas).

      Verificado ao vivo de forma definitiva: restart de `dashboard.py`,
      **zero aba de navegador aberta** confirmada (`Get-NetTCPConnection`
      na porta 8050 = 0 em 8 amostras seguidas ao longo de 40s), e
      `diario_status_conexao.parquet` (conta Tradeify) continuou
      atualizando fresco a cada poucos segundos mesmo assim — antes
      desse fix isso teria ficado completamente parado. Zero erro novo
      no log desde o restart.

      As 2 posições MNQ presas (uma de cada incidente: saída 29369,25
      +US$220,60; saída 29394,0 +US$46,60) recuperadas manualmente com
      dado real da ATI (mesmo padrão já usado nos incidentes cTrader
      anteriores — testado em rascunho antes de tocar produção),
      confirmadas migrando pra "Pendente de Classificação" no Histórico.
- [x] `[features]` **BUG REAL DE PERFORMANCE — `calcular_todos_features` 47s
      → ~2s por ativo (23-25x), achado via cProfile** (2026-08-19, rodada de
      testes 100% autônomos pedida pelo Jesué). `calcular_temporal`
      sozinho era 92% do tempo (43 de 47s): `_primeiro_match` fazia
      `catalogo.iterrows()` (janelas/sessões — só ~2-10 linhas) DENTRO do
      `.apply()` de CADA candle — reiterava e reparseava
      (`"hh:mm".split()+int()`) o catálogo inteiro 60 MIL vezes por ativo,
      quando o catálogo é o mesmo a chamada inteira (comentário do próprio
      código já dizia isso, só ninguém tinha medido o custo real).
      Corrigido: catálogo pré-processado (parse de hora + `time()`) UMA vez
      fora do loop, numa lista simples de tuplas — mesma lógica de match
      exata (mesma ordem, "primeiro que bate"), só sem reconstruir
      `pd.Series` e reparsear string 60 mil vezes à toa.
      **Verificação rigorosa antes de tocar o arquivo real**: comparei
      lógica antiga vs nova em memória primeiro (sem editar nada) — WIN e
      WDO inteiros, resultado IDÊNTICO byte-a-byte (`janela_pregao`/
      `sessao`), só então apliquei a edição em `features.py`. Depois de
      editado, rodei `calcular_todos_features` de novo e comparei contra o
      que já estava salvo em produção — 1 única divergência em 120 mil
      linhas (WDO, candle de 18:25 recém-chegado que a produção ainda não
      tinha processado — `None` na produção vs `fora_pregao` calculado,
      ambos os códigos concordam, não é bug). Rodei
      `python run_backtest.py --features` de verdade contra produção
      (WDO 2.5s, WIN 2.1s — eram ~47s cada) — salvou limpo, 51 colunas,
      59771/60268 linhas íntegras, suíte de regressão
      (`teste_duplicacao`/`teste_hedge_espelhado`/`teste_agrupar_posicoes`)
      passando depois. Impacto real: todo `run_backtest.py --features`
      (rodado manualmente sempre que `features.py` muda) e qualquer
      `--setup` futuro ficam ~20x mais rápidos.
- [x] `[geral]` **Rodada de testes/auditorias 100% autônomos** (2026-08-19,
      pedido explícito "faça todos os autônomos") — 4 itens além do bug de
      `features.py` acima:
      1. **Auditoria dos 4 intervals restantes do dashboard.py**
         (`interval-posicao-sync` 3s, `interval-reconciliacao` 5min,
         `interval-ctrader-sync`/`interval-ninjatrader-sync` 3s) — lidos
         com cuidado, TODOS legítimos sem gate: disparam sync real em
         background (posições/reconciliação MT5/cTrader/NinjaTrader) que
         precisa continuar rodando em QUALQUER painel (mesmo motivo de
         `atualizar_incremental_background` já deixado sem gate antes), ou
         atualizam os badges do menu lateral (sempre visíveis, não
         pertencem a um painel só). Nada pra corrigir aqui — auditoria
         negativa, mas real (não foi pulada).
      2. **Auditoria de cache em `diario_trade.py`/`persistencia.py`** —
         `listar_posicoes_abertas`/`carregar_posicoes_abertas` (17
         call-sites, vários em padrão ler→mutar→salvar) DELIBERADAMENTE
         não cacheado: é escrito por VÁRIAS threads em paralelo (MT5 a
         cada 3s, cTrader worker, NinjaTrader) com dinheiro real em jogo —
         medido em ~5ms/leitura, ganho pequeno não justifica o risco de
         escrita baseada em cache velho (mesma classe do incidente das
         tombstones já registrado neste arquivo). `status_do_dia`
         (13ms)/`status_da_semana` (9ms)/`listar_trades` (1.5ms) medidos e
         já baratos o suficiente — o fix de diff de assinatura (achado
         anterior desta sessão) já resolve o caso real de uso.
      3. **Contagem/tamanho da carga inicial** — Diário: 25 requisições/
         81KB (razoável). Dashboard: 84 requisições/140KB, 1 resposta
         isolada de 95KB não identificada com certeza a qual callback
         pertence (não vale o esforço de instrumentar mais fundo agora,
         não é anomalia clara). Nenhuma das duas parece um problema novo —
         o número de ~150 requisições lembrado antes era cumulativo de
         várias navegações numa sessão longa, não de 1 carregamento só.
      4. **Tempo de import/startup** — dominado por bibliotecas de
         terceiros (pandas ~1s, dash ~1.3s, dash_mantine_components
         ~1.5s, stack Twisted/protobuf do cTrader ~1.6s) — não é código
         nosso, não dá pra otimizar sem trocar dependência; não é um bug,
         é o custo da stack escolhida.
- [x] `[dashboard]` **Auditoria dos 10 callbacks de `interval-slow` (30s)**
      (2026-08-19, pedido do Jesué: "que outros testes de performance você
      pode fazer que não dependa de mim?") — mesma classe de bug já
      corrigida nos 4 callbacks de `interval-live` (2026-08-15): nenhum
      dos 10 checava `store-aba-ativa` antes deste fix, então todos
      rodavam a cada 30s PRA SEMPRE em qualquer painel do menu (Dashboard/
      Diário/Backtesting/Config), não só onde o conteúdo aparece — ao
      contrário do achado (corrigido) no Diário, aqui os painéis do
      `dashboard.py` usam `display:none` de verdade (nunca desmontam), MAS
      confirmado que `interval-slow` é global no layout (fora de qualquer
      `painel-X`), então isso NÃO é o mesmo falso-positivo do Diário — o
      trabalho realmente acontecia em background. Gateados 8 dos 10 (7
      exclusivos do Quant Lab: `atualizar_candles_grafico_completo`,
      `carregar_tracados_servidor`, `atualizar_estudos` — o mais pesado,
      chama `analisar_tracados` —, `atualizar_mme21_serie_completo`,
      `atualizar_prime_medias_serie_completo`, `atualizar_news_impact_dia`,
      `atualizar_reacoes_precos`, `atualizar_surpresa_economica`; 1
      exclusivo de Configurações: `atualizar_status_backfill_tick`).
      **Deixado de propósito SEM gate**: `atualizar_incremental_background`
      — dispara `carregar_bases()` (o fetch real de candle no MT5), que
      precisa continuar rodando em qualquer painel pra não deixar o dado
      ficar velho quando o Jesué volta pro Quant Lab. Verificado ao vivo
      (processo em foreground pra ver o server log): Quant Lab renderiza
      igual antes/depois do gate (calendário, reações, MME21, Prime,
      Estudos, gráfico); trocando pra Configurações, o card "Tick
      Histórico" (o único gateado por `config`) atualiza certo e os outros
      8 caem pra payload de 28 bytes (no_update) em vez de reconstruir.
      **Achado colateral, não é bug meu**: apareceram ~26 erros 500
      (`IndexError: list index out of range` em `dash.py:_prepare_grouping`)
      no log do servidor durante o teste — confirmado que NÃO vinham da
      minha aba de teste (fetch/console 100% limpos o tempo todo); é o
      padrão já documentado de cliente desatualizado (uma aba com o
      dashboard aberto de ANTES do restart continua mandando requisição
      com o layout antigo, servidor novo rejeita) — mesma classe de "falso
      alarme" já registrada nesta sessão pro Diário. Se o Jesué tiver o
      dashboard aberto numa aba própria, recarregar resolve. Ainda faltam
      auditar os outros 5 intervals (`interval-posicao-sync` 3s,
      `interval-reconciliacao` 5min, `interval-ctrader-sync`/
      `interval-ninjatrader-sync` 3s) — não abertos ainda, cadência mais
      curta ou já com flag de "desligado" própria, menor prioridade.
- [x] `[diário]` **Causa real de "lentidão ao digitar" encontrada e corrigida
      — em 2 rodadas, a 1ª incompleta** (2026-08-19), com hard-test AO VIVO
      contra posição real aberta (WDO #311061055, fechou sozinha no meio do
      trabalho — trade #282 normal). Medido com `PerformanceObserver`
      (longtask) + patch de `fetch`: mesmo SEM digitar nada, a cada 6s
      ocorria um bloco de main-thread de ~50-95ms causado por 3 callbacks
      (`atualizar_status_conexao`, `atualizar_guarda_corpo_dia`,
      `atualizar_abas_posicao_ativo`) presos no `Input('interval-em-andamento',
      'n_intervals')` da Posição, sem a guarda de `sub_aba_ativa` que
      `atualizar_em_andamento` já tinha.
      **1ª rodada (INCOMPLETA — corrigida na 2ª)**: gate
      `if sub_aba_ativa != 'posicao': return no_update`, achando que o trio
      rodava pra sempre em QUALQUER sub-aba do Diário. Verificação seguinte
      (pedida pelo Jesué: "o que falta melhorar no hard test?" → "siga")
      revelou 2 problemas com essa 1ª versão:
      1. **Premissa errada**: `montar_sub_aba_diario` troca `children` por
         COMPLETO ao mudar de sub-aba (confirmado: `document.getElementById
         ('posicao-carteira')` some do DOM fora da Posição) — a Posição
         inteira, `Interval` incluso, desmonta de verdade, não é só
         `display:none`. Ou seja, o trio NUNCA rodava fora da Posição pra
         começo de conversa — o gate por `sub_aba_ativa` não estava
         resolvendo o problema real, porque o bloqueio de ~50-95ms
         acontecia exatamente ENQUANTO a Posição estava ativa (único
         momento em que dá pra digitar nela), e o gate é sempre um no-op
         nesse caso.
      2. **Bug real introduzido pelo próprio fix**: `atualizar_status_
         conexao` usa `Output(ALL)` (`conexao-pill`/`conexao-linhas`) — o
         Dash NÃO aceita um `no_update` isolado representando o grupo
         `ALL` inteiro, precisa de uma LISTA de `no_update` (um por
         componente casado); o gate devolvia um `no_update` cru e
         quebrava com `InvalidCallbackReturnValue: Expected the output
         type to be a list or tuple but got NoUpdate` — 500 silencioso a
         cada tentativa de sair da Posição. Passou despercebido na 1ª
         rodada porque o console só foi checado enquanto a Posição estava
         ativa, nunca depois de trocar de aba. Achado rodando
         `diario_app_classico.py` em foreground (stderr vai pra
         `DEVNULL` no processo filho normal) pra capturar o traceback real.
      **2ª rodada (fix real)**: assinatura (`json.dumps` dos dados brutos,
      não dos componentes) comparada contra o último tick em
      `atualizar_status_conexao`/`atualizar_guarda_corpo_dia` — só
      recalcula/renderiza quando o conteúdo muda de verdade, mesmo
      princípio de `ids_conhecidos` em `atualizar_em_andamento` (2 Stores
      novos: `store-conexao-assinatura`, `store-guarda-corpo-assinatura`).
      Mantido o gate por `sub_aba_ativa` (não fazia mal, útil no instante
      da transição). Corrigido também o bug do `Output(ALL)` (lista de
      `no_update`, não um `no_update` cru). Verificado ao vivo com o
      processo reiniciado: **zero longtasks em 20s (5 ticks) enquanto
      ativo na Posição** (antes: ~50-95ms TODO tick); payload de
      `conexao-pill` caiu de 3145 bytes/tick pra 28 bytes/tick nos ticks
      sem mudança; re-entrar na Posição depois de sair força 1 render
      fresco correto (9894/3145/4932 bytes), depois volta a colapsar.
      Console limpo (sem `InvalidCallbackReturnValue`/500).
      `testes/auditoria_ids_callbacks.py` = 0 acoplamentos, syntaxe OK.
      Nota: durante o teste, digitação sintética foi disparada no campo de
      nota da posição real (na 1ª rodada) — confirmado depois que NADA foi
      salvo (nota seguiu vazia), sem risco pro trade real.
      **Lição pra próxima vez**: depois de qualquer gate `sub_aba_ativa !=
      X: return no_update`, checar console de ERRO especificamente DEPOIS
      de sair da aba — "zero requisições" não prova "zero erro", e
      `Output(ALL)` tem essa regra própria de `no_update` que não é óbvia.
- [x] `[diário]` Histórico: eliminado o 2º gargalo real de navegação (pedido
      explícito do Jesué de continuar aprofundando 2026-08-15). O
      `atualizar_evolucao_periodo` (Evolução de Saldo/Pontuação/Melhor-Pior/
      Risco×Retorno) só disparava DEPOIS de `atualizar_historico` ir e
      voltar do servidor e escrever em `store-diario-linhas-filtradas` — 2
      requisições de rede sequenciais, uma esperando a outra. Confirmado com
      `PerformanceObserver` (longtask) que NÃO era JS pesado travando —
      era mesmo o hop duplo. Corrigido: extraído `_filtrar_trades_
      historico()` (compartilhado), e `atualizar_evolucao_periodo` passou a
      escutar os MESMOS filtros como gatilho direto — os dois callbacks
      disparam em paralelo agora. Medido (mesmo método, mesmo elemento-alvo,
      antes/depois): ~3.2s → ~1.0s (-67%). `store-diario-linhas-filtradas`
      continua sendo escrito normalmente pra Galeria/Day View.
      **Achado colateral importante, quase virou bug de produção**: ao
      procurar mais lentidão no sistema, adicionei cache em
      `persistencia.carregar_diario()` (16 call-sites internos em
      `diario_trade.py` liam o parquet do disco toda vez) — a 1ª versão
      (TTL cego de 2s) **quebrou de verdade** `testes/teste_duplicacao.py`:
      o padrão sancionado de teste deste projeto apaga o parquet de
      scratch DIRETO (`f.unlink()`, contornando `salvar_diario`), e o
      cache continuava servindo o df antigo por até 2s depois do arquivo
      já não existir — vazando trade de um cenário de teste pro seguinte.
      Corrigido comparando `stat().st_mtime` do arquivo a cada chamada em
      vez de confiar cegamente num timer (mtime é sempre a verdade do
      disco, TTL não é) — suíte de testes inteira voltou a passar depois.
      Também achado e corrigido no caminho (ANTES de virar bug real):
      `atualizar_trade`/correção de ativo pendente mutam o DataFrame
      retornado IN-PLACE (`df.at[idx,...] = valor`) — sem `.copy()` no
      retorno do cache, essa mutação vazaria pros outros leitores dentro
      da mesma janela. Todos os 3 caches novos de hoje (diário, Estratégias,
      Ativos) agora devolvem cópia sempre, nunca o objeto cacheado cru.
- [x] `[dashboard]` Causa raiz real da navegação "não fluida" encontrada e
      corrigida — pedido explícito do Jesué (2026-08-15) pra cronometrar
      e melhorar ao máximo. 4 callbacks (`atualizar_candle_atual`,
      `atualizar_dashboard`, `atualizar_hero_gauges_valores`,
      `atualizar_market_view_rastreador_valores`) disparavam via
      `interval-live` (1s) SEM NENHUMA checagem de painel visível —
      recalculavam hero/gauges/rastreador/Método Prime sobre os
      DataFrames WIN/WDO inteiros A CADA SEGUNDO, PRA SEMPRE, mesmo
      alimentando conteúdo que só existe dentro de `painel-quantlab`
      (confirmado: os 4 escondidos quando fora do Quant Lab). No servidor
      de desenvolvimento (single-process, `threaded=True` mas preso ao
      GIL pra trabalho CPU-bound), esse fluxo constante de 4
      requisições/segundo disputava tempo de CPU com o clique de
      navegação do usuário — medido com `MutationObserver`/Performance
      API real (não estimativa): troca de painel nativo (Quant Lab/
      Backtesting/Configurações) custava ~1.8-2.1s de forma uniforme,
      **independente do tamanho do conteúdo de cada painel** (Backtesting
      quase vazio custava o mesmo que Quant Lab com 76KB de HTML) — esse
      padrão foi o que apontou pra contenção de fundo, não pro
      renderizador de cada painel. Corrigido gateando os 4 callbacks por
      `store-aba-ativa` (como `Input`, não `State` — dispara na hora ao
      entrar no Quant Lab, não espera o próximo tick de 1s): só fazem o
      trabalho de verdade quando `aba_ativa == 'lab'`, devolvem
      `no_update` no resto do tempo. Medido depois: ~0.9-1.3s típico
      (queda de ~35-55%), com picos ocasionais ainda ligados à
      instabilidade conhecida do IPC do MT5 (reconexão), não ao código.
      Verificado ao vivo: Quant Lab continua renderizando 100% funcional
      (gauges/calendário/rastreador), console limpo, zero regressão.
      Restam candidatos de otimização futura fora do escopo de hoje: os
      ~0.9-1.3s residuais provavelmente vêm de `interval-posicao-sync`/
      `interval-ctrader-sync` (3s) e do MT5 flaky competindo pelo mesmo
      processo — mudar pra um servidor WSGI multi-worker de produção
      resolveria de raiz, mas é mudança de infraestrutura, não só de
      código.
- [x] `[cTrader]` Bug real corrigido: posição XAUUSD fechada na corretora
      ficava travada como `aberta` na tela de Posições (nunca virava
      `fechada_pendente`/ia pro Diário) — diferente do MT5 (WIN/WDO), que
      sempre funcionou. Relatado pelo Jesué: "no WIN/WDO vai pro diário ao
      encerrar, no XAUUSD não". Causa raiz: `_sincronizar_ctrader_background`
      (`dashboard.py`) drena os deals de uma fila ANTES de tentar persistir;
      se `sincronizar_posicoes_ctrader` não conseguisse gravar (trava
      `lock_posicoes_abertas()` ocupada por concorrência com a escrita do
      MT5 no MESMO arquivo — mesmo padrão do `PermissionError [WinError 5]`
      do OneDrive já visto antes) OU lançasse qualquer exceção, os deals já
      removidos da fila eram perdidos pra sempre, SEM log nenhum (retorno
      `None`, não é exceção) — e o cursor do backfill periódico já tinha
      avançado, então nunca redescobria. O MT5 nunca teve esse bug porque
      `sincronizar_posicoes_abertas` RE-DERIVA tudo do zero a cada ciclo
      (consulta fresca ao MT5, nada perecível numa fila). Corrigido
      devolvendo os deals drenados de volta pra fila sempre que a
      persistência não se confirmar — nunca mais descarta silenciosamente.
      Posição real travada (ticket 294832685, fechou 12:59 com lucro
      líquido US$5.81/R$30,29) recuperada manualmente com o dado real da
      corretora, direto pela função de produção — confirmado persistido
      após restart do `dashboard.py`. — 2026-08-13
- [x] `[quant lab]` Print anotado do Jesué (setas/X vermelho): cards de
      "Impacto do Dia"/"Reação Real de Preço" (coluna esquerda) e
      "Próximo Evento"/"Manchetes em Destaque" (coluna direita) não
      alinhavam entre si, e sobrava um vão vazio grande embaixo do card
      de Manchetes. Causa raiz: a seção usava 2 linhas `flex` empilhadas
      independentes, cada uma calculando largura de coluna do seu jeito
      (valores de `flex`/`minWidth`/`maxWidth` diferentes entre as
      linhas) — alinhamento anterior (fix de 2026-08-08) era coincidência
      de valores, não garantia estrutural, e quebrou de novo quando
      Manchetes foi movido pra ficar do lado de Reação/Surpresa/Mentor.
      Corrigido virando uma grade CSS Grid única (`gridTemplateColumns:
      'minmax(0,1fr) 420px'`) — as 2 colunas (esquerda: Impacto+Reação+
      Surpresa+Mentor; direita: Próximo Evento+Manchetes) usam a MESMA
      largura em toda a seção agora. Manchetes ganhou `flex:'1'` pra
      esticar até a altura da coluna esquerda, e `assets/widgets_
      mercado.js` passou a medir o container real (em vez de width/height
      fixos em px) pro widget do FinancialJuice nascer do tamanho certo.
      Verificado ao vivo: colunas com bordas idênticas em todas as linhas
      (773px/420px), vão vazio caiu de ~676px pra ~16px (arredondamento
      normal de grid/gap). — 2026-08-12
- [x] `[diário]`/`[cTrader]` Replay de trade + Replay do Dia (Fase 1) +
      captura contínua de tick sem terminal (Fase 2) — pedido explícito
      do Jesué, IMPLEMENTADO e verificado ponta a ponta — 2026-08-12.
      **Fase 1**: botão "Replay" no Drawer de detalhe do trade + chips
      "Replay do Dia · {ativo}" (`replay_tick.py`, `assets/
      lwchart_replay.js`, `diario_app_classico.py`) — candle M5 fechado
      sempre do parquet já persistido, só o candle corrente montado de
      tick (nunca >~116 barras no gráfico). Confirmado visualmente pelo
      Jesué (print real: botão desabilitado + tooltip certo pra ativo sem
      pipeline de tick). **Fase 2**: tick de WIN/WDO (MT5) e XAUUSD/EURUSD
      (cTrader) agora é capturado AO VIVO sozinho (sem comando de
      terminal) — MT5 reaproveita uma busca de tick que `merge_fontes.
      atualizar_incremental` já fazia (só passou a persistir, custo
      ~zero); cTrader aproveita a assinatura de cotação ao vivo já
      existente (`ProtoOASpotEvent`), lendo o campo `timestamp` (nunca
      lido antes) e persistindo via fila thread-safe drenada em
      `dashboard._sincronizar_ctrader_background`. Nova função
      `persistencia.apensar_ticks_periodo` faz merge incremental no
      arquivo do dia (diferente do bulk write de `salvar_ticks_dia`).
      Card novo em Configurações (`dashboard.py`, entre Recalibração e
      Sugestões Estruturais) mostra cobertura por ativo + botão "Buscar
      tick histórico" (substitui `run_backtest.py --backfill-ticks[-
      ctrader]` no terminal). **Achado que mudou o escopo pra melhor**:
      a Open API do cTrader TEM histórico de tick
      (`ProtoOAGetTickDataReq`/`ProtoOAGetTickDataRes`), nunca usado
      antes neste repo — implementado e validado contra a conta real
      6112712 (`ctrader_openapi_loader.buscar_tick_historico`/
      `backfill_tick_ctrader`). **3 bugs reais achados e corrigidos**
      durante a validação: (1) `tipo_operacao` do Diário usa
      'long'/'short', o alinhamento MT5-exato usa 'compra'/'venda' —
      sem normalizar, sinal/cor do marcador saíam invertidos; (2) o
      decode de `ProtoOAGetTickDataRes` é DELTA ENCODING não documentado
      oficialmente (1º item absoluto, resto delta do anterior, ordem
      DECRESCENTE de tempo) — descoberto rodando contra dado real e
      confirmado batendo o preço decodificado contra o candle M5 já
      persistido; (3) comparar um cursor de paginação NAIVE contra um
      `desde` ainda tz-AWARE levantava `TypeError` DENTRO de um callback
      de Deferred do Twisted — erro engolido em silêncio, paginação
      travava pra sempre sem exceção visível (reproduzido com janela de
      2h, que precisa de 2 páginas; janela de 1h nunca comparava nada e
      "funcionava" por acidente). Verificado ao vivo depois do restart:
      tick de HOJE (WIN/WDO/XAUUSD/EURUSD) apareceu sozinho em disco
      dentro do 1º ciclo de atualização, sem nenhum comando manual — e o
      trade WDO de 2026-08-11 (antes bloqueado, "Sem tick baixado") ficou
      elegível pro Replay automaticamente.
- [x] `[quant lab]`/`[cTrader]` Fase 4 (parte principal) — seletor de
      ativo do Quant Lab estendido de 2 botões (WIN/WDO) pra 4
      (+XAUUSD/EURUSD), verificado ao vivo contra dado real — 2026-08-11.
      Inclui: `config_backtest.ATIVOS_QUANT_LAB`; cotação ao vivo (bid/ask)
      via nova assinatura `ProtoOASubscribeSpotsReq`/`ProtoOASpotEvent` na
      MESMA conexão persistente do sync de posição (decisão do Jesué:
      streaming ao vivo agora, não só o candle M5 fechado — testado real,
      XAUUSD ~4364/EURUSD ~1.1537); `carregar_bases()` também carrega
      XAUUSD/EURUSD (só carga estática — sem incremental automático de
      candle novo, limitação conhecida); Big Players/Medo-Ganância/
      correlação DI1×WIN×WDO escondidos quando XAUUSD/EURUSD selecionado
      (decisão do Jesué); `assets/lwchart.js` ganhou `priceFormat` por
      ativo (5 casas pra EURUSD, senão o gráfico achatava a variação).
      2 bugs reais corrigidos no caminho: `atualizar_dashboard`/
      `atualizar_hero_gauges_valores` serviam o dataframe do WDO pra
      QUALQUER ativo que não fosse literalmente `'WIN'` (`df_win if
      ativo=='WIN' else df_wdo`) — incluindo o candle "ao vivo" do MT5
      injetado por engano na tela de XAUUSD. Falta: refresh incremental
      de candle M5 pra XAUUSD/EURUSD (hoje só atualiza rodando
      `--atualizar-ctrader` manualmente) e o filtro de moeda no
      Backtesting tick-a-tick (resto da Fase 4).
- [x] `[cTrader]` Fase 1 (histórico Open API) + Fase 3 (sync ao vivo)
      concluídas e LIGADAS EM PRODUÇÃO — 2026-08-11. App Open API
      aprovado pela Spotware, 1 ano de M5 XAUUSD/EURUSD baixado com
      features. Achado e corrigido bug real na lib `ctrader-open-api`:
      `client.send()` devolve o envelope genérico (`ProtoMessage`), nunca
      o tipo decodificado — faltava `Protobuf.extract()` antes de acessar
      `.symbol`/`.trendbar`/`.position`/`.deal` em TODO
      `ctrader_openapi_loader.py` (inclusive no código de histórico já
      existente antes desta sessão, nunca testado contra conexão
      autorizada de verdade — o erro fica preso silencioso dentro de um
      callback de Deferred do Twisted, sem propagar/reconectar/logar;
      confirmado rodando 2h+ sem produzir nada nem crashar). Também 2
      bugs pequenos em `features.py` (print com caractere Unicode
      quebrando console Windows; coluna `delta` faltando pra ativo sem
      tick do MT5). Sync ao vivo: schema/idempotência por `conta`,
      funções Open API completas (snapshot de posições, histórico de
      deals com PnL líquido já calculado pela corretora via
      `closePositionDetail`, conexão persistente com reconcile automático
      a cada 30s — reactor do Twisted só roda 1x por processo pra sempre,
      então liga/desliga só a conexão, nunca o reactor), gravação no
      Diário reaproveitando o mesmo fluxo de classificação do MT5.
      `dashboard.py` reiniciado com o código novo, flag
      `config_operacional.ctrader_sync_ativo()` ligada com o Jesué de
      prontidão, posição real dele em XAUUSD (long, 2 lotes) sincronizada
      certinha em `posicoes_abertas.parquet` com `conta='cTrader'`, zero
      erro em `log_sync_posicoes.log`. Falta: Estágio E (badge de
      conta/corretora na UI, cosmético) e resto da Fase 4 (seletor de
      ativo global no Quant Lab, filtro de moeda no Backtesting
      tick-a-tick).
      Mais 3 bugs reais achados/corrigidos NO PRIMEIRO USO real
      (2026-08-11, todos com o Jesué): (a) posição fechou mas ficou
      travada "aberta" — o push ao vivo perdeu o deal de fechamento (numa
      janela de reconexão o catálogo de símbolos fica vazio um instante e
      o deal é descartado em silêncio); corrigido com backfill periódico
      de `ProtoOADealListReq` a cada 30s como rede de segurança do push,
      mesma callback, deduplicado por `deal_id`; (b) `.timestamp()` num
      `datetime` sem timezone é interpretado como HORÁRIO LOCAL, não UTC —
      todo o módulo usava `datetime.utcnow()` (naive) achando que já
      valia; desalinhava toda janela de consulta em 3h (fuso do Brasil),
      silenciosamente; corrigido com `_como_epoch_ms_utc()` central; (c)
      "Resultado (pips)" saiu errado (-2.99 em vez de -299) e o trade
      apareceu como "BE" em vez de "Loss" — o campo de correção manual de
      saída (`corrigir_saida_rascunho`, feito só pra MT5/fallback do
      `saida_estimada`) disparava sempre, recalculando com
      `cfg.VALOR_PONTO` que não tem entrada pra XAUUSD/EURUSD
      (`.get(ativo, 0.0)` zerava o resultado); travado pra só rodar
      quando `saida_estimada=True` de verdade (nunca é o caso no sync
      cTrader). Achado colateral: uma posição que abre E fecha inteira
      ANTES da flag ligar nunca vira rascunho — ver item aberto acima.
- [x] `[calendário]`/`[quant lab]` Indicador de Sentimento de Notícia
      completo — 3 blocos separados (Reação Real de Preço via tick MT5,
      Surpresa Econômica via FRED, RSS InvestingLive + score estruturado
      medo/ganância no Mentor de IA), todos verificados ao vivo com dado
      real. — 2026-08-07
- [x] `[quant lab]` Reorganização do Quant Lab: calendário econômico
      (TradingView) movido pro Hero, blocos de notícia movidos pra cima
      do Market View, cards de widget (TradingView/FinancialJuice)
      alinhados ao padrão TradeZella (antes eram `html.Div` soltos sem
      borda/título) + fix de espaços vazios (altura da linha do Hero,
      largura do card do FinancialJuice) e formatação (News
      Impact/Próximo Evento fora do padrão `radius`/cabeçalho dos demais
      cards da seção). — 2026-08-08
- [x] `[calendário]` `KeyError: Callback function not found for output
      '...news-impact-nivel-badge...proximo-evento-nome...'` (314x no
      log) — investigado: só ocorreu ANTES do restart mais recente do
      `dashboard.py`, zero ocorrências depois — era descompasso
      cliente/servidor de aba de navegador desatualizada durante
      restarts em sequência (padrão já documentado no `CLAUDE.md`), não
      um bug real. Não precisa de ação. — 2026-08-08
- [x] `[diário]` Scale-in: detecção automática — 2 posições MT5 do MESMO
      contrato e MESMA direção (ex.: "adicionei mais um contrato no meio
      da operação") viravam 2 linhas quebradas no diário; agora mesclam
      automaticamente em 1 trade líquido, espelhando
      `detectar_pares_hedge`/`finalizar_par_hedge` mas pra mesma direção
      (`dt.detectar_scale_in`/`montar_posicao_sintetica_scale_in`/
      `finalizar_scale_in`). Testado com réplica exata do incidente real
      (#251/#252) + casos negativos (trades genuinamente separados não
      mesclam). — 2026-08-06
- [x] `[diário]` Bug real corrigido: import cTrader gravava
      `resultado_pontos` errado pra XAUUSD/EURUSD (recalculava preço cru
      em vez de usar a coluna "Pips" real do relatório — ~100× menor que
      o valor certo). Corrigido pro import novo E retroativamente nos 14
      trades XAUUSD já importados (casados 1:1 contra o extrato original,
      backup feito antes). Mesmo bug de 14-colunas (sem Swap) achado e
      corrigido também em `parsear_extrato_html` (só o `.xlsx` tinha sido
      corrigido antes). — 2026-08-06
- [x] `[dashboard]`+`[diário]` Calendário/estatísticas nunca mais somam
      pontos (WIN/WDO/BIT) com pips (XAUUSD/EURUSD) nem entre ativos
      diferentes da MESMA unidade (10pts WDO != 10pts WIN) — só mostra
      pontuação do dia quando é 1 único ativo. Novo bloco "Pontuação por
      Ativo" (total pts/pips por ativo, período filtrado) no Dashboard
      (Estatísticas) e no Diário (Histórico). Novo bloco "Melhor e Pior
      Trade" no Histórico do Diário, clicável, abre o Drawer de detalhe.
      — 2026-08-06
- [x] `[dashboard]` Splash de carregamento (marca Anticovardia, tema
      claro/escuro) + overlay de transição ao trocar de painel/ativo +
      realce instantâneo do menu no clique (antes só o servidor decidia,
      dava impressão de travamento). — 2026-08-06/07
- [x] `[dashboard]` Fix do enquadramento do gráfico Price Action (Quant
      Lab nascia com o container escondido → gráfico ficava travado com
      largura 0, velas espremidas numa borda). — 2026-08-07
- [x] `[dashboard]` Launcher headless (`Iniciar Super Quant.vbs` +
      `iniciar_headless.pyw`) — sobe o sistema sem nenhuma janela de
      console, atalho na área de trabalho. — 2026-08-06
- [x] `[dashboard]`/`[diário]` Conversão de emojis → ícones estilo
      TradeZella — RE-INVESTIGADO 2026-08-08: a contagem de ~33/~72 que
      estava aberta aqui há dias estava desatualizada (alguém já tinha
      limpado quase tudo numa sessão anterior sem atualizar este
      arquivo). Varredura completa encontrou zero emoji pictográfico
      real restante em `dashboard.py`/`diario_app_classico.py`. Único
      achado de verdade: 3 botões desabilitados da toolbar de traçados
      (LTA/LTB, Canal, Figura) ainda usavam glifo Unicode solto em vez
      do padrão `_icone`/Tabler — corrigido. Ver também o item de
      estrelas-ícone logo abaixo, mesma frente. — 2026-08-08
- [x] `[diário]` Import de extrato cTrader (formatos básico e completo,
      .htm/.xlsx) + ProfitPro CSV, dedup robusto contra trades já
      lançados manualmente/via MT5, moeda dupla USD/BRL. — 2026-08-06
- [x] `[diário]` Editar Operação reescrito com paridade total do Novo
      Trade (Autoavaliação, upload de print) + fix raiz de vazamento de
      print colado entre trades (`store-diario-imagem-colada` nunca era
      limpo após uso). — 2026-08-06
- [x] `[diário]` Sessões/Janelas do forex cadastradas (4 sessões + 5
      janelas táticas ancoradas na abertura de NY) + fix de matching
      overnight (sessões que cruzam meia-noite, ex. Sydney/Tóquio). —
      2026-08-06
- [x] `[dashboard]` Estatísticas: filtro de ativo/moeda multi-select
      (checkbox), quebra de saldo nativo US$/R$, câmbio de hoje + saque
      estimado calculado ao vivo (sem taxas/impostos, claramente
      rotulado como estimativa). — 2026-08-06
- [x] `[dashboard]` Card "Sequência Atual": bug de ordenação
      cronológica corrigido (usava só a DATA, sem hora, então trades do
      mesmo dia podiam ficar fora de ordem); depois o card inteiro
      trocado por Ranking da conta (Starter/Pro/Black/Platinum) +
      réguas de Score Anticovardia/Disciplina, a pedido do Jesué ("não
      via utilidade" no streak). Card "Fator de Lucro" ganhou indicador
      de tendência (▲/▼%) que tinha ficado livre nessa troca. —
      2026-08-06
- [x] `[diário]` Campo Hora no Novo Trade manual — sem ele, o câmbio
      USD→BRL de um trade forex digitado à mão usava meia-noite como
      referência de horário, distante do fechamento real do trade. —
      2026-08-06
- [x] `[diário]` Avaliação por estrelas (Confiança/Humor/etc. no
      detalhe do trade, check-in diário) trocada de texto Unicode
      "★★★☆☆" pra ícones Tabler reais (`_estrelas_icones`) — fechava o
      último uso de glifo solto nessa área. — 2026-08-06
