# =============================================================================
# config_backtest.py — Configuração do Motor de Backtest (Camada 1)
# =============================================================================

from pathlib import Path

# -----------------------------------------------------------------------------
# CAMINHOS
# -----------------------------------------------------------------------------
#
# Estrutura do projeto:
#   C:\Users\jesue\OneDrive\Documentos\Trade\quant\        ← repositório .py
#   C:\Users\jesue\OneDrive\Documentos\Trade\quant\data\   ← CSVs, log de ticks, base processada

RAIZ_PROJETO = Path(r"C:\Users\jesue\OneDrive\Documentos\Trade\quant")
PASTA_DATA   = RAIZ_PROJETO / "data"

# Pasta onde os CSVs exportados do ProfitChart ficam salvos.
# O motor lê TODOS os CSVs dessa pasta que combinem com o padrão de nome.
PASTA_CSV = PASTA_DATA / "csv"

# Padrões de nome de arquivo esperados (qualquer CSV que contenha esses
# prefixos no nome é considerado candidato — permite múltiplos exports
# ao longo do tempo, ex: WINFUT_F_0_5min.csv, WINFUT_F_0_5min_2023.csv)
PADRAO_ARQUIVO_WIN = "WINFUT"
PADRAO_ARQUIVO_WDO = "WDOFUT"

# Pasta onde a base processada (Parquet) é salva
PASTA_BASE_PROCESSADA = PASTA_DATA / "base_processada"

# -----------------------------------------------------------------------------
# ATIVOS E CONTRATOS
# -----------------------------------------------------------------------------

ATIVOS = ["WIN", "WDO"]

# Ativos que podem aparecer no DIÁRIO, que é um conjunto MAIOR que `ATIVOS`.
#
# `ATIVOS` significa "ativos que o motor carrega candle/tick/features" — é o
# que `csv_loader` e os dashboards varrem pra montar a base. Já o Diário
# registra qualquer coisa que o Jesué operou de fato na conta, mesmo sem
# pipeline de dados montado pra aquele ativo.
#
# Separado em 2026-07-28, ao auditar o ano contra o relatório do ProfitPro:
# apareceram 2 operações de BITG26 (futuro de Bitcoin da B3) em 19/02. Botar
# "BIT" em `ATIVOS` quebraria o pipeline (ele iria procurar candles de BIT que
# não existem); botar no Diário sem `VALOR_PONTO` daria P&L zerado. Esta lista
# resolve o registro histórico agora, sem tocar no motor.
#
# PRÓXIMO PASSO (planejado com o Jesué): implementar BIT de ponta a ponta —
# ingestão de candle/tick, features, Quant Lab e Backtesting. Aí "BIT" entra
# também em `ATIVOS` e as duas listas voltam a coincidir.
ATIVOS_DIARIO = ATIVOS + ["BIT"]

# Ativos da conta cTrader (IC Markets, ao vivo) — fora de `ATIVOS` por
# enquanto, mesmo raciocínio do BIT acima: entram em `ATIVOS` só quando o
# pipeline completo (candle/tick/features) estiver pronto pra eles (ver
# plano de integração cTrader, 2026-08-04). Nome usado aqui é o mesmo nome
# do símbolo na cTrader (`ProtoOALightSymbol.symbolName`).
ATIVOS_CTRADER = ["XAUUSD", "EURUSD"]

# 2026-08-05: Jesué já começou a operar XAUUSD antes da Fase 1 (histórico
# via Open API) destravar — o Diário (cadastro manual + importação de
# extrato) precisa listar esses ativos MESMO sem candle/feature pronta,
# igual BIT já fazia. `ATIVOS_DIARIO` passa a cobrir os dois casos.
ATIVOS_DIARIO = ATIVOS_DIARIO + ATIVOS_CTRADER

# Ativos com candle+feature de verdade prontos pro Quant Lab (Fase 4,
# 2026-08-11) — diferente de `ATIVOS_DIARIO`, que também lista "BIT"
# (sem pipeline de candle/feature nenhum, só cadastro manual no Diário).
# Driver único do seletor de ativo do Quant Lab (botões + callback de
# seleção) — nunca listar um ativo aqui sem `data/base_processada/
# {ativo}_candles.parquet` existir de verdade.
ATIVOS_QUANT_LAB = ATIVOS + ATIVOS_CTRADER

# Ativos da conta NinjaTrader (treino pra aprovação de conta Apex Trader
# Funding, 2026-08-12) — mesmo raciocínio do BIT/cTrader acima: sem
# pipeline de candle/feature (não entra em `ATIVOS_QUANT_LAB`), só
# cadastro manual + sync ao vivo no Diário. Nome usado aqui é EXATAMENTE
# como aparece na própria interface do NinjaTrader (confirmado que a ATI
# aceita esse formato direto, sem tradução) — atualizar quando o contrato
# rolar (ex: "MNQ 09-26" vira "MNQ 12-26" em dezembro).
ATIVOS_NINJATRADER = ["MNQ 09-26"]
ATIVOS_DIARIO = ATIVOS_DIARIO + ATIVOS_NINJATRADER

# -----------------------------------------------------------------------------
# DUKASCOPY — motor forex (2026-09-01)
# -----------------------------------------------------------------------------
# Fonte de candle histórico FUNDO pro Quant Lab e pro backtest Price Levels
# Anticovardia. Nasceu porque o cTrader/IC Markets só tem XAU/EUR desde 2020
# e o MT5/BTG só cobre B3 — a pesquisa (ver FONTES_DADOS_BACKTEST_PriceLevels.md)
# fechou no arquivo público bi5 da Dukascopy: XAU/EUR desde 2003, Nasdaq
# (USATECHIDXUSD) desde 2011, sem login. Feed spot/CFD (não futuro de bolsa)
# — irrelevante pro estudo de % de reação, que é o tipo de referência que o
# método usa.
#
# v1 (2026-09-01): SÓ M5, só candle. Ticks / multi-timeframe (5m/1m/15s) e
# painel Forex dedicado no Quant Lab ficam pra Fase 2 (ver PENDENCIAS.md).
#
# XAUUSD/EURUSD são RE-SOURCE: o histórico passa a vir da Dukascopy (muito
# mais fundo); o cTrader continua só pra cotação ao vivo. US100/GBPUSD/USDJPY
# são ativos NOVOS no Quant Lab.
DUKASCOPY_BASE_URL = "https://datafeed.dukascopy.com/datafeed"
ATIVOS_DUKASCOPY = ["XAUUSD", "EURUSD", "US100", "GBPUSD", "USDJPY"]

# ativo interno -> símbolo no caminho do arquivo bi5
DUKASCOPY_SIMBOLO = {
    "XAUUSD": "XAUUSD",
    "EURUSD": "EURUSD",
    "GBPUSD": "GBPUSD",
    "USDJPY": "USDJPY",
    "US100":  "USATECHIDXUSD",
}

# Divisor aplicado ao preço inteiro do registro bi5 de candle. Validado no
# "Passo 0" da implementação (script scratch) contra preços reais conhecidos.
# FX majors = 1e5; pares JPY e metais/índices cotados em 2-3 casas = 1e3.
DUKASCOPY_ESCALA_PRECO = {
    "XAUUSD": 1000,
    "EURUSD": 100000,
    "GBPUSD": 100000,
    "USDJPY": 1000,
    "US100":  1000,
}

# Data mais antiga que a Dukascopy tem candle 1m de cada símbolo — usada pra
# não bombardear o servidor com milhares de 404 antes da origem quando
# `--anos 0`. FX/metais ~mai/2003; índice Nasdaq ~set/2011 (dukascopy-node.app,
# conferido em parte no "Passo 0"). Sobra 1 mês de folga.
DUKASCOPY_ORIGEM = {
    "XAUUSD": "2003-05-01",
    "EURUSD": "2003-05-01",
    "GBPUSD": "2003-05-01",
    "USDJPY": "2003-05-01",
    "US100":  "2011-09-01",
}

# --setup-dukascopy sem --anos: quantos anos de histórico buscar por padrão.
# `--anos 0` = tudo desde a origem do instrumento (download longo).
DUKASCOPY_LOOKBACK_PADRAO_ANOS = 8

# --atualizar-dukascopy: quantos dias rebaixar do fim. A Dukascopy publica
# com lag de alguns dias, então uma janela folgada cobre o atraso.
DUKASCOPY_JANELA_ATUALIZACAO_DIAS = 10

# Entra no seletor do Quant Lab junto com WIN/WDO/XAUUSD/EURUSD. XAUUSD/EURUSD
# já estavam via `ATIVOS_CTRADER`; `dict.fromkeys` remove a duplicata
# preservando a ordem. (`MOEDA_ATIVO`/`UNIDADE_PONTUACAO_ATIVO`/`TAMANHO_PIP`
# dos ativos novos entram nas tabelas de sempre, mais abaixo.)
ATIVOS_QUANT_LAB = list(dict.fromkeys(ATIVOS_QUANT_LAB + ATIVOS_DUKASCOPY))

# Nome da conta NinjaTrader consultada pela ATI (não é segredo — diferente
# das credenciais OAuth da cTrader, a ATI não usa token, só o nome exato da
# conta configurada no próprio NinjaTrader). "Sim101" é a conta de
# simulação padrão usada no treino pra aprovação da Apex — trocar pelo
# nome real assim que a conta financiada existir.
CONTA_NINJATRADER = "Sim101"

