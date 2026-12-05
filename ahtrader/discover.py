"""Probe which API namespaces / realms / auction houses exist for WoW Forever."""
from __future__ import annotations

import os

from .blizzard import Blizzard
from .collect import _name, classify_house

CANDIDATES = [
    "forever", "classicforever", "classic-forever", "classic1x", "classic", "classicann",
    "classic2x", "classic3x", "",
]


def ns(kind: str, flavour: str, region: str) -> str:
    return f"{kind}-{flavour}-{region}" if flavour else f"{kind}-{region}"


def discover(api: Blizzard, region: str, extra: list[str] | None = None, max_realms: int = 40) -> str:
    lines = [f"# AH Trader – discover ({region})", ""]
    # --ns "a,b,c" tries only those flavours; otherwise the built-in candidates
    extra = [f.strip() for e in (extra or []) for f in e.split(",") if f.strip() or f == ""]
    flavours = extra if extra else CANDIDATES
    found_any = False
    for flavour in flavours:
        dyn = ns("dynamic", flavour, region)
        res = api.get("/data/wow/connected-realm/index", dyn)
        if res.status != 200 or not res.data:
            lines.append(f"- `{dyn}`: HTTP {res.status}")
            continue
        found_any = True
        refs = res.data.get("connected_realms", [])
        lines += ["", f"## `{dyn}` – {len(refs)} connected realms", "",
                  f"static namespace to try: `{ns('static', flavour, region)}`", "",
                  "| connected_realm_id | realms | type | auction houses |", "|---|---|---|---|"]
        for ref in refs[:max_realms]:
            cr_id = int(ref["href"].split("/connected-realm/")[1].split("?")[0])
            cr = api.get(f"/data/wow/connected-realm/{cr_id}", dyn).data or {}
            realms = cr.get("realms", [])
            names = ", ".join(_name(r.get("name")) for r in realms)
            types = ", ".join(sorted({_name((r.get("type") or {}).get("name")) for r in realms}))
            ah = api.get(f"/data/wow/connected-realm/{cr_id}/auctions/index", dyn)
            if ah.status == 200 and ah.data:
                houses = ", ".join(
                    f"{h.get('id')}={_name(h.get('name'))}"
                    + (f" ({classify_house(_name(h.get('name')))})" if classify_house(_name(h.get('name'))) else "")
                    for h in ah.data.get("auctions", []))
            else:
                houses = f"HTTP {ah.status}"
            lines.append(f"| {cr_id} | {names} | {types} | {houses} |")
        if len(refs) > max_realms:
            lines.append(f"| … | {len(refs) - max_realms} more | | |")
    if not found_any:
        lines += ["", "No namespace returned data. Pass more candidates: "
                  "`python -m ahtrader discover --ns <flavour>`"]
    report = "\n".join(lines)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    return report


def probe_auctions(api: Blizzard, namespace: str, realm: int, house: int) -> str:
    """Fetch one auction house and print a short sample (used to verify the data format)."""
    res = api.get(f"/data/wow/connected-realm/{realm}/auctions/{house}", namespace)
    if res.status != 200 or not res.data:
        return f"HTTP {res.status}"
    auctions = res.data.get("auctions", [])
    sample = auctions[:3]
    return f"{len(auctions)} auctions, Last-Modified={res.last_modified}\nsample: {sample}"


def discover_forever(api: Blizzard, region: str, ruleset: int = 1, sample_item: int = 2770) -> str:
    """Probe the WoW: Forever ruleset-based endpoints."""
    dyn = f"dynamic-forever-{region}"
    lines = [f"# AH Trader – Forever discover ({region})", ""]
    idx = api.get("/data/wow/ruleset/index", dyn)
    lines.append(f"- ruleset index: HTTP {idx.status}")
    for r in (idx.data or {}).get("rulesets", []) or []:
        lines.append(f"  - {r.get('id')}: {_name(r.get('name'))}")
    det = api.get(f"/data/wow/ruleset/{ruleset}", dyn)
    lines.append(f"- ruleset {ruleset}: HTTP {det.status} name={_name((det.data or {}).get('name'))}")
    ah = api.get(f"/data/wow/ruleset/{ruleset}/auctions/", dyn)
    lines.append(f"- auctions index: HTTP {ah.status}")
    for h in (ah.data or {}).get("auctions", []) or []:
        lines.append(f"  - {h.get('id')}: {_name(h.get('name'))} key={h.get('key')}")
    for hid in (110, 113, 116):
        a = api.get(f"/data/wow/ruleset/{ruleset}/auctions/{hid}", dyn)
        items = (a.data or {}).get("auctions") or []
        c = api.get(f"/data/wow/ruleset/{ruleset}/auctions/{hid}/commodities", dyn)
        com = (c.data or {}).get("auctions") or []
        lines.append(f"- house {hid} ({_name((a.data or {}).get('name'))}): items HTTP {a.status} n={len(items)} "
                     f"LM={a.last_modified}; commodities HTTP {c.status} n={len(com)}")
        if items:
            lines.append(f"  item sample: {items[0]}")
        if com:
            lines.append(f"  commodity sample: {com[0]}")
    for ns in (f"static-forever-{region}", f"static-classic1x-{region}"):
        it = api.get(f"/data/wow/item/{sample_item}", ns)
        d = it.data or {}
        lines.append(f"- item {sample_item} in {ns}: HTTP {it.status} name={_name(d.get('name'))} sell_price={d.get('sell_price')}")
    report = "\n".join(lines)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    return report
