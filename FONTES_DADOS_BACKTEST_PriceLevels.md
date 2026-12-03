# Fontes de dados históricos — Backtest Price Levels Anticovardia

> Levantamento de 2026-09-01. Objetivo: alimentar o backtest de
> `BACKTEST_Price_Levels_Anticovardia.md` nos timeframes **5m, 1m e 15s**,
> alvo ≥5 anos, ativos WDO / WIN / XAUUSD / US100 (proxy MNQ) / EURUSD.
>
> **Pesquisa web ao vivo não disponível nesta sessão** (WebSearch/WebFetch
> bloqueados em "don't ask mode"). O que segue vem de conhecimento de base
> (corte jan/2026) + sondagem direta das plataformas conectadas aqui.
> Marcado com ⚠️ o que precisa de confirmação online.

---

## 1. O que já temos em `data/` (2026-09-01)

| Arquivo | Ativo | TF | Cobertura | Origem / limite |
|---|---|---|---|---|
| `csv/WINFUT_F_0_5min.csv` | WIN contínuo | 5m | 2024-07-01 → 2026-06-30 (~2 anos) | ProfitChart, ~56k linhas |
| `csv/WDOFUT_F_0_5min.csv` | WDO contínuo | 5m | 2024-07-01 → 2026-06-30 | idem |
| `WINFUT_F_0_1min.csv` | WIN contínuo | 1m | 2025-12-11 → 2026-09-01 (179 pregões) | ProfitChart, **bateu 100k linhas** (teto de export) |
| `WDOFUT_F_0_1min.csv` | WDO contínuo | 1m | 2026-03-02 → 2026-09-01 (128 pregões) | ProfitChart |
| `BITFUT_F_0_1min.csv` | BIT contínuo | 1m | 2026-05-15 → 2026-09-01 | ProfitChart, bateu 50k |
| `MNQ 09-26.Last.txt` | MNQ (CME real) | tick | **2026-08-23 → 2026-08-27 (4 dias)** | NinjaTrader/Rithmic, 6,5M ticks, 333 MB — teto de retenção de tick do feed |
| `base_processada/*_candles.parquet` | WIN/WDO/XAU/EUR | 5m | ~2 anos (WIN/WDO), ~1 ano (XAU/EUR) | pipeline atual |

**Formato dos CSV 1m ≠ 5m:** os 1m usam vírgula decimal (`182355,00`) e
sem separador de milhar; os 5m usam ponto de milhar (`173.800`). O
`csv_loader.py` vai precisar detectar os dois.

**Times & Trades / tick do ProfitChart:** exportável ("T&T" → salvar), mas
janela curta por vez (poucos dias, some ao trocar o range). Serve pra 15s
recente, não pra histórico.

---

## 2. Sondagem das plataformas conectadas aqui

### MT5 / BTG (conta 13372735) — só B3
| TF | Retenção real (medido) |
|---|---|
| 5m | ~6 meses por contrato datado. Costura WINV25→WINZ25→WINJ26… chega a ~2 anos, **com buracos** (WDOV25 veio ralo) |
| 1m | **~25–30 dias por contrato.** Contratos vencidos ficam **não-selecionáveis** — não dá pra costurar pra trás |
| tick | **só o contrato-fronte atual, últimos ~30–40 dias** (WDOU26 ok até ~20 dias; WINQ26 vencido já sem tick) |

Não carrega XAUUSD nem Nasdaq (só B3 + BDRs). **Não serve pra histórico fundo.**

### NinjaTrader (Apex/Rithmic) — MNQ real
- ATI só faz conta/posição/ordem. **Sem API de candle/tick histórico** pela ponte.
- Export manual (o que o Jesué fez): **~4 dias de tick** é o teto do Rithmic pra tick.
  Minuto costuma ir mais fundo (⚠️ confirmar quantos dias/anos o "Days to load"
  do Rithmic entrega — tipicamente meses a 1–2 anos pra M1).

### cTrader / IC Markets (OpenAPI, autorizado) — XAU / EUR / US100
| Ativo | 5m | 1m | tick |
|---|---|---|---|
| **XAUUSD** | ✅ **472.697 barras, desde 2020-01-01** | ✅ confirmado desde ≥2021 | ✅ **tick desde ≥2022-07** (~160k/dia em 2022, ~450k/dia em 2026) |
| **EURUSD** | ✅ **497.694 barras, desde 2020-01-01** | ✅ idem | ✅ provável mesmo alcance (mesmo feed) |
| **US100** (`USTEC`) | ✅ **609.172 barras, desde 2018-01-01** (mais fundo que XAU/EUR!) | ⚠️ provável mesmo alcance | ⚠️ a medir |