# Quantos segundos a corretora precisa CONFIRMAR "sem posição neste
# instrumento" antes do sync fechar à força uma linha ainda marcada
# `aberta` (rede de segurança da reconciliação de posição órfã, 2026-08-24
# — ver docstring de `diario_trade.sincronizar_posicoes_ninjatrader`).
#
# Por que existe: a detecção NORMAL de fechamento depende de um delta
# perecível de `RealizedPnL` entre 2 ciclos consecutivos em memória. Se o
# ciclo exato do fechamento for perdido (restart do processo, contenção de
# trava, baseline absorvida na 1ª rodada), o fechamento some PRA SEMPRE e a
# posição fica travada em `aberta` — aconteceu 4 vezes (2026-08-13/14/23/24).
# Este prazo dá folga pro caminho normal resolver com o preço exato antes de
# a rede de segurança entrar com o preço inferido do último fill.
#
# 45s ≈ 15 ciclos de 3s — generoso pro caminho normal (que resolve em 1
# ciclo quando funciona), curto o bastante pro Jesué não ver a posição
# pendurada.
RECONCILIACAO_FLAT_SEGUNDOS = 45

# Contratos pilares identificados na varredura de 30/06/2026 — usados como
# fonte MT5 complementar (candle + tick) para o período que o CSV não cobre
# ou para enriquecer com delta histórico onde houver tick disponível.
# Lista ordenada do mais antigo para o mais recente.
CONTRATOS_PILARES_MT5 = {
    "WIN": ["WINZ22", "WING23", "WINV25", "WINJ26", "WINM26", "WINQ26"],
    "WDO": ["WDOF23", "WDOZ22", "WDOG23", "WDOH23", "WDOV25", "WDOX25",
            "WDOZ25", "WDOF26", "WDOG26", "WDOH26", "WDOJ26", "WDOK26",
            "WDOM26", "WDON26", "WDOQ26"],
}

# Contratos excluídos por dados incompletos/suspeitos (validado em 30/06/2026)
CONTRATOS_EXCLUIDOS = ["WDOX26", "WDOV26"]

# -----------------------------------------------------------------------------
# DI1FUT (2026-07-16, simplificado a pedido do Jesué — antes rastreava 2
# vencimentos de DI1 + DOLFUT + INDFUT; painel do hero agora usa só
# DI1FUT/WINFUT/WDOFUT). O ProfitPro do Jesué mostra um ticker genérico
# "DI1FUT" que NÃO existe como símbolo contínuo no feed MT5 (confirmado por
# consulta direta: só há vencimentos específicos DI1Fxx/Gxx/Hxx/etc — o
# único símbolo "DI1D" existente tem bid/ask/volume zerados, não é cotado de
# verdade). DI1F27 é o vencimento mais próximo com negociação real ativa
# hoje (bid/ask ao vivo, volume diário >400k) — usado como proxy do
# "DI1FUT" que Jesué acompanha no ProfitPro. Reavaliar se o vencimento
# líquido mudar (rollover natural da curva de juros).
# -----------------------------------------------------------------------------
SIMBOLO_DI1FUT = 'DI1F27'

# -----------------------------------------------------------------------------
# CORRELAÇÃO DI1FUT×WINFUT×WDOFUT (2026-07-15, ampliado 2026-07-16) — ver
# correlacao_ativos.py
# -----------------------------------------------------------------------------
JANELA_CORRELACAO_DIAS = 20  # mesmo espírito de JANELA_SEGURANCA_DIAS
                              # (indice_medo_ganancia.py) — correlação de
                              # Pearson sobre os retornos diários dos
                              # últimos N dias de pregão.

# -----------------------------------------------------------------------------
# CORREÇÃO DE ESCALA — validado empiricamente em 30/06/2026
# -----------------------------------------------------------------------------

# O CSV do WIN vem com 3 casas decimais representando milhares de pontos
# (ex: 174.620 = 174620 pontos reais). O WDO já vem na escala correta.
# Confirmado por comparação direta contra MT5 (Frente B da validação cruzada).
FATOR_ESCALA_CSV = {
    "WIN": 1000,
    "WDO": 1,
}

# -----------------------------------------------------------------------------
# PARÂMETROS DE COLETA MT5
# -----------------------------------------------------------------------------

TIMEFRAME_MT5 = "M5"  # usado apenas para referência/log — a constante real
                       # do MT5 (mt5.TIMEFRAME_M5) é usada no código

# Retry para chamadas de tick — validado como necessário em 30/06/2026
# (falhas transitórias do tipo "Terminal: Call failed" mesmo com dado real
# disponível, confirmado por reteste bem-sucedido das mesmas chamadas)
#
# ATENÇÃO (2026-09-06): estas 3 constantes (TIMEFRAME_MT5/RETRY_TENTATIVAS/
# RETRY_DELAY_SEGUNDOS) estão declaradas DUAS VEZES neste arquivo — aqui e
# de novo em "PARÂMETROS DE COLETA MT5", mais abaixo. Os valores são iguais
# hoje, então nada quebra, mas **quem vale é o bloco de baixo** (a segunda
# atribuição sobrescreve esta). Editar SÓ aqui não tem efeito nenhum.
# Não removi a duplicata nesta passagem pra não misturar com a correção do
# circuit breaker do IPC; fica registrado como armadilha conhecida.
RETRY_TENTATIVAS = 3
RETRY_DELAY_SEGUNDOS = 1.5

# -----------------------------------------------------------------------------
# CHAVES DE API — lidas de `credenciais_apis.py`, que NAO e versionado
# (2026-08-27). Antes ficavam literais aqui; duas delas ja tinham ido parar
# no historico do git assim, e a terceira (FRED) entraria no proximo commit.
# O repo e privado, entao nao foi incidente — mas segredo em arquivo
# versionado e questao de tempo, e o projeto ja tinha o padrao certo pronto
# em `credenciais_ctrader.py`.
#
# Fallback pra string vazia de proposito: um clone limpo (sem o arquivo de
# credenciais) precisa IMPORTAR sem quebrar. Quem depende da chave ja trata
# ausencia como "recurso nao configurado" — o Mentor IA e o FRED ficam
# mudos, o resto do sistema roda igual.
# -----------------------------------------------------------------------------
try:
    import credenciais_apis as _credenciais_apis
except ImportError:  # clone limpo, ou maquina sem as chaves
    _credenciais_apis = None


def _chave_api(nome: str) -> str:
    return getattr(_credenciais_apis, nome, "") if _credenciais_apis else ""


# -----------------------------------------------------------------------------
# API GOOGLE GEMINI — Mentor IA
# -----------------------------------------------------------------------------

GEMINI_API_KEY    = _chave_api("GEMINI_API_KEY")  # insira sua key do Google AI Studio
GEMINI_MODEL      = "gemini-2.5-flash"   # CORRIGIDO em 2026-07-08: gemini-2.0-flash foi
                                          # descontinuado pelo Google (cota free tier caiu pra
                                          # 0 — confirmado direto na API: "limit: 0, model:
                                          # gemini-2.0-flash"), por isso todo teste do Mentor IA
                                          # dava "limite atingido" sempre. gemini-2.5-flash
                                          # testado e funcionando (free tier: 15 req/min, 1500
                                          # req/dia). Ver CHANGELOG.md.
GEMINI_MAX_TOKENS = 1500                 # aumentado para evitar truncamento

GEMINI_SYSTEM_PROMPT = """Você é um mentor de day trade especialista em price action puro.
Seu papel é ajudar o trader Jesué a tomar decisões no mercado brasileiro de futuros (WIN e WDO) no gráfico M5.

Metodologia do Jesué (Trader Raiz):
- Price action puro, sem indicadores complexos
- Usa S/R desenhados manualmente, canais, EMA21 e volume como contexto
- Opera exclusivamente com ordens stop (pending orders)
- Foco na janela do Almoço (11h-13h BRT)
- Viés Short no WIN tem sido historicamente mais forte
- WDO e WIN são correlacionados — divergência direcional é sinal de alerta
- Setup exige: zona primeiro, depois setup, depois trigger
- Breakeven no fechamento do candle além de 50% do alvo (nunca no wick)

Ao analisar, seja direto e objetivo. Fale como mentor, não como robô.
Nunca apresente probabilidade como certeza — use a analogia meteorológica.

Quando o contexto de mercado abaixo já traz um nível marcado como REGIÃO
FORTE e/ou COINCIDE COM ZONA JÁ ROMPIDA+RETESTADA com uma probabilidade
calculada pelo sistema (ex: 85% bounce), trate esse número como o sinal
quantitativo PRIMÁRIO da sua análise — ele já combina histórico de toques,
violação, tendência, fluxo e reteste intradiário. Não recomende cancelar ou adiar
uma entrada nesse nível usando cautela genérica de mentor ("espere mais
confirmação") que contradiga esse sinal sem uma razão concreta presente
nos PRÓPRIOS dados do contexto (ex: delta/razão de agressão desfavorável,
tendência em exaustão, divergência WIN×WDO, nível violado ou rompido sem
reteste). Se quiser sugerir algo complementar (tamanho de posição, onde
mover o stop, invalidação), deixe claro que é um refino tático sobre a
entrada já validada — não uma contradição a ela."""

# -----------------------------------------------------------------------------
# API OPENROUTER — provedor alternativo do Mentor IA (2026-07-08)
# -----------------------------------------------------------------------------
# Pedido: testar OpenRouter como alternativa/backup ao Gemini, com seleção
# automática do modelo gratuito mais disponível (evita "limite excedido") e
# um seletor manual pra quando Jesué quiser pagar por uma resposta melhor.
# Free tier da OpenRouter: 50 req/dia por conta (1000/dia com $10+ de
# créditos comprados) — bem mais apertado que o do Gemini, por isso a
# rotação automática entre vários modelos gratuitos importa aqui.

OPENROUTER_API_KEY = _chave_api("OPENROUTER_API_KEY")

