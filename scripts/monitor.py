"""Monitor de voos Portugal -> Vancouver (Google Flights via SerpApi).

Estrategias de busca (cada uma e um "item" no rodizio):
  RT|ida|volta   ida e volta, todas as origens e destinos numa consulta so
  OUT|ida        so ida, Portugal -> Vancouver/alternativos
  BACK|volta     so ida, Vancouver/alternativos -> Portugal
Duas passagens so de ida (OUT + BACK) viram ofertas combinadas.

A cada execucao consulta os itens verificados ha mais tempo. Resultados ficam em
docs/data/combos.json; o painel le docs/data/latest.json e history.json.

Variaveis de ambiente:
  SERPAPI_KEY          chave da SerpApi (obrigatoria, exceto com --mock)
  TELEGRAM_BOT_TOKEN   token do bot do Telegram (opcional)
  TELEGRAM_CHAT_ID     id do grupo "Viagem Canada" (opcional)
  PAINEL_URL           endereco publico do painel (opcional)

Uso:
  python scripts/monitor.py              # busca real
  python scripts/monitor.py --mock       # dados de exemplo
  python scripts/monitor.py --no-send    # sem Telegram
  python scripts/monitor.py --queries 2  # itens a consultar nesta execucao
  python scripts/monitor.py --explore    # compara hubs europeus (consulta unica, nao salva)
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
STATE_PATH = DATA_DIR / "state.json"

SERPAPI_URL = "https://serpapi.com/search.json"
try:
    LISBON_TZ = ZoneInfo("Europe/Lisbon")
except Exception:  # Windows sem o pacote tzdata; Lisboa em dezembro = UTC+0
    LISBON_TZ = timezone.utc

# Aeroportos dos EUA comuns em conexoes para Vancouver: escala neles exige ESTA/visto.
US_AIRPORTS = {
    "ATL", "BOS", "CLT", "DEN", "DFW", "DTW", "EWR", "IAD", "IAH", "JFK", "LAS", "LAX", "MIA",
    "MSP", "ORD", "PDX", "PHL", "PHX", "SEA", "SFO", "SLC", "BLI", "DCA", "LGA", "MCO", "SAN",
}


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


def offer_key(f: dict) -> str:
    return "|".join(str(f.get(k)) for k in
                    ("kind", "origin", "departure_at", "return_date", "airline", "flight_number"))


# ---------------------------------------------------------------- google flights

def parse_itinerary(item: dict, link: str, checked_at: str) -> dict | None:
    legs = item.get("flights") or []
    if not legs or item.get("price") is None:
        return None
    first, last = legs[0], legs[-1]
    airlines = []
    for leg in legs:
        if leg.get("airline") and leg["airline"] not in airlines:
            airlines.append(leg["airline"])
    dep = first.get("departure_airport") or {}
    arr = last.get("arrival_airport") or {}
    layovers = [l.get("id") or l.get("name") for l in item.get("layovers") or []]
    airports = {dep.get("id"), arr.get("id"), *layovers}
    return {
        "from": dep.get("id"),
        "to": arr.get("id"),
        "price": float(item["price"]),
        "airline": " + ".join(airlines),
        "flight_number": " / ".join(l.get("flight_number", "") for l in legs),
        "departure_at": (dep.get("time") or "").replace(" ", "T"),
        "arrival_at": (arr.get("time") or "").replace(" ", "T"),
        "stops": len(legs) - 1,
        "layovers": layovers,
        "duration": item.get("total_duration"),
        "via_usa": bool(airports & US_AIRPORTS),
        "link": link,
        "checked_at": checked_at,
    }


def google_search(key: str, cfg: dict, frm: str, to: str, out_date: str, ret_date: str | None) -> dict:
    params = {
        "engine": "google_flights",
        "departure_id": frm,
        "arrival_id": to,
        "outbound_date": out_date,
        "type": 1 if ret_date else 2,
        "adults": 1,
        "travel_class": 1,
        "currency": cfg["currency"].upper(),
        "hl": "pt",
        "gl": "pt",
        "api_key": key,
    }
    if ret_date:
        params["return_date"] = ret_date
    payload = http_get_json(f"{SERPAPI_URL}?{urllib.parse.urlencode(params)}")
    err = payload.get("error")
    if err and "hasn't returned any results" not in err:
        raise RuntimeError(err)
    return payload


def fetch_item(cfg: dict, key: str, item: str, checked_at: str) -> dict:
    origins = ",".join(cfg["origins"])
    dests = ",".join([cfg["destination"], *cfg.get("alt_destinations", [])])
    kind, *dates = item.split("|")
    if kind == "RT":
        payloads = [google_search(key, cfg, origins, dests, dates[0], dates[1])]
    elif kind == "OUT":
        payloads = [google_search(key, cfg, origins, dests, dates[0], None)]
    else:  # BACK
        payloads = [google_search(key, cfg, dests, origins, dates[0], None)]

    def itineraries(payload):
        link = (payload.get("search_metadata") or {}).get("google_flights_url") or "https://www.google.com/travel/flights"
        return [i for i in (parse_itinerary(x, link, checked_at) for x in
                            (payload.get("best_flights") or []) + (payload.get("other_flights") or [])) if i]

    its = itineraries(payloads[0])
    if not its and kind == "RT" and len(cfg["origins"]) > 1:
        # plano B: a consulta com varios aeroportos as vezes volta vazia; tenta cada origem
        print(f"  {item}: consulta combinada vazia ({payloads[0].get('error', 'sem erro')}); tentando por origem")
        for origin in cfg["origins"]:
            p = google_search(key, cfg, origin, dests, dates[0], dates[1])
            payloads.append(p)
            its += itineraries(p)
    its = sorted(its, key=lambda i: i["price"])[:15]
    insights = next((p["price_insights"] for p in payloads if p.get("price_insights")), {})
    return {
        "checked_at": checked_at,
        "lowest": its[0]["price"] if its else None,
        "price_level": insights.get("price_level"),
        "typical_range": insights.get("typical_price_range"),
        "note": next((p["error"] for p in payloads if p.get("error")), None),
        "itineraries": its,
    }


def mock_item(cfg: dict, item: str, checked_at: str) -> dict:
    rnd = random.Random(item + checked_at[:13])
    airlines = ["TAP Air Portugal + Air Canada", "Lufthansa", "KLM", "Air France", "British Airways", "United", "Condor"]
    kind = item.split("|")[0]
    base = (800, 1500) if kind == "RT" else (330, 800)
    its = []
    for _ in range(rnd.randint(0, 4)):
        frm, to = rnd.choice(cfg["origins"]), rnd.choice([cfg["destination"], *cfg.get("alt_destinations", [])])
        if kind == "BACK":
            frm, to = to, frm
        lay = rnd.choice([["CDG"], ["FRA"], ["LHR"], ["EWR", "PDX"], ["YYZ"]])
        its.append({"from": frm, "to": to, "price": float(rnd.randint(*base)), "airline": rnd.choice(airlines),
                    "flight_number": f"XX {rnd.randint(100, 999)}",
                    "departure_at": f"{item.split('|')[1]}T{rnd.randint(6, 22):02d}:00", "arrival_at": "",
                    "stops": len(lay), "layovers": lay, "duration": rnd.randint(780, 1500),
                    "via_usa": bool(set(lay) & US_AIRPORTS or to in US_AIRPORTS or frm in US_AIRPORTS),
                    "link": "https://www.google.com/travel/flights", "checked_at": checked_at})
    its.sort(key=lambda i: i["price"])
    return {"checked_at": checked_at, "lowest": its[0]["price"] if its else None,
            "price_level": None, "typical_range": None, "itineraries": its}


# ---------------------------------------------------------------- itens e ofertas

def all_items(cfg: dict, today: str) -> list[str]:
    deps = [d for d in date_range(cfg["departure_from"], cfg["departure_to"]) if d >= today]
    rets = date_range(cfg["return_from"], cfg["return_to"])
    items = [f"RT|{d}|{r}" for d in deps for r in rets]
    if cfg.get("search_one_ways", True):
        items += [f"OUT|{d}" for d in deps] + [f"BACK|{r}" for r in rets]
    return items


def pick_items(items: list[str], stored: dict, n: int) -> list[str]:
    """Rodizio: primeiro os nunca verificados, depois os verificados ha mais tempo."""
    return sorted(items, key=lambda k: (stored.get(k, {}).get("checked_at", ""), k))[:n]


def build_offers(cfg: dict, stored: dict) -> list[dict]:
    dest = cfg["destination"]
    offers = []
    for k, v in stored.items():
        kind, *dates = k.split("|")
        if kind != "RT":
            continue
        for it in v["itineraries"]:
            offers.append({
                "kind": "rt", "origin": it["from"], "origin_airport": it["from"],
                "destination_airport": it["to"], "alt_airport": it["to"] != dest,
                "price": it["price"], "airline": it["airline"], "flight_number": it["flight_number"],
                "departure_at": it["departure_at"], "departure_date": dates[0], "return_date": dates[1],
                "return_at": dates[1], "transfers": it["stops"], "return_transfers": None,
                "layovers": it["layovers"], "via_usa": it["via_usa"], "link": it["link"], "link_back": None,
                "checked_at": it["checked_at"],
            })
    # duas passagens so de ida: a ida mais barata de cada dia + a volta mais barata de cada dia
    outs = {k.split("|")[1]: v["itineraries"] for k, v in stored.items() if k.startswith("OUT|")}
    backs = {k.split("|")[1]: v["itineraries"] for k, v in stored.items() if k.startswith("BACK|")}
    for d, out_its in outs.items():
        for r, back_its in backs.items():
            if not out_its or not back_its:
                continue
            o, b = out_its[0], back_its[0]
            offers.append({
                "kind": "2x_ida", "origin": o["from"], "origin_airport": o["from"],
                "destination_airport": o["to"], "return_from": b["from"], "return_to": b["to"],
                "alt_airport": o["to"] != dest or b["from"] != dest,
                "price": o["price"] + b["price"], "price_out": o["price"], "price_back": b["price"],
                "airline": f"{o['airline']} (ida) / {b['airline']} (volta)",
                "flight_number": f"{o['flight_number']} | {b['flight_number']}",
                "departure_at": o["departure_at"], "departure_date": d, "return_date": r,
                "return_at": b["departure_at"] or r, "transfers": o["stops"], "return_transfers": b["stops"],
                "layovers": o["layovers"] + b["layovers"], "via_usa": o["via_usa"] or b["via_usa"],
                "link": o["link"], "link_back": b["link"],
                "checked_at": min(o["checked_at"], b["checked_at"]),
            })
    unique = {}
    for f in sorted(offers, key=lambda f: f["price"]):
        unique.setdefault(offer_key(f), f)  # o Google às vezes repete o mesmo itinerário
    return list(unique.values())


# ---------------------------------------------------------------- telegram

def fmt_date(iso: str) -> str:
    return datetime.fromisoformat(iso[:10]).strftime("%d/%m")


def fmt_stops(n) -> str:
    return "direto" if n == 0 else f"{n} escala" + ("s" if n > 1 else "")


def describe(cfg: dict, f: dict) -> str:
    names = {**cfg["origin_names"], **cfg.get("airport_names", {})}
    nm = lambda c: names.get(c, c)
    link = html.escape(f["link"], quote=True)
    if f["kind"] == "2x_ida":
        back = html.escape(f["link_back"], quote=True)
        head = (f"<b>€{f['price']:.0f}</b> · 2 bilhetes só de ida (€{f['price_out']:.0f} + €{f['price_back']:.0f})\n"
                f"   Ida {fmt_date(f['departure_date'])}: {nm(f['origin'])} → {nm(f['destination_airport'])} "
                f"({fmt_stops(f['transfers'])}) · <a href=\"{link}\">ver</a>\n"
                f"   Volta {fmt_date(f['return_date'])}: {nm(f['return_from'])} → {nm(f['return_to'])} "
                f"({fmt_stops(f['return_transfers'])}) · <a href=\"{back}\">ver</a>\n"
                f"   {html.escape(f['airline'])}")
    else:
        head = (f"<b>€{f['price']:.0f}</b> · {nm(f['origin'])} → {nm(f['destination_airport'])}\n"
                f"   Ida {fmt_date(f['departure_date'])} ({fmt_stops(f['transfers'])}) · "
                f"Volta {fmt_date(f['return_date'])} · {html.escape(f['airline'])} · <a href=\"{link}\">ver</a>")
    notes = []
    if f["alt_airport"]:
        notes.append("📍 aeroporto alternativo (somar transporte até Vancouver)")
    if f["via_usa"]:
        notes.append("🇺🇸 passa pelos EUA: precisa ESTA/visto")
    return head + ("\n   " + " · ".join(notes) if notes else "")


def build_message(cfg: dict, offers: list[dict], deals: list[dict], new_keys: set[str],
                  prev_best: float | None, checked_at: datetime, coverage: tuple[int, int]) -> str:
    limit = cfg["max_price_eur"]
    hl = cfg.get("highlight_below_eur")
    when = checked_at.astimezone(LISBON_TZ).strftime("%d/%m %H:%M")
    lines = [f"✈️ <b>Viagem Canadá</b> · {when} (Lisboa)"]
    if deals:
        lines.append(f"<b>{len(deals)}</b> opção(ões) ida e volta até <b>€{limit}</b> por pessoa. "
                     f"Mais barata: <b>€{deals[0]['price']:.0f}</b>")
        if hl:
            stars = sum(1 for f in deals if f["price"] < hl)
            if stars:
                lines.append(f"⭐ <b>{stars} abaixo de €{hl}!</b>")
        if prev_best is not None and deals[0]["price"] < prev_best:
            lines.append(f"📉 Baixou €{prev_best - deals[0]['price']:.0f} desde a última busca")
        shown = deals
    else:
        lines.append(f"Nenhuma opção até €{limit} ainda. As mais baratas encontradas até agora:")
        shown = offers
    lines.append("")
    listed, size = 0, sum(len(l) for l in lines)
    for f in shown[: cfg["max_flights_in_message"]]:
        block = (("⭐ " if hl and f["price"] < hl else "") + ("🆕 " if offer_key(f) in new_keys else "")
                 + describe(cfg, f))
        if size + len(block) > 3400:  # limite do Telegram: 4096 caracteres
            break
        lines += [block, ""]
        size += len(block) + 2
        listed += 1
    extra = len(shown) - listed
    if deals and extra > 0:
        lines.append(f"…e mais {extra} no painel.")
    done, total = coverage
    lines.append(f"🔎 {done} de {total} buscas atualizadas nas últimas {cfg['coverage_window_hours']}h")
    painel = os.environ.get("PAINEL_URL")
    if painel:
        lines.append(f"📊 <a href=\"{html.escape(painel, quote=True)}\">Abrir painel</a>")
    lines.append("<i>Preços do Google Flights por pessoa; confirme no site antes de comprar.</i>")
    return "\n".join(lines)


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram não configurado (TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID); mensagem não enviada.")
        return False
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
    return True


# ---------------------------------------------------------------- exploracao de hubs

def explore(cfg: dict, key: str) -> None:
    """Ida e volta a partir de hubs europeus numa data representativa, para comparar."""
    ex = cfg["explore"]
    dests = ",".join([cfg["destination"], *cfg.get("alt_destinations", [])])
    rows = []
    for hub in ["OPO,LIS", *ex["hubs"]]:
        try:
            p = google_search(key, cfg, hub, dests, ex["departure"], ex["return"])
            its = [parse_itinerary(i, "", "") for i in (p.get("best_flights") or []) + (p.get("other_flights") or [])]
            its = sorted((i for i in its if i), key=lambda i: i["price"])
            if its:
                b = its[0]
                rows.append((b["price"], hub, f"{b['from']}→{b['to']}", b["airline"], b["stops"],
                             ",".join(b["layovers"]), "EUA" if b["via_usa"] else ""))
            else:
                rows.append((float("inf"), hub, "-", "sem resultados", "", "", ""))
        except Exception as e:
            rows.append((float("inf"), hub, "-", f"erro: {e}", "", "", ""))
        time.sleep(0.5)
    print(f"Ida {ex['departure']} / volta {ex['return']} (ida e volta, por pessoa):")
    for r in sorted(rows):
        print(f"EXPLORAR | {r[1]:8} | €{r[0]:>7.0f} | {r[2]:9} | {r[3]} | {r[4]} escalas {r[5]} {r[6]}")


# ---------------------------------------------------------------- principal

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="usa dados de exemplo")
    ap.add_argument("--no-send", action="store_true", help="não envia ao Telegram")
    ap.add_argument("--queries", type=int, help="itens a consultar nesta execução")
    ap.add_argument("--explore", action="store_true", help="compara hubs europeus e sai")
    args = ap.parse_args()

    cfg = load_json(CONFIG_PATH, None)
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat(timespec="seconds")
    today = now.astimezone(LISBON_TZ).date().isoformat()

    key = os.environ.get("SERPAPI_KEY")
    if not args.mock and not key:
        print("::warning::Falta o secret SERPAPI_KEY; nenhuma busca feita.")
        return 0
    if args.explore:
        explore(cfg, key)
        return 0
    if today > cfg["departure_to"]:
        print("Janela de partida já passou; nada a buscar.")
        return 0

    items = all_items(cfg, today)
    valid = set(items)
    stored = {k: v for k, v in load_json(COMBOS_PATH, {}).items() if k in valid and "itineraries" in v}

    n = args.queries or cfg["queries_per_run"]
    errors = []
    for item in pick_items(items, stored, n):
        try:
            stored[item] = mock_item(cfg, item, now_iso) if args.mock else fetch_item(cfg, key, item, now_iso)
            print(f"  {item}: {len(stored[item]['itineraries'])} opções, menor €{stored[item]['lowest']}")
        except Exception as e:  # uma consulta falhar nao derruba as outras
            errors.append(f"{item}: {e}")
            print(f"  erro {item}: {e}")
    save_json(COMBOS_PATH, stored)
    if errors and len(errors) == n:
        print("Todas as consultas desta execução falharam.", file=sys.stderr)
        return 1

    offers = build_offers(cfg, stored)
    limit = cfg["max_price_eur"]
    deals = [f for f in offers if f["price"] <= limit]

    window = (now - timedelta(hours=cfg["coverage_window_hours"])).isoformat(timespec="seconds")
    coverage = (sum(1 for v in stored.values() if v["checked_at"] >= window), len(items))

    previous = load_json(LATEST_PATH, {})
    prev_keys = {offer_key(f) for f in previous.get("flights", []) if f["price"] <= limit}
    new_keys = {offer_key(f) for f in deals} - prev_keys
    prev_best = previous.get("best_price")

    best_by_origin = {}
    for o in cfg["origins"]:
        prices = [f["price"] for f in offers if f["origin"] == o]
        best_by_origin[o] = min(prices) if prices else None

    latest = {
        "checked_at": now_iso,
        "source": "Google Flights (SerpApi) v2",
        "mock": args.mock,
        "config": cfg,
        "best_price": offers[0]["price"] if offers else None,
        "best_by_origin": best_by_origin,
        "deal_count": len(deals),
        "flight_count": len(offers),
        "coverage": {"checked": coverage[0], "total": coverage[1], "ever": len(stored),
                     "window_hours": cfg["coverage_window_hours"]},
        "combos": {k: {"checked_at": v["checked_at"], "lowest": v["lowest"],
                       "price_level": v.get("price_level"), "typical_range": v.get("typical_range")}
                   for k, v in stored.items()},
        "errors": errors[:20],
        "flights": offers[:400],
    }
    save_json(LATEST_PATH, latest)

    history = load_json(HISTORY_PATH, [])
    history.append({"t": now_iso, "best": best_by_origin, "deals": len(deals)})
    save_json(HISTORY_PATH, history[-cfg["history_max_points"]:])

    print(f"{len(offers)} ofertas; {len(deals)} até €{limit}; mais barata: {latest['best_price']}. "
          f"Cobertura {coverage[0]}/{coverage[1]}. Erros: {len(errors)}")

    state = load_json(STATE_PATH, {})
    empty_left = cfg.get("empty_notifications", 0) - state.get("empty_sent", 0)
    if args.no_send or not offers:
        return 0
    if deals or cfg.get("notify_when_empty") or empty_left > 0:
        sent = send_telegram(build_message(cfg, offers, deals, new_keys, prev_best, now, coverage))
        if sent and not deals:
            state["empty_sent"] = state.get("empty_sent", 0) + 1
            save_json(STATE_PATH, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
