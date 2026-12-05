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
    d.add_argument("--probe", nargs=3, metavar=("NAMESPACE", "REALM", "HOUSE"),
                   help="download one auction house and print a sample")

    c = sub.add_parser("collect", help="download a snapshot into the store")
    c.add_argument("--state", default="state", help="dir for previous-snapshot state (sales estimate)")

    r = sub.add_parser("report", help="build the dashboard")
    r.add_argument("--site", default="site")
    r.add_argument("--demo", action="store_true", help="mark the dashboard as demo data")

    sub.add_parser("compact", help="merge old hourly files into daily ones")

    g = sub.add_parser("demo", help="generate synthetic data into the store")
    g.add_argument("--days", type=int, default=21)

    args = p.parse_args(argv)
    load_dotenv()
    cfg = load_config(args.config)

    from .store import Store
    store = Store(args.store)

    if args.cmd in ("discover", "collect"):
        api = _api(cfg)
        if api is None:
            print("::warning::BLIZZARD_CLIENT_ID / BLIZZARD_CLIENT_SECRET not set – nothing to do. "
                  "See README (Nastavení API).")
            return 0
        if args.cmd == "discover":
            from .discover import discover, probe_auctions
            if args.probe:
                print(probe_auctions(api, args.probe[0], int(args.probe[1]), int(args.probe[2])))
            else:
                print(discover(api, cfg.api["region"], args.ns))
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