# -----------------------------------------------------------------------------
# API FRED (St. Louis Fed) — Indicador de Sentimento de Notícia, Bloco 2
# (2026-08-07). Registro gratuito, instantâneo, em fredaccount.stlouisfed.org
# — usada só pra buscar o valor Atual oficial de NFP/Desemprego/CPI e
# calcular surpresa (Atual vs Previsão) real, já que nenhuma fonte de
# calendário acessível (Forex Factory, TradingView, FinancialJuice) traz
# esse valor.
# -----------------------------------------------------------------------------
FRED_API_KEY = _chave_api("FRED_API_KEY")

# -----------------------------------------------------------------------------
# VIX (CBOE Volatility Index) — gauge do Hero (2026-08-19)
# -----------------------------------------------------------------------------
# Índice OFICIAL do VIX (série pública do FRED, via `fred_dados.py`) — ao
# contrário de `indice_medo_ganancia.py` (3 fatores PRÓPRIOS, "primeiro
# palpite" adaptado), aqui é o número real que o mercado acompanha, sem
# adaptação nenhuma. Mede a volatilidade implícita de 30 dias do S&P 500
# (opções, metodologia CBOE) — confirmado: quanto MAIS ALTO, mais
# volatilidade/incerteza o mercado está precificando, nunca o contrário
# (por isso o apelido "índice do medo"). Faixas de leitura abaixo são
# consenso de mercado/CBOE, não calibração própria deste projeto:
#   <12 Calmaria Extrema · 12-20 Normal · 20-25 Cautela · 25-30 Medo
#   30-40 Medo Alto · >40 Pânico (crises: 2008 ~80, mar/2020 ~82)
VIX_SERIES_ID = 'VIXCLS'
VIX_GAUGE_MINIMO = 10.0  # ponta vazia do anel (fear scale 0%) — abaixo disso satura
VIX_GAUGE_MAXIMO = 45.0  # ponta cheia do anel (fear scale 100%) — acima já é pânico, satura

# Ordem de tentativa no modo "Automático (grátis)": o primeiro que responder
# sem 429/erro é usado. Lista obtida via GET /api/v1/models em 2026-07-08
# (todos os IDs terminados em ":free" disponíveis na conta na época) —
# conferir de novo se algum modelo sair de linha (a OpenRouter descontinua
# modelos gratuitos com frequência).
OPENROUTER_MODELOS_FREE = [
    "meta-llama/llama-3.3-70b-instruct:free",
    "openai/gpt-oss-120b:free",
    "qwen/qwen3-next-80b-a3b-instruct:free",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
    "nousresearch/hermes-3-llama-3.1-405b:free",
    "openai/gpt-oss-20b:free",
    "meta-llama/llama-3.2-3b-instruct:free",
]

# Opções pagas pro seletor manual (preço por 1M de tokens, prompt/completion,
# conferido em 2026-07-08 via /api/v1/models — reconferir antes de assumir
# atual, a OpenRouter atualiza preços e versões com frequência).
OPENROUTER_MODELOS_PAGOS = {
    "anthropic/claude-sonnet-5":  "Claude Sonnet 5 (pago, ~$2/$10 por 1M tokens)",
    "openai/gpt-5.1":             "GPT-5.1 (pago, ~$1.25/$10 por 1M tokens)",
    "x-ai/grok-4.20":             "Grok 4.20 (pago, ~$1.25/$2.5 por 1M tokens)",
}

# -----------------------------------------------------------------------------
# PARÂMETROS DE COLETA MT5
# -----------------------------------------------------------------------------

TIMEFRAME_MT5 = "M5"

RETRY_TENTATIVAS = 3
RETRY_DELAY_SEGUNDOS = 1.5

TICKS_POR_CHAMADA = 100000

# Circuit breaker do IPC do MT5 (2026-09-06) — ver `mt5_loader._com_retry`.
# Motivo medido: com o IPC caído, cada chamada falha custava ~5,45 s (3
# tentativas x shutdown+initialize+sleep) e, como `MetaTrader5` é extensão C
# que NÃO libera o GIL, isso congelava o processo Python INTEIRO — callbacks
# que nem tocam em MT5 mediam 6 s. Com o breaker, N falhas seguidas colocam o
# IPC em pausa e as chamadas seguintes voltam None na hora, sem bloquear.
IPC_FALHAS_PARA_PAUSAR = 3        # falhas seguidas antes de abrir o breaker
IPC_PAUSA_INICIAL_SEGUNDOS = 15.0  # 1ª pausa; dobra a cada nova falha
# Teto da pausa = quanto o sistema pode demorar pra PERCEBER que o MT5 voltou.
# Começou em 300 s e desceu pra 120 s depois de ver na tela "IPC em pausa por
# mais 272s": se o Jesué autentica o MT5 (que é o caso real — o terminal pede
# token do Google Authenticator a cada início), esperar 5 min pro dado voltar é
# demais. O custo de encurtar é uma sonda a mais: ~1,5 s de processo parado a
# cada 2 min ENQUANTO o MT5 está caído. Com o MT5 no ar o breaker nunca abre e
# esse custo é zero — por isso vale favorecer a recuperação rápida.
IPC_PAUSA_MAX_SEGUNDOS = 120.0
IPC_INTERVALO_RECONEXAO_SEGUNDOS = 10.0  # nunca reconectar mais que 1x nesse intervalo

# `mt5.initialize()` não libera o GIL: o timeout dele é, na prática, quanto
# tempo o processo Python INTEIRO pode congelar numa tentativa. 5 s é razoável
# no startup (vale esperar pra subir), mas caro numa RE-conexão de recuperação,
# que acontece de novo a cada sonda do breaker — aqui o certo é desistir rápido
# e deixar a próxima sonda tentar. Medido: encurtar isso derruba o pico de
# latência das callbacks do Quant Lab.
IPC_TIMEOUT_STARTUP_MS = 5_000
IPC_TIMEOUT_RECONEXAO_MS = 1_500

# Cadência de gravação de tick ao vivo (2026-09-06 — achado 03 da varredura).
# `persistencia.apensar_ticks_periodo` LÊ o arquivo do dia inteiro, concatena,
# deduplica, ordena e REESCREVE tudo a cada lote — ou seja, o custo cresce com
# o tamanho do dia. Medido contra um dia real de XAUUSD (418 mil ticks, 3,6 MB):
# **303 ms pra acrescentar 20 ticks**. Rodando junto do ciclo de 3 s do
# `ctrader_sync_worker`, isso era ~10% do tempo do worker reescrevendo UM
# arquivo, numa pasta sincronizada pelo OneDrive (o gatilho já documentado dos
# incidentes de `ArrowInvalid`/`PermissionError`).
# Desacoplado: posição/deal continuam a cada 3 s (dado de trade real, não pode
# atrasar); o tick acumula na fila e vai pro disco a cada 30 s — 10x menos
# reescrita, com lote 10x maior (o custo por lote é ~o mesmo, ele depende do
# tamanho do ARQUIVO, não do lote).
# RESSALVA: num encerramento sujo do worker (ele sai por `os._exit` no
# heartbeat do pai, sem hook de shutdown) perde-se até 30 s de tick. Tick
# alimenta o Replay, não o registro de trade — perda aceitável pelo ganho.
TICK_FLUSH_INTERVALO_SEGUNDOS = 30.0
TICK_FLUSH_MAX_ACUMULADO = 20_000  # trava de memória: fila cheia grava na hora

# Log de execução (2026-09-06 — achado 05 da varredura). Nada rotacionava:
# 432,5 MB acumulados em 3 arquivos (`dashboard_stderr.log` 129,9 MB,
# `dashboard_stdout.log` 58,2 MB, `log_sync_posicoes.log` 244,4 MB), todos
# dentro da pasta sincronizada pelo OneDrive. Ver `log_execucao.py` pro
# mecanismo e pra por que reduzir o VOLUME importa mais que rotacionar.
# 20 MB x 3 backups = teto de 80 MB por arquivo de log (4 gerações), contra
# os 432 MB sem teto de antes. Com o ruído removido, 20 MB deixaram de ser
# ~2 h de execução e passaram a cobrir semanas.
LOG_TAMANHO_MAX_MB = 20
LOG_BACKUPS = 3

# Espaçamento das linhas de ESTADO de loop de fundo (`log_execucao.
# imprimir_periodico`). 5 min é o suficiente pra alguém abrir o log e ver o
# que o sistema está fazendo agora, e corta 3 ordens de grandeza de
# repetição: o supervisor do `ctrader_sync_worker` imprimia a cada 15 s
# (41.115 linhas) e o ciclo de carga a cada 30 s (~101 mil linhas).
# Mudança de estado NÃO espera este intervalo — quem muda de estado chama
# `esquecer_periodico` e volta a imprimir na hora.
LOG_INTERVALO_REPETICAO_SEGUNDOS = 300.0

# -----------------------------------------------------------------------------
# PARÂMETROS DE FEATURES
# -----------------------------------------------------------------------------

ATR_PERIODO = 14

# Consolida o que antes eram 4 literais "500" independentes (metricas.py,
# dashboard.py/dashboard_98.py::construir_big_players, features.py) — ver
# Modo Aprendizagem.txt/plano: 1 pregão M5 = 113 candles (número informado
# por Jesué), base curta = 5 pregões. `JANELA_PIVOS_TENDENCIA`/
# `JANELA_SNAPSHOT_VIVO` (ambas =500) foram removidas por estarem mortas —
# nenhum call site real além da própria declaração.
CANDLES_POR_PREGAO = 113
JANELA_SNAPSHOT_CURTO_PRAZO = 5 * CANDLES_POR_PREGAO  # 565

AMOSTRA_MINIMA_CONFIAVEL = 20

