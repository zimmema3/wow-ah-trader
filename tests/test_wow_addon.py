"""Runs the in-game addon in a Lua interpreter with a mocked WoW API (no game needed)."""
from pathlib import Path

import pytest

lupa = pytest.importorskip("lupa")

ADDON = Path(__file__).resolve().parent.parent / "wow_addon" / "AHTrader"

MOCK = r"""
NOFUNC = { TitleText = true, r = true, note = true, ahtButton = true, text = true }
local function mock()
  local t = {}
  return setmetatable(t, { __index = function(tbl, k)
    if NOFUNC[k] then return nil end
    local f = function(self, ...) return mock() end
    rawset(tbl, k, f); return f end })
end
_G.mockframe = mock
FRAMES = {}
function CreateFrame(kind, name, parent, template)
  local f = mock()
  f.SetScript = function(self, ev, fn) self["_" .. ev] = fn end
  f.RegisterEvent = function(self, e) end
  f.IsShown = function(self) return self._shown end
  f.Show = function(self) self._shown = true end
  f.Hide = function(self) self._shown = false end
  local texts = {}
  f.CreateFontString = function(self)
    local fs = mock(); fs.SetText = function(s, v) s.text = v end; return fs end
  if name then _G[name] = f end
  FRAMES[#FRAMES + 1] = f
  return f
end
UIParent = mock(); UISpecialFrames = {}; tinsert = table.insert
GameTooltip = mock()
CHAT = {}
DEFAULT_CHAT_FRAME = { AddMessage = function(self, m) CHAT[#CHAT + 1] = m end }
function GetCoinTextureString(c) return tostring(c) .. "c" end
function GetZoneText() return ZONE or "Stormwind City" end
function GetSubZoneText() return "" end
function UnitFactionGroup() return "Alliance" end
C_Map = { GetBestMapForUnit = function() return MAPID or 1453 end }
TIMERS = {}
C_Timer = { After = function(d, fn) TIMERS[#TIMERS + 1] = fn end }
function RUN_TIMERS() while #TIMERS > 0 do local f = table.remove(TIMERS, 1); f() end end
function PlaySound() end
SOUNDKIT = { AUCTION_WINDOW_OPEN = 1 }
function FauxScrollFrame_GetOffset() return 0 end
function FauxScrollFrame_Update() end
function GetItemInfo(id) return "Item" .. id, nil, nil, nil, nil, nil, nil, nil, nil, nil, (GAME_VENDOR or {})[id] end
AUCTIONS = {}
function GetNumAuctionItems() return #AUCTIONS, #AUCTIONS end
function GetAuctionItemInfo(_, i)
  local a = AUCTIONS[i]
  return a.name, nil, a.count, 1, true, 1, nil, 0, 0, a.buyout, 0, nil, nil, "x", nil, 0, a.id, true
end
function GetAuctionItemLink(_, i) return "[" .. AUCTIONS[i].name .. "]" end
SlashCmdList = {}
"""


MODERN_MOCK = r"""
C_AuctionHouse = {
  ReplicateItems = function() end,
  GetNumReplicateItems = function() return #AUCTIONS end,
  GetReplicateItemInfo = function(i) return GetAuctionItemInfo("list", i + 1) end,
  GetReplicateItemLink = function(i) return GetAuctionItemLink("list", i + 1) end,
}
GetNumAuctionItems = nil
"""


def run_addon(data_lua: str, auctions: list[tuple], zone="Stormwind City", game_vendor=None, modern=False):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    if modern:
        lua.execute(MODERN_MOCK)
    g = lua.globals()
    g.ZONE = zone
    if zone == "Booty Bay":
        g.MAPID = 1434
    if game_vendor:
        g.GAME_VENDOR = lua.table_from(game_vendor)
    lua.execute(data_lua)
    src = (ADDON / "AHTrader.lua").read_text(encoding="utf-8")
    lua.execute("local f = load(...); f('AHTrader')", src)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    for i, (item_id, name, count, buyout) in enumerate(auctions, 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    events._OnEvent(events, "AUCTION_HOUSE_SHOW")
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE" if modern else "AUCTION_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    chat = [g.CHAT[i] for i in range(1, len(g.CHAT) + 1)]
    frame = g.AHTraderFrame
    rows = []
    if frame is not None:
        for i in range(1, 15):
            r = frame.rows[i].r
            if r is not None:
                rows.append({"kind": r.kind, "id": r.id, "qty": r.qty, "cost": r.cost, "profit": round(r.profit)})
    return chat, rows, (frame.TitleText.text if frame is not None else None)


FILLER = [(9000 + i, f"Filler{i}", 1, 100) for i in range(250)]  # makes it look like a full scan

DATA = """
AHTRADER_DATA = { ts = "2026-12-05T14:00:00+00:00", houses = {"alliance", "blackwater"},
  cut = {alliance = 0.05, horde = 0.05, blackwater = 0.15}, undercut = 0.01, dealThreshold = 0.75,
  minRoi = 0.10, minDailySold = 5, minProfit = 2000, snipeMinProfit = 50,
  exclude = {[5530]=true}, suspect = {["alliance:777"]=true},
  vendor = {[100]=500, [5530]=125, [777]=1000},
  h = {
    alliance = { [200]={10000,20,9000,50} },
    blackwater = { [300]={30000,10,29000,20} },
  },
}
"""


@pytest.mark.parametrize("modern", [True, False])
def test_addon_finds_snipe_deal_and_arbitrage(modern):
    chat, rows, title = run_addon(DATA, modern=modern, auctions=FILLER + [
        (100, "Snipe", 5, 1000),        # vendor 5*500=2500 -> profit 1500
        (5530, "Blinding Powder", 20, 100),   # excluded
        (777, "Suspect", 1, 10),        # flagged suspect
        (200, "Deal", 10, 50000),       # 5000/unit vs median 10000 -> buy
        (300, "Arb", 5, 50000),         # 10000/unit here, ~24.6k net on Blackwater
    ])
    kinds = {r["kind"]: r for r in rows}
    assert title == "AH Trader - Aliance"
    assert kinds["Vendor"]["id"] == 100 and kinds["Vendor"]["profit"] == 1500
    assert kinds["Pod trhem"]["id"] == 200 and kinds["Pod trhem"]["qty"] == 10
    assert kinds["-> Blackwater"]["id"] == 300
    assert not any(r["id"] in (5530, 777) for r in rows)
    assert any("prilezitosti" in c or "prilezitost" in c for c in chat)


def test_addon_without_data_uses_game_vendor_price():
    chat, rows, _ = run_addon("AHTRADER_DATA = nil", FILLER + [(100, "Snipe", 2, 100)], game_vendor={100: 500})
    assert rows == [{"kind": "Vendor", "id": 100, "qty": 2, "cost": 100, "profit": 900}]


def test_addon_detects_blackwater():
    _, rows, title = run_addon(DATA, FILLER + [(100, "Snipe", 5, 1000)], zone="Booty Bay")
    assert title == "AH Trader - Blackwater"


def test_small_browse_page_is_ignored():
    chat, rows, _ = run_addon(DATA, [(100, "Snipe", 5, 1000)])
    assert rows == [] and chat == []
