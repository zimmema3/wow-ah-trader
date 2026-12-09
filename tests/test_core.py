from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from ahtrader.analyze import arbitrage, deals, item_stats
from ahtrader.collect import aggregate, classify_house, find_snipes
from ahtrader.compact import compact
from ahtrader.config import load_config
from ahtrader.fees import break_even_markup, net_profit, sell_probability
from ahtrader.store import Store

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


@pytest.fixture
def cfg():
    return load_config(ROOT / "config.toml")


def auc(aid, item, qty, buyout, tl="LONG"):
    return {"id": aid, "item": {"id": item}, "quantity": qty, "buyout": buyout, "time_left": tl}


def test_aggregate_prices_and_outliers():
    a = [auc(1, 10, 20, 2000), auc(2, 10, 20, 2200), auc(3, 10, 20, 2400), auc(4, 10, 1, 5)]  # 4 = fat finger
    rows, state = aggregate(a, None, T0)
    r = rows.set_index("item_id").loc[10]
    assert r["min_unit"] == 5
    assert r["qty"] == 61
    assert r["median"] == 110
    assert r["market"] == 100          # cheapest 15 % of clean qty, fat finger ignored
    assert r["sold_qty"] == -1         # no previous state -> unknown
    assert set(state["auctions"]) == {"1", "2", "3", "4"}


def test_aggregate_sold_estimate():
    prev_auctions = [auc(1, 10, 20, 2000, "LONG"), auc(2, 10, 5, 600, "SHORT"), auc(3, 11, 1, 50, "VERY_LONG")]
    _, prev = aggregate(prev_auctions, None, T0)
    rows, _ = aggregate([auc(5, 10, 20, 2100)], prev, T0 + timedelta(hours=1))
    r = rows.set_index("item_id")
    assert r.loc[10, "sold_qty"] == 20     # LONG auction vanished -> sold; SHORT one may have expired
    assert r.loc[11, "sold_qty"] == 1      # sold out completely still gets a row
    assert pd.isna(r.loc[11, "market"])
    # a stale state (gap > 2.5 h) must not produce sales
    rows, _ = aggregate([auc(5, 10, 20, 2100)], prev, T0 + timedelta(hours=5))
    assert rows.set_index("item_id").loc[10, "sold_qty"] == -1


def test_find_snipes():
    a = [auc(1, 10, 5, 300), auc(2, 10, 5, 600), auc(3, 99, 1, 1)]
    s = find_snipes(a, {10: 100}, min_profit=50)
    assert [x["profit"] for x in s] == [200]


def test_fees():
    assert round(break_even_markup(0.05), 4) == 0.0526
    assert round(break_even_markup(0.15), 4) == 0.1765
    assert net_profit(100, 200, 0.05, 10, 0.5) == pytest.approx(200 * 0.95 - 100 - 5)
    assert sell_probability(float("nan"), 10) == 0.5
    assert 0.1 <= sell_probability(1, 1000) <= 0.95


def test_classify_house():
    assert classify_house("Alliance Auction House") == "alliance"
    assert classify_house("Horde") == "horde"
    assert classify_house("Blackwater Auction House") == "blackwater"
    assert classify_house("Neutral") == "blackwater"


def _history(house_prices: dict, hours=72, sold=10):
    rows = []
    for h in range(hours):
        ts = T0 + timedelta(hours=h)
        for house, (item, price, last_price) in house_prices.items():
            p = last_price if h == hours - 1 else price
            rows.append({"ts": ts, "house": house, "item_id": item, "min_unit": p, "market": p,
                         "median": p, "qty": 100, "qty_near_min": 40, "auctions": 10, "sold_qty": sold})
    return pd.DataFrame(rows)


def _items():
    return pd.DataFrame([{"item_id": 10, "name": "Iron Ore", "quality": "COMMON", "item_class": "Trade Goods",
                          "item_subclass": "Metal & Stone", "sell_price": 100}]).set_index("item_id")


def test_deals(cfg):
    df = _history({"alliance": (10, 1000, 500)})
    st = item_stats(df, _items())
    d = deals(st, cfg)
    assert len(d) == 1
    assert d[0]["buy"] == 500 and d[0]["med7"] == 1000
    assert d[0]["profit_unit"] > 0


def test_arbitrage_respects_cut(cfg):
    cfg.strategy["arb_routes"] = []          # every route
    # 10 % spread from alliance to blackwater cannot cover the 15 % cut
    df = _history({"alliance": (10, 1000, 1000), "blackwater": (10, 1100, 1100)})
    assert arbitrage(item_stats(df, _items()), cfg) == []
    # 60 % spread does
    df = _history({"alliance": (10, 1000, 1000), "blackwater": (10, 1600, 1600)})
    arb = arbitrage(item_stats(df, _items()), cfg)
    assert [a["route"] for a in arb] == ["alliance>blackwater"]