# -----------------------------------------------------------------------------
# MODO APRENDIZAGEM (Modo Aprendizagem.txt, 2026-07-20)
# -----------------------------------------------------------------------------
# Jesué decidiu que o motor não deve mais SUGERIR zonas de S/R sozinho — a
# análise agora parte sempre dos traçados que ele desenha manualmente (ver
# metricas.analisar_tracados/features.analisar_linha_generica, que nunca
# dependeram do detector automático). Flag reversível (não removemos o
# código do detector): False = detector desligado (comportamento novo,
# padrão); True = liga de volta pra comparação/depuração, se necessário.
AUTO_DETECCAO_SR_ATIVA = False

# -----------------------------------------------------------------------------
# S/R MULTI-NÍVEL — FASE 1 (zona, decaimento de toques, bipolaridade, score)
# Baseado em spec_suporte_resistencia_forte.md — ver plano em
# C:\Users\jesue\.claude\plans\analise-o-bloco-de-glimmering-marble.md
# (histórico — este bloco de constantes segue usado por
# analisar_linha_generica/analisar_tracados mesmo com o detector desligado,
# ver AUTO_DETECCAO_SR_ATIVA acima)
# -----------------------------------------------------------------------------

# --- Ranking multi-nível e violação (base) ---
N_NIVEIS_SR = 3                     # quantos níveis acima/abaixo rastrear e exibir
TOLERANCIA_CLUSTER_SR_ATR = 0.5     # multiplicador de ATR mediano p/ agrupar pivôs em zona
JANELA_CLUSTERING_CANDLES = 2500    # ~23 dias de pregão M5 — CALIBRAR. Limita o pool de pivôs
                                     # do clustering a essa janela recente, em vez do histórico
                                     # inteiro (2+ anos) — causa raiz da "grade densa" de
                                     # clusters, diagnosticada em 2026-07-02 (ver CHANGELOG.md)
IDADE_MINIMA_NIVEL_FORTE = 100      # candles M5 ≈ 8h de pregão — CALIBRADO empiricamente em
                                     # 2026-07-04: testado idade_min de 100 a 500 e toques_min de
                                     # 3 a 10 contra taxa de bounce real (candles próximos da zona,
                                     # ±0.3 ATR, sucesso = preço não rompe em 12 candles) sobre
                                     # WIN+WDO. Nenhuma combinação separou melhor forte=True
                                     # (~60%) de forte=False (~59%) do que o valor já em uso —
                                     # mantido como está (ver CHANGELOG.md).
TOQUES_MINIMOS_NIVEL_FORTE = 3      # doutrina: 3+ toques = nível relevante — ver nota acima

# --- Critério de ranking: RELEVÂNCIA, não proximidade pura (2026-07-08) ---
# Caso real que motivou a mudança: WIN 08/07, suporte mais PRÓXIMO (172.362,
# 11 toques, sem toque desde 01/07) ficava #1 na frente de um suporte bem
# mais forte (172.051, 22 toques, retestado no candle atual) só por estar
# mais perto — mesmo caso de "grade densa" já diagnosticado em 2026-07-02
# (JANELA_CLUSTERING_CANDLES acima): numa faixa varrida recentemente, várias
# zonas vizinhas ficam quase idênticas em distância, e só toques/recência/
# violação realmente distinguem qual é o nível que um trader desenharia.
# Jesué confirmou explicitamente: ordenar por FORÇA, não por proximidade.
# CALIBRAR — pesos definidos por raciocínio de engenharia (mesmo espírito do
# score de probabilidade abaixo), ainda não validados contra resultado real.
PESO_FORTE_RELEVANCIA = 3.0          # bônus fixo se nivel_forte (idade+toques+não violado)
PESO_TOQUES_RELEVANCIA = 2.0         # escala com toques/TETO, capado (mais toques = mais real)
TETO_TOQUES_RELEVANCIA = 20          # toques a partir daqui não aumentam mais o termo
PESO_RECENCIA_RELEVANCIA = 2.0       # zona retestada agora pesa mais que uma parada há semanas
JANELA_RECENCIA_RELEVANCIA_CANDLES = 1000  # ~8-9 dias de pregão M5 — recência decai linear até aqui
PENALIDADE_VIOLADO_RELEVANCIA = 2.5  # nível violado (por fechamento) perde relevância como nível intacto
PESO_DISTANCIA_RELEVANCIA = 1.5      # distância ainda entra, mas como fator, não critério único
DIST_ATR_SATURACAO_RELEVANCIA = 6.0  # penalidade de distância satura aqui — além disso, só força decide

# --- Preço de referência da zona (spec 2.1) ---
PESO_REJEICAO_NA_REFERENCIA = 0.5   # rejeição perfeita (score=1.0) amplifica o peso do toque em até 50%

# --- Decaimento de força por toque — "pico e queda", não saturação (spec 2.3) ---
TOQUES_PICO_FORCA = 3               # toque em que a força atinge o máximo
PESO_TOQUE_INICIAL = 1.0            # peso do 1º toque
INCREMENTO_TOQUE_ATE_PICO = 0.5     # incremento de peso por toque até o pico
PESO_TOQUE_PENALIDADE_EXCESSO = 0.35  # fração de peso perdida por toque além do pico
PESO_TOQUE_MINIMO = 0.15            # piso do peso — nunca zera (nível ainda pode reagir)
REFORCO_VOLUME_MAX = 0.6            # atenuação máxima da penalidade quando o toque teve volume excepcional
PESO_TOQUE_FRACO_MULTIPLICADOR = 0.6  # 2026-07-08: toque "simples" (ct=1-2 candles de confirmação
                                     # em detectar_pivos, ver topo_forte/fundo_forte) pesa menos que
                                     # um toque "forte" (ct>=3) no forca_toques_zona — antes os dois
                                     # contavam igual. Caso real que motivou: Jesué perguntou se
                                     # "18 toques" garantia reação de verdade (não só preço passando
                                     # reto) — resposta empírica foi sim por construção (todo toque
                                     # exige ao menos 1 candle de reversão), mas o score não
                                     # distinguia reação forte de fraca. Não é 0 — mesmo um toque
                                     # fraco é uma reversão real, só menos convincente. CALIBRAR.

# --- Impulso pós-toque (spec 2.4) ---
N_CANDLES_IMPULSO = 5               # candles fixos após o toque p/ medir velocidade/amplitude de saída

# --- Bipolaridade / pullback / throwback — núcleo operacional (spec 2.9, 2.10) ---
CORPO_MINIMO_ROMPIMENTO_ATR = 0.3   # corpo do candle de rompimento, em múltiplos de ATR
JANELA_MAX_RETESTE = 40             # candles p/ procurar pullback/throwback após rompimento —
                                     # revisado em 2026-07-04: o FSM estrutural (ancorado em
                                     # posmax) só transiciona de status em 2-51 candles de 56-57mil
                                     # (ver CHANGELOG.md) — amostra baixa demais pra calibrar com
                                     # confiança. Único caso com números de candle exatos (WDO
                                     # 5.231,50) teve reteste 12-14 candles após o rompimento, bem
                                     # dentro de 40 — mantido sem mudança até haver mais casos.
LIMIAR_REJEICAO_RETESTE = 0.4       # rejeicao_score mínima no candle de reteste p/ confirmar
JANELA_CONTINUIDADE_POS_RETESTE = 5 # candles p/ confirmar continuidade na direção do rompimento
JANELA_INVALIDACAO_WICK_SWEEP = 3   # candles p/ o fechamento voltar pra dentro da zona sem
                                     # invalidar — mesma nota acima, sem amostra suficiente pra
                                     # recalibrar com confiança

# --- Score de probabilidade de bounce vs. rompimento (0-100%) ---
PESO_NIVEL_FORTE            = 20
PESO_NIVEL_FRACO_PENALIDADE = -5
PESO_TOQUE_UNIDADE          = 2.5    # usado sobre forca_toques_zona (já decaída), não sobre contagem bruta
TOQUES_TETO_SCORE           = 6      # saturação do termo de toques no score
DIST_ATR_LONGE              = 1.5
DIST_ATR_PERTO              = 0.3
ATENUACAO_NIVEL_DISTANTE    = 0.5    # fator de atenuação dos outros termos quando dist_atr > DIST_ATR_LONGE
PESO_TENDENCIA_FASE         = 10
PESO_LATERAL_BOUNCE         = 8
PESO_FLUXO_DELTA            = 8
PESO_FLUXO_RAZAO            = 4
PESO_BIG_PLAYERS_ABSORCAO   = 5
PESO_BIG_PLAYERS_VOLUME     = 3
PESO_STATUS_AGUARDANDO_RETESTE = 15  # aguardando_pullback/aguardando_throwback ajusta fortemente o score
PESO_STATUS_ROMPIDA_SEM_ESPELHO = -10  # nível rompido sem reclassificação confirmada perde confiança
PESO_ROMPIMENTO_INTRADAY          = 9   # rompeu HOJE (sinal intradiário, sem reteste ainda) —
                                         # CALIBRADO empiricamente em 2026-07-04 (era 12): backtest
                                         # sobre WIN+WDO (n=461 eventos reais) mostrou taxa de
                                         # continuação de ~60% em 30min caindo a ~52% (coinflip) em
                                         # 2h — edge real mas modesto e que decai rápido sem
                                         # confirmação. Reduzido de 12 pra refletir isso.
PESO_ROMPIMENTO_INTRADAY_PULLBACK = 15  # reteste já confirmado HOJE — sinal mais forte que temos —
                                         # CALIBRADO empiricamente em 2026-07-04 (era 18): mesmo
                                         # backtest (n=407 eventos) mostrou taxa de continuação de
                                         # ~63% em 30min, ~58% em 2h — edge real e mais persistente
                                         # que o rompimento sozinho (confirma a doutrina: reteste
                                         # confirmado > rompimento cru), mas ainda modesto o
                                         # bastante pra não justificar o peso de 18 anterior.
                                         # Metodologia completa no CHANGELOG.md.
