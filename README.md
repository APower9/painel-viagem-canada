# Painel de voos · Viagem Canadá

Busca, de hora em hora, voos de **ida e volta** saindo de **Porto (OPO)** ou **Lisboa (LIS)** para **Vancouver (YVR)**:

- Ida entre **18/12/2026 e 25/12/2026**
- Volta entre **01/01/2027 e 03/01/2027**
- Limite: **€950 por pessoa**, ida e volta

Os voos dentro do limite são enviados ao grupo do Telegram **Viagem Canada**, e o painel (GitHub Pages) mostra o menor preço por combinação de datas, a evolução dos preços e a lista de voos.

Tudo roda no GitHub Actions, de graça, com o computador desligado. As buscas param sozinhas depois de 25/12/2026.

## Configuração (uma vez só)

### 1. Token da Travelpayouts (preços)
1. Crie uma conta grátis em https://www.travelpayouts.com
2. Em **Profile → API token**, copie o token.

### 2. Bot do Telegram
1. No Telegram, fale com **@BotFather** → `/newbot` → escolha um nome. Copie o **token** que ele devolve.
2. Adicione o bot ao grupo **Viagem Canada**.
3. Envie qualquer mensagem no grupo (ex.: `/start@NomeDoSeuBot`).
4. No PowerShell, nesta pasta, descubra o id do grupo:
   ```
   python scripts/get_chat_id.py SEU_TOKEN_DO_BOT
   ```
   Copie o número do grupo (começa com `-100…` ou `-`).

### 3. Repositório no GitHub
1. Crie um repositório (pode ser privado, mas o GitHub Pages grátis exige **público**; com plano Pro funciona privado).
2. Envie esta pasta para ele.
3. Em **Settings → Secrets and variables → Actions**:
   - **Secrets**: `TRAVELPAYOUTS_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - **Variables** (opcional): `PAINEL_URL` = endereço do painel (ex.: `https://SEU_USUARIO.github.io/NOME_DO_REPO/`), para o link aparecer na mensagem.
4. Em **Settings → Pages**: *Deploy from a branch* → branch `main`, pasta `/docs`.
5. Em **Actions → Monitor de voos → Run workflow** para rodar a primeira busca na hora.

## Ajustes

Tudo fica em `config.json`:

| Campo | O que faz |
|---|---|
| `origins` | aeroportos de saída (`["OPO", "LIS"]`) |
| `departure_from` / `departure_to` | janela de ida |
| `return_from` / `return_to` | janela de volta |
| `max_price_eur` | limite por pessoa, ida e volta |
| `max_flights_in_message` | quantos voos listar na mensagem |
| `notify_when_empty` | `true` = manda mensagem toda hora mesmo sem voos no limite |

## Testar localmente

```
python scripts/monitor.py --mock --no-send   # dados de exemplo, sem Telegram
cd docs; python -m http.server 8000          # abra http://localhost:8000
```
Apague `docs/data/latest.json` e `docs/data/history.json` depois do teste, para não publicar dados de exemplo.

## Limitações

- Os preços vêm do **cache da Aviasales** (buscas recentes de outros usuários), não de uma consulta ao vivo nas companhias. Podem estar desatualizados ou faltar para algumas datas; confirme sempre no site antes de comprar.
- O agendamento do GitHub Actions pode atrasar alguns minutos em horários de pico.
