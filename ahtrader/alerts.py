"""Alerts: pick new opportunities above a profit threshold and write them as Markdown.

The workflow turns the Markdown into a GitHub issue, and GitHub e-mails the repo owner.
Already alerted opportunities are remembered (state file) so the same one is not sent every hour.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import Config

HOUSE_CZ = {"alliance": "Aliance", "blackwater": "Blackwater", "horde": "Horda"}
REMEMBER = timedelta(hours=24)   # the same opportunity is alerted again only after this


def gold(c) -> str:
    c = int(round(c or 0))
    g, s, cu = c // 10000, (c % 10000) // 100, c % 100
    return " ".join(p for p in (f"{g}g" if g else "", f"{s}s" if (s or g) else "", "" if g else f"{cu}c") if p)


def candidates(data: dict, cfg: Config) -> list[dict]:
    a = cfg.raw.get("alerts", {})
    min_profit = int(a.get("min_profit", 5000))
    houses = set(a.get("houses") or cfg["houses"].get("shown") or cfg.active_houses)
    ok = lambda *hs: all(h in houses for h in hs if h)
    out = []
    for s in (data.get("snipes") or {}).get("snipes", []):
        if s.get("profit", 0) >= min_profit and not s.get("suspect") and ok(s["house"]):
            out.append({"key": f"snipe:{s['house']}:{s['item_id']}:{s.get('buyout')}", "kind": "Vendor snipe",
                        "name": s.get("name", s["item_id"]), "item_id": s["item_id"], "profit": s["profit"],
                        "detail": f"{HOUSE_CZ[s['house']]}: koupit za {gold(s['buyout'])}"
                                  f"{' (' + str(s['qty']) + ' ks)' if s.get('qty') else ''}, vendor dá {gold(s['vendor_total'])}"})
    for d in data.get("deals", []):
        if d["profit"] >= min_profit and ok(d["house"]):
            out.append({"key": f"deal:{d['house']}:{d['item_id']}:{d['buy']}", "kind": "Nákup pod trhem",
                        "name": d["name"], "item_id": d["item_id"], "profit": d["profit"],
                        "detail": f"{HOUSE_CZ[d['house']]}: koupit {d['qty']} ks za {gold(d['buy'])}, "
                                  f"prodat za {gold(d['target'])} (medián {gold(d['med7'])}), prodá se {d['daily_sold']}/den"})
    for r in data.get("arbitrage", []):
        if r["profit"] >= min_profit and ok(r["buy_house"], r["sell_house"], r.get("via")):
            out.append({"key": f"arb:{r['route']}:{r['item_id']}:{r['buy']}", "kind": "Arbitráž",
                        "name": r["name"], "item_id": r["item_id"], "profit": r["profit"],
                        "detail": f"koupit {r['qty']} ks na {HOUSE_CZ[r['buy_house']]} za {gold(r['buy'])}, "
                                  f"prodat na {HOUSE_CZ[r['sell_house']]} za {gold(r['sell'])}, prodá se {r['daily_sold']}/den"})
    out.sort(key=lambda x: -x["profit"])
    return out


def run(cfg: Config, site: Path, state_file: Path, out: Path, now: datetime | None = None) -> int:
    """Writes `out` (Markdown) when there is something new; returns the number of new alerts."""
    now = now or datetime.now(timezone.utc)
    data = json.loads((site / "data.json").read_text(encoding="utf-8"))
    if data.get("demo") or data.get("empty") or not cfg.raw.get("alerts", {}).get("enabled", True):
        return 0
    try:
        seen = json.loads(state_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    seen = {k: t for k, t in seen.items() if now - datetime.fromisoformat(t) < REMEMBER}
    new = [c for c in candidates(data, cfg) if c["key"] not in seen]
    for c in new:
        seen[c["key"]] = now.isoformat()
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(seen), encoding="utf-8")
    if not new:
        out.unlink(missing_ok=True)
        return 0
    lines = [f"Nové příležitosti se ziskem aspoň {gold(cfg.raw.get('alerts', {}).get('min_profit', 5000))} "
             f"(data z {data['meta'].get('last_ts', '?')[:16].replace('T', ' ')} UTC):", "",
             "| Zisk | Typ | Item | Co udělat |", "|---|---|---|---|"]
    for c in new[:30]:
        lines.append(f"| **{gold(c['profit'])}** | {c['kind']} | "
                     f"[{c['name']}](https://www.wowhead.com/classic/item={c['item_id']}) | {c['detail']} |")
    lines += ["", "Ceny se mezitím mohly změnit – před nákupem si to ověř skenem v Auctionatoru.",
              "", "Dashboard: https://zimmema3.github.io/wow-ah-trader/"]
    out.write_text("\n".join(lines), encoding="utf-8")
    top = new[0]
    out.with_suffix(".title").write_text(
        f"AH: {len(new)}× nová příležitost, nejlepší {top['name']} +{gold(top['profit'])}", encoding="utf-8")
    return len(new)
