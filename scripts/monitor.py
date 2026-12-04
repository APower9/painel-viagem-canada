"""Monitor de voos OPO/LIS -> YVR.

Consulta a API Travelpayouts (Aviasales Data API), guarda os resultados em
docs/data/ para o painel e envia um informativo ao Telegram com os voos de ida
e volta abaixo do limite de preco.

Variaveis de ambiente:
  TRAVELPAYOUTS_TOKEN  token da API Travelpayouts (obrigatorio, exceto com --mock)
  TELEGRAM_BOT_TOKEN   token do bot do Telegram (opcional; sem ele nao envia)
  TELEGRAM_CHAT_ID     id do grupo "Viagem Canada" (opcional; sem ele nao envia)
  PAINEL_URL           endereco publico do painel, incluido na mensagem (opcional)

Uso:
  python scripts/monitor.py            # busca real
  python scripts/monitor.py --mock     # dados de exemplo, para testar o painel
  python scripts/monitor.py --no-send  # busca sem enviar ao Telegram
"""

from __future__ import annotations

import argparse
import html
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
DATA_DIR = ROOT / "docs" / "data"
LATEST_PATH = DATA_DIR / "latest.json"
HISTORY_PATH = DATA_DIR / "history.json"

API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
AVIASALES = "https://www.aviasales.com"
try:
    LISBON_TZ = ZoneInfo("Europe/Lisbon")
except Exception:  # Windows sem o pacote tzdata; Lisboa em dezembro = UTC+0
    LISBON_TZ = timezone.utc


# ---------------------------------------------------------------- utilidades

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def date_range(start: str, end: str) -> list[str]:
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    out = []
    while d <= last:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def http_get_json(url: str, headers: dict | None = None, retries: int = 3):
    req = urllib.request.Request(url, headers={"Accept": "application/json", **(headers or {})})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            body = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"HTTP {e.code} em {url.split('?')[0]}: {body}") from e
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise


# ---------------------------------------------------------------- busca

def diagnose(cfg: dict, token: str) -> None:
    """Testa variacoes da consulta e mostra so contagens e amostras (sem tokens)."""
    dep_m, ret_m = cfg["departure_from"][:7], cfg["return_from"][:7]
    base = {"destination": cfg["destination"], "currency": cfg["currency"], "limit": 1000,
            "sorting": "price", "unique": "false", "direct": "false"}
    for origin in cfg["origins"]:
        variants = {
            "v3 ida+volta (atual)": {"departure_at": dep_m, "return_at": ret_m, "one_way": "false"},
            "v3 ida+volta market=pt": {"departure_at": dep_m, "return_at": ret_m, "one_way": "false", "market": "pt"},
            "v3 so mes de ida": {"departure_at": dep_m, "one_way": "false"},
            "v3 so mes de ida market=pt": {"departure_at": dep_m, "one_way": "false", "market": "pt"},
            "v3 so ida (one_way)": {"departure_at": dep_m, "one_way": "true"},
            "v3 sem datas market=pt": {"one_way": "false", "market": "pt"},
        }
        for name, extra in variants.items():
            url = f"{API_URL}?{urllib.parse.urlencode({'origin': origin, **base, **extra})}"
            try:
                p = http_get_json(url, headers={"X-Access-Token": token})
                data = p.get("data") or []
                sample = ", ".join(f"{(d.get('departure_at') or '')[:10]}>{(d.get('return_at') or '-')[:10]} "
                                   f"€{d.get('price')}" for d in data[:3])
                print(f"{origin} | {name}: {len(data)} resultados | success={p.get('success')} | {sample}")
            except Exception as e:
                print(f"{origin} | {name}: ERRO {e}")
            time.sleep(0.3)
        url = ("https://api.travelpayouts.com/v2/prices/latest?" + urllib.parse.urlencode({
            "origin": origin, "destination": cfg["destination"], "currency": cfg["currency"],
            "period_type": "year", "one_way": "false", "limit": 1000, "show_to_affiliates": "true"}))
        try:
            p = http_get_json(url, headers={"X-Access-Token": token})
            data = p.get("data") or []
            sample = ", ".join(f"{d.get('depart_date')}>{d.get('return_date')} €{d.get('value')}" for d in data[:3])
            print(f"{origin} | v2 latest (ano todo): {len(data)} resultados | {sample}")
        except Exception as e:
            print(f"{origin} | v2 latest: ERRO {e}")


def fetch_prices(token: str, origin: str, destination: str, departure_at: str,
                 return_at: str, currency: str) -> list[dict]:
    params = {
        "origin": origin,
        "destination": destination,
        "departure_at": departure_at,
        "return_at": return_at,
        "one_way": "false",
        "direct": "false",
        "unique": "false",
        "sorting": "price",
        "currency": currency,
        "limit": 1000,
        "page": 1,
    }
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    payload = http_get_json(url, headers={"X-Access-Token": token})
    if not payload.get("success", True):
        raise RuntimeError(f"API recusou a busca: {payload.get('error') or payload}")
    return payload.get("data") or []


