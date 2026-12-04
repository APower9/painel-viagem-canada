# Painel de voos · Viagem Canadá

Busca voos de **ida e volta** saindo de **Porto (OPO)** ou **Lisboa (LIS)** para **Vancouver (YVR)** no **Google Flights** (via SerpApi):

- Ida entre **18/12/2026 e 25/12/2026**
- Volta entre **01/01/2027 e 03/01/2027**
- Limite: **€950 por pessoa**, ida e volta

Os voos dentro do limite são enviados de hora em hora ao grupo do Telegram **Viagem Canada**. O painel (GitHub Pages) mostra o menor preço por combinação de datas, a evolução dos preços e a lista de voos.

Painel: https://apower9.github.io/painel-viagem-canada/

## Como a busca funciona (rodízio)

São 48 combinações (2 origens × 8 datas de ida × 3 datas de volta), e cada uma é uma consulta paga na SerpApi. Para não estourar a cota, cada execução de hora em hora consulta só **4 combinações**, sempre as que estão há mais tempo sem verificação. Todas são revisadas a cada ~12 horas. A mensagem de cada hora traz os melhores preços conhecidos, e o painel mostra quando cada voo foi verificado.

Consumo: 4 consultas/hora × 24 h ≈ **96 por dia**, cerca de 2.000 até 25/12, quando as buscas param sozinhas. Combinações com data de ida já passada saem do rodízio.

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
