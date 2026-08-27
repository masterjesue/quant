# Investigação — crash ao abrir financialjuice.com (2026-08-07)

## Sintoma reportado

Jesué reportou que, toda vez que o navegador automatizado tentava abrir
financialjuice.com nesta sessão, o app do Claude quebrava — a ponto de
precisar reinstalar 3 vezes.

## O que eu estava fazendo no momento

Tentando extrair o embed code do widget "Headlines" do financialjuice.com
(pesquisa pro painel visual de manchetes, ver `SCOPO_SESSAO_2026-08-07.md`).
No processo, o Browser pane ficou instável — várias chamadas
`preview_start`/`navigate`/`get_page_text` retornaram "No preview is
open", e eu reabri o preview repetidamente (pelo menos 5x em poucos
minutos) até conseguir interagir com a página de verdade.

## Evidência encontrada (sem reabrir o site — só leitura de processos/logs)

**1. Múltiplos processos `chrome.exe` acumulados, sem limpeza:**

```
Get-Process chrome → 8+ processos simultâneos, iniciados em horários
diferentes (14:18, 14:35, 14:39, 14:41) — memória combinada só desses
processos: ~1,5 GB. Um único deles sozinho usando 464 MB.
```

Isso bate com o padrão de eu ter chamado `preview_start` repetidamente
sem confirmar que a instância anterior tinha sido encerrada antes de
abrir a próxima — cada chamada aparentemente subiu um processo Chrome
novo, empilhando.

**2. Todos os processos `claude` reiniciaram ao mesmo tempo (14:45:1x-14:45:3x)**
— consistente com o app inteiro tendo travado/reiniciado nesse horário
(o reinício que o Jesué fez).

**3. O log de eventos do Windows (`Application`, provedor `Windows Error
Reporting`) mostra um pico real e concentrado de `LiveKernelEvent`
(evento de nível de KERNEL, não só um app individual travando):**

```
09:55 → 11 eventos   (fora da janela do problema)
13:46 → 11 eventos   (fora da janela do problema)
14:11 →  1 evento
14:15 → 11 eventos
14:16 → 22 eventos
14:18 → 11 eventos
14:20 → 22 eventos
```

67 eventos concentrados entre 14:11-14:20 (~9 minutos) — exatamente a
janela em que eu estava tentando repetidamente abrir o
financialjuice.com. Fora dessa janela, o mesmo tipo de evento aparece em
volume bem menor (11, isolado).

**4. O código do evento (`P1: 141`) corresponde a `VIDEO_TDR_TIMEOUT_
DETECTED`** — o mecanismo do Windows (TDR — Timeout Detection and
Recovery) que reseta o driver de vídeo quando ele trava/demora demais
pra responder. A placa é uma **AMD Radeon integrada** (drivers de
fevereiro/2026, não desatualizados; timeout TDR no valor padrão do
Windows, ~2 segundos — bem apertado).

## Causa mais provável (hipótese fundamentada, não 100% certa)

financialjuice.com é um terminal de dados financeiros em tempo real
(ticker ao vivo, widget de "Voice" com alerta sonoro, múltiplos
gráficos/widgets simultâneos) — uma página muito mais pesada em GPU do
que qualquer outra que abri nesta sessão (ex: a página do TradingView,
que abri sem problema nenhum). Combinado com eu ter empilhado várias
instâncias do Chrome sem fechar as anteriores (por causa da instabilidade
do preview, que me fez chamar `preview_start` de novo repetidas vezes),
a carga de composição gráfica simultânea provavelmente estourou a
capacidade da GPU integrada da sua máquina — o Windows detectou o driver
travado e forçou um reset (TDR). Um reset de driver de vídeo pode
derrubar TUDO que depende de aceleração gráfica ao mesmo tempo, inclusive
o próprio app do Claude (que também é acelerado por GPU) — não só a aba
do navegador automatizado. Isso explica o app "quebrando" de verdade, não
só a ferramenta de navegador dando erro.

## O que eu vou evitar daqui pra frente

- **Não vou abrir financialjuice.com de novo nesta sessão** — já tenho o
  embed code do widget que precisava (extraído com sucesso antes da
  instabilidade começar, registrado em `SCOPO_SESSAO_2026-08-07.md`),
  então não preciso voltar lá pra implementar nada.
- Se alguma verificação visual do widget do FinancialJuice for
  necessária no futuro, o mais seguro é você mesmo abrir num navegador
  comum (fora do Claude), não pelo Browser pane automatizado.

## O que fica de fora do meu alcance (não é código, é ambiente)

Isso é uma questão de hardware/driver, não um bug no `dashboard.py` nem
em nada que eu tenha escrito nesta sessão. Não vou mexer em configuração
de driver de GPU/registro do Windows por conta própria — se você quiser
investigar mais fundo (atualizar driver AMD, checar temperatura/uso de
GPU), isso é uma decisão sua.
