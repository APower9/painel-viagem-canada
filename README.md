# Painel de voos · Viagem Canadá

Busca voos de **ida e volta** saindo de **Porto (OPO)** ou **Lisboa (LIS)** para **Vancouver (YVR)** no **Google Flights** (via SerpApi):

- Ida em **20/01/2027**
- Volta em **31/01/2027**
- Limite: **€950 por pessoa**, ida e volta
- Destaque ⭐: opções **abaixo de €750** (painel e Telegram; ajuste em `highlight_below_eur`)

Os voos dentro do limite são enviados de hora em hora ao grupo do Telegram **Viagem Canada**. O painel (GitHub Pages) mostra o menor preço por combinação de datas, a evolução dos preços e a lista de voos.

Painel: https://apower9.github.io/painel-viagem-canada/

## Como a busca funciona

Três estratégias, todas em rodízio (as buscas verificadas há mais tempo vão primeiro):

1. **Ida e volta** (uma busca por combinação de datas). Porto e Lisboa entram na mesma consulta.
2. **Duas passagens só de ida** (uma busca por data de ida e uma por data de volta). A ida mais barata é combinada com a volta mais barata; muitas vezes sai mais barato que o ida e volta.
3. **Aeroportos alternativos**: além de Vancouver (YVR), busca Seattle (SEA, ~3h de ônibus/trem) e Bellingham (BLI, ~1h). Essas opções aparecem marcadas com 📍, e é preciso somar o transporte terrestre.

Opções com escala ou chegada nos EUA aparecem com 🇺🇸: exigem ESTA ou visto americano.

Com as datas atuais são 3 buscas no rodízio, e cada execução (até 4 buscas) atualiza todas. Consumo: ≈ **72 buscas por dia** se rodar de hora em hora. As buscas param sozinhas depois da data de ida.

**Exploração de hubs**: em *Actions → Monitor de voos → Run workflow*, marque **explorar** para comparar ida e volta a partir de Madri, Barcelona, Londres, Paris, Amsterdã, Frankfurt, Munique, Zurique, Dublin e Reykjavik numa data representativa (~11 buscas, não envia Telegram).

**Mensagens**: o Telegram recebe o informativo quando há opção até o limite. As primeiras execuções (`empty_notifications` no config) mandam as mais baratas mesmo acima do limite.

## Configuração

Secrets em **Settings → Secrets and variables → Actions**:

| Secret | Onde conseguir |
|---|---|
| `SERPAPI_KEY` | https://serpapi.com → crie a conta → **Dashboard → Your Private API Key** |
| `TELEGRAM_BOT_TOKEN` | @BotFather no Telegram → `/newbot` |
| `TELEGRAM_CHAT_ID` | `python scripts/get_chat_id.py TOKEN_DO_BOT`, depois de adicionar o bot ao grupo e mandar uma mensagem lá |

Variável (aba **Variables**): `PAINEL_URL` = endereço do painel, para o link aparecer na mensagem.

Para rodar na hora: **Actions → Monitor de voos → Run workflow**.

## Ajustes (`config.json`)

| Campo | O que faz |
|---|---|
| `origins` | aeroportos de saída (`["OPO", "LIS"]`) |
| `departure_from` / `departure_to` | janela de ida |
| `return_from` / `return_to` | janela de volta |
| `max_price_eur` | limite por pessoa, ida e volta |
| `queries_per_run` | consultas por hora (mais = cobertura mais rápida, mais custo) |
| `coverage_window_hours` | janela usada para calcular a cobertura exibida |
| `max_flights_in_message` | quantos voos listar na mensagem |
| `notify_when_empty` | `true` = manda mensagem toda hora mesmo sem voos no limite |

## Testar localmente

```
python scripts/monitor.py --mock --no-send --queries 30   # dados de exemplo, sem Telegram
cd docs; python -m http.server 8000                        # abra http://localhost:8000
```
Depois do teste, desfaça os dados com `git checkout -- docs/data` e apague `docs/data/combos.json`.

## Limitações

- O preço é o total ida e volta por adulto, em classe econômica. Os detalhes do voo de volta (horário, escalas) exigiriam uma segunda consulta paga por voo, então não aparecem. O link abre a busca no Google Flights.
- Preços mudam rápido; confirme sempre no site antes de comprar.
- O agendamento do GitHub Actions pode atrasar ou pular execuções em horários de pico.