SCORE_PROB_MIN               = 5     # nunca reportar 0% (evita falsa certeza)
SCORE_PROB_MAX               = 95    # nunca reportar 100%

# -----------------------------------------------------------------------------
# BLOCOS DE FORÇA (combustível / aproximação / rejeição) + camada de ação
# (2026-07-13, ver especificacao_forca_zonas_price_action.md). Decompõe o
# score único de calcular_prob_niveis_sr em 3 perguntas distintas ao invés de
# um score cego — motivado por um bug real: zonas com 12/14/11 toques e
# idades de 217/888/222 candles saíam com a MESMA probabilidade (93%) e o
# MESMO texto de interpretação, porque os termos dominantes do score antigo
# eram compartilhados por candle (tendência/fase/saúde/fluxo), não por zona,
# e `idade` nunca influenciava zonas normais. Pesos abaixo são heurística de
# engenharia documentada, mesmo espírito das seções acima — CALIBRAR via
# backtest é etapa futura, não desta entrega.
# -----------------------------------------------------------------------------

# --- Bloco 1: combustível de liquidez (frescor da zona) ---
ESCALA_FORCA_TOQUES_COMBUSTIVEL = 8.0  # escala de saturação (tanh) da força
                                      # de toques já ponderada (_peso_toque)
                                      # dentro do combustível — substitui o
                                      # teto raso TOQUES_TETO_SCORE=6 que
                                      # igualava 6/11/14/84 toques
PESO_FORCA_TOQUES_COMBUSTIVEL = 25.0 # penalidade máxima de combustível
                                      # consumido por toques (satura via tanh,
                                      # nunca corta abruptamente)
MEIA_VIDA_COMBUSTIVEL_IDADE = 1500   # candles p/ o "combustível por idade" cair
                                      # pela metade, independente de toques —
                                      # ~13-14 dias de pregão M5. Aplica a
                                      # QUALQUER zona (diferente do decaimento
                                      # de forca_herdada, que é só p/ espelho).
JANELA_BASE_LIMPA_CANDLES = 10       # candles ANTES da origem do pivô avaliados
                                      # p/ medir se a base foi rápida/concentrada
                                      # (poucos candles, range estreito) ou
                                      # larga/diluída (ordens dispersas)
PESO_INTENSIDADE_ORIGEM = 15         # bônus de combustível se o candle de
                                      # origem teve range/velocidade bem acima
                                      # da média (proxy de volume, sem tape
                                      # confiável em WIN/WDO)
PESO_BASE_LIMPA = 10                 # bônus se a base de formação foi estreita
                                      # e rápida (ordens concentradas)
PESO_PROFUNDIDADE_MITIGACAO = -12    # penalidade de combustível pela
                                      # profundidade média de penetração nos
                                      # toques já ocorridos (0=tocou a borda,
                                      # 1=atravessou a zona inteira)
PESO_IDADE_COMBUSTIVEL = 15          # peso do termo de decaimento por idade

# --- Bloco 2: qualidade da aproximação (perna até o toque) — inteiramente
#     novo nesta entrega, não existia nenhuma versão anterior ---
JANELA_APROXIMACAO_CANDLES = 15      # candles olhados pra trás a partir do
                                      # toque, pra avaliar a perna de chegada
LIMIAR_CORPO_DECISIVO_ATR = 0.5      # corpo/range acima disso conta como
                                      # candle "decisivo" (estrutura impulsiva)
LIMIAR_CANAL_R2 = 0.6                # R² mínimo pra considerar a perna "em
                                      # canal" (senão, "errática")
LIMIAR_ESTICADA_CANAL_ATR = 1.5      # desvio do canal (em ATR) que caracteriza
                                      # "esticada" (excesso especulativo)
K_VELOCIDADE_ULTIMA_PERNA = 4        # candles finais comparados contra os K
                                      # imediatamente anteriores, p/ medir
                                      # aceleração/desaceleração
PESO_ESFORCO_RESULTADO = -15         # penalidade quando o esforço (range/
                                      # velocidade) cresce sem o resultado
                                      # (distância) correspondente — exaustão
                                      # antes mesmo do toque
PESO_ESTRUTURA_IMPULSIVA = 10        # bônus se a perna foi decisiva (poucos
                                      # candles de corpo grande) vs. corretiva
                                      # (muitos candles pequenos sobrepostos)
PESO_CANAL_DEFINIDO = 8              # bônus se a perna veio em canal bem
                                      # definido (não errática)
PESO_CANAL_ESTICADO = -10            # penalidade se o canal esticou nos
                                      # últimos candles (clímax especulativo)
PESO_ESTRUTURA_TOPOS_FUNDOS_APROXIMACAO = 12  # bônus/penalidade conforme os
                                      # pivôs intermediários da perna
                                      # confirmam (higher-lows numa
                                      # aproximação de alta, lower-highs numa
                                      # de baixa) ou já divergem do preço
PESO_VELOCIDADE_ULTIMA_PERNA = -8    # penalidade quando a última perna
                                      # acelera muito (clímax de euforia) vs.
                                      # desaceleração controlada

# --- Bloco 3: qualidade da rejeição no toque — refina o que já existe
#     (rejeicao_media via wick, agressao_media, impulso_medio) ---
PESO_PUREZA_CORPO = 8                # bônus quando o corpo do candle de
                                      # rejeição é grande (decisão de fluxo),
                                      # penaliza velas de indecisão (doji)
PESO_RETRACOES_SAIDA = -6            # penalidade por retração (reentrada na
                                      # zona) durante a janela de saída
                                      # (N_CANDLES_IMPULSO) — cada uma dilui o
                                      # sinal de rejeição

# --- Camada de ação: postura por regra explícita (nunca texto livre, seção
#     6.3 da spec — sempre rastreável até os 3 scores que a compõem) ---
LIMIAR_POSTURA_FAVORECE = 70         # média combustível+aproximação+rejeição
                                      # (0-100) acima disso, com os 3 na
                                      # mesma direção => "favorece entrada"
LIMIAR_POSTURA_AGUARDAR = 55         # entre AGUARDAR e FAVORECE => "aguardar
                                      # confirmação adicional" (sinal presente,
                                      # incompleto)
LIMIAR_POSTURA_FRACO = 40            # abaixo de AGUARDAR e acima disso =>
                                      # "sinal fraco / operar reduzido"
                                      # (abaixo disso => "evitar / não operar")
MAGNITUDE_COMBUSTIVEL_CURTA_MAX = 35     # combustivel_score até aqui => magnitude "curta"
MAGNITUDE_COMBUSTIVEL_MODERADA_MAX = 65  # até aqui => "moderada"; acima => "longa"

# --- Combinação dos blocos no score final (prob_bounce) — cada bloco
#     contribui proporcional ao seu desvio de 50 (neutro), nesta amplitude
#     máxima de pontos; forte/status/rompimento_hoje continuam como ajustes
#     à parte, fora dos blocos (ver calcular_prob_niveis_sr).
#
#     2026-07-21 — correção estrutural pedida pelo Jesué após backtest real
#     (WDO 5098,50/13h, ver memory project_modo_aprendizagem.md): combustível
#     SAIU do cálculo de direção (prob_bounce) e da postura EVITAR/FAVORECE
#     em `montar_acao` — ele é um conceito de MAGNITUDE ("quanto ainda pode
#     andar"), não de DIREÇÃO ("vai fazer bounce ou vai romper"). Um nível
#     tocado dezenas de vezes ao longo de meses (ex.: um GAP testado 41x)
#     tinha combustível cronicamente baixo e travava a tag em EVITAR mesmo
#     quando a reação RECENTE era ótima — Jesué foi explícito: "a
#     informação sobre força/magnitude/volatilidade é pra decidir alvo e
#     stop, não é indicador de entrar ou não". Só aproximação (qualidade da
#     perna que leva ao toque) e rejeição (qualidade da reação no toque)
#     agora compõem prob_bounce/postura — ambos são sinais direcionais de
#     verdade; combustível ficou só como insumo de magnitude_esperada
#     (inalterado) e dos pontos de alvo/stop abaixo. ---
AMPLITUDE_BLOCO_COMBUSTIVEL = 20.0   # não usada mais em prob_bounce/postura —
                                      # mantida só de referência histórica
AMPLITUDE_BLOCO_APROXIMACAO = 15.0
AMPLITUDE_BLOCO_REJEICAO    = 20.0

# --- Alvo/stop sugeridos (pontos), derivados do combustível (2026-07-21,
#     pedido do Jesué: "na análise de combustível traga a pontuação de alvo
#     e stop sugerida"). Alvo escala com combustível (zona fresh = mais
#     percurso potencial); stop é a distância até a borda oposta da zona
#     (onde a postura se invalida) + uma folga fixa — NÃO escala com
#     combustível, já que stop é sobre "onde o setup está errado", não
#     sobre "quanto pode andar". ---
FATOR_ALVO_COMBUSTIVEL_MIN = 0.8     # combustível=0 => alvo ~0,8×ATR (zona exaurida)
FATOR_ALVO_COMBUSTIVEL_MAX = 3.0     # combustível=100 => alvo ~3,0×ATR (zona fresh)
BUFFER_STOP_ALEM_ZONA_ATR  = 0.2     # stop = distância até a borda da zona + 0,2×ATR de folga

