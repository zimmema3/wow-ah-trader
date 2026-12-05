import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from ahtrader.addon import DAY0, convert, import_file, inspect, item_id, load_db
from ahtrader.lua import load_saved_variables, loads
from ahtrader.store import Store


def test_lua_parser():
    v = loads('{ ["a"] = 1, b = "x\\"y", [3] = -2.5, { 7, 8 }, ["t"] = true, ["n"] = nil, } -- [1]')
    assert v["a"] == 1 and v["b"] == 'x"y' and v[3] == -2.5 and v[1] == {1: 7, 2: 8} and v["t"] is True
    sv = load_saved_variables('A = {\n\t["k"] = 0x10, -- [1]\n}\nB = "s"\n')
    assert sv == {"A": {"k": 16}, "B": "s"}


def test_item_id():
    assert item_id("2770") == 2770
    assert item_id("gr:12345:0") == 12345
    assert item_id("p:123:4") is None


def _write_auctionator(path: Path, days_ago_with_data=(0, 1, 2)):
    today_n = (date.today() - DAY0).days
    def entry(base):
        h = ", ".join(f"[{today_n - d}] = {base + 10 * d}" for d in days_ago_with_data)
        l = ", ".join(f"[{today_n - d}] = {base - 10 + 10 * d}" for d in days_ago_with_data)
        a = ", ".join(f"[{today_n - d}] = {100 + d}" for d in days_ago_with_data)
        return f'{{ ["m"] = {base - 5}, ["h"] = {{ {h} }}, ["l"] = {{ {l} }}, ["a"] = {{ {a} }} }}'
    text = f'''
AUCTIONATOR_CONFIG = {{ ["x"] = 1 }}
AUCTIONATOR_PRICE_DATABASE = {{
\t["__dbversion"] = 7,
\t["Soulseeker Alliance"] = {{ ["2770"] = {entry(60)}, ["gr:900:1"] = {entry(5000)} }},
\t["Soulseeker Neutral"] = {{ ["2770"] = {entry(80)} }},
}}
AUCTIONATOR_SHOPPING_LISTS = {{ }}
'''
    path.write_text(text, encoding="utf-8")
    return path


def test_convert_and_import(tmp_path):
    f = _write_auctionator(tmp_path / "Auctionator.lua")
    db = load_db(f)
    snap, hist = convert(db, f.stat().st_mtime)
    assert set(snap) == {"alliance", "blackwater"}
    a = snap["alliance"].set_index("item_id")
    assert a.loc[2770, "min_unit"] == 55 and a.loc[2770, "qty"] == 100
    assert hist["alliance"]["day"].nunique() == 2

    store = Store(tmp_path / "store")
    state = {}
    changes = import_file(f, store, state)
    assert any("alliance: 2 items" in c for c in changes)
    assert any("history backfilled for 2 days" in c for c in changes)
    df = store.load_hourly(10)
    assert set(df["house"]) == {"alliance", "blackwater"}
    assert df["ts"].nunique() == 3          # today's scan + 2 backfilled days
    # importing the same file again changes nothing
    assert import_file(f, store, state) == []
    assert "today alliance: 2 items" in inspect(f)
