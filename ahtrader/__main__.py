"""CLI: python -m ahtrader {discover,collect,report,compact,demo}"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import credentials, load_config, load_dotenv


def _api(cfg):
    from .blizzard import Blizzard
    creds = credentials()
    if not creds:
        return None
    return Blizzard(*creds, region=cfg.api["region"], locale=cfg.api["locale"])


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="ahtrader")
    p.add_argument("--config", default="config.toml")
    p.add_argument("--store", default="store", help="data directory (the `data` branch)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="find namespaces / realms / auction houses")
    d.add_argument("--ns", action="append", default=[], help="extra namespace flavour to try")
    d.add_argument("--forever", type=int, metavar="RULESET", help="probe WoW: Forever ruleset endpoints")
    d.add_argument("--item", nargs=2, metavar=("NAMESPACE", "ITEM_ID"), help="fetch one item")
    d.add_argument("--probe", nargs=3, metavar=("NAMESPACE", "REALM", "HOUSE"),
                   help="download one auction house and print a sample")

    c = sub.add_parser("collect", help="download a snapshot into the store")
    c.add_argument("--state", default="state", help="dir for previous-snapshot state (sales estimate)")

    r = sub.add_parser("report", help="build the dashboard")
    r.add_argument("--site", default="site")
    r.add_argument("--demo", action="store_true", help="mark the dashboard as demo data")

    al = sub.add_parser("alerts", help="write new big opportunities as Markdown (for an e-mailed issue)")
    al.add_argument("--site", default="site")
    al.add_argument("--state-file", default="alerts_state/alerted.json")
    al.add_argument("--out", default="alert.md")

    sub.add_parser("compact", help="merge old hourly files into daily ones")
    sub.add_parser("items", help="fetch names + vendor prices for items in the store (API)")

    for name, hlp in (("inspect", "show the structure of Auctionator.lua"),
                      ("import", "import Auctionator.lua once (and push)"),
                      ("watch", "watch Auctionator.lua and import + push after every /reload")):
        a = sub.add_parser(name, help=hlp)
        a.add_argument("--file", default="", help="path to Auctionator.lua or the WoW folder")
        a.add_argument("--state-file", default="state/addon.json")
        if name == "import":
            a.add_argument("--no-push", action="store_true", help="only write into --store")

    g = sub.add_parser("demo", help="generate synthetic data into the store")
    g.add_argument("--days", type=int, default=21)

    args = p.parse_args(argv)
    load_dotenv()
    cfg = load_config(args.config)

    from .store import Store
    store = Store(args.store)

    if args.cmd in ("inspect", "import", "watch"):
        from . import addon
        wow_path = args.file or cfg.raw.get("addon", {}).get("wow_path", "")
        files = addon.find_files(wow_path)
        if args.cmd == "watch":
            addon.watch(wow_path, store.root, Path.cwd(), Path(args.state_file))
            return 0
        if not files:
            print("Auctionator.lua not found – set [addon] wow_path in config.toml or pass --file.")
            return 1
        if args.cmd == "inspect":
            print(addon.inspect(files[0]))
            return 0
        if not args.no_push:
            addon.ensure_store(store.root, Path.cwd())
        addon.run_import(files[0], store.root, Path(args.state_file), push=not args.no_push)
        return 0

    if args.cmd == "items":
        api = _api(cfg)
        if api is None:
            print("::warning::API credentials missing – vendor prices/names not updated.")
            return 0
        from .collect import update_items
        ids = set()
        for f in store.hourly_files():
            import pandas as pd
            ids |= set(pd.read_csv(f, usecols=["item_id"])["item_id"].astype(int))
        items = update_items(cfg, api, store, ids)
        print(f"items.csv: {len(items)} items")
        return 0

    if args.cmd in ("discover", "collect"):
        api = _api(cfg)
        if api is None:
            print("::warning::BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set – nothing to do. "
                  "See README (Nastavení API).")
            return 0
        if args.cmd == "discover":
            from .discover import discover, probe_auctions
            if args.forever:
                from .discover import discover_forever
                print(discover_forever(api, cfg.api["region"], args.forever))
            elif args.item:
                r = api.get(f"/data/wow/item/{int(args.item[1])}", args.item[0])
                print(f"HTTP {r.status}", {k: (r.data or {}).get(k) for k in ("name", "sell_price", "purchase_price", "quality", "item_subclass")})
            elif args.probe:
                print(probe_auctions(api, args.probe[0], int(args.probe[1]), int(args.probe[2])))
            else:
                print(discover(api, cfg.api["region"], args.ns))
            return 0
        if cfg.raw.get("source", {}).get("mode", "api") != "api":
            print("source.mode is not 'api' – API collection skipped (data come from the addon).")
            return 0
        from .collect import collect
        collect(cfg, api, store, Path(args.state))
        return 0

    if args.cmd == "report":
        from .report import build
        data = build(cfg, store, Path(args.site), demo=args.demo or store.load_meta().get("demo", False))
        print(f"Report: {len(data.get('deals', []))} deals, {len(data.get('arbitrage', []))} arbitrage, "
              f"{len(data.get('snipes', {}).get('snipes', []))} snipes, "
              f"prediction={data.get('prediction', {}).get('status')}")
        return 0

    if args.cmd == "alerts":
        from .alerts import run
        n = run(cfg, Path(args.site), Path(args.state_file), Path(args.out))
        print(f"{n} new alerts")
        return 0

    if args.cmd == "compact":
        from .compact import compact
        compact(cfg, store)
        return 0

    if args.cmd == "demo":
        from .demo import generate
        generate(store, days=args.days)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
