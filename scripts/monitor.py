"""Monitor de voos OPO/LIS -> YVR (Google Flights via SerpApi).

A cada execucao consulta algumas combinacoes (origem, data de ida, data de
volta) em rodizio: as que estao ha mais tempo sem verificacao vao primeiro.
Os resultados de todas as combinacoes ficam em docs/data/combos.json; o painel
le docs/data/latest.json e docs/data/history.json. Envia ao Telegram os voos
de ida e volta ate o limite de preco.

Variaveis de ambiente:
  SERPAPI_KEY          chave da SerpApi (obrigatoria, exceto com --mock)
  TELEGRAM_BOT_TOKEN   token do bot do Telegram (opcional; sem ele nao envia)
  TELEGRAM_CHAT_ID     id do grupo "Viagem Canada" (opcional; sem ele nao envia)
  PAINEL_URL           endereco publico do painel, incluido na mensagem (opcional)

Uso:
  python scripts/monitor.py              # busca real
  python scripts/monitor.py --mock       # dados de exemplo, para testar o painel
  python scripts/monitor.py --no-send    # busca sem enviar ao Telegram
  python scripts/monitor.py --queries 2  # quantas combinacoes consultar nesta execucao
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
COMBOS_PATH = DATA_DIR / "combos.json"

SERPAPI_URL = "https://serpapi.com/search.json"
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


def http_get_json(url: str, retries: int = 3):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            try:  # a SerpApi devolve {"error": "..."} com codigo 4xx
                return json.loads(body)
            except json.JSONDecodeError:
                pass
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {body[:200]}") from e
        except urllib.error.URLError:
            if attempt < retries - 1:
                time.sleep(3 * (attempt + 1))
                continue
            raise


def combo_key(origin: str, dep: str, ret: str) -> str:
    return f"{origin}|{dep}|{ret}"


def flight_key(f: dict) -> str:
    return "|".join(str(f.get(k)) for k in ("origin", "departure_at", "return_date", "airline", "flight_number"))


# ---------------------------------------------------------------- busca

def all_combos(cfg: dict, today: str) -> list[tuple[str, str, str]]:
    return [(o, d, r)
            for o in cfg["origins"]
            for d in date_range(cfg["departure_from"], cfg["departure_to"]) if d >= today
            for r in date_range(cfg["return_from"], cfg["return_to"])]


def pick_combos(combos: list, stored: dict, n: int) -> list:
    """Rodizio: primeiro as nunca verificadas, depois as verificadas ha mais tempo."""
    return sorted(combos, key=lambda c: stored.get(combo_key(*c), {}).get("checked_at", ""))[:n]


def parse_google_flight(item: dict, origin: str, dep: str, ret: str, link: str, checked_at: str) -> dict | None:
    legs = item.get("flights") or []
    if not legs or item.get("price") is None:
        return None
    first, last = legs[0], legs[-1]
    airlines = []
    for leg in legs:
        if leg.get("airline") and leg["airline"] not in airlines:
            airlines.append(leg["airline"])
    dep_time = (first.get("departure_airport") or {}).get("time") or dep
    return {
        "origin": origin,
        "origin_airport": (first.get("departure_airport") or {}).get("id") or origin,
        "destination_airport": (last.get("arrival_airport") or {}).get("id") or "",
        "price": float(item["price"]),
        "airline": " + ".join(airlines),
        "flight_number": " / ".join(l.get("flight_number", "") for l in legs),
        "departure_at": dep_time.replace(" ", "T"),
        "arrival_at": ((last.get("arrival_airport") or {}).get("time") or "").replace(" ", "T"),
        "return_at": ret,
        "departure_date": dep,
        "return_date": ret,
        "transfers": len(legs) - 1,
        "return_transfers": None,  # detalhes da volta exigem uma segunda consulta paga
        "duration_to": item.get("total_duration"),
        "layovers": [l.get("id") or l.get("name") for l in item.get("layovers") or []],
        "link": link,
        "checked_at": checked_at,
    }


def fetch_combo(cfg: dict, key: str, origin: str, dep: str, ret: str, checked_at: str) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": origin,
        "arrival_id": cfg["destination"],
        "outbound_date": dep,
        "return_date": ret,
        "type": 1,            # ida e volta
        "adults": 1,          # preco por pessoa
        "travel_class": 1,    # economica
        "currency": cfg["currency"].upper(),
        "hl": "pt",
        "gl": "pt",
        "api_key": key,
    }
    payload = http_get_json(f"{SERPAPI_URL}?{urllib.parse.urlencode(params)}")
    err = payload.get("error")
    if err and "hasn't returned any results" not in err:
        raise RuntimeError(err)
    link = (payload.get("search_metadata") or {}).get("google_flights_url") or "https://www.google.com/travel/flights"
    flights = []
    for item in (payload.get("best_flights") or []) + (payload.get("other_flights") or []):
        f = parse_google_flight(item, origin, dep, ret, link, checked_at)
        if f:
            flights.append(f)
    insights = payload.get("price_insights") or {}
    return {
        "checked_at": checked_at,
        "lowest": min((f["price"] for f in flights), default=None),
        "price_level": insights.get("price_level"),
        "typical_range": insights.get("typical_price_range"),
        "link": link,
        "flights": sorted(flights, key=lambda f: f["price"])[:15],
    }


def mock_combo(cfg: dict, origin: str, dep: str, ret: str, checked_at: str) -> dict:
    rnd = random.Random(f"{origin}{dep}{ret}{checked_at[:13]}")
    airlines = ["TAP Air Portugal + Air Canada", "Lufthansa", "KLM", "Air France", "British Airways", "United"]
    flights = []
    for _ in range(rnd.randint(0, 4)):
        stops = rnd.choice([1, 1, 2])
        flights.append({
            "origin": origin, "origin_airport": origin, "destination_airport": cfg["destination"],
            "price": float(rnd.randint(780, 1500)), "airline": rnd.choice(airlines),
            "flight_number": f"XX {rnd.randint(100, 999)}",
            "departure_at": f"{dep}T{rnd.randint(6, 22):02d}:{rnd.choice(['00', '30'])}",
            "arrival_at": "", "return_at": ret, "departure_date": dep, "return_date": ret,
            "transfers": stops, "return_transfers": None, "duration_to": rnd.randint(780, 1500),
            "layovers": [], "link": "https://www.google.com/travel/flights", "checked_at": checked_at,
        })
    flights.sort(key=lambda f: f["price"])
    return {"checked_at": checked_at, "lowest": flights[0]["price"] if flights else None,
            "price_level": None, "typical_range": None, "link": "", "flights": flights}


# ---------------------------------------------------------------- telegram

def fmt_date(iso: str) -> str:
    return datetime.fromisoformat(iso[:10]).strftime("%d/%m")


def fmt_stops(n) -> str:
    return "direto" if n == 0 else f"{n} escala" + ("s" if n > 1 else "")


def build_message(cfg: dict, deals: list[dict], new_keys: set[str], prev_best: float | None,
                  checked_at: datetime, coverage: tuple[int, int]) -> str:
    names = cfg["origin_names"]
    limit = cfg["max_price_eur"]
    when = checked_at.astimezone(LISBON_TZ).strftime("%d/%m %H:%M")
    lines = [f"✈️ <b>Viagem Canadá</b> · {when} (Lisboa)"]
    if not deals:
        lines.append(f"Nenhum voo ida e volta até €{limit} entre as combinações já verificadas.")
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
                f"   Ida {fmt_date(f['departure_date'])} ({fmt_stops(f['transfers'])}) · "
                f"Volta {fmt_date(f['return_date'])} · {html.escape(f['airline'])} · "
                f"<a href=\"{link}\">ver</a>"
            )
        extra = len(deals) - cfg["max_flights_in_message"]
        if extra > 0:
            lines.append(f"…e mais {extra} no painel.")
    done, total = coverage
    lines += ["", f"🔎 {done} de {total} combinações de datas verificadas nas últimas "
                  f"{cfg['coverage_window_hours']}h"]
    painel = os.environ.get("PAINEL_URL")
    if painel:
        lines.append(f"📊 <a href=\"{html.escape(painel, quote=True)}\">Abrir painel</a>")
    lines.append("<i>Preços do Google Flights; confirme no site antes de comprar.</i>")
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
    ap.add_argument("--queries", type=int, help="combinações a consultar nesta execução")
    args = ap.parse_args()

    cfg = load_json(CONFIG_PATH, None)
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat(timespec="seconds")
    today = now.astimezone(LISBON_TZ).date().isoformat()

    if today > cfg["departure_to"]:
        print("Janela de partida já passou; nada a buscar.")
        return 0

    key = os.environ.get("SERPAPI_KEY")
    if not args.mock and not key:
        print("::warning::Falta o secret SERPAPI_KEY; nenhuma busca feita.")
        return 0

    combos = all_combos(cfg, today)
    valid = {combo_key(*c) for c in combos}
    stored = {k: v for k, v in load_json(COMBOS_PATH, {}).items() if k in valid}

    n = args.queries or cfg["queries_per_run"]
    errors = []
    for origin, dep, ret in pick_combos(combos, stored, n):
        k = combo_key(origin, dep, ret)
        try:
            result = (mock_combo(cfg, origin, dep, ret, now_iso) if args.mock
                      else fetch_combo(cfg, key, origin, dep, ret, now_iso))
            stored[k] = result
            print(f"  {k}: {len(result['flights'])} voos, menor €{result['lowest']}")
        except Exception as e:  # uma consulta falhar nao derruba as outras
            errors.append(f"{k}: {e}")
            print(f"  erro {k}: {e}")
    if errors and len(errors) == n:
        save_json(COMBOS_PATH, stored)
        print("Todas as consultas desta execução falharam.", file=sys.stderr)
        return 1
    save_json(COMBOS_PATH, stored)

    flights = sorted((f for c in stored.values() for f in c["flights"]), key=lambda f: f["price"])
    limit = cfg["max_price_eur"]
    deals = [f for f in flights if f["price"] <= limit]

    window = (now - timedelta(hours=cfg["coverage_window_hours"])).isoformat(timespec="seconds")
    coverage = (sum(1 for c in stored.values() if c["checked_at"] >= window), len(combos))

    previous = load_json(LATEST_PATH, {})
    prev_keys = {flight_key(f) for f in previous.get("flights", []) if f["price"] <= limit}
    new_keys = {flight_key(f) for f in deals} - prev_keys
    prev_best = previous.get("best_price")

    best_by_origin = {}
    for o in cfg["origins"]:
        prices = [f["price"] for f in flights if f["origin"] == o]
        best_by_origin[o] = min(prices) if prices else None

    latest = {
        "checked_at": now_iso,
        "source": "Google Flights (SerpApi)",
        "mock": args.mock,
        "config": cfg,
        "best_price": flights[0]["price"] if flights else None,
        "best_by_origin": best_by_origin,
        "deal_count": len(deals),
        "flight_count": len(flights),
        "coverage": {"checked": coverage[0], "total": coverage[1], "ever": len(stored),
                     "window_hours": cfg["coverage_window_hours"]},
        "combos": {k: {"checked_at": v["checked_at"], "lowest": v["lowest"],
                       "price_level": v.get("price_level")} for k, v in stored.items()},
        "errors": errors[:20],
        "flights": flights[:400],
    }
    save_json(LATEST_PATH, latest)

    history = load_json(HISTORY_PATH, [])
    if previous.get("source") != latest["source"]:
        history = []  # dados da fonte antiga não são comparáveis
    history.append({"t": now_iso, "best": best_by_origin, "deals": len(deals)})
    save_json(HISTORY_PATH, history[-cfg["history_max_points"]:])

    print(f"{len(flights)} voos conhecidos; {len(deals)} até €{limit}; mais barato: {latest['best_price']}. "
          f"Cobertura {coverage[0]}/{coverage[1]}. Erros: {len(errors)}")

    if not args.no_send and (deals or cfg.get("notify_when_empty")):
        send_telegram(build_message(cfg, deals, new_keys, prev_best, now, coverage))
    return 0


if __name__ == "__main__":
    sys.exit(main())