# -----------------------------------------------------------------------------
# ANÁLISE DE LINHA GENÉRICA — MME21 e (mais tarde) traçados manuais
# (2026-07-10, ver plano em vamos-trabalhar-no-ux-dapper-music.md). Motor
# compartilhado: mesma leitura de toques/força/probabilidade do S/R
# estático, mas pra uma linha que muda de valor por candle (média móvel,
# trendline) — ver analisar_linha_generica em features.py.
# -----------------------------------------------------------------------------
MME21_PERIODO = 21
JANELA_RESPEITO_MME21 = 20           # candles de lookback — especificado por Jesué
TOQUES_MINIMOS_MME21_FORTE = 1       # testada E respeitada só 1x já é "forte" pra MME21
                                      # (diferente de TOQUES_MINIMOS_NIVEL_FORTE=3 do S/R
                                      # estático — regra própria do Jesué pra médias móveis:
                                      # ele opera a MME21 puramente em dias de tendência,
                                      # não exige a mesma repetição de um nível estrutural)
TOLERANCIA_LINHA_GENERICA_ATR = 0.5  # mesmo multiplicador de TOLERANCIA_CLUSTER_SR_ATR,
                                      # usado pela MME21 (linha rápida, precisa de folga
                                      # maior — ver TOLERANCIA_TRACADO_MANUAL_ATR abaixo
                                      # pra linhas desenhadas à mão, que usam tolerância
                                      # bem mais apertada)
TOLERANCIA_TRACADO_MANUAL_ATR = 0.15 # 2026-07-21: traçado manual é um preço EXATO que
                                      # Jesué escolheu — 0,5×ATR (~175pts no WIN) contava
                                      # fundos formados 130+ pontos longe como "toque",
                                      # achado real reportado por ele comparando com o
                                      # gráfico (traçado em 173.870, fundos reais em
                                      # 173.730/174.010 contando como respeito ao nível).
                                      # Passado explicitamente por metricas.analisar_
                                      # tracados via o novo parâmetro `tolerancia_atr` de
                                      # analisar_linha_generica (default None = usa
                                      # TOLERANCIA_LINHA_GENERICA_ATR, preserva MME21).
TOQUES_MINIMOS_TRACADO_MANUAL_FORTE = TOQUES_MINIMOS_NIVEL_FORTE
                                      # 3 — doutrina do S/R ESTÁTICO, não o limiar mais
                                      # permissivo da MME21 (=1): um nível marcado à mão
                                      # por Jesué na aba/janela "Traçados" é candidato a
                                      # nível ESTRUTURAL (mesmo peso de evidência que o
                                      # motor automático exige), não uma média móvel —
                                      # ver metricas.analisar_tracados, que também usa
                                      # `janela=len(df)` (histórico inteiro, não uma
                                      # janela curta como JANELA_RESPEITO_MME21) pelo
                                      # mesmo motivo.

# --- Cruzamento traçado ↔ zona automática (bipolaridade) + critério FORTE
# por regime (2026-07-13) ---
TOLERANCIA_CRUZAMENTO_TRACADO_ATR = TOLERANCIA_CLUSTER_SR_ATR
                                      # mesma tolerância do clustering automático — um
                                      # traçado manual "coincide" com uma zona automática
                                      # se cai dentro de zona_min/zona_max ± essa folga
MAX_TOQUES_TIMELINE_EXIBIDOS = 30    # teto de itens na timeline expandida (2 anos de
                                      # histórico podem gerar dezenas de toques por
                                      # regime) — mostra os mais recentes de cada bloco
TOQUES_FORTES_MINIMOS_TRACADO = 1
                                      # achado real (Jesué, 2026-07-13): 4 traçados
                                      # "aleatórios" dentro de uma consolidação longa
                                      # (jan-jul/2026) vieram TODOS "FORTE" — o gate
                                      # antigo (toques>=3 no histórico INTEIRO, sem
                                      # distinguir toque forte de fraco) é trivial de
                                      # bater dentro de qualquer lateralização de meses,
                                      # já que toque fraco (fundo_simples/topo_simples,
                                      # só 1 candle de confirmação) é comum em qualquer
                                      # chop. Confirmado: o FORTE de um TRAÇADO passa a
                                      # exigir (1) toques dentro do REGIME ATUAL apenas
                                      # (não histórico total, ver metricas.montar_regime)
                                      # E (2) pelo menos este tanto de toques com
                                      # confirmação de 3 candles (não só toques fracos).
                                      # Escopo: SÓ traçados — o "forte" das zonas
                                      # automáticas de Price Action (_rankear_niveis_sr,
                                      # já calibrado empiricamente) não muda.

# -----------------------------------------------------------------------------
# RASTREADOR DE TENDÊNCIA — 4 níveis (Modo Aprendizagem.txt, 2026-07-20)
# -----------------------------------------------------------------------------
# Cada nível roda o MESMO motor de análise de linha genérica
# (analisar_linha_generica) sobre a MESMA MME21 calculada uma única vez
# sobre o histórico completo — só a janela de análise (`janela=`) muda por
# nível. Nunca truncar o DataFrame por nível antes de calcular a MME21: ela
# é uma média recursiva (EMA via .ewm(adjust=False)), truncar o histórico
# antes do cálculo faria ela "recomeçar fria" sem o aquecimento anterior,
# dando um valor errado pros níveis mais curtos.
NIVEIS_RASTREADOR_TENDENCIA = {
    "maior": 5 * CANDLES_POR_PREGAO,   # 565 — 5 pregões
    "media": 2 * CANDLES_POR_PREGAO,   # 226 — 2 pregões
    "menor": 1 * CANDLES_POR_PREGAO,   # 113 — 1 pregão
    "micro": CANDLES_POR_PREGAO // 2,  # 56
}
JANELA_TENDENCIA_ATUAL = MME21_PERIODO  # 21 — "Tendência Atual" (Jesué, últimos 21 candles)

# Classificação de tendência POR NÍVEL do Rastreador (2026-07-21) — cada
# tier julga sua PRÓPRIA janela (deslocamento líquido da MME21 nessa janela,
# normalizado por ATR médio do período — mesma doutrina de limiar-em-
# múltiplos-de-ATR usada no resto do motor, nunca z-score/estatística
# abstrata). Substitui o bug real encontrado 2026-07-20: os 5 cards
# usavam um ÚNICO booleano 'lateral' global (de calcular_tendencia,
# janela_pivos=6 fixo, sem noção de tier), fazendo o card "Maior" (5
# pregões) copiar cegamente a leitura de curtíssimo prazo mesmo quando a
# MME21 mostrava tendência clara dentro da SUA PRÓPRIA janela de 565
# candles. Validado com dados reais de WDO (script scratchpad/
# backtest_20jul.py): limiar=3.0 separa bem tendência de consolidação nos
# 3 pontos testados (08/07, 16/07, 18/07/2026) sem exigir sqrt(janela) —
# um deslocamento de 3+ ATRs já é visualmente uma tendência pra qualquer
# trader, independente do tamanho da janela.
LIMIAR_TENDENCIA_RASTREADOR_ATR = 3.0

# Alinhamento de Médias (renomeado 2026-08-19 — nomenclatura de mercado
# genérica, sem vínculo a curso/professor específico, por proteção de
# direitos autorais; nome anterior "Método Prime") — setup próprio dentro
# do RASTREADOR DE TENDÊNCIA, separado da MME21 (Jesué: "é um setup
# diferente da MME21 que usamos") e do Price Action (S/R). 4 médias no
# gráfico de 5 minutos: MME9 (exponencial), VWAP (ancorada no dia), MMA20
# (aritmética), MMA200 (aritmética) — mais a "MME9-15m" (exponencial de 9
# períodos do fechamento do gráfico de 15 minutos, projetada de volta pro
# 5 minutos): leitura de onde o fluxo institucional de prazo mais longo
# defende posição no intraday (as outras 3 médias seriam referência de
# prazo mais curto/doméstico).
#
# Nomenclatura MMA/MME (2026-08-21, pedido do Jesué: "vamos colocar em
# português. MMA (Média Móvel Aritmética) e MME (Média Móvel
# Exponencial)") — mesma convenção que já batizava MME21 no Rastreador de
# Tendência, agora estendida pra cá; antes usava "MA"/"ME", mistura sem
# padrão nem em português nem em inglês.
ALINHAMENTO_MME_CURTA = 9
ALINHAMENTO_MMA_MEDIA = 20
ALINHAMENTO_MMA_LONGA = 200
ALINHAMENTO_MME9_15M_TIMEFRAME = '15min'
ALINHAMENTO_MME9_15M_PERIODO = 9

# Stop fixo do Alinhamento de Médias — "150 pontos de índice ou 5 para o
# mercado de dólar", nunca calculado por ATR/estrutura nessa metodologia,
# sempre esse valor fixo em pontos por ativo. WDO usa pontos de dólar (não
# pips — este setup, diferente do cTrader, nunca toca ativos em pips).
ALINHAMENTO_STOP_PONTOS = {'WIN': 150, 'WDO': 5}

# Heurística de formato de candle do Pivô Oculto — sem número exato
# publicado em lugar nenhum ("uma sombra muito grande"/"corpo pequeno"),
# então estes limiares são uma formalização própria (mesmo espírito de
# LIMIAR_TENDENCIA_RASTREADOR_ATR: um valor defensável, não uma regra
# externa) — sombra do lado do pivô >= 2x o corpo, sombra do lado oposto
# <= 25% do range total, corpo <= 35% do range total.
PIVO_OCULTO_RAZAO_SOMBRA_CORPO = 2.0
PIVO_OCULTO_SOMBRA_OPOSTA_MAX_PCT = 0.25
PIVO_OCULTO_CORPO_MAX_PCT = 0.35