def normalize(raw: dict, cfg: dict) -> dict | None:
    dep = (raw.get("departure_at") or "")[:10]
    ret = (raw.get("return_at") or "")[:10]
    if not dep or not ret:
        return None
    if not (cfg["departure_from"] <= dep <= cfg["departure_to"]):
        return None
    if not (cfg["return_from"] <= ret <= cfg["return_to"]):
        return None
    link = raw.get("link") or ""
    return {
        "origin": raw.get("origin") or raw.get("origin_airport"),
        "origin_airport": raw.get("origin_airport") or raw.get("origin"),
        "destination_airport": raw.get("destination_airport") or raw.get("destination"),
        "price": float(raw.get("price")),
        "airline": raw.get("airline") or "",
        "flight_number": str(raw.get("flight_number") or ""),
        "departure_at": raw.get("departure_at"),
        "return_at": raw.get("return_at"),
        "departure_date": dep,
        "return_date": ret,
        "transfers": raw.get("transfers"),
        "return_transfers": raw.get("return_transfers"),
        "duration_to": raw.get("duration_to"),
        "duration_back": raw.get("duration_back"),
        "link": (AVIASALES + link) if link.startswith("/") else link,
    }


def flight_key(f: dict) -> str:
    return "|".join(str(f.get(k)) for k in
                    ("origin", "departure_at", "return_at", "airline", "flight_number"))


def search_all(cfg: dict, token: str) -> tuple[list[dict], list[str]]:
    """Busca por mes (consulta larga) e por combinacao de datas (consulta fina)."""
    deps = date_range(cfg["departure_from"], cfg["departure_to"])
    rets = date_range(cfg["return_from"], cfg["return_to"])
    queries = []
    for origin in cfg["origins"]:
        queries.append((origin, cfg["departure_from"][:7], cfg["return_from"][:7]))
        queries += [(origin, d, r) for d in deps for r in rets]

    found: dict[str, dict] = {}
    errors: list[str] = []
    for origin, dep, ret in queries:
        try:
            for raw in fetch_prices(token, origin, cfg["destination"], dep, ret, cfg["currency"]):
                f = normalize(raw, cfg)
                if not f:
                    continue
                k = flight_key(f)
                if k not in found or f["price"] < found[k]["price"]:
                    found[k] = f
        except Exception as e:  # uma consulta falhar nao derruba as outras
            errors.append(f"{origin} {dep}/{ret}: {e}")
        time.sleep(0.25)
    return sorted(found.values(), key=lambda f: f["price"]), errors


def mock_flights(cfg: dict) -> list[dict]:
    rnd = random.Random(datetime.now(timezone.utc).strftime("%Y%m%d%H"))
    airlines = ["TP", "LH", "KL", "AF", "AC", "BA", "UA"]
    flights = []
    for origin in cfg["origins"]:
        for dep in date_range(cfg["departure_from"], cfg["departure_to"]):
            for ret in date_range(cfg["return_from"], cfg["return_to"]):
                for _ in range(rnd.randint(0, 3)):
                    al = rnd.choice(airlines)
                    flights.append({
                        "origin": origin, "origin_airport": origin,
                        "destination_airport": cfg["destination"],
                        "price": float(rnd.randint(560, 1250)),
                        "airline": al, "flight_number": str(rnd.randint(100, 999)),
                        "departure_at": f"{dep}T{rnd.randint(6, 22):02d}:{rnd.choice(['00', '30'])}:00+00:00",
                        "return_at": f"{ret}T{rnd.randint(6, 22):02d}:{rnd.choice(['00', '30'])}:00-08:00",
                        "departure_date": dep, "return_date": ret,
                        "transfers": rnd.choice([1, 1, 2]), "return_transfers": rnd.choice([1, 2]),
                        "duration_to": rnd.randint(780, 1500), "duration_back": rnd.randint(720, 1400),
                        "link": AVIASALES,
                    })
    return sorted(flights, key=lambda f: f["price"])


# ---------------------------------------------------------------- telegram

def fmt_date(iso: str) -> str:
    return datetime.fromisoformat(iso[:10]).strftime("%d/%m")


def fmt_stops(n) -> str:
    if n is None:
        return "?"
    return "direto" if n == 0 else f"{n} escala" + ("s" if n > 1 else "")


