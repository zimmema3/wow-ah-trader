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


def load_addon_files(lua):
    """Load the addon's Lua files in .toc order with one shared namespace, as the game does."""
    toc = (ADDON / "AHTrader.toc").read_text(encoding="utf-8").splitlines()
    files = [l.strip() for l in toc if l.strip().endswith(".lua") and l.strip() != "AHTrader_Data.lua"]
    lua.execute("ADDON_NS = {}")
    for name in files:
        lua.execute("local f = assert(load(..., '" + name + "')); f('AHTrader', ADDON_NS)",
                    (ADDON / name).read_text(encoding="utf-8"))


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
    load_addon_files(lua)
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


def load_modern_with_ah(auctions):
    """Modern client with an open auction house window; returns (lua globals, event frame, AH button)."""
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("AuctionHouseFrame = mockframe(); AuctionHouseFrame.IsShown = function() return true end")
    lua.execute("CLOCK = 100000; time = function() return CLOCK end")
    g = lua.globals()
    lua.execute(DATA)
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    for i, (item_id, name, count, buyout) in enumerate(auctions, 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    events._OnEvent(events, "AUCTION_HOUSE_SHOW")
    return lua, g, events, g.AuctionHouseFrame.ahtButton


def chat_of(g):
    return [g.CHAT[i] for i in range(1, len(g.CHAT) + 1)]


def test_button_reuses_existing_full_scan():
    # e.g. Auctionator already did the full scan: the button analyses the data the client holds
    lua, g, events, button = load_modern_with_ah(FILLER + [(100, "Snipe", 5, 1000)])
    button._OnClick(button)
    g.RUN_TIMERS()
    frame = g.AHTraderFrame
    assert frame.IsShown(frame)
    assert frame.rows[1].r.id == 100


def test_button_with_no_scan_shows_hint():
    lua, g, events, button = load_modern_with_ah([])
    button._OnClick(button)
    frame = g.AHTraderFrame
    assert frame.IsShown(frame)
    assert "Rychly scan" in frame.footer.text


def test_full_scan_within_cooldown_explains_and_reuses_data():
    lua, g, events, button = load_modern_with_ah(FILLER + [(100, "Snipe", 5, 1000)])
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")  # a full scan just happened
    g.RUN_TIMERS()
    lua.execute("CLOCK = CLOCK + 60")
    g.SlashCmdList.AHTRADER("full")
    g.RUN_TIMERS()
    assert any("Dalsi cely scan jde za 14:00" in c for c in chat_of(g))


def test_errors_in_handlers_are_printed():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("UnitFactionGroup = function() error('boom') end")
    button._OnClick(button)
    assert any("chyba" in c and "boom" in c for c in chat_of(g))


def test_broken_auction_rows_are_skipped_and_processing_finishes():
    lua, g, events, button = load_modern_with_ah(FILLER + [(100, "Snipe", 5, 1000), (666, "Broken", 1, 1)])
    # the client returns a broken row for item 666
    lua.execute("""
      local orig = C_AuctionHouse.GetReplicateItemInfo
      C_AuctionHouse.GetReplicateItemInfo = function(i)
        if AUCTIONS[i + 1].id == 666 then error("bad row") end
        return orig(i)
      end""")
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    chat = chat_of(g)
    assert any("prilezitosti" in c and "Preskoceno vadnych: 1" in c for c in chat)
    assert g.AHTraderFrame.rows[1].r.id == 100


def test_auctionator_scan_counts_towards_cooldown_after_reload():
    # after /reload the client has no scan data, but Auctionator scanned 5 minutes ago
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("AUCTIONATOR_SAVEDVARS = { TimeOfLastReplicateScan = CLOCK - 300 }")
    lua.execute("REPLICATED = false; C_AuctionHouse.ReplicateItems = function() REPLICATED = true end")
    g.SlashCmdList.AHTRADER("full")
    assert not g.REPLICATED
    assert any("Dalsi cely scan jde za 10:00" in c for c in chat_of(g))


def test_ignored_scan_request_reports_cooldown():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("REPLICATED = false; C_AuctionHouse.ReplicateItems = function() REPLICATED = true end")
    g.SlashCmdList.AHTRADER("full")
    assert g.REPLICATED
    g.RUN_TIMERS()  # the server never answers
    assert any("Server neposlal data" in c for c in chat_of(g))
    g.SlashCmdList.AHTRADER("full")
    assert any("Dalsi cely scan jde za 15:00" in c for c in chat_of(g))


BROWSE_SETUP = """
BROWSE = {}
for i = 1, 250 do BROWSE[i] = { itemKey = { itemID = 9000 + i }, minPrice = 100, totalQuantity = 1 } end
C_AuctionHouse.GetBrowseResults = function() return BROWSE end
C_AuctionHouse.HasFullBrowseResults = function() return true end
"""


def test_auctionator_summary_scan_is_analysed():
    # Auctionator's default full scan on Forever is a browse (summary) scan: lowest price + quantity per item
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(BROWSE_SETUP)
    lua.execute("""
      table.insert(BROWSE, { itemKey = { itemID = 100 }, minPrice = 200, totalQuantity = 40 })  -- vendor 500
      table.insert(BROWSE, { itemKey = { itemID = 100 }, minPrice = 300, totalQuantity = 2 })   -- same item, dearer
      table.insert(BROWSE, { itemKey = { itemID = 200 }, minPrice = 5000, totalQuantity = 7 })  -- median 10000
    """)
    events._OnEvent(events, "AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
    g.RUN_TIMERS()
    frame = g.AHTraderFrame
    rows = {frame.rows[i].r.kind: frame.rows[i].r for i in range(1, 15) if frame.rows[i].r is not None}
    assert rows["Vendor"].id == 100 and rows["Vendor"].profit == 300 and rows["Vendor"].listed == 42
    assert rows["Pod trhem"].id == 200 and rows["Pod trhem"].qty == 1
    assert "souhrnneho scanu" in frame.footer.text
    assert any("souhrnny scan" in c for c in chat_of(g))


def test_small_browse_search_is_ignored():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("BROWSE = {{ itemKey = { itemID = 100 }, minPrice = 1, totalQuantity = 5 }}")
    lua.execute("C_AuctionHouse.GetBrowseResults = function() return BROWSE end")
    lua.execute("C_AuctionHouse.HasFullBrowseResults = function() return true end")
    events._OnEvent(events, "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
    g.RUN_TIMERS()
    assert chat_of(g) == []


def test_scan_on_cooldown_falls_back_to_summary_scan():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(BROWSE_SETUP)
    lua.execute("table.insert(BROWSE, { itemKey = { itemID = 100 }, minPrice = 200, totalQuantity = 3 })")
    lua.execute("AHTraderDB.lastScan = CLOCK - 60")
    g.SlashCmdList.AHTRADER("full")
    chat = chat_of(g)
    assert any("souhrnny scan z Auctionatoru" in c for c in chat)
    assert g.AHTraderFrame.rows[1].r.id == 100


def test_quick_scan_pages_through_browse_results():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("""
      BROWSE, FULL, READY, SENT, MORE = {}, false, false, 0, 0
      local function page(from)
        for i = from, from + 149 do BROWSE[#BROWSE + 1] = { itemKey = { itemID = 9000 + i }, minPrice = 100, totalQuantity = 1 } end
      end
      C_AuctionHouse.IsThrottledMessageSystemReady = function() return READY end
      C_AuctionHouse.SendBrowseQuery = function(q) SENT = SENT + 1; BROWSE = {}; page(1) end
      C_AuctionHouse.RequestMoreBrowseResults = function()
        MORE = MORE + 1; page(#BROWSE + 1)
        BROWSE[#BROWSE + 1] = { itemKey = { itemID = 100 }, minPrice = 200, totalQuantity = 9 }
        FULL = true
      end
      C_AuctionHouse.GetBrowseResults = function() return BROWSE end
      C_AuctionHouse.HasFullBrowseResults = function() return FULL end
    """)
    g.SlashCmdList.AHTRADER("")       # open the window
    frame = g.AHTraderFrame
    # the "Rychly scan" button is the first frame inside the window with a click handler
    quick_btn = lua.eval("""(function()
      for _, f in ipairs(FRAMES) do
        if rawget(f, "_OnClick") and f ~= AuctionHouseFrame.ahtButton and f ~= AHTraderEnterBuy then return f end
      end end)()""")
    quick_btn._OnClick(quick_btn)
    assert g.SENT == 0                # throttled: waits for the AH to be ready
    lua.execute("READY = true")
    events._OnEvent(events, "AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert g.SENT == 1
    events._OnEvent(events, "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
    assert g.MORE == 1
    events._OnEvent(events, "AUCTION_HOUSE_BROWSE_RESULTS_ADDED")
    g.RUN_TIMERS()
    chat = chat_of(g)
    assert sum("souhrnny scan" in c for c in chat) == 1   # processed exactly once
    assert frame.rows[1].r.id == 100 and frame.rows[1].r.listed == 9


def test_forever_client_without_GetCoinTextureString():
    # WoW Forever has GetMoneyString but no global GetCoinTextureString; the missing function
    # used to break every row with a note (median / arbitrage) and the whole result list
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("GetCoinTextureString = nil; GetMoneyString = function(c) return 'M' .. c end")
    g = lua.globals()
    lua.execute(DATA)
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    for i, (item_id, name, count, buyout) in enumerate(FILLER + [(200, "Deal", 10, 50000), (300, "Arb", 5, 50000)], 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    chat = [g.CHAT[i] for i in range(1, len(g.CHAT) + 1)]
    kinds = {g.AHTraderFrame.rows[i].r.kind for i in range(1, 15) if g.AHTraderFrame.rows[i].r is not None}
    assert kinds == {"Pod trhem", "-> Blackwater"}
    assert not any("chyba" in c or "nepodarilo" in c for c in chat)
    assert "M" in g.AHTraderFrame.rows[1].p_alliance.text


def test_plain_money_fallback_and_reported_item_errors():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("GetCoinTextureString = nil; GetMoneyString = nil")
    g = lua.globals()
    lua.execute(DATA)
    # item 200 has a broken history row -> that item fails, the rest still works and the failure is reported
    lua.execute("AHTRADER_DATA.h.alliance[200] = { 'x', 20, 9000, 50 }")
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    for i, (item_id, name, count, buyout) in enumerate(FILLER + [(200, "Deal", 10, 50000), (100, "Snipe", 5, 1000)], 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    chat = [g.CHAT[i] for i in range(1, len(g.CHAT) + 1)]
    assert g.AHTraderFrame.rows[1].r.id == 100
    assert "2s 0c" in g.AHTraderFrame.rows[1].p_alliance.text   # 5 pcs for 10s = 2s per piece here
    assert any("1 itemu se nepodarilo vyhodnotit" in c for c in chat)


LIQ_DATA = """
AHTRADER_DATA = { ts = "2026-12-05T14:00:00+00:00", houses = {"alliance", "blackwater"},
  cut = {alliance = 0.05, horde = 0.05, blackwater = 0.15}, deposit = {alliance = 0.15, blackwater = 0.75},
  undercut = 0.01, dealThreshold = 0.75, minRoi = 0.10, minDailySold = 5, minProfit = 2000, snipeMinProfit = 50,
  exclude = {}, suspect = {},
  vendor = {[100]=500, [101]=120, [300]=4000},
  h = {
    alliance = {},
    -- 300: sells 10/day, 20 listed -> liquid; 301: sells 5/day but 400 listed (80 days of stock) -> not
    blackwater = { [300]={30000,10,29000,20}, [301]={1800000,5,1800000,400}, [302]={30000,10,29000,20} },
  },
}
"""


def run_liq(auctions, gear=(), toggle_gear=False):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("GEAR = {}; C_Item = { GetItemInfoInstant = function(id) return id, 'x', 'y', '', 1, GEAR[id] and 2 or 7, 0 end }")
    g = lua.globals()
    for i in gear:
        g.GEAR[i] = True
    lua.execute(LIQ_DATA)
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    if toggle_gear:
        g.SlashCmdList.AHTRADER("gear")
    for i, (item_id, name, count, buyout) in enumerate(FILLER + auctions, 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    f = g.AHTraderFrame
    return [] if f is None else [f.rows[i].r for i in range(1, 15) if f.rows[i].r is not None], f


def test_vendor_snipes_on_top_and_tiny_profits_hidden():
    rows, _ = run_liq([
        (300, "Arb", 5, 50000),     # big arbitrage profit
        (100, "Snipe", 1, 300),     # vendor 500 -> 2s profit, still listed first
        (101, "Tiny", 1, 60),       # vendor 120 -> 60c profit, under 1s -> hidden
    ])
    assert [r.kind for r in rows] == ["Vendor", "-> Blackwater"]
    assert rows[0].id == 100 and rows[0].sell == 500


def test_arbitrage_needs_a_market_that_buys_and_counts_cut_and_deposit():
    rows, frame = run_liq([(300, "Arb", 5, 50000), (301, "Axe", 1, 600000)])
    assert [r.id for r in rows] == [300]          # 180g axe with 80 days of stock on Blackwater: skipped
    r = rows[0]
    sell = 29000 * 0.99                           # cheapest now on Blackwater, undercut 1 %
    dep = 4000 * 0.75                             # vendor 4000 x deposit rate
    p = min(0.95, 2 * 10 / 20)
    net = sell * 0.85 - dep * (1 - p)
    assert round(r.sell) == round(sell)
    assert round(r.profit) == round(5 * net - 50000)
    assert frame.rows[1].sell.text == f"{round(sell)}c" or frame.rows[1].sell.text.endswith("c")
    assert "deposit" in r.note and "15 %" in r.note


def test_gear_is_left_out_of_resale_deals_unless_enabled():
    rows, _ = run_liq([(302, "Sword", 1, 10000)], gear=[302])
    assert rows == []
    rows, _ = run_liq([(302, "Sword", 1, 10000)], gear=[302], toggle_gear=True)
    assert [r.id for r in rows] == [302]


MAT_DATA = """
AHTRADER_DATA = { ts = "2026-12-05T14:00:00+00:00", houses = {"alliance", "blackwater"},
  cut = {alliance = 0.05, blackwater = 0.15}, deposit = {alliance = 0.15, blackwater = 0.75},
  undercut = 0.01, dealThreshold = 0.75, minRoi = 0.10, minDailySold = 5, minProfit = 2000, snipeMinProfit = 50,
  exclude = {}, suspect = {}, vendor = {[700]=500},
  h = {
    alliance = { [2447]={1000,50,700,40,600,-0.1}, [2589]={500,80,600,100,450,0.02}, [4306]={2000,30,2000,20,1800,nil} },
    blackwater = { [2447]={1300,10,1250,8,1200,0.0} },
  },
  mat = { [2447]="herb", [2589]="cloth", [4306]="cloth" },
  names = { [2447]="Peacebloom", [2589]="Linen Cloth", [4306]="Silk Cloth" },
  pred = { alliance = { [2447]={1100,0.10}, [2589]={450,-0.10} } },
  predInfo = { status = "ok", skill = 0.12, horizon = 24 },
  best = { alliance = { [2447]={4,20,1,5} } },
}
"""


def load_with(data, auctions=(), modern=True):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    if modern:
        lua.execute(MODERN_MOCK)
    lua.execute("AuctionHouseFrame = mockframe(); AuctionHouseFrame.IsShown = function() return true end")
    g = lua.globals()
    lua.execute(data)
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    for i, (item_id, name, count, buyout) in enumerate(auctions, 1):
        g.AUCTIONS[i] = lua.table_from({"id": item_id, "name": name, "count": count, "buyout": buyout})
    return lua, g, events


def test_materials_overview_signals():
    lua, g, events = load_with(MAT_DATA)
    rows = {r.id: r for r in g.ADDON_NS.materials("alliance", "all").values()}
    pb = rows[2447]   # 700 vs median 1000 (-30 %) and forecast +10 % -> buy
    assert pb.signal == "KOUPIT" and pb.group == "herb" and pb.name == "Item2447"   # the client name wins
    assert pb.prices["blackwater"] == 1250 and abs(pb.trend + 0.1) < 1e-9
    linen = rows[2589]  # 600 vs 500 (+20 %) and forecast -10 % -> sell
    assert linen.signal == "PRODAT"
    assert rows[4306].signal is None
    cloth = list(g.ADDON_NS.materials("alliance", "cloth").values())
    assert {r.id for r in cloth} == {2589, 4306}
    detail = g.ADDON_NS.detail(2447, "alliance")
    assert "predikce 24 h" in detail and "nejlevneji v 4 h" in detail and "Blackwater" in detail


def test_window_tabs_render_without_errors():
    lua, g, events = load_with(MAT_DATA)
    ns = g.ADDON_NS
    ns.ui.show("alliance", "mat")
    frame = g.AHTraderFrame
    assert "3 surovin" in frame.footer.text and "predikce" in frame.footer.text
    ns.ui.show("alliance", "set")
    assert "data z webu" in frame.footer.text
    ns.ui.show("alliance", "opp")
    assert "Zatim zadny scan" in frame.footer.text
    assert not any("chyba" in c for c in chat_of(g))


def test_tiny_per_click_profits_are_skipped():
    # 30 single patterns 2c under vendor each: not worth 30 clicks; one stack of 10 with 30s profit is
    lots = [(700, "Pattern", 1, 498)] * 30 + [(700, "Pattern", 10, 2000)]
    lua, g, events = load_with(MAT_DATA, FILLER + lots)
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    r = g.AHTraderFrame.rows[1].r
    assert r.kind == "Vendor" and r.clicks == 1 and r.qty == 10 and r.profit == 3000
    # with the per-click minimum at 1c all 31 purchases count again (settings re-run the analysis)
    g.AHTraderDB.opt.minPerClick = 1
    g.ADDON_NS.reanalyze()
    r = g.AHTraderFrame.rows[1].r
    assert r.clicks == 31 and r.profit == 3000 + 30 * 2


def test_settings_change_reanalyses_last_scan():
    lua, g, events = load_with(DATA, FILLER + [(100, "Snipe", 5, 1000)])
    events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
    g.RUN_TIMERS()
    assert g.AHTraderFrame.rows[1].r.id == 100
    g.SlashCmdList.AHTRADER("snipe 5000")     # snipe profit 1500 < 50s -> gone
    assert g.AHTraderFrame.rows[1].r is None


SEARCH_SETUP = """
  READY, SEARCHED, BUYTAB = false, {}, 0
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return READY end
  AuctionHouseFrameBuyTab = { IsShown = function() return true end, Click = function() BUYTAB = BUYTAB + 1 end }
  AuctionHouseFrame.SearchBar = { SearchBox = { SetText = function(self, t) self.t = t end } }
  AuctionHouseFrame.SearchBar.StartSearch = function(self) SEARCHED[#SEARCHED + 1] = self.SearchBox.t end
"""


def test_search_waits_for_throttle_and_uses_client_name():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(SEARCH_SETUP)
    g.ADDON_NS.searchFor(100, "item 100")
    assert len(g.SEARCHED) == 0          # AH busy: the server would drop the query
    lua.execute("READY = true")
    events._OnEvent(events, "AUCTION_HOUSE_THROTTLED_SYSTEM_READY")
    assert g.SEARCHED[1] == "Item100" and g.BUYTAB == 1


def test_search_retries_until_item_name_is_known():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(SEARCH_SETUP + "READY = true; KNOWN = false\n"
                "C_Item = { GetItemInfo = function(id) if KNOWN then return 'Real' .. id end end,"
                " RequestLoadItemDataByID = function() KNOWN = true end }")
    load_addon_files(lua)                # reload so the addon picks up C_Item.GetItemInfo
    g.ADDON_NS.searchFor(100)
    g.RUN_TIMERS()
    assert g.SEARCHED[1] == "Real100"


def test_repeated_scan_events_are_processed_once():
    lua, g, events, button = load_modern_with_ah(FILLER + [(100, "Snipe", 5, 1000)])
    for _ in range(5):
        events._OnEvent(events, "REPLICATE_ITEM_LIST_UPDATE")
        g.RUN_TIMERS()
    done = [c for c in chat_of(g) if "prilezitost" in c]
    assert len(done) == 1


def test_opening_item_in_ah_loads_all_offers_for_summary_scan():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(BROWSE_SETUP)
    lua.execute("table.insert(BROWSE, { itemKey = { itemID = 200 }, minPrice = 5000, totalQuantity = 40 })")
    button._OnClick(button)
    g.RUN_TIMERS()
    row = next(r for r in g.ADDON_NS.results.values() if r.id == 200)
    assert row.qty == 1 and not row.depth          # summary: only the cheapest piece is known
    lua.execute("""
      OFFERS = { {unitPrice = 5000, quantity = 10}, {unitPrice = 6000, quantity = 10}, {unitPrice = 9000, quantity = 20} }
      C_AuctionHouse.GetNumCommoditySearchResults = function(id) return #OFFERS end
      C_AuctionHouse.GetCommoditySearchResultInfo = function(id, i) return OFFERS[i] end
    """)
    events._OnEvent(events, "COMMODITY_SEARCH_RESULTS_UPDATED", 200)
    g.RUN_TIMERS()
    row = next(r for r in g.ADDON_NS.results.values() if r.id == 200)
    assert row.depth and row.qty == 20 and row.cost == 110000   # lots above 75 % of the median are skipped
    assert row.med == 10000
    frame = g.AHTraderFrame
    cells = next(frame.rows[i] for i in range(1, 23) if frame.rows[i].r is not None and frame.rows[i].r.id == 200)
    assert "klikni" not in cells.profit.text


def test_scan_all_loads_offers_of_best_opportunities():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute("""
      BROWSE, FULL, QUERIES = {}, false, {}
      C_AuctionHouse.IsThrottledMessageSystemReady = function() return true end
      C_AuctionHouse.SendBrowseQuery = function(q)
        BROWSE = {}
        for i = 1, 250 do BROWSE[i] = { itemKey = { itemID = 9000 + i }, minPrice = 100, totalQuantity = 1 } end
        BROWSE[#BROWSE + 1] = { itemKey = { itemID = 200 }, minPrice = 5000, totalQuantity = 40 }
        FULL = true
      end
      C_AuctionHouse.GetBrowseResults = function() return BROWSE end
      C_AuctionHouse.HasFullBrowseResults = function() return FULL end
      C_AuctionHouse.MakeItemKey = function(id) return { itemID = id } end
      OFFERS = { {unitPrice = 5000, quantity = 10}, {unitPrice = 6000, quantity = 10} }
      C_AuctionHouse.GetNumCommoditySearchResults = function(id) return #OFFERS end
      C_AuctionHouse.GetCommoditySearchResultInfo = function(id, i) return OFFERS[i] end
      C_AuctionHouse.SendSearchQuery = function(key) QUERIES[#QUERIES + 1] = key.itemID end
    """)
    g.SlashCmdList.AHTRADER("scan")
    events._OnEvent(events, "AUCTION_HOUSE_BROWSE_RESULTS_UPDATED")
    assert list(g.QUERIES.values()) == [200]          # offers requested for the opportunity
    events._OnEvent(events, "COMMODITY_SEARCH_RESULTS_UPDATED", 200)
    g.RUN_TIMERS()
    row = next(r for r in g.ADDON_NS.results.values() if r.id == 200)
    assert row.depth and row.qty == 20
    assert any("Nabidky nactene u 1" in c for c in chat_of(g))


BUY_SETUP = """
  C_AuctionHouse.IsThrottledMessageSystemReady = function() return true end
  C_AuctionHouse.MakeItemKey = function(id) return { itemID = id } end
  OFFERS = { {unitPrice = 5000, quantity = 10}, {unitPrice = 6000, quantity = 10}, {unitPrice = 9000, quantity = 20} }
  C_AuctionHouse.GetNumCommoditySearchResults = function(id) return #OFFERS end
  C_AuctionHouse.GetCommoditySearchResultInfo = function(id, i) return OFFERS[i] end
  STARTED, CONFIRMED, CANCELLED, QUERIES = {}, {}, 0, 0
  C_AuctionHouse.SendSearchQuery = function() QUERIES = QUERIES + 1 end
  C_AuctionHouse.StartCommoditiesPurchase = function(id, q) STARTED[#STARTED + 1] = q end
  C_AuctionHouse.ConfirmCommoditiesPurchase = function(id, q) CONFIRMED[#CONFIRMED + 1] = q end
  C_AuctionHouse.CancelCommoditiesPurchase = function() CANCELLED = CANCELLED + 1 end
"""


def _buy_ready():
    lua, g, events, button = load_modern_with_ah([])
    lua.execute(BROWSE_SETUP)
    lua.execute("table.insert(BROWSE, { itemKey = { itemID = 200 }, minPrice = 5000, totalQuantity = 40 })")
    button._OnClick(button)
    g.RUN_TIMERS()
    lua.execute(BUY_SETUP)
    lua.execute("for _, r in ipairs(ADDON_NS.results) do if r.id == 200 then ADDON_NS.selectedRow = r end end")
    return lua, g, events


def test_buy_key_quotes_then_confirms_only_worthwhile_offers():
    lua, g, events = _buy_ready()
    g.AHTrader_BuyKey()
    assert list(g.STARTED.values()) == [20]           # 2 x 10 pieces under 75 % of the 10000 median
    events._OnEvent(events, "COMMODITY_PRICE_UPDATED", 5500, 110000)
    buy_frame = g.FRAMES[len(g.FRAMES)]               # not the event frame of the core
    lua.eval("function(f, a, b) for _, x in ipairs(FRAMES) do if rawget(x, '_OnEvent') then"
             " x._OnEvent(x, 'COMMODITY_PRICE_UPDATED', a, b) end end end")(None, 5500, 110000)
    assert len(g.CONFIRMED) == 0                       # needs the second press
    g.AHTrader_BuyKey()
    assert list(g.CONFIRMED.values()) == [20]


def test_buy_key_cancels_when_price_went_up():
    lua, g, events = _buy_ready()
    g.AHTrader_BuyKey()
    lua.eval("function(a, b) for _, x in ipairs(FRAMES) do if rawget(x, '_OnEvent') then"
             " x._OnEvent(x, 'COMMODITY_PRICE_UPDATED', a, b) end end end")(8000, 160000)
    assert g.CANCELLED == 1
    g.AHTrader_BuyKey()                                # starts over, never confirms the dear price
    assert len(g.CONFIRMED) == 0


def test_enter_clicks_blizzard_buy_button_only_while_ah_is_open():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("""
      BOUND, CLICKS = nil, 0
      function SetOverrideBindingClick(owner, prio, key, btn) BOUND = key .. ":" .. btn end
      function ClearOverrideBindings() BOUND = nil end
      AH_SHOWN = true
      AuctionHouseFrame = mockframe(); AuctionHouseFrame.IsShown = function() return AH_SHOWN end
      local b = { IsVisible = function() return true end, IsEnabled = function() return true end,
                  Click = function() CLICKS = CLICKS + 1 end }
      AuctionHouseFrame.CommoditiesBuyFrame = { BuyDisplay = { BuyButton = b } }
      AuctionHouseFrame.BuyDialog = { BuyNowButton = { IsVisible = function() return false end } }
    """)
    lua.execute(DATA)
    load_addon_files(lua)
    g = lua.globals()
    lua.execute("for _, f in ipairs(FRAMES) do if rawget(f, '_OnEvent') then f._OnEvent(f, 'ADDON_LOADED', 'AHTrader') end end")
    lua.execute("for _, f in ipairs(FRAMES) do if rawget(f, '_OnEvent') then f._OnEvent(f, 'AUCTION_HOUSE_SHOW') end end")
    assert g.BOUND == "ENTER:AHTraderEnterBuy"
    g.AHTraderEnterBuy._OnClick(g.AHTraderEnterBuy)
    assert g.CLICKS == 1
    lua.execute("for _, f in ipairs(FRAMES) do if rawget(f, '_OnEvent') then f._OnEvent(f, 'AUCTION_HOUSE_CLOSED') end end")
    assert g.BOUND is None


def test_watch_beeps_under_limit_and_enter_buys():
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    lua.execute(MODERN_MOCK)
    lua.execute("""
      AuctionHouseFrame = mockframe(); AuctionHouseFrame.IsShown = function() return true end
      CLOCK = 100000; time = function() return CLOCK end
      SOUNDS = 0; function PlaySound() SOUNDS = SOUNDS + 1 end
      function SetOverrideBindingClick() end; function ClearOverrideBindings() end
    """)
    lua.execute(DATA)
    load_addon_files(lua)
    g = lua.globals()
    lua.execute(BUY_SETUP)
    lua.execute("OFFERS = {}; for _, f in ipairs(FRAMES) do if rawget(f, '_OnEvent') then f._OnEvent(f, 'ADDON_LOADED', 'AHTrader') end end")
    lua.execute("ADDON_NS.selectedRow = nil; ADDON_NS.selectedId = 100")   # item with vendor price 500
    g.ADDON_NS.buy.toggleWatch()
    assert g.QUERIES == 1                                   # searched right away
    core = g.FRAMES[1]
    core._OnEvent(core, "COMMODITY_SEARCH_RESULTS_UPDATED", 100)
    assert g.SOUNDS == 0                                    # nothing listed yet
    lua.execute("OFFERS = { {unitPrice = 200, quantity = 17}, {unitPrice = 600, quantity = 5} }")
    core._OnEvent(core, "COMMODITY_SEARCH_RESULTS_UPDATED", 100)
    assert g.SOUNDS == 1 and any("17 ks" in c for c in chat_of(g))
    g.AHTraderEnterBuy._OnClick(g.AHTraderEnterBuy)          # Enter = ask for the price of the 17
    assert list(g.STARTED.values()) == [17]
    assert len(g.CONFIRMED) == 0                            # never buys without the second press
    g.ADDON_NS.buy.stopWatch()


ROUTED = DATA.replace("exclude =", 'routes = {["blackwater>alliance"]=true},\n  exclude =', 1)


def test_arbitrage_only_on_routes_from_the_data_file():
    # Alliance -> Blackwater is not a route any more
    _, rows, _ = run_addon(ROUTED, FILLER + [(300, "Arb", 5, 50000)])
    assert not any(r["kind"].startswith("->") for r in rows)
    # Blackwater -> Alliance is: 5000/unit here, Alliance cheapest now 9000
    _, rows, title = run_addon(ROUTED, FILLER + [(200, "Cheap", 10, 50000)], zone="Booty Bay")
    assert title == "AH Trader - Blackwater"
    assert [r["kind"] for r in rows] == ["-> Aliance"]


def _open_window(saved_ui=None):
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(MOCK)
    g = lua.globals()
    lua.execute(DATA)
    if saved_ui:
        g.AHTraderDB = lua.table_from({"ui": lua.table_from(saved_ui)})
    load_addon_files(lua)
    events = g.FRAMES[1]
    events._OnEvent(events, "ADDON_LOADED", "AHTrader")
    lua.execute("ADDON_NS.ui.show('alliance')")
    return lua, g, g.AHTraderFrame


def test_window_resize_adds_rows_and_remembers_size():
    lua, g, f = _open_window()
    rows = lambda: lua.eval("#AHTraderFrame.rows")
    assert rows() == 24                               # default 1250 x 660
    f._OnSizeChanged(f, 1600, 900)
    assert rows() == 36
    assert g.AHTraderDB.ui.w == 1600 and g.AHTraderDB.ui.h == 900
    f._OnSizeChanged(f, 1250, 500)                    # smaller: extra rows stay hidden
    assert lua.eval("ADDON_NS.ui and #AHTraderFrame.rows") == 36
    # saved size is used when the window is built again (next session)
    lua2, _, _ = _open_window({"w": 1400, "h": 800})
    assert lua2.eval("#AHTraderFrame.rows") == 31