- **Tick cTrader medido:** dias-amostra de 2022 a 2026 voltaram cheios
  (2022-07-22 = 163.383 ticks; 2026-08-27 = 448.298). Backfill de 6 dias ×
  bid+ask levou ~3,5 min → **um backfill de anos é viável em blocos**.
  → **15s de XAU/EUR: agregar do tick cTrader, sem precisar de fonte externa.**
- **2020-01-01 é o limite REAL do Spotware pra XAU/EUR** (não é piso do
  loader — USTEC no mesmo feed volta até 2018-01-01). Pré-2020 de XAU/EUR
  só via Dukascopy.
- Barras cTrader **não têm volume** (só OHLC). O roll da spec (§3) vira
  "1º vencimento + roll documentado por calendário/OI", não por volume.
- É CFD: XAU/EUR spot 24/5; US100 é índice CFD ~23h/dia, **sem RTH e sem
  settlement de bolsa** → US100 é proxy do MNQ com essas ressalvas (a spec
  §13 quer RTH 09:30 ET; dá pra recortar a janela RTH do CFD na análise).

---

## 3. Fontes externas por ativo

### `dukascopy-python` — PESQUISADO E TESTADO AO VIVO (2026-09-01)

Lib pip (`pip install dukascopy-python`, v4.0.1, Python ≥3.10). `fetch(instrument,
interval, offer_side, start, end)` — fatia em blocos de 30.000 barras sozinha
(`limit=30_000`, `max_retries=7`), sem OAuth.

- **Intervals:** `TICK`, `SEC_1/10/30`, `MIN_1/5/10/15/30`, `HOUR_1/4`, `DAY_1`+.
  **Não tem 15s nativo** → puxar `SEC_1` ou `TICK` e reamostrar no pandas.
- **Colunas:** OHLC = `open,high,low,close,volume`; tick = `bidPrice,askPrice,
  bidVolume,askVolume`. Um lado por chamada.
- **Instrumentos** (`dukascopy_python.instruments`): `..._EUR_USD`="EUR/USD",
  `..._XAU_USD`="XAU/USD", `..._IDX_AMERICA_E_NQ_100`="E_NQ-100" (Nasdaq índice).
  Strings cruas fora dessa lista **não funcionam** (`TypeError`).
- **BUG:** se chamar `fetch()` sem `end`, entra em loop infinito. Sempre passar `end`.

**Profundidade REAL testada (a lib usa o endpoint `freeserv.dukascopy.com`,
NÃO o arquivo bi5 completo — e o alcance varia por instrumento):**
| Instrumento (via lib) | Testado |
|---|---|
| **XAU/USD** M1 | ✅ funciona desde **2003** (921 barras em jun/2003) |
| **EUR/USD** M1 | ❌ **VAZIO em 2003/2005/2007/2010**; só funciona de ~**2014** pra frente |
| **E_NQ-100** M1 (Nasdaq) | ~2014+, **com buracos** (2017 voltou vazio) |
| tick / SEC_1 recente | ✅ ok (29k ticks/2h; 3,5k barras SEC_1/h) |

→ A lib **serve bem pra XAUUSD** (2003→) e pra qualquer coisa recente, mas
**NÃO entrega EUR/Nasdaq fundo** — o endpoint dela é limitado.

### Dukascopy **arquivo bi5** — a fonte funda de verdade

Arquivos públicos `datafeed.dukascopy.com/datafeed/<SYM>/<AAAA>/<MM 0-index>/<DD>/<HH>h_ticks.bi5`
— registros de tick de 20 bytes, LZMA (`lzma` da stdlib). É o que o
`dukascopy-node` (JS) usa. **Confirmado ao vivo:** `USATECHIDXUSD` (Nasdaq)
tem tick desde **set/2011** (baixei 1898 ticks de 2011-09-20). EUR/XAU desde
**2003** (documentado; não confirmei ao vivo — servidor deu 503 sob carga).
- Precisa **paciência** (429/503 sob rajada) — usar downloader pronto:
  **TickVault** (retry, resume, gap-detection, rotação de proxy),
  **duka**, ou **forexpy**. Node não está instalado nesta máquina.
- Do tick monta-se **qualquer** timeframe: 15s, 1m, 5m — tudo de uma fonte.

**Comparação direta (a pergunta do Jesué):**
| | cTrader (IC Markets) | Dukascopy bi5 |
|---|---|---|
| XAU/EUR tick+barras | 2020–2022 | **2003 (~23 anos)** |
| Nasdaq (USATECHIDXUSD) | M5 desde 2018 | **tick desde 2011 (~14 anos)** |

**Ressalva:** Dukascopy é feed **spot/CFD**, não futuro de bolsa — irrelevante
pro estudo de % de reação (é o tipo de referência que o método usa). Anos
2003–2006 mais ralos; sólido de ~2007+.