def build_message(cfg: dict, deals: list[dict], new_keys: set[str], prev_best: float | None,
                  checked_at: datetime) -> str:
    names = cfg["origin_names"]
    limit = cfg["max_price_eur"]
    when = checked_at.astimezone(LISBON_TZ).strftime("%d/%m %H:%M")
    lines = [f"✈️ <b>Viagem Canadá</b> · {when} (Lisboa)"]
    if not deals:
        lines.append(f"Nenhum voo ida e volta abaixo de €{limit} nesta hora.")
    else:
        best = deals[0]["price"]
        lines.append(f"<b>{len(deals)}</b> voo(s) ida e volta até <b>€{limit}</b> por pessoa. "
                     f"Mais barato: <b>€{best:.0f}</b>")
        if prev_best is not None and best < prev_best:
            lines.append(f"📉 Baixou €{prev_best - best:.0f} desde a última busca")
        lines.append("")
        for f in deals[: cfg["max_flights_in_message"]]:
            tag = "🆕 " if flight_key(f) in new_keys else ""
            orig = names.get(f["origin"], f["origin"])
            link = html.escape(f["link"], quote=True)
            lines.append(
                f"{tag}<b>€{f['price']:.0f}</b> · {orig} → {cfg['destination_name']}\n"
                f"   Ida {fmt_date(f['departure_at'])} ({fmt_stops(f['transfers'])}) · "
                f"Volta {fmt_date(f['return_at'])} ({fmt_stops(f['return_transfers'])}) · "
                f"{html.escape(f['airline'])} · <a href=\"{link}\">ver</a>"
            )
        extra = len(deals) - cfg["max_flights_in_message"]
        if extra > 0:
            lines.append(f"…e mais {extra} no painel.")
    painel = os.environ.get("PAINEL_URL")
    if painel:
        lines += ["", f"📊 <a href=\"{html.escape(painel, quote=True)}\">Abrir painel</a>"]
    lines.append("<i>Preços em cache da Aviasales; confirme no site antes de comprar.</i>")
    return "\n".join(lines)


def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram não configurado (TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID); mensagem não enviada.")
        return
    body = urllib.parse.urlencode({
        "chat_id": chat_id, "text": text, "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Telegram recusou a mensagem: {e.read().decode('utf-8', 'replace')}") from e
    if not result.get("ok"):
        raise RuntimeError(f"Telegram recusou a mensagem: {result}")
    print("Mensagem enviada ao Telegram.")


# ---------------------------------------------------------------- principal

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="usa dados de exemplo")
    ap.add_argument("--no-send", action="store_true", help="não envia ao Telegram")
    ap.add_argument("--diagnose", action="store_true", help="testa variações da consulta e sai")
    args = ap.parse_args()

    cfg = load_json(CONFIG_PATH, None)
    if args.diagnose:
        diagnose(cfg, os.environ["TRAVELPAYOUTS_TOKEN"])
        return 0
    now = datetime.now(timezone.utc)

    if now.astimezone(LISBON_TZ).date().isoformat() > cfg["departure_to"]:
        print("Janela de partida já passou; nada a buscar.")
        return 0

    if args.mock:
        flights, errors = mock_flights(cfg), []
    else:
        token = os.environ.get("TRAVELPAYOUTS_TOKEN")
        if not token:
            print("Falta TRAVELPAYOUTS_TOKEN.", file=sys.stderr)
            return 1
        flights, errors = search_all(cfg, token)
        total = len(cfg["origins"]) * (1 + len(date_range(cfg["departure_from"], cfg["departure_to"]))
                                       * len(date_range(cfg["return_from"], cfg["return_to"])))
        if errors and len(errors) == total:
            print("Todas as consultas falharam:\n" + "\n".join(errors[:5]), file=sys.stderr)
            return 1

    limit = cfg["max_price_eur"]
    deals = [f for f in flights if f["price"] <= limit]

    previous = load_json(LATEST_PATH, {})
    prev_keys = {flight_key(f) for f in previous.get("flights", []) if f["price"] <= limit}
    new_keys = {flight_key(f) for f in deals} - prev_keys
    prev_best = previous.get("best_price")

    best_by_origin = {}
    for o in cfg["origins"]:
        prices = [f["price"] for f in flights if f["origin"] == o]
        best_by_origin[o] = min(prices) if prices else None

    latest = {
        "checked_at": now.isoformat(timespec="seconds"),
        "mock": args.mock,
        "config": cfg,
        "best_price": flights[0]["price"] if flights else None,
        "best_by_origin": best_by_origin,
        "deal_count": len(deals),
        "flight_count": len(flights),
        "errors": errors[:20],
        "flights": flights[:300],
    }
    save_json(LATEST_PATH, latest)

    history = load_json(HISTORY_PATH, [])
    history.append({"t": latest["checked_at"], "best": best_by_origin, "deals": len(deals)})
    save_json(HISTORY_PATH, history[-cfg["history_max_points"]:])

    print(f"{len(flights)} voos na janela; {len(deals)} até €{limit}; "
          f"mais barato: {latest['best_price']}. Erros: {len(errors)}")
    for e in errors[:5]:
        print("  erro:", e)

    if not args.no_send and (deals or cfg.get("notify_when_empty")):
        send_telegram(build_message(cfg, deals, new_keys, prev_best, now))
    return 0


if __name__ == "__main__":
    sys.exit(main())