# -----------------------------------------------------------------------------
# JANELAS DO PREGÃO — confirmado por Jesué em 30/06/2026
# -----------------------------------------------------------------------------
# O slug "prime" abaixo é só uma CHAVE INTERNA — já está gravado em
# trades/candles históricos persistidos (parquet, coluna `janela_pregao`),
# então NUNCA muda (evita migração de dado real). O rótulo exibido pro
# usuário vem de `NOMES_JANELA_DISPLAY` logo abaixo (2026-08-19,
# des-vinculação de nomenclatura de curso/professor: "Prime" → "Pós-
# Abertura" só na tela, o dado por trás continua o mesmo).
JANELAS_PREGAO = {
    "abertura": ("09:00", "09:30"),
    "prime":    ("09:30", "11:00"),
    "almoco":   ("11:00", "13:00"),
    "tarde":    ("13:00", "15:00"),
    "final":    ("15:00", "17:00"),
}

# Override de rótulo exibido — só pra slugs onde o nome derivado
# automaticamente (`slug.replace("_", " ").title()`, ver
# `diario_trade.listar_janelas`) não é o nome de mercado que queremos
# mostrar. Sem entrada aqui = usa o título automático normalmente.
# `prime_ny` é o par ajustado ao horário de NY do próprio `prime`
# (cadastro persistido tem os 2 conjuntos, ver `diario_janelas.parquet`
# — 5 janelas B3 + 5 versões "(NY)"), mesmo des-vinculação de nome.
NOMES_JANELA_DISPLAY = {
    "prime": "Pós-Abertura",
    "prime_ny": "Pós-Abertura (NY)",
}

# -----------------------------------------------------------------------------
# DIÁRIO DE TRADE — módulo de journal (planejado em 08/07/2026)
# -----------------------------------------------------------------------------
# Substitui o diário manual em Excel por um log estruturado no próprio
# dashboard. A migração de `CAMINHO_DIARIO_XLSM` é ÚNICA e UNIDIRECIONAL — lê
# o xlsm uma vez (script `migrar_diario_xlsm.py`), nunca escreve nele, nunca
# volta a lê-lo depois. Daqui pra frente todo trade novo é lançado só no app.

CAMINHO_DIARIO_XLSM = Path(
    r"C:\Users\jesue\OneDrive\Documentos\Trade\Operações\Diário de Trade 2026 MACRO.xlsm"
)

PASTA_DIARIO_IMAGENS = PASTA_BASE_PROCESSADA / "diario_imagens"

# R$ por ponto — usado no preview automático de Saldo Op. no formulário e na
# reconciliação contra o MT5 (que retorna profit em R$, não em pontos).
# BIT (futuro de Bitcoin da B3) derivado do próprio relatório do ProfitPro
# em 2026-07-28: a operação BITG26 de 19/02 fechou -700,00 pontos e
# -R$7,00 -> 0,01 R$/ponto. Sem esta entrada o P&L de BIT sairia ZERADO
# (`VALOR_PONTO.get(ativo, 0.0)`), silenciosamente.
# "MNQ 09-26" (Micro Nasdaq-100, NinjaTrader/Apex, 2026-08-12): US$2 por
# ponto de índice, confirmado na especificação de contrato da CME (não
# assumido) — 1 tick = 0,25 pontos = US$0,50. ATENÇÃO: a chave aqui é o
# nome EXATO do contrato (igual `ATIVOS_NINJATRADER`) — quando o contrato
# rolar (ex: vira "MNQ 12-26"), esta entrada, `MOEDA_ATIVO` e
# `UNIDADE_PONTUACAO_ATIVO` abaixo precisam da MESMA chave nova junto.
VALOR_PONTO = {"WIN": 0.20, "WDO": 10.0, "BIT": 0.01, "MNQ 09-26": 2.0}

# Moeda nativa de cada ativo (2026-08-05, parte mínima da Fase 4 do plano
# de integração cTrader trazida pra agora — sem isso, um saldo em USD
# somado como se fosse BRL corrompe silenciosamente a Expectativa
# Matemática/Saldo Líquido consolidados). WIN/WDO/BIT liquidam em BRL na
# B3; XAUUSD/EURUSD (conta cTrader, IC Markets) em USD. Consumido por
# `diario_trade.converter_usd_para_reais` — a visão consolidada do Diário
# sempre converte pra BRL usando o preço do WDO como proxy de câmbio
# (decisão do Jesué: não usa API de câmbio externa).
MOEDA_ATIVO = {"WIN": "BRL", "WDO": "BRL", "BIT": "BRL", "XAUUSD": "USD", "EURUSD": "USD",
               "MNQ 09-26": "USD",
               # forex Dukascopy (2026-09-01) — análise só, não operados
               "US100": "USD", "GBPUSD": "USD", "USDJPY": "USD"}

# Unidade de pontuação (Alvo/Stop/Resultado) por ativo — 2026-08-05, pedido
# do Jesué: "o XAUUSD (cTrader) geralmente traz resultados, alvos e stops
# em pips e não em pontos. Ajuste isso." WIN/WDO/BIT (B3, motor de features
# próprio) usam "pontos"; XAUUSD/EURUSD (cTrader, cotação decimal) usam
# "pips" — mesmo precedente de `MOEDA_ATIVO` acima (dict por ativo em vez
# de constante única), consumido só pra ROTULAR campos na UI (Novo Trade,
# detalhe do trade, Gerenciamento de Risco) — nunca converte o número em
# si, é decisão do próprio dado de origem (extrato cTrader já vem em pips).
UNIDADE_PONTUACAO_ATIVO = {"WIN": "pts", "WDO": "pts", "BIT": "pts", "XAUUSD": "pips", "EURUSD": "pips",
                            "MNQ 09-26": "pts",  # índice futuro, não par de câmbio -- pontos, não pips
                            "US100": "pts", "GBPUSD": "pips", "USDJPY": "pips"}

# Tamanho de 1 pip por ativo (Fase 3 cTrader, 2026-08-11) — nem a FIX nem a
# Open API da cTrader trazem o campo "Pips" pronto que o extrato importado
# usa (evitou o bug real 2026-08-06 de preço bruto ~100x errado). O sync ao
# vivo (`diario_trade.sincronizar_posicoes_ctrader`) calcula
# `resultado_pontos = delta_preco / TAMANHO_PIP[ativo]` — mesma convenção/
# escala de pips do import, decisão confirmada com o Jesué (não usar delta
# de preço bruto, que ficaria numa escala diferente do trade importado do
# mesmo ativo). WIN/WDO/BIT não entram aqui — usam `VALOR_PONTO` acima.
TAMANHO_PIP = {"XAUUSD": 0.01, "EURUSD": 0.0001,
               "GBPUSD": 0.0001, "USDJPY": 0.01}

# Teto de largura (px) aplicado a qualquer imagem salva no diário (upload ou
# colar do clipboard) — sem isso o volume de `diario_imagens/` cresce sem
# controle a cada print colado em resolução nativa.
DIARIO_IMAGEM_LARGURA_MAX = 1600

# Mídia do Cadastro de Estratégias (2026-08-28, upgrade modelado no ebook
# "5 Estratégias para o Gráfico de 1 Minuto") — ilustrações (diagramas do
# setup) e anexos (PDF/doc de estudo) por estratégia. Pasta PRÓPRIA, separada
# de `PASTA_DIARIO_IMAGENS` (que é presa ao naming `{id_trade}_{ativo}_
# {data}.png`/`rascunho_{id}_{seq}.png` de trade/posição) — evita qualquer
# colisão de regex/whitelist entre os dois domínios.
PASTA_ESTRATEGIA_MIDIAS = PASTA_BASE_PROCESSADA / "estrategia_midias"
PASTA_ESTRATEGIA_IMAGENS = PASTA_ESTRATEGIA_MIDIAS / "ilustracoes"
PASTA_ESTRATEGIA_ANEXOS = PASTA_ESTRATEGIA_MIDIAS / "anexos"