### XAUUSD / EURUSD — outras fontes
| Fonte | O que dá | Custo | Nota |
|---|---|---|---|
| **HistData.com** | M1 e "tick" (~1s); EUR desde 2000, XAU desde ~2009 | grátis | ZIP mensal CSV; alternativa se Dukascopy cair |
| **cTrader (temos)** | M5+M1 desde 2020, tick desde ~2022 | grátis, já conectado | usar só se quiser o preço EXATO da IC Markets que o Jesué opera |
| **TrueFX** | tick majors desde 2009 | grátis | XAU só recente |

**Recomendado: `dukascopy-python` como fonte primária de XAU/EUR/Nasdaq**
(5m, 1m e tick→15s, tudo desde 2003/2011). cTrader vira reserva.

### MNQ / Nasdaq-100 futuro — precisa de dado CME
- **MNQ (Micro) só existe desde maio/2019.** Antes, só **NQ (E-mini, desde 1999)**.
  Pra um estudo de % de reação, NQ e MNQ são idênticos em preço → usar **NQ contínuo**
  pré-2019 e emendar MNQ é perfeitamente válido.
| Fonte | O que dá | Custo |
|---|---|---|
| **FirstRate Data** (firstratedata.com) | NQ/MNQ contínuo 1-min desde ~2008, tick disponível, ajuste por roll documentado | pago barato (~US$ 50–150 pacote) — **melhor custo/benefício pra futuros** |
| **Databento** (GLBX.MDP3) | CME Globex trades/1-min/book; MNQ 2019+, NQ ~2010+ | pay-as-you-go (crédito grátis inicial), API boa |
| **Kibot** | NQ 1-min/tick | amostras grátis, full pago |
| **NinjaTrader + Kinetick / Rithmic** | M1 fundo (⚠️ confirmar), tick ~semanas | já temos o feed Apex; tick limitado |
| **US100 CFD via cTrader** (temos) | M5+M1 desde ~2020, grátis | proxy aprovado pelo Jesué; recortar RTH na análise |
| TradingView (NQ1!) | contínuo | export limitado (~20k barras) |

**Recomendado:** US100 (cTrader) pro 5m/1m já; se quiser o MNQ *de verdade*
com 5+ anos e RTH real → **FirstRate Data** (NQ+MNQ, 1-min, barato) ou
**Databento**. O export de 4 dias do NinjaTrader serve pro 15s recente.

### WIN / WDO (B3) — o gargalo real
Não existe fonte **grátis e funda** de intraday de futuros da B3.

| Fonte | O que dá | Custo | Nota |
|---|---|---|---|
| **ProfitChart (temos)** | contínuo `_F_0`; export por **blocos de data** | grátis (assinatura Nelogica) | 5m: ~2 anos num export; 1m: ~9 meses. **Exportando em janelas sucessivas dá pra ir mais fundo** — trabalho manual, mas é o caminho grátis. ⚠️ até onde a base da Nelogica vai (provável 2015–2017 pra 1m do contínuo) |
| **ProfitChart T&T** | tick, janela curta | grátis | só 15s recente |
| **MT5 outros brokers B3** (Clear, Rico, XP, Modal, Genial, Órama) | retenção varia | grátis | alguns guardam mais que o BTG; ⚠️ nenhum costuma passar de ~1–2 anos de M1 |
| **Cedro Technologies / CMA Series** | intraday histórico B3 profundo, API | pago (vendor BR) | caminho "profissional" se 5 anos de B3 for inegociável |
| **TradingView** (WIN1!/WDO1! ou via broker) | contínuo | pago, export limitado | |
| **Nelogica direct / Tryd** | igual Profit | grátis/assinatura | |
| **Bloomberg / Refinitiv** | tudo | institucional | |
| Repositórios comunitários (GitHub) | dumps esparsos de WIN/WDO | grátis | ⚠️ qualidade/cobertura incertas — verificar caso a caso |