def test_arbitrage_only_on_configured_routes(cfg):
    assert cfg.strategy["arb_routes"] == ["blackwater>alliance"]
    # selling on (illiquid) Blackwater is not offered any more
    df = _history({"alliance": (10, 1000, 1000), "blackwater": (10, 1600, 1600)})
    assert arbitrage(item_stats(df, _items()), cfg) == []
    # buying cheap on Blackwater and selling on the Alliance AH is
    df = _history({"alliance": (10, 1600, 1600), "blackwater": (10, 1000, 1000)})
    arb = arbitrage(item_stats(df, _items()), cfg)
    assert [a["route"] for a in arb] == ["blackwater>alliance"]


def test_store_roundtrip_and_compact(tmp_path, cfg):
    store = Store(tmp_path)
    old = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(days=60)
    for h in range(3):
        ts = old + timedelta(hours=h)
        df = _history({"alliance": (10, 1000, 1000)}, hours=1).assign(ts=ts.isoformat())
        store.write_hourly(ts, df)
    assert len(store.hourly_files()) == 3
    assert compact(cfg, store) == 3
    assert store.hourly_files() == []
    daily = store.load_daily()
    assert len(daily) >= 1 and daily["snapshots"].sum() == 3


def test_demo_end_to_end(tmp_path, cfg):
    from ahtrader.demo import generate
    from ahtrader.report import build
    store = Store(tmp_path / "store")
    generate(store, days=3)
    data = build(cfg, store, tmp_path / "site", demo=True)
    assert (tmp_path / "site" / "index.html").exists()
    assert data["meta"]["snapshots_loaded"] > 60
    assert data["prediction"]["status"] == "not_enough_data"
    assert "heatmap" in data["timing"]


def test_commodities_to_auctions():
    from ahtrader.collect import commodities_to_auctions
    a = commodities_to_auctions([{"id": 5, "item": {"id": 2770}, "quantity": 20, "unit_price": 30, "time_left": "LONG"}])
    assert a == [{"id": "c5", "item": {"id": 2770}, "quantity": 20, "buyout": 600, "time_left": "LONG"}]
    rows, _ = aggregate(a, None, T0)
    assert rows.iloc[0]["min_unit"] == 30


def test_report_json_has_no_nan(tmp_path, cfg):
    import json
    from ahtrader.demo import generate
    from ahtrader.report import build
    store = Store(tmp_path / "store")
    generate(store, days=2)
    items = store.load_items()
    items.loc[123456] = {"name": None, "quality": None, "item_class": None, "item_subclass": None,
                         "sell_price": None, "purchase_price": None, "status": "http404"}
    store.save_items(items)
    build(cfg, store, tmp_path / "site")
    text = (tmp_path / "site" / "data.json").read_text(encoding="utf-8")
    json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))


def test_inactive_house_is_dropped(tmp_path, cfg):
    from ahtrader.demo import generate
    from ahtrader.report import build
    cfg.raw["houses"]["active"] = ["alliance", "blackwater"]
    assert "horde" not in cfg.active_houses
    store = Store(tmp_path / "store")
    generate(store, days=2)
    data = build(cfg, store, tmp_path / "site", demo=True)
    assert data["meta"]["active_houses"] == ["alliance", "blackwater"]
    assert not any(k.startswith("horde:") for k in data["series"])
    assert all(a["buy_house"] != "horde" and a["sell_house"] != "horde" for a in data["arbitrage"])
    assert all(s["house"] != "horde" for s in data["snipes"]["snipes"])


def test_default_shown_houses(tmp_path, cfg):
    from ahtrader.demo import generate
    from ahtrader.report import build
    store = Store(tmp_path / "store")
    generate(store, days=2)
    data = build(cfg, store, tmp_path / "site", demo=True)
    assert data["meta"]["active_houses"] == ["alliance", "horde", "blackwater"]
    assert data["meta"]["default_houses"] == ["alliance", "blackwater"]


def test_snipe_exclude_and_suspect(cfg):
    from ahtrader.report import _mark_snipes
    items = pd.DataFrame([{"item_id": 10, "sell_price": 100}, {"item_id": 5530, "sell_price": 125}]).set_index("item_id")
    df = _history({"alliance": (10, 50, 50)}, hours=10)       # 10 h below vendor price -> suspect
    sn = [{"item_id": 10, "house": "alliance"}, {"item_id": 5530, "house": "alliance"}]
    cfg.raw["strategy"]["snipe_exclude"] = [5530]
    out = _mark_snipes(sn, df, items, cfg)
    assert [s["item_id"] for s in out] == [10]
    assert out[0]["suspect"] and out[0]["hours_below"] == 10
    out = _mark_snipes([{"item_id": 10, "house": "alliance"}], df.tail(2), items, cfg)
    assert not out[0]["suspect"]