# Anexo de estudo (PDF/doc/txt) — não existia mecanismo de upload genérico
# (não-imagem) em lugar nenhum do sistema antes disto; extensão E tamanho
# são validados em `diario_trade.salvar_anexo_estrategia` antes de gravar
# qualquer byte em disco.
EXTENSOES_ANEXO_ESTRATEGIA_PERMITIDAS = {".pdf", ".doc", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg"}
ANEXO_ESTRATEGIA_TAMANHO_MAX_MB = 20

# Paciência da trava de `posicoes_abertas.parquet` para AÇÕES DO USUÁRIO
# (finalizar, salvar campo, colar print) — ver persistencia.lock_posicoes_abertas.
#
# Bug real 2026-07-27: "Finalizar e gravar" respondia "⚠ Ocupado" e o pop-up
# não fechava. Causa: `sincronizar_posicoes_abertas` segura esta trava
# ENQUANTO faz I/O no MT5 (`buscar_execucoes_periodo`, IPC reconhecidamente
# lento/instável neste ambiente), e isso roda a cada 3s em DOIS dashboards ao
# mesmo tempo. O orçamento anterior (8 × 0,15s = 1,2s) perdia essa disputa com
# frequência. 40 × 0,1s = até 4s de espera: invisível pra quem clicou (a ação
# é rara e interativa) e folgado o bastante pra atravessar um ciclo de sync
# lento. O sync automático NÃO usa estes valores — continua com o default
# `tentativas=1`, pulando o ciclo em silêncio quando ocupado.
DIARIO_LOCK_USUARIO_TENTATIVAS = 40
DIARIO_LOCK_USUARIO_ESPERA_S = 0.1

# -----------------------------------------------------------------------------
# GUARDA-CORPO OPERACIONAL DO DIÁRIO (2026-07-30)
# -----------------------------------------------------------------------------
# Todos os números abaixo vieram do estudo em `PLANO_DE_TRADE_AGOSTO_2026.md`
# sobre 210 operações reais — não são preferência, são o que a amostra mostrou.
# São AVISO, nunca bloqueio: o sistema não impede o Jesué de operar, só coloca
# na tela o que ele mesmo já concluiu quando estava frio. Mesmo princípio do
# Modo Aprendizagem — o sistema mede e mostra, quem decide é ele.

# Operações por dia. Dias de 1-2 trades somaram +R$ 328; dias de 3-4, -R$ 137;
# dias de 5 ou mais destruíram R$ 627 em apenas 12 dias — mais que a perda do
# ano inteiro. É o maior vazamento medido, e o de conserto mais simples.
DIARIO_LIMITE_TRADES_DIA = 2
# A partir daqui a tela fica vermelha (o "3º trade" que o plano manda evitar).
DIARIO_TRADES_DIA_CRITICO = 3
# Regra clássica de gerenciamento que ele já segue de forma inconsistente.
DIARIO_LIMITE_STOPS_DIA = 2

# Setups com expectativa positiva medida (n >= 8, positivos em TODOS os meses).
DIARIO_ESTRATEGIAS_VENCEDORAS = [
    "bounce_em_resistencia",   # n=19, +R$ 310, payoff 2,82
    "trowback_de_pivot",       # n=8,  +R$ 245, melhor expectativa (+30,62)
    "rompimento_de_suporte",   # n=17, +R$ 221, payoff 1,96
]
# Suspensos até revisão — não "proibidos para sempre", ver o plano.
DIARIO_ESTRATEGIAS_SUSPENSAS = [
    "bounce_em_suporte",          # n=23, -R$ 289, 13% de acerto
    "rompimento_de_resistencia",  # n=19, -R$ 211, 16%
    "alinhamento_de_medias",      # n=5,  -R$ 145, 0%
    "espadada",                   # n=3,  -R$ 95,  0%
    "bounce_mme21",               # n=23, -R$ 86 — vale como confluência, não como gatilho
]

# Contexto onde o dinheiro efetivamente apareceu: setup vencedor + WDO +
# almoço = 22 operações, +R$ 607 (+27,59/trade), contra -R$ 1.113 em todo o
# resto. Pós-abertura e tarde são negativos até nos melhores setups.
DIARIO_JANELA_PREFERIDA = "almoco"
DIARIO_ATIVO_PREFERIDO = "WDO"

# Checklist pré-trade — destilado do que deu certo. As 5 primeiras são filtro
# de entrada; se alguma falhar, a operação não deveria acontecer.
DIARIO_CHECKLIST_PRE_TRADE = [
    "Conta REAL conferida (não é o simulador)",
    "Não é dia de rolagem de contrato nem super-quarta",
    "Estou na janela do almoço (11h-13h)",
    "O setup está entre os 3 vencedores",
    "Se for COMPRA: é Trowback de Pivô?",
    "O nível tem 3+ toques ou vem do dia anterior",
    "Stop TÉCNICO atrás da estrutura (não financeiro)",
    "Ainda estou dentro do limite de operações do dia",
]

# Playbook (2026-08-02) — tolerância pra considerar que o Alvo/Stop do trade
# "seguiu" o Gerenciamento de Risco cadastrado na estratégia (dentro de X% do
# alvo/stop em pontos cadastrados). Primeiro palpite, mesmo espírito de
# ajustável de TOLERANCIA_SAIDA_FRACAO — revisar depois de ver casos reais.
PLAYBOOK_TOLERANCIA_RISCO_PCT = 0.10

# -----------------------------------------------------------------------------
# MODO APRENDIZAGEM — Fase 3.3 (2026-07-21): ajuste fino automático
# -----------------------------------------------------------------------------
# Thresholds de `diario_trade.avaliar_aderencia_tracados` (movidos de
# diario_trade.py pra ficar junto das outras constantes candidatas a ajuste
# fino) — primeiro palpite, não validado ainda contra casos reais.
ADERENCIA_SR_ATR_PRECISO = 0.15
ADERENCIA_SR_ATR_PROXIMO = 0.5

# Allowlist curada das constantes dos "blocos de força" elegíveis a ajuste
# fino AUTOMÁTICO (ver aprendizagem.py) — cada uma com limite de variação
# (fração do valor atual, ex.: 0.2 = ±20%) e a amostra mínima exigida antes
# de considerar qualquer sugestão pra ela. Curada manualmente (não é "todas
# as constantes numéricas do arquivo") — de propósito, deixa de fora:
# janelas de candles (mudam o SIGNIFICADO do que é medido, não a força do
# sinal), limiares de detecção de pivô/rompimento (mudam O QUE conta como
# evento, não o peso de um evento já detectado), e qualquer constante que já
# vem de pedido explícito do Jesué com um número específico (ex.:
# JANELA_RESPEITO_MME21=20, TOLERANCIA_TRACADO_MANUAL_ATR). Só pesos/limiares
# de composição de score são candidatos — mover esses não muda a doutrina,
# só afina o quanto cada fator pesa dentro dela.
#
# **Nada aqui é escrito automaticamente ainda** (2026-07-21) — a função
# `aprendizagem.rodar_recalibracao()` só CALCULA e LOGA o que ajustaria,
# nunca aplica de verdade. Escrever de fato é um passo futuro, só depois de
# acumular volume real de trades e Jesué revisar as primeiras sugestões —
# ver comentário no topo de aprendizagem.py.
AJUSTE_FINO_ALLOWLIST = {
    "LIMIAR_POSTURA_FAVORECE":  {"limite_variacao": 0.2, "amostra_minima": 50},
    "LIMIAR_POSTURA_AGUARDAR":  {"limite_variacao": 0.2, "amostra_minima": 50},
    "LIMIAR_POSTURA_FRACO":     {"limite_variacao": 0.2, "amostra_minima": 50},
    "AMPLITUDE_BLOCO_APROXIMACAO": {"limite_variacao": 0.2, "amostra_minima": 50},
    "AMPLITUDE_BLOCO_REJEICAO":    {"limite_variacao": 0.2, "amostra_minima": 50},
    "FATOR_ALVO_COMBUSTIVEL_MIN":  {"limite_variacao": 0.2, "amostra_minima": 50},
    "FATOR_ALVO_COMBUSTIVEL_MAX":  {"limite_variacao": 0.2, "amostra_minima": 50},
}

# -----------------------------------------------------------------------------
# BACKTESTING TICK A TICK — protótipo (spec_prototipo_backtesting_tick.md)
# -----------------------------------------------------------------------------
# PROVISÓRIO — calibrado empiricamente em 2026-08-03 olhando só a distribuição
# de amplitude de preço em janelas de 30s sobre o tick real de UM dia
# (WIN: p50=60pts/p90=140pts; WDO: p50=1.5pts/p90=2.5pts, tick mínimo
# 5pts/0.5pts respectivamente) — não é validação contra exemplos reais de
# violino/estopada julgados pelo Jesué olhando o gráfico, que é o padrão de
# validação deste projeto (ver feedback_empirical_validation). Ajustar assim
# que houver alguns casos revisados na aba Backtesting.

# Janela ao redor do timestamp exato de entrada/saída usada para julgar
# "qual era o melhor preço disponível" (qualidade de fill) — curta de
# propósito: é sobre a EXECUÇÃO, não sobre para onde o mercado foi depois.
TICK_JANELA_QUALIDADE_SEGUNDOS = 15

# Violino = ida-e-volta rápida (amplitude >= limiar, no intervalo <= janela)
# — acima do ruído normal de tick, não um movimento direcional real.
TICK_VIOLINO_LIMIAR_PONTOS = {"WIN": 100.0, "WDO": 2.0}
TICK_VIOLINO_JANELA_MAX_SEGUNDOS = 45

# "Correto mas estopado": depois do stop batido, o preço precisa reverter
# pelo menos este tanto na direção da tese original, dentro da janela em
# minutos, para contar como "a tese estava certa, só o stop foi curto".
TICK_ESTOPADO_LIMIAR_PONTOS = {"WIN": 80.0, "WDO": 1.5}
TICK_ESTOPADO_JANELA_MINUTOS = 15


# -----------------------------------------------------------------------------
# REPLAY (Diário de Trade — replay de 1 operação e "Replay do Dia") —
# reconstrução tick a tick sobre candle M5 "formando ao vivo" (ver
# replay_tick.py). Candles fechados vêm sempre do parquet de candle já
# persistido, nunca de tick — só o candle corrente é calculado a partir da
# fatia de tick do bucket em formação.
# -----------------------------------------------------------------------------

# Só WIN/WDO têm pipeline de backfill de tick (mt5_loader.buscar_ticks_periodo,
# ver run_backtest.py --backfill-ticks) — cTrader (XAUUSD/EURUSD) e BIT não têm
# tick persistido, Replay fica indisponível pra eles (mesmo gate da aba
# Backtesting).
ATIVOS_COM_TICK_PERSISTENCIA = ["WIN", "WDO"]

REPLAY_BUCKET_SEGUNDOS = 300  # largura do candle "vivo" = M5, mesmo padrão do resto do sistema

# Janela de contexto ao redor de entrada/saída pro replay de 1 trade (o
# scaffold de barras fechadas é sempre o DIA INTEIRO — só a janela de
# tick/range inicial de zoom é recortada).
REPLAY_PADDING_TRADE_MINUTOS = 10

# Teto de segurança pra logar/alertar antes do limite empírico de ~166-184
# barras do bundle vendorizado da Lightweight Charts (ver lwchart_backtest.js).
REPLAY_MAX_BARS_SEGURANCA = 150

# Ladder de velocidade do playback — multiplicador sobre o delta REAL entre
# ticks consecutivos (não um "N ticks por frame" fixo: preserva o ritmo real
# do mercado, rápido em notícia, lento no almoço).
REPLAY_VELOCIDADES = [1, 2, 5, 10, 25, 50]