**Settlement / preço de ajuste (Baseline B da spec §2):**
- A B3 publica o **ajuste diário dos contratos futuros** — histórico grátis
  no site da B3 ("Serviços > Market Data > Consultas > Mercado de
  Derivativos > Ajustes do Pregão") e nos **Boletins Diários (BDIN)** /
  arquivos UP2DATA. Formato tabular/PDF, precisa parser. ⚠️ Confirmar a
  profundidade da série web (o arquivo diário existe há muitos anos; a
  consulta web costuma dar 1 dia por vez, mas há série histórica em
  `arquivos.b3.com.br`).
- Sem isso, roda **só Baseline A (fechamento)** — que a própria spec (§13)
  diz ser a origem do método (Paulinho Lima usa fechamento anterior).

---

## 4. Plano recomendado (por ativo × timeframe)

| Ativo | 5m | 1m | 15s |
|---|---|---|---|
| **XAUUSD** | cTrader (2020→) ✅ | cTrader (2021→) ✅ | **cTrader tick (2022→) → agrega 15s** ✅ (Dukascopy só se quiser pré-2022) |
| **EURUSD** | cTrader ✅ | cTrader ✅ | cTrader tick → 15s ✅ |
| **US100** (`USTEC`) | cTrader (2018→) ✅ | cTrader ⚠️ | cTrader tick ⚠️medir |
| **MNQ real** (opcional) | FirstRate/Databento (NQ+MNQ) | idem | export NinjaTrader 4 dias (janela recente) |
| **WIN** | ProfitChart em blocos → alvo 4–5 anos | ProfitChart em blocos | ProfitChart T&T (janela recente) ou MT5 tick fronte (~30d) |
| **WDO** | idem WIN | idem WIN | idem WIN |
| **Baseline B** | parser de ajuste da B3 (arquivos.b3.com.br) — só se A≈B se mostrar relevante | — | — |

**Realismo sobre 15s + 5 anos:** só XAU/EUR (via Dukascopy) chegam perto.
Pra WIN/WDO/US100/MNQ, **15s vira estudo de janela recente (1–3 meses)** —
o suficiente pra ver se a reação de 15s difere qualitativamente da de 1m/5m,
que é a pergunta real.

---

## 5. Decisões tomadas (2026-09-01)

- **B3 (WIN/WDO): fica com ~2 anos.** Não re-exporta bloco a bloco pra ir mais
  fundo. Cobertura efetiva: 5m ~2 anos (jul/24→jun/26); 1m ~9 meses WIN /
  ~6 meses WDO (o que o export de 100k linhas deu). 15s de B3: janela recente
  via tick do ProfitChart T&T ou MT5.
- **MNQ: fica no proxy US100 por enquanto.** MNQ real é desafio pra depois.
  Export de 4 dias do NinjaTrader guardado pra janela recente de 15s.
- **Baseline B: PENDENTE.** Provável só Baseline A na v1.
- **Fonte de XAU/EUR/US100/GBP/JPY = Dukascopy** (arquivo bi5), NÃO cTrader.
  Muito mais fundo (2003 vs 2020). cTrader fica só pra cotação ao vivo de
  XAU/EUR.

## 6. Motor Dukascopy — IMPLEMENTADO v1 (2026-09-01)

`dukascopy_loader.py` — baixa o arquivo bi5 diário `BID_candles_min_1.bi5`,
decodifica (LZMA, registro 24 B `>iiiii f` = offset_seg, O, C, L, H, vol;
preço inteiro ÷ escala), agrega **M1→M5**. Contrato de saída idêntico ao
`ctrader_openapi_loader`. Backoff exponencial + teto de 4 workers (o servidor
dá 429/503 sob rajada).

- `python run_backtest.py --setup-dukascopy [--anos N]` (padrão 8; `--anos 0`
  = tudo). Registra US100/GBPUSD/USDJPY no catálogo, baixa, calcula features,
  salva parquet. **Sobrescreve** `XAUUSD_candles.parquet`/`EURUSD_candles.parquet`.
- `python run_backtest.py --atualizar-dukascopy` — rebaixa a cauda (10 dias)
  e mescla.
- Config em `config_backtest.py` (`DUKASCOPY_*`, `ATIVOS_DUKASCOPY`).
- Formato validado ao vivo (Passo 0): EURUSD ÷1e5, XAUUSD ÷1e3, US100 ÷1e3,
  ordem O,C,L,H. `_min_5` não existe (agregamos). EURUSD/XAUUSD desde 2003,
  US100 desde ≥2011.

**Ainda M5-só.** Tick / 1m / 15s / painel Forex dedicado = Fase 2, ver
`PENDENCIAS.md` (item P1) — `baixar_ticks()` já é stub documentado.

## 7. Próximos passos

1. **Rodar o backfill Dukascopy** — `python run_backtest.py --setup-dukascopy`
   (8 anos; `--anos 0` = tudo desde 2003). ⚠️ **NÃO rodou ainda nesta sessão**:
   o `datafeed.dukascopy.com` está retornando 503 pra tudo (rate-limit
   por-IP disparado pelas dezenas de sondagens da pesquisa de hoje). O
   engine foi validado unitariamente (formato, escala, agregação M5,
   features, persist). Rodar quando o limite resetar (~1h, ou amanhã).
   Os parquets de XAUUSD/EURUSD (cTrader) seguem INTACTOS até o backfill.
2. **Claude:** `csv_loader` — reconhecer o formato dos CSV 1m (vírgula decimal)
   além do 5m (ponto-milhar). [pro lado B3 do backtest]
3. **Claude:** motor do backtest Price Levels em `estudos/` (ainda não existe).
4. **Jesué (aberto):** Baseline B vale o parser da B3, ou só Baseline A na v1?