def test_repost_is_not_a_sale():
    prev_a = [auc(1, 10, 20, 2000, "LONG"), auc(2, 10, 20, 2000, "LONG")]
    _, prev = aggregate(prev_a, None, T0)
    # auction 1 cancelled and re-posted 5 % cheaper (same stack), auction 2 really sold
    rows, _ = aggregate([auc(3, 10, 20, 1900)], prev, T0 + timedelta(hours=1))
    assert rows.set_index("item_id").loc[10, "sold_qty"] == 20


def test_liquidity_and_supply(cfg):
    from ahtrader.analyze import liquidity, sells
    df = _history({"alliance": (10, 1000, 1000)}, sold=1)      # 24 sold/day, 100 listed
    st = item_stats(df, _items())
    liq = liquidity(st)
    sold, qty, mn, med = liq["alliance:10"]
    assert sold == 24 and qty == 100 and mn == 1000


def test_alerts(tmp_path, cfg):
    cfg.raw.setdefault("alerts", {})["enabled"] = True   # the test checks the logic, not the switch
    import json
    from ahtrader.alerts import run
    site = tmp_path / "site"; site.mkdir()
    data = {"meta": {"last_ts": "2026-12-05T13:00:00+00:00"},
            "snipes": {"snipes": [
                {"house": "alliance", "item_id": 1, "name": "Big", "qty": 1, "buyout": 100, "vendor_total": 9000, "profit": 8900},
                {"house": "alliance", "item_id": 2, "name": "Small", "qty": 1, "buyout": 100, "vendor_total": 200, "profit": 100},
                {"house": "horde", "item_id": 3, "name": "Horde", "qty": 1, "buyout": 100, "vendor_total": 9000, "profit": 8900},
                {"house": "alliance", "item_id": 4, "name": "Sus", "qty": 1, "buyout": 1, "vendor_total": 9000, "profit": 8999, "suspect": True}]},
            "deals": [], "arbitrage": []}
    (site / "data.json").write_text(json.dumps(data), encoding="utf-8")
    out, state = tmp_path / "alert.md", tmp_path / "st" / "a.json"
    assert run(cfg, site, state, out) == 1
    body = out.read_text(encoding="utf-8")
    assert "Big" in body and "Small" not in body and "Horde" not in body and "Sus" not in body
    assert run(cfg, site, state, out) == 0 and not out.exists()   # no repeat


def test_addon_data_file_has_materials_trend_and_valid_lua(tmp_path, cfg):
    """The addon data file (AHTrader_Data.lua) must be valid Lua and carry the Materials-tab data."""
    lupa = pytest.importorskip("lupa")
    from ahtrader.demo import generate
    from ahtrader.ingame import lua_data
    from ahtrader import analyze
    from ahtrader.report import build
    store = Store(tmp_path / "store")
    generate(store, days=3)
    build(cfg, store, tmp_path / "site", demo=True)
    text = (tmp_path / "site" / "addon" / "AHTrader_Data.lua").read_text(encoding="utf-8")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(text)
    d = lua.globals().AHTRADER_DATA
    assert d.mat is not None and len(list(d.mat.keys())) > 0
    some = next(iter(d.mat.keys()))
    assert d.mat[some] in {"herb", "cloth", "ore", "ench", "elem", "leather", "gem"}
    house = next(iter(d.h.keys()))
    row = next(iter(d.h[house].values()))
    assert row[5] is not None                       # 7-day minimum
    assert d.deposit is not None

    # forecast and best times are exported when the analysis has them
    df = store.load_hourly(10)
    items = store.load_items()
    st = analyze.item_stats(df, items)
    mat_id = int(some)
    pred = {"status": "ok", "skill": 0.12, "horizon_hours": 24,
            "predictions": [{"house": house, "item_id": mat_id, "pred": 123, "change": 0.05}]}
    timing = {"items": [{"house": house, "item_id": mat_id, "buy_hour": 4, "sell_hour": 20, "buy_dow": 1, "sell_dow": 5}]}
    lua.execute(lua_data(st, cfg, [], df["ts"].max().isoformat(), items=items, df=df, prediction=pred, timing=timing))
    d = lua.globals().AHTRADER_DATA
    assert d.pred[house][mat_id][1] == 123 and d.predInfo.status == "ok"
    assert d.best[house][mat_id][1] == 4 and d.best[house][mat_id][4] == 5
